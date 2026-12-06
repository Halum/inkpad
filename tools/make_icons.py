"""Draws the Ink Pad install icons and favicon into web/, and the iPad shell's app icon into ios/.

Run: .venv/bin/python tools/make_icons.py

One mark: a white sheet on ink-blue with a single blue pen stroke across it. Flat colours only,
so it reads at 29 px. The maskable icon keeps the sheet inside the central 80 % circle.
"""

import math
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
APPICON = ROOT / "ios" / "InkPad" / "Assets.xcassets" / "AppIcon.appiconset"
INK = (28, 36, 48)  # --text in app.css
PAPER = (255, 255, 255)
PEN = (26, 79, 214)  # --accent in app.css
SCALE = 4  # draw at 4x and shrink, for smooth edges


def draw_icon(side: int, sheet_width: float) -> Image.Image:
    """The icon at side x side px; sheet_width is the sheet's width as a share of the side."""
    big = side * SCALE
    image = Image.new("RGB", (big, big), INK)
    draw = ImageDraw.Draw(image)
    width = sheet_width * big
    height = width * 1754 / 1240  # the page's own proportions
    left, top = (big - width) / 2, (big - height) / 2
    draw.rounded_rectangle((left, top, left + width, top + height), radius=big * 0.035, fill=PAPER)
    # One handwritten stroke: a wave that rises and falls twice across the sheet.
    stroke = width * 0.075
    points = [
        (
            left + width * (0.14 + 0.72 * t),
            top + height * (0.52 - 0.13 * math.sin(2 * math.pi * 1.5 * t) * (1 - 0.35 * t)),
        )
        for t in (i / 60 for i in range(61))
    ]
    draw.line(points, fill=PEN, width=round(stroke), joint="curve")
    for x, y in points:  # round pen at every point: round ends and no notch at line joints
        radius = stroke / 2
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=PEN)
    return image.resize((side, side), Image.Resampling.LANCZOS)


def main() -> None:
    icons = WEB / "icons"
    icons.mkdir(parents=True, exist_ok=True)
    draw_icon(192, 0.54).save(icons / "icon-192.png")
    draw_icon(512, 0.54).save(icons / "icon-512.png")
    draw_icon(512, 0.40).save(icons / "icon-maskable-512.png")
    draw_icon(180, 0.54).save(icons / "apple-touch-icon.png")
    draw_icon(32, 0.62).save(icons / "favicon-32.png")
    draw_icon(48, 0.62).save(WEB / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48)])
    draw_icon(1024, 0.54).save(APPICON / "AppIcon.png")  # drawn at 1024, not upscaled; opaque RGB


if __name__ == "__main__":
    main()
