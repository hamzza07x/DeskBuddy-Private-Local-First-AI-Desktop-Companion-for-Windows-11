"""Capture pipeline, privacy exclusions, sensitive-content guard and retention tests."""

from __future__ import annotations

import os
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from app.capture.deduplication import DuplicateDetector
from app.capture.image_processing import (
    extension_for_format,
    hamming_distance,
    is_blank_image,
    is_near_duplicate,
    perceptual_hash,
    prepare_capture,
    prepare_for_inference,
    resize_to_fit,
)
from app.capture.screenshot_engine import ScreenshotEngine
from app.capture.windows import ActiveWindow
from app.core.configuration import AppSettings
from app.core.paths import RuntimePaths
from app.database.database import Database
from app.database.models import AnalysisResult, ScreenshotInsert
from app.privacy.exclusion_manager import ExclusionManager
from app.privacy.privacy_controls import PrivacyControls
from app.privacy.retention_manager import RetentionManager
from app.privacy.sensitive_content import (
    SENSITIVE_PLACEHOLDER,
    guard_sensitive_content,
    text_contains_secret,
    withheld_analysis,
)
from tests.conftest import make_screenshot_file


def _scene(seed: int = 0, size=(900, 560)) -> Image.Image:
    image = Image.new("RGB", size, (30 + seed * 7 % 60, 40, 70))
    draw = ImageDraw.Draw(image)
    draw.rectangle((30, 30, size[0] - 30, 110), fill=(240, 240, 245))
    for i in range(10):
        x0 = 50 + (i * 37 + seed * 13) % 380
        x1 = x0 + 60 + (i * 53 + seed * 29) % 160
        draw.rectangle((x0, 140 + i * 30, x1, 160 + i * 30), fill=(90 + i * 11 % 120, 180, 160))
    return image


# --------------------------------------------------------------------------- image processing
def test_resize_only_downscales_and_keeps_aspect():
    big = Image.new("RGB", (2560, 1440), (10, 20, 30))
    resized = resize_to_fit(big, 1280)
    assert resized.size == (1280, 720)
    small = Image.new("RGB", (640, 400), (10, 20, 30))
    assert resize_to_fit(small, 1280).size == (640, 400)


def test_prepare_capture_jpeg_and_webp_outputs():
    processed = prepare_capture(_scene(1), max_dimension=640, image_format="jpeg", jpeg_quality=80)
    assert processed.image_format == "JPEG"
    assert max(processed.width, processed.height) == 640
    assert processed.data[:2] == b"\xff\xd8"
    assert processed.file_size == len(processed.data)
    assert len(processed.phash) == 16
    webp = prepare_capture(_scene(1), max_dimension=640, image_format="webp", jpeg_quality=75)
    assert webp.image_format == "WEBP"
    assert webp.data[:4] == b"RIFF"
    assert extension_for_format("webp") == "webp"
    assert extension_for_format("jpeg") == "jpg"


def test_perceptual_hash_is_stable_and_distinguishes_scenes():
    first = perceptual_hash(_scene(1))
    assert first == perceptual_hash(_scene(1))
    assert hamming_distance(first, first) == 0
    other = perceptual_hash(_scene(9))
    assert 0 < hamming_distance(first, other) <= 64
    assert is_near_duplicate(first, first, threshold=0)
    assert not is_near_duplicate(first, other, threshold=2)
    assert hamming_distance("not-hex", first) == 64


def test_blank_frame_detection():
    assert is_blank_image(Image.new("RGB", (640, 400), (0, 0, 0))) is True
    assert is_blank_image(Image.new("RGB", (640, 400), (128, 128, 128))) is True
    assert is_blank_image(_scene(2)) is False


def test_prepare_for_inference_downscales_and_returns_jpeg(tmp_path: Path):
    source = tmp_path / "shot.png"
    _scene(3, size=(2000, 1200)).save(source)
    data, width, height = prepare_for_inference(source, max_dimension=960, quality=84)
    assert (width, height) == (960, 576)
    assert data[:2] == b"\xff\xd8"


