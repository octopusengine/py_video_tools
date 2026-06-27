from __future__ import annotations

import argparse
import json
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path
from typing import Any

from lib.pixel_font import FONT_SCALE, draw_text, fit_text, font_text, text_size


BASE_DIR = Path(__file__).resolve().parent
DEFAULT_SETUP = BASE_DIR / "video_transform.json"
DEFAULT_SOURCE_DIR = BASE_DIR / "src"
DEFAULT_OUTPUT_DIR = BASE_DIR / "new"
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

def load_setup(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as handle:
        setup = json.load(handle)
    if not isinstance(setup, dict):
        raise ValueError(f"{path} must contain a JSON object.")
    return setup


def resolve_from_base(path_value: str | Path, base_dir: Path = BASE_DIR) -> Path:
    path = Path(path_value)
    return path if path.is_absolute() else base_dir / path


def find_ffmpeg(setup: dict[str, Any], override: str | None) -> str:
    candidates: list[Path | str] = []
    if override:
        candidates.append(override)
    if setup.get("ffmpeg"):
        candidates.append(resolve_from_base(str(setup["ffmpeg"])))
    candidates.append(LOCAL_FFMPEG)
    candidates.append("ffmpeg")

    for candidate in candidates:
        if isinstance(candidate, Path):
            if candidate.exists():
                return str(candidate)
        else:
            if shutil.which(candidate):
                return candidate

    return "ffmpeg"


def list_videos(source_dir: Path) -> list[Path]:
    if not source_dir.exists():
        raise FileNotFoundError(f"Source directory does not exist: {source_dir}")
    return sorted(
        path
        for path in source_dir.iterdir()
        if path.is_file() and path.suffix.lower() in VIDEO_EXTENSIONS
    )


def run_ffmpeg(command: list[str], timeout: float | None = None) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"ffmpeg timed out after {timeout:g} seconds") from exc


def parse_duration(text: str) -> float | None:
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    if not match:
        return None

    hours = int(match.group(1))
    minutes = int(match.group(2))
    seconds = float(match.group(3))
    return hours * 3600 + minutes * 60 + seconds


def probe_duration(ffmpeg: str, source: Path, timeout: float | None) -> float:
    completed = run_ffmpeg([ffmpeg, "-hide_banner", "-i", str(source)], timeout=timeout)
    duration = parse_duration(completed.stderr + completed.stdout)
    if duration is None or duration <= 0:
        raise RuntimeError(f"Could not read video duration: {source.name}")
    return duration


def ffmpeg_time(seconds: float) -> str:
    return f"{max(seconds, 0.0):.3f}"


def label_time(seconds: float) -> str:
    whole_seconds = int(max(seconds, 0.0))
    hours, rest = divmod(whole_seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def display_title(source: Path) -> str:
    return font_text(source.stem)


def parse_size(size: str) -> tuple[int, int]:
    match = re.fullmatch(r"(\d+)[:x](\d+)", size.strip())
    if not match:
        raise ValueError(f"Invalid size {size!r}. Use WIDTH:HEIGHT, for example 320:240.")
    return int(match.group(1)), int(match.group(2))


def read_ppm(path: Path) -> tuple[int, int, bytearray]:
    data = path.read_bytes()
    offset = 0

    def next_token() -> bytes:
        nonlocal offset
        while offset < len(data) and chr(data[offset]).isspace():
            offset += 1
        if offset < len(data) and data[offset] == ord("#"):
            while offset < len(data) and data[offset] not in (10, 13):
                offset += 1
            return next_token()

        start = offset
        while offset < len(data) and not chr(data[offset]).isspace():
            offset += 1
        return data[start:offset]

    magic = next_token()
    if magic != b"P6":
        raise ValueError(f"Unsupported PPM format in {path}")
    width = int(next_token())
    height = int(next_token())
    max_value = int(next_token())
    if max_value != 255:
        raise ValueError(f"Unsupported PPM max value {max_value} in {path}")
    while offset < len(data) and chr(data[offset]).isspace():
        offset += 1

    pixels = bytearray(data[offset:])
    expected = width * height * 3
    if len(pixels) != expected:
        raise ValueError(f"Invalid PPM pixel data in {path}")
    return width, height, pixels


def png_chunk(chunk_type: bytes, payload: bytes) -> bytes:
    checksum = zlib.crc32(chunk_type + payload) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + chunk_type + payload + struct.pack(">I", checksum)


def write_png(path: Path, width: int, height: int, pixels: bytearray) -> None:
    rows = bytearray()
    stride = width * 3
    for row in range(height):
        rows.append(0)
        start = row * stride
        rows.extend(pixels[start : start + stride])

    payload = b"".join(
        [
            b"\x89PNG\r\n\x1a\n",
            png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)),
            png_chunk(b"IDAT", zlib.compress(bytes(rows), level=6)),
            png_chunk(b"IEND", b""),
        ]
    )
    path.write_bytes(payload)


