"""Application service container and orchestration (UI-independent core)."""

from __future__ import annotations

import logging
import threading
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from app.activity.activity_aggregator import ActivityAggregator
from app.ai.model_manager import ModelManager, ModelStatus
from app.ai.resource_monitor import ResourceMonitor
from app.ai.screenshot_analyzer import ScreenshotAnalyzer
from app.capture.capture_scheduler import CaptureScheduler
from app.capture.screenshot_engine import CaptureOutcome, ScreenshotEngine
from app.core.configuration import AppSettings, ConfigManager
from app.core.credentials import create_credential_store
from app.core.event_bus import EventBus
from app.core.paths import RuntimePaths
from app.core.startup_manager import StartupError, StartupManager
from app.database.database import Database
from app.email.email_service import EmailService
from app.privacy.privacy_controls import DeletionReport, MonitoringState, PrivacyControls
from app.privacy.retention_manager import RetentionManager, RetentionReport
from app.reports.daily_analyzer import DailyAnalyzer
from app.reports.report_generator import ReportGenerationError, ReportGenerator
from app.utils.time_utils import combine_local, format_duration, now_local, parse_hhmm, to_iso

logger = logging.getLogger(__name__)


class ApplicationError(RuntimeError):
    pass


class DeskBuddyApplication:
    """Wires capture, local AI, activity analytics, reports, email and settings."""

    def __init__(
        self,
        paths: RuntimePaths,
        *,
        startup_manager: StartupManager | None = None,
        start_services: bool = True,
        model_manager: ModelManager | None = None,
        credentials: Any | None = None,
    ):
        self.paths = paths
        self.paths.ensure()
        self.config_manager = ConfigManager(paths.config_path)
        had_config = self.config_manager.path.exists()
        self.settings: AppSettings = self.config_manager.load()
        if not had_config:
            # Persist defaults on the first run so the effective settings
            # (including monitoring_enabled=false) are explicit and inspectable.
            self.settings = self.config_manager.save(self.settings)
        self.db = Database(paths.db_path)
        self.events = EventBus()
        self._settings_lock = threading.RLock()
        self._report_lock = threading.Lock()
        self._shutdown = False
        self.startup_manager = startup_manager or StartupManager()
        self.credentials = credentials or create_credential_store()

        self.db.mirror_settings(self.settings.model_dump(mode="json"))
        self.retention = RetentionManager(self.db, self.paths)
        self.privacy = PrivacyControls(self.config_manager, self.db, self.paths, self.retention)
        self.resource_monitor = ResourceMonitor()
        self.aggregator = ActivityAggregator(self.db)
        self.daily_analyzer = DailyAnalyzer(self.db, self.current_settings, self.aggregator)
        self.report_generator = ReportGenerator(
            self.db, self.paths, self.current_settings, self.daily_analyzer
        )
        self.model_manager = model_manager or ModelManager(
            base_url=self.settings.ai.ollama_base_url, db=self.db
        )
        self.email_service = EmailService(
            db=self.db,
            paths=self.paths,
            credentials=self.credentials,
            settings_provider=self.current_settings,
            config_manager=self.config_manager,
        )
        self.screenshot_analyzer = ScreenshotAnalyzer(
            db=self.db,
            paths=self.paths,
            privacy=self.privacy,
            settings_provider=self.current_settings,
            model_manager=self.model_manager,
            retention=self.retention,
            resource_monitor=self.resource_monitor,
            event_callback=self._on_worker_event,
            on_sessions_changed=self._on_sessions_changed,
        )
        self.capture_engine = ScreenshotEngine(
            db=self.db,
            paths=self.paths,
            privacy=self.privacy,
            settings_provider=self.current_settings,
            event_callback=self._on_capture_event,
        )
        self.scheduler = CaptureScheduler(
            capture_job=self._capture_job,
            interval_seconds=self.settings.capture.interval_seconds,
            maintenance_job=self.run_maintenance,
            report_tick_job=self._report_tick,
            resource_tick_job=self._resource_tick,
        )
        self._last_model_status: ModelStatus | None = None
        self.last_capture_at: str | None = None
        self.last_analysis: dict[str, Any] | None = None

        # Event subscriptions for app-level state.
        self.events.subscribe("capture", self._remember_capture)
        self.events.subscribe("analysis_complete", self._remember_analysis)
        self.events.subscribe("analysis_sensitive", self._remember_sensitive)
        if start_services:
            self.start_services()

    # ------------------------------------------------------------------ lifecycle
    def start_services(self) -> None:
        self.screenshot_analyzer.start()
        self.scheduler.start()
        # Refresh any persisted startup preference quietly without prompting.
        try:
            if self.settings.startup_enabled:
                self.startup_manager.sync(True)
            elif self.startup_manager.is_enabled():
                # The installer's optional autostart task may have registered this
                # executable before the app preference was saved. Reconcile the two.
                self.settings = self.config_manager.save(
                    self.settings.model_copy(update={"startup_enabled": True})
                )
                self.db.mirror_settings(self.settings.model_dump(mode="json"))
                logger.info("Detected installer-created startup entry; saved startup_enabled=true")
        except StartupError:
            logger.warning("Could not sync startup registration at launch", exc_info=True)
        logger.info("DeskBuddy services started (data root: %s)", self.paths.root)

    def shutdown(self) -> None:
        if self._shutdown:
            return
        self._shutdown = True
        logger.info("Shutting down DeskBuddy services")
        try:
            self.scheduler.shutdown()
        except Exception:
            logger.exception("Scheduler shutdown error")
        try:
            self.screenshot_analyzer.stop(timeout=3.0)
        except Exception:
            logger.exception("Analyzer shutdown error")
        try:
            stop_model_server = getattr(self.model_manager, "shutdown", None)
            if callable(stop_model_server):
                stop_model_server()
        except Exception:
            logger.exception("Local Ollama shutdown error")
        try:
            self.db.close_thread_connection()
        except Exception:
            pass
        logger.info("DeskBuddy services stopped")

    def current_settings(self) -> AppSettings:
        return self.settings

    def _emit(self, topic: str, payload: dict[str, Any] | None = None) -> None:
        self.events.publish(topic, payload or {})

    # ------------------------------------------------------------------ event handlers
    def _remember_capture(self, payload: dict[str, Any]) -> None:
        self.last_capture_at = to_iso(now_local())

    def _remember_analysis(self, payload: dict[str, Any]) -> None:
        self.last_analysis = dict(payload)

    def _remember_sensitive(self, payload: dict[str, Any]) -> None:
        self.last_analysis = {
            "application": "Sensitive content withheld",
            "activity_category": "Idle or Uncertain",
            "activity_classification": "uncertain",
            "confidence": 0.0,
            "task_description": "Sensitive content detected — raw screenshot purged and details withheld.",
            "screenshot_id": payload.get("screenshot_id"),
            "inference_ms": 0.0,
            "model": self.settings.ai.effective_model(),
            "sensitive": True,
        }

    def _on_worker_event(self, topic: str, payload: dict[str, Any]) -> None:
        if topic in {"analysis_deferred", "model_status", "analysis_failed"} and "model_status" in topic:
            # Keep last ModelStatus-ish dict for quick UI reads.
            pass
        self._emit(topic, payload)

    def _on_sessions_changed(self, day_str: str) -> None:
        """Rebuild sessions/summary immediately after an analysis completes."""
        try:
            self.daily_analyzer.refresh_if_changed(day_str)
        except Exception:
            logger.exception("Could not refresh day summary after analysis for %s", day_str)
        self._emit("day_updated", {"date": day_str})

    def _on_capture_event(self, topic: str, payload: dict[str, Any]) -> None:
        self._emit(topic, payload)
        if topic == "capture" and payload.get("status") == "captured":
            screenshot_id = payload.get("screenshot_id")
            if screenshot_id is not None:
                accepted = self.screenshot_analyzer.submit(int(screenshot_id), self.settings)
                if not accepted:
                    logger.info("AI queue is full; screenshot #%s will be picked up from the pending backlog", screenshot_id)

    # ------------------------------------------------------------------ scheduled jobs
    def _capture_job(self) -> None:
        settings = self.settings
        if not (settings.onboarding_complete and settings.monitoring_enabled):
            return
        self.capture_engine.capture_once()

    def _resource_tick(self) -> None:
        if self._shutdown:
            return
        try:
            snapshot = self.resource_monitor.log_resources(
                self.db, self.paths, low_resource=self.settings.ai.low_resource_mode
            )
            self._emit("resources", snapshot.to_dict())
        except Exception:
            logger.exception("Resource sampling failed")

    def _maintenance_job(self) -> None:
        settings = self.settings
        try:
            report = self.retention.cleanup_expired(settings.capture.retention_days)
            if report.deleted_ids or report.failed:
                self._emit("retention", {
                    "files_deleted": report.files_deleted, "bytes_freed": report.bytes_freed,
                    "failed": report.failed, "verified": report.verified,
                })
        except Exception:
            logger.exception("Retention cleanup failed")
        try:
            self.db.recover_interrupted_analyses()
        except Exception:
            logger.exception("Interrupted-job recovery failed")
        try:
            ResourceMonitor.prune_metrics(self.db, keep_days=14)
        except Exception:
            logger.exception("Metric pruning failed")

    def run_maintenance(self) -> None:
        self._maintenance_job()

    def _report_tick(self) -> None:
        if self._shutdown:
            return
        settings = self.settings
        if not settings.onboarding_complete:
            return
        now = now_local()
        today = now.date()
        try:
            report_time = parse_hhmm(settings.report.daily_report_time)
        except ValueError:
            report_time = parse_hhmm("22:00")
        yesterday = today - timedelta(days=1)
        candidate: date
        if now.time() >= report_time:
            candidate = today
        else:
            candidate = yesterday
        candidate_str = candidate.isoformat()
        if not settings.report.auto_generate:
            return
        if settings.last_auto_report_date == candidate_str:
            return
        if str(settings.last_auto_report_date or "") >= candidate_str:
            return
        counts = self.db.day_counts(candidate_str)
        if candidate != today and counts.get("total", 0) == 0:
            # Nothing happened yesterday; mark it processed without writing an empty report.
            self._set_last_auto_report(candidate_str)
            return
        if not self._report_lock.acquire(blocking=False):
            return
        try:
            # Re-check inside the lock.
            if self.settings.last_auto_report_date == candidate_str:
                return
            result = self.generate_report(candidate_str, auto=True, _lock_held=True)
            self._set_last_auto_report(candidate_str)
            # Auto-email only if the user explicitly approved automatic sending.
            if self.email_service.auto_send_eligible(self.settings)[0]:
                email_result = self.email_service.maybe_auto_send(candidate_str, self.settings)
                self._emit("email_status", {"report_date": candidate_str, "auto": True, **email_result})
        except Exception as exc:
            logger.exception("Automatic report tick failed for %s", candidate_str)
            self.db.add_error("reports", exc.__class__.__name__, "Automatic daily report generation failed")
            self._emit("report_failed", {"report_date": candidate_str, "error": str(exc)[:300]})
        finally:
            self._report_lock.release()

    def _set_last_auto_report(self, day_str: str) -> None:
        with self._settings_lock:
            self.settings.last_auto_report_date = day_str
            try:
                self.settings = self.config_manager.save(self.settings)
            except Exception:
                logger.exception("Could not persist last_auto_report_date")

    # ------------------------------------------------------------------ user actions
    def save_settings(self, new_settings: AppSettings) -> AppSettings:
        """Validate, apply side effects (startup/interval) and persist settings."""
        if not isinstance(new_settings, AppSettings):
            new_settings = AppSettings.model_validate(new_settings)
        validated = AppSettings.model_validate(new_settings.model_dump(mode="json"))
        old = self.settings
        # Preserve runtime-managed fields unless explicitly changed by trusted code.
        if validated.last_auto_report_date == "" and old.last_auto_report_date and validated.last_auto_report_date != old.last_auto_report_date:
            validated.last_auto_report_date = old.last_auto_report_date
        if validated.startup_enabled != old.startup_enabled:
            try:
                self.startup_manager.sync(validated.startup_enabled)
            except StartupError as exc:
                raise ApplicationError(str(exc)) from exc
        elif validated.startup_enabled:
            try:
                self.startup_manager.sync(True)
            except StartupError as exc:
                raise ApplicationError(str(exc)) from exc
        with self._settings_lock:
            self.settings = self.config_manager.save(validated)
            self.privacy.reload(self.settings)
            self.db.mirror_settings(self.settings.model_dump(mode="json"))
            self.model_manager.client_for(self.settings)
            if self.scheduler.running and self.scheduler._interval != self.settings.capture.interval_seconds:
                self.scheduler.reschedule_capture(self.settings.capture.interval_seconds)
        self.screenshot_analyzer._wake.set()
        self._emit("settings_changed", {})
        logger.info("Settings saved")
        return self.settings

    def monitoring_state(self, *, check_desktop: bool = False) -> MonitoringState:
        return self.privacy.monitoring_state(check_desktop=check_desktop)

    def pause_monitoring(self) -> AppSettings:
        with self._settings_lock:
            self.settings.monitoring_enabled = False
            self.settings = self.config_manager.save(self.settings)
            self.privacy.reload(self.settings)
        self._emit("monitoring_changed", {"enabled": False})
        logger.info("Monitoring paused by user")
        return self.settings

    def resume_monitoring(self) -> AppSettings:
        with self._settings_lock:
            self.settings.onboarding_complete = True
            self.settings.monitoring_enabled = True
            self.settings = self.config_manager.save(self.settings)
            self.privacy.reload(self.settings)
        self._emit("monitoring_changed", {"enabled": True})
        self.screenshot_analyzer._wake.set()
        try:
            self.scheduler.trigger_capture_now()
        except Exception:
            logger.debug("Could not trigger immediate capture", exc_info=True)
        logger.info("Monitoring resumed by user")
        return self.settings

    def complete_onboarding(self, *, enable_monitoring: bool) -> AppSettings:
        with self._settings_lock:
            self.settings.onboarding_complete = True
            self.settings.monitoring_enabled = bool(enable_monitoring)
            self.settings = self.config_manager.save(self.settings)
            self.privacy.reload(self.settings)
        self._emit("monitoring_changed", {"enabled": bool(enable_monitoring), "onboarding": True})
        if enable_monitoring:
            try:
                self.scheduler.trigger_capture_now()
            except Exception:
                pass
        return self.settings

    def generate_report(self, day: date | str | datetime | None = None, *, auto: bool = False, _lock_held: bool = False) -> dict[str, Any]:
        if not _lock_held:
            with self._report_lock:
                result = self.report_generator.generate(day)
                self._emit("report_generated", {
                    "report_date": result["report_date"], "html_path": result["html_path"],
                    "txt_path": result["txt_path"], "auto": auto,
                })
                return result
        result = self.report_generator.generate(day)
        self._emit("report_generated", {
            "report_date": result["report_date"], "html_path": result["html_path"],
            "txt_path": result["txt_path"], "auto": auto,
        })
        return result

    def delete_captures(self, day: date | str | None = None) -> DeletionReport:
        """Immediately delete raw captures and rebuild affected days' summaries."""
        def _rebuild(day_str: str) -> None:
            self.daily_analyzer.analyze_day(day_str, persist=True)
            self._emit("day_updated", {"date": day_str})
        report = self.privacy.delete_captures(day, rebuild_callback=_rebuild)
        self._emit("captures_deleted", {
            "rows_deleted": report.rows_deleted, "files_deleted": report.files_deleted,
            "failed": report.failed, "days": report.affected_days,
        })
        return report

    def purge_all_files(self) -> RetentionReport:
        report = self.retention.purge_all_remaining_files()
        self._emit("retention", {"files_deleted": report.files_deleted, "verified": report.verified})
        return report

    def check_retention(self) -> RetentionReport:
        return self.retention.cleanup_expired(self.settings.capture.retention_days)

    def dashboard_snapshot(self, day: date | str | None = None) -> dict[str, Any]:
        """Cheap read for Overview (does not regenerate reports)."""
        day_str = day.isoformat() if isinstance(day, date) else (str(day)[:10] if day else now_local().date().isoformat())
        summary = self.db.get_daily_summary(day_str)
        report = self.db.get_report(day_str)
        sessions = self.db.list_sessions(day_str)
        counts = self.db.day_counts(day_str)
        today = now_local().date().isoformat()
        metrics = {
            "avg_inference_ms": self.db.metric_average("inference_duration_ms"),
            "avg_capture_ms": self.db.metric_average("capture_duration_ms"),
            "analyses_completed": len(self.db.get_metrics("analyses_completed", limit=2000)),
            "latest_resources": (self.db.get_metrics("cpu_percent", limit=1) or [None])[0],
        }
        return {
            "date": day_str,
            "is_today": day_str == today,
            "summary": summary,
            "report": report,
            "sessions": sessions,
            "counts": counts,
            "monitoring": self.monitoring_state(),
            "last_capture": self.privacy.last_capture_time(),
            "data_summary": self.privacy.data_summary(),
            "metrics": metrics,
            "model_status": self.model_manager.cached_status().to_dict() if self.model_manager.cached_status() else None,
            "settings": self.settings,
        }

    def next_capture_at(self) -> datetime | None:
        return self.scheduler.next_capture_time()

    def save_mascot_position(self, x: int, y: int) -> None:
        """Quietly persist the mascot's drag position (no events, no startup sync)."""
        with self._settings_lock:
            self.settings.mascot.x = int(x)
            self.settings.mascot.y = int(y)
            try:
                self.settings = self.config_manager.save(self.settings)
            except Exception:
                logger.exception("Could not persist mascot position")

    def retention_summary(self) -> dict[str, Any]:
        return {
            "retention_days": self.settings.capture.retention_days,
            "remaining_rows": self.retention.remaining_screenshot_rows(),
            "data": self.privacy.data_summary(),
            "cutoff_iso": to_iso(now_local() - timedelta(days=self.settings.capture.retention_days)),
        }
