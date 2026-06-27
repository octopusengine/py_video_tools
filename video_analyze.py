from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import shutil
import subprocess
from datetime import datetime
from fractions import Fraction
from pathlib import Path
from typing import Any


SRC_DIR = Path("src")
REPORT_FILE = Path("report.txt")
SEPARATOR = "------------------------------------------"
FFPROBE_TIMEOUT_SECONDS = 30
FULL_HASH_LIMIT_BYTES = 128 * 1024 * 1024
QUICK_HASH_CHUNK_BYTES = 2 * 1024 * 1024
USE_FFPROBE = os.environ.get("ANALYZE_USE_FFPROBE") == "1"


def human_size(size: int) -> str:
    units = ("B", "KB", "MB", "GB", "TB")
    value = float(size)
    for unit in units:
        if value < 1024 or unit == units[-1]:
            return f"{value:.2f} {unit}" if unit != "B" else f"{size} B"
        value /= 1024
    return f"{size} B"


def format_seconds(value: Any) -> str | None:
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return None

    whole = int(seconds)
    millis = int(round((seconds - whole) * 1000))
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}.{millis:03d} ({seconds:.3f} s)"


def format_ratio(value: Any) -> str | None:
    if not value or value == "0/0":
        return None
    try:
        fraction = Fraction(str(value))
    except (ValueError, ZeroDivisionError):
        return str(value)
    return f"{float(fraction):.3f} ({fraction})"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def file_signature(path: Path) -> str:
    with path.open("rb") as handle:
        data = handle.read(32)
    hex_bytes = " ".join(f"{byte:02x}" for byte in data)
    ascii_preview = "".join(chr(byte) if 32 <= byte <= 126 else "." for byte in data)
    return f"{hex_bytes}  |{ascii_preview}|"


def fingerprint_file(path: Path, size: int) -> str:
    if size <= FULL_HASH_LIMIT_BYTES:
        return f"sha256: {sha256_file(path)}"

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        first = handle.read(QUICK_HASH_CHUNK_BYTES)
        handle.seek(max(size - QUICK_HASH_CHUNK_BYTES, 0))
        last = handle.read(QUICK_HASH_CHUNK_BYTES)
    digest.update(first)
    digest.update(last)
    return (
        "rychly otisk sha256 zacatek+konec: "
        f"{digest.hexdigest()} "
        f"(plny hash preskocen, soubor je vetsi nez {human_size(FULL_HASH_LIMIT_BYTES)})"
    )


def be32(data: bytes, offset: int) -> int | None:
    if offset + 4 > len(data):
        return None
    return int.from_bytes(data[offset : offset + 4], "big")


def be64(data: bytes, offset: int) -> int | None:
    if offset + 8 > len(data):
        return None
    return int.from_bytes(data[offset : offset + 8], "big")


def be16(data: bytes, offset: int) -> int | None:
    if offset + 2 > len(data):
        return None
    return int.from_bytes(data[offset : offset + 2], "big")


def le16(data: bytes, offset: int) -> int | None:
    if offset + 2 > len(data):
        return None
    return int.from_bytes(data[offset : offset + 2], "little")


def le32(data: bytes, offset: int, signed: bool = False) -> int | None:
    if offset + 4 > len(data):
        return None
    return int.from_bytes(data[offset : offset + 4], "little", signed=signed)


def fourcc(data: bytes) -> str:
    return data.decode("latin-1", errors="replace").strip("\x00 ")


def iter_mp4_boxes(data: bytes) -> list[tuple[str, int, int, bytes]]:
    boxes: list[tuple[str, int, int, bytes]] = []
    offset = 0
    while offset + 8 <= len(data):
        size = be32(data, offset)
        box_type = fourcc(data[offset + 4 : offset + 8])
        header_size = 8
        if size == 1:
            large_size = be64(data, offset + 8)
            if large_size is None:
                break
            size = large_size
            header_size = 16
        elif size == 0:
            size = len(data) - offset
        if not size or size < header_size or offset + size > len(data):
            break
        payload_start = offset + header_size
        boxes.append((box_type, offset, size, data[payload_start : offset + size]))
        offset += size
    return boxes


def find_mp4_child(data: bytes, name: str) -> bytes | None:
    for box_type, _offset, _size, payload in iter_mp4_boxes(data):
        if box_type == name:
            return payload
    return None