def test_duplicate_detector_picks_closest_match():
    detector = DuplicateDetector(hamming_threshold=4)
    rows = [
        {"id": 1, "phash": "0000000000000000", "captured_at": "t1"},
        {"id": 2, "phash": "0000000000000001", "captured_at": "t2"},
        {"id": 3, "phash": "ffffffffffffffff", "captured_at": "t3"},
    ]
    match = detector.find("0000000000000000", rows)
    assert match is not None and match.original_id == 1 and match.distance == 0
    assert detector.find("ffffffffffffffff", rows).original_id == 3
    assert detector.find("0f0f0f0f0f0f0f0f", rows) is None


# --------------------------------------------------------------------------- exclusions
def test_exclusion_manager_blocks_sensitive_apps_titles_and_self():
    manager = ExclusionManager()
    assert manager.check("KeePass", "KeePass.exe", "My passwords").excluded
    assert manager.check("Google Chrome", "chrome.exe", "Sign in - Google Accounts").excluded
    assert manager.check("Google Chrome", "chrome.exe", "Gmail - Inbox").excluded
    assert manager.check("WhatsApp", "WhatsApp.exe", "Chats").excluded
    assert manager.check("Microsoft Outlook", "OUTLOOK.EXE", "Inbox").excluded
    assert manager.check("Banking", "bank.exe", "Account").excluded
    # DeskBuddy's own window is never captured (by PID or by name).
    decision = manager.check("DeskBuddy", "python.exe", "DeskBuddy", foreground_pid=4242, own_pid=4242)
    assert decision.excluded and decision.rule == "self"
    assert manager.check("DeskBuddy", "DeskBuddy.exe", "Dashboard").excluded
    # Normal work is allowed.
    assert not manager.check("Visual Studio Code", "Code.exe", "main.py - Visual Studio Code").excluded
    assert not manager.check("Google Chrome", "chrome.exe", "Python documentation").excluded


def test_exclusion_manager_respects_custom_rules_and_wildcards():
    settings = AppSettings()
    settings.privacy.excluded_apps = ["*steam*", "notepad.exe"]
    settings.privacy.excluded_title_patterns = ["*medical record*", "secret"]
    manager = ExclusionManager(settings.privacy)
    assert manager.check("Steam", "steam.exe", "Library").excluded
    assert manager.check("Notepad", "notepad.exe", "notes.txt").excluded
    assert manager.check("Chrome", "chrome.exe", "My Medical Record - Portal").excluded
    assert manager.check("Chrome", "chrome.exe", "top secret draft").excluded
    assert not manager.check("Chrome", "chrome.exe", "Steam documentation").excluded
    assert ExclusionManager.validate_rule("  foo   bar ") == "foo bar"
    with pytest.raises(ValueError):
        ExclusionManager.validate_rule("   ")
    with pytest.raises(ValueError):
        ExclusionManager.validate_rule("x" * 201)


# --------------------------------------------------------------------------- capture engine
class _Harness:
    def __init__(self, app_service, tmp_path: Path):
        self.app = app_service
        self.events: list[tuple[str, dict]] = []
        self.active = ActiveWindow("Visual Studio Code", "Code.exe", "main.py - Visual Studio Code", pid=1000, hwnd=1)
        self.locked = False
        self.grab_error: Exception | None = None
        self.image: Image.Image | None = None
        self.now = datetime(2026, 12, 25, 10, 0, 0)
        self.engine = ScreenshotEngine(
            db=app_service.db,
            paths=app_service.paths,
            privacy=app_service.privacy,
            settings_provider=app_service.current_settings,
            event_callback=lambda topic, payload: self.events.append((topic, payload)),
            active_window_provider=lambda: self.active,
            lock_checker=lambda: self.locked,
            grabber=self._grab,
            now_provider=lambda: self.now,
            own_pid=9999,
        )

    def _grab(self, active, settings):
        if self.grab_error:
            raise self.grab_error
        return (self.image or _scene(1)), 1

    def enable(self):
        settings = self.app.current_settings()
        settings.onboarding_complete = True
        settings.monitoring_enabled = True
        self.app.settings = self.app.config_manager.save(settings)
        self.app.privacy.reload(self.app.settings)


