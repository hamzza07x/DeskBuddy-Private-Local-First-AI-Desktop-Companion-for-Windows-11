"""System tray icon and menu (mirrors the mascot's context menu)."""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from app.mascot.states import MascotState, coerce_state
from app.mascot.window import render_mascot_pixmap


def tray_icon_for_state(state: MascotState | str = MascotState.IDLE, size: int = 64) -> QIcon:
    icon = QIcon()
    for px in (24, 32, 48, 64, 128):
        icon.addPixmap(render_mascot_pixmap(coerce_state(state), px, phase=0.8))
    return icon


class TrayController(QObject):
    openDashboardRequested = Signal()
    pauseRequested = Signal()
    resumeRequested = Signal()
    todayActivityRequested = Signal()
    generateReportRequested = Signal()
    settingsRequested = Signal()
    exitRequested = Signal()

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.tray = QSystemTrayIcon(tray_icon_for_state(MascotState.IDLE), self)
        self.tray.setToolTip("DeskBuddy — private local companion")
        menu = QMenu()
        self.act_open = QAction("Open Dashboard", menu)
        self.act_open.triggered.connect(self.openDashboardRequested.emit)
        menu.addAction(self.act_open)
        menu.addSeparator()
        self.act_pause = QAction("Pause Monitoring", menu)
        self.act_pause.triggered.connect(self.pauseRequested.emit)
        menu.addAction(self.act_pause)
        self.act_resume = QAction("Resume Monitoring", menu)
        self.act_resume.triggered.connect(self.resumeRequested.emit)
        menu.addAction(self.act_resume)
        menu.addSeparator()
        self.act_today = QAction("Today’s Activity", menu)
        self.act_today.triggered.connect(self.todayActivityRequested.emit)
        menu.addAction(self.act_today)
        self.act_report = QAction("Generate Report", menu)
        self.act_report.triggered.connect(self.generateReportRequested.emit)
        menu.addAction(self.act_report)
        self.act_settings = QAction("Settings", menu)
        self.act_settings.triggered.connect(self.settingsRequested.emit)
        menu.addAction(self.act_settings)
        menu.addSeparator()
        self.act_exit = QAction("Exit", menu)
        self.act_exit.triggered.connect(self.exitRequested.emit)
        menu.addAction(self.act_exit)
        self.menu = menu
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_activated)
        self._icon_state: MascotState | None = None
        self._icon_cache: dict[MascotState, QIcon] = {}

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.openDashboardRequested.emit()

    def show(self) -> None:
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()

    def hide(self) -> None:
        self.tray.hide()

    def update_state(self, state: MascotState | str, *, monitoring_enabled: bool, monitoring_active: bool, tooltip: str = "") -> None:
        state = coerce_state(state)
        if state != self._icon_state:
            icon = self._icon_cache.get(state)
            if icon is None:
                icon = tray_icon_for_state(state)
                self._icon_cache[state] = icon
            self.tray.setIcon(icon)
            self._icon_state = state
        if tooltip:
            self.tray.setToolTip(tooltip)
        self.act_pause.setEnabled(bool(monitoring_enabled))
        self.act_resume.setEnabled(not bool(monitoring_enabled) or not bool(monitoring_active))
        self.act_open.setText("Open Dashboard")
        self.act_open.setFont(self.act_open.font())
