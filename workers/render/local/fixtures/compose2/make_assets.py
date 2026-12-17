"""The layered part images the compose@2 fixtures use, drawn deterministically.

    python3 make_assets.py

Writes the PNGs next to this file. They stay in the repository, so a fixture always renders the
same pixels; the approved lab assets (kapal, lampion) are copied from the Visual Lab instead and
are not drawn here.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent / "assets"
INK = (29, 43, 54, 255)
GREEN = (58, 122, 74, 255)
PALE = (198, 219, 200, 255)
WOOD = (146, 98, 58, 255)


def canvas(width: int, height: int) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    return image, ImageDraw.Draw(image)


def body() -> Image.Image:
    image, draw = canvas(200, 260)
    draw.rounded_rectangle((50, 20, 150, 240), radius=40, fill=GREEN, outline=INK, width=6)
    return image


def head() -> Image.Image:
    image, draw = canvas(160, 160)
    draw.ellipse((10, 10, 150, 150), fill=PALE, outline=INK, width=6)
    draw.ellipse((50, 60, 70, 80), fill=INK)
    draw.ellipse((90, 60, 110, 80), fill=INK)
    return image


def arm() -> Image.Image:
    image, draw = canvas(60, 180)
    draw.rounded_rectangle((10, 0, 50, 180), radius=20, fill=PALE, outline=INK, width=6)
    return image


def membrane() -> Image.Image:
    image, draw = canvas(320, 240)
    # A ring, not a filled disc: the label and the arrow of the scene sit inside it and stay visible.
    draw.ellipse((10, 10, 310, 230), outline=INK, width=8)
    draw.ellipse((18, 18, 302, 222), fill=(232, 240, 226, 60), outline=INK, width=3)
    return image


def nucleus() -> Image.Image:
    image, draw = canvas(140, 140)
    draw.ellipse((6, 6, 134, 134), fill=(120, 88, 160, 255), outline=INK, width=6)
    return image


def chloroplast() -> Image.Image:
    image, draw = canvas(180, 110)
    draw.ellipse((6, 6, 174, 104), fill=GREEN, outline=INK, width=6)
    for x in (46, 90, 134):
        draw.line((x, 24, x - 14, 86), fill=(24, 52, 32, 255), width=5)
    return image


def pillar() -> Image.Image:
    image, draw = canvas(90, 220)
    draw.rectangle((10, 10, 80, 210), fill=WOOD, outline=INK, width=6)
    return image


def brazier() -> Image.Image:
    image, draw = canvas(120, 90)
    draw.polygon([(10, 20), (110, 20), (90, 80), (30, 80)], fill=(190, 160, 90, 255), outline=INK)
    draw.ellipse((44, 0, 76, 30), fill=(230, 120, 40, 255), outline=INK, width=4)
    return image


PARTS = {
    "tokoh-badan.png": body,
    "tokoh-kepala.png": head,
    "tokoh-tangan.png": arm,
    "sel-membran.png": membrane,
    "sel-nukleus.png": nucleus,
    "sel-kloroplas.png": chloroplast,
    "pilar-batu.png": pillar,
    "anglo-api.png": brazier,
}


def main() -> int:
    HERE.mkdir(parents=True, exist_ok=True)
    for name, draw in PARTS.items():
        draw().save(HERE / name, optimize=True)
        print("wrote", name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
