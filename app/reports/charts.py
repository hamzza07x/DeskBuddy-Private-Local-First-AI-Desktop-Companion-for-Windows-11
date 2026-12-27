"""Inline SVG chart builders for self-contained HTML reports (no JS)."""

from __future__ import annotations

import html
import math
from typing import Any

CATEGORY_COLORS: dict[str, str] = {
    "Programming": "#8BE9D0",
    "Software Development": "#6EE7B7",
    "Computer Science Learning": "#7DD3FC",
    "Research": "#B9A7FF",
    "Reading": "#A5B4FC",
    "Writing": "#FFC5A8",
    "University Work": "#93C5FD",
    "Project Development": "#C4B5FD",
    "Design": "#FF9CC8",
    "Content Creation": "#F9A8D4",
    "Communication": "#FFD166",
    "Administration": "#FDBA74",
    "Entertainment": "#FCA5A5",
    "Social Media": "#F0ABFC",
    "General Browsing": "#94A3B8",
    "Idle or Uncertain": "#64748B",
}

CLASSIFICATION_COLORS: dict[str, str] = {
    "productive": "#8BE9D0",
    "neutral": "#93C5FD",
    "distracting": "#FFC5A8",
    "uncertain": "#64748B",
}

FALLBACK_COLORS = list(CATEGORY_COLORS.values())


def color_for_category(name: str) -> str:
    return CATEGORY_COLORS.get(name, FALLBACK_COLORS[sum(ord(c) for c in name) % len(FALLBACK_COLORS)])


def color_for_classification(name: str) -> str:
    return CLASSIFICATION_COLORS.get(name, "#64748B")


def donut_chart(distribution: dict[str, float], *, unit: str = "min est.", size: int = 240) -> str:
    """Return an accessible inline SVG donut chart, or an empty string without data."""
    items = [(name, float(value)) for name, value in distribution.items() if float(value) > 0]
    if not items:
        return ""
    total = sum(value for _, value in items)
    if total <= 0:
        return ""
    radius = 78.0
    circumference = 2 * math.pi * radius
    center = size / 2
    parts: list[str] = []
    offset = 0.0
    for name, value in items:
        fraction = value / total
        dash = max(0.0, fraction * circumference - 2.0)
        colour = html.escape(color_for_category(name), quote=True)
        parts.append(
            f'<circle cx="{center:.0f}" cy="{center:.0f}" r="{radius:.0f}" fill="none" '
            f'stroke="{colour}" stroke-width="26" stroke-linecap="round" '
            f'stroke-dasharray="{dash:.2f} {circumference - dash:.2f}" '
            f'stroke-dashoffset="{-offset:.2f}" transform="rotate(-90 {center:.0f} {center:.0f})">'
            f'<title>{html.escape(name)}: {value:.1f} {html.escape(unit)}</title></circle>'
        )
        offset += fraction * circumference
    centre_label = html.escape(f"{total:.0f}")
    centre_sub = html.escape("minutes est.")
    legend = "".join(
        f'<li><span class="swatch" style="background:{html.escape(color_for_category(name), quote=True)}"></span>'
        f'<span class="legend-name">{html.escape(name)}</span>'
        f'<span class="legend-value">{value:.1f} min</span></li>'
        for name, value in items
    )
    return (
        f'<div class="donut-wrap"><svg class="donut" viewBox="0 0 {size} {size}" role="img" '
        f'aria-label="Estimated time by activity category">{"".join(parts)}'
        f'<text x="{center:.0f}" y="{center - 4:.0f}" text-anchor="middle" class="donut-total">{centre_label}</text>'
        f'<text x="{center:.0f}" y="{center + 16:.0f}" text-anchor="middle" class="donut-sub">{centre_sub}</text>'
        f'</svg><ul class="legend">{legend}</ul></div>'
    )


