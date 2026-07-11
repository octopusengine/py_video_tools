from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any


BASE_DIR = Path(__file__).resolve().parent
DEFAULT_SETUP = BASE_DIR / "video_transform.json"
TEMP_DIR_NAME = "_tmp"
MAX_4K_WIDTH = 3840
MAX_4K_HEIGHT = 2160


def load_setup(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        setup = json.load(handle)
    if not isinstance(setup, dict):
        raise ValueError(f"{path} musi obsahovat JSON objekt.")
    return setup


def setup_value(setup: dict[str, Any], key: str, default: Any) -> Any:
    return setup.get(key, default)


def resolve_from_base(path_value: str | Path, base_dir: Path) -> Path:
    path = Path(path_value)
    return path if path.is_absolute() else base_dir / path


def prefixed_sources(source_dir: Path, prefix: str) -> list[Path]:
    return sorted(
        path
        for path in source_dir.iterdir()
        if path.is_file() and path.name.startswith(prefix)
    )


def output_path_for(source: Path, output_dir: Path, prefix: str, extension: str) -> Path:
    output_name = source.name[len(prefix) :]
    if not output_name:
        output_name = source.stem[len(prefix) :] or "converted"
    return output_dir / Path(output_name).with_suffix(extension).name


def string_args(values: list[Any]) -> list[str]:
    return [str(value) for value in values]


def parse_video_dimensions(line: str) -> tuple[int, int] | None:
    match = re.search(r"\b(\d{2,5})x(\d{2,5})\b", line)
    if not match:
        return None
    return int(match.group(1)), int(match.group(2))


def configured_max_resolution(video: dict[str, Any]) -> tuple[int, int] | None:
    value = video.get("max_resolution")
    if value in {None, False, ""}:
        return None

    if isinstance(value, (int, float)) and int(value) == 4:
        return MAX_4K_WIDTH, MAX_4K_HEIGHT

    text = str(value).strip().lower()
    if text in {"source", "original", "preserve", "keep", "none", "off"}:
        return None
    if text in {"4", "4k", "uhd", "2160p"}:
        return MAX_4K_WIDTH, MAX_4K_HEIGHT

    match = re.fullmatch(r"(\d{2,5})x(\d{2,5})", text)
    if match:
        return int(match.group(1)), int(match.group(2))

    raise ValueError(
        'Neplatna hodnota video.max_resolution. Pouzij napr. "4k", "3840x2160", '
        '"source" nebo polozku vynech.'
    )


def fitted_resolution(width: int, height: int, cap: tuple[int, int]) -> tuple[int, int] | None:
    cap_long = max(cap)
    cap_short = min(cap)
    source_long = max(width, height)
    source_short = min(width, height)
    if source_long <= cap_long and source_short <= cap_short:
        return None

    scale = min(cap_long / source_long, cap_short / source_short)
    target_width = max(2, int(width * scale) // 2 * 2)
    target_height = max(2, int(height * scale) // 2 * 2)
    return target_width, target_height


def planned_video_resolution(setup: dict[str, Any], source_info: dict[str, Any] | None) -> tuple[int, int] | None:
    video = setup_value(setup, "video", {})
    cap = configured_max_resolution(video)
    dimensions = source_info.get("dimensions") if source_info else None
    if not cap or not dimensions:
        return None
    return fitted_resolution(dimensions[0], dimensions[1], cap)


def build_ffmpeg_command(
    source: Path,
    target: Path,
    setup: dict[str, Any],
    source_info: dict[str, Any] | None = None,
) -> list[str]:
    video = setup_value(setup, "video", {})
    audio = setup_value(setup, "audio", {})
    container = setup_value(setup, "container", {})
    overwrite = bool(setup_value(setup, "overwrite", False))

    command = [
        str(setup_value(setup, "ffmpeg", "ffmpeg")),
        "-hide_banner",
        "-v",
        "error",
        "-nostats",
        "-progress",
        "pipe:1",
        "-y" if overwrite else "-n",
        "-i",
        str(source),
        "-map",
        "0:v:0",
        "-map",
        "0:a:0?",
        "-sn",
        "-c:v",
        str(video.get("codec", "libx264")),
        "-preset",
        str(video.get("preset", "medium")),
        "-crf",
        str(video.get("crf", 20)),
        "-pix_fmt",
        str(video.get("pixel_format", "yuv420p")),
        "-c:a",
        str(audio.get("codec", "aac")),
        "-b:a",
        str(audio.get("bitrate", "160k")),
        "-ac",
        str(audio.get("channels", 2)),
        "-ar",
        str(audio.get("sample_rate", 44100)),
    ]

    target_resolution = planned_video_resolution(setup, source_info)
    if target_resolution:
        command.extend(["-vf", f"scale={target_resolution[0]}:{target_resolution[1]}"])
    if video.get("profile"):
        command.extend(["-profile:v", str(video["profile"])])
    command.extend(string_args(video.get("extra_args", [])))
    command.extend(string_args(audio.get("extra_args", [])))
    if container.get("movflags"):
        command.extend(["-movflags", str(container["movflags"])])
    command.extend(string_args(container.get("extra_args", [])))
    command.append(str(target))
    return command


def make_temp_source(source: Path, temp_dir: Path) -> tuple[Path, bool]:
    temp_source = temp_dir / f"input_{uuid.uuid4().hex}{source.suffix.lower()}"
    try:
        os.link(source, temp_source)
        return temp_source, True
    except OSError:
        shutil.copy2(source, temp_source)
        return temp_source, False


def cleanup_temp_file(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def human_size(size: int) -> str:
    units = ("B", "KB", "MB", "GB", "TB")
    value = float(size)
    for unit in units:
        if value < 1024 or unit == units[-1]:
            return f"{value:.2f} {unit}" if unit != "B" else f"{size} B"
        value /= 1024
    return f"{size} B"


def parse_ffmpeg_duration(text: str) -> float | None:
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    if not match:
        return None
    return int(match.group(1)) * 3600 + int(match.group(2)) * 60 + float(match.group(3))


def probe_media_info(ffmpeg_name: str, path: Path) -> dict[str, Any]:
    completed = subprocess.run(
        [ffmpeg_name, "-hide_banner", "-i", str(path)],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    text = completed.stderr + completed.stdout
    video_line = next((line.strip() for line in text.splitlines() if "Video:" in line), "")
    audio_line = next((line.strip() for line in text.splitlines() if "Audio:" in line), "")
    return {
        "duration": parse_ffmpeg_duration(text),
        "video": media_stream_summary(video_line, "Video"),
        "dimensions": parse_video_dimensions(video_line),
        "audio": media_stream_summary(audio_line, "Audio"),
    }


def media_stream_summary(line: str, kind: str) -> str:
    if not line:
        return f"{kind.lower()}: -"

    marker = f"{kind}:"
    payload = line.split(marker, 1)[1] if marker in line else line
    parts = [part.strip() for part in payload.split(",") if part.strip()]
    codec = parts[0] if parts else "-"

    if kind == "Video":
        dimensions = parse_video_dimensions(payload)
        resolution = f"{dimensions[0]}x{dimensions[1]}" if dimensions else "-"
        fps = next((match.group(1) for part in parts if (match := re.search(r"(\d+(?:\.\d+)?)\s*fps\b", part))), "")
        fps_text = f", {fps} fps" if fps else ""
        return f"video: {codec}, {resolution}{fps_text}"

    sample_rate = next((match.group(1) for part in parts if (match := re.search(r"(\d+)\s*Hz\b", part))), "")
    channels = next(
        (
            part
            for part in parts
            if part in {"mono", "stereo"} or re.search(r"\b\d+(?:\.\d+)?\s*channels\b", part)
        ),
        "",
    )
    bitrate = next((match.group(1) for part in parts if (match := re.search(r"(\d+\s*kb/s)\b", part))), "")
    details = ", ".join(value for value in (sample_rate and f"{sample_rate} Hz", channels, bitrate) if value)
    return f"audio: {codec}" + (f", {details}" if details else "")


def planned_result_summary(
    target: Path,
    setup: dict[str, Any],
    source_info: dict[str, Any] | None = None,
) -> tuple[str, str]:
    video = setup_value(setup, "video", {})
    audio = setup_value(setup, "audio", {})
    container = setup_value(setup, "container", {})
    overwrite = "ano" if bool(setup_value(setup, "overwrite", False)) else "ne"
    target_resolution = planned_video_resolution(setup, source_info)
    if target_resolution:
        image_text = f"obraz zmensit na {target_resolution[0]}x{target_resolution[1]}"
    elif configured_max_resolution(video):
        image_text = "obraz jako zdroj, max 4K"
    else:
        image_text = "obraz jako zdroj"
    line1 = f"Vysledek: {target.name} | {image_text} | prepsat: {overwrite}"
    line2 = (
        "  video: "
        f"{video.get('codec', 'libx264')}, crf {video.get('crf', 20)}, "
        f"{video.get('preset', 'medium')}, {video.get('pixel_format', 'yuv420p')} | "
        f"audio: {audio.get('codec', 'aac')}, {audio.get('bitrate', '160k')}, "
        f"{audio.get('channels', 2)}ch, {audio.get('sample_rate', 44100)} Hz"
    )
    if container.get("movflags"):
        line2 += f" | {container['movflags']}"
    return line1, line2


def print_conversion_info(source: Path, target: Path, setup: dict[str, Any], info: dict[str, Any]) -> None:
    duration = info.get("duration")
    duration_text = format_time(duration) if duration else "??:??:??"
    print(f"Zdroj: {source.name} | {human_size(source.stat().st_size)} | {duration_text}")
    print(f"  {info.get('video', 'video: -')} | {info.get('audio', 'audio: -')}")
    for line in planned_result_summary(target, setup, info):
        print(line)


def print_actual_result_info(ffmpeg_name: str, target: Path) -> None:
    info = probe_media_info(ffmpeg_name, target)
    duration = info.get("duration")
    duration_text = format_time(duration) if duration else "??:??:??"
    print(f"Vysledek hotovo: {target.name} | {human_size(target.stat().st_size)} | {duration_text}")
    print(f"  {info.get('video', 'video: -')} | {info.get('audio', 'audio: -')}")


def free_bytes(path: Path) -> int:
    usage = shutil.disk_usage(path)
    return usage.free


def required_free_bytes(source: Path, setup: dict[str, Any]) -> int:
    video = setup_value(setup, "video", {})
    try:
        crf = int(video.get("crf", 23))
    except (TypeError, ValueError):
        crf = 23

    if crf <= 20:
        multiplier = 2.8
    elif crf <= 23:
        multiplier = 2.0
    elif crf <= 26:
        multiplier = 1.4
    else:
        multiplier = 1.1
    return int(source.stat().st_size * multiplier + 128 * 1024 * 1024)


def has_enough_space(source: Path, target_dir: Path, setup: dict[str, Any]) -> bool:
    available = free_bytes(target_dir)
    required = required_free_bytes(source, setup)
    if available >= required:
        return True
    print(
        "CHYBA: malo mista na disku pro prevod "
        f"{source.name}. Volne {human_size(available)}, doporuceno alespon {human_size(required)}.",
        file=sys.stderr,
    )
    print(
        "Tip: uvolni misto, smaz stare soubory v new/_tmp po ukonceni beziciho ffmpeg, "
        "nebo pouzij setup2.json / vyssi CRF pro mensi soubory.",
        file=sys.stderr,
    )
    return False


def ffmpeg_self_test(ffmpeg_name: str, output_dir: Path) -> bool:
    temp_dir = output_dir / TEMP_DIR_NAME
    temp_dir.mkdir(parents=True, exist_ok=True)
    test_target = temp_dir / "_ffmpeg_selftest.mp4"
    command = [
        ffmpeg_name,
        "-hide_banner",
        "-v",
        "error",
        "-nostats",
        "-progress",
        "pipe:1",
        "-y",
        "-f",
        "lavfi",
        "-i",
        "testsrc=duration=0.2:size=160x90:rate=10",
        "-f",
        "lavfi",
        "-i",
        "anullsrc=channel_layout=stereo:sample_rate=44100",
        "-shortest",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        str(test_target),
    ]
    completed = subprocess.run(
        command,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    test_target.unlink(missing_ok=True)
    if completed.returncode == 0:
        return True

    print(
        "CHYBA: ffmpeg self-test selhal. Aktualni ffmpeg pravdepodobne pada "
        f"(navratovy kod {completed.returncode}).",
        file=sys.stderr,
    )
    if completed.returncode in {-1073741819, 3221225477}:
        print(
            "Kod odpovida Windows padu 0xC0000005. Vymen ffmpeg.exe za funkcni build "
            "a nastav jeho cestu ve video_transform.json v polozce \"ffmpeg\".",
            file=sys.stderr,
        )
    if completed.stderr.strip():
        print(completed.stderr.strip(), file=sys.stderr)
    return False


def be32(data: bytes, offset: int) -> int | None:
    if offset + 4 > len(data):
        return None
    return int.from_bytes(data[offset : offset + 4], "big")


def be64(data: bytes, offset: int) -> int | None:
    if offset + 8 > len(data):
        return None
    return int.from_bytes(data[offset : offset + 8], "big")


def le32(data: bytes, offset: int) -> int | None:
    if offset + 4 > len(data):
        return None
    return int.from_bytes(data[offset : offset + 4], "little")


def fourcc(data: bytes) -> str:
    return data.decode("latin-1", errors="replace").strip("\x00 ")


def iter_mp4_boxes(data: bytes) -> list[tuple[str, bytes]]:
    boxes: list[tuple[str, bytes]] = []
    offset = 0
    while offset + 8 <= len(data):
        size = be32(data, offset)
        box_type = fourcc(data[offset + 4 : offset + 8])
        header_size = 8
        if size == 1:
            size = be64(data, offset + 8)
            header_size = 16
        elif size == 0:
            size = len(data) - offset
        if not size or size < header_size or offset + size > len(data):
            break
        boxes.append((box_type, data[offset + header_size : offset + size]))
        offset += size
    return boxes


def find_mp4_child(data: bytes, name: str) -> bytes | None:
    for box_type, payload in iter_mp4_boxes(data):
        if box_type == name:
            return payload
    return None


def mp4_duration_seconds(path: Path) -> float | None:
    size = path.stat().st_size
    with path.open("rb") as handle:
        offset = 0
        while offset + 8 <= size:
            handle.seek(offset)
            header = handle.read(16)
            box_size = be32(header, 0)
            box_type = fourcc(header[4:8])
            header_size = 8
            if box_size == 1:
                box_size = be64(header, 8)
                header_size = 16
            elif box_size == 0:
                box_size = size - offset
            if not box_size or box_size < header_size:
                return None
            if box_type == "moov" and box_size - header_size <= 64 * 1024 * 1024:
                payload = handle.read(int(box_size - header_size))
                mvhd = find_mp4_child(payload, "mvhd")
                if not mvhd:
                    return None
                version = mvhd[0]
                timescale_offset = 20 if version == 1 else 12
                duration_offset = 24 if version == 1 else 16
                timescale = be32(mvhd, timescale_offset)
                duration = be64(mvhd, duration_offset) if version == 1 else be32(mvhd, duration_offset)
                if timescale and duration:
                    return duration / timescale
                return None
            offset += int(box_size)
    return None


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
                result["error"] = (
                    f"box {box_type} na offsetu {offset} presahuje konec souboru "
                    f"({human_size(int(box_size))} > zbyva {human_size(size - offset)})"
                )
                return result

            result["boxes"].append(box_type)
            if box_type == "moov":
                result["has_moov"] = True
            elif box_type == "mdat":
                result["has_mdat"] = True
            offset += int(box_size)

    return result


def validate_source_container(source: Path) -> bool:
    diagnostics = inspect_mp4_container(source)
    if not diagnostics.get("is_mp4"):
        return True

    boxes = diagnostics.get("boxes", [])
    box_text = ", ".join(str(box) for box in boxes[:8]) or "-"
    if len(boxes) > 8:
        box_text += ", ..."

    if diagnostics.get("error"):
        print(f"CHYBA: MP4 kontejner {source.name} je poskozeny: {diagnostics['error']}.", file=sys.stderr)
        print(f"  Nalezene top-level boxy: {box_text}", file=sys.stderr)
        print("Tip: zkopiruj/stahni/exportuj zdrojove video znovu a spust prevod nad novou kopii.", file=sys.stderr)
        return False

    if not diagnostics.get("has_moov"):
        print(f"CHYBA: MP4 soubor {source.name} neobsahuje moov atom.", file=sys.stderr)
        print(f"  Nalezene top-level boxy: {box_text}", file=sys.stderr)
        if diagnostics.get("has_mdat"):
            print(
                "  Video data v souboru jsou, ale chybi metadata nutna pro cteni stop, delky a indexu.",
                file=sys.stderr,
            )
        print(
            "Tip: soubor je pravdepodobne nedokonceny nebo poskozeny. "
            "Ziskej zdroj znovu; bez moov atomu ho FFmpeg bezne neumi prevest.",
            file=sys.stderr,
        )
        return False

    return True


def avi_duration_seconds(path: Path) -> float | None:
    with path.open("rb") as handle:
        data = handle.read(16 * 1024 * 1024)
    if data[:4] != b"RIFF" or data[8:12] != b"AVI ":
        return None

    offset = 12
    while offset + 8 <= len(data):
        chunk_id = fourcc(data[offset : offset + 4])
        chunk_size = le32(data, offset + 4)
        if chunk_size is None:
            return None
        payload_start = offset + 8
        payload_end = min(payload_start + chunk_size, len(data))
        payload = data[payload_start:payload_end]
        if chunk_id == "LIST" and payload[:4] == b"hdrl":
            sub_offset = 4
            while sub_offset + 8 <= len(payload):
                sub_id = fourcc(payload[sub_offset : sub_offset + 4])
                sub_size = le32(payload, sub_offset + 4)
                if sub_size is None:
                    return None
                sub_payload_start = sub_offset + 8
                sub_payload_end = min(sub_payload_start + sub_size, len(payload))
                sub_payload = payload[sub_payload_start:sub_payload_end]
                if sub_id == "avih" and len(sub_payload) >= 20:
                    microsec_per_frame = le32(sub_payload, 0)
                    total_frames = le32(sub_payload, 16)
                    if microsec_per_frame and total_frames:
                        return total_frames * microsec_per_frame / 1_000_000
                sub_offset = sub_payload_end + (sub_size % 2)
        offset = payload_end + (chunk_size % 2)
    return None


def media_duration_seconds(path: Path) -> float | None:
    with path.open("rb") as handle:
        header = handle.read(12)
    if header[4:8] == b"ftyp":
        return mp4_duration_seconds(path)
    if header[:4] == b"RIFF" and header[8:12] == b"AVI ":
        return avi_duration_seconds(path)
    return None


def format_time(seconds: float) -> str:
    whole = int(seconds)
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def progress_bar(percent: float, width: int = 24) -> str:
    done = max(0, min(width, round(width * percent / 100)))
    return "[" + "#" * done + "." * (width - done) + "]"


def progress_line(source_name: str, out_seconds: float, total_seconds: float | None) -> str:
    if total_seconds:
        percent = min(100.0, max(0.0, out_seconds / total_seconds * 100))
        return (
            f"\r{source_name[:34]:34} "
            f"{progress_bar(percent)} {percent:6.2f}% "
            f"{format_time(out_seconds)} / {format_time(total_seconds)}"
        )
    return f"\r{source_name[:34]:34} zpracovano {format_time(out_seconds)}"


def print_ffmpeg_progress(process: subprocess.Popen[str], source_name: str, total_seconds: float | None) -> int:
    last_print = 0.0
    out_seconds = 0.0
    assert process.stdout is not None
    print(progress_line(source_name, out_seconds, total_seconds), end="", flush=True)
    for raw_line in process.stdout:
        line = raw_line.strip()
        if not line:
            continue
        if "=" not in line:
            print(f"\nffmpeg: {line}", flush=True)
            continue
        key, value = line.split("=", 1)
        if key in {"out_time_ms", "out_time_us"}:
            try:
                out_seconds = int(value) / 1_000_000
            except ValueError:
                continue
        elif key == "out_time":
            parts = value.split(":")
            if len(parts) == 3:
                try:
                    out_seconds = int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
                except ValueError:
                    pass
        elif key == "progress" and value == "end" and total_seconds:
            out_seconds = total_seconds

        now = time.monotonic()
        if now - last_print >= 0.25 or (key == "progress" and value == "end"):
            print(progress_line(source_name, out_seconds, total_seconds), end="", flush=True)
            last_print = now

    return process.wait()


def convert_one(source: Path, target: Path, setup: dict[str, Any], dry_run: bool) -> bool:
    ffmpeg_name = str(setup_value(setup, "ffmpeg", "ffmpeg"))
    source_info = probe_media_info(ffmpeg_name, source)
    print_conversion_info(source, target, setup, source_info)

    if target.exists() and not bool(setup_value(setup, "overwrite", False)):
        print(f"PRESKOCENO: {source.name} -> {target.name} (cil uz existuje)")
        print_actual_result_info(ffmpeg_name, target)
        return True

    if not dry_run:
        sys.stdout.flush()
        if not validate_source_container(source):
            return False

    temp_dir = target.parent / TEMP_DIR_NAME
    temp_dir.mkdir(parents=True, exist_ok=True)
    temp_source = temp_dir / f"dry_input{source.suffix.lower()}"
    command = build_ffmpeg_command(temp_source, target, setup, source_info)
    print(f"KONVERZE: {source.name} -> {target.name}")
    if dry_run:
        print("  " + subprocess.list2cmdline(command))
        return True

    if not has_enough_space(source, target.parent, setup):
        return False

    total_seconds = media_duration_seconds(source) or source_info.get("duration")
    temp_source, used_hardlink = make_temp_source(source, temp_dir)
    command = build_ffmpeg_command(temp_source, target, setup, source_info)
    process: subprocess.Popen[str] | None = None
    try:
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        return_code = print_ffmpeg_progress(process, source.name, total_seconds)
    except KeyboardInterrupt:
        print("\nPRERUSENO: ukoncuji ffmpeg a mazu nedokonceny vystup...", flush=True)
        if process is not None:
            try:
                process.terminate()
                process.wait(timeout=10)
            except Exception:
                try:
                    process.kill()
                except Exception:
                    pass
        if target.exists():
            target.unlink()
        cleanup_temp_file(temp_source)
        raise
    print()
    if return_code != 0:
        print(f"CHYBA: ffmpeg vratil kod {return_code} pro {source.name}", file=sys.stderr)
        cleanup_temp_file(temp_source)
        return False
    cleanup_temp_file(temp_source)
    if not used_hardlink:
        print("POZNAMKA: vstup byl docasne zkopirovan, protoze hardlink nesel vytvorit.")
    print_actual_result_info(ffmpeg_name, target)
    return True


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Prevede soubory podle input_prefix z nastavovaciho JSONu do MP4 + H.264/AVC + AAC "
            "a ulozi je bez tohoto prefixu. Prazdny input_prefix zpracuje vsechny soubory."
        )
    )
    parser.add_argument(
        "setup",
        nargs="?",
        default=str(DEFAULT_SETUP),
        help="Cesta k nastaveni JSON. Vychozi je video_transform.json.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Jen vypise, co by se prevadelo; nic nespousti.",
    )
    parser.add_argument(
        "--skip-self-test",
        action="store_true",
        help="Preskoci uvodni test ffmpeg. Pouzij jen pokud vis, ze ffmpeg funguje.",
    )
    parser.add_argument(
        "--self-test-only",
        action="store_true",
        help="Jen overi, ze nakonfigurovany ffmpeg funguje, a skonci.",
    )
    args = parser.parse_args()

    setup_path = Path(args.setup)
    if not setup_path.is_absolute():
        setup_path = BASE_DIR / setup_path
    setup = load_setup(setup_path)
    config_base_dir = setup_path.parent
    source_dir = resolve_from_base(setup_value(setup, "source_dir", "src"), config_base_dir)
    output_dir = resolve_from_base(setup_value(setup, "output_dir", "new"), config_base_dir)
    if "input_prefix" not in setup:
        print('CHYBA: v nastaveni chybi povinna polozka "input_prefix".', file=sys.stderr)
        return 1
    prefix = str(setup["input_prefix"])
    extension = str(setup_value(setup, "output_extension", ".mp4"))
    ffmpeg_name = str(setup_value(setup, "ffmpeg", "ffmpeg"))
    ffmpeg_path = resolve_from_base(ffmpeg_name, config_base_dir) if any(mark in ffmpeg_name for mark in ("\\", "/")) else Path(ffmpeg_name)
    ffmpeg_command = str(ffmpeg_path)

    if not source_dir.exists():
        print(f"CHYBA: slozka {source_dir} neexistuje.", file=sys.stderr)
        return 1
    if not shutil.which(ffmpeg_command):
        print(f"CHYBA: {ffmpeg_command} neni dostupny.", file=sys.stderr)
        return 1
    output_dir.mkdir(parents=True, exist_ok=True)
    setup["ffmpeg"] = ffmpeg_command
    print(f"Nastaveni: {setup_path}")
    print(f"FFmpeg: {ffmpeg_command}")
    print(f"Prefix vstupu: {prefix!r}" if prefix else "Prefix vstupu: prazdny (vsechny soubory)")
    if args.self_test_only:
        if ffmpeg_self_test(ffmpeg_command, output_dir):
            print("OK: ffmpeg self-test prosel.")
            return 0
        return 1
    if not args.dry_run and not args.skip_self_test and not ffmpeg_self_test(ffmpeg_command, output_dir):
        return 1

    sources = prefixed_sources(source_dir, prefix)
    if not sources:
        pattern = source_dir / (prefix + "*") if prefix else source_dir / "*"
        print(f"Nenalezeny zadne soubory {pattern} podle input_prefix v nastaveni.")
        return 0

    ok = True
    for source in sources:
        target = output_path_for(source, output_dir, prefix, extension)
        ok = convert_one(source, target, setup, args.dry_run) and ok
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
