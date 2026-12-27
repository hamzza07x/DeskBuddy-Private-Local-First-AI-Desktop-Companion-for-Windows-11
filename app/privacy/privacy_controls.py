"""User-facing monitoring state and immediate deletion controls."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Callable

from app.capture.windows import is_secure_desktop_active
from app.core.configuration import AppSettings, ConfigManager
from app.core.paths import RuntimePaths
from app.database.database import Database
from app.privacy.retention_manager import RetentionManager
from app.utils.time_utils import day_bounds, from_iso, in_time_window, now_local, parse_hhmm, to_iso

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class MonitoringState:
    app_running: bool
    monitoring_enabled: bool
    active: bool
    reason: str  # active | paused | onboarding | outside_schedule | secure_desktop
    label: str
    detail: str


@dataclass(slots=True)
class DeletionReport:
    rows_deleted: int = 0
    files_deleted: int = 0
    bytes_freed: int = 0
    failed: int = 0
    failed_ids: list[int] = field(default_factory=list)
    affected_days: list[str] = field(default_factory=list)


class PrivacyControls:
    def __init__(
        self,
        config_manager: ConfigManager,
        db: Database,
        paths: RuntimePaths,
        retention: RetentionManager | None = None,
    ):
        self.config_manager = config_manager
        self.db = db
        self.paths = paths
        self.retention = retention or RetentionManager(db, paths)
        self._settings: AppSettings = config_manager.load()

    def reload(self, settings: AppSettings | None = None) -> AppSettings:
        self._settings = settings or self.config_manager.load()
        return self._settings

    def monitoring_state(self, *, now: datetime | None = None, check_desktop: bool = False) -> MonitoringState:
        settings = self._settings
        now = now or now_local()
        if not settings.onboarding_complete:
            return MonitoringState(
                True, False, False, "onboarding",
                "Monitoring off", "Finish setup and choose whether DeskBuddy may observe your screen.",
            )
        if not settings.monitoring_enabled:
            return MonitoringState(
                True, False, False, "paused",
                "Monitoring paused", "Nothing is being captured or analyzed. Resume whenever you are ready.",
            )
        if not self.schedule_allows(settings, now):
            return MonitoringState(
                True, True, False, "outside_schedule",
                "Outside schedule", "Monitoring is enabled but outside your configured active hours.",
            )
        if check_desktop and is_secure_desktop_active():
            return MonitoringState(
                True, True, False, "secure_desktop",
                "Screen locked", "Capture is automatically skipped while Windows is locked or a secure prompt is open.",
            )
        return MonitoringState(
            True, True, True, "active",
            "Monitoring active", f"Capturing every {settings.capture.interval_seconds}s. Pause anytime.",
        )

    @staticmethod
    def schedule_allows(settings: AppSettings, now: datetime) -> bool:
        schedule = settings.schedule
        if not schedule.enabled:
            return True
        if now.weekday() not in schedule.days:
            return False
        return in_time_window(now.time(), parse_hhmm(schedule.start_time), parse_hhmm(schedule.end_time))

    def start_monitoring(self) -> AppSettings:
        self._settings.onboarding_complete = True
        self._settings.monitoring_enabled = True
        self._settings = self.config_manager.save(self._settings)
        logger.info("Monitoring enabled by user")
        return self._settings

    def resume_monitoring(self) -> AppSettings:
        return self.start_monitoring()

    def pause_monitoring(self) -> AppSettings:
        self._settings.monitoring_enabled = False
        self._settings = self.config_manager.save(self._settings)
        logger.info("Monitoring paused by user")
        return self._settings

    def delete_captures(
        self,
        day: date | str | None = None,
        *,
        rebuild_callback: Callable[[str], None] | None = None,
    ) -> DeletionReport:
        """Immediately delete raw screenshots and their records (optionally for one day)."""
        report = DeletionReport()
        if day is None:
            rows = self.db.conn.execute(
                "SELECT id, file_path, captured_at, file_size FROM screenshots ORDER BY id ASC"
            ).fetchall()
        else:
            start, end = day_bounds(day)
            rows = self.db.conn.execute(
                """SELECT id, file_path, captured_at, file_size FROM screenshots
                   WHERE captured_at >= ? AND captured_at < ? ORDER BY id ASC""",
                (to_iso(start), to_iso(end)),
            ).fetchall()
        delete_ids: list[int] = []
        days: set[str] = set()
        for row in rows:
            screenshot_id = int(row["id"])
            rel_path = row["file_path"]
            if rel_path:
                try:
                    path = self.paths.screenshot_path(rel_path)
                    size = path.stat().st_size if path.exists() else 0
                    if path.exists():
                        path.unlink()
                    if path.exists():
                        raise OSError("file still exists after delete")
                    report.files_deleted += int(size > 0)
                    report.bytes_freed += size
                except (OSError, ValueError):
                    logger.exception("Could not delete capture file id=%s", screenshot_id)
                    report.failed += 1
                    report.failed_ids.append(screenshot_id)
                    continue
            delete_ids.append(screenshot_id)
            days.add(str(row["captured_at"])[:10])
        self.db.delete_screenshot_rows(delete_ids)
        report.rows_deleted = len(delete_ids)
        self.retention.remove_empty_directories()
        report.affected_days = sorted(days)
        if rebuild_callback:
            for day_str in report.affected_days:
                try:
                    rebuild_callback(day_str)
                except Exception:
                    logger.exception("Could not rebuild sessions after deleting captures for %s", day_str)
        logger.info(
            "User deleted captures: rows=%s files=%s failed=%s days=%s",
            report.rows_deleted, report.files_deleted, report.failed, report.affected_days,
        )
        return report

    def purge_all_capture_files(self) -> int:
        """Remove every remaining image file immediately (used on explicit user request)."""
        report = self.retention.purge_all_remaining_files()
        return report.files_deleted if report.failed == 0 else -report.failed

    def data_summary(self) -> dict[str, object]:
        rows = self.db.conn.execute(
            """SELECT COUNT(*) AS total,
                      SUM(CASE WHEN file_path IS NOT NULL THEN 1 ELSE 0 END) AS with_file,
                      COALESCE(SUM(CASE WHEN file_path IS NOT NULL THEN file_size ELSE 0 END), 0) AS bytes
               FROM screenshots"""
        ).fetchone()
        return {
            "rows": int(rows["total"] or 0),
            "files": int(rows["with_file"] or 0),
            "bytes": int(rows["bytes"] or 0),
        }

    def last_capture_time(self) -> str | None:
        row = self.db.conn.execute(
            "SELECT MAX(captured_at) FROM screenshots WHERE status NOT IN ('skipped')"
        ).fetchone()
        return str(row[0]) if row and row[0] else None