def horizontal_bars(
    distribution: dict[str, float],
    *,
    total_seconds: float,
    colors: dict[str, str] | None = None,
    limit: int = 8,
    unit_suffix: str = "min est.",
    default_color: str | None = None,
) -> str:
    """Return inline SVG/HTML horizontal bars. No chart is drawn without data."""
    items = [(name, float(value)) for name, value in distribution.items() if float(value) > 0][:limit]
    if not items:
        return ""
    peak = max(value for _, value in items) or 1.0
    rows: list[str] = []
    for name, value in items:
        width = max(2.0, (value / peak) * 100.0)
        pct = (value * 60.0 / total_seconds * 100.0) if total_seconds > 0 else 0.0
        colour = (colors or {}).get(name) or default_color or color_for_category(name)
        rows.append(
            '<div class="bar-row">'
            f'<div class="bar-label" title="{html.escape(name)}">{html.escape(name)}</div>'
            '<div class="bar-track">'
            f'<div class="bar-fill" style="width:{width:.1f}%;background:{html.escape(colour, quote=True)}"></div>'
            '</div>'
            f'<div class="bar-value">{value:.1f} {html.escape(unit_suffix)} · {pct:.0f}%</div>'
            '</div>'
        )
    return '<div class="bars" role="img" aria-label="Estimated time distribution">' + "".join(rows) + "</div>"


def classification_bar(distribution: dict[str, float], *, total_seconds: float) -> str:
    items = [(name, float(distribution.get(name, 0.0))) for name in ("productive", "neutral", "distracting", "uncertain")]
    items = [(name, value) for name, value in items if value > 0]
    if not items or total_seconds <= 0:
        return ""
    segments: list[str] = []
    for name, value in items:
        pct = value * 60.0 / total_seconds * 100.0
        colour = color_for_classification(name)
        segments.append(
            f'<div class="stack-seg" style="width:{max(1.5, pct):.1f}%;background:{colour}" '
            f'title="{html.escape(name)}: {value:.1f} min est. ({pct:.0f}%)">'
            f'<span>{html.escape(name)} {pct:.0f}%</span></div>'
        )
    return '<div class="stack-bar" role="img" aria-label="Classification split">' + "".join(segments) + "</div>"


def hourly_chart(hourly_seconds: dict[str, dict[str, float]]) -> str:
    """Compact stacked bars by hour; only for hours with observations."""
    if not hourly_seconds:
        return ""
    hours = sorted(int(h) for h in hourly_seconds)
    if not hours:
        return ""
    totals = {int(h): sum(float(v) for v in cats.values()) for h, cats in hourly_seconds.items()}
    peak = max(totals.values()) or 1.0
    width = 760
    height = 190
    pad_left = 16
    pad_bottom = 30
    pad_top = 16
    slot = (width - pad_left * 2) / max(24, len(hours))
    bar_width = min(22.0, slot * 0.62)
    chart_height = height - pad_top - pad_bottom
    parts: list[str] = []
    for index, hour in enumerate(hours):
        x = pad_left + index * slot + (slot - bar_width) / 2
        y_cursor = pad_top + chart_height
        cats = hourly_seconds[str(hour)]
        for cat, seconds in sorted(cats.items(), key=lambda pair: -pair[1]):
            value = float(seconds)
            if value <= 0:
                continue
            segment_h = max(1.0, (value / peak) * chart_height)
            y_cursor -= segment_h
            parts.append(
                f'<rect x="{x:.1f}" y="{y_cursor:.1f}" width="{bar_width:.1f}" height="{segment_h:.1f}" rx="2" '
                f'fill="{html.escape(color_for_category(cat), quote=True)}">'
                f'<title>{hour:02d}:00 · {html.escape(cat)}: {value / 60.0:.1f} min est.</title></rect>'
            )
        parts.append(
            f'<text x="{x + bar_width / 2:.1f}" y="{height - 10}" text-anchor="middle" class="axis-label">{hour:02d}</text>'
        )
    return (
        f'<svg class="hourly" viewBox="0 0 {width} {height}" role="img" aria-label="Estimated observed minutes by hour">'
        f'<line x1="{pad_left}" y1="{pad_top + chart_height}" x2="{width - pad_left}" y2="{pad_top + chart_height}" '
        'stroke="rgba(255,255,255,0.14)" stroke-width="1"/>'
        + "".join(parts)
        + "</svg>"
    )
