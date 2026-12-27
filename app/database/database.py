"""SQLite repository for DeskBuddy.

Each thread gets its own connection; WAL mode and a busy timeout keep the
capture thread, AI worker and UI responsive without corrupting data. The
database stores metadata and analysis text only — never screenshot bytes.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Any, Iterator

from app.core.logging_config import redact_text
from app.database.migrations import LATEST_SCHEMA_VERSION, apply_migrations
from app.database.models import (
    UPDATABLE_SCREENSHOT_FIELDS,
    ScreenshotInsert,
)
from app.utils.time_utils import day_bounds, now_local, to_iso

logger = logging.getLogger(__name__)


class DuplicateEmailError(RuntimeError):
    """Raised when an email for the same report and recipient was already sent."""


class DatabaseError(RuntimeError):
    """User-presentable database failure."""


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _loads(value: str | None, default: Any) -> Any:
    if value is None or value == "":
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


class Database:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self._init_lock = threading.Lock()
        self.schema_version = self._initialize()

    # ------------------------------------------------------------------ connections
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=15.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 8000")
        conn.execute("PRAGMA synchronous = NORMAL")
        return conn

    @property
    def conn(self) -> sqlite3.Connection:
        existing: sqlite3.Connection | None = getattr(self._local, "conn", None)
        if existing is None:
            existing = self._connect()
            self._local.conn = existing
        return existing

    def close_thread_connection(self) -> None:
        existing: sqlite3.Connection | None = getattr(self._local, "conn", None)
        if existing is not None:
            try:
                existing.close()
            finally:
                self._local.conn = None

    def close(self) -> None:
        self.close_thread_connection()

    def _initialize(self) -> int:
        with self._init_lock:
            conn = self.conn
            try:
                conn.execute("PRAGMA journal_mode = WAL")
            except sqlite3.DatabaseError:
                # Another process opening the DB at the exact same moment can transiently lock this.
                logger.warning("Could not set WAL journal mode immediately", exc_info=True)
            version = apply_migrations(conn)
            check = conn.execute("PRAGMA quick_check").fetchone()[0]
            if check != "ok":
                raise DatabaseError(f"Database integrity check failed: {check}")
            return version

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self.conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
            conn.execute("COMMIT")
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise

    def quick_check(self) -> bool:
        try:
            return self.conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        except sqlite3.Error:
            return False

    def _execute(self, sql: str, params: tuple[Any, ...] = ()) -> sqlite3.Cursor:
        try:
            return self.conn.execute(sql, params)
        except sqlite3.Error as exc:
            logger.error("Database operation failed: %s", exc.__class__.__name__)
            raise DatabaseError(f"Database operation failed: {exc}") from exc

    # ------------------------------------------------------------------ settings
    def set_setting(self, key: str, value: Any) -> None:
        self._execute(
            """INSERT INTO settings(key, value, updated_at) VALUES (?, ?, ?)
               ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at""",
            (key, _json(value), to_iso(now_local())),
        )

    def get_setting(self, key: str, default: Any = None) -> Any:
        row = self._execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return _loads(row["value"], default) if row else default

    def mirror_settings(self, settings_dict: dict[str, Any]) -> None:
        """Persist a copy of settings sections in the Settings table (no secrets)."""
        stamp = to_iso(now_local())
        with self.transaction() as conn:
            for key, value in settings_dict.items():
                if key == "schema_version":
                    continue
                conn.execute(
                    """INSERT INTO settings(key, value, updated_at) VALUES (?, ?, ?)
                       ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at""",
                    (f"config.{key}", _json(value), stamp),
                )

    # ------------------------------------------------------------------ screenshots
    def insert_screenshot(self, item: ScreenshotInsert) -> int:
        cur = self._execute(
            """INSERT INTO screenshots(
                   captured_at, file_path, file_size, width, height, image_format, phash,
                   active_app, process_name, window_title, monitor_index, capture_duration_ms,
                   duplicate_of, status, status_reason, queued_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                item.captured_at, item.file_path, item.file_size, item.width, item.height,
                item.image_format, item.phash, item.active_app, item.process_name,
                item.window_title, item.monitor_index, item.capture_duration_ms,
                item.duplicate_of, item.status, item.status_reason, item.queued_at,
            ),
        )
        return int(cur.lastrowid)

    def _screenshot_row(self, row: sqlite3.Row | None) -> dict[str, Any] | None:
        return dict(row) if row is not None else None

    def get_screenshot(self, screenshot_id: int) -> dict[str, Any] | None:
        row = self._execute("SELECT * FROM screenshots WHERE id = ?", (screenshot_id,)).fetchone()
        return self._screenshot_row(row)

    def update_screenshot(self, screenshot_id: int, **fields: Any) -> None:
        invalid = set(fields) - UPDATABLE_SCREENSHOT_FIELDS
        if invalid:
            raise ValueError(f"Cannot update screenshot fields: {sorted(invalid)}")
        if not fields:
            return
        assignments = ", ".join(f"{name} = ?" for name in fields)
        values = [int(value) if isinstance(value, bool) else value for value in fields.values()]
        values.append(screenshot_id)
        self._execute(f"UPDATE screenshots SET {assignments} WHERE id = ?", tuple(values))

    def delete_screenshot_rows(self, ids: list[int]) -> None:
        if not ids:
            return
        placeholders = ",".join("?" for _ in ids)
        with self.transaction() as conn:
            conn.execute(f"DELETE FROM screenshots WHERE id IN ({placeholders})", tuple(ids))

    def recent_phashes(self, since_iso: str, limit: int = 80) -> list[dict[str, Any]]:
        """Recent original captures that can serve as duplicate references."""
        rows = self._execute(
            """SELECT id, captured_at, phash, file_path, active_app, process_name,
                      width, height, file_deleted
               FROM screenshots
               WHERE captured_at >= ? AND phash IS NOT NULL AND duplicate_of IS NULL
                 AND status IN ('pending','analyzing','analyzed','failed')
               ORDER BY captured_at DESC, id DESC LIMIT ?""",
            (since_iso, limit),
        ).fetchall()
        return [dict(row) for row in rows]

    def pending_screenshots(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self._execute(
            """SELECT * FROM screenshots
               WHERE status = 'pending' AND file_path IS NOT NULL
               ORDER BY captured_at ASC, id ASC LIMIT ?""",
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]

    def count_pending(self) -> int:
        return int(
            self._execute(
                "SELECT COUNT(*) FROM screenshots WHERE status IN ('pending','analyzing')"
            ).fetchone()[0]
        )

    def recover_interrupted_analyses(self) -> int:
        """Return interrupted 'analyzing' jobs to the pending queue after a crash."""
        cur = self._execute(
            """UPDATE screenshots
               SET status = 'pending', status_reason = 'Recovered after interrupted analysis',
                   queued_at = COALESCE(queued_at, ?)
               WHERE status = 'analyzing'""",
            (to_iso(now_local()),),
        )
        return int(cur.rowcount)

    def list_screenshots_for_day(self, day: date | str) -> list[dict[str, Any]]:
        start, end = day_bounds(day)
        rows = self._execute(
            """SELECT s.*, a.activity_category AS analysis_category, a.task_description,
                      a.activity_classification AS analysis_classification, a.confidence AS analysis_confidence
               FROM screenshots s
               LEFT JOIN screenshot_analyses a ON a.screenshot_id = s.id
               WHERE s.captured_at >= ? AND s.captured_at < ?
               ORDER BY s.captured_at ASC, s.id ASC""",
            (to_iso(start), to_iso(end)),
        ).fetchall()
        return [dict(row) for row in rows]

    def latest_capture(self) -> dict[str, Any] | None:
        row = self._execute(
            """SELECT s.*, a.activity_category AS analysis_category, a.task_description,
                      a.activity_classification AS analysis_classification, a.confidence AS analysis_confidence
               FROM screenshots s
               LEFT JOIN screenshot_analyses a ON a.screenshot_id = s.id
               WHERE s.status != 'skipped' OR a.id IS NOT NULL
               ORDER BY s.captured_at DESC, s.id DESC LIMIT 1"""
        ).fetchone()
        return self._screenshot_row(row)

    def latest_successful_analysis(self) -> dict[str, Any] | None:
        row = self._execute(
            """SELECT a.*, s.captured_at, s.active_app, s.process_name, s.model AS screenshot_model
               FROM screenshot_analyses a
               JOIN screenshots s ON s.id = a.screenshot_id
               WHERE a.sensitive_content_detected = 0
               ORDER BY s.analyzed_at DESC, a.id DESC LIMIT 1"""
        ).fetchone()
        return dict(row) if row else None

    def day_counts(self, day: date | str) -> dict[str, int]:
        start, end = day_bounds(day)
        rows = self._execute(
            """SELECT status, COUNT(*) AS n FROM screenshots
               WHERE captured_at >= ? AND captured_at < ? GROUP BY status""",
            (to_iso(start), to_iso(end)),
        ).fetchall()
        counts = {"total": 0, "analyzed": 0, "duplicate": 0, "pending": 0, "analyzing": 0,
                  "failed": 0, "skipped": 0, "sensitive": 0, "expired": 0}
        for row in rows:
            counts[str(row["status"])] = int(row["n"])
            counts["total"] += int(row["n"])
        return counts

    # ------------------------------------------------------------------ analyses
    def save_analysis(
        self,
        screenshot_id: int,
        analysis: dict[str, Any],
        *,
        model: str,
        inference_ms: float,
        prompt_tokens: int = 0,
        eval_tokens: int = 0,
        raw_model: str = "",
    ) -> None:
        confidence = float(analysis.get("confidence", 0.0) or 0.0)
        self._execute(
            """INSERT INTO screenshot_analyses(
                   screenshot_id, timestamp, application, website, activity_category,
                   task_description, activity_classification, confidence, visible_evidence,
                   possible_task, observations, recommendations, sensitive_content_detected,
                   raw_model, model, inference_ms, prompt_tokens, eval_tokens, low_confidence
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(screenshot_id) DO UPDATE SET
                   timestamp=excluded.timestamp, application=excluded.application,
                   website=excluded.website, activity_category=excluded.activity_category,
                   task_description=excluded.task_description,
                   activity_classification=excluded.activity_classification,
                   confidence=excluded.confidence, visible_evidence=excluded.visible_evidence,
                   possible_task=excluded.possible_task, observations=excluded.observations,
                   recommendations=excluded.recommendations,
                   sensitive_content_detected=excluded.sensitive_content_detected,
                   raw_model=excluded.raw_model, model=excluded.model,
                   inference_ms=excluded.inference_ms, prompt_tokens=excluded.prompt_tokens,
                   eval_tokens=excluded.eval_tokens, low_confidence=excluded.low_confidence""",
            (
                screenshot_id,
                str(analysis.get("timestamp", "")),
                str(analysis.get("application", ""))[:160],
                str(analysis.get("website", ""))[:240],
                str(analysis.get("activity_category", "Idle or Uncertain"))[:80],
                str(analysis.get("task_description", ""))[:500],
                str(analysis.get("activity_classification", "uncertain")),
                confidence,
                _json(analysis.get("visible_evidence", [])),
                str(analysis.get("possible_task", ""))[:500],
                _json(analysis.get("observations", [])),
                _json(analysis.get("recommendations", [])),
                1 if analysis.get("sensitive_content_detected") else 0,
                raw_model[:20000],
                model,
                float(inference_ms),
                int(prompt_tokens),
                int(eval_tokens),
                1 if confidence < 0.55 else 0,
            ),
        )

    def _decode_analysis(self, row: sqlite3.Row) -> dict[str, Any]:
        data = dict(row)
        for key, default in (("visible_evidence", []), ("observations", []), ("recommendations", [])):
            data[key] = _loads(data.get(key), default)
        data["sensitive_content_detected"] = bool(data.get("sensitive_content_detected"))
        data["low_confidence"] = bool(data.get("low_confidence"))
        return data

    def get_analysis(self, screenshot_id: int) -> dict[str, Any] | None:
        row = self._execute(
            "SELECT * FROM screenshot_analyses WHERE screenshot_id = ?", (screenshot_id,)
        ).fetchone()
        return self._decode_analysis(row) if row else None

    def list_observations_for_day(self, day: date | str) -> list[dict[str, Any]]:
        """Analyzed captures plus duplicates that inherit their original's analysis.

        Duplicate rows carry no image and no analysis row of their own, but they
        are real periodic observations: reusing the original analysis keeps
        session coverage accurate without running inference twice.
        """
        start, end = day_bounds(day)
        rows = self._execute(
            """SELECT s.id AS screenshot_id, s.captured_at, s.active_app, s.process_name,
                      s.window_title, s.status AS capture_status, s.duplicate_of, s.inference_ms,
                      s.analyzed_at, a.id AS analysis_id,
                      a.timestamp AS a_timestamp, a.application AS a_application,
                      a.website AS a_website, a.activity_category AS a_activity_category,
                      a.task_description AS a_task_description,
                      a.activity_classification AS a_activity_classification,
                      a.confidence AS a_confidence, a.visible_evidence AS a_visible_evidence,
                      a.possible_task AS a_possible_task, a.observations AS a_observations,
                      a.recommendations AS a_recommendations,
                      a.sensitive_content_detected AS a_sensitive_content_detected,
                      a.model AS a_model, a.low_confidence AS a_low_confidence
               FROM screenshots s
               LEFT JOIN screenshot_analyses a
                      ON a.screenshot_id = CASE WHEN s.status = 'duplicate' THEN s.duplicate_of ELSE s.id END
               WHERE s.captured_at >= ? AND s.captured_at < ?
                 AND s.status IN ('analyzed','duplicate') AND a.id IS NOT NULL
               ORDER BY s.captured_at ASC, s.id ASC""",
            (to_iso(start), to_iso(end)),
        ).fetchall()
        observations: list[dict[str, Any]] = []
        for row in rows:
            raw = dict(row)
            obs = {
                "screenshot_id": raw["screenshot_id"],
                "captured_at": raw["captured_at"],
                "active_app": raw["active_app"],
                "process_name": raw["process_name"],
                "window_title": raw["window_title"],
                "capture_status": raw["capture_status"],
                "duplicate_of": raw["duplicate_of"],
                "inference_ms": raw["inference_ms"],
                "analyzed_at": raw["analyzed_at"],
                "analysis": {
                    "timestamp": raw["a_timestamp"] or "",
                    "application": raw["a_application"] or "",
                    "website": raw["a_website"] or "",
                    "activity_category": raw["a_activity_category"] or "Idle or Uncertain",
                    "task_description": raw["a_task_description"] or "",
                    "activity_classification": raw["a_activity_classification"] or "uncertain",
                    "confidence": float(raw["a_confidence"] or 0.0),
                    "visible_evidence": _loads(raw["a_visible_evidence"], []),
                    "possible_task": raw["a_possible_task"] or "",
                    "observations": _loads(raw["a_observations"], []),
                    "recommendations": _loads(raw["a_recommendations"], []),
                    "sensitive_content_detected": bool(raw["a_sensitive_content_detected"]),
                    "model": raw["a_model"] or "",
                    "low_confidence": bool(raw["a_low_confidence"]),
                },
            }
            observations.append(obs)
        return observations

    # ------------------------------------------------------------------ applications
    def touch_application(self, name: str, at: str) -> None:
        name = (name or "Unknown").strip()[:160] or "Unknown"
        self._execute(
            """INSERT INTO applications(name, first_seen, last_seen, capture_count)
               VALUES (?, ?, ?, 1)
               ON CONFLICT(name) DO UPDATE SET
                   first_seen = MIN(applications.first_seen, excluded.first_seen),
                   last_seen = MAX(applications.last_seen, excluded.last_seen),
                   capture_count = applications.capture_count + 1""",
            (name, at, at),
        )

    def note_application_analysis(self, name: str, category: str) -> None:
        name = (name or "Unknown").strip()[:160] or "Unknown"
        self._execute(
            """INSERT INTO applications(name, first_seen, last_seen, analyzed_count, last_category)
               VALUES (?, ?, ?, 1, ?)
               ON CONFLICT(name) DO UPDATE SET
                   analyzed_count = applications.analyzed_count + 1,
                   last_category = excluded.last_category""",
            (name, to_iso(now_local()), to_iso(now_local()), category[:80]),
        )

    def list_applications(self) -> list[dict[str, Any]]:
        rows = self._execute(
            "SELECT * FROM applications ORDER BY capture_count DESC, name ASC"
        ).fetchall()
        return [dict(row) for row in rows]

    # ------------------------------------------------------------------ activity sessions
    def replace_sessions(self, day: str, sessions: list[dict[str, Any]]) -> list[int]:
        stamp = to_iso(now_local())
        ids: list[int] = []
        with self.transaction() as conn:
            conn.execute(
                """UPDATE screenshots SET session_id = NULL
                   WHERE session_id IN (SELECT id FROM activity_sessions WHERE session_date = ?)""",
                (day,),
            )
            conn.execute("DELETE FROM activity_sessions WHERE session_date = ?", (day,))
            for session in sessions:
                cur = conn.execute(
                    """INSERT INTO activity_sessions(
                           session_date, start_time, end_time, primary_application, applications,
                           activity_category, task_description, classification, confidence,
                           screenshot_count, observed_seconds, segments, evidence, created_at, updated_at
                       ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        day,
                        session["start_time"],
                        session["end_time"],
                        session.get("primary_application", ""),
                        _json(session.get("applications", [])),
                        session.get("activity_category", "Idle or Uncertain"),
                        session.get("task_description", ""),
                        session.get("classification", "uncertain"),
                        float(session.get("confidence", 0.0)),
                        int(session.get("screenshot_count", 0)),
                        float(session.get("observed_seconds", 0.0)),
                        _json(session.get("segments", [])),
                        _json(session.get("evidence", [])),
                        stamp,
                        stamp,
                    ),
                )
                session_id = int(cur.lastrowid)
                ids.append(session_id)
                screenshot_ids = [int(i) for i in session.get("screenshot_ids", [])]
                if screenshot_ids:
                    placeholders = ",".join("?" for _ in screenshot_ids)
                    conn.execute(
                        f"UPDATE screenshots SET session_id = ? WHERE id IN ({placeholders})",
                        (session_id, *screenshot_ids),
                    )
        return ids

    def _decode_session(self, row: sqlite3.Row) -> dict[str, Any]:
        data = dict(row)
        data["applications"] = _loads(data.get("applications"), [])
        data["segments"] = _loads(data.get("segments"), [])
        data["evidence"] = _loads(data.get("evidence"), [])
        return data

    def list_sessions(self, day: date | str) -> list[dict[str, Any]]:
        day_str = day.isoformat() if isinstance(day, date) else str(day)[:10]
        rows = self._execute(
            "SELECT * FROM activity_sessions WHERE session_date = ? ORDER BY start_time ASC, id ASC",
            (day_str,),
        ).fetchall()
        return [self._decode_session(row) for row in rows]

    def get_current_session(self, day: date | str) -> dict[str, Any] | None:
        sessions = self.list_sessions(day)
        return sessions[-1] if sessions else None

    # ------------------------------------------------------------------ daily summaries & recommendations
    def save_daily_summary(self, summary: dict[str, Any]) -> int:
        self._execute(
            """INSERT INTO daily_summaries(
                   summary_date, generated_at, capture_count, analyzed_count, duplicate_count,
                   skipped_count, coverage_minutes, observed_minutes, unknown_minutes,
                   category_distribution, app_distribution, classification_distribution,
                   analysis_json, data_confidence, model_used
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(summary_date) DO UPDATE SET
                   generated_at=excluded.generated_at, capture_count=excluded.capture_count,
                   analyzed_count=excluded.analyzed_count, duplicate_count=excluded.duplicate_count,
                   skipped_count=excluded.skipped_count, coverage_minutes=excluded.coverage_minutes,
                   observed_minutes=excluded.observed_minutes, unknown_minutes=excluded.unknown_minutes,
                   category_distribution=excluded.category_distribution,
                   app_distribution=excluded.app_distribution,
                   classification_distribution=excluded.classification_distribution,
                   analysis_json=excluded.analysis_json, data_confidence=excluded.data_confidence,
                   model_used=excluded.model_used""",
            (
                summary["summary_date"],
                summary.get("generated_at", to_iso(now_local())),
                int(summary.get("capture_count", 0)),
                int(summary.get("analyzed_count", 0)),
                int(summary.get("duplicate_count", 0)),
                int(summary.get("skipped_count", 0)),
                float(summary.get("coverage_minutes", 0.0)),
                float(summary.get("observed_minutes", 0.0)),
                float(summary.get("unknown_minutes", 0.0)),
                _json(summary.get("category_distribution", {})),
                _json(summary.get("app_distribution", {})),
                _json(summary.get("classification_distribution", {})),
                _json(summary.get("analysis", {})),
                float(summary.get("data_confidence", 0.0)),
                summary.get("model_used", ""),
            ),
        )
        row = self._execute(
            "SELECT id FROM daily_summaries WHERE summary_date = ?", (summary["summary_date"],)
        ).fetchone()
        return int(row["id"])

    def get_daily_summary(self, day: date | str) -> dict[str, Any] | None:
        day_str = day.isoformat() if isinstance(day, date) else str(day)[:10]
        row = self._execute(
            "SELECT * FROM daily_summaries WHERE summary_date = ?", (day_str,)
        ).fetchone()
        if not row:
            return None
        data = dict(row)
        data["category_distribution"] = _loads(data["category_distribution"], {})
        data["app_distribution"] = _loads(data["app_distribution"], {})
        data["classification_distribution"] = _loads(data["classification_distribution"], {})
        data["analysis"] = _loads(data["analysis_json"], {})
        return data

    def list_summaries(self, limit: int = 60) -> list[dict[str, Any]]:
        rows = self._execute(
            """SELECT summary_date, generated_at, capture_count, analyzed_count, coverage_minutes,
                      observed_minutes, data_confidence, model_used, analysis_json
               FROM daily_summaries ORDER BY summary_date DESC LIMIT ?""",
            (limit,),
        ).fetchall()
        results = []
        for row in rows:
            item = dict(row)
            item["executive_summary"] = _loads(item.pop("analysis_json"), {}).get("executive_summary", "")
            results.append(item)
        return results

    def replace_recommendations(self, summary_date: str, recommendations: list[dict[str, Any]]) -> None:
        with self.transaction() as conn:
            conn.execute("DELETE FROM recommendations WHERE summary_date = ?", (summary_date,))
            for rec in recommendations:
                conn.execute(
                    """INSERT INTO recommendations(summary_date, category, text, rationale, evidence, confidence)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (
                        summary_date,
                        rec.get("category", "general"),
                        rec.get("text", ""),
                        rec.get("rationale", ""),
                        _json(rec.get("evidence", [])),
                        float(rec.get("confidence", 0.0)),
                    ),
                )

    def list_recommendations(self, day: date | str) -> list[dict[str, Any]]:
        day_str = day.isoformat() if isinstance(day, date) else str(day)[:10]
        rows = self._execute(
            "SELECT * FROM recommendations WHERE summary_date = ? ORDER BY id ASC", (day_str,)
        ).fetchall()
        results = []
        for row in rows:
            item = dict(row)
            item["evidence"] = _loads(item.get("evidence"), [])
            results.append(item)
        return results

    # ------------------------------------------------------------------ reports
    def save_report(
        self,
        report_date: str,
        summary_id: int | None,
        html_path: str,
        txt_path: str,
        generated_at: str,
        coverage_minutes: float,
        observed_minutes: float,
        analyzed_count: int,
    ) -> None:
        self._execute(
            """INSERT INTO reports(report_date, summary_id, html_path, txt_path, generated_at,
                                   coverage_minutes, observed_minutes, analyzed_count)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(report_date) DO UPDATE SET
                   summary_id=excluded.summary_id, html_path=excluded.html_path,
                   txt_path=excluded.txt_path, generated_at=excluded.generated_at,
                   coverage_minutes=excluded.coverage_minutes,
                   observed_minutes=excluded.observed_minutes,
                   analyzed_count=excluded.analyzed_count""",
            (report_date, summary_id, html_path, txt_path, generated_at,
             float(coverage_minutes), float(observed_minutes), int(analyzed_count)),
        )

    def list_reports(self, limit: int = 120) -> list[dict[str, Any]]:
        rows = self._execute(
            "SELECT * FROM reports ORDER BY report_date DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(row) for row in rows]

    def get_report(self, report_date: str) -> dict[str, Any] | None:
        row = self._execute(
            "SELECT * FROM reports WHERE report_date = ?", (report_date,)
        ).fetchone()
        return dict(row) if row else None

    # ------------------------------------------------------------------ email delivery records
    def get_email_report(self, report_date: str, recipient: str) -> dict[str, Any] | None:
        row = self._execute(
            """SELECT * FROM email_reports WHERE report_date = ? AND recipient = ?
               ORDER BY id DESC LIMIT 1""",
            (report_date, recipient),
        ).fetchone()
        return dict(row) if row else None

    def get_email_by_id(self, record_id: int) -> dict[str, Any] | None:
        row = self._execute("SELECT * FROM email_reports WHERE id = ?", (record_id,)).fetchone()
        return dict(row) if row else None

    def has_sent_email(self, report_date: str, recipient: str) -> bool:
        row = self._execute(
            "SELECT 1 FROM email_reports WHERE report_date = ? AND recipient = ? AND status = 'sent' LIMIT 1",
            (report_date, recipient),
        ).fetchone()
        return row is not None

    def create_or_reset_email_record(
        self,
        *,
        report_date: str,
        recipient: str,
        sender: str,
        subject: str,
        report_path: str,
        content_hash: str,
        approval_token: str,
    ) -> dict[str, Any]:
        if self.has_sent_email(report_date, recipient):
            raise DuplicateEmailError(
                f"The report for {report_date} was already sent to {recipient}."
            )
        stamp = to_iso(now_local())
        existing = self.get_email_report(report_date, recipient)
        with self.transaction() as conn:
            # Re-check inside the write transaction to close the race window.
            sent = conn.execute(
                """SELECT 1 FROM email_reports
                   WHERE report_date = ? AND recipient = ? AND status = 'sent' LIMIT 1""",
                (report_date, recipient),
            ).fetchone()
            if sent:
                raise DuplicateEmailError(
                    f"The report for {report_date} was already sent to {recipient}."
                )
            if existing and existing["status"] in {"approved", "sending"}:
                raise DuplicateEmailError(
                    "A send for this report and recipient is already approved or in progress. "
                    "Review the existing delivery record instead of creating another one."
                )
            if existing and existing["status"] in {"pending_approval", "failed", "cancelled"}:
                conn.execute(
                    """UPDATE email_reports
                       SET sender=?, subject=?, report_path=?, content_hash=?, status='pending_approval',
                           approval_token=?, approved_at=NULL, sent_at=NULL, last_error='', updated_at=?
                       WHERE id=?""",
                    (sender, subject, report_path, content_hash, approval_token, stamp, existing["id"]),
                )
                record_id = int(existing["id"])
            else:
                cur = conn.execute(
                    """INSERT INTO email_reports(
                           report_date, recipient, sender, subject, report_path, content_hash,
                           status, approval_token, created_at, updated_at
                       ) VALUES (?, ?, ?, ?, ?, ?, 'pending_approval', ?, ?, ?)""",
                    (report_date, recipient, sender, subject, report_path, content_hash,
                     approval_token, stamp, stamp),
                )
                record_id = int(cur.lastrowid)
        record = self.get_email_by_id(record_id)
        assert record is not None
        return record

    def update_email_record(self, record_id: int, **fields: Any) -> None:
        allowed = {
            "status", "attempts", "last_error", "message_id", "approval_token",
            "approved_at", "sent_at", "updated_at", "subject", "report_path", "content_hash",
        }
        invalid = set(fields) - allowed
        if invalid:
            raise ValueError(f"Cannot update email fields: {sorted(invalid)}")
        if not fields:
            return
        fields.setdefault("updated_at", to_iso(now_local()))
        assignments = ", ".join(f"{name} = ?" for name in fields)
        self._execute(
            f"UPDATE email_reports SET {assignments} WHERE id = ?",
            (*fields.values(), record_id),
        )

    def list_email_reports(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self._execute(
            "SELECT * FROM email_reports ORDER BY created_at DESC, id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(row) for row in rows]

    # ------------------------------------------------------------------ errors & metrics
    def add_error(
        self,
        component: str,
        error_type: str,
        message: str,
        *,
        severity: str = "error",
        context: dict[str, Any] | None = None,
        timestamp: str | None = None,
    ) -> int:
        safe_context = {}
        for key, value in (context or {}).items():
            if key.lower() in {"password", "token", "secret", "authorization", "screenshot", "task"}:
                safe_context[key] = "[REDACTED]"
            elif isinstance(value, (str, int, float, bool)) or value is None:
                safe_context[key] = redact_text(str(value))[:300] if isinstance(value, str) else value
        cur = self._execute(
            """INSERT INTO error_logs(timestamp, component, severity, error_type, message, context)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                timestamp or to_iso(now_local()),
                component[:80],
                severity,
                error_type[:120],
                redact_text(message)[:800],
                _json(safe_context),
            ),
        )
        return int(cur.lastrowid)

    def list_errors(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self._execute(
            "SELECT * FROM error_logs ORDER BY timestamp DESC, id DESC LIMIT ?", (limit,)
        ).fetchall()
        results = []
        for row in rows:
            item = dict(row)
            item["context"] = _loads(item.get("context"), {})
            results.append(item)
        return results

    def add_metric(
        self,
        metric: str,
        value: float,
        unit: str = "",
        *,
        context: dict[str, Any] | None = None,
        recorded_at: str | None = None,
    ) -> None:
        self._execute(
            """INSERT INTO performance_metrics(recorded_at, metric, value, unit, context)
               VALUES (?, ?, ?, ?, ?)""",
            (
                recorded_at or to_iso(now_local()),
                metric[:80],
                float(value),
                unit[:24],
                _json(context or {}),
            ),
        )

    def get_metrics(self, metric: str, limit: int = 500) -> list[dict[str, Any]]:
        rows = self._execute(
            """SELECT * FROM performance_metrics WHERE metric = ?
               ORDER BY recorded_at DESC, id DESC LIMIT ?""",
            (metric, limit),
        ).fetchall()
        results = []
        for row in rows:
            item = dict(row)
            item["context"] = _loads(item.get("context"), {})
            results.append(item)
        return results

    def metric_average(self, metric: str, since_iso: str | None = None) -> float | None:
        sql = "SELECT AVG(value) FROM performance_metrics WHERE metric = ?"
        params: list[Any] = [metric]
        if since_iso:
            sql += " AND recorded_at >= ?"
            params.append(since_iso)
        row = self._execute(sql, tuple(params)).fetchone()
        return float(row[0]) if row and row[0] is not None else None

    def table_names(self) -> list[str]:
        rows = self._execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
        return [str(row["name"]) for row in rows]