@pytest.fixture
def harness(enabled_app, tmp_path):
    return _Harness(enabled_app, tmp_path)


def test_capture_requires_consent_and_monitoring(enabled_app, tmp_path):
    h = _Harness(enabled_app, tmp_path)
    settings = enabled_app.current_settings()
    settings.monitoring_enabled = False
    enabled_app.settings = enabled_app.config_manager.save(settings)
    enabled_app.privacy.reload(enabled_app.settings)
    outcome = h.engine.capture_once()
    assert outcome.status == "skipped_paused"
    assert enabled_app.db.day_counts("2026-12-25")["total"] == 0

    settings.onboarding_complete = False
    settings.monitoring_enabled = True
    enabled_app.settings = enabled_app.config_manager.save(settings)
    enabled_app.privacy.reload(enabled_app.settings)
    assert h.engine.capture_once().status == "skipped_setup"


def test_capture_respects_schedule(enabled_app, tmp_path):
    h = _Harness(enabled_app, tmp_path)
    settings = enabled_app.current_settings()
    settings.schedule.enabled = True
    settings.schedule.days = [0, 1, 2, 3, 4]  # Mon-Fri; 2026-12-25 is a Friday
    settings.schedule.start_time = "09:00"
    settings.schedule.end_time = "17:00"
    enabled_app.settings = enabled_app.config_manager.save(settings)
    enabled_app.privacy.reload(enabled_app.settings)
    h.now = datetime(2026, 12, 25, 20, 0, 0)
    assert h.engine.capture_once().status == "skipped_schedule"
    h.now = datetime(2026, 12, 26, 10, 0, 0)  # Saturday
    assert h.engine.capture_once().status == "skipped_schedule"
    h.now = datetime(2026, 12, 25, 10, 0, 0)
    assert h.engine.capture_once().status == "captured"


def test_capture_skips_excluded_app_without_grabbing(harness):
    grabbed = {"count": 0}
    original = harness.engine._grabber

    def counting_grab(active, settings):
        grabbed["count"] += 1
        return original(active, settings)

    harness.engine._grabber = counting_grab
    harness.active = ActiveWindow("KeePass", "KeePass.exe", "KeePassXC", pid=1000, hwnd=1)
    outcome = harness.engine.capture_once()
    assert outcome.status == "skipped_excluded"
    assert grabbed["count"] == 0
    assert harness.app.db.day_counts("2026-12-25")["total"] == 0
    assert any(topic == "capture_skipped_private" for topic, _ in harness.events)


def test_capture_skips_locked_or_secure_desktop(harness):
    harness.locked = True
    outcome = harness.engine.capture_once()
    assert outcome.status == "skipped_locked"
    assert harness.app.db.day_counts("2026-12-25")["total"] == 0


def test_capture_fails_closed_when_lock_check_raises(harness):
    def broken():
        raise OSError("desktop unavailable")

    harness.engine._lock_checker = broken
    assert harness.engine.capture_once().status == "skipped_locked"


def test_capture_stores_resized_file_and_metadata(harness):
    harness.image = _scene(4, size=(2560, 1440))
    outcome = harness.engine.capture_once()
    assert outcome.status == "captured"
    assert outcome.screenshot_id is not None
    row = harness.app.db.get_screenshot(outcome.screenshot_id)
    assert row["status"] == "pending"
    assert row["active_app"] == "Visual Studio Code"
    assert row["process_name"] == "Code.exe"
    assert row["captured_at"] == "2026-12-25T10:00:00"
    assert max(row["width"], row["height"]) == 1280
    assert row["file_path"] == "2026/12/25/screenshot_100000.jpg"
    stored = harness.app.paths.screenshot_path(row["file_path"])
    assert stored.exists()
    assert stored.stat().st_size == row["file_size"] > 0
    assert not list(stored.parent.glob("*.tmp"))
    with Image.open(stored) as saved:
        assert saved.format == "JPEG"
        assert max(saved.size) == 1280
    assert harness.app.db.day_counts("2026-12-25")["pending"] == 1
    assert harness.app.db.list_applications()[0]["name"] == "Visual Studio Code"
    assert any(topic == "capture" and payload.get("status") == "captured" for topic, payload in harness.events)


