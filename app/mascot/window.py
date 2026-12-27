"""Transparent, always-on-top, non-focus-stealing mascot window."""

from __future__ import annotations

import ctypes
import logging
import sys

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QGuiApplication, QPainter, QPixmap
from PySide6.QtWidgets import QMenu, QWidget

from app.mascot.renderer import paint_mascot, paint_status_pill
from app.mascot.states import (
    ANIMATION_INTERVAL_MS,
    LOW_RESOURCE_INTERVAL_MS,
    MascotState,
    coerce_state,
)

logger = logging.getLogger(__name__)

GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WS_EX_APPWINDOW = 0x00040000
SW_SHOWNOACTIVATE = 4


def render_mascot_pixmap(
    state: MascotState | str = MascotState.IDLE,
    size: int = 256,
    *,
    phase: float = 0.0,
    badge_text: str | None = None,
    badge_active: bool = False,
    badge_accent: str = "#8BE9D0",
) -> QPixmap:
    """Render a transparent mascot image for icons/previews/assets."""
    size = int(size)
    pill_h = max(18, int(size * 0.16)) if badge_text else 0
    height = size + (pill_h + 4 if badge_text else 0)
    pixmap = QPixmap(size, height)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    paint_mascot(painter, QRectF(0, 0, size, size), state, phase)
    if badge_text:
        paint_status_pill(
            painter, QRectF(0, size + 2, size, pill_h), badge_text,
            active=badge_active, accent=badge_accent, phase=phase,
        )
    painter.end()
    return pixmap