def parse_mp4_track(trak: bytes) -> dict[str, Any]:
    result: dict[str, Any] = {}
    tkhd = find_mp4_child(trak, "tkhd")
    if tkhd and len(tkhd) >= 84:
        version = tkhd[0]
        width_offset = 88 if version == 1 else 76
        width = be32(tkhd, width_offset)
        height = be32(tkhd, width_offset + 4)
        if width is not None and height is not None:
            result["width"] = width / 65536
            result["height"] = height / 65536

    mdia = find_mp4_child(trak, "mdia")
    if mdia:
        hdlr = find_mp4_child(mdia, "hdlr")
        if hdlr and len(hdlr) >= 12:
            handler = fourcc(hdlr[8:12])
            result["type"] = {"vide": "video", "soun": "audio", "subt": "subtitle"}.get(handler, handler)

        minf = find_mp4_child(mdia, "minf")
        stbl = find_mp4_child(minf, "stbl") if minf else None
        stsd = find_mp4_child(stbl, "stsd") if stbl else None
        if stsd and len(stsd) >= 16:
            entry_size = be32(stsd, 8)
            codec = fourcc(stsd[12:16])
            if entry_size:
                result["codec"] = codec
                if result.get("type") == "video" and len(stsd) >= 40:
                    result["sample_width"] = be32(b"\x00\x00" + stsd[40:42], 0)
                    result["sample_height"] = be32(b"\x00\x00" + stsd[42:44], 0)
                if result.get("type") == "audio" and len(stsd) >= 44:
                    result["channels"] = be16(stsd, 32)
                    result["bits_per_sample"] = be16(stsd, 34)
                    sample_rate = be32(stsd, 40)
                    if sample_rate:
                        result["sample_rate"] = sample_rate / 65536
    return result


def parse_mp4_fallback(path: Path) -> list[str]:
    size = path.stat().st_size
    boxes_summary: list[str] = []
    moov_payload: bytes | None = None
    ftyp_payload: bytes | None = None

    with path.open("rb") as handle:
        offset = 0
        while offset + 8 <= size:
            handle.seek(offset)
            header = handle.read(16)
            box_size = be32(header, 0)
            box_type = fourcc(header[4:8])
            header_size = 8
            if box_size == 1:
                large_size = be64(header, 8)
                if large_size is None:
                    break
                box_size = large_size
                header_size = 16
            elif box_size == 0:
                box_size = size - offset
            if not box_size or box_size < header_size:
                break
            boxes_summary.append(f"{box_type} ({human_size(int(box_size))})")
            if box_type in {"ftyp", "moov"} and box_size - header_size <= 64 * 1024 * 1024:
                handle.seek(offset + header_size)
                payload = handle.read(int(box_size - header_size))
                if box_type == "ftyp":
                    ftyp_payload = payload
                if box_type == "moov":
                    moov_payload = payload
            offset += int(box_size)

    lines = ["Parser MP4"]
    if ftyp_payload and len(ftyp_payload) >= 8:
        major = fourcc(ftyp_payload[:4])
        minor = be32(ftyp_payload, 4)
        brands = [fourcc(ftyp_payload[index : index + 4]) for index in range(8, len(ftyp_payload), 4)]
        lines.append(f"  znacka kontejneru: {major}, minor version {minor}, kompatibilni: {', '.join(brands)}")
    if boxes_summary:
        lines.append(f"  top-level boxy: {', '.join(boxes_summary)}")
    if not moov_payload:
        lines.append("  moov metadata box nenalezen nebo je prilis velky; rozliseni z MP4 parseru nelze zjistit")
        return lines

    mvhd = find_mp4_child(moov_payload, "mvhd")
    if mvhd:
        version = mvhd[0]
        timescale_offset = 20 if version == 1 else 12
        duration_offset = 24 if version == 1 else 16
        timescale = be32(mvhd, timescale_offset)
        duration = be64(mvhd, duration_offset) if version == 1 else be32(mvhd, duration_offset)
        if timescale and duration:
            lines.append(f"  delka podle mvhd: {format_seconds(duration / timescale)}")

    tracks = [payload for box_type, _offset, _size, payload in iter_mp4_boxes(moov_payload) if box_type == "trak"]
    for index, trak in enumerate(tracks, start=1):
        track = parse_mp4_track(trak)
        stream_type = track.get("type", "neznamy")
        lines.append(f"  stream #{index}: {stream_type}")
        append_if_present(lines, "    codec/sample entry", track.get("codec"))
        if track.get("width") and track.get("height"):
            lines.append(f"    rozliseni podle tkhd: {track['width']:.0f} x {track['height']:.0f}")
        if track.get("sample_width") and track.get("sample_height"):
            lines.append(f"    rozliseni podle stsd: {track['sample_width']} x {track['sample_height']}")
        append_if_present(lines, "    kanaly", track.get("channels"))
        append_if_present(lines, "    vzorkovaci frekvence", track.get("sample_rate"))
        append_if_present(lines, "    bits per sample", track.get("bits_per_sample"))
    return lines


