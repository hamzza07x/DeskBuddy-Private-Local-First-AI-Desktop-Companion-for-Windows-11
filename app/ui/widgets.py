"""Reusable dark liquid-glass widgets and QPainter charts."""

from __future__ import annotations

import math
from typing import Any, Callable

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.mascot.renderer import paint_mascot
from app.mascot.states import MascotState
from app.mascot.window import render_mascot_pixmap
from app.ui import theme
from app.utils.time_utils import format_duration


# --------------------------------------------------------------------------- helpers
def make_label(
    text: str = "",
    object_name: str | None = None,
    *,
    wrap: bool = False,
    selectable: bool = False,
    align: Qt.AlignmentFlag | None = None,
) -> QLabel:
    label = QLabel(text)
    if object_name:
        label.setObjectName(object_name)
    label.setWordWrap(wrap)
    if selectable:
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    if align is not None:
        label.setAlignment(align)
    return label


def make_button(
    text: str,
    object_name: str | None = None,
    *,
    tooltip: str | None = None,
    on_click: Callable[[], None] | None = None,
) -> QPushButton:
    button = QPushButton(text)
    if object_name:
        button.setObjectName(object_name)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    if tooltip:
        button.setToolTip(tooltip)
    if on_click is not None:
        button.clicked.connect(on_click)
    return button


def divider() -> QFrame:
    line = QFrame()
    line.setObjectName("divider")
    line.setFixedHeight(1)
    line.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    return line


def _rgba(hex_color: str, alpha: float) -> QColor:
    colour = QColor(hex_color)
    colour.setAlphaF(max(0.0, min(1.0, alpha)))
    return colour


def _round_rect_path(rect: QRectF, radius: float) -> QPainterPath:
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    return path


def _elide(painter: QPainter, text: str, width: float) -> str:
    metrics = painter.fontMetrics()
    return metrics.elidedText(str(text), Qt.TextElideMode.ElideRight, max(10, int(width)))


def _font(size: float, weight: QFont.Weight = QFont.Weight.Normal, *, display: bool = False) -> QFont:
    family = "Segoe UI Variable Display" if display else "Segoe UI Variable Text"
    font = QFont(family)
    try:
        # Qt 6.8+ exposes setFamilies() for fallback chains; older builds ignore it.
        font.setFamilies([family, "Segoe UI", "Arial"])
    except Exception:
        pass
    font.setPixelSize(max(8, int(round(size))))
    font.setWeight(weight)
    return font


