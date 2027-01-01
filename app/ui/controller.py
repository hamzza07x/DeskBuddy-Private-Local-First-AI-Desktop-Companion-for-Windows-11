"""Qt controller: wires DeskBuddyApplication events to the mascot, tray and dashboard."""

from __future__ import annotations

import logging
from typing import Any

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QApplication, QDialog, QSystemTrayIcon

from app.core.application import DeskBuddyApplication
from app.mascot.states import MascotState
from app.mascot.window import MascotWindow
from app.ui import theme
from app.ui.dialogs import OnboardingDialog
from app.ui.main_window import MainWindow
from app.ui.tray import TrayController
from app.utils.time_utils import now_local

logger = logging.getLogger(__name__)


class _EventBridge(QObject):
    """Re-emits application events on the Qt GUI thread."""

    event = Signal(str, object)


class DeskBuddyController(QObject):
    def __init__(
        self,
        app_service: DeskBuddyApplication,
        *,
        qt_app: QApplication,
        show_dashboard: bool = True,
        minimized: bool = False,
        startup: bool = False,
        smoke_test: bool = False,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self.app = app_service
        self.qt_app = qt_app
        self._show_dashboard_on_boot = bool(show_dashboard)
        self._start_minimized = bool(minimized or startup or smoke_test)
        self._smoke_test = bool(smoke_test)
        self._exiting = False
        self._onboarding_open = False
        self._busy_generating = False
        self._status_tick = 0
        self._tray_message_shown = False

        settings = app_service.current_settings()
        self.mascot = MascotWindow(size_px=settings.mascot.size_px, opacity=settings.mascot.opacity)
        self.mascot.restore_position(settings.mascot.x, settings.mascot.y)
        self.window = MainWindow(app_service)
        self.window.set_reset_mascot_position(self.reset_mascot_position)
        self.tray = TrayController(self)

        self._bridge = _EventBridge(self)
        self._bridge.event.connect(self._handle_event)
        app_service.events.subscribe_all(self._on_bus_event)

        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(4000)
        self._tick_timer.timeout.connect(self._on_status_tick)
        self._model_timer = QTimer(self)
        self._model_timer.setInterval(120_000)
        self._model_timer.timeout.connect(lambda: self.window._check_model_async(False))
        self._pos_timer = QTimer(self)
        self._pos_timer.setSingleShot(True)
        self._pos_timer.setInterval(800)
        self._pos_timer.timeout.connect(self._persist_mascot_position)
        self._boot_timer = QTimer(self)
        self._boot_timer.setSingleShot(True)
        self._boot_timer.setInterval(120)
        self._boot_timer.timeout.connect(self._boot)

        self._wire()

    # ------------------------------------------------------------------ wiring
    def _wire(self) -> None:
        m = self.mascot
        m.openDashboardRequested.connect(lambda: self.open_dashboard("overview"))
        m.pauseRequested.connect(self.pause_monitoring)
        m.resumeRequested.connect(self.resume_monitoring)
        m.todayActivityRequested.connect(self.show_today_activity)
        m.generateReportRequested.connect(self.generate_today_report)
        m.settingsRequested.connect(lambda: self.open_dashboard("settings"))
        m.exitRequested.connect(self.request_exit)
        m.positionChanged.connect(self._on_mascot_moved)

        t = self.tray
        t.openDashboardRequested.connect(lambda: self.open_dashboard("overview"))
        t.pauseRequested.connect(self.pause_monitoring)
        t.resumeRequested.connect(self.resume_monitoring)
        t.todayActivityRequested.connect(self.show_today_activity)
        t.generateReportRequested.connect(self.generate_today_report)
        t.settingsRequested.connect(lambda: self.open_dashboard("settings"))
        t.exitRequested.connect(self.request_exit)

        self.window.onboardingRequested.connect(self.show_onboarding)
        self.window.hiddenToTray.connect(self._on_hidden_to_tray)

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        self._apply_mascot_settings(self.app.current_settings())
        self.mascot.show()
        self.tray.show()
        self._refresh_shell()
        try:
            self.window.overview_page.refresh()
        except Exception:
            logger.exception("Initial overview refresh failed")
        if not self._smoke_test:
            self.window._check_model_async(True)
        self._tick_timer.start()
        self._model_timer.start()
        self._boot_timer.start()

    def _boot(self) -> None:
        if self._exiting:
            return
        settings = self.app.current_settings()
        if not settings.onboarding_complete:
            if not self._start_minimized:
                self._show_window()
                self.window.navigate("overview")
                QTimer.singleShot(260, self.show_onboarding)
            else:
                self.window.navigate("overview")
                self.window.hide()
            return
        if self._show_dashboard_on_boot and not self._start_minimized:
            self._show_window()
            self.window.navigate("overview")
        else:
            self.window.hide()

    def _show_window(self) -> None:
        self.window.setWindowState(self.window.windowState() & ~Qt.WindowState.WindowMinimized)
        self.window.show()
        self.window.raise_()
        self.window.activateWindow()

    def _on_hidden_to_tray(self) -> None:
        if not self._tray_message_shown and self.tray.tray.isVisible():
            self._tray_message_shown = True
            try:
                self.tray.tray.showMessage(
                    "DeskBuddy is still running",
                    "Pip stays on your desktop and DeskBuddy keeps working in the system tray. Right-click the tray icon to reopen the dashboard or exit.",
                    QSystemTrayIcon.MessageIcon.Information,
                    5000,
                )
            except Exception:
                pass

    def request_exit(self) -> None:
        if self._exiting:
            return
        self._exiting = True
        logger.info("Exit requested by user")
        for timer in (self._tick_timer, self._model_timer, self._pos_timer, self._boot_timer):
            try:
                timer.stop()
            except Exception:
                pass
        try:
            self.app.events.unsubscribe_all(self._on_bus_event)
        except Exception:
            pass
        try:
            self.mascot.hide()
            self.tray.hide()
        except Exception:
            pass
        try:
            self.app.shutdown()
        except Exception:
            logger.exception("Error during application shutdown")
        try:
            self.window.allow_close()
            self.window.close()
        except Exception:
            logger.exception("Error closing dashboard")
        self.qt_app.quit()

    # ------------------------------------------------------------------ notifications
    def _notify(self, text: str, kind: str = "info") -> None:
        if not text:
            return
        try:
            self.window.notify(text, kind)
        except Exception:
            pass
        if not self.window.isVisible() and self.tray.tray.isVisible() and self.tray.tray.supportsMessages():
            try:
                icon = QSystemTrayIcon.MessageIcon.Warning if kind in {"warn", "error"} else QSystemTrayIcon.MessageIcon.Information
                self.tray.tray.showMessage("DeskBuddy", text[:240], icon, 4500)
            except Exception:
                pass

    # ------------------------------------------------------------------ window / navigation
    def open_dashboard(self, page: str = "overview", payload: dict[str, Any] | None = None) -> None:
        if self._exiting:
            return
        self._show_window()
        self.window.navigate(page, payload)
        self._refresh_shell()

    def show_today_activity(self) -> None:
        self.open_dashboard("activity", {"date": now_local().date().isoformat()})

    def on_activate_requested(self) -> None:
        """Called when a second instance is launched (single-instance activation)."""
        self.open_dashboard("overview")

    # ------------------------------------------------------------------ onboarding
    def show_onboarding(self) -> None:
        if self._onboarding_open or self._exiting:
            return
        self._onboarding_open = True
        try:
            settings = self.app.current_settings()
            parent = self.window if self.window.isVisible() else None
            dialog = OnboardingDialog(parent, settings=settings, data_root=str(self.app.paths.root))
            accepted = dialog.exec() == QDialog.DialogCode.Accepted
            if accepted:
                enable = bool(dialog.enable_monitoring)
                self.app.complete_onboarding(enable_monitoring=enable)
                if enable:
                    self._notify("Monitoring enabled. The first capture starts now — pause anytime from Pip, the tray or the dashboard.", "info")
                else:
                    self._notify("Setup complete. Monitoring stays off until you enable it.", "info")
            else:
                self._notify("Setup not finished — nothing is captured until you choose to enable monitoring.", "info")
        except Exception:
            logger.exception("Onboarding dialog failed")
        finally:
            self._onboarding_open = False
        self._refresh_after_state_change()

    # ------------------------------------------------------------------ monitoring actions
    def pause_monitoring(self) -> None:
        try:
            self.app.pause_monitoring()
            self._notify("Monitoring paused. Nothing is being captured or analyzed.", "info")
        except Exception as exc:  # noqa: BLE001
            self._notify(f"Could not pause monitoring: {exc}", "error")
        self._refresh_after_state_change()

    def resume_monitoring(self) -> None:
        settings = self.app.current_settings()
        if not settings.onboarding_complete:
            self.show_onboarding()
            return
        try:
            self.app.resume_monitoring()
            self._notify("Monitoring resumed — captures are starting.", "info")
        except Exception as exc:  # noqa: BLE001
            self._notify(f"Could not resume monitoring: {exc}", "error")
        self._refresh_after_state_change()

    def generate_today_report(self) -> None:
        today = now_local().date().isoformat()
        counts = self.app.db.day_counts(today)
        summary = self.app.db.get_daily_summary(today) or {}
        recorded = sum(
            int(summary.get(key) or 0)
            for key in ("capture_count", "analyzed_count", "duplicate_count", "skipped_count")
        )
        if int(counts.get("total", 0)) == 0 and recorded == 0:
            self._notify("No activity has been recorded today yet — there is nothing to report.", "warn")
            return
        if self._busy_generating:
            self._notify("A report is already being generated…", "info")
            return
        self._busy_generating = True
        self.mascot.flash_state(MascotState.REPORTING, 180_000)
        self._refresh_shell()
        self.window._generate_report_async(today)

    def _refresh_after_state_change(self) -> None:
        try:
            self.window.refresh_visible_page()
        except Exception:
            logger.exception("Refreshing visible page failed")
        self.window.mark_dirty("activity", "insights", "reports")
        self._refresh_shell()

    # ------------------------------------------------------------------ mascot settings/state
    def _apply_mascot_settings(self, settings: Any) -> None:
        mascot_settings = settings.mascot
        self.mascot.apply_settings_size(int(mascot_settings.size_px))
        self.mascot.apply_opacity(float(mascot_settings.opacity))
        self.mascot.set_animation_options(
            enabled=bool(mascot_settings.animations),
            low_resource=bool(settings.ai.low_resource_mode),
        )

    def _apply_mascot_position_setting(self, settings: Any) -> None:
        # Only restore when the stored position exists and differs from the live window
        # (avoids jumping while the user is dragging).
        x, y = settings.mascot.x, settings.mascot.y
        if x is None or y is None:
            self.mascot.move_to_default_corner()
        else:
            self.mascot.restore_position(int(x), int(y))

    def reset_mascot_position(self) -> None:
        self.mascot.move_to_default_corner()
        self._persist_mascot_position()

    def _on_mascot_moved(self, x: int, y: int) -> None:
        self._pos_timer.start()

    def _persist_mascot_position(self) -> None:
        if self._exiting:
            return
        try:
            self.app.save_mascot_position(self.mascot.x(), self.mascot.y())
        except Exception:
            logger.exception("Could not save mascot position")

    def _compute_base_state(self, monitoring: Any, status: Any, settings: Any) -> tuple[MascotState, str, str, bool]:
        """Returns (base_state, indicator_text, accent, warning)."""
        if not settings.onboarding_complete:
            return MascotState.IDLE, "Setup needed", "#8EA0C2", False
        if monitoring.reason == "paused":
            return MascotState.SLEEPING, "Paused", "#FFD166", False
        if monitoring.reason == "outside_schedule":
            return MascotState.SLEEPING, "Outside schedule", "#B9A7FF", False
        if monitoring.reason == "secure_desktop":
            return MascotState.SLEEPING, "Screen locked", "#8EA0C2", False
        # Active monitoring
        if not settings.ai.enabled:
            return MascotState.WORKING, "Capturing", "#8BE9D0", False
        if status is not None and not status.model_available:
            if not status.ollama_installed:
                return MascotState.WARNING, "AI not installed", "#FFD166", True
            if not status.server_available:
                return MascotState.WARNING, "AI offline", "#FFD166", True
            if not status.model_present:
                return MascotState.WARNING, "Model missing", "#FFD166", True
            return MascotState.WARNING, "AI not ready", "#FFD166", True
        if settings.ai.enabled and status is None:
            return MascotState.WORKING, "Monitoring", "#8BE9D0", False
        return MascotState.WORKING, "Monitoring", "#8BE9D0", False

    def _refresh_shell(self) -> None:
        app = self.app
        settings = app.current_settings()
        try:
            monitoring = app.monitoring_state()
        except Exception:
            monitoring = None
        status = self.window.ctx.model_status
        if monitoring is not None:
            base, text, accent, warning = self._compute_base_state(monitoring, status, settings)
        else:
            base, text, accent, warning = MascotState.IDLE, "Unavailable", "#8EA0C2", False
        self.mascot.set_base_state(base)
        self.mascot.set_monitoring_indicator(
            monitoring_enabled=bool(settings.monitoring_enabled and settings.onboarding_complete),
            monitoring_active=bool(monitoring.active) if monitoring is not None else False,
            status_text=text,
            accent=accent,
            warning=warning,
        )
        tooltip = f"DeskBuddy — {text}"
        if monitoring is not None and monitoring.active:
            tooltip = f"DeskBuddy — monitoring active ({settings.capture.interval_seconds}s capture, {settings.ai.effective_model()})"
        self.tray.update_state(
            self.mascot.state(),
            monitoring_enabled=bool(settings.monitoring_enabled and settings.onboarding_complete),
            monitoring_active=bool(monitoring.active) if monitoring is not None else False,
            tooltip=tooltip,
        )
        try:
            self.window.refresh_shell()
            self.window.set_mascot_state(base)
        except Exception:
            pass

    def _on_status_tick(self) -> None:
        if self._exiting:
            return
        self._status_tick += 1
        self._refresh_shell()
        # Refresh the Overview numbers periodically while monitoring is active and it is visible.
        try:
            if self.window.isVisible() and self.window.current_page_key() == "overview":
                if self._status_tick % 4 == 0:
                    self.window.overview_page.refresh()
            elif self.window.isVisible():
                page = self.window.pages.get("activity")
                if page is not None and self.window.current_page_key() == "activity" and self._status_tick % 6 == 0:
                    page.refresh()
        except Exception:
            logger.debug("Periodic page refresh failed", exc_info=True)

    # ------------------------------------------------------------------ application events
    def _on_bus_event(self, topic: str, payload: dict[str, Any]) -> None:
        if self._exiting:
            return
        try:
            self._bridge.event.emit(str(topic), payload if isinstance(payload, dict) else {})
        except RuntimeError:
            pass

    def _handle_event(self, topic: str, payload: object) -> None:
        if self._exiting:
            return
        data = payload if isinstance(payload, dict) else {}
        try:
            self._dispatch_event(topic, data)
        except Exception:
            logger.exception("UI event handling failed for topic %s", topic)

    def _dispatch_event(self, topic: str, data: dict[str, Any]) -> None:
        if topic == "capture":
            status = data.get("status")
            if status == "captured":
                self.window.mark_dirty("overview")
            elif status == "failed":
                self.mascot.flash_state(MascotState.WARNING, 4500)
                self._notify(f"Capture failed: {data.get('reason') or 'unknown error'}", "error")
            self._refresh_shell()
        elif topic == "capture_skipped_private":
            self._refresh_shell()
        elif topic == "analysis_started":
            self.mascot.flash_state(MascotState.THINKING, 150_000)
            self._refresh_shell()
        elif topic == "analysis_complete":
            self.mascot.flash_state(MascotState.HAPPY, 5000)
            day = str(data.get("day") or now_local().date().isoformat())
            self.window.on_day_updated(day)
            self._refresh_shell()
        elif topic == "analysis_failed":
            self.mascot.flash_state(MascotState.WARNING, 5000)
            self.window.mark_dirty("overview")
            self._refresh_shell()
        elif topic == "analysis_sensitive":
            self.mascot.flash_state(MascotState.WARNING, 3600)
            self._notify("Sensitive content detected — the raw screenshot was purged and the details were withheld.", "warn")
            self.window.on_day_updated(now_local().date().isoformat())
            self._refresh_shell()
        elif topic == "analysis_deferred":
            self._refresh_shell()
        elif topic == "monitoring_changed":
            self._refresh_after_state_change()
        elif topic == "settings_changed":
            self._apply_mascot_settings(self.app.current_settings())
            self.window.mark_dirty("overview", "activity", "insights", "reports")
            self._refresh_shell()
        elif topic == "day_updated":
            day = str(data.get("date") or now_local().date().isoformat())
            self.window.on_day_updated(day)
        elif topic == "report_generated":
            self._busy_generating = False
            day = str(data.get("report_date") or now_local().date().isoformat())
            self.mascot.flash_state(MascotState.HAPPY, 6500)
            self.window.on_report_generated(day)
            if data.get("auto"):
                self._notify(f"Daily report for {day} was generated automatically.", "info")
            self._refresh_shell()
        elif topic == "report_failed":
            self._busy_generating = False
            self.mascot.flash_state(MascotState.WARNING, 6000)
            day = str(data.get("report_date") or "")
            self._notify(f"Report generation failed for {day}: {data.get('error') or 'unknown error'}", "error")
            self._refresh_shell()
        elif topic == "email_status":
            day = str(data.get("report_date") or "")
            if data.get("auto"):
                if data.get("ok") or data.get("status") == "sent":
                    recipient = data.get("recipient") or ""
                    self._notify(f"Report for {day} was emailed automatically" + (f" to {recipient}." if recipient else "."), "info")
                else:
                    reason = data.get("reason") or data.get("error") or "not eligible"
                    self._notify(f"Automatic email for {day} was not sent: {reason}", "warn")
            self.window.mark_dirty("reports")
        elif topic == "retention":
            if data.get("failed"):
                self._notify(f"Retention cleanup could not delete {data.get('failed')} file(s); it will retry later.", "warn")
            self.window.mark_dirty("overview")
        elif topic == "captures_deleted":
            self.window.mark_dirty("overview", "activity", "insights", "reports")
            self._refresh_shell()
