"""Screenshot capture engine.

Workflow: verify monitoring + schedule → inspect foreground app → apply privacy
exclusions → verify unlocked desktop → grab permitted monitor content → resize,
hash, deduplicate → store atomically on local disk → queue metadata in SQLite.
"""

from __future__ import annotations

import logging
import os
import shutil
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from PIL import Image

from app.capture.deduplication import DuplicateDetector
from app.capture.image_processing import (
    extension_for_format,
    is_blank_image,
    prepare_capture,
)
from app.capture.windows import (
    ActiveWindow,
    get_active_window_info,
    get_window_monitor_rect,
    is_secure_desktop_active,
    select_monitor,
)
from app.core.configuration import AppSettings
from app.core.paths import RuntimePaths
from app.database.database import Database
from app.database.models import ScreenshotInsert
from app.privacy.exclusion_manager import ExclusionManager
from app.privacy.privacy_controls import PrivacyControls
from app.utils.time_utils import now_local, to_iso

logger = logging.getLogger(__name__)

EventCallback = Callable[[str, dict[str, Any]], None]
SettingsProvider = Callable[[], AppSettings]


@dataclass(slots=True)
class CaptureOutcome:
    status: str
    screenshot_id: int | None = None
    reason: str = ""
    capture_ms: float = 0.0
    file_size: int = 0
    duplicate_of: int | None = None

    @property
    def captured(self) -> bool:
        return self.status in {"captured", "duplicate"}


def grab_desktop(active_window: ActiveWindow, settings: AppSettings) -> tuple[Image.Image, int]:
    """Grab desktop pixels with MSS. Must only be called after privacy checks."""
    import mss  # imported lazily so unit tests never need a display

    with mss.mss() as sct:
        monitors = sct.monitors
        if not monitors:
            raise RuntimeError("No monitors reported by MSS")
        if settings.capture.capture_scope == "all_monitors":
            target_index = 0
        else:
            requested = select_monitor(monitors, get_window_monitor_rect(active_window.hwnd))
            if requested <= 0 or requested >= len(monitors):
                requested = 1 if len(monitors) > 1 else 0
            target_index = requested
        shot = sct.grab(monitors[target_index])
        image = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        return image, int(target_index)


