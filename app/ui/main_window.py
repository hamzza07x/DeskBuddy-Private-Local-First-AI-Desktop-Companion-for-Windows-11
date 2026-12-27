"""Main dashboard window: sidebar navigation, top status bar, pages and toast overlay."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app import __version__
from app.mascot.states import MascotState
from app.ui import theme
from app.ui.async_utils import TaskRunner
from app.ui.context import UiContext
from app.ui.views.activity import ActivityPage
from app.ui.views.insights import InsightsPage
from app.ui.views.overview import OverviewPage
from app.ui.views.reports import ReportsPage
from app.ui.views.settings import SettingsPage
from app.ui.widgets import LiquidBackground, MascotBadge, Pill, Toast, make_label

NAV_ITEMS: list[tuple[str, str]] = [
    ("overview", "Overview"),
    ("activity", "Activity Timeline"),
    ("insights", "Productivity Insights"),
    ("reports", "Reports"),
    ("settings", "Settings"),
]


class MainWindow(QMainWindow):
    onboardingRequested = Signal()
    hiddenToTray = Signal()

    def __init__(self, app_service: Any, parent: QWidget | None = None):
        super().__init__(parent)
        self.app = app_service
        self._allow_close = False
        self._dirty_pages: set[str] = set()
        self._last_day: str | None = None
        self.setWindowTitle("DeskBuddy")
        self.resize(1280, 840)
        self.setMinimumSize(1040, 700)

        self.runner = TaskRunner(self, max_threads=4)
        root = LiquidBackground(self)
        root.setObjectName("liquidRoot")
        self.setCentralWidget(root)
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # ---------------------------------------------------------------- sidebar
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(226)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(16, 20, 14, 16)
        side.setSpacing(6)

        brand = QHBoxLayout()
        brand.setSpacing(10)
        self.side_mascot = MascotBadge(MascotState.IDLE, size=46)
        brand.addWidget(self.side_mascot)
        brand_text = QVBoxLayout()
        brand_text.setSpacing(0)
        title = make_label("DeskBuddy", "cardTitle")
        title.setStyleSheet("font-size: 17px; font-weight: 750;")
        brand_text.addWidget(title)
        brand_text.addWidget(make_label("private local companion", "hintLabel"))
        brand.addLayout(brand_text, 1)
        side.addLayout(brand)
        side.addSpacing(18)

        self.nav_buttons: dict[str, QPushButton] = {}
        for key, label in NAV_ITEMS:
            button = QPushButton(label)
            button.setObjectName("navButton")
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setMinimumHeight(40)
            button.setToolTip(f"Open {label} (Ctrl+{NAV_ITEMS.index((key, label)) + 1})")
            button.clicked.connect(lambda _=False, page_key=key: self.navigate(page_key))
            side.addWidget(button)
            self.nav_buttons[key] = button
        side.addStretch(1)

        privacy_card = QFrame()
        privacy_card.setObjectName("inlineBox")
        privacy_layout = QVBoxLayout(privacy_card)
        privacy_layout.setContentsMargins(12, 10, 12, 10)
        privacy_layout.setSpacing(3)
        privacy_layout.addWidget(make_label("100% local", "cardTitle"))
        privacy_layout.addWidget(make_label(
            "Screenshots, AI analysis and insights stay on this PC. Emails only leave after your approval.",
            "hintLabel", wrap=True,
        ))
        side.addWidget(privacy_card)
        side.addSpacing(6)
        version_label = make_label(f"DeskBuddy v{__version__}", "hintLabel")
        version_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        side.addWidget(version_label)
        layout.addWidget(sidebar)

        # ---------------------------------------------------------------- main area
        main_col = QVBoxLayout()
        main_col.setContentsMargins(0, 0, 0, 0)
        main_col.setSpacing(0)

        top_bar = QFrame()
        top_bar.setObjectName("topBar")
        top_bar.setFixedHeight(50)
        top_layout = QHBoxLayout(top_bar)
        top_layout.setContentsMargins(28, 10, 24, 2)
        top_layout.setSpacing(8)
        self.top_page_label = make_label("Overview", "cardTitle")
        self.top_page_label.setStyleSheet("color: #b9c5e2; font-size: 13px;")
        top_layout.addWidget(self.top_page_label)
        top_layout.addStretch(1)
        self.top_privacy_pill = Pill("Local only · no cloud", theme.MINT)
        top_layout.addWidget(self.top_privacy_pill)
        self.top_monitor_pill = Pill("Monitoring off", theme.MUTED)
        top_layout.addWidget(self.top_monitor_pill)
        main_col.addWidget(top_bar)

        # context shared with pages
        self.ctx = UiContext(
            app=app_service,
            runner=self.runner,
            notify=self.notify,
            navigate=self.navigate,
            refresh_shell=self.refresh_shell,
            generate_report=self._generate_report_async,
            check_model=self._check_model_async,
            reset_mascot_position=None,
        )

        self.stack = QStackedWidget()
        self.pages: dict[str, QWidget] = {}
        self.overview_page = OverviewPage(self.ctx)
        self.activity_page = ActivityPage(self.ctx)
        self.insights_page = InsightsPage(self.ctx)
        self.reports_page = ReportsPage(self.ctx)
        self.settings_page = SettingsPage(self.ctx)
        for key, page in (
            ("overview", self.overview_page),
            ("activity", self.activity_page),
            ("insights", self.insights_page),
            ("reports", self.reports_page),
            ("settings", self.settings_page),
        ):
            self.pages[key] = page
            self.stack.addWidget(page)
        main_col.addWidget(self.stack, 1)
        layout.addLayout(main_col, 1)

        self.toast = Toast(root)
        self.toast.raise_()

        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(320)
        self._refresh_timer.timeout.connect(self._run_scheduled_refresh)

        self.nav_buttons["overview"].setChecked(True)
        self.stack.setCurrentWidget(self.overview_page)
        self._on_pages_ready()

    # ------------------------------------------------------------------ setup helpers
    def _on_pages_ready(self) -> None:
        # First paint with whatever is already cached; controller fills model state.
        try:
            self.refresh_shell()
        except Exception:
            pass

    def set_reset_mascot_position(self, callback) -> None:
        self.ctx.reset_mascot_position = callback

    # ------------------------------------------------------------------ notifications
    def notify(self, text: str, kind: str = "info") -> None:
        if not text:
            return
        self.toast.show_message(text, kind)
        self._place_toast()

    def _place_toast(self) -> None:
        if not self.toast.isVisible():
            return
        parent = self.toast.parentWidget()
        if parent is None:
            return
        self.toast.adjustSize()
        x = max(16, (parent.width() - self.toast.width()) // 2)
        y = max(16, parent.height() - self.toast.height() - 26)
        self.toast.move(x, y)
        self.toast.raise_()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._place_toast()

    # ------------------------------------------------------------------ navigation
    def navigate(self, key: str, payload: dict[str, Any] | None = None) -> None:
        if key in {"onboarding", "onboarding_dialog"}:
            self.onboardingRequested.emit()
            return
        if key not in self.pages:
            key = "overview"
        page = self.pages[key]
        self.stack.setCurrentWidget(page)
        button = self.nav_buttons.get(key)
        if button is not None and not button.isChecked():
            button.setChecked(True)
        label = dict(NAV_ITEMS).get(key, key.title())
        self.top_page_label.setText(label)
        payload = payload or {}
        if key == "settings" and payload.get("section"):
            self.settings_page.show_section(str(payload["section"]))
        if key in {"activity", "insights"} and payload.get("date"):
            page.show_date(str(payload["date"]))
            self._dirty_pages.discard(key)
        if key == "reports" and payload.get("report_date"):
            self.reports_page.show_date(str(payload["report_date"]))
            self._dirty_pages.discard(key)
        try:
            page.refresh()
        except Exception:
            import logging
            logging.getLogger(__name__).exception("Refreshing %s page failed", key)
        self._dirty_pages.discard(key)
        self.refresh_shell()
        self._place_toast()

    def current_page_key(self) -> str:
        current = self.stack.currentWidget()
        for key, page in self.pages.items():
            if page is current:
                return key
        return "overview"

    def mark_dirty(self, *keys: str) -> None:
        for key in keys:
            if key in self.pages:
                self._dirty_pages.add(key)
        self._refresh_timer.start()

    def _run_scheduled_refresh(self) -> None:
        current = self.current_page_key()
        keys = set(self._dirty_pages)
        self._dirty_pages.clear()
        # The settings page is never auto-reloaded (it can hold unsaved edits).
        keys.discard("settings")
        if current in keys:
            try:
                self.pages[current].refresh()
            except Exception:
                import logging
                logging.getLogger(__name__).exception("Scheduled refresh of %s failed", current)
            keys.discard(current)
        # Pages that are not visible stay dirty until shown; keep Overview fresh when visible.
        self._dirty_pages = keys
        self.refresh_shell()

    def refresh_visible_page(self) -> None:
        """Immediately re-render the page in front (used after pause/resume/settings changes)."""
        key = self.current_page_key()
        if key == "settings":
            self.settings_page.update_model_status()
        else:
            try:
                self.pages[key].refresh()
            except Exception:
                import logging
                logging.getLogger(__name__).exception("Refreshing visible page %s failed", key)
            self._dirty_pages.discard(key)
        self.refresh_shell()

    def on_day_updated(self, day_str: str) -> None:
        dirty = ["overview", "reports"]
        if self.activity_page._date.isoformat() == day_str:
            dirty.append("activity")
        if self.insights_page._date.isoformat() == day_str:
            dirty.append("insights")
        self.mark_dirty(*dirty)

    def on_report_generated(self, day_str: str) -> None:
        self.mark_dirty("overview", "reports")
        try:
            self.reports_page.show_date(day_str)
        except Exception:
            pass

    # ------------------------------------------------------------------ shell refresh
    def set_mascot_state(self, state: MascotState) -> None:
        self.side_mascot.set_state(state)

    def refresh_shell(self) -> None:
        app = self.app
        try:
            monitoring = app.monitoring_state()
        except Exception:
            monitoring = None
        if monitoring is not None:
            accent = theme.MINT if monitoring.active else (
                theme.GOLD if monitoring.reason in {"paused", "outside_schedule"} else theme.MUTED
            )
            self.top_monitor_pill.set_accent(accent, monitoring.label)
        status = self.ctx.model_status
        if status is not None:
            if status.model_available:
                self.top_privacy_pill.set_accent(theme.MINT, f"Local AI ready · {status.effective_model}")
            elif not status.ollama_installed:
                self.top_privacy_pill.set_accent(theme.GOLD, "Local AI · Ollama not installed")
            else:
                self.top_privacy_pill.set_accent(theme.GOLD, "Local AI · model not ready")
        settings = app.current_settings()
        mode = "low-resource" if settings.ai.low_resource_mode else "standard"
        self.setWindowTitle(f"DeskBuddy — {dict(NAV_ITEMS).get(self.current_page_key(), 'Dashboard')} ({mode})")

    # ------------------------------------------------------------------ background actions
    def _generate_report_async(self, day_str: str) -> None:
        app = self.app
        self.notify(f"Generating report for {day_str}…", "info")

        def _work():
            return app.generate_report(day_str)

        def _done(result: Any) -> None:
            self.on_report_generated(day_str)
            self.reports_page.show_date(day_str)
            generated = result.get("generated_at", "")[:16].replace("T", " ") if isinstance(result, dict) else ""
            self.notify(f"Report for {day_str} generated ({generated}).", "info")
            self.mark_dirty("overview", "reports", "activity", "insights")

        def _error(message: str) -> None:
            self.notify(f"Report generation failed: {message}", "error")

        self.runner.run(_work, on_done=_done, on_error=_error)

    def _check_model_async(self, force: bool = False) -> None:
        app = self.app
        if self.ctx.model_checking:
            return
        self.ctx.model_checking = True
        try:
            self.settings_page.update_model_status()
        except Exception:
            pass
        settings = app.current_settings()

        def _work():
            return app.model_manager.refresh_status(
                settings, auto_start_server=bool(force and settings.ai.auto_start_ollama),
                use_cache_seconds=0.0 if force else 5.0,
            )

        def _done(status: Any) -> None:
            self.ctx.model_checking = False
            self.ctx.model_status = status
            try:
                self.settings_page.update_model_status(status)
            except Exception:
                pass
            self.overview_page._refresh_model_card()
            self.refresh_shell()
            self.mark_dirty("overview")

        def _error(message: str) -> None:
            self.ctx.model_checking = False
            try:
                self.settings_page.update_model_status()
            except Exception:
                pass

        self.runner.run(_work, on_done=_done, on_error=_error)

    def shutdown_ui(self) -> None:
        self._refresh_timer.stop()
        self.runner.shutdown(800)

    # ------------------------------------------------------------------ close => tray
    def allow_close(self) -> None:
        self._allow_close = True

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._allow_close:
            self.shutdown_ui()
            event.accept()
            return
        event.ignore()
        self.hide()
        self.hiddenToTray.emit()