# --------------------------------------------------------------------------- containers
class LiquidBackground(QWidget):
    """Deep navy gradient with soft liquid-glass colour blobs."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect())
        gradient = QLinearGradient(rect.topLeft(), rect.bottomRight())
        gradient.setColorAt(0.0, QColor("#060a15"))
        gradient.setColorAt(0.45, QColor("#0a1122"))
        gradient.setColorAt(1.0, QColor("#0a0d1e"))
        painter.fillRect(rect, gradient)

        w, h = rect.width(), rect.height()
        blobs = [
            (0.14, 0.10, 0.42, "#8BE9D0", 0.10),
            (0.86, 0.04, 0.38, "#B9A7FF", 0.12),
            (0.72, 0.78, 0.44, "#7DD3FC", 0.07),
            (0.20, 0.88, 0.36, "#FF9CC8", 0.055),
        ]
        for fx, fy, fr, colour, alpha in blobs:
            cx, cy = w * fx, h * fy
            radius = max(w, h) * fr
            radial = QRadialGradient(QPointF(cx, cy), radius)
            radial.setColorAt(0.0, _rgba(colour, alpha))
            radial.setColorAt(0.55, _rgba(colour, alpha * 0.35))
            radial.setColorAt(1.0, _rgba(colour, 0.0))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(radial))
            painter.drawEllipse(QPointF(cx, cy), radius, radius)

        # Subtle top sheen line
        sheen = QLinearGradient(rect.topLeft(), rect.topRight())
        sheen.setColorAt(0.0, QColor(255, 255, 255, 0))
        sheen.setColorAt(0.5, QColor(255, 255, 255, 18))
        sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.fillRect(QRectF(rect.left(), rect.top(), w, 1.0), sheen)
        painter.end()


class GlassCard(QFrame):
    def __init__(self, parent: QWidget | None = None, *, margins: tuple[int, int, int, int] = (20, 18, 20, 18), spacing: int = 12):
        super().__init__(parent)
        self.setObjectName("glassCard")
        self.vbox = QVBoxLayout(self)
        self.vbox.setContentsMargins(*margins)
        self.vbox.setSpacing(spacing)
        self._header: QHBoxLayout | None = None

    def add_header(self, title: str, right_widget: QWidget | None = None, subtitle: str | None = None) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(10)
        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        text_col.addWidget(make_label(title, "cardTitle"))
        if subtitle:
            text_col.addWidget(make_label(subtitle, "hintLabel", wrap=True))
        row.addLayout(text_col, 1)
        if right_widget is not None:
            row.addWidget(right_widget, 0, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight)
        self.vbox.addLayout(row)
        self._header = row
        return row


class StatCard(GlassCard):
    def __init__(self, title: str, accent: str = theme.MINT, parent: QWidget | None = None):
        super().__init__(parent, margins=(18, 15, 18, 15), spacing=5)
        self.accent = accent
        top = QHBoxLayout()
        top.setSpacing(8)
        self._dot = AccentBar(accent)
        top.addWidget(self._dot, 0, Qt.AlignmentFlag.AlignVCenter)
        self._title = make_label(title.upper(), "statLabel")
        top.addWidget(self._title, 1)
        self.vbox.addLayout(top)
        self._value = make_label("—", "statValue")
        self.vbox.addWidget(self._value)
        self._sub = make_label("", "hintLabel", wrap=True)
        self.vbox.addWidget(self._sub)
        self.setMinimumHeight(112)

    def set_data(self, value: str, subtitle: str = "") -> None:
        self._value.setText(value)
        self._sub.setText(subtitle)

    def set_value(self, value: str, subtitle: str | None = None) -> None:
        self._value.setText(value)
        if subtitle is not None:
            self._sub.setText(subtitle)


class AccentBar(QWidget):
    """Small coloured indicator dot/bar used in stat cards."""

    def __init__(self, colour: str, width: int = 8, height: int = 8, parent: QWidget | None = None):
        super().__init__(parent)
        self.colour = colour
        self._w, self._h = width, height
        self.setFixedSize(width + 4, height + 4)

    def set_colour(self, colour: str) -> None:
        self.colour = colour
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(_rgba(self.colour, 0.22))
        painter.drawEllipse(QRectF(0, 0, self._w + 4, self._h + 4))
        painter.setBrush(QColor(self.colour))
        painter.drawEllipse(QRectF(2, 2, self._w, self._h))
        painter.end()


class Banner(QFrame):
    """Inline notice with optional action button."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("banner")
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(16, 12, 14, 12)
        self._layout.setSpacing(12)
        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        self._title = make_label("", "bannerTitle")
        self._body = make_label("", "muted", wrap=True)
        text_col.addWidget(self._title)
        text_col.addWidget(self._body)
        self._layout.addLayout(text_col, 1)
        self._action: Callable[[], None] | None = None
        self.action_button = make_button("Action", "softButton")
        self.action_button.setVisible(False)
        self.action_button.clicked.connect(self._run_action)
        self._layout.addWidget(self.action_button, 0, Qt.AlignmentFlag.AlignVCenter)

    def _run_action(self) -> None:
        if self._action is not None:
            self._action()

    def set_content(
        self,
        title: str,
        body: str = "",
        *,
        kind: str = "info",
        action_text: str | None = None,
        action: Callable[[], None] | None = None,
    ) -> None:
        mapping = {"info": "banner", "warn": "bannerWarn", "danger": "bannerDanger", "lilac": "bannerLilac"}
        self.setObjectName(mapping.get(kind, "banner"))
        self.style().unpolish(self)
        self.style().polish(self)
        self._title.setText(title)
        self._body.setText(body)
        self._body.setVisible(bool(body))
        self._action = action
        if action_text:
            self.action_button.setText(action_text)
            self.action_button.setVisible(True)
        else:
            self.action_button.setVisible(False)