class ScreenshotEngine:
    def __init__(
        self,
        *,
        db: Database,
        paths: RuntimePaths,
        privacy: PrivacyControls,
        settings_provider: SettingsProvider,
        event_callback: EventCallback | None = None,
        active_window_provider: Callable[[], ActiveWindow] = get_active_window_info,
        lock_checker: Callable[[], bool] = is_secure_desktop_active,
        grabber: Callable[[ActiveWindow, AppSettings], tuple[Image.Image, int]] = grab_desktop,
        now_provider: Callable[[], datetime] = now_local,
        own_pid: int | None = None,
    ):
        self.db = db
        self.paths = paths
        self.privacy = privacy
        self._settings_provider = settings_provider
        self._event = event_callback
        self._active_window = active_window_provider
        self._lock_checker = lock_checker
        self._grabber = grabber
        self._now = now_provider
        self._own_pid = os.getpid() if own_pid is None else int(own_pid)
        self._last_lock_note = 0.0

    def _emit(self, name: str, payload: dict[str, Any]) -> None:
        if self._event:
            try:
                self._event(name, payload)
            except Exception:
                logger.debug("Capture event callback failed", exc_info=True)

    def _skip(self, status: str, reason: str, app: str = "") -> CaptureOutcome:
        self._emit("capture", {"status": status, "reason": reason, "app": app})
        return CaptureOutcome(status=status, reason=reason)

    def capture_once(self, *, now: datetime | None = None) -> CaptureOutcome:
        started = time.perf_counter()
        settings = self._settings_provider()
        current = (now or self._now()).replace(microsecond=0)

        # 1. Explicit consent + monitoring enabled + active schedule.
        if not settings.onboarding_complete:
            return self._skip("skipped_setup", "Monitoring has not been enabled yet")
        if not settings.monitoring_enabled:
            return self._skip("skipped_paused", "Monitoring is paused")
        if not PrivacyControls.schedule_allows(settings, current):
            return self._skip("skipped_schedule", "Outside configured monitoring schedule")

        # 2. Identify foreground app (metadata only) and apply exclusions before grabbing.
        try:
            active = self._active_window()
        except Exception as exc:
            logger.warning("Active window lookup failed: %s", exc.__class__.__name__)
            self.db.add_error("capture", "ActiveWindowError", "Could not identify the foreground application")
            return self._skip("skipped_error", "Could not identify the foreground application")

        exclusions = ExclusionManager(settings.privacy)
        decision = exclusions.check(
            active.app_name, active.process_name, active.title,
            foreground_pid=active.pid, own_pid=self._own_pid,
        )
        if decision.excluded:
            # No pixels are grabbed and no screenshot row is created.
            self._emit("capture_skipped_private", {"reason": decision.reason})
            return self._skip("skipped_excluded", decision.reason, active.app_name)

        # 3. Never capture the lock screen, sign-in screen, UAC or another secure desktop.
        try:
            locked = bool(self._lock_checker())
        except Exception:
            locked = True  # fail closed
        if locked:
            now_ts = time.monotonic()
            if now_ts - self._last_lock_note > 300:
                self._last_lock_note = now_ts
                logger.info("Capture skipped: Windows desktop is locked or secure")
            return self._skip("skipped_locked", "Screen is locked or a secure desktop is active", active.app_name)

        # 4. Disk headroom.
        try:
            free_bytes = shutil.disk_usage(self.paths.screenshots_dir).free
        except OSError:
            free_bytes = 0
        if free_bytes < settings.capture.min_free_disk_mb * 1024 * 1024:
            message = f"Low disk space: less than {settings.capture.min_free_disk_mb} MB free for screenshots"
            logger.warning(message)
            self.db.add_error("capture", "DiskSpaceLow", message, severity="warning")
            return self._skip("skipped_disk", message, active.app_name)

        # 5. Grab + compress in memory.
        try:
            grab_started = time.perf_counter()
            image, monitor_index = self._grabber(active, settings)
            grab_ms = (time.perf_counter() - grab_started) * 1000.0
            if image is None or image.size[0] < 2 or image.size[1] < 2:
                return self._skip("skipped_blank", "Captured frame was empty", active.app_name)
            if is_blank_image(image):
                return self._skip("skipped_blank", "Captured frame was blank or black", active.app_name)
            processed = prepare_capture(
                image,
                max_dimension=settings.capture.max_dimension,
                image_format=settings.capture.image_format,
                jpeg_quality=settings.capture.jpeg_quality,
            )
        except Exception as exc:
            logger.exception("Screenshot capture failed")
            self.db.add_error("capture", exc.__class__.__name__, "Screenshot capture failed")
            return self._skip("skipped_error", "Screenshot capture failed", active.app_name)

        stamp = to_iso(current)
        capture_ms = (time.perf_counter() - started) * 1000.0

        # 6. Perceptual-hash deduplication against recent originals.
        try:
            if settings.capture.dedupe_enabled:
                since = to_iso(current - timedelta(minutes=settings.capture.dedupe_window_minutes))
                recent = self.db.recent_phashes(since)
                detector = DuplicateDetector(settings.capture.dedupe_hamming_threshold)
                match = detector.find(processed.phash, recent)
                if match is not None:
                    record = ScreenshotInsert(
                        captured_at=stamp,
                        file_path=None,
                        file_size=0,
                        width=processed.width,
                        height=processed.height,
                        image_format=processed.image_format,
                        phash=None,
                        active_app=active.app_name,
                        process_name=active.process_name,
                        window_title=active.title[:500],
                        monitor_index=monitor_index,
                        capture_duration_ms=capture_ms,
                        duplicate_of=match.original_id,
                        status="duplicate",
                        status_reason=f"Near-identical to screenshot #{match.original_id} (hash distance {match.distance})",
                    )
                    duplicate_id = self.db.insert_screenshot(record)
                    self.db.touch_application(active.app_name, stamp)
                    self.db.add_metric(
                        "capture_duration_ms", capture_ms, "ms",
                        context={"status": "duplicate", "grab_ms": round(grab_ms, 1)},
                    )
                    self.db.add_metric("duplicate_skipped", 1, "count")
                    logger.info(
                        "Duplicate frame skipped (id=%s references #%s, distance=%s)",
                        duplicate_id, match.original_id, match.distance,
                    )
                    self._emit("capture", {
                        "status": "duplicate", "screenshot_id": duplicate_id,
                        "app": active.app_name, "reason": "Near-identical to recent screenshot",
                    })
                    return CaptureOutcome(
                        status="duplicate", screenshot_id=duplicate_id,
                        reason="Near-identical to recent screenshot",
                        capture_ms=capture_ms, duplicate_of=match.original_id,
                    )

            # 7. Atomic local write: data/screenshots/YYYY/MM/DD/screenshot_HHMMSS.jpg
            day_dir = (
                self.paths.screenshots_dir
                / f"{current:%Y}" / f"{current:%m}" / f"{current:%d}"
            )
            day_dir.mkdir(parents=True, exist_ok=True)
            extension = extension_for_format(settings.capture.image_format)
            base_name = f"screenshot_{current:%H%M%S}"
            final_path = day_dir / f"{base_name}.{extension}"
            counter = 2
            while final_path.exists():
                final_path = day_dir / f"{base_name}_{counter}.{extension}"
                counter += 1
            temp_path = final_path.with_name(final_path.name + ".tmp")
            with open(temp_path, "wb") as handle:
                handle.write(processed.data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, final_path)
            relative = self.paths.relative_screenshot_path(final_path)

            try:
                record = ScreenshotInsert(
                    captured_at=stamp,
                    file_path=relative,
                    file_size=processed.file_size,
                    width=processed.width,
                    height=processed.height,
                    image_format=processed.image_format,
                    phash=processed.phash,
                    active_app=active.app_name,
                    process_name=active.process_name,
                    window_title=active.title[:500],
                    monitor_index=monitor_index,
                    capture_duration_ms=capture_ms,
                    status="pending",
                    queued_at=stamp,
                )
                screenshot_id = self.db.insert_screenshot(record)
            except Exception:
                # Do not leave orphaned image files when metadata persistence fails.
                try:
                    final_path.unlink(missing_ok=True)
                except OSError:
                    logger.exception("Could not clean up screenshot after DB failure")
                raise
        except Exception as exc:
            logger.exception("Could not store screenshot")
            self.db.add_error("capture", exc.__class__.__name__, "Could not store captured screenshot")
            return self._skip("skipped_error", "Could not store captured screenshot", active.app_name)

        self.db.touch_application(active.app_name, stamp)
        self.db.add_metric(
            "capture_duration_ms", capture_ms, "ms",
            context={"status": "captured", "grab_ms": round(grab_ms, 1), "image_ms": round(capture_ms - grab_ms, 1)},
        )
        self.db.add_metric("screenshots_captured", 1, "count")
        logger.info(
            "Captured screenshot #%s app=%s size=%sx%s bytes=%s in %.0f ms",
            screenshot_id, active.app_name, processed.width, processed.height,
            processed.file_size, capture_ms,
        )
        self._emit("capture", {
            "status": "captured", "screenshot_id": screenshot_id,
            "app": active.app_name, "file_size": processed.file_size,
        })
        return CaptureOutcome(
            status="captured", screenshot_id=screenshot_id,
            capture_ms=capture_ms, file_size=processed.file_size,
        )


def capture_originals_today(paths: RuntimePaths, day: datetime) -> list[Path]:
    """Helper listing stored originals for a local day (diagnostics only)."""
    directory = paths.screenshots_dir / f"{day:%Y}" / f"{day:%m}" / f"{day:%d}"
    if not directory.exists():
        return []
    return sorted(p for p in directory.iterdir() if p.suffix.lower() in {".jpg", ".jpeg", ".webp"})