class MascotWindow(QWidget):
    openDashboardRequested = Signal()
    pauseRequested = Signal()
    resumeRequested = Signal()
    todayActivityRequested = Signal()
    generateReportRequested = Signal()
    settingsRequested = Signal()
    exitRequested = Signal()
    positionChanged = Signal(int, int)

    def __init__(self, size_px: int = 150, opacity: float = 1.0, parent: QWidget | None = None):
        super().__init__(parent)
        self._size_px = max(96, int(size_px))
        self._pill_h = max(22, int(self._size_px * 0.17))
        self._state: MascotState = MascotState.IDLE
        self._phase = 0.0
        self._monitoring_enabled = False
        self._monitoring_active = False
        self._monitoring_warning = False
        self._status_text = "Monitoring off"
        self._status_accent = "#8EA0C2"
        self._warn_text = ""
        self._animations_enabled = True
        self._low_resource = False
        self._dragging = False
        self._drag_offset = QPoint()
        self._temporary_token = 0
        self._temp_token = -1
        self._revert_state: MascotState | None = None
        self._base_state: MascotState = MascotState.IDLE

        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setWindowTitle("DeskBuddy Mascot")
        self.setToolTip("DeskBuddy mascot — drag to move, right-click for options")
        self.setWindowOpacity(max(0.45, min(1.0, float(opacity))))
        self._apply_size()

        self._timer = QTimer(self)
        self._timer.setInterval(ANIMATION_INTERVAL_MS)
        self._timer.timeout.connect(self._on_tick)
        self._temp_timer = QTimer(self)
        self._temp_timer.setSingleShot(True)
        self._temp_timer.timeout.connect(self._revert_temporary)

    # ------------------------------------------------------------------ geometry
    def _apply_size(self) -> None:
        width = max(self._size_px, 138)
        self._mascot_rect = QRectF((width - self._size_px) / 2.0, 0, self._size_px, self._size_px)
        self._pill_rect = QRectF(width * 0.045, self._size_px + 3, width * 0.91, self._pill_h)
        self.setFixedSize(QSize(width, self._size_px + self._pill_h + 6))

    def apply_settings_size(self, size_px: int) -> None:
        new_size = max(96, min(260, int(size_px)))
        if new_size == self._size_px:
            return
        center = self.geometry().center()
        self._size_px = new_size
        self._pill_h = max(22, int(self._size_px * 0.17))
        self._apply_size()
        self.move(center.x() - self.width() // 2, center.y() - self.height() // 2)
        self._clamp_to_screen()
        self.positionChanged.emit(self.x(), self.y())
        self.update()

    def apply_opacity(self, opacity: float) -> None:
        self.setWindowOpacity(max(0.45, min(1.0, float(opacity))))

    def restore_position(self, x: int | None, y: int | None) -> None:
        if x is None or y is None:
            self.move_to_default_corner()
            return
        self.move(int(x), int(y))
        self._clamp_to_screen()

    def move_to_default_corner(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            self.move(60, 60)
            return
        area = screen.availableGeometry()
        self.move(area.right() - self.width() - 26, area.bottom() - self.height() - 26)
        self._clamp_to_screen()

    def _clamp_to_screen(self) -> None:
        screens = QGuiApplication.screens()
        if not screens:
            return
        geometry = self.frameGeometry()
        target = QGuiApplication.screenAt(geometry.center()) or QGuiApplication.primaryScreen()
        if target is None:
            return
        area = target.availableGeometry()
        x = min(max(self.x(), area.left()), max(area.left(), area.right() - self.width()))
        y = min(max(self.y(), area.top()), max(area.top(), area.bottom() - self.height()))
        if (x, y) != (self.x(), self.y()):
            self.move(x, y)

    # ------------------------------------------------------------------ state API
    def state(self) -> MascotState:
        return self._state

    def set_state(self, state: MascotState | str) -> None:
        current = coerce_state(state)
        self._temporary_token += 1
        self._temp_timer.stop()
        self._revert_state = None
        self._base_state = current
        if current != self._state:
            self._state = current
            self.update()

    def set_base_state(self, state: MascotState | str) -> None:
        """Update the ongoing state without cancelling a temporary Happy flash."""
        self._base_state = coerce_state(state)
        if self._revert_state is None and self._state != self._base_state:
            self._state = self._base_state
            self.update()

    def flash_state(self, state: MascotState | str, duration_ms: int = 4200) -> None:
        """Show a temporary state (e.g. Happy) and then fall back to the base state."""
        temporary = coerce_state(state)
        base = self._base_state
        self._temporary_token += 1
        self._temp_token = self._temporary_token
        self._revert_state = base
        self._state = temporary
        self.update()
        self._temp_timer.stop()
        self._temp_timer.start(max(600, int(duration_ms)))

    def _revert_temporary(self) -> None:
        if self._temp_token != self._temporary_token:
            return
        self._revert_state = None
        self._state = self._base_state
        self.update()

    def set_monitoring_indicator(
        self,
        *,
        monitoring_enabled: bool,
        monitoring_active: bool,
        status_text: str,
        accent: str = "#8BE9D0",
        warning: bool = False,
    ) -> None:
        self._monitoring_enabled = bool(monitoring_enabled)
        self._monitoring_active = bool(monitoring_active)
        self._status_text = status_text
        self._status_accent = accent
        self._monitoring_warning = bool(warning)
        self.update()

    def set_animation_options(self, *, enabled: bool, low_resource: bool = False) -> None:
        self._animations_enabled = bool(enabled)
        self._low_resource = bool(low_resource)
        self._timer.setInterval(LOW_RESOURCE_INTERVAL_MS if low_resource else ANIMATION_INTERVAL_MS)
        if not enabled:
            self._timer.stop()
            self._phase = 0.6
            self.update()
        elif self.isVisible():
            if not self._timer.isActive():
                self._timer.start()

    def _on_tick(self) -> None:
        self._phase += (self._timer.interval() / 1000.0)
        if self._phase > 1000.0:
            self._phase = self._phase % 100.0
        self.update()

    # ------------------------------------------------------------------ events
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._apply_native_flags()
        if self._animations_enabled and not self._timer.isActive():
            self._timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._timer.stop()
        super().hideEvent(event)

    def _apply_native_flags(self) -> None:
        if sys.platform != "win32":
            return
        try:
            hwnd = int(self.winId())
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.GetWindowLongW.restype = ctypes.c_long
            user32.GetWindowLongW.argtypes = (ctypes.c_void_p, ctypes.c_int)
            user32.SetWindowLongW.restype = ctypes.c_long
            user32.SetWindowLongW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_long)
            style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            style = (style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
            user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
        except Exception:
            logger.debug("Could not apply native no-activate style", exc_info=True)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        paint_mascot(painter, self._mascot_rect, self._state, self._phase)
        paint_status_pill(
            painter, self._pill_rect, self._status_text,
            active=self._monitoring_active, accent=self._status_accent,
            phase=self._phase, warning=self._monitoring_warning,
        )
        painter.end()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._dragging and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._dragging:
            self._dragging = False
            self._clamp_to_screen()
            self.positionChanged.emit(self.x(), self.y())
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.openDashboardRequested.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu { background: #111a2e; color: #e9eefc; border: 1px solid rgba(255,255,255,0.14);"
            " border-radius: 10px; padding: 6px; font: 13px 'Segoe UI'; }"
            "QMenu::item { padding: 7px 22px 7px 14px; border-radius: 6px; }"
            "QMenu::item:selected { background: rgba(139,233,208,0.16); color: #8BE9D0; }"
            "QMenu::item:disabled { color: #64748b; }"
            "QMenu::separator { height: 1px; background: rgba(255,255,255,0.10); margin: 5px 8px; }"
        )
        open_action = QAction("Open Dashboard", menu)
        open_action.triggered.connect(self.openDashboardRequested.emit)
        menu.addAction(open_action)
        menu.addSeparator()

        pause_action = QAction("Pause Monitoring", menu)
        pause_action.setEnabled(self._monitoring_enabled)
        pause_action.triggered.connect(self.pauseRequested.emit)
        menu.addAction(pause_action)

        resume_action = QAction("Resume Monitoring", menu)
        resume_action.setEnabled(not self._monitoring_enabled)
        resume_action.triggered.connect(self.resumeRequested.emit)
        menu.addAction(resume_action)

        today_action = QAction("Today’s Activity", menu)
        today_action.triggered.connect(self.todayActivityRequested.emit)
        menu.addAction(today_action)

        report_action = QAction("Generate Report", menu)
        report_action.triggered.connect(self.generateReportRequested.emit)
        menu.addAction(report_action)

        settings_action = QAction("Settings", menu)
        settings_action.triggered.connect(self.settingsRequested.emit)
        menu.addAction(settings_action)
        menu.addSeparator()

        exit_action = QAction("Exit", menu)
        exit_action.triggered.connect(self.exitRequested.emit)
        menu.addAction(exit_action)

        menu.exec(event.globalPos())
        event.accept()
