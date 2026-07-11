from __future__ import annotations

import argparse
import html
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any


BASE_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG = BASE_DIR / "video_anigif.json"
DEFAULT_SOURCE_DIR = BASE_DIR / "src_anigif"
LOCAL_FFMPEG = BASE_DIR / "tools" / "ffmpeg-npm" / "node_modules" / "@ffmpeg-installer" / "win32-x64" / "ffmpeg.exe"
VIDEO_EXTENSIONS = {
    ".mp4",
    ".mov",
    ".m4v",
    ".mkv",
    ".avi",
    ".webm",
    ".wmv",
    ".flv",
    ".mpeg",
    ".mpg",
}


def log(message: str, verbose: bool = True) -> None:
    if verbose:
        print(message, flush=True)


def format_bytes(size: int) -> str:
    units = ("B", "KB", "MB", "GB")
    value = float(size)
    for unit in units:
        if value < 1024 or unit == units[-1]:
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} {unit}"
        value /= 1024
    return f"{size} B"


def configure_output() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def load_config(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"Konfigurace nenalezena: {path}")

    with path.open("r", encoding="utf-8") as handle:
        config = json.load(handle)

    if not isinstance(config, dict):
        raise ValueError("video_anigif.json musi obsahovat JSON objekt.")

    return config


def resolve_path(value: str | None, default: Path) -> Path:
    if not value:
        return default

    path = Path(value)
    return path if path.is_absolute() else BASE_DIR / path


def find_ffmpeg(config: dict[str, Any], override: str | None) -> str:
    candidates: list[Path | str] = []
    if override:
        candidates.append(resolve_path(override, LOCAL_FFMPEG))
    if config.get("ffmpeg"):
        candidates.append(resolve_path(str(config["ffmpeg"]), LOCAL_FFMPEG))
    candidates.append(LOCAL_FFMPEG)
    candidates.append("ffmpeg")

    for candidate in candidates:
        if isinstance(candidate, Path):
            if candidate.exists():
                return str(candidate)
        elif shutil.which(candidate):
            return candidate

    raise FileNotFoundError("FFmpeg nenalezen. Dopln cestu do video_anigif.json nebo do PATH.")


def parse_resolution(value: Any) -> tuple[int, int]:
    text = str(value or "").strip().lower()
    match = re.fullmatch(r"(\d+)\s*[x:]\s*(\d+)", text)
    if not match:
        raise ValueError('resolution musi byt ve formatu "320x240".')

    width = int(match.group(1))
    height = int(match.group(2))
    if width <= 0 or height <= 0:
        raise ValueError("resolution musi mit kladnou sirku i vysku.")
    return width, height


def positive_int(config: dict[str, Any], key: str) -> int:
    try:
        value = int(config[key])
    except KeyError as exc:
        raise ValueError(f"V konfiguraci chybi polozka: {key}") from exc
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{key} musi byt cele cislo.") from exc

    if value <= 0:
        raise ValueError(f"{key} musi byt vetsi nez 0.")
    return value


def non_negative_float(config: dict[str, Any], key: str) -> float:
    try:
        value = float(config[key])
    except KeyError as exc:
        raise ValueError(f"V konfiguraci chybi polozka: {key}") from exc
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{key} musi byt cislo.") from exc

    if value < 0:
        raise ValueError(f"{key} nesmi byt zaporne.")
    return value


def collect_videos(source_dir: Path, config: dict[str, Any]) -> list[Path]:
    if not source_dir.exists():
        raise FileNotFoundError(f"Slozka se zdroji neexistuje: {source_dir}")

    extensions = {
        str(ext).lower() if str(ext).startswith(".") else f".{ext}".lower()
        for ext in config.get("video_extensions", VIDEO_EXTENSIONS)
    }
    return sorted(
        path
        for path in source_dir.iterdir()
        if path.is_file() and path.suffix.lower() in extensions
    )


def run_command(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        check=False,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
        errors="replace",
    )


def require_success(result: subprocess.CompletedProcess[str], action: str) -> None:
    if result.returncode == 0:
        return

    detail = (result.stderr or result.stdout).strip()
    if len(detail) > 1800:
        detail = detail[-1800:]
    raise RuntimeError(f"{action} selhalo.\n{detail}")