def iter_avi_chunks(data: bytes, start: int = 12, end: int | None = None) -> list[tuple[str, int, int, bytes]]:
    chunks: list[tuple[str, int, int, bytes]] = []
    offset = start
    end = len(data) if end is None else end
    while offset + 8 <= end:
        chunk_id = fourcc(data[offset : offset + 4])
        chunk_size = le32(data, offset + 4)
        if chunk_size is None:
            break
        payload_start = offset + 8
        payload_end = min(payload_start + chunk_size, end)
        payload = data[payload_start:payload_end]
        chunks.append((chunk_id, offset, chunk_size, payload))
        offset = payload_end + (chunk_size % 2)
    return chunks


def parse_avi_stream(strl_payload: bytes) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for chunk_id, _offset, _size, payload in iter_avi_chunks(b"RIFFxxxxAVI " + strl_payload):
        if chunk_id == "strh" and len(payload) >= 56:
            stream_type = fourcc(payload[0:4])
            result["type"] = {"vids": "video", "auds": "audio", "txts": "subtitle"}.get(stream_type, stream_type)
            result["handler"] = fourcc(payload[4:8])
            scale = le32(payload, 20)
            rate = le32(payload, 24)
            length = le32(payload, 32)
            if scale and rate:
                result["fps_or_rate"] = rate / scale
            if scale and rate and length and result.get("type") == "video":
                result["duration"] = length * scale / rate
        if chunk_id == "strf":
            if result.get("type") == "video" and len(payload) >= 24:
                result["width"] = le32(payload, 4, signed=True)
                result["height"] = abs(le32(payload, 8, signed=True) or 0)
                result["bits_per_pixel"] = le16(payload, 14)
                result["compression"] = fourcc(payload[16:20])
                result["image_size"] = le32(payload, 20)
            if result.get("type") == "audio" and len(payload) >= 16:
                result["format_tag"] = le16(payload, 0)
                result["channels"] = le16(payload, 2)
                result["sample_rate"] = le32(payload, 4)
                result["avg_bytes_per_sec"] = le32(payload, 8)
                result["block_align"] = le16(payload, 12)
                result["bits_per_sample"] = le16(payload, 14)
    return result


def parse_avi_fallback(path: Path) -> list[str]:
    with path.open("rb") as handle:
        data = handle.read(16 * 1024 * 1024)

    lines = ["Parser AVI"]
    if data[:4] != b"RIFF" or data[8:12] != b"AVI ":
        lines.append("  hlavicka RIFF/AVI nenalezena")
        return lines

    riff_size = le32(data, 4)
    append_if_present(lines, "  RIFF deklarovana velikost", human_size(riff_size) if riff_size else None)

    stream_payloads: list[bytes] = []
    for chunk_id, _offset, _size, payload in iter_avi_chunks(data):
        if chunk_id == "LIST" and len(payload) >= 4:
            list_type = fourcc(payload[:4])
            if list_type == "hdrl":
                for sub_id, _sub_offset, _sub_size, sub_payload in iter_avi_chunks(b"RIFFxxxxAVI " + payload[4:]):
                    if sub_id == "avih" and len(sub_payload) >= 40:
                        microsec = le32(sub_payload, 0)
                        total_frames = le32(sub_payload, 16)
                        streams = le32(sub_payload, 24)
                        width = le32(sub_payload, 32)
                        height = le32(sub_payload, 36)
                        lines.append(f"  rozliseni podle avih: {width} x {height}")
                        append_if_present(lines, "  pocet streamu podle avih", streams)
                        if microsec:
                            lines.append(f"  fps podle avih: {1_000_000 / microsec:.3f}")
                        if microsec and total_frames:
                            lines.append(f"  delka podle avih: {format_seconds(total_frames * microsec / 1_000_000)}")
                    if sub_id == "LIST" and len(sub_payload) >= 4 and fourcc(sub_payload[:4]) == "strl":
                        stream_payloads.append(sub_payload[4:])

    for index, payload in enumerate(stream_payloads, start=1):
        stream = parse_avi_stream(payload)
        lines.append(f"  stream #{index}: {stream.get('type', 'neznamy')}")
        append_if_present(lines, "    handler/codec", stream.get("handler") or stream.get("compression"))
        if stream.get("width") and stream.get("height"):
            lines.append(f"    rozliseni: {stream['width']} x {stream['height']}")
        append_if_present(lines, "    compression", stream.get("compression"))
        append_if_present(lines, "    fps/rate", f"{stream['fps_or_rate']:.3f}" if stream.get("fps_or_rate") else None)
        append_if_present(lines, "    delka", format_seconds(stream.get("duration")))
        append_if_present(lines, "    bits per pixel", stream.get("bits_per_pixel"))
        append_if_present(lines, "    kanaly", stream.get("channels"))
        append_if_present(lines, "    vzorkovaci frekvence", stream.get("sample_rate"))
        append_if_present(lines, "    bits per sample", stream.get("bits_per_sample"))
        append_if_present(lines, "    average bytes/sec", stream.get("avg_bytes_per_sec"))
    return lines


