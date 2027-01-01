"""Render the three simple 1080x1350 DeskBuddy LinkedIn carousel slides.

Usage (from the project root):

    python scripts/make_launch_carousel.py --out "C:\\Users\\<you>\\Desktop"

The slides use the real dashboard screenshot in ``docs/screenshots`` (rendered
from synthetic fixture data) and the original Pip mascot asset. They are
deliberately sparse: a few words per slide with generous whitespace.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[1]
W, H = 1080, 1350
M = 80  # side margin
RESAMPLE = getattr(Image, "Resampling", Image).LANCZOS
BICUBIC = getattr(Image, "Resampling", Image).BICUBIC

# Palette (matches app/ui/theme.py)
BG_DEEP = (6, 10, 20)
BG_NAVY = (10, 17, 34)
TEXT = (238, 242, 255)
TEXT_SOFT = (213, 220, 242)
MUTED = (150, 164, 196)
FAINT = (111, 127, 163)
MINT = (139, 233, 208)
LILAC = (185, 167, 255)
PEACH = (255, 197, 168)
SKY = (125, 211, 252)

FONTS_DIR = Path(r"C:\Windows\Fonts")
_FONT_FILES = {
    "bold": "segoeuib.ttf",
    "black": "seguibl.ttf",
    "semibold": "seguisb.ttf",
    "regular": "segoeui.ttf",
    "light": "segoeuil.ttf",
}
_FONT_CACHE: dict[tuple[int, str], ImageFont.FreeTypeFont] = {}

SLIDES = (
    "DeskBuddy-Carousel-1.png",
    "DeskBuddy-Carousel-2.png",
    "DeskBuddy-Carousel-3.png",
)


def font(size: int, weight: str = "bold") -> ImageFont.FreeTypeFont:
    key = (size, weight)
    if key not in _FONT_CACHE:
        _FONT_CACHE[key] = ImageFont.truetype(str(FONTS_DIR / _FONT_FILES[weight]), size)
    return _FONT_CACHE[key]


def rgba(color: tuple[int, int, int], alpha: int = 255) -> tuple[int, int, int, int]:
    return (color[0], color[1], color[2], alpha)


def make_background(glows: list[tuple[int, int, int, int, tuple[int, int, int]]]) -> Image.Image:
    """Dark vertical gradient plus soft screened colour glows."""
    column = Image.new("RGB", (1, H), BG_DEEP)
    px = column.load()
    for y in range(H):
        t = y / (H - 1)
        px[0, y] = (
            int(BG_DEEP[0] + (BG_NAVY[0] - BG_DEEP[0]) * t),
            int(BG_DEEP[1] + (BG_NAVY[1] - BG_DEEP[1]) * t),
            int(BG_DEEP[2] + (BG_NAVY[2] - BG_DEEP[2]) * t),
        )
    base = column.resize((W, H), BICUBIC)

    small_w, small_h = W // 8, H // 8
    glow = Image.new("RGB", (small_w, small_h), (0, 0, 0))
    gd = ImageDraw.Draw(glow)
    for cx, cy, rx, ry, colour in glows:
        gd.ellipse(
            (cx / 8 - rx / 8, cy / 8 - ry / 8, cx / 8 + rx / 8, cy / 8 + ry / 8),
            fill=colour,
        )
    glow = glow.filter(ImageFilter.GaussianBlur(18)).resize((W, H), BICUBIC)
    return ImageChops.screen(base, glow).convert("RGBA")


def composite_layer(canvas: Image.Image, layer: Image.Image) -> Image.Image:
    return Image.alpha_composite(canvas, layer)


def add_shadow(
    canvas: Image.Image,
    box: tuple[int, int, int, int],
    radius: int,
    blur: int = 26,
    offset: tuple[int, int] = (0, 16),
    opacity: int = 150,
) -> Image.Image:
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    x0, y0, x1, y1 = box
    d.rounded_rectangle(
        (x0 + offset[0], y0 + offset[1], x1 + offset[0], y1 + offset[1]),
        radius,
        fill=(0, 0, 0, opacity),
    )
    layer = layer.filter(ImageFilter.GaussianBlur(blur))
    return composite_layer(canvas, layer)


def glass_panel(
    canvas: Image.Image,
    box: tuple[int, int, int, int],
    radius: int = 28,
    fill_alpha: int = 16,
    outline_alpha: int = 44,
    shadow: bool = True,
) -> Image.Image:
    if shadow:
        canvas = add_shadow(canvas, box, radius, blur=24, offset=(0, 14), opacity=110)
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.rounded_rectangle(
        box,
        radius,
        fill=(255, 255, 255, fill_alpha),
        outline=(255, 255, 255, outline_alpha),
        width=2,
    )
    x0, y0, x1, _y1 = box
    d.line((x0 + radius, y0 + 2, x1 - radius, y0 + 2), fill=(255, 255, 255, 46), width=2)
    return composite_layer(canvas, layer)


def pill(
    canvas: Image.Image,
    xy: tuple[int, int],
    text: str,
    *,
    size: int = 24,
    weight: str = "semibold",
    fg: tuple[int, int, int] = MINT,
    fill: tuple[int, int, int, int] = (139, 233, 208, 16),
    outline: tuple[int, int, int, int] = (139, 233, 208, 80),
    pad_x: int = 24,
    pad_y: int = 12,
) -> Image.Image:
    f = font(size, weight)
    d = ImageDraw.Draw(canvas)
    tw = d.textlength(text, font=f)
    bw = int(tw + pad_x * 2)
    bh = int(size + pad_y * 2 + 4)
    x, y = xy
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    ld.rounded_rectangle((x, y, x + bw, y + bh), bh // 2, fill=fill, outline=outline, width=2)
    canvas = composite_layer(canvas, layer)
    d = ImageDraw.Draw(canvas)
    d.text((x + bw / 2, y + bh / 2), text, font=f, fill=rgba(fg, 255), anchor="mm")
    return canvas


def wrap_lines(draw: ImageDraw.ImageDraw, text: str, f: ImageFont.FreeTypeFont, max_width: int) -> list[str]:
    lines: list[str] = []
    for paragraph in text.split("\n"):
        if not paragraph.strip():
            lines.append("")
            continue
        words = paragraph.split(" ")
        current = ""
        for word in words:
            candidate = word if not current else f"{current} {word}"
            if draw.textlength(candidate, font=f) <= max_width or not current:
                current = candidate
            else:
                lines.append(current)
                current = word
        if current:
            lines.append(current)
    return lines


def draw_paragraph(
    canvas: Image.Image,
    x: int,
    y: int,
    text: str,
    f: ImageFont.FreeTypeFont,
    fill: tuple[int, int, int],
    max_width: int,
    line_height: int,
) -> int:
    d = ImageDraw.Draw(canvas)
    for line in wrap_lines(d, text, f, max_width):
        if line:
            d.text((x, y), line, font=f, fill=rgba(fill, 255), anchor="la")
        y += line_height
    return y


def pip_image(height: int) -> Image.Image:
    pip = Image.open(ROOT / "assets" / "deskbuddy.png").convert("RGBA")
    pip = pip.crop(pip.getbbox())
    width = int(height * pip.width / pip.height)
    return pip.resize((width, height), RESAMPLE)


def paste_pip(
    canvas: Image.Image,
    cx: int,
    cy: int,
    height: int,
    glow_colour: tuple[int, int, int] = (90, 220, 200),
    glow_alpha: int = 90,
) -> Image.Image:
    pip = pip_image(height)
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse(
        (cx - height * 0.58, cy - height * 0.52, cx + height * 0.58, cy + height * 0.52),
        fill=rgba(glow_colour, glow_alpha),
    )
    glow = glow.filter(ImageFilter.GaussianBlur(55))
    canvas = composite_layer(canvas, glow)
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    layer.alpha_composite(pip, (cx - pip.width // 2, cy - height // 2))
    return composite_layer(canvas, layer)


def brand_row(canvas: Image.Image) -> Image.Image:
    pip = pip_image(54)
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    layer.alpha_composite(pip, (M, 58))
    canvas = composite_layer(canvas, layer)
    d = ImageDraw.Draw(canvas)
    d.text((M + pip.width + 14, 85), "DeskBuddy", font=font(34, "semibold"), fill=rgba(TEXT, 255), anchor="lm")
    label = "Local-first · Windows 11"
    f = font(22, "semibold")
    tw = d.textlength(label, font=f)
    bw = int(tw + 44)
    bx = W - M - bw
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    ld.rounded_rectangle(
        (bx, 58, bx + bw, 112), 27, fill=(139, 233, 208, 18), outline=(139, 233, 208, 90), width=2
    )
    canvas = composite_layer(canvas, layer)
    d = ImageDraw.Draw(canvas)
    d.text((bx + bw / 2, 85), label, font=f, fill=rgba(MINT, 255), anchor="mm")
    return canvas


def footer(canvas: Image.Image, page: int, hint: str | None = None) -> Image.Image:
    d = ImageDraw.Draw(canvas)
    y = 1258
    d.line((M, y, W - M, y), fill=(255, 255, 255, 34), width=2)
    d.text(
        (M, y + 32),
        "DeskBuddy — private, local-first AI desktop companion",
        font=font(20, "regular"),
        fill=rgba(MUTED, 255),
        anchor="lm",
    )
    if hint:
        d.text((W - M, y + 32), hint, font=font(22, "semibold"), fill=rgba(MINT, 255), anchor="rm")
        # Put the page counter left of the hint.
        hw = d.textlength(hint, font=font(22, "semibold"))
        d.text((W - M - hw - 28, y + 32), f"{page} / 3", font=font(21, "semibold"), fill=rgba(TEXT_SOFT, 255), anchor="rm")
    else:
        d.text((W - M, y + 32), f"{page} / 3", font=font(21, "semibold"), fill=rgba(TEXT_SOFT, 255), anchor="rm")
    return canvas


def place_screenshot(
    canvas: Image.Image,
    path: Path,
    box: tuple[int, int, int, int],
    radius: int = 20,
    border_alpha: int = 54,
) -> Image.Image:
    """Cover-fit a dashboard screenshot into box with rounded corners, border and shadow."""
    x0, y0, x1, y1 = box
    bw, bh = x1 - x0, y1 - y0
    canvas = add_shadow(canvas, box, radius + 4, blur=34, offset=(0, 22), opacity=190)
    shot = Image.open(path).convert("RGB")
    scale = max(bw / shot.width, bh / shot.height)
    nw, nh = int(shot.width * scale + 0.5), int(shot.height * scale + 0.5)
    shot = shot.resize((nw, nh), RESAMPLE)
    left = (nw - bw) // 2
    top = (nh - bh) // 2
    shot = shot.crop((left, top, left + bw, top + bh)).convert("RGBA")
    mask = Image.new("L", (bw, bh), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, bw - 1, bh - 1), radius, fill=255)
    shot.putalpha(mask)
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    layer.alpha_composite(shot, (x0, y0))
    ld = ImageDraw.Draw(layer)
    ld.rounded_rectangle(box, radius, outline=(255, 255, 255, border_alpha), width=2)
    return composite_layer(canvas, layer)


# --------------------------------------------------------------------------- Slide 1: cover
def slide_cover(out: Path) -> None:
    canvas = make_background([
        (930, 150, 600, 500, (26, 92, 86)),
        (980, 990, 560, 620, (70, 50, 134)),
        (70, 1220, 480, 420, (22, 58, 104)),
    ])
    canvas = brand_row(canvas)
    canvas = pill(canvas, (M, 208), "PRIVATE · LOCAL-FIRST · WINDOWS 11", size=22)

    d = ImageDraw.Draw(canvas)
    y = 300
    d.text((M, y), "Your day,", font=font(112, "bold"), fill=rgba(TEXT, 255), anchor="la")
    d.text((M, y + 128), "summarized.", font=font(112, "bold"), fill=rgba(TEXT, 255), anchor="la")
    d.text((M, y + 296), "Nothing leaves your PC.", font=font(50, "semibold"), fill=rgba(MINT, 255), anchor="la")

    draw_paragraph(
        canvas,
        M,
        y + 382,
        "A local-first AI desktop companion that turns opt-in screenshots into honest daily reports.",
        font(30, "regular"),
        TEXT_SOFT,
        760,
        42,
    )

    canvas = paste_pip(canvas, cx=790, cy=1030, height=360, glow_colour=(84, 214, 196), glow_alpha=95)
    footer(canvas, 1, "Swipe →")
    canvas.convert("RGB").save(out, "PNG", optimize=True)


# --------------------------------------------------------------------------- Slide 2: three rules
def slide_rules(out: Path) -> None:
    canvas = make_background([
        (80, 180, 520, 480, (22, 82, 80)),
        (1010, 560, 520, 620, (62, 46, 122)),
        (540, 1310, 760, 380, (20, 48, 96)),
    ])
    canvas = brand_row(canvas)
    d = ImageDraw.Draw(canvas)
    d.text((M, 196), "Private by design.", font=font(78, "bold"), fill=rgba(TEXT, 255), anchor="la")
    d.text((M, 288), "Local by default.", font=font(78, "bold"), fill=rgba(MINT, 255), anchor="la")

    rows = [
        ("Opt-in capture", "Monitoring stays off until you enable it.", MINT),
        ("Local AI only", "Ollama on 127.0.0.1 — no cloud, no uploads.", SKY),
        ("Honest reports", "Evidence-based summaries. No invented scores.", LILAC),
    ]
    top, card_h, gap = 466, 174, 28
    for index, (title, sub, colour) in enumerate(rows):
        y0 = top + index * (card_h + gap)
        canvas = glass_panel(canvas, (M, y0, W - M, y0 + card_h), radius=30, fill_alpha=16, outline_alpha=42)
        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ld = ImageDraw.Draw(layer)
        ld.ellipse((M + 34, y0 + 62, M + 58, y0 + 86), fill=rgba(colour, 255))
        canvas = composite_layer(canvas, layer)
        d = ImageDraw.Draw(canvas)
        d.text((M + 86, y0 + 44), title, font=font(36, "semibold"), fill=rgba(TEXT, 255), anchor="la")
        d.text((M + 86, y0 + 102), sub, font=font(26, "regular"), fill=rgba(TEXT_SOFT, 255), anchor="la")

    footer(canvas, 2, "Swipe →")
    canvas.convert("RGB").save(out, "PNG", optimize=True)


# --------------------------------------------------------------------------- Slide 3: product + CTA
def slide_product(out: Path) -> None:
    canvas = make_background([
        (860, 140, 620, 470, (26, 90, 84)),
        (140, 1000, 520, 560, (64, 46, 127)),
        (980, 1180, 420, 420, (22, 60, 108)),
    ])
    canvas = brand_row(canvas)
    d = ImageDraw.Draw(canvas)
    d.text((M, 168), "See your day clearly.", font=font(76, "bold"), fill=rgba(TEXT, 255), anchor="la")
    d.text(
        (M, 272),
        "Sessions, charts and reports built only from what was observed.",
        font=font(29, "regular"),
        fill=rgba(TEXT_SOFT, 255),
        anchor="la",
    )

    canvas = glass_panel(canvas, (M, 356, W - M, 956), radius=28, fill_alpha=16, outline_alpha=48)
    canvas = place_screenshot(
        canvas,
        ROOT / "docs" / "screenshots" / "insights.png",
        (M + 14, 370, W - M - 14, 942),
        radius=20,
    )
    d = ImageDraw.Draw(canvas)
    d.text(
        (M + 14, 976),
        "Illustrative dashboard · synthetic fixture data",
        font=font(20, "regular"),
        fill=rgba(FAINT, 255),
        anchor="la",
    )

    canvas = glass_panel(canvas, (M, 1034, W - M, 1174), radius=26, fill_alpha=20, outline_alpha=56, shadow=False)
    d = ImageDraw.Draw(canvas)
    d.text((M + 30, 1058), "Code and Windows release on GitHub", font=font(31, "semibold"), fill=rgba(TEXT, 255), anchor="la")
    d.text(
        (M + 30, 1112),
        "github.com/hamzza07x · DeskBuddy · v1.0.2 (unsigned build; see SIGNING.md)",
        font=font(21, "regular"),
        fill=rgba(MUTED, 255),
        anchor="la",
    )

    footer(canvas, 3)
    canvas.convert("RGB").save(out, "PNG", optimize=True)


def default_desktop() -> Path:
    onedrive_desktop = Path.home() / "OneDrive" / "Desktop"
    if onedrive_desktop.is_dir():
        return onedrive_desktop
    return Path.home() / "Desktop"


def main() -> None:
    parser = argparse.ArgumentParser(description="Render the three simple DeskBuddy LinkedIn carousel slides.")
    parser.add_argument("--out", default=str(default_desktop()), help="Folder to write the three PNG slides into")
    args = parser.parse_args()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    renderers = (slide_cover, slide_rules, slide_product)
    for name, renderer in zip(SLIDES, renderers, strict=True):
        path = out_dir / name
        renderer(path)
        with Image.open(path) as im:
            print(f"{path.name}: {im.size[0]}x{im.size[1]} ({path.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