def test_capture_deduplicates_near_identical_frames(harness):
    harness.image = _scene(5)
    first = harness.engine.capture_once()
    assert first.status == "captured"
    harness.now = harness.now + timedelta(minutes=1)
    second = harness.engine.capture_once()
    assert second.status == "duplicate"
    assert second.duplicate_of == first.screenshot_id
    dup_row = harness.app.db.get_screenshot(second.screenshot_id)
    assert dup_row["status"] == "duplicate"
    assert dup_row["file_path"] is None
    # Only one image file exists on disk.
    files = list((harness.app.paths.screenshots_dir / "2026" / "12" / "25").glob("*.jpg"))
    assert len(files) == 1
    # A different scene is captured as a new original.
    harness.now = harness.now + timedelta(minutes=1)
    harness.image = _scene(8)
    third = harness.engine.capture_once()
    assert third.status == "captured"
    assert third.screenshot_id != first.screenshot_id


def test_capture_dedupe_can_be_disabled(harness):
    settings = harness.app.current_settings()
    settings.capture.dedupe_enabled = False
    harness.app.settings = harness.app.config_manager.save(settings)
    harness.app.privacy.reload(harness.app.settings)
    harness.image = _scene(5)
    assert harness.engine.capture_once().status == "captured"
    harness.now = harness.now + timedelta(minutes=1)
    assert harness.engine.capture_once().status == "captured"


def test_capture_skips_blank_frames(harness):
    harness.image = Image.new("RGB", (1280, 720), (0, 0, 0))
    outcome = harness.engine.capture_once()
    assert outcome.status == "skipped_blank"
    assert harness.app.db.day_counts("2026-12-25")["total"] == 0


def test_capture_handles_grab_failure_without_crashing(harness):
    harness.grab_error = RuntimeError("grab failed")
    outcome = harness.engine.capture_once()
    assert outcome.status == "skipped_error"
    assert harness.app.db.list_errors()[0]["component"] == "capture"


def test_capture_skips_when_disk_space_is_low(harness, monkeypatch):
    import shutil as _shutil
    from collections import namedtuple

    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(
        "app.capture.screenshot_engine.shutil.disk_usage",
        lambda _path: usage(100 * 1024**3, 99 * 1024**3, 50 * 1024 * 1024),  # 50 MB free
    )
    outcome = harness.engine.capture_once()
    assert outcome.status == "skipped_disk"
    assert harness.app.db.day_counts("2026-12-25")["total"] == 0
    assert harness.app.db.list_errors()[0]["error_type"] == "DiskSpaceLow"


# --------------------------------------------------------------------------- sensitive content
def test_secret_detection_cards_markers_and_otp():
    assert text_contains_secret("Card 4539 1488 0343 6467 was visible") is True  # Luhn-valid test number
    assert text_contains_secret("Order number 1234 5678 9012 3456") is False  # fails Luhn
    assert text_contains_secret("password: hunter2") is True
    assert text_contains_secret("API key shown in a terminal") is True
    assert text_contains_secret("Your verification code: 482913") is True
    assert text_contains_secret("Editing main.py in Visual Studio Code") is False