def fallback_container_metadata(path: Path) -> list[str]:
    with path.open("rb") as handle:
        header = handle.read(12)
    try:
        if header[4:8] == b"ftyp":
            return parse_mp4_fallback(path)
        if header[:4] == b"RIFF" and header[8:12] == b"AVI ":
            return parse_avi_fallback(path)
    except OSError as exc:
        return [f"Parser: chyba pri cteni souboru ({exc})"]
    return ["Parser: kontejner nerozpoznan"]


def ffprobe_file(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    if not shutil.which("ffprobe"):
        return None, "ffprobe neni dostupny v PATH."

    command = [
        "ffprobe",
        "-v",
        "error",
        "-show_format",
        "-show_streams",
        "-show_chapters",
        "-print_format",
        "json",
        str(path),
    ]

    try:
        completed = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=FFPROBE_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return None, f"ffprobe prekrocil limit {FFPROBE_TIMEOUT_SECONDS} s"
    except OSError as exc:
        return None, f"ffprobe se nepodarilo spustit: {exc}"

    if completed.returncode != 0:
        message = completed.stderr.strip() or "ffprobe vratil chybu bez detailu."
        return None, message

    try:
        return json.loads(completed.stdout), None
    except json.JSONDecodeError as exc:
        return None, f"ffprobe vratil necitelny JSON: {exc}"


def append_if_present(lines: list[str], label: str, value: Any) -> None:
    if value not in (None, "", "N/A"):
        lines.append(f"{label}: {value}")


def stream_description(stream: dict[str, Any], index: int) -> list[str]:
    codec_type = stream.get("codec_type", "neznamy stream")
    lines = [f"Stream #{index} ({codec_type})"]

    append_if_present(lines, "  index", stream.get("index"))
    append_if_present(lines, "  codec", stream.get("codec_name"))
    append_if_present(lines, "  codec dlouhy nazev", stream.get("codec_long_name"))
    append_if_present(lines, "  profil", stream.get("profile"))
    append_if_present(lines, "  codec tag", stream.get("codec_tag_string"))
    append_if_present(lines, "  casova zakladna", stream.get("time_base"))
    append_if_present(lines, "  start", format_seconds(stream.get("start_time")))
    append_if_present(lines, "  delka", format_seconds(stream.get("duration")))
    append_if_present(lines, "  bitrate", stream.get("bit_rate"))
    append_if_present(lines, "  pocet snimku/vzorku", stream.get("nb_frames"))

    if codec_type == "video":
        width = stream.get("width")
        height = stream.get("height")
        if width and height:
            lines.append(f"  rozliseni: {width} x {height}")
        append_if_present(lines, "  kodovani videa", stream.get("codec_name"))
        append_if_present(lines, "  pixel format", stream.get("pix_fmt"))
        append_if_present(lines, "  barevny rozsah", stream.get("color_range"))
        append_if_present(lines, "  barevny prostor", stream.get("color_space"))
        append_if_present(lines, "  barevny transfer", stream.get("color_transfer"))
        append_if_present(lines, "  barevne primarni hodnoty", stream.get("color_primaries"))
        append_if_present(lines, "  field order", stream.get("field_order"))
        append_if_present(lines, "  sample aspect ratio", stream.get("sample_aspect_ratio"))
        append_if_present(lines, "  display aspect ratio", stream.get("display_aspect_ratio"))
        append_if_present(lines, "  fps prumer", format_ratio(stream.get("avg_frame_rate")))
        append_if_present(lines, "  fps real", format_ratio(stream.get("r_frame_rate")))
        append_if_present(lines, "  b-frames", stream.get("has_b_frames"))
        append_if_present(lines, "  reference frames", stream.get("refs"))

    if codec_type == "audio":
        append_if_present(lines, "  kodovani audia", stream.get("codec_name"))
        append_if_present(lines, "  vzorkovaci frekvence", stream.get("sample_rate"))
        append_if_present(lines, "  kanaly", stream.get("channels"))
        append_if_present(lines, "  rozlozeni kanalu", stream.get("channel_layout"))
        append_if_present(lines, "  sample format", stream.get("sample_fmt"))
        append_if_present(lines, "  bits per sample", stream.get("bits_per_sample"))

    if codec_type == "subtitle":
        append_if_present(lines, "  kodovani titulku", stream.get("codec_name"))

    disposition = {
        key: value
        for key, value in stream.get("disposition", {}).items()
        if value not in (0, "0", None, "")
    }
    if disposition:
        lines.append(f"  dispozice: {json.dumps(disposition, ensure_ascii=False, sort_keys=True)}")

    tags = stream.get("tags")
    if tags:
        lines.append(f"  tagy: {json.dumps(tags, ensure_ascii=False, sort_keys=True)}")

    return lines


def format_metadata(metadata: dict[str, Any] | None, error: str | None) -> list[str]:
    if error:
        return [f"ffprobe: nelze nacist audio/video metadata ({error})"]
    if not metadata:
        return ["ffprobe: bez audio/video metadat"]

    lines: list[str] = []
    fmt = metadata.get("format", {})
    streams = metadata.get("streams", [])
    chapters = metadata.get("chapters", [])

    lines.append("Kontejner / format")
    append_if_present(lines, "  format", fmt.get("format_name"))
    append_if_present(lines, "  format dlouhy nazev", fmt.get("format_long_name"))
    append_if_present(lines, "  delka", format_seconds(fmt.get("duration")))
    append_if_present(lines, "  velikost podle kontejneru", human_size(int(fmt["size"])) if fmt.get("size") else None)
    append_if_present(lines, "  celkovy bitrate", fmt.get("bit_rate"))
    append_if_present(lines, "  pocet streamu", fmt.get("nb_streams"))
    append_if_present(lines, "  pocet programu", fmt.get("nb_programs"))
    append_if_present(lines, "  start", format_seconds(fmt.get("start_time")))
    if fmt.get("tags"):
        lines.append(f"  tagy: {json.dumps(fmt['tags'], ensure_ascii=False, sort_keys=True)}")

    if streams:
        lines.append("")
        lines.append("Streamy")
        for index, stream in enumerate(streams, start=1):
            lines.extend(stream_description(stream, index))

    if chapters:
        lines.append("")
        lines.append("Kapitoly")
        for index, chapter in enumerate(chapters, start=1):
            title = chapter.get("tags", {}).get("title")
            start = format_seconds(chapter.get("start_time"))
            end = format_seconds(chapter.get("end_time"))
            lines.append(f"  Kapitola #{index}: {title or 'bez nazvu'}; start {start}; konec {end}")

    return lines


def describe_file(path: Path) -> str:
    stat = path.stat()
    mime_type, encoding = mimetypes.guess_type(path.name)
    metadata = None
    ffprobe_error = None
    if USE_FFPROBE:
        metadata, ffprobe_error = ffprobe_file(path)

    lines = [
        f"soubor: {path.as_posix()}",
        f"nazev: {path.name}",
        f"pripona: {path.suffix or '(bez pripony)'}",
        f"typ podle pripony: {mime_type or 'neznamy'}",
        f"komprese podle pripony: {encoding or 'nezjistena'}",
        f"velikost: {human_size(stat.st_size)} ({stat.st_size} B)",
        f"posledni zmena: {datetime.fromtimestamp(stat.st_mtime).isoformat(timespec='seconds')}",
        fingerprint_file(path, stat.st_size),
        f"hlavicka souboru: {file_signature(path)}",
        "",
    ]

    if USE_FFPROBE:
        lines.extend(format_metadata(metadata, ffprobe_error))
    else:
        lines.append("ffprobe: preskoceno (kvuli padu ffprobe.exe; zapnuti: ANALYZE_USE_FFPROBE=1)")

    if ffprobe_error or not USE_FFPROBE:
        lines.append("")
        lines.extend(fallback_container_metadata(path))
    return "\n".join(lines)


def main() -> None:
    if not SRC_DIR.exists():
        REPORT_FILE.write_text("Slozka ./src neexistuje.\n", encoding="utf-8")
        return

    files = sorted(path for path in SRC_DIR.rglob("*") if path.is_file())
    if not files:
        REPORT_FILE.write_text("Slozka ./src neobsahuje zadne soubory.\n", encoding="utf-8")
        return

    report_parts = [describe_file(path) for path in files]
    REPORT_FILE.write_text(
        f"\n{SEPARATOR}\n\n".join(report_parts) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