def fill_rect(
    pixels: bytearray,
    image_width: int,
    image_height: int,
    x: int,
    y: int,
    width: int,
    height: int,
    color: tuple[int, int, int],
) -> None:
    x1 = max(x, 0)
    y1 = max(y, 0)
    x2 = min(x + width, image_width)
    y2 = min(y + height, image_height)
    if x1 >= x2 or y1 >= y2:
        return

    row_bytes = bytes(color) * (x2 - x1)
    for yy in range(y1, y2):
        start = (yy * image_width + x1) * 3
        pixels[start : start + len(row_bytes)] = row_bytes


def add_header_bar(
    pixels: bytearray,
    image_width: int,
    image_height: int,
    title: str,
    scale: int,
) -> tuple[int, int, bytearray]:
    text_width, text_height = text_size("A", scale)
    bar_height = text_height + 10
    canvas = bytearray(image_width * (image_height + bar_height) * 3)
    fill_rect(canvas, image_width, image_height + bar_height, 0, 0, image_width, bar_height, (0, 0, 0))

    source_stride = image_width * 3
    target_offset = bar_height * source_stride
    canvas[target_offset : target_offset + len(pixels)] = pixels

    title = fit_text(title, image_width - 16, scale)
    title_width, title_height = text_size(title, scale)
    draw_text(
        canvas,
        image_width,
        image_height + bar_height,
        max((image_width - title_width) // 2, 8),
        max((bar_height - title_height) // 2, 0),
        title,
        scale,
        (255, 255, 255),
    )
    return image_width, image_height + bar_height, canvas


def draw_labels(
    pixels: bytearray,
    image_width: int,
    image_height: int,
    labels: list[str],
    thumb_size: tuple[int, int],
    y_offset: int,
) -> None:
    thumb_width, thumb_height = thumb_size
    scale = FONT_SCALE
    padding_x = 5
    padding_y = 3
    gap = 6

    for index, label in enumerate(labels):
        column = index % 3
        row = index // 3
        text_width, text_height = text_size(label, scale)
        box_width = text_width + padding_x * 2
        box_height = text_height + padding_y * 2
        right = (column + 1) * thumb_width
        bottom = y_offset + (row + 1) * thumb_height
        box_x = right - box_width - gap
        box_y = bottom - box_height - gap

        fill_rect(pixels, image_width, image_height, box_x, box_y, box_width, box_height, (0, 0, 0))
        draw_text(
            pixels,
            image_width,
            image_height,
            box_x + padding_x,
            box_y + padding_y,
            label,
            scale,
            (255, 255, 255),
        )


def thumbnail_times(duration: float) -> list[float]:
    return [duration * index / 10 for index in range(1, 10)]


def extract_thumbnail(
    ffmpeg: str,
    source: Path,
    target: Path,
    timestamp: float,
    size: str,
    accurate: bool,
    timeout: float | None,
) -> None:
    video_filter = (
        f"scale={size}:force_original_aspect_ratio=decrease,"
        f"pad={size}:(ow-iw)/2:(oh-ih)/2"
    )
    command = [
        ffmpeg,
        "-hide_banner",
        "-v",
        "error",
        "-nostats",
        "-y",
        "-ss",
        ffmpeg_time(timestamp),
    ]
    if not accurate:
        command.append("-noaccurate_seek")
    command.extend(
        [
            "-i",
            str(source),
            "-map",
            "0:v:0",
            "-frames:v",
            "1",
            "-an",
            "-sn",
            "-dn",
            "-vf",
            video_filter,
            str(target),
        ]
    )

    completed = run_ffmpeg(command, timeout=timeout)
    if completed.returncode != 0 or not target.exists():
        raise RuntimeError(
            f"Could not create thumbnail at {ffmpeg_time(timestamp)} s for {source.name}:\n"
            f"{completed.stderr.strip()}"
        )


def build_contact_sheet(
    ffmpeg: str,
    temp_dir: Path,
    target: Path,
    overwrite: bool,
    timeout: float | None,
    labels: list[str],
    thumb_size: tuple[int, int],
    title: str | None,
) -> None:
    needs_python_render = bool(labels or title)
    sheet_target = temp_dir / "sheet.ppm" if needs_python_render else target
    command = [
        ffmpeg,
        "-hide_banner",
        "-v",
        "error",
        "-nostats",
        "-y" if overwrite else "-n",
        "-framerate",
        "1",
        "-i",
        str(temp_dir / "thumb_%02d.png"),
        "-frames:v",
        "1",
        "-vf",
        "tile=3x3",
        str(sheet_target),
    ]
    completed = run_ffmpeg(command, timeout=timeout)
    if completed.returncode != 0 or not sheet_target.exists():
        raise RuntimeError(f"Could not create PNG {target.name}:\n{completed.stderr.strip()}")

    if needs_python_render:
        width, height, pixels = read_ppm(sheet_target)
        y_offset = 0
        if title:
            old_height = height
            width, height, pixels = add_header_bar(pixels, width, height, title, FONT_SCALE)
            y_offset = height - old_height
        if labels:
            draw_labels(pixels, width, height, labels, thumb_size, y_offset=y_offset)
        write_png(target, width, height, pixels)


def create_video_thumbnail(
    ffmpeg: str,
    source: Path,
    target: Path,
    size: str,
    overwrite: bool,
    accurate: bool,
    timeout: float | None,
    label: bool,
    title: bool,
) -> None:
    if target.exists() and not overwrite:
        print(f"SKIP {target.name} already exists")
        return

    target.parent.mkdir(parents=True, exist_ok=True)
    print(f"START {source.name}", flush=True)
    thumb_size = parse_size(size)
    duration = probe_duration(ffmpeg, source, timeout=timeout)
    times = thumbnail_times(duration)

    with tempfile.TemporaryDirectory(prefix=f"{source.stem[:32]}_", dir=target.parent) as temp_name:
        temp_dir = Path(temp_name)
        for index, timestamp in enumerate(times, start=1):
            print(
                f"  thumb {index}/9 at {ffmpeg_time(timestamp)} s",
                flush=True,
            )
            extract_thumbnail(
                ffmpeg=ffmpeg,
                source=source,
                target=temp_dir / f"thumb_{index:02d}.png",
                timestamp=timestamp,
                size=size,
                accurate=accurate,
                timeout=timeout,
            )
        print("  assembling 3x3 PNG", flush=True)
        labels = [label_time(timestamp) for timestamp in times] if label else []
        build_contact_sheet(
            ffmpeg,
            temp_dir,
            target,
            overwrite=True,
            timeout=timeout,
            labels=labels,
            thumb_size=thumb_size,
            title=display_title(source) if title else None,
        )

    print(f"OK {source.name} -> {target.name}", flush=True)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Create 3x3 PNG contact sheets from videos in the source directory."
    )
    parser.add_argument("--setup", default=str(DEFAULT_SETUP), help="Path to video_transform.json.")
    parser.add_argument("--source-dir", help="Directory with source videos. Default: setup source_dir or src.")
    parser.add_argument("--output-dir", help="Directory for PNG outputs. Default: setup output_dir or new.")
    parser.add_argument("--ffmpeg", help="Path to ffmpeg.exe.")
    parser.add_argument("--size", default="320:240", help="Single thumbnail size, width:height. Default: 320:240.")
    parser.add_argument(
        "--no-label",
        action="store_true",
        help="Do not draw HH:MM:SS labels into thumbnail corners.",
    )
    parser.add_argument(
        "--no-title",
        action="store_true",
        help="Do not draw the source filename bar above the contact sheet.",
    )
    parser.add_argument("--overwrite", action="store_true", help="Overwrite existing PNG files.")
    parser.add_argument(
        "--accurate",
        action="store_true",
        help="Seek more accurately, but slower. Default is fast keyframe seeking.",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=120,
        help="Maximum seconds for one ffmpeg step. Use 0 to disable. Default: 120.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    setup_path = resolve_from_base(args.setup)
    setup = load_setup(setup_path)

    source_dir = resolve_from_base(args.source_dir or setup.get("source_dir", DEFAULT_SOURCE_DIR))
    output_dir = resolve_from_base(args.output_dir or setup.get("output_dir", DEFAULT_OUTPUT_DIR))
    ffmpeg = find_ffmpeg(setup, args.ffmpeg)
    videos = list_videos(source_dir)
    timeout = args.timeout if args.timeout and args.timeout > 0 else None

    if not videos:
        print(f"No videos found in {source_dir}")
        return 0

    print(f"Source: {source_dir}")
    print(f"Output: {output_dir}")
    print(f"ffmpeg: {ffmpeg}")
    print(f"Videos: {len(videos)}")

    errors = 0
    for source in videos:
        target = output_dir / source.with_suffix(".png").name
        try:
            create_video_thumbnail(
                ffmpeg=ffmpeg,
                source=source,
                target=target,
                size=args.size,
                overwrite=args.overwrite,
                accurate=args.accurate,
                timeout=timeout,
                label=not args.no_label,
                title=not args.no_title,
            )
        except Exception as exc:
            errors += 1
            print(f"ERROR {source.name}: {exc}", file=sys.stderr)

    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
