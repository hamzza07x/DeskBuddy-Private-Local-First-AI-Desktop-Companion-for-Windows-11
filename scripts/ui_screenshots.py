"""Capture documentation screenshots of the DeskBuddy dashboard with synthetic data.

Usage (from the project root, on a normal Windows desktop session):

    python scripts/ui_screenshots.py

The script creates a throw-away data folder, seeds a synthetic day of activity,
opens the dashboard, visits each page and saves PNGs to ``docs/screenshots/``.
No real screen content is captured and monitoring services are not started.
"""

from __future__ import annotations

import sys
import tempfile
import time
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QColor, QPainter, QPixmap  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.core.application import DeskBuddyApplication  # noqa: E402
from app.core.credentials import MemoryCredentialStore  # noqa: E402
from app.core.paths import RuntimePaths  # noqa: E402
from app.database.models import ScreenshotInsert  # noqa: E402
from app.ui import theme  # noqa: E402
from app.ui.controller import DeskBuddyController  # noqa: E402

SAMPLE_ROWS = [
    # (time, active_app, process, window_title, application, website, category, description, classification, confidence)
    ("08:55:00", "Visual Studio Code", "Code.exe", "main.py — deskbuddy", "Visual Studio Code", "", "Programming",
     "Editing Python modules in main.py inside Visual Studio Code.", "productive", 0.88),
    ("08:57:00", "Visual Studio Code", "Code.exe", "main.py — deskbuddy", "Visual Studio Code", "", "Programming",
     "Continuing to edit Python code with the test suite visible in the terminal.", "productive", 0.86),
    ("08:59:00", "Visual Studio Code", "Code.exe", "test_ai.py — deskbuddy", "Visual Studio Code", "", "Programming",
     "Reviewing failing test assertions in test_ai.py.", "productive", 0.84),
    ("09:01:00", "Windows Terminal", "WindowsTerminal.exe", "pytest -q", "Windows Terminal", "", "Programming",
     "Running pytest in a terminal and reading the test summary.", "productive", 0.82),
    ("09:06:00", "Google Chrome", "chrome.exe", "Ollama API docs", "Google Chrome", "docs.ollama.com", "Computer Science Learning",
     "Reading the Ollama API chat documentation in Chrome.", "productive", 0.83),
    ("09:08:00", "Google Chrome", "chrome.exe", "Qwen3-VL model card", "Google Chrome", "huggingface.co", "Computer Science Learning",
     "Reading a Qwen3-VL vision model card and benchmark notes.", "productive", 0.80),
    ("09:14:00", "Google Chrome", "chrome.exe", "YouTube — Python testing talk", "Google Chrome", "youtube.com", "Entertainment",
     "Watching a recorded talk about Python testing on YouTube.", "neutral", 0.76),
    ("09:18:00", "Google Chrome", "chrome.exe", "YouTube — Python testing talk", "Google Chrome", "youtube.com", "Entertainment",
     "Continuing to watch the Python testing talk video.", "neutral", 0.75),
    ("09:26:00", "Visual Studio Code", "Code.exe", "README.md — deskbuddy", "Visual Studio Code", "", "Writing",
     "Drafting the README documentation in Markdown.", "productive", 0.85),
    ("09:28:00", "Visual Studio Code", "Code.exe", "README.md — deskbuddy", "Visual Studio Code", "", "Writing",
     "Adding setup and troubleshooting notes to README.md.", "productive", 0.84),
    ("10:02:00", "Zotero", "zotero.exe", "Human-Computer Interaction notes", "Zotero", "", "University Work",
     "Reading course notes on human-computer interaction and highlighting key points.", "productive", 0.81),
    ("10:06:00", "Microsoft Word", "WINWORD.EXE", "HCI assignment draft.docx", "Microsoft Word", "", "University Work",
     "Writing an assignment section in Microsoft Word.", "productive", 0.83),
    ("10:14:00", "Slack", "slack.exe", "#study-group", "Slack", "app.slack.com", "Communication",
     "Reading messages in the study group channel on Slack.", "neutral", 0.72),
    ("10:30:00", "Visual Studio Code", "Code.exe", "session_manager.py — deskbuddy", "Visual Studio Code", "", "Programming",
     "Implementing session grouping logic in session_manager.py.", "productive", 0.87),
    ("10:32:00", "Visual Studio Code", "Code.exe", "session_manager.py — deskbuddy", "Visual Studio Code", "", "Programming",
     "Adjusting duration credit caps in session_manager.py.", "productive", 0.85),
    ("10:48:00", "Spotify", "Spotify.exe", "Spotify Free", "Spotify", "open.spotify.com", "Music",
     "Browsing a study playlist in Spotify with no other task visible.", "neutral", 0.70),
    ("11:00:00", "Microsoft Excel", "EXCEL.EXE", "budget.xlsx", "Microsoft Excel", "", "Data Analysis",
     "Reviewing a spreadsheet with a budget table and formulas.", "productive", 0.79),
    ("11:02:00", "Microsoft Excel", "EXCEL.EXE", "budget.xlsx", "Microsoft Excel", "", "Data Analysis",
     "Editing budget formulas and checking totals in Excel.", "productive", 0.80),
]


