"""Compose the four 1080x1350 LinkedIn carousel slides for DeskBuddy.

Usage (from the project root):

    python scripts/make_launch_carousel.py --out "C:\\Users\\<you>\\Desktop\\DeskBuddy-Launch"

The slides use the real dashboard screenshots in ``docs/screenshots`` (which are
rendered from synthetic fixture data) and the original Pip mascot asset.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[1]
W, H = 1080, 1350
M = 72  # side margin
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
GOLD = (255, 209, 102)

FONTS_DIR = Path(r"C:\Windows\Fonts")
_FONT_FILES = {
    "bold": "segoeuib.ttf",
    "black": "seguibl.ttf",
    "semibold": "seguisb.ttf",
    "regular": "segoeui.ttf",
    "light": "segoeuil.ttf",
}
_FONT_CACHE: dict[tuple[int, str], ImageFont.FreeTypeFont] = {}


def font(size: int, weight: str = "bold") -> ImageFont.FreeTypeFont:
    key = (size, weight)
    if key not in _FONT_CACHE:
        _FONT_CACHE[key] = ImageFont.truetype(str(FONTS_DIR / _FONT_FILES[weight]), size)
    return _FONT_CACHE[key]


def rgba(color: tuple[int, int, int], alpha: int = 255) -> tuple[int, int, int, int]:
    return (color[0], color[1], color[2], alpha)


def make_background(glows: list[tuple[int, int, int, int, tuple[int, int, int]]]) -> Image.Image:
    """Vertical dark gradient plus screened, blurred colour glows."""
    base = Image.new("RGB", (W, H), BG_DEEP)
    px = base.load()
    for y in range(H):
        t = y / (H - 1)
        row = (
            int(BG_DEEP[0] + (BG_NAVY[0] - BG_DEEP[0]) * t),
            int(BG_DEEP[1] + (BG_NAVY[1] - BG_DEEP[1]) * t),
            int(BG_DEEP[2] + (BG_NAVY[2] - BG_DEEP[2]) * t),
        )
        for x in range(W):
            px[x, y] = row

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


def add_shadow(canvas: Image.Image, box: tuple[int, int, int, int], radius: int, blur: int = 26, offset=(0, 16), opacity: int = 150) -> Image.Image:
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    x0, y0, x1, y1 = box
    d.rounded_rectangle((x0 + offset[0], y0 + offset[1], x1 + offset[0], y1 + offset[1]), radius, fill=(0, 0, 0, opacity))
    layer = layer.filter(ImageFilter.GaussianBlur(blur))
    return composite_layer(canvas, layer)


def glass_panel(canvas: Image.Image, box: tuple[int, int, int, int], radius: int = 28, fill_alpha: int = 16, outline_alpha: int = 44, shadow: bool = True) -> Image.Image:
    if shadow:
        canvas = add_shadow(canvas, box, radius, blur=24, offset=(0, 14), opacity=110)
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.rounded_rectangle(box, radius, fill=(255, 255, 255, fill_alpha), outline=(255, 255, 255, outline_alpha), width=2)
    x0, y0, x1, y1 = box
    d.line((x0 + radius, y0 + 2, x1 - radius, y0 + 2), fill=(255, 255, 255, 46), width=2)
    return composite_layer(canvas, layer)


def paste_pip(canvas: Image.Image, cx: int, cy: int, height: int, glow_colour=(90, 220, 200), glow_alpha: int = 90) -> Image.Image:
    pip = Image.open(ROOT / "assets" / "deskbuddy.png").convert("RGBA")
    pip = pip.crop(pip.getbbox())
    w = int(height * pip.width / pip.height)
    pip = pip.resize((w, height), RESAMPLE)
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((cx - height * 0.60, cy - height * 0.55, cx + height * 0.60, cy + height * 0.55), fill=rgba(glow_colour, glow_alpha))
    glow = glow.filter(ImageFilter.GaussianBlur(55))
    canvas = composite_layer(canvas, glow)
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    layer.alpha_composite(pip, (cx - w // 2, cy - height // 2))
    return composite_layer(canvas, layer)


def pill(canvas: Image.Image, xy: tuple[int, int], text: str, size: int = 24, weight: str = "semibold", fg=TEXT, fill=(255, 255, 255, 14), outline=(255, 255, 255, 46), pad_x: int = 22, pad_y: int = 11):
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
    return canvas, (bw, bh)


def measure_wrapped(draw: ImageDraw.ImageDraw, text: str, f: ImageFont.FreeTypeFont, max_width: int) -> list[str]:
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


def draw_paragraph(canvas: Image.Image, x: int, y: int, text: str, f: ImageFont.FreeTypeFont, fill, max_width: int, line_height: int) -> int:
    d = ImageDraw.Draw(canvas)
    for line in measure_wrapped(d, text, f, max_width):
        if line:
            d.text((x, y), line, font=f, fill=rgba(fill, 255), anchor="la")
        y += line_height
    return y


def brand_row(canvas: Image.Image) -> Image.Image:
    pip = Image.open(ROOT / "assets" / "deskbuddy.png").convert("RGBA")
    pip = pip.crop(pip.getbbox())
    h = 54
    pip = pip.resize((int(h * pip.width / pip.height), h), RESAMPLE)
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    layer.alpha_composite(pip, (M, 58))
    canvas = composite_layer(canvas, layer)
    d = ImageDraw.Draw(canvas)
    d.text((M + pip.width + 14, 85), "DeskBuddy", font=font(34, "semibold"), fill=rgba(TEXT, 255), anchor="lm")
    label = "Local-first · Windows 11"
    f = font(23, "semibold")
    tw = d.textlength(label, font=f)
    bw = int(tw + 44)
    bx = W - M - bw
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    ld.rounded_rectangle((bx, 58, bx + bw, 112), 27, fill=(139, 233, 208, 18), outline=(139, 233, 208, 90), width=2)
    canvas = composite_layer(canvas, layer)
    d = ImageDraw.Draw(canvas)
    d.text((bx + bw / 2, 85), label, font=f, fill=rgba(MINT, 255), anchor="mm")
    return canvas


def footer(canvas: Image.Image, page: int, hint: str | None = None) -> Image.Image:
    d = ImageDraw.Draw(canvas)
    y = 1252
    d.line((M, y, W - M, y), fill=(255, 255, 255, 34), width=2)
    d.text((M, y + 30), "DeskBuddy · Private, local-first AI desktop companion", font=font(21, "regular"), fill=rgba(MUTED, 255), anchor="lm")
    d.text((W - M, y + 30), f"{page} / 4", font=font(22, "semibold"), fill=rgba(TEXT_SOFT, 255), anchor="rm")
    if hint:
        d.text((W - M - 76, y + 30), hint, font=font(22, "semibold"), fill=rgba(MINT, 255), anchor="rm")
    return canvas


def place_screenshot(canvas: Image.Image, path: Path, box: tuple[int, int, int, int], radius: int = 20, border_alpha: int = 54) -> Image.Image:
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


def metric_bar(canvas: Image.Image, x: int, y: int, width: int, fraction: float, colour) -> Image.Image:
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    h = 10
    d.rounded_rectangle((x, y, x + width, y + h), 5, fill=(255, 255, 255, 26))
    fill_w = max(14, int(width * max(0.0, min(1.0, fraction))))
    d.rounded_rectangle((x, y, x + fill_w, y + h), 5, fill=rgba(colour, 255))
    return composite_layer(canvas, layer)


def _card_title_and_sub(canvas: Image.Image, x: int, y: int, w: int, h: int, title: str, subtitle: str, colour) -> Image.Image:
    canvas = glass_panel(canvas, (x, y, x + w, y + h), radius=22, fill_alpha=18, outline_alpha=44, shadow=False)
    d = ImageDraw.Draw(canvas)
    d.ellipse((x + 24, y + 30, x + 38, y + 44), fill=rgba(colour, 255))
    d.text((x + 50, y + 37), title, font=font(24, "semibold"), fill=rgba(TEXT, 255), anchor="lm")
    d.text((x + 24, y + 72), subtitle, font=font(20, "regular"), fill=rgba(MUTED, 255), anchor="lm")
    return canvas


# --------------------------------------------------------------------------- Slide 1
def slide_cover(out: Path) -> None:
    canvas = make_background([
        (940, 130, 620, 500, (28, 96, 88)),
        (1020, 950, 560, 640, (74, 52, 140)),
        (80, 1180, 480, 420, (24, 62, 110)),
    ])
    canvas = brand_row(canvas)
    canvas, _ = pill(canvas, (M, 176), "PRIVATE · LOCAL-FIRST · EVIDENCE-BASED", size=23, weight="semibold", fg=MINT, fill=(139, 233, 208, 16), outline=(139, 233, 208, 72), pad_x=22, pad_y=12)

    d = ImageDraw.Draw(canvas)
    y = 262
    d.text((M, y), "Your day,", font=font(104, "bold"), fill=rgba(TEXT, 255), anchor="la")
    d.text((M, y + 116), "summarized.", font=font(104, "bold"), fill=rgba(TEXT, 255), anchor="la")
    d.text((M, y + 244), "Nothing leaves your PC.", font=font(58, "semibold"), fill=rgba(MINT, 255), anchor="la")

    draw_paragraph(
        canvas, M, 596,
        "DeskBuddy is a Windows 11 desktop companion that turns opt-in screenshots into honest daily reports using fully local vision AI.",
        font(31, "regular"), TEXT_SOFT, 930, 44,
    )

    canvas = paste_pip(canvas, cx=870, cy=878, height=306)

    tiles = [
        ("Local AI only", "Ollama on 127.0.0.1", MINT),
        ("Opt-in capture", "Off until you enable it", SKY),
        ("No uploads", "Screenshots stay local", LILAC),
        ("Honest estimates", "No invented scores", PEACH),
    ]
    tx0, ty0, tw, th, gap = M, 780, 300, 104, 14
    for i, (title, sub, colour) in enumerate(tiles):
        col, row = i % 2, i // 2
        x = tx0 + col * (tw + gap)
        y = ty0 + row * (th + gap)
        canvas = _card_title_and_sub(canvas, x, y, tw, th, title, sub, colour)

    footer(canvas, 1, "Swipe →")
    canvas.convert("RGB").save(out, "PNG", optimize=True)


# --------------------------------------------------------------------------- Slide 2
def slide_privacy(out: Path) -> None:
    canvas = make_background([
        (90, 180, 520, 480, (24, 84, 82)),
        (1000, 540, 520, 620, (66, 48, 124)),
        (520, 1300, 760, 380, (20, 48, 96)),
    ])
    canvas = brand_row(canvas)
    d = ImageDraw.Draw(canvas)
    d.text((M, 166), "Private by design.", font=font(78, "bold"), fill=rgba(TEXT, 255), anchor="la")
    d.text((M, 254), "Local by default.", font=font(78, "bold"), fill=rgba(MINT, 255), anchor="la")
    draw_paragraph(
        canvas, M, 362,
        "Four rules shape every step, from the first screenshot to the optional email.",
        font(30, "regular"), TEXT_SOFT, 930, 42,
    )

    steps = [
        ("01", "Capture only on your terms", SKY,
         "Monitoring is off on first run. Excluded apps, private windows, the lock screen and the secure desktop are skipped before capture."),
        ("02", "Understand locally, one at a time", MINT,
         "Ollama serves Qwen3-VL Instruct on 127.0.0.1; non-loopback URLs are rejected. CPU-first, one analysis at a time, with a bounded queue."),
        ("03", "Estimate honestly", PEACH,
         "Related observations become sessions. Each is credited up to 5 minutes (the last one 60 s); low-confidence results stay “uncertain”."),
        ("04", "Send only after approval", LILAC,
         "Reports are self-contained HTML + TXT, never screenshots. Email is previewed and approved; SMTP passwords stay in Windows Credential Manager."),
    ]
    top = 456
    card_h, gap = 157, 16
    for idx, (num, title, colour, body) in enumerate(steps):
        y0 = top + idx * (card_h + gap)
        box = (M, y0, W - M, y0 + card_h)
        canvas = glass_panel(canvas, box, radius=26, fill_alpha=16, outline_alpha=42)
        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ld = ImageDraw.Draw(layer)
        ld.rounded_rectangle((M + 26, y0 + 34, M + 88, y0 + 96), 21, fill=rgba(colour, 34), outline=rgba(colour, 170), width=2)
        canvas = composite_layer(canvas, layer)
        d = ImageDraw.Draw(canvas)
        d.text((M + 57, y0 + 65), num, font=font(27, "bold"), fill=rgba(colour, 255), anchor="mm")
        d.text((M + 112, y0 + 24), title, font=font(30, "semibold"), fill=rgba(TEXT, 255), anchor="la")
        draw_paragraph(canvas, M + 112, y0 + 70, body, font(22, "regular"), MUTED, 800, 29)

    strip_y = top + 4 * card_h + 3 * gap + 14
    canvas = glass_panel(canvas, (M, strip_y, W - M, strip_y + 68), radius=22, fill_alpha=14, outline_alpha=34, shadow=False)
    d = ImageDraw.Draw(canvas)
    facts = ["3-day verified retention", "Visible status pill", "No keylogging", "No telemetry"]
    fx = M + 28
    for i, fact in enumerate(facts):
        colour = [MINT, SKY, LILAC, PEACH][i]
        d.ellipse((fx, strip_y + 29, fx + 10, strip_y + 39), fill=rgba(colour, 255))
        d.text((fx + 20, strip_y + 34), fact, font=font(22, "semibold"), fill=rgba(TEXT_SOFT, 255), anchor="lm")
        fx += int(d.textlength(fact, font=font(22, "semibold"))) + 52

    footer(canvas, 2, "Swipe →")
    canvas.convert("RGB").save(out, "PNG", optimize=True)


# --------------------------------------------------------------------------- Slide 3
def slide_product(out: Path) -> None:
    canvas = make_background([
        (860, 140, 620, 470, (26, 92, 86)),
        (140, 1000, 520, 560, (66, 48, 130)),
        (980, 1180, 420, 420, (22, 60, 108)),
    ])
    canvas = brand_row(canvas)
    d = ImageDraw.Draw(canvas)
    d.text((M, 158), "See your day clearly.", font=font(80, "bold"), fill=rgba(TEXT, 255), anchor="la")
    draw_paragraph(
        canvas, M, 276,
        "Sessions, categories and charts built only from what was actually observed — never from invented scores.",
        font(30, "regular"), TEXT_SOFT, 930, 42,
    )

    frame_box = (M, 380, W - M, 380 + 616)
    canvas = glass_panel(canvas, frame_box, radius=28, fill_alpha=16, outline_alpha=48)
    canvas = place_screenshot(canvas, ROOT / "docs" / "screenshots" / "insights.png", (M + 14, 396, W - M - 14, 380 + 602), radius=20)
    d = ImageDraw.Draw(canvas)
    d.text((M + 16, 1014), "Productivity Insights view · illustrative dashboard with synthetic fixture data", font=font(20, "regular"), fill=rgba(FAINT, 255), anchor="la")

    cards = [
        ("Sessions", "Related activity grouped across apps and docs.", MINT),
        ("Honest time", "Each observation is credited up to 5 minutes; the last gets 60 s.", SKY),
        ("Reports", "Self-contained HTML + TXT with inline charts — no screenshots.", LILAC),
    ]
    cw, gap = 294, 27
    x = M
    y0 = 1050
    for title, body, colour in cards:
        canvas = glass_panel(canvas, (x, y0, x + cw, y0 + 176), radius=24, fill_alpha=16, outline_alpha=40, shadow=False)
        d = ImageDraw.Draw(canvas)
        d.rounded_rectangle((x + 22, y0 + 24, x + 32, y0 + 62), 5, fill=rgba(colour, 255))
        d.text((x + 46, y0 + 40), title, font=font(27, "semibold"), fill=rgba(TEXT, 255), anchor="lm")
        draw_paragraph(canvas, x + 22, y0 + 78, body, font(20, "regular"), MUTED, cw - 44, 28)
        x += cw + gap

    footer(canvas, 3, "Swipe →")
    canvas.convert("RGB").save(out, "PNG", optimize=True)


# --------------------------------------------------------------------------- Slide 4
def slide_benchmarks(out: Path) -> None:
    canvas = make_background([
        (120, 140, 540, 440, (26, 90, 84)),
        (980, 480, 540, 560, (64, 46, 122)),
        (540, 1260, 760, 420, (22, 56, 104)),
    ])
    canvas = brand_row(canvas)
    d = ImageDraw.Draw(canvas)
    d.text((M, 158), "MEASURED, NOT MARKETED", font=font(23, "semibold"), fill=rgba(MINT, 255), anchor="la")
    d.text((M, 200), "Local AI on a 16 GB laptop.", font=font(72, "bold"), fill=rgba(TEXT, 255), anchor="la")
    d.text((M, 306), "Intel Core i5-1334U · 16 GB RAM · Iris Xe iGPU not used (CPU-only) · Windows 11", font=font(25, "regular"), fill=rgba(TEXT_SOFT, 255), anchor="la")

    cards = [
        {
            "title": "Qwen3-VL 2B Instruct", "tag": "DEFAULT", "colour": MINT,
            "note": "Roughly matches a 60 s capture interval on a quiet machine.",
            "metrics": [("61.2 s", "per 1280 px screenshot", 0.51), ("2.82 GB", "peak Ollama RAM", 0.63), ("15.4 tok/s", "generation speed", 0.77)],
        },
        {
            "title": "Qwen3-VL 4B Instruct", "tag": "OPTIONAL", "colour": LILAC,
            "note": "Cannot keep up with 60 s capture; raise the interval to 180 s+.",
            "metrics": [("116.5 s", "per 1280 px screenshot", 0.97), ("4.36 GB", "peak Ollama RAM", 0.97), ("5.4 tok/s", "generation speed", 0.27)],
        },
    ]
    y0 = 354
    card_h = 242
    for card in cards:
        box = (M, y0, W - M, y0 + card_h)
        canvas = glass_panel(canvas, box, radius=28, fill_alpha=16, outline_alpha=44)
        d = ImageDraw.Draw(canvas)
        colour = card["colour"]
        d.ellipse((M + 30, y0 + 34, M + 44, y0 + 48), fill=rgba(colour, 255))
        d.text((M + 58, y0 + 41), card["title"], font=font(32, "semibold"), fill=rgba(TEXT, 255), anchor="lm")
        tag_f = font(20, "bold")
        tw = d.textlength(card["tag"], font=tag_f)
        bx1 = W - M - 28
        bx0 = int(bx1 - tw - 30)
        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ld = ImageDraw.Draw(layer)
        ld.rounded_rectangle((bx0, y0 + 22, bx1, y0 + 60), 19, fill=rgba(colour, 26), outline=rgba(colour, 140), width=2)
        canvas = composite_layer(canvas, layer)
        d = ImageDraw.Draw(canvas)
        d.text(((bx0 + bx1) / 2, y0 + 41), card["tag"], font=tag_f, fill=rgba(colour, 255), anchor="mm")

        col_w = (W - 2 * M - 56 - 2 * 24) // 3
        for i, (value, label, _frac) in enumerate(card["metrics"]):
            x = M + 28 + i * (col_w + 24)
            d.text((x, y0 + 90), value, font=font(42, "bold"), fill=rgba(TEXT, 255), anchor="la")
            d.text((x, y0 + 140), label, font=font(21, "regular"), fill=rgba(MUTED, 255), anchor="la")
        for i, (_value, _label, frac) in enumerate(card["metrics"]):
            x = M + 28 + i * (col_w + 24)
            canvas = metric_bar(canvas, x, y0 + 176, col_w, frac, colour)
        d = ImageDraw.Draw(canvas)
        d.text((M + 30, y0 + 204), card["note"], font=font(22, "regular"), fill=rgba(TEXT_SOFT, 255), anchor="la")
        y0 += card_h + 18

    cta_y = y0 + 12
    cta_h = 178
    canvas = glass_panel(canvas, (M, cta_y, W - M, cta_y + cta_h), radius=28, fill_alpha=22, outline_alpha=64)
    d = ImageDraw.Draw(canvas)
    d.text((M + 34, cta_y + 26), "Private, local, and actually tested.", font=font(34, "bold"), fill=rgba(TEXT, 255), anchor="la")
    d.text((M + 34, cta_y + 78), "182 offline tests + live end-to-end runs with both installed models.", font=font(24, "regular"), fill=rgba(TEXT_SOFT, 255), anchor="la")
    btn_label = "Code, Windows EXE + installer on GitHub → link in comments"
    bf = font(22, "semibold")
    bw = int(d.textlength(btn_label, font=bf) + 44)
    bx = M + 34
    by = cta_y + 118
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    ld.rounded_rectangle((bx, by, bx + bw, by + 44), 22, fill=rgba(MINT, 235))
    canvas = composite_layer(canvas, layer)
    d = ImageDraw.Draw(canvas)
    d.text((bx + bw / 2, by + 22), btn_label, font=bf, fill=rgba((8, 20, 26), 255), anchor="mm")

    fy = cta_y + cta_h + 22
    fy = draw_paragraph(
        canvas, M, fy,
        "Measured 26 Dec 2026: one synthetic 1280×800 screenshot, schema-constrained JSON, cold start included, 8 CPU threads, num_ctx 4096, num_predict 768. 2B end-to-end pipeline: 57.4 s · 4B pipeline: 132.6 s. 4B is optional and was not measured as more accurate. v1.0.0 build is unsigned.",
        font(19, "regular"), FAINT, 936, 27,
    )

    footer(canvas, 4)
    canvas.convert("RGB").save(out, "PNG", optimize=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Render the DeskBuddy LinkedIn carousel slides.")
    parser.add_argument("--out", required=True, help="Folder to write the four PNG slides into")
    args = parser.parse_args()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    targets = [
        ("01-cover.png", slide_cover),
        ("02-private-by-design.png", slide_privacy),
        ("03-see-your-day.png", slide_product),
        ("04-benchmarks.png", slide_benchmarks),
    ]
    for name, fn in targets:
        path = out_dir / name
        fn(path)
        with Image.open(path) as im:
            print(f"{path.name}: {im.size[0]}x{im.size[1]} ({path.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
