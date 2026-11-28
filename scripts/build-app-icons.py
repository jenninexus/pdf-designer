#!/usr/bin/env python3
"""Build the Hub mark and Windows icon from one square master on a black background.

    python scripts/build-app-icons.py MASTER.png [--small 16=hand-made.png ...]

Writes src/pdf_tool/static/hub-app-icon.png (512px) and desktop/assets/icon.ico.
Black that is connected to the canvas edge, or to the centre of the letter, becomes
transparent; dark facets inside the artwork stay opaque. ``--small`` swaps a hand-tuned
drawing into the .ico at that size. Requires Pillow (already a project dependency).
"""

from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

REPO = Path(__file__).resolve().parents[1]
HUB_ICON = REPO / "src/pdf_tool/static/hub-app-icon.png"
WIN_ICON = REPO / "desktop/assets/icon.ico"
ICO_SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)
DARK = 96  # max channel value still treated as background


def cut_out(master: Path) -> Image.Image:
    rgb = Image.open(master).convert("RGB")
    r, g, b = rgb.split()
    brightest = ImageChops.lighter(ImageChops.lighter(r, g), b)
    dark = brightest.point(lambda v: 255 if v < DARK else 0)
    w, h = dark.size
    for seed in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1), (w // 2, h // 2)):
        if dark.getpixel(seed) == 255:
            ImageDraw.floodfill(dark, seed, 128)
    alpha = dark.point(lambda v: 0 if v == 128 else 255)
    alpha = alpha.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.GaussianBlur(0.8))
    out = rgb.convert("RGBA")
    out.putalpha(alpha)
    out = out.crop(alpha.point(lambda v: 255 if v > 8 else 0).getbbox())
    side = round(max(out.size) * 1.04)
    square = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    square.alpha_composite(out, ((side - out.width) // 2, (side - out.height) // 2))
    return square


def resize(image: Image.Image, size: int) -> Image.Image:
    small = image.resize((size, size), Image.LANCZOS)
    if size <= 48:
        small = small.filter(ImageFilter.UnsharpMask(radius=0.6, percent=70, threshold=1))
    return small


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("master", type=Path)
    parser.add_argument("--small", action="append", default=[], metavar="SIZE=PNG")
    args = parser.parse_args()

    mark = cut_out(args.master)
    resize(mark, 512).save(HUB_ICON, optimize=True)

    frames = {size: resize(mark, size) for size in ICO_SIZES}
    for item in args.small:
        size, _, path = item.partition("=")
        art = Image.open(path).convert("RGBA")
        if art.size != (int(size), int(size)):
            raise SystemExit(f"{path} is {art.size[0]}x{art.size[1]}, expected {size}x{size}")
        frames[int(size)] = art
    largest = frames[max(frames)]
    largest.save(
        WIN_ICON,
        sizes=[(s, s) for s in sorted(frames)],
        append_images=[frames[s] for s in sorted(frames) if frames[s] is not largest],
    )
    print(f"wrote {HUB_ICON.relative_to(REPO)} and {WIN_ICON.relative_to(REPO)} ({sorted(frames)})")


if __name__ == "__main__":
    main()