def _seed(service: DeskBuddyApplication, day: str) -> None:
    for ts, active_app, proc, title, a_app, site, cat, desc, cls, conf in SAMPLE_ROWS:
        captured = f"{day}T{ts}"
        sid = service.db.insert_screenshot(
            ScreenshotInsert(
                captured_at=captured, file_path=None, active_app=active_app, process_name=proc,
                window_title=title, status="pending",
            )
        )
        service.db.save_analysis(
            sid,
            {
                "timestamp": captured, "application": a_app, "website": site,
                "activity_category": cat, "task_description": desc, "activity_classification": cls,
                "confidence": conf, "visible_evidence": ["synthetic screenshot fixture for documentation"],
                "possible_task": "", "observations": [], "recommendations": [],
                "sensitive_content_detected": False,
            },
            model="qwen3-vl:2b-instruct", inference_ms=1840.0, raw_model="",
        )
        service.db.update_screenshot(sid, status="analyzed", analyzed_at=captured, inference_ms=1840.0, model="qwen3-vl:2b-instruct")
    service.daily_analyzer.refresh_if_changed(day)


def _pump(app: QApplication, seconds: float = 0.45) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.02)


def _grab_composited(widget, background: QColor) -> QPixmap:
    grabbed = widget.grab()
    canvas = QPixmap(grabbed.size())
    canvas.fill(background)
    painter = QPainter(canvas)
    painter.drawPixmap(0, 0, grabbed)
    painter.end()
    return canvas


def main() -> int:
    out_dir = ROOT / "docs" / "screenshots"
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="deskbuddy_shots_"))
    paths = RuntimePaths.create(tmp / "home")
    qt = QApplication.instance() or QApplication(sys.argv[:1])
    qt.setApplicationName("DeskBuddy")
    theme.apply_theme(qt)

    app = DeskBuddyApplication(paths, start_services=False, credentials=MemoryCredentialStore())
    today = date.today()
    day = today.isoformat()
    _seed(app, day)
    _seed(app, (today - timedelta(days=1)).isoformat())

    settings = app.current_settings()
    settings.onboarding_complete = True
    settings.monitoring_enabled = True
    settings.goals.goals = ["Finish the DeskBuddy project", "Keep up with HCI coursework"]
    settings.goals.focus_topics = ["DeskBuddy", "Python", "HCI"]
    app.settings = app.config_manager.save(settings)
    app.privacy.reload(app.settings)
    app.generate_report(day)

    ctrl = DeskBuddyController(app, qt_app=qt, show_dashboard=True, minimized=False, startup=False)
    ctrl._apply_mascot_settings(app.current_settings())
    ctrl.mascot.set_monitoring_indicator(
        monitoring_enabled=True, monitoring_active=True, status_text="Monitoring", accent="#8BE9D0"
    )
    ctrl.mascot.set_state("working")
    win = ctrl.window
    win.resize(1320, 850)
    win.show()
    ctrl.mascot.show()
    _pump(qt, 0.8)
    try:
        from app.ui.dialogs import OnboardingDialog  # noqa: F401 - ensure dialogs import cleanly

        pages = ["overview", "activity", "insights", "reports", "settings"]
        for key in pages:
            win.navigate(key, {"date": day} if key in {"activity", "insights"} else None)
            if key == "settings":
                # Show the AI section where the model catalog lives.
                QApplication.processEvents()
                win.navigate("settings", {"section": "ai"})
            _pump(qt, 0.6)
            win.grab().save(str(out_dir / f"{key}.png"), "PNG")
            print("saved", key)

        # Mascot over a neutral dark background so transparency is visible.
        ctrl.mascot.set_state("happy")
        _pump(qt, 0.25)
        _grab_composited(ctrl.mascot, QColor("#0b1120")).save(str(out_dir / "mascot.png"), "PNG")
        print("saved mascot")
    finally:
        ctrl._exiting = True
        for timer in (ctrl._tick_timer, ctrl._model_timer, ctrl._pos_timer, ctrl._boot_timer):
            timer.stop()
        win.allow_close()
        ctrl.mascot.hide()
        win.hide()
        win.close()
        app.shutdown()
    print("UI screenshots written to", out_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