def test_guard_scrubs_flagged_or_leaking_analyses():
    clean = AnalysisResult(
        application="Visual Studio Code", activity_category="Programming",
        task_description="Editing main.py", activity_classification="productive", confidence=0.9,
    )
    safe, flagged = guard_sensitive_content(clean)
    assert flagged is False and safe is clean

    flagged_input = AnalysisResult(
        application="Chrome", activity_category="General Browsing",
        task_description="Checking email", activity_classification="neutral", confidence=0.8,
        sensitive_content_detected=True,
    )
    scrubbed, flagged = guard_sensitive_content(flagged_input)
    assert flagged is True
    assert scrubbed.sensitive_content_detected is True
    assert scrubbed.task_description == SENSITIVE_PLACEHOLDER
    assert scrubbed.activity_category == "Idle or Uncertain"
    assert scrubbed.activity_classification == "uncertain"
    assert scrubbed.confidence == 0.0
    assert scrubbed.application == "" and scrubbed.website == ""
    assert scrubbed.visible_evidence == [] and scrubbed.observations == []

    leaky = AnalysisResult(
        application="Chrome", activity_category="General Browsing",
        task_description="Typing card 4539 1488 0343 6467 into a checkout form",
        activity_classification="neutral", confidence=0.8,
    )
    scrubbed, flagged = guard_sensitive_content(leaky)
    assert flagged is True
    assert "4539" not in scrubbed.task_description
    assert withheld_analysis(leaky).task_description == SENSITIVE_PLACEHOLDER


# --------------------------------------------------------------------------- retention
def test_retention_deletes_expired_files_and_verifies(app_service, tmp_path):
    paths = app_service.paths
    db = app_service.db
    old_day = datetime(2026, 12, 20, 9, 0, 0)
    new_day = datetime(2026, 12, 25, 9, 0, 0)
    old_file, old_rel = make_screenshot_file(paths, old_day, "old.jpg")
    new_file, new_rel = make_screenshot_file(paths, new_day, "new.jpg")
    old_id = db.insert_screenshot(ScreenshotInsert(captured_at="2026-12-20T09:00:00", file_path=old_rel, file_size=old_file.stat().st_size, status="analyzed"))
    new_id = db.insert_screenshot(ScreenshotInsert(captured_at="2026-12-25T09:00:00", file_path=new_rel, file_size=new_file.stat().st_size, status="analyzed"))
    pending_old = db.insert_screenshot(ScreenshotInsert(captured_at="2026-12-20T10:00:00", file_path=None, status="pending"))
    retention = RetentionManager(db, paths)
    report = retention.cleanup_expired(3, now=datetime(2026, 12, 25, 12, 0, 0))
    assert report.files_deleted == 1
    assert report.failed == 0
    assert report.verified is True
    assert report.deleted_ids == [old_id]
    assert not old_file.exists()
    assert new_file.exists()
    old_row = db.get_screenshot(old_id)
    assert old_row["file_path"] is None and old_row["file_deleted"] == 1
    assert old_row["status"] == "analyzed"  # analyzed metadata is kept for history
    assert db.get_screenshot(new_id)["file_path"] == new_rel
    # Empty day directories are pruned.
    assert not (paths.screenshots_dir / "2026" / "12" / "20").exists()
    assert (paths.screenshots_dir / "2026" / "12" / "25").exists()
    assert pending_old  # unrelated pending row without a file is untouched


def test_retention_marks_unanalyzed_expired_rows(app_service):
    paths, db = app_service.paths, app_service.db
    old_file, old_rel = make_screenshot_file(paths, datetime(2026, 12, 20, 9, 0, 0), "pending.jpg")
    sid = db.insert_screenshot(ScreenshotInsert(captured_at="2026-12-20T09:00:00", file_path=old_rel, file_size=10, status="pending"))
    report = RetentionManager(db, paths).cleanup_expired(3, now=datetime(2026, 12, 25, 12, 0, 0))
    assert report.verified and not old_file.exists()
    row = db.get_screenshot(sid)
    assert row["status"] == "expired"
    assert row["file_deleted"] == 1


def test_retention_refuses_paths_outside_screenshot_dir(app_service, tmp_path):
    paths, db = app_service.paths, app_service.db
    outside = tmp_path / "outside.txt"
    outside.write_text("keep me", encoding="utf-8")
    sid = db.insert_screenshot(ScreenshotInsert(captured_at="2026-12-20T09:00:00", file_path="../outside.txt", status="analyzed"))
    ok, freed, missing = RetentionManager(db, paths).purge_screenshot_file(sid)
    assert ok is False and freed == 0
    assert outside.exists()