class Pill(QLabel):
    def __init__(self, text: str = "", accent: str = theme.MINT, parent: QWidget | None = None):
        super().__init__(text, parent)
        self.setObjectName("pill")
        self.set_accent(accent)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)

    def set_accent(self, accent: str, text: str | None = None) -> None:
        if text is not None:
            self.setText(text)
        self.setStyleSheet(
            f"QLabel#pill {{ border-radius: 11px; padding: 3px 10px; font-size: 11.5px; font-weight: 700;"
            f" color: {accent}; background: rgba({QColor(accent).red()},{QColor(accent).green()},{QColor(accent).blue()},0.12);"
            f" border: 1px solid rgba({QColor(accent).red()},{QColor(accent).green()},{QColor(accent).blue()},0.34); }}"
        )


class ToggleSwitch(QAbstractButton):
    """Small animated-looking pill toggle (keyboard accessible, checkable)."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(46, 26)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(46, 26)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(1, 2, self.width() - 2, self.height() - 4)
        radius = rect.height() / 2
        if not self.isEnabled():
            track_off, track_on, knob = QColor(255, 255, 255, 16), QColor("#3f6f6a"), QColor("#8b98b5")
        else:
            track_off, track_on, knob = QColor(255, 255, 255, 34), QColor(theme.MINT), QColor("#ffffff")
        painter.setPen(QPen(QColor(255, 255, 255, 36), 1.0))
        if self.isChecked():
            gradient = QLinearGradient(rect.topLeft(), rect.topRight())
            gradient.setColorAt(0.0, QColor("#8be9d0"))
            gradient.setColorAt(1.0, QColor("#b9a7ff"))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(gradient))
        else:
            painter.setBrush(track_off)
            painter.setPen(QPen(QColor(255, 255, 255, 40), 1.0))
        painter.drawRoundedRect(rect, radius, radius)
        knob_d = rect.height() - 6
        knob_x = rect.right() - knob_d - 3 if self.isChecked() else rect.left() + 3
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(4, 8, 18, 70))
        painter.drawEllipse(QRectF(knob_x, rect.top() + 3 + 1.2, knob_d, knob_d))
        painter.setBrush(knob)
        painter.drawEllipse(QRectF(knob_x, rect.top() + 3, knob_d, knob_d))
        painter.end()


class EmptyState(QWidget):
    actionClicked = Signal()

    def __init__(
        self,
        title: str,
        body: str,
        *,
        action_text: str | None = None,
        mascot_state: MascotState | str = MascotState.IDLE,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 34, 24, 34)
        layout.setSpacing(10)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._icon = MascotBadge(mascot_state, size=104)
        layout.addWidget(self._icon, 0, Qt.AlignmentFlag.AlignHCenter)
        self._title = make_label(title, "emptyTitle", wrap=True, align=Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._title)
        self._body = make_label(body, "emptyBody", wrap=True, align=Qt.AlignmentFlag.AlignCenter)
        self._body.setMaximumWidth(520)
        layout.addWidget(self._body, 0, Qt.AlignmentFlag.AlignHCenter)
        self.action_button = make_button(action_text or "Action", "primaryButton")
        self.action_button.setVisible(bool(action_text))
        self.action_button.clicked.connect(self.actionClicked.emit)
        layout.addSpacing(4)
        layout.addWidget(self.action_button, 0, Qt.AlignmentFlag.AlignHCenter)

    def set_content(self, title: str, body: str, action_text: str | None = None, *, mascot_state: MascotState | str | None = None) -> None:
        self._title.setText(title)
        self._body.setText(body)
        self.action_button.setVisible(bool(action_text))
        if action_text:
            self.action_button.setText(action_text)
        if mascot_state is not None:
            self._icon.set_state(mascot_state)


class MascotBadge(QWidget):
    """Static vector mascot used in empty states, onboarding and the sidebar."""

    def __init__(self, state: MascotState | str = MascotState.IDLE, size: int = 92, parent: QWidget | None = None):
        super().__init__(parent)
        self._state = state
        self._size = max(32, int(size))
        self._phase = 0.9
        self.setFixedSize(self._size, self._size)
        self._pixmap: QPixmap | None = None

    def set_state(self, state: MascotState | str, phase: float = 0.9) -> None:
        self._state = state
        self._phase = phase
        self._pixmap = None
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        paint_mascot(painter, QRectF(0, 0, self.width(), self.height()), self._state, self._phase)
        painter.end()


class Toast(QLabel):
    """Transient overlay message attached to a parent widget."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("toast")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setWordWrap(False)
        self.hide()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

    def show_message(self, text: str, kind: str = "info", timeout_ms: int = 4200) -> None:
        self.setObjectName({"info": "toast", "warn": "toastWarn", "error": "toastError"}.get(kind, "toast"))
        self.style().unpolish(self)
        self.style().polish(self)
        self.setText(text)
        self.adjustSize()
        parent = self.parentWidget()
        if parent is not None:
            x = max(16, (parent.width() - self.width()) // 2)
            y = max(16, parent.height() - self.height() - 26)
            self.move(x, y)
        self.raise_()
        self.show()
        self._timer.start(max(1200, int(timeout_ms)))


# --------------------------------------------------------------------------- charts
class DonutChart(QWidget):
    def __init__(self, parent: QWidget | None = None, *, height: int = 210):
        super().__init__(parent)
        self._data: list[tuple[str, float, str]] = []
        self._center_caption = "EST. TOTAL"
        self.setMinimumHeight(height)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._height = height

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(420, self._height)

    def set_data(self, data: dict[str, float] | list[tuple[str, float]], *, color_fn: Callable[[str], str] = theme.category_color) -> None:
        if isinstance(data, dict):
            pairs = list(data.items())
        else:
            pairs = list(data)
        cleaned = [(str(k), float(v), color_fn(str(k))) for k, v in pairs if float(v or 0) > 0]
        cleaned.sort(key=lambda item: -item[1])
        self._data = cleaned
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        if not self._data:
            painter.setPen(QColor(theme.MUTED))
            painter.setFont(_font(13))
            painter.drawText(QRectF(0, 0, w, h), Qt.AlignmentFlag.AlignCenter, "No analyzed activity yet")
            painter.end()
            return
        total = sum(v for _k, v, _c in self._data)
        size = min(h - 16, w * 0.46)
        thickness = max(14.0, size * 0.13)
        cx, cy = 16 + size / 2, h / 2
        ring = QRectF(cx - size / 2 + thickness / 2, cy - size / 2 + thickness / 2, size - thickness, size - thickness)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 18), thickness, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
        painter.drawEllipse(ring)

        start = 90.0
        gap = 1.4 if len(self._data) > 1 else 0.0
        for _label, value, colour in self._data:
            span = 360.0 * (value / total) if total > 0 else 0.0
            if span <= 0:
                continue
            pen = QPen(QColor(colour), thickness, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap)
            painter.setPen(pen)
            draw_span = max(0.5, span - gap)
            painter.drawArc(ring, int((start - draw_span) * 16), int(draw_span * 16))
            start -= span

        # centre text
        painter.setPen(QColor("#f4f7ff"))
        painter.setFont(_font(max(18, size * 0.135), QFont.Weight.Bold, display=True))
        painter.drawText(QRectF(cx - size / 2, cy - size * 0.14, size, size * 0.22), Qt.AlignmentFlag.AlignCenter, format_duration(total * 60))
        painter.setPen(QColor(theme.MUTED))
        painter.setFont(_font(10.5, QFont.Weight.DemiBold))
        painter.drawText(QRectF(cx - size / 2, cy + size * 0.07, size, size * 0.12), Qt.AlignmentFlag.AlignCenter, self._center_caption)

        # legend
        legend_x = cx + size / 2 + 26
        legend_w = w - legend_x - 8
        rows = self._data[:7]
        row_h = 25.0
        total_h = rows.__len__() * row_h
        y = max(8.0, (h - total_h) / 2)
        for label, value, colour in rows:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(colour))
            painter.drawEllipse(QPointF(legend_x + 5, y + row_h / 2), 4.5, 4.5)
            painter.setPen(QColor("#e7edff"))
            painter.setFont(_font(12.5))
            pct = 100.0 * value / total if total > 0 else 0.0
            value_text = f"{pct:.0f}%"
            painter.setFont(_font(12))
            value_w = painter.fontMetrics().horizontalAdvance(value_text) + 10
            painter.setPen(QColor("#e7edff"))
            painter.setFont(_font(12.5))
            painter.drawText(QRectF(legend_x + 16, y, max(20, legend_w - value_w - 16), row_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, _elide(painter, label, legend_w - value_w - 16))
            painter.setPen(QColor(theme.MUTED))
            painter.setFont(_font(12, QFont.Weight.DemiBold))
            painter.drawText(QRectF(legend_x + legend_w - value_w, y, value_w, row_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, value_text)
            y += row_h
        painter.end()


class BarList(QWidget):
    """Horizontal bar rows: label, value text, proportional bar."""

    ROW_H = 38

    def __init__(self, parent: QWidget | None = None, *, empty_text: str = "No data yet"):
        super().__init__(parent)
        self._rows: list[dict[str, Any]] = []
        self._empty_text = empty_text
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_rows(self, rows: list[dict[str, Any]]) -> None:
        """Each row: {label, value_text, fraction (0..1), color}."""
        self._rows = list(rows)
        self.setFixedHeight(max(72, len(self._rows) * self.ROW_H + 8) if self._rows else 72)
        self.updateGeometry()
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802
        height = max(72, len(self._rows) * self.ROW_H + 8) if self._rows else 72
        return QSize(360, height)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if not self._rows:
            painter.setPen(QColor(theme.MUTED))
            painter.setFont(_font(12.5))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self._empty_text)
            painter.end()
            return
        w = float(self.width())
        for index, row in enumerate(self._rows):
            top = index * self.ROW_H + 2.0
            label = str(row.get("label", "—"))
            value_text = str(row.get("value_text", ""))
            fraction = max(0.0, min(1.0, float(row.get("fraction", 0.0))))
            colour = str(row.get("color") or theme.MINT)
            painter.setPen(QColor("#e8edff"))
            painter.setFont(_font(12, QFont.Weight.DemiBold))
            value_w = painter.fontMetrics().horizontalAdvance(value_text) + 8
            painter.setPen(QColor(theme.MUTED))
            painter.drawText(QRectF(w - value_w, top, value_w, 18), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, value_text)
            painter.setPen(QColor("#e9eeff"))
            painter.setFont(_font(12.5, QFont.Weight.DemiBold))
            painter.drawText(QRectF(0, top, w - value_w - 6, 18), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, _elide(painter, label, w - value_w - 6))
            bar_rect = QRectF(0, top + 23, w, 8)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 255, 255, 17))
            painter.drawRoundedRect(bar_rect, 4, 4)
            if fraction > 0:
                fill_w = max(6.0, w * fraction)
                gradient = QLinearGradient(0, 0, fill_w, 0)
                gradient.setColorAt(0.0, _rgba(colour, 0.72))
                gradient.setColorAt(1.0, QColor(colour))
                painter.setBrush(QBrush(gradient))
                painter.drawRoundedRect(QRectF(0, top + 23, fill_w, 8), 4, 4)
        painter.end()


