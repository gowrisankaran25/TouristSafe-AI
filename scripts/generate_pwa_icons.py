"""Generate PWA / install icons for TouristSafe AI.

Run from the project root:
    python scripts/generate_pwa_icons.py

Produces neutral charcoal icons with a white shield + SOS mark so the
installed app matches the dark theme.
"""
from __future__ import annotations

import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

OUTPUT_DIR = Path(__file__).resolve().parents[1] / "app" / "static" / "icons"
SIZES = {
    "icon-192.png": 192,
    "icon-512.png": 512,
    "apple-touch-icon.png": 180,
    "favicon-32.png": 32,
}


def _font(size: int) -> ImageFont.ImageFont:
    for name in ("arialbd.ttf", "Arial Bold.ttf", "segoeuib.ttf", "DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _draw_icon(size: int) -> Image.Image:
    scale = size / 512
    image = Image.new("RGBA", (size, size), (10, 10, 11, 255))
    draw = ImageDraw.Draw(image)

    # Subtle charcoal ring for depth.
    ring = max(1, int(10 * scale))
    draw.ellipse(
        (ring, ring, size - ring, size - ring),
        outline=(39, 39, 42, 255),
        width=max(2, int(6 * scale)),
    )

    # White shield silhouette.
    cx = size / 2
    top = size * 0.20
    bottom = size * 0.82
    half = size * 0.24
    shoulder = size * 0.34
    shield = [
        (cx - half, top),
        (cx + half, top),
        (cx + half, top + size * 0.16),
        (cx + shoulder * 0.72, bottom - size * 0.04),
        (cx, bottom),
        (cx - shoulder * 0.72, bottom - size * 0.04),
        (cx - half, top + size * 0.16),
    ]
    draw.polygon(shield, fill=(245, 245, 245, 255))

    # SOS mark inside the shield.
    font = _font(max(10, int(size * 0.20)))
    label = "SOS"
    left, t, right, b = draw.textbbox((0, 0), label, font=font)
    tw, th = right - left, b - t
    draw.text((cx - tw / 2 - left, size * 0.46 - th / 2 - t), label, font=font, fill=(10, 10, 11, 255))

    return image


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    for filename, size in SIZES.items():
        path = OUTPUT_DIR / filename
        _draw_icon(size).save(path, format="PNG", optimize=True)
        print(f"wrote {path} ({size}x{size})")


if __name__ == "__main__":
    main()