def png_size(path: Path) -> tuple[int, int] | None:
    try:
        with path.open("rb") as handle:
            header = handle.read(24)
    except OSError:
        return None

    if len(header) < 24 or header[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    return int.from_bytes(header[16:20], "big"), int.from_bytes(header[20:24], "big")


def probe_video(ffmpeg: str, source: Path) -> dict[str, str]:
    result = run_command([ffmpeg, "-hide_banner", "-i", str(source)])
    detail = f"{result.stderr}\n{result.stdout}"

    info: dict[str, str] = {}
    duration_match = re.search(r"Duration:\s*([0-9:.]+)", detail)
    if duration_match:
        info["duration"] = duration_match.group(1)

    video_line = next(
        (line.strip() for line in detail.splitlines() if " Video: " in line or "Video:" in line),
        "",
    )
    if video_line:
        info["stream"] = video_line
        size_match = re.search(r"(\d{2,5})x(\d{2,5})", video_line)
        if size_match:
            info["resolution"] = f"{size_match.group(1)}x{size_match.group(2)}"
        fps_match = re.search(r"(\d+(?:\.\d+)?)\s*fps", video_line)
        if fps_match:
            info["fps"] = fps_match.group(1)

    return info


def extract_keyframes(
    ffmpeg: str,
    source: Path,
    temp_dir: Path,
    start: float,
    width: int,
    height: int,
    frames: int,
    verbose: bool = True,
) -> list[Path]:
    output_pattern = temp_dir / "frame_%04d.png"
    scale_filter = (
        f"scale={width}:{height}:force_original_aspect_ratio=decrease:flags=lanczos,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,"
        "setsar=1"
    )
    command = [
        ffmpeg,
        "-hide_banner",
        "-y",
        "-ss",
        f"{start:.3f}",
        "-skip_frame",
        "nokey",
        "-i",
        str(source),
        "-an",
        "-vf",
        scale_filter,
        "-vsync",
        "vfr",
        "-frames:v",
        str(frames),
        str(output_pattern),
    ]
    log(f"Skacu na cas {start:g} s a vybiram klicove snimky...", verbose)
    require_success(run_command(command), "Vyber klicovych snimku")

    selected = sorted(temp_dir.glob("frame_*.png"))
    if len(selected) < frames:
        raise RuntimeError(
            f"Nalezeno jen {len(selected)} klicovych snimku od {start:g}s, pozadovano {frames}."
        )
    for index, frame in enumerate(selected[:frames], start=1):
        size = png_size(frame)
        size_text = f"{size[0]}x{size[1]}, " if size else ""
        log(f"Vytvoren snimek {index}: {frame.name} ({size_text}{format_bytes(frame.stat().st_size)})", verbose)
    return selected


def build_gif(
    ffmpeg: str,
    temp_dir: Path,
    output_path: Path,
    frame_rate: float,
    verbose: bool = True,
) -> None:
    frame_pattern = temp_dir / "frame_%04d.png"
    palette = temp_dir / "palette.png"

    palette_command = [
        ffmpeg,
        "-hide_banner",
        "-y",
        "-framerate",
        f"{frame_rate:g}",
        "-i",
        str(frame_pattern),
        "-vf",
        "palettegen=stats_mode=diff",
        str(palette),
    ]
    log("Vytvarim GIF paletu...", verbose)
    require_success(run_command(palette_command), "Vytvoreni GIF palety")
    log(f"Paleta vytvorena: {palette.name} ({format_bytes(palette.stat().st_size)})", verbose)

    gif_command = [
        ffmpeg,
        "-hide_banner",
        "-y",
        "-framerate",
        f"{frame_rate:g}",
        "-i",
        str(frame_pattern),
        "-i",
        str(palette),
        "-lavfi",
        "paletteuse=dither=sierra2_4a",
        "-loop",
        "0",
        str(output_path),
    ]
    log(f"Skladam animovany GIF: {output_path}", verbose)
    require_success(run_command(gif_command), "Vytvoreni animovaneho GIFu")

    if not output_path.exists() or output_path.stat().st_size == 0:
        raise RuntimeError(f"GIF nebyl vytvoren: {output_path}")


def write_html_preview(
    gif_path: Path,
    frames: int,
    frame_rate: float,
    width: int,
    height: int,
    verbose: bool = True,
) -> Path:
    html_path = gif_path.with_name("anigif.html")
    delay_ms = 1000 / frame_rate
    gif_name = gif_path.name
    escaped_gif_name = html.escape(gif_name)

    content = f"""<!doctype html>
<html lang="cs">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Test animovaneho GIFu</title>
  <style>
    :root {{
      color-scheme: light dark;
      font-family: Arial, Helvetica, sans-serif;
      background: #f5f5f2;
      color: #1f2328;
    }}

    body {{
      margin: 0;
      min-height: 100vh;
      display: grid;
      place-items: center;
      padding: 32px;
      box-sizing: border-box;
    }}

    main {{
      width: min(920px, 100%);
    }}

    h1 {{
      margin: 0 0 16px;
      font-size: 28px;
      line-height: 1.2;
    }}

    .viewer {{
      background: #ffffff;
      border: 1px solid #d8d8d2;
      border-radius: 8px;
      padding: 18px;
      box-shadow: 0 12px 30px rgba(0, 0, 0, 0.08);
    }}

    img {{
      display: block;
      width: 100%;
      max-width: 640px;
      height: auto;
      margin: 0 auto;
      background: #000;
    }}

    p {{
      margin: 14px 0 0;
      color: #4c5563;
      font-size: 14px;
      line-height: 1.45;
      overflow-wrap: anywhere;
    }}

    code {{
      font-family: Consolas, Monaco, monospace;
      font-size: 13px;
    }}

    @media (prefers-color-scheme: dark) {{
      :root {{
        background: #151719;
        color: #f0f3f6;
      }}

      .viewer {{
        background: #1f2328;
        border-color: #3a4149;
        box-shadow: none;
      }}

      p {{
        color: #c6ccd4;
      }}
    }}
  </style>
</head>
<body>
  <main>
    <h1>Test animovaneho GIFu</h1>
    <div class="viewer">
      <img src="{escaped_gif_name}" alt="Animovany GIF">
      <p>Soubor: <code>{escaped_gif_name}</code></p>
      <p>Rozliseni: <code>{width}x{height}</code>, snimku: <code>{frames}</code>, rychlost: <code>{frame_rate:g} fps</code>, delay: <code>{delay_ms:.0f} ms</code></p>
      <p>Otevri tento HTML soubor v Chrome nebo Edge. Prohlizec by mel GIF prehravat opakovane.</p>
    </div>
  </main>
</body>
</html>
"""
    html_path.write_text(content, encoding="utf-8")
    log(f"HTML nahled vytvoren: {html_path}", verbose)
    return html_path


def create_anigif(config_path: Path, ffmpeg_override: str | None = None, verbose: bool = True) -> Path:
    config = load_config(config_path)
    start = non_negative_float(config, "start")
    width, height = parse_resolution(config.get("resolution"))
    frames = positive_int(config, "frames")
    frame_rate = float(config.get("frame_rate", 3))
    if frame_rate <= 0:
        raise ValueError("frame_rate musi byt vetsi nez 0.")
    delay_ms = 1000 / frame_rate

    source_dir = resolve_path(config.get("source_dir"), DEFAULT_SOURCE_DIR)
    ffmpeg = find_ffmpeg(config, ffmpeg_override)
    videos = collect_videos(source_dir, config)
    if not videos:
        raise FileNotFoundError(f"Ve slozce {source_dir} neni zadne podporovane video.")

    source = videos[0]
    output_path = source.with_suffix(".gif")
    source_info = probe_video(ffmpeg, source)

    log(f"Konfigurace: {config_path}", verbose)
    log(f"Zdrojova slozka: {source_dir}", verbose)
    log(f"Nalezeno videi: {len(videos)}", verbose)
    for index, video in enumerate(videos, start=1):
        log(f"  {index}. {video.name} ({format_bytes(video.stat().st_size)})", verbose)
    log(f"Pouzite video: {source}", verbose)
    if source_info.get("resolution") or source_info.get("duration") or source_info.get("fps"):
        log(
            "Parametry videa: "
            f"rozliseni {source_info.get('resolution', '?')}, "
            f"delka {source_info.get('duration', '?')}, "
            f"fps {source_info.get('fps', '?')}",
            verbose,
        )
    log(f"Vystupni rozliseni GIFu: {width}x{height}", verbose)
    log(f"Pocet snimku: {frames}", verbose)
    log("Zdroj snimku: klicove snimky videa; frame_rate je jen rychlost prehravani GIFu", verbose)
    log(f"Rychlost GIFu: {frame_rate:g} fps, delay mezi snimky {delay_ms:.0f} ms", verbose)
    log(f"Vystup: {output_path}", verbose)

    with tempfile.TemporaryDirectory(prefix="video_anigif_") as tmp:
        temp_dir = Path(tmp)
        log(f"Docasna slozka: {temp_dir}", verbose)
        extract_keyframes(ffmpeg, source, temp_dir, start, width, height, frames, verbose)
        build_gif(ffmpeg, temp_dir, output_path, frame_rate, verbose)

    write_html_preview(output_path, frames, frame_rate, width, height, verbose)
    log(f"Hotovy GIF: {output_path} ({format_bytes(output_path.stat().st_size)})", verbose)
    log(f"Casovani vysledku: {frames} snimku pri {frame_rate:g} fps = {delay_ms:.0f} ms mezi snimky", verbose)

    return output_path


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Vytvori animovany GIF z klicovych snimku prvniho videa.")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG), help="Cesta ke konfiguraci JSON.")
    parser.add_argument("--ffmpeg", default=None, help="Volitelna cesta k ffmpeg.")
    parser.add_argument("--quiet", action="store_true", help="Vypise jen chybu nebo finalni cestu.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    configure_output()
    args = parse_args(argv or sys.argv[1:])

    try:
        output_path = create_anigif(Path(args.config), args.ffmpeg, verbose=not args.quiet)
    except Exception as exc:
        print(f"Chyba: {exc}", file=sys.stderr)
        return 1

    print(f"Hotovo: {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