class StackedBar(QWidget):
    """Single stacked bar with legend below (e.g. productive / neutral / distracting)."""

    def __init__(self, parent: QWidget | None = None, *, height: int = 86, empty_text: str = "No data yet"):
        super().__init__(parent)
        self._rows: list[tuple[str, float, str, str]] = []
        self._empty_text = empty_text
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_rows(self, rows: list[dict[str, Any]]) -> None:
        cleaned = []
        for row in rows:
            value = float(row.get("value", 0) or 0)
            if value > 0:
                cleaned.append((str(row.get("label", "")), value, str(row.get("color") or theme.MINT), str(row.get("value_text", ""))))
        self._rows = cleaned
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        if not self._rows:
            painter.setPen(QColor(theme.MUTED))
            painter.setFont(_font(12.5))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self._empty_text)
            painter.end()
            return
        total = sum(item[1] for item in self._rows)
        bar = QRectF(0, 6, w, 18)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255, 18))
        painter.drawRoundedRect(bar, 9, 9)
        clip = _round_rect_path(bar, 9)
        painter.save()
        painter.setClipPath(clip)
        x = 0.0
        for _label, value, colour, _text in self._rows:
            seg_w = w * (value / total) if total > 0 else 0
            painter.setBrush(QColor(colour))
            painter.drawRect(QRectF(x, 6, max(0.0, seg_w - (1.0 if seg_w > 3 else 0.0)), 18))
            x += seg_w
        painter.restore()
        # legend row
        x = 0.0
        y = 40.0
        painter.setFont(_font(11.5))
        metrics = painter.fontMetrics()
        for label, value, colour, _text in self._rows:
            pct = 100.0 * value / total if total > 0 else 0
            text = f"{label} {pct:.0f}%"
            text_w = metrics.horizontalAdvance(text)
            if x + 14 + text_w > w and x > 0:
                break
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(colour))
            painter.drawEllipse(QPointF(x + 4.5, y + 9), 4.0, 4.0)
            painter.setPen(QColor(theme.TEXT_SOFT))
            painter.drawText(QRectF(x + 14, y, text_w + 6, 18), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)
            x += 14 + text_w + 16
        painter.end()


