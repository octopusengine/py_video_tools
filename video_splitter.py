from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any


BASE_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG = BASE_DIR / "video_splitter.json"
LOCAL_FFMPEG = BASE_DIR / "tools" / "ffmpeg-npm" / "node_modules" / "@ffmpeg-installer" / "win32-x64" / "ffmpeg.exe"
TEMP_DIR_NAME = "_tmp"
DEFAULT_VIDEO_EXTENSIONS = {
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


def configure_output() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def load_config(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"Config nenalezen: {path}")

    with path.open("r", encoding="utf-8") as handle:
        config = json.load(handle)

    return config


def resolve_path(value: str | None, default: Path) -> Path:
    if not value:
        return default

    path = Path(value)
    if not path.is_absolute():
        path = BASE_DIR / path
    return path


def find_ffmpeg(config: dict[str, Any]) -> Path | str:
    configured = config.get("ffmpeg")
    if configured:
        ffmpeg_path = resolve_path(str(configured), LOCAL_FFMPEG)
        if ffmpeg_path.exists():
            return ffmpeg_path
        raise FileNotFoundError(f"FFmpeg nenalezen: {ffmpeg_path}")

    if LOCAL_FFMPEG.exists():
        return LOCAL_FFMPEG

    ffmpeg_from_path = shutil.which("ffmpeg")
    if ffmpeg_from_path:
        return ffmpeg_from_path

    raise FileNotFoundError("FFmpeg nenalezen. Dopln cestu do video_splitter.json.")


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


def parse_duration(output: str) -> float:
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", output)
    if not match:
        raise ValueError("Nepodarilo se zjistit delku videa z vystupu FFmpeg.")

    hours = int(match.group(1))
    minutes = int(match.group(2))
    seconds = float(match.group(3))
    return hours * 3600 + minutes * 60 + seconds


def get_duration(ffmpeg: Path | str, input_path: Path) -> float:
    result = run_command([str(ffmpeg), "-hide_banner", "-i", str(input_path)])
    return parse_duration(result.stderr + result.stdout)


def be32(data: bytes, offset: int) -> int | None:
    if offset + 4 > len(data):
        return None
    return int.from_bytes(data[offset : offset + 4], "big")


def be64(data: bytes, offset: int) -> int | None:
    if offset + 8 > len(data):
        return None
    return int.from_bytes(data[offset : offset + 8], "big")


def fourcc(data: bytes) -> str:
    return data.decode("latin-1", errors="replace").strip("\x00 ")


def inspect_mp4_container(path: Path) -> dict[str, Any]:
    size = path.stat().st_size
    with path.open("rb") as handle:
        header = handle.read(12)
        if header[4:8] != b"ftyp":
            return {"is_mp4": False}

        result: dict[str, Any] = {
            "is_mp4": True,
            "has_moov": False,
            "has_mdat": False,
            "boxes": [],
            "error": "",
        }
        offset = 0
        while offset + 8 <= size:
            handle.seek(offset)
            box_header = handle.read(16)
            if len(box_header) < 8:
                break
            box_size = be32(box_header, 0)
            box_type = fourcc(box_header[4:8])
            header_size = 8
            if box_size == 1:
                if len(box_header) < 16:
                    result["error"] = f"neuplna hlavicka boxu {box_type} na offsetu {offset}"
                    return result
                box_size = be64(box_header, 8)
                header_size = 16
            elif box_size == 0:
                box_size = size - offset

            if not box_size or box_size < header_size:
                result["error"] = f"neplatna velikost boxu {box_type} na offsetu {offset}"
                return result
            if offset + box_size > size:
                result["error"] = f"box {box_type} na offsetu {offset} presahuje konec souboru"
                return result

            result["boxes"].append(box_type)
            if box_type == "moov":
                result["has_moov"] = True
            elif box_type == "mdat":
                result["has_mdat"] = True
            offset += int(box_size)

    return result


def validate_output_file(ffmpeg: Path | str, output_path: Path) -> None:
    diagnostics = inspect_mp4_container(output_path)
    if diagnostics.get("is_mp4"):
        boxes = diagnostics.get("boxes", [])
        box_text = ", ".join(str(box) for box in boxes[:8]) or "-"
        if len(boxes) > 8:
            box_text += ", ..."
        if diagnostics.get("error"):
            raise RuntimeError(f"Vystupni MP4 je poskozeny: {diagnostics['error']}. Boxy: {box_text}")
        if not diagnostics.get("has_moov"):
            detail = "obsahuje mdat, ale chybi moov" if diagnostics.get("has_mdat") else "chybi moov"
            raise RuntimeError(f"Vystupni MP4 neni citelny ({detail}). Boxy: {box_text}")

    duration = get_duration(ffmpeg, output_path)
    if duration <= 0:
        raise RuntimeError(f"Vystupni soubor ma neplatnou delku: {output_path.name}")


def temp_output_path(output_dir: Path, output_path: Path) -> Path:
    temp_dir = output_dir / TEMP_DIR_NAME
    temp_dir.mkdir(parents=True, exist_ok=True)
    return temp_dir / f"{output_path.stem}.partial{output_path.suffix}"


def collect_input_files(source_dir: Path, config: dict[str, Any]) -> list[Path]:
    input_files = config.get("input_files") or []
    if input_files:
        paths = []
        for item in input_files:
            path = Path(str(item))
            if not path.is_absolute():
                path = source_dir / path
            paths.append(path)
        return [path for path in paths if path.exists()]

    extensions = {
        str(ext).lower() if str(ext).startswith(".") else f".{ext}".lower()
        for ext in config.get("video_extensions", DEFAULT_VIDEO_EXTENSIONS)
    }

    return sorted(
        path
        for path in source_dir.iterdir()
        if path.is_file() and path.suffix.lower() in extensions
    )


def build_output_path(output_dir: Path, input_path: Path, index: int, width: int) -> Path:
    return output_dir / f"{input_path.stem}_{index:0{width}d}{input_path.suffix}"


def split_video(
    ffmpeg: Path | str,
    input_path: Path,
    output_dir: Path,
    parts: int,
    overwrite: bool,
    dry_run: bool,
) -> None:
    duration = get_duration(ffmpeg, input_path)
    if duration <= 0:
        raise ValueError(f"Video ma neplatnou delku: {input_path}")

    width = max(2, len(str(parts)))
    piece_length = duration / parts
    output_dir.mkdir(parents=True, exist_ok=True)

    print(f"\n{input_path.name}")
    print(f"  delka: {duration:.2f} s, casti: {parts}")

    for part_index in range(1, parts + 1):
        start = (part_index - 1) * piece_length
        length = duration - start if part_index == parts else piece_length
        output_path = build_output_path(output_dir, input_path, part_index, width)

        if output_path.exists() and not overwrite:
            try:
                validate_output_file(ffmpeg, output_path)
            except Exception as exc:
                raise RuntimeError(
                    f"Existujici vystup je poskozeny: {output_path.name}. "
                    f"Smaz ho nebo zapni overwrite ve video_splitter.json.\n{exc}"
                ) from exc
            print(f"  preskoceno, existuje: {output_path.name}")
            continue

        temp_path = temp_output_path(output_dir, output_path)
        temp_path.unlink(missing_ok=True)
        command = [
            str(ffmpeg),
            "-hide_banner",
            "-y",
            "-ss",
            f"{start:.3f}",
            "-i",
            str(input_path),
            "-t",
            f"{length:.3f}",
            "-map",
            "0",
            "-c",
            "copy",
            "-avoid_negative_ts",
            "make_zero",
            str(temp_path),
        ]

        print(f"  {part_index:0{width}d}: {start:.2f}s - {start + length:.2f}s -> {output_path.name}")
        if dry_run:
            continue

        result = run_command(command)
        if result.returncode != 0:
            temp_path.unlink(missing_ok=True)
            raise RuntimeError(
                f"FFmpeg selhal pro {input_path.name}, cast {part_index}.\n"
                f"{result.stderr or result.stdout}"
            )
        try:
            validate_output_file(ffmpeg, temp_path)
        except Exception:
            temp_path.unlink(missing_ok=True)
            raise
        temp_path.replace(output_path)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Rozdeli videa podle video_splitter.json.")
    parser.add_argument(
        "-c",
        "--config",
        default=str(DEFAULT_CONFIG),
        help="Cesta ke konfiguracnimu JSON souboru.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Jen vypise plan deleni, bez vytvareni videi.",
    )
    return parser.parse_args()


def main() -> int:
    configure_output()
    args = parse_args()
    config_path = resolve_path(args.config, DEFAULT_CONFIG)

    try:
        config = load_config(config_path)
        source_dir = resolve_path(config.get("source_dir"), BASE_DIR / "src")
        output_dir = resolve_path(config.get("output_dir"), BASE_DIR / "new")
        parts = int(config.get("parts", 2))
        overwrite = bool(config.get("overwrite", False))
        ffmpeg = find_ffmpeg(config)

        if parts < 2:
            raise ValueError("Hodnota 'parts' musi byt alespon 2.")
        if not source_dir.exists():
            raise FileNotFoundError(f"Vstupni slozka neexistuje: {source_dir}")

        videos = collect_input_files(source_dir, config)
        if not videos:
            print(f"Ve slozce nebyla nalezena zadna videa: {source_dir}")
            return 0

        print(f"Vstup: {source_dir}")
        print(f"Vystup: {output_dir}")
        print(f"FFmpeg: {ffmpeg}")

        for video_path in videos:
            split_video(ffmpeg, video_path, output_dir, parts, overwrite, args.dry_run)

        return 0
    except Exception as exc:
        print(f"Chyba: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
