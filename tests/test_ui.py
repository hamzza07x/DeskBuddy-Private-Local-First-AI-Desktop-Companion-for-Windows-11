"""Offscreen Qt UI tests: controller wiring, pages, events, mascot and reports."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QCoreApplication, QEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog  # noqa: E402

from app.ai.model_manager import ModelStatus  # noqa: E402
from app.core.application import DeskBuddyApplication  # noqa: E402
from app.core.credentials import MemoryCredentialStore  # noqa: E402
from app.core.paths import RuntimePaths  # noqa: E402
from app.database.models import ScreenshotInsert  # noqa: E402
from app.mascot.states import MascotState  # noqa: E402
from app.ui import theme  # noqa: E402
from app.ui.controller import DeskBuddyController  # noqa: E402
from app.ui.dialogs import OnboardingDialog  # noqa: E402
from app.utils.time_utils import now_local  # noqa: E402

TODAY = date.today().isoformat()

SAMPLES = [
    ("09:00:00", "Visual Studio Code", "Code.exe", "main.py", "Visual Studio Code", "", "Programming",
     "Writing Python code in main.py.", "productive", 0.86),
    ("09:02:00", "Visual Studio Code", "Code.exe", "main.py", "Visual Studio Code", "", "Programming",
     "Continuing to edit Python code.", "productive", 0.84),
    ("09:04:00", "Google Chrome", "chrome.exe", "Python docs", "Google Chrome", "docs.python.org",
     "Computer Science Learning", "Reading Python documentation.", "productive", 0.81),
    ("09:08:00", "Google Chrome", "chrome.exe", "YouTube", "Google Chrome", "youtube.com", "Entertainment",
     "Watching a programming video on YouTube.", "neutral", 0.78),
    ("09:22:00", "Visual Studio Code", "Code.exe", "readme.md", "Visual Studio Code", "", "Writing",
     "Drafting README documentation.", "productive", 0.83),
]


def _seed_day(app_service: DeskBuddyApplication, day: str = TODAY) -> None:
    for ts, app, proc, title, a_app, site, cat, desc, cls, conf in SAMPLES:
        sid = app_service.db.insert_screenshot(
            ScreenshotInsert(
                captured_at=f"{day}T{ts}", file_path=None, active_app=app, process_name=proc,
                window_title=title, status="pending",
            )
        )
        app_service.db.save_analysis(
            sid,
            {
                "timestamp": f"{day}T{ts}", "application": a_app, "website": site,
                "activity_category": cat, "task_description": desc, "activity_classification": cls,
                "confidence": conf, "visible_evidence": ["editor open"], "possible_task": "",
                "observations": [], "recommendations": [], "sensitive_content_detected": False,
            },
            model="qwen3-vl:2b-instruct", inference_ms=1200.0, raw_model="{}",
        )
        app_service.db.update_screenshot(sid, status="analyzed")
    app_service.daily_analyzer.refresh_if_changed(day)


class UiHarness:
    def __init__(self, app_service: DeskBuddyApplication, controller: DeskBuddyController):
        self.app_service = app_service
        self.controller = controller

    @property
    def window(self):
        return self.controller.window

    @property
    def mascot(self):
        return self.controller.mascot


@pytest.fixture(scope="module")
def ui(tmp_path_factory):
    paths = RuntimePaths.create(tmp_path_factory.mktemp("ui") / "home")
    qapp = QApplication.instance() or QApplication([])
    theme.apply_theme(qapp)
    app_service = DeskBuddyApplication(paths, start_services=False, credentials=MemoryCredentialStore())
    settings = app_service.current_settings()
    settings.onboarding_complete = True
    settings.monitoring_enabled = True
    app_service.settings = app_service.config_manager.save(settings)
    app_service.privacy.reload(app_service.settings)
    _seed_day(app_service)

    controller = DeskBuddyController(app_service, qt_app=qapp, show_dashboard=True, minimized=False, startup=False)
    controller._apply_mascot_settings(app_service.current_settings())
    controller.mascot.show()
    controller.window.show()
    qapp.processEvents()
    harness = UiHarness(app_service, controller)
    yield harness

    controller._exiting = True
    for timer in (controller._tick_timer, controller._model_timer, controller._pos_timer, controller._boot_timer):
        timer.stop()
    controller.window.allow_close()
    controller.mascot.hide()
    controller.window.hide()
    try:
        controller.tray.hide()
    except Exception:
        pass
    controller.window.close()
    app_service.shutdown()
    qapp.processEvents()


def test_main_window_has_all_five_pages_and_navigation(ui: UiHarness):
    window = ui.window
    assert set(window.pages) >= {"overview", "activity", "insights", "reports", "settings"}
    for key in ("overview", "activity", "insights", "reports", "settings"):
        ui.controller.open_dashboard(key)
        QApplication.processEvents()
        assert window.current_page_key() == key
    ui.controller.show_today_activity()
    assert window.current_page_key() == "activity"
    ui.controller.on_activate_requested()
    assert window.current_page_key() == "overview"


def test_settings_page_renders_ai_and_email_sections(ui: UiHarness):
    window = ui.window
    page = window.settings_page
    window.navigate("settings", {"section": "email"})
    QApplication.processEvents()
    window.navigate("settings", {"section": "ai"})
    QApplication.processEvents()
    missing = ModelStatus(
        False, None, False, False, False, False,
        "qwen3-vl:2b-instruct", "qwen3-vl:2b-instruct", "Ollama missing", hint="Install Ollama",
    )
    page._render_model_status(missing)
    QApplication.processEvents()
    ready = ModelStatus(
        True, "C:/fake/ollama.exe", True, True, True, True,
        "qwen3-vl:2b-instruct", "qwen3-vl:2b-instruct", "Local AI is ready",
    )
    page._render_model_status(ready)
    page.update_model_status(ready)
    QApplication.processEvents()


def test_toast_and_capture_failure_notification(ui: UiHarness):
    window = ui.window
    window.notify("Hello from the test", "info")
    QApplication.processEvents()
    assert window.toast.isVisible() or window.toast.text()
    ui.controller._handle_event("capture", {"status": "failed", "reason": "disk full"})
    QApplication.processEvents()
    assert ui.mascot.state() is MascotState.WARNING


def test_all_seven_mascot_states_can_be_flashed(ui: UiHarness):
    for state in MascotState:
        ui.mascot.flash_state(state, 1200)
        QApplication.processEvents()
        assert ui.mascot.state() is state


def test_controller_events_update_mascot_and_window(ui: UiHarness):
    ctrl = ui.controller
    ctrl._refresh_shell()
    assert ui.mascot._monitoring_enabled is True

    ctrl._handle_event("analysis_started", {"screenshot_id": 1})
    assert ui.mascot.state() is MascotState.THINKING
    ctrl._handle_event("analysis_complete", {"screenshot_id": 1, "day": TODAY})
    assert ui.mascot.state() is MascotState.HAPPY
    ctrl._handle_event("analysis_failed", {"screenshot_id": 2, "error": "model not loaded"})
    assert ui.mascot.state() is MascotState.WARNING
    ctrl._handle_event("analysis_sensitive", {"screenshot_id": 3})
    assert ui.mascot.state() is MascotState.WARNING
    ctrl._handle_event("report_generated", {"report_date": TODAY, "auto": False})
    assert ui.mascot.state() is MascotState.HAPPY
    ctrl._handle_event("report_failed", {"report_date": TODAY, "error": "boom"})
    assert ui.mascot.state() is MascotState.WARNING
    ctrl._handle_event("email_status", {"report_date": TODAY, "auto": True, "ok": True, "recipient": "a@b.c"})
    ctrl._handle_event("email_status", {"report_date": TODAY, "auto": True, "ok": False, "reason": "not approved"})
    ctrl._handle_event("retention", {"failed": 2})
    ctrl._handle_event("monitoring_changed", {})
    ctrl._handle_event("settings_changed", {})
    ctrl._handle_event("day_updated", {"date": TODAY})
    ctrl._handle_event("capture_skipped_private", {})
    ctrl._handle_event("analysis_deferred", {})
    ctrl._handle_event("unknown_topic", {})
    QApplication.processEvents()


def test_report_generation_and_reports_pages(ui: UiHarness):
    ctrl = ui.controller
    app = ui.app_service
    report = app.generate_report(TODAY)
    assert app.paths.resolve_report_path(report["html_path"]).is_file()
    assert app.paths.resolve_report_path(report["txt_path"]).is_file()
    ctrl.open_dashboard("reports", {"report_date": TODAY})
    QApplication.processEvents()
    reports_page = ui.window.reports_page
    assert reports_page._selected_date == TODAY
    assert reports_page.selected_label.text().startswith(f"Selected {TODAY}")
    assert reports_page.open_html_btn.isEnabled()
    ctrl.open_dashboard("insights", {"date": TODAY})
    QApplication.processEvents()
    facts_text = ui.window.insights_page.exec_facts.text()
    assert "Screenshots recorded: 5" in facts_text
    assert "{'label'" not in facts_text
    ctrl._handle_event("report_generated", {"report_date": TODAY, "auto": True})
    ctrl.open_dashboard("reports", {"report_date": TODAY})
    QApplication.processEvents()
    assert ui.window.current_page_key() == "reports"
    assert reports_page._selected_date == TODAY


def test_controller_pause_and_resume_monitoring(ui: UiHarness):
    ctrl = ui.controller
    ui.mascot.set_state(MascotState.IDLE)  # clear any temporary flash left by an earlier test
    ctrl.pause_monitoring()
    assert ui.app_service.current_settings().monitoring_enabled is False
    ctrl._refresh_shell()
    assert ui.mascot.state() is MascotState.SLEEPING
    assert ui.mascot._status_text == "Paused"
    ctrl.resume_monitoring()
    assert ui.app_service.current_settings().monitoring_enabled is True
    ctrl._refresh_shell()
    assert ui.mascot.state() in {MascotState.WORKING, MascotState.WARNING}


def test_generate_today_report_without_data_warns_and_does_not_start_worker(tmp_path: Path):
    paths = RuntimePaths.create(tmp_path / "empty")
    qapp = QApplication.instance() or QApplication([])
    app_service = DeskBuddyApplication(paths, start_services=False, credentials=MemoryCredentialStore())
    settings = app_service.current_settings()
    settings.onboarding_complete = True
    app_service.settings = app_service.config_manager.save(settings)
    controller = DeskBuddyController(app_service, qt_app=qapp, show_dashboard=False, minimized=True, startup=True)
    try:
        controller.generate_today_report()
        assert controller._busy_generating is False
    finally:
        controller._exiting = True
        controller.window.allow_close()
        controller.window.close()
        app_service.shutdown()


# --------------------------------------------------------------------------- state computation
def _settings(**overrides):
    base = SimpleNamespace(
        onboarding_complete=True,
        monitoring_enabled=True,
        ai=SimpleNamespace(enabled=True, effective_model=lambda: "qwen3-vl:2b-instruct"),
    )
    for key, value in overrides.items():
        setattr(base, key, value)
    return base


def test_compute_base_state_covers_every_indicator(ui: UiHarness):
    ctrl = ui.controller
    settings = _settings()
    ai_off = _settings(ai=SimpleNamespace(enabled=False, effective_model=lambda: "qwen3-vl:2b-instruct"))

    state, text, accent, warning = ctrl._compute_base_state(SimpleNamespace(reason="disabled", active=False), None, _settings(onboarding_complete=False))
    assert (state, text) == (MascotState.IDLE, "Setup needed")

    for reason, expected in [("paused", "Paused"), ("outside_schedule", "Outside schedule"), ("secure_desktop", "Screen locked")]:
        state, text, _accent, warning = ctrl._compute_base_state(SimpleNamespace(reason=reason, active=False), None, settings)
        assert state is MascotState.SLEEPING and text == expected and warning is False

    ready = SimpleNamespace(ollama_installed=True, server_available=True, model_present=True, model_available=True)
    offline = SimpleNamespace(ollama_installed=True, server_available=False, model_present=True, model_available=False)
    missing = SimpleNamespace(ollama_installed=True, server_available=True, model_present=False, model_available=False)
    no_ollama = SimpleNamespace(ollama_installed=False, server_available=False, model_present=False, model_available=False)
    active = SimpleNamespace(reason="active", active=True)

    state, text, _accent, warning = ctrl._compute_base_state(active, ready, settings)
    assert (state, text, warning) == (MascotState.WORKING, "Monitoring", False)
    state, text, _accent, warning = ctrl._compute_base_state(active, offline, settings)
    assert (state, text, warning) == (MascotState.WARNING, "AI offline", True)
    state, text, _accent, warning = ctrl._compute_base_state(active, missing, settings)
    assert (state, text, warning) == (MascotState.WARNING, "Model missing", True)
    state, text, _accent, warning = ctrl._compute_base_state(active, no_ollama, settings)
    assert (state, text, warning) == (MascotState.WARNING, "AI not installed", True)
    state, text, _accent, warning = ctrl._compute_base_state(active, None, settings)
    assert (state, text, warning) == (MascotState.WORKING, "Monitoring", False)
    state, text, _accent, warning = ctrl._compute_base_state(active, offline, ai_off)
    assert (state, text, warning) == (MascotState.WORKING, "Capturing", False)


def test_mascot_position_persists_through_controller(ui: UiHarness, tmp_path: Path):
    ctrl = ui.controller
    ctrl.mascot.move(120, 140)
    ctrl._persist_mascot_position()
    settings = ui.app_service.current_settings()
    assert settings.mascot.x is not None and settings.mascot.y is not None
    ctrl.reset_mascot_position()
    QApplication.processEvents()


def test_setup_monitoring_button_opens_onboarding_and_enables_monitoring(tmp_path: Path, monkeypatch):
    paths = RuntimePaths.create(tmp_path / "onboarding")
    qapp = QApplication.instance() or QApplication([])
    app_service = DeskBuddyApplication(paths, start_services=False, credentials=MemoryCredentialStore())
    controller = DeskBuddyController(app_service, qt_app=qapp, show_dashboard=False, minimized=True, startup=True)
    opened: list[OnboardingDialog] = []

    def fake_exec(dialog: OnboardingDialog):
        # Constructing the dialog still runs the real UI code; only the blocking event loop is stubbed.
        opened.append(dialog)
        dialog.enable_monitoring = True
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(OnboardingDialog, "exec", fake_exec)
    try:
        assert app_service.current_settings().onboarding_complete is False
        controller.window.overview_page.refresh()
        controller.window.overview_page.toggle_btn.click()
        QApplication.processEvents()
        assert len(opened) == 1
        settings = app_service.current_settings()
        assert settings.onboarding_complete is True
        assert settings.monitoring_enabled is True
        assert controller._onboarding_open is False
    finally:
        controller._exiting = True
        controller.window.allow_close()
        controller.window.close()
        app_service.shutdown()


def test_overview_refresh_handles_empty_activity_without_deleting_empty_state(tmp_path: Path):
    paths = RuntimePaths.create(tmp_path / "empty-overview")
    qapp = QApplication.instance() or QApplication([])
    app_service = DeskBuddyApplication(paths, start_services=False, credentials=MemoryCredentialStore())
    controller = DeskBuddyController(app_service, qt_app=qapp, show_dashboard=False, minimized=True, startup=True)
    try:
        page = controller.window.overview_page
        page.refresh()
        assert page.latest_box.count() == 0
        assert page.latest_empty.isHidden() is False
        # Let any deleteLater() calls run, then refresh again just like the real event loop.
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        QApplication.processEvents()
        page.refresh()
        assert page.latest_box.count() == 0
        assert page.latest_empty.isHidden() is False
    finally:
        controller._exiting = True
        controller.window.allow_close()
        controller.window.close()
        app_service.shutdown()


def test_overview_refresh_accepts_timezone_aware_next_capture_time(tmp_path: Path, monkeypatch):
    # APScheduler returns a timezone-aware next_run_time while DeskBuddy's UI
    # clock is local naive; resuming monitoring must not crash the refresh.
    paths = RuntimePaths.create(tmp_path / "aware-next-capture")
    qapp = QApplication.instance() or QApplication([])
    app_service = DeskBuddyApplication(paths, start_services=False, credentials=MemoryCredentialStore())
    settings = app_service.current_settings()
    settings.onboarding_complete = True
    settings.monitoring_enabled = True
    app_service.settings = app_service.config_manager.save(settings)
    app_service.privacy.reload(app_service.settings)
    aware_next = datetime.now().astimezone().replace(microsecond=0) + timedelta(seconds=45)
    monkeypatch.setattr(app_service, "next_capture_at", lambda: aware_next)
    controller = DeskBuddyController(app_service, qt_app=qapp, show_dashboard=False, minimized=True, startup=True)
    try:
        page = controller.window.overview_page
        page.refresh()
        assert "Monitoring active" in page.status_pill.text() or "active" in page.status_detail.text().lower()
        assert "Next capture in about" in page.status_detail.text()
    finally:
        controller._exiting = True
        controller.window.allow_close()
        controller.window.close()
        app_service.shutdown()