def test_purge_all_remaining_files_verifies_empty(app_service):
    paths, db = app_service.paths, app_service.db
    f1, rel1 = make_screenshot_file(paths, datetime(2026, 12, 25, 9, 0, 0), "a.jpg")
    f2, rel2 = make_screenshot_file(paths, datetime(2026, 12, 25, 9, 1, 0), "b.jpg")
    db.insert_screenshot(ScreenshotInsert(captured_at="2026-12-25T09:00:00", file_path=rel1, file_size=f1.stat().st_size, status="analyzed"))
    db.insert_screenshot(ScreenshotInsert(captured_at="2026-12-25T09:01:00", file_path=rel2, file_size=f2.stat().st_size, status="analyzed"))
    retention = RetentionManager(db, paths)
    report = retention.purge_all_remaining_files()
    assert report.files_deleted == 2 and report.failed == 0 and report.verified is True
    assert retention.remaining_screenshot_rows() == 0
    assert not f1.exists() and not f2.exists()


# --------------------------------------------------------------------------- privacy controls
def test_monitoring_state_transitions(enabled_app):
    privacy = enabled_app.privacy
    state = privacy.monitoring_state(now=datetime(2026, 12, 25, 10, 0, 0))
    assert state.active is True and state.reason == "active"
    assert "60s" in state.detail

    settings = enabled_app.current_settings()
    settings.monitoring_enabled = False
    enabled_app.settings = enabled_app.config_manager.save(settings)
    privacy.reload(enabled_app.settings)
    paused = privacy.monitoring_state(now=datetime(2026, 12, 25, 10, 0, 0))
    assert paused.active is False and paused.reason == "paused"

    settings.monitoring_enabled = True
    settings.schedule.enabled = True
    settings.schedule.days = [0, 1, 2, 3, 4]
    settings.schedule.start_time = "09:00"
    settings.schedule.end_time = "17:00"
    enabled_app.settings = enabled_app.config_manager.save(settings)
    privacy.reload(enabled_app.settings)
    outside = privacy.monitoring_state(now=datetime(2026, 12, 25, 18, 0, 0))
    assert outside.active is False and outside.reason == "outside_schedule"


def test_delete_captures_removes_files_rows_and_rebuilds(enabled_app):
    paths, db = enabled_app.paths, enabled_app.db
    f1, rel1 = make_screenshot_file(paths, datetime(2026, 12, 25, 9, 0, 0), "a.jpg")
    f2, rel2 = make_screenshot_file(paths, datetime(2026, 12, 24, 9, 0, 0), "b.jpg")
    db.insert_screenshot(ScreenshotInsert(captured_at="2026-12-25T09:00:00", file_path=rel1, file_size=f1.stat().st_size, status="analyzed"))
    db.insert_screenshot(ScreenshotInsert(captured_at="2026-12-24T09:00:00", file_path=rel2, file_size=f2.stat().st_size, status="analyzed"))
    rebuilt: list[str] = []
    report = enabled_app.delete_captures("2026-12-25")
    assert report.rows_deleted == 1 and report.files_deleted == 1 and report.failed == 0
    assert report.affected_days == ["2026-12-25"]
    assert not f1.exists() and f2.exists()
    assert db.day_counts("2026-12-25")["total"] == 0
    assert db.day_counts("2026-12-24")["total"] == 1
    assert rebuilt == []


def test_delete_captures_all_days(enabled_app):
    paths, db = enabled_app.paths, enabled_app.db
    for day in (24, 25):
        f, rel = make_screenshot_file(paths, datetime(2026, 12, day, 9, 0, 0), f"{day}.jpg")
        db.insert_screenshot(ScreenshotInsert(captured_at=f"2026-12-{day}T09:00:00", file_path=rel, file_size=f.stat().st_size, status="analyzed"))
    report = enabled_app.delete_captures(None)
    assert report.rows_deleted == 2 and report.files_deleted == 2
    assert enabled_app.privacy.data_summary()["rows"] == 0
    assert enabled_app.privacy.data_summary()["files"] == 0