class HourlyChart(QWidget):
    """Stacked hourly bars from ``hourly_seconds: {hour: {category: seconds}}``."""

    def __init__(self, parent: QWidget | None = None, *, height: int = 190):
        super().__init__(parent)
        self._hours: list[tuple[int, list[tuple[str, float, str]]]] = []
        self._max = 0.0
        self.setMinimumHeight(height)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._height = height

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(520, self._height)

    def set_data(self, hourly_seconds: dict[str, dict[str, float]] | None, *, color_fn: Callable[[str], str] = theme.category_color) -> None:
        parsed: list[tuple[int, list[tuple[str, float, str]]]] = []
        max_total = 0.0
        for hour_key, categories in (hourly_seconds or {}).items():
            try:
                hour = int(hour_key)
            except (TypeError, ValueError):
                continue
            segments = [(str(cat), float(sec) / 60.0, color_fn(str(cat))) for cat, sec in (categories or {}).items() if float(sec or 0) > 0]
            if not segments:
                continue
            segments.sort(key=lambda item: -item[1])
            total = sum(item[1] for item in segments)
            max_total = max(max_total, total)
            parsed.append((hour, segments))
        parsed.sort(key=lambda item: item[0])
        self._hours = parsed
        self._max = max_total
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        if not self._hours:
            painter.setPen(QColor(theme.MUTED))
            painter.setFont(_font(12.5))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No hourly data yet")
            painter.end()
            return
        left, right, top, bottom = 44.0, 10.0, 12.0, 28.0
        plot = QRectF(left, top, w - left - right, h - top - bottom)
        # grid
        painter.setFont(_font(10.5))
        for step in range(0, 3):
            frac = step / 2.0
            y = plot.bottom() - frac * plot.height()
            painter.setPen(QPen(QColor(255, 255, 255, 20), 1.0, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            minutes = self._max * frac
            painter.setPen(QColor(theme.FAINT))
            painter.drawText(QRectF(0, y - 8, left - 8, 16), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, f"{minutes:.0f}m")

        first_hour = self._hours[0][0]
        last_hour = self._hours[-1][0]
        span = max(1, last_hour - first_hour + 1)
        slot = plot.width() / span
        bar_w = max(6.0, min(38.0, slot * 0.62))
        by_hour = {hour: segs for hour, segs in self._hours}
        for hour in range(first_hour, last_hour + 1):
            segments = by_hour.get(hour)
            center_x = plot.left() + (hour - first_hour + 0.5) * slot
            if segments:
                total = sum(seg[1] for seg in segments)
                bar_h = plot.height() * (total / self._max if self._max > 0 else 0)
                y_cursor = plot.bottom()
                for _cat, minutes, colour in segments:
                    seg_h = plot.height() * (minutes / self._max if self._max > 0 else 0)
                    seg_rect = QRectF(center_x - bar_w / 2, y_cursor - seg_h, bar_w, max(1.0, seg_h - 1.0))
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(_rgba(colour, 0.88))
                    painter.drawRoundedRect(seg_rect, min(3.0, seg_h / 2), min(3.0, seg_h / 2))
                    y_cursor -= seg_h
            if hour % 3 == 0 or hour == last_hour:
                painter.setPen(QColor(theme.MUTED))
                painter.setFont(_font(10.5))
                painter.drawText(QRectF(center_x - 18, plot.bottom() + 6, 36, 16), Qt.AlignmentFlag.AlignCenter, f"{hour:02d}")
        painter.end()


class MiniBars(QWidget):
    """Compact daily-activity sparkline-style bars for the Overview week strip."""

    def __init__(self, parent: QWidget | None = None, *, height: int = 92):
        super().__init__(parent)
        self._items: list[tuple[str, float, bool]] = []
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._height = height

    def set_data(self, items: list[tuple[str, float, bool]]) -> None:
        """items: (label, observed_minutes, is_selected)."""
        self._items = list(items)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        if not self._items:
            painter.setPen(QColor(theme.MUTED))
            painter.setFont(_font(12))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No summaries yet")
            painter.end()
            return
        count = len(self._items)
        gap = 10.0
        slot = (w - gap * (count - 1)) / count
        max_val = max([v for _l, v, _s in self._items] + [1.0])
        base_y = h - 20.0
        for index, (label, value, selected) in enumerate(self._items):
            x = index * (slot + gap)
            bar_h = max(3.0, (h - 44.0) * (value / max_val)) if value > 0 else 2.0
            rect = QRectF(x, base_y - bar_h, slot, bar_h)
            if selected:
                gradient = QLinearGradient(0, rect.top(), 0, rect.bottom())
                gradient.setColorAt(0.0, QColor(theme.MINT))
                gradient.setColorAt(1.0, QColor(theme.LILAC))
                painter.setBrush(QBrush(gradient))
            else:
                painter.setBrush(QColor(255, 255, 255, 26) if value > 0 else QColor(255, 255, 255, 14))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(rect, min(5.0, slot / 2), min(5.0, slot / 2))
            painter.setPen(QColor("#eef3ff") if selected else QColor(theme.MUTED))
            painter.setFont(_font(10.5, QFont.Weight.DemiBold if selected else QFont.Weight.Normal))
            painter.drawText(QRectF(x, base_y + 4, slot, 16), Qt.AlignmentFlag.AlignCenter, label)
        painter.end()


def classification_rows(distribution: dict[str, float]) -> list[dict[str, Any]]:
    order = ["productive", "neutral", "distracting", "uncertain"]
    labels = {"productive": "Productive", "neutral": "Neutral", "distracting": "Distracting", "uncertain": "Uncertain"}
    total = sum(float(distribution.get(key, 0) or 0) for key in order)
    rows = []
    for key in order:
        value = float(distribution.get(key, 0) or 0)
        if value <= 0:
            continue
        rows.append({
            "label": labels[key],
            "value": value,
            "value_text": f"{format_duration(value * 60)} est. · {100 * value / total:.0f}%" if total > 0 else "",
            "color": theme.classification_color(key),
        })
    return rows
