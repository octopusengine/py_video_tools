from __future__ import annotations

import argparse
import struct
import zlib
from pathlib import Path

from lib.pixel_font import FONT_SCALE, draw_text, fill_rect, fit_text, font_text, text_size


BASE_DIR = Path(__file__).resolve().parent
DEFAULT_OUTPUT = BASE_DIR / "new_thumb" / "pixel_font_demo.png"
WIDTH = 320
HEIGHT = 240


class Canvas:
    def __init__(self, width: int, height: int, background: tuple[int, int, int]) -> None:
        self.width = width
        self.height = height
        self.pixels = bytearray(background * (width * height))

    def rect(self, x: int, y: int, width: int, height: int, color: tuple[int, int, int]) -> None:
        fill_rect(self.pixels, self.width, self.height, x, y, width, height, color)

    def text(self, x: int, y: int, text: str, scale: int, color: tuple[int, int, int]) -> None:
        draw_text(self.pixels, self.width, self.height, x, y, font_text(text), scale, color)

    def raw_text(self, x: int, y: int, text: str, scale: int, color: tuple[int, int, int]) -> None:
        draw_text(self.pixels, self.width, self.height, x, y, text, scale, color)

    def centered_text(self, y: int, text: str, scale: int, color: tuple[int, int, int]) -> None:
        prepared = font_text(text)
        text_width, _ = text_size(prepared, scale)
        self.raw_text(max((self.width - text_width) // 2, 0), y, prepared, scale, color)

    def outline(self, x: int, y: int, width: int, height: int, color: tuple[int, int, int]) -> None:
        self.rect(x, y, width, 1, color)
        self.rect(x, y + height - 1, width, 1, color)
        self.rect(x, y, 1, height, color)
        self.rect(x + width - 1, y, 1, height, color)

    def save_png(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(encode_png(self.width, self.height, self.pixels))


def png_chunk(chunk_type: bytes, payload: bytes) -> bytes:
    checksum = zlib.crc32(chunk_type + payload) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + chunk_type + payload + struct.pack(">I", checksum)


def encode_png(width: int, height: int, pixels: bytearray) -> bytes:
    rows = bytearray()
    stride = width * 3
    for row in range(height):
        rows.append(0)
        start = row * stride
        rows.extend(pixels[start : start + stride])

    return b"".join(
        [
            b"\x89PNG\r\n\x1a\n",
            png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)),
            png_chunk(b"IDAT", zlib.compress(bytes(rows), level=6)),
            png_chunk(b"IEND", b""),
        ]
    )


def draw_demo(output: Path) -> None:
    canvas = Canvas(WIDTH, HEIGHT, (18, 20, 24))

    canvas.rect(0, 0, WIDTH, HEIGHT, (18, 20, 24))
    canvas.rect(0, 0, WIDTH, 34, (32, 42, 56))
    canvas.centered_text(10, "PIXEL FONT DEMO", 2, (235, 242, 255))

    canvas.outline(12, 48, 296, 42, (74, 91, 116))
    canvas.rect(13, 49, 294, 40, (26, 31, 40))
    canvas.text(22, 58, "1) BARVY A MERITKO", 2, (115, 213, 161))
    canvas.text(230, 58, "BIG", 3, (255, 207, 102))

    canvas.outline(12, 102, 296, 48, (74, 91, 116))
    canvas.rect(13, 103, 294, 46, (27, 34, 42))
    canvas.text(22, 112, "2) DIAKRITIKA + SYMBOLY", 2, (125, 196, 255))
    normalized = font_text("Zluty kun — AI video ✨ 123")
    canvas.raw_text(22, 130, normalized, 2, (235, 242, 255))

    canvas.outline(12, 162, 296, 54, (74, 91, 116))
    canvas.rect(13, 163, 294, 52, (30, 31, 38))
    canvas.text(22, 172, "3) ZKRACENI TEXTU", 2, (255, 138, 128))
    long_name = font_text("VERY LONG FILENAME WITH SPACES AND 2026 VERSION")
    fitted = fit_text(long_name, 276, FONT_SCALE)
    canvas.raw_text(22, 194, fitted, FONT_SCALE, (235, 242, 255))

    canvas.text(22, 226, "PNG 320X240", 1, (160, 174, 194))
    canvas.save_png(output)


def show_tkinter_preview(path: Path) -> None:
    try:
        import tkinter as tk
    except Exception as exc:
        print(f"Tkinter neni dostupny: {exc}")
        return

    root = tk.Tk()
    root.title("pixel_font preview")
    image = tk.PhotoImage(file=str(path))
    canvas = tk.Canvas(root, width=WIDTH, height=HEIGHT, highlightthickness=0)
    canvas.pack()
    canvas.create_image(0, 0, image=image, anchor="nw")
    root.mainloop()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Vytvori 320x240 ukazku pouziti lib.pixel_font.")
    parser.add_argument(
        "-o",
        "--output",
        default=str(DEFAULT_OUTPUT),
        help="Cesta k vystupnimu PNG. Vychozi je new_thumb/pixel_font_demo.png.",
    )
    parser.add_argument(
        "--show",
        action="store_true",
        help="Po vytvoreni zkusi otevrit nahled v Tkinter okne.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    output = Path(args.output)
    if not output.is_absolute():
        output = BASE_DIR / output

    draw_demo(output)
    print(f"OK: vytvoren nahled {output}")
    if args.show:
        show_tkinter_preview(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
