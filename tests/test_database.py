"""SQLite schema, repository and duplicate-email guard tests."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app.database.database import Database, DatabaseError, DuplicateEmailError
from app.database.migrations import LATEST_SCHEMA_VERSION
from app.database.models import ScreenshotInsert
from tests.conftest import insert_analyzed, insert_duplicate, make_analysis

EXPECTED_TABLES = {
    "settings", "screenshots", "screenshot_analyses", "applications", "activity_sessions",
    "daily_summaries", "recommendations", "reports", "email_reports", "error_logs",
    "performance_metrics",
}


def test_schema_created_with_wal_and_latest_version(db: Database):
    assert db.schema_version == LATEST_SCHEMA_VERSION == 2
    assert EXPECTED_TABLES <= set(db.table_names())
    assert db.quick_check() is True
    mode = db.conn.execute("PRAGMA journal_mode").fetchone()[0]
    assert str(mode).lower() == "wal"
    assert db.conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_migrations_are_idempotent(tmp_path: Path):
    path = tmp_path / "reopen.db"
    first = Database(path)
    first.set_setting("hello", {"a": 1})
    first.close()
    second = Database(path)
    assert second.schema_version == LATEST_SCHEMA_VERSION
    assert second.get_setting("hello") == {"a": 1}
    second.close()


def test_newer_schema_is_refused(tmp_path: Path):
    path = tmp_path / "future.db"
    conn = sqlite3.connect(path)
    conn.execute(f"PRAGMA user_version = {LATEST_SCHEMA_VERSION + 5}")
    conn.commit()
    conn.close()
    with pytest.raises(RuntimeError, match="newer"):
        Database(path)


def test_settings_round_trip_and_mirror(db: Database):
    db.set_setting("email.last_test_status", "ok")
    assert db.get_setting("email.last_test_status") == "ok"
    assert db.get_setting("missing", "fallback") == "fallback"
    db.mirror_settings({"capture": {"interval_seconds": 60}, "schema_version": 1})
    assert db.get_setting("config.capture") == {"interval_seconds": 60}
    assert db.get_setting("config.schema_version") is None


def test_screenshot_insert_update_and_field_guard(db: Database):
    sid = db.insert_screenshot(ScreenshotInsert(captured_at="2026-12-25T09:00:00", file_path="screenshots/2026/12/25/a.jpg", active_app="Code"))
    row = db.get_screenshot(sid)
    assert row["status"] == "pending"
    assert row["active_app"] == "Code"
    db.update_screenshot(sid, status="analyzed", width=1280, height=720, file_deleted=True)
    row = db.get_screenshot(sid)
    assert row["status"] == "analyzed"
    assert row["width"] == 1280
    assert row["file_deleted"] == 1
    with pytest.raises(ValueError):
        db.update_screenshot(sid, captured_at="2020-01-01T00:00:00")
    with pytest.raises(DatabaseError):
        db.update_screenshot(sid, status="not-a-status")


def test_day_counts_and_pending_recovery(db: Database):
    day = datetime(2026, 12, 25, 9, 0, 0)
    a = insert_analyzed(db, day)
    insert_duplicate(db, day + timedelta(minutes=1), a)
    pending = db.insert_screenshot(ScreenshotInsert(captured_at="2026-12-25T09:05:00", file_path="screenshots/x.jpg", status="pending"))
    db.update_screenshot(pending, status="analyzing")
    assert db.count_pending() == 1
    assert db.recover_interrupted_analyses() == 1
    assert db.get_screenshot(pending)["status"] == "pending"
    counts = db.day_counts("2026-12-25")
    assert counts["total"] == 3
    assert counts["analyzed"] == 1
    assert counts["duplicate"] == 1
    assert counts["pending"] == 1
    assert [row["id"] for row in db.pending_screenshots()] == [pending]


def test_analysis_round_trip_and_low_confidence_flag(db: Database):
    day = datetime(2026, 12, 25, 10, 0, 0)
    sid = insert_analyzed(db, day, analysis=make_analysis(confidence=0.4, category="Programming"))
    analysis = db.get_analysis(sid)
    assert analysis["activity_category"] == "Programming"
    assert analysis["confidence"] == pytest.approx(0.4)
    assert analysis["low_confidence"] is True
    assert analysis["visible_evidence"] == ["code editor with a Python file open"]
    assert analysis["sensitive_content_detected"] is False
    # Upsert replaces the existing analysis for the same screenshot.
    db.save_analysis(sid, make_analysis(confidence=0.9, description="Updated"), model="qwen3-vl:4b-instruct", inference_ms=800)
    updated = db.get_analysis(sid)
    assert updated["task_description"] == "Updated"
    assert updated["low_confidence"] is False
    assert updated["model"] == "qwen3-vl:4b-instruct"


def test_observations_include_duplicates_inheriting_original_analysis(db: Database):
    day = datetime(2026, 12, 25, 9, 0, 0)
    original = insert_analyzed(db, day, analysis=make_analysis(description="Writing tests"))
    dup = insert_duplicate(db, day + timedelta(minutes=1), original)
    skipped = db.insert_screenshot(ScreenshotInsert(captured_at="2026-12-25T09:02:00", file_path=None, status="skipped"))
    observations = db.list_observations_for_day("2026-12-25")
    assert [o["screenshot_id"] for o in observations] == [original, dup]
    assert observations[1]["capture_status"] == "duplicate"
    assert observations[1]["duplicate_of"] == original
    assert observations[1]["analysis"]["task_description"] == "Writing tests"
    assert skipped not in [o["screenshot_id"] for o in observations]


def test_recent_phashes_excludes_duplicates_and_old_rows(db: Database):
    now = datetime(2026, 12, 25, 12, 0, 0)
    db.insert_screenshot(ScreenshotInsert(captured_at="2026-12-25T11:55:00", file_path="a.jpg", phash="f0f0f0f0f0f0f0f0", status="pending"))
    db.insert_screenshot(ScreenshotInsert(captured_at="2026-12-25T11:56:00", file_path="b.jpg", phash="0f0f0f0f0f0f0f0f", status="duplicate", duplicate_of=1))
    db.insert_screenshot(ScreenshotInsert(captured_at="2026-12-25T10:00:00", file_path="c.jpg", phash="aaaaaaaaaaaaaaaa", status="analyzed"))
    recent = db.recent_phashes((now - timedelta(minutes=15)).isoformat())
    assert [row["phash"] for row in recent] == ["f0f0f0f0f0f0f0f0"]


def test_applications_tracking(db: Database):
    db.touch_application("Code.exe", "2026-12-25T09:00:00")
    db.touch_application("Code.exe", "2026-12-25T09:05:00")
    db.note_application_analysis("Code.exe", "Programming")
    apps = db.list_applications()
    assert len(apps) == 1
    assert apps[0]["capture_count"] == 2
    assert apps[0]["analyzed_count"] == 1
    assert apps[0]["last_category"] == "Programming"


def test_sessions_replace_and_decode(db: Database):
    sessions = [
        {
            "start_time": "2026-12-25T09:00:00", "end_time": "2026-12-25T09:10:00",
            "primary_application": "Visual Studio Code", "applications": ["Visual Studio Code", "Google Chrome"],
            "activity_category": "Programming", "task_description": "Coding", "classification": "productive",
            "confidence": 0.85, "screenshot_count": 3, "observed_seconds": 600.0,
            "segments": [{"start": "2026-12-25T09:00:00"}], "evidence": ["editor open"],
            "screenshot_ids": [1, 2, 3],
        }
    ]
    ids = db.replace_sessions("2026-12-25", sessions)
    assert len(ids) == 1
    stored = db.list_sessions("2026-12-25")
    assert stored[0]["applications"] == ["Visual Studio Code", "Google Chrome"]
    assert stored[0]["segments"] == [{"start": "2026-12-25T09:00:00"}]
    assert db.get_current_session("2026-12-25")["id"] == ids[0]
    # Replacing again removes old sessions.
    db.replace_sessions("2026-12-25", [])
    assert db.list_sessions("2026-12-25") == []


def test_daily_summary_and_recommendations(db: Database):
    summary_id = db.save_daily_summary({
        "summary_date": "2026-12-25", "capture_count": 5, "analyzed_count": 4,
        "coverage_minutes": 120.0, "observed_minutes": 100.0, "unknown_minutes": 20.0,
        "category_distribution": {"Programming": 80.0}, "app_distribution": {"Code": 80.0},
        "classification_distribution": {"productive": 80.0},
        "analysis": {"executive_summary": "Mostly coding.", "sections": []},
        "data_confidence": 0.8, "model_used": "qwen3-vl:2b-instruct",
    })
    assert summary_id > 0
    summary = db.get_daily_summary("2026-12-25")
    assert summary["category_distribution"] == {"Programming": 80.0}
    assert summary["analysis"]["executive_summary"] == "Mostly coding."
    listed = db.list_summaries()
    assert listed[0]["executive_summary"] == "Mostly coding."
    db.replace_recommendations("2026-12-25", [
        {"category": "focus", "text": "Try a 25-minute focus block.", "rationale": "Fragmented morning.", "evidence": ["3 short sessions"], "confidence": 0.6}
    ])
    recs = db.list_recommendations("2026-12-25")
    assert len(recs) == 1
    assert recs[0]["evidence"] == ["3 short sessions"]
    db.replace_recommendations("2026-12-25", [])
    assert db.list_recommendations("2026-12-25") == []


def test_reports_upsert_and_listing(db: Database):
    db.save_report("2026-12-25", None, "reports/2026/12/2026-12-25.html", "reports/2026/12/2026-12-25.txt", "2026-12-25T22:00:00", 120.0, 100.0, 4)
    db.save_report("2026-12-25", None, "reports/2026/12/2026-12-25.html", "reports/2026/12/2026-12-25.txt", "2026-12-25T22:05:00", 130.0, 110.0, 5)
    report = db.get_report("2026-12-25")
    assert report["analyzed_count"] == 5
    assert report["generated_at"] == "2026-12-25T22:05:00"
    assert [r["report_date"] for r in db.list_reports()] == ["2026-12-25"]


def _email_record(db: Database, report_date: str = "2026-12-25", recipient: str = "me@example.com", token: str = "tok-1"):
    return db.create_or_reset_email_record(
        report_date=report_date, recipient=recipient, sender="bot@example.com",
        subject="DeskBuddy report", report_path="reports/2026/12/2026-12-25.html",
        content_hash="abc123", approval_token=token,
    )


def test_email_record_lifecycle_and_duplicate_guard(db: Database):
    record = _email_record(db)
    assert record["status"] == "pending_approval"
    assert db.has_sent_email("2026-12-25", "me@example.com") is False
    # Re-preparing a pending record resets the same row instead of creating another.
    again = _email_record(db, token="tok-2")
    assert again["id"] == record["id"]
    assert again["approval_token"] == "tok-2"
    db.update_email_record(record["id"], status="approved", approved_at="2026-12-25T22:10:00")
    # While approved/in-flight, a new record for the same report+recipient is refused.
    with pytest.raises(DuplicateEmailError):
        _email_record(db, token="tok-3")
    db.update_email_record(record["id"], status="sent", sent_at="2026-12-25T22:11:00", message_id="<m1>")
    assert db.has_sent_email("2026-12-25", "me@example.com") is True
    with pytest.raises(DuplicateEmailError):
        _email_record(db, token="tok-4")
    # A different recipient is independent.
    other = _email_record(db, recipient="other@example.com")
    assert other["id"] != record["id"]


def test_email_unique_indexes_enforced_by_sqlite(db: Database):
    record = _email_record(db)
    db.update_email_record(record["id"], status="sent", sent_at="2026-12-25T22:11:00")
    with pytest.raises(sqlite3.IntegrityError):
        db.conn.execute(
            """INSERT INTO email_reports(report_date, recipient, status, created_at, updated_at)
               VALUES ('2026-12-25', 'me@example.com', 'sent', 'x', 'x')"""
        )
    with pytest.raises(sqlite3.IntegrityError):
        db.conn.execute(
            """INSERT INTO email_reports(report_date, recipient, status, created_at, updated_at)
               VALUES ('2026-12-26', 'me@example.com', 'approved', 'x', 'x')"""
        )
        db.conn.execute(
            """INSERT INTO email_reports(report_date, recipient, status, created_at, updated_at)
               VALUES ('2026-12-26', 'me@example.com', 'sending', 'x', 'x')"""
        )


def test_failed_email_can_be_retried_with_new_token(db: Database):
    record = _email_record(db)
    db.update_email_record(record["id"], status="failed", attempts=1, last_error="SMTP down")
    retried = _email_record(db, token="tok-retry")
    assert retried["id"] == record["id"]
    assert retried["status"] == "pending_approval"
    assert retried["approval_token"] == "tok-retry"
    assert retried["last_error"] == ""


def test_errors_are_redacted_and_metrics_aggregate(db: Database):
    db.add_error(
        "email", "SMTPError", "Login failed for me@example.com with password=hunter2",
        context={"password": "hunter2", "host": "smtp.example.com", "task": "secret task"},
    )
    error = db.list_errors()[0]
    assert "hunter2" not in error["message"]
    assert "me@example.com" not in error["message"]
    assert error["context"]["password"] == "[REDACTED]"
    assert error["context"]["task"] == "[REDACTED]"
    assert error["context"]["host"] == "smtp.example.com"
    db.add_metric("inference_duration_ms", 1000.0, "ms")
    db.add_metric("inference_duration_ms", 2000.0, "ms")
    assert db.metric_average("inference_duration_ms") == pytest.approx(1500.0)
    assert len(db.get_metrics("inference_duration_ms")) == 2
    assert db.metric_average("missing") is None


def test_delete_screenshot_rows_cascades_analysis(db: Database):
    sid = insert_analyzed(db, datetime(2026, 12, 25, 9, 0, 0))
    db.delete_screenshot_rows([sid])
    assert db.get_screenshot(sid) is None
    assert db.get_analysis(sid) is None
