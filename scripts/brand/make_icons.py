#!/usr/bin/env python3
"""Generate the web-size brand icons from the lossless master logo.

Usage::

    python scripts/brand/make_icons.py            # write the icons
    python scripts/brand/make_icons.py --palette  # print the dominant colours

Pillow is required to run it, but not to import it: the size table and the
colour formatter are pure, so the unit tests run without Pillow installed.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

BRAND_DIR = Path(__file__).resolve().parents[2] / "assets" / "brand"
MASTER_NAME = "logo.png"
MASTER_SIZE = 1024
PALETTE_COLOURS = 12

_SIZES: tuple[tuple[str, int], ...] = (
    ("logo", 512),
    ("logo", 256),
    ("logo", 128),
    ("favicon", 32),
    ("favicon", 16),
)


def icon_targets() -> list[tuple[str, int]]:
    """Return ``(file name, edge length in px)`` for every icon to generate."""
    return [(f"{stem}-{size}.png", size) for stem, size in _SIZES]


def hex_colour(rgb: tuple[int, int, int]) -> str:
    """Format an RGB triple as a lowercase ``#rrggbb`` string."""
    red, green, blue = rgb
    return f"#{red:02x}{green:02x}{blue:02x}"


def generate(brand_dir: Path) -> list[Path]:
    """Resize the master into every target size (LANCZOS) and return the paths."""
    from PIL import Image

    written: list[Path] = []
    with Image.open(brand_dir / MASTER_NAME) as master:
        rgba = master.convert("RGBA")
        for name, size in icon_targets():
            out = brand_dir / name
            rgba.resize((size, size), Image.Resampling.LANCZOS).save(out, optimize=True)
            written.append(out)
    return written


def palette(brand_dir: Path) -> list[tuple[int, str]]:
    """Return the visible pixels' commonest colours as ``(pixel count, hex)``.

    Fully transparent pixels are skipped: the master's background is alpha 0
    and the RGB stored beneath it is never seen.
    """
    from collections import Counter

    from PIL import Image

    with Image.open(brand_dir / MASTER_NAME) as master:
        pixels = master.convert("RGBA").get_flattened_data()
    counts = Counter((r, g, b) for r, g, b, a in pixels if a == 255)
    return [(n, hex_colour(rgb)) for rgb, n in counts.most_common(PALETTE_COLOURS)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--palette", action="store_true", help="print dominant colours")
    parser.add_argument("--brand-dir", type=Path, default=BRAND_DIR)
    args = parser.parse_args(argv)
    if args.palette:
        for count, colour in palette(args.brand_dir):
            print(f"{colour}  {count}")
        return 0
    for path in generate(args.brand_dir):
        print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
