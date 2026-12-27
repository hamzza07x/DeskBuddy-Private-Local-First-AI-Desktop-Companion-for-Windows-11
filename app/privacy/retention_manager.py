"""Verifiable screenshot retention and file purging."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from app.core.paths import RuntimePaths
from app.database.database import Database
from app.utils.time_utils import now_local, to_iso

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class RetentionReport:
    files_deleted: int = 0
    bytes_freed: int = 0
    rows_updated: int = 0
    already_missing: int = 0
    failed: int = 0
    verified: bool = True
    failed_ids: list[int] = field(default_factory=list)
    deleted_ids: list[int] = field(default_factory=list)


class RetentionManager:
    def __init__(self, db: Database, paths: RuntimePaths):
        self.db = db
        self.paths = paths

    def purge_screenshot_file(
        self,
        screenshot_id: int,
        *,
        reason: str = "expired",
        expire_if_unanalyzed: bool = True,
    ) -> tuple[bool, int, bool]:
        """Delete one screenshot file and verify removal.

        Returns ``(deleted, bytes_freed, was_already_missing)``. The metadata
        row is retained for analyzed captures so historical reports/sessions
        remain intact; unanalyzed captures are marked ``expired``.
        """
        row = self.db.get_screenshot(screenshot_id)
        if not row or not row.get("file_path"):
            return True, 0, False
        try:
            path = self.paths.screenshot_path(row["file_path"])
        except ValueError:
            logger.error("Refusing to purge a file outside the screenshot directory (id=%s)", screenshot_id)
            return False, 0, False
        size = int(row.get("file_size") or 0)
        was_missing = not path.exists()
        deleted = False
        if not was_missing:
            try:
                size_on_disk = path.stat().st_size
                path.unlink()
                deleted = True
                size = size_on_disk
            except OSError:
                logger.exception("Could not delete screenshot file id=%s", screenshot_id)
                return False, 0, False
        if path.exists():
            logger.error("Screenshot file still exists after deletion (id=%s)", screenshot_id)
            return False, 0, False
        stamp = to_iso(now_local())
        updates: dict[str, object] = {
            "file_path": None,
            "file_size": 0,
            "file_deleted": 1,
            "file_deleted_at": stamp,
        }
        if expire_if_unanalyzed and row["status"] in {"pending", "analyzing", "failed", "expired"}:
            updates["status"] = "expired"
            updates["status_reason"] = "Screenshot expired before analysis completed"
        try:
            self.db.update_screenshot(screenshot_id, **updates)
        except Exception:
            logger.exception("File removed but DB metadata update failed (id=%s)", screenshot_id)
            return False, size if deleted else 0, was_missing
        return True, size if deleted else 0, was_missing

    def cleanup_expired(self, retention_days: int, *, now: datetime | None = None) -> RetentionReport:
        report = RetentionReport()
        now = now or now_local()
        cutoff = to_iso(now - timedelta(days=max(1, int(retention_days))))
        rows = self.db.conn.execute(
            """SELECT id, captured_at, file_path, file_size FROM screenshots
               WHERE file_path IS NOT NULL AND captured_at < ?
               ORDER BY captured_at ASC""",
            (cutoff,),
        ).fetchall()
        for row in rows:
            ok, freed, was_missing = self.purge_screenshot_file(int(row["id"]), reason="expired")
            if not ok:
                report.failed += 1
                report.failed_ids.append(int(row["id"]))
                continue
            report.deleted_ids.append(int(row["id"]))
            report.rows_updated += 1
            if was_missing:
                report.already_missing += 1
            if freed:
                report.files_deleted += 1
                report.bytes_freed += freed
        self.remove_empty_directories()
        remaining = self.db.conn.execute(
            """SELECT COUNT(*) FROM screenshots
               WHERE file_path IS NOT NULL AND captured_at < ?""",
            (cutoff,),
        ).fetchone()[0]
        report.verified = int(remaining) == 0
        if report.files_deleted or report.failed:
            logger.info(
                "Retention sweep: deleted=%s failed=%s bytes=%s verified=%s",
                report.files_deleted, report.failed, report.bytes_freed, report.verified,
            )
        return report

    def remove_empty_directories(self) -> None:
        root = self.paths.screenshots_dir
        if not root.exists():
            return
        for directory in sorted((p for p in root.rglob("*") if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
            try:
                directory.rmdir()  # only removes empty directories
            except OSError:
                pass

    def remaining_screenshot_rows(self) -> int:
        return int(
            self.db.conn.execute("SELECT COUNT(*) FROM screenshots WHERE file_path IS NOT NULL").fetchone()[0]
        )

    def purge_all_remaining_files(self) -> RetentionReport:
        report = RetentionReport()
        rows = self.db.conn.execute(
            "SELECT id FROM screenshots WHERE file_path IS NOT NULL ORDER BY id ASC"
        ).fetchall()
        for row in rows:
            ok, freed, was_missing = self.purge_screenshot_file(int(row["id"]), reason="expired")
            if ok:
                report.deleted_ids.append(int(row["id"]))
                report.rows_updated += 1
                report.already_missing += int(was_missing)
                if freed:
                    report.files_deleted += 1
                    report.bytes_freed += freed
            else:
                report.failed += 1
                report.failed_ids.append(int(row["id"]))
        self.remove_empty_directories()
        report.verified = self.remaining_screenshot_rows() == 0
        return report
