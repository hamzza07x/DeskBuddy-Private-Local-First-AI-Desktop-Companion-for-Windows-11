"""Render DeskBuddy's mascot assets (PNG, ICO, 7-state preview sheet) with Qt.

Run from the project root:

    python scripts/make_assets.py

The script uses the offscreen Qt platform so it works without a visible desktop.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PIL import Image, ImageFont  # noqa: E402
from PySide6.QtGui import QGuiApplication, QImage, QPixmap  # noqa: E402

from app.mascot.states import STATE_LABELS, MascotState  # noqa: E402
from app.mascot.window import render_mascot_pixmap  # noqa: E402


def _pixmap_to_pil(pixmap: QPixmap) -> Image.Image:
    image = pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    width, height = image.width(), image.height()
    data = bytes(image.constBits())
    stride = image.bytesPerLine()
    return Image.frombytes("RGBA", (width, height), data, "raw", "RGBA", stride, 1)


def build_icon(assets: Path) -> None:
    pixmap = render_mascot_pixmap(MascotState.HAPPY, 512, phase=0.6)
    png_path = assets / "deskbuddy.png"
    _pixmap_to_pil(pixmap).save(png_path, "PNG")
    icon_image = _pixmap_to_pil(pixmap)
    # Crop to the creature's visible bounds so small icons stay legible.
    bbox = icon_image.getbbox()
    if bbox:
        icon_image = icon_image.crop(bbox)
    side = max(icon_image.size)
    canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    canvas.paste(icon_image, ((side - icon_image.width) // 2, (side - icon_image.height) // 2), icon_image)
    canvas.save(
        assets / "deskbuddy.ico",
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    tray = render_mascot_pixmap(MascotState.IDLE, 64, phase=0.6)
    _pixmap_to_pil(tray).save(assets / "tray.png", "PNG")
    print(f"Wrote {png_path}, deskbuddy.ico, tray.png")


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Load a real TrueType font (offscreen Qt has no usable font database)."""
    candidates = ["segoeuib.ttf" if bold else "segoeui.ttf", "arialbd.ttf" if bold else "arial.ttf"]
    for name in candidates:
        path = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / name
        if path.exists():
            return ImageFont.truetype(str(path), size)
    return ImageFont.load_default()


def build_states_sheet(assets: Path) -> None:
    from PIL import ImageDraw

    cell, pad, header, footer = 220, 18, 72, 42
    states = list(MascotState)
    width = pad + len(states) * (cell + pad)
    height = header + cell + footer + pad
    sheet = Image.new("RGBA", (width, height), (7, 11, 22, 255))
    draw = ImageDraw.Draw(sheet)
    draw.text((24, 16), "DeskBuddy mascot — Pip in all seven states", font=_font(22, bold=True), fill=(238, 242, 255, 255))
    subtitle = "Rendered by app.mascot.renderer (Qt QPainter, offscreen)"
    sub_font = _font(13)
    sub_w = int(draw.textlength(subtitle, font=sub_font))
    draw.text((width - sub_w - 24, 24), subtitle, font=sub_font, fill=(142, 160, 194, 255))

    label_font = _font(15, bold=True)
    for index, state in enumerate(states):
        x = pad + index * (cell + pad)
        y = header
        draw.rounded_rectangle((x, y, x + cell, y + cell + footer), radius=22, fill=(19, 26, 45, 255), outline=(45, 58, 86, 255), width=1)
        sprite = _pixmap_to_pil(render_mascot_pixmap(state, cell - 16, phase=0.8 if index % 2 else 1.4))
        sheet.alpha_composite(sprite, (x + 8, y + 8))
        label = STATE_LABELS[state]
        label_w = draw.textlength(label, font=label_font)
        draw.text((x + (cell - label_w) / 2, y + cell + 8), label, font=label_font, fill=(139, 233, 208, 255))
    target = assets / "mascot_states.png"
    sheet.save(target, "PNG")
    print(f"Wrote {target}")


def main() -> int:
    if QGuiApplication.instance() is None:
        QGuiApplication(sys.argv[:1])
    assets = ROOT / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    build_icon(assets)
    build_states_sheet(assets)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
