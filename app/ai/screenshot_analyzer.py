"""Sequential, bounded-queue local screenshot analysis worker.

Only one inference request is ever in flight. The worker is resilient to model
or server outages (jobs stay pending and are retried), pauses with monitoring,
defers when RAM/CPU headroom is low, validates/repairs JSON, scrubs sensitive
content, and hands results to the activity/session layer.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable

from app.activity.activity_classifier import ActivityClassifier
from app.ai import analysis_prompts
from app.ai.model_manager import ModelManager, ModelStatus
from app.ai.ollama_client import (
    OllamaError,
    OllamaModelNotFoundError,
    OllamaTimeoutError,
    OllamaUnavailableError,
)
from app.ai.resource_monitor import ResourceMonitor
from app.ai.analysis_prompts import build_repair_prompt
from app.ai.response_validator import (
    AnalysisValidationError,
    parse_analysis_response,
)
from app.capture.image_processing import prepare_for_inference
from app.core.configuration import AppSettings
from app.core.paths import RuntimePaths
from app.database.database import Database
from app.database.models import AnalysisResult
from app.privacy.privacy_controls import PrivacyControls
from app.privacy.retention_manager import RetentionManager
from app.privacy.sensitive_content import (
    guard_sensitive_content,
    strip_for_safe_storage,
)
from app.utils.time_utils import from_iso, now_local, to_iso

logger = logging.getLogger(__name__)

EventCallback = Callable[[str, dict[str, Any]], None]
SettingsProvider = Callable[[], AppSettings]
SessionCallback = Callable[[str], None]


class _DeferredInference(Exception):
    """Temporary outage/stop; the job should stay pending."""


class _InferenceFailed(Exception):
    """All configured attempts failed; the job is marked failed."""


@dataclass(slots=True)
class _InferenceMeta:
    inference_ms: float = 0.0
    prompt_tokens: int = 0
    eval_tokens: int = 0
    total_duration_ms: float = 0.0
    load_duration_ms: float = 0.0
    calls: int = 0


class ScreenshotAnalyzer:
    def __init__(
        self,
        *,
        db: Database,
        paths: RuntimePaths,
        privacy: PrivacyControls,
        settings_provider: SettingsProvider,
        model_manager: ModelManager,
        retention: RetentionManager | None = None,
        resource_monitor: ResourceMonitor | None = None,
        event_callback: EventCallback | None = None,
        on_sessions_changed: SessionCallback | None = None,
        classifier: ActivityClassifier | None = None,
        queue_hard_limit: int = 200,
    ):
        self.db = db
        self.paths = paths
        self.privacy = privacy
        self._settings_provider = settings_provider
        self.model_manager = model_manager
        self.retention = retention or RetentionManager(db, paths)
        self.resources = resource_monitor or ResourceMonitor()
        self._event = event_callback
        self._on_sessions_changed = on_sessions_changed
        self.classifier = classifier or ActivityClassifier()

        self._hard_limit = max(1, int(queue_hard_limit))
        self._queue: queue.Queue[int] = queue.Queue(maxsize=self._hard_limit)
        self._queued_ids: set[int] = set()
        self._queue_lock = threading.Lock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._current_id: int | None = None
        self._last_inference_capture_at: datetime | None = None
        self._last_poll = 0.0
        self._last_defer_reason = ""
        self._last_defer_emit = 0.0
        self.counters: dict[str, int] = {
            "processed": 0, "failed": 0, "deferred": 0, "sensitive": 0,
            "skipped_interval": 0, "backlog_skipped": 0, "repairs": 0,
        }

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        recovered = self.db.recover_interrupted_analyses()
        if recovered:
            logger.warning("Recovered %s interrupted analysis job(s) after previous shutdown", recovered)
            self.db.add_metric("recovered_interrupted_jobs", recovered, "count")
        self._last_inference_capture_at = self._latest_inference_capture_time()
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="DeskBuddyAIWorker", daemon=True)
        self._thread.start()
        logger.info("AI analysis worker started (sequential, max_concurrent=1)")

    def stop(self, timeout: float = 3.0) -> None:
        self._stop.set()
        self._wake.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
        self._thread = None

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def current_screenshot_id(self) -> int | None:
        return self._current_id

    def queue_size(self) -> int:
        return self._queue.qsize()

    def drain(self, timeout: float = 10.0) -> bool:
        """Wait until queued jobs are handled (test helper)."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._queue.unfinished_tasks == 0 and self._current_id is None:
                return True
            time.sleep(0.03)
        return False

    # ------------------------------------------------------------------ queueing
    def _emit(self, name: str, payload: dict[str, Any]) -> None:
        if self._event:
            try:
                self._event(name, payload)
            except Exception:
                logger.debug("Analyzer event callback failed", exc_info=True)

    def _effective_queue_limit(self, settings: AppSettings) -> int:
        return max(1, min(self._hard_limit, int(settings.ai.max_queue_size)))

    def submit(self, screenshot_id: int, settings: AppSettings | None = None) -> bool:
        """Non-blocking enqueue. Returns False when the bounded queue is full."""
        return self._enqueue(int(screenshot_id), settings or self._settings_provider())

    def _enqueue(self, screenshot_id: int, settings: AppSettings) -> bool:
        limit = self._effective_queue_limit(settings)
        with self._queue_lock:
            if screenshot_id in self._queued_ids or self._current_id == screenshot_id:
                return True
            if self._queue.qsize() >= limit:
                return False
            try:
                self._queue.put_nowait(screenshot_id)
            except queue.Full:
                return False
            self._queued_ids.add(screenshot_id)
        self._wake.set()
        return True

    def _poll_pending(self, settings: AppSettings) -> None:
        """Refill the worker queue from DB and enforce a bounded pending backlog."""
        self._last_poll = time.monotonic()
        pending = self.db.pending_screenshots(limit=min(2000, int(settings.ai.max_pending_backlog) + 100))
        # Jobs already queued or being analyzed are counted separately.
        with self._queue_lock:
            in_flight = set(self._queued_ids)
            if self._current_id is not None:
                in_flight.add(self._current_id)
        waiting = [row for row in pending if int(row["id"]) not in in_flight]
        # Total pending (queued + waiting) is bounded so storage/AI debt can never grow forever.
        max_backlog = int(settings.ai.max_pending_backlog)
        excess = len(pending) - max_backlog
        if excess > 0:
            skipped = 0
            for row in waiting[:excess]:
                self.db.update_screenshot(
                    int(row["id"]),
                    status="skipped",
                    status_reason="AI backlog limit reached — image kept locally until retention expires",
                )
                skipped += 1
            if skipped:
                self.counters["backlog_skipped"] += skipped
                self.db.add_metric("backlog_skipped", skipped, "count")
                logger.warning("AI backlog limit reached; skipped AI for %s oldest capture(s)", skipped)
        for row in waiting:
            if not self._enqueue(int(row["id"]), settings):
                break

    # ------------------------------------------------------------------ worker loop
    def _is_active(self, settings: AppSettings) -> bool:
        return bool(settings.onboarding_complete and settings.monitoring_enabled and settings.ai.enabled)

    def _sleep_or_wake(self, seconds: float) -> None:
        self._wake.wait(seconds)
        self._wake.clear()

    def _run(self) -> None:
        while not self._stop.is_set():
            settings = self._settings_provider()
            if not self._is_active(settings):
                self._sleep_or_wake(0.5)
                continue
            if time.monotonic() - self._last_poll > 3.0:
                try:
                    self._poll_pending(settings)
                except Exception:
                    logger.exception("Could not refill AI queue from pending screenshots")
            try:
                screenshot_id = self._queue.get(timeout=0.25)
            except queue.Empty:
                continue
            with self._queue_lock:
                self._queued_ids.discard(screenshot_id)
            self._current_id = screenshot_id
            try:
                if not self._stop.is_set():
                    self.process_one(screenshot_id)
            except Exception:
                logger.exception("Unexpected error while processing screenshot #%s", screenshot_id)
                try:
                    self.db.update_screenshot(
                        screenshot_id, status="failed", error="Unexpected analysis worker error",
                        status_reason="Analysis failed",
                    )
                except Exception:
                    pass
            finally:
                self._current_id = None
                self._queue.task_done()
            settings = self._settings_provider()
            try:
                self._poll_pending(settings)
            except Exception:
                logger.exception("Could not refill AI queue")

    # ------------------------------------------------------------------ model/resource gating
    def _wait_for_capacity(self, settings: AppSettings) -> bool:
        """Block until model + resources are ready. Returns False if paused/stopped."""
        while not self._stop.is_set():
            settings = self._settings_provider()
            if not self._is_active(settings):
                return False
            try:
                status: ModelStatus = self.model_manager.refresh_status(
                    settings, auto_start_server=settings.ai.auto_start_ollama, use_cache_seconds=4.0
                )
            except Exception:
                logger.exception("Model status check failed")
                status = None
            if status is None or not status.model_available:
                reason = status.message if status else "Local AI status unavailable"
                self._note_defer(reason)
                self._emit("model_status", status.to_dict() if status else {"model_available": False, "message": reason})
                self._sleep_or_wake(6.0)
                continue
            defer, reason = self.resources.should_defer(
                settings,
                model_loaded=status.model_loaded,
                required_load_ram_mb=self.model_manager.required_load_ram_mb(status.effective_model),
            )
            if defer:
                self._note_defer(reason)
                self._sleep_or_wake(6.0)
                continue
            self._last_defer_reason = ""
            return True
        return False

    def _note_defer(self, reason: str) -> None:
        self.counters["deferred"] += 1
        self._last_defer_reason = reason
        now = time.monotonic()
        if now - self._last_defer_emit > 15.0:
            self._last_defer_emit = now
            logger.info("Inference deferred: %s", reason)
            self._emit("analysis_deferred", {"reason": reason})

    # ------------------------------------------------------------------ per-screenshot pipeline
    def _latest_inference_capture_time(self) -> datetime | None:
        row = self.db.conn.execute(
            """SELECT MAX(s.captured_at) FROM screenshot_analyses a
               JOIN screenshots s ON s.id = a.screenshot_id
               WHERE s.status = 'analyzed' AND a.sensitive_content_detected = 0"""
        ).fetchone()
        if row and row[0]:
            try:
                return from_iso(str(row[0]))
            except ValueError:
                return None
        return None

    def _within_inference_interval(self, settings: AppSettings, captured_at: datetime) -> bool:
        if self._last_inference_capture_at is None:
            return False
        interval = settings.effective_inference_interval()
        if interval <= 0:
            return False
        diff = (captured_at - self._last_inference_capture_at).total_seconds()
        # 5-second grace absorbs scheduler jitter/rounding for the normal 60s cadence.
        return 0 <= diff < max(0, interval - 5)

    def process_one(self, screenshot_id: int) -> None:
        rec = self.db.get_screenshot(screenshot_id)
        if not rec or rec["status"] != "pending":
            return
        settings = self._settings_provider()
        if not self._is_active(settings):
            return
        captured_at = from_iso(rec["captured_at"])
        effective_interval = settings.effective_inference_interval()
        if self._within_inference_interval(settings, captured_at):
            reason = (
                f"Within configured inference interval ({effective_interval}s) — "
                "image kept locally until retention expires"
            )
            self.db.update_screenshot(
                screenshot_id, status="skipped", status_reason=reason, model=settings.ai.effective_model()
            )
            self.counters["skipped_interval"] += 1
            self.db.add_metric("inference_skipped_interval", 1, "count")
            self._emit("analysis_skipped", {"screenshot_id": screenshot_id, "reason": reason})
            return

        if not self._wait_for_capacity(settings):
            return
        # Settings may have changed while waiting for capacity.
        settings = self._settings_provider()
        rec = self.db.get_screenshot(screenshot_id)
        if not rec or rec["status"] != "pending":
            return
        if not self._is_active(settings):
            return
        effective_model = settings.ai.effective_model()
        low_resource = settings.ai.low_resource_mode
        file_path = rec.get("file_path")
        if not file_path:
            self.db.update_screenshot(
                screenshot_id, status="expired", status_reason="Screenshot file is no longer available"
            )
            self._emit("analysis_skipped", {"screenshot_id": screenshot_id, "reason": "file unavailable"})
            return
        try:
            stored_path = self.paths.screenshot_path(file_path)
        except ValueError:
            stored_path = None
        if stored_path is None or not stored_path.exists():
            self.db.update_screenshot(
                screenshot_id, status="expired", status_reason="Screenshot file is missing or expired"
            )
            self._emit("analysis_skipped", {"screenshot_id": screenshot_id, "reason": "file expired"})
            return

        queued_at = rec.get("queued_at") or rec["captured_at"]
        queue_wait_ms = max(0.0, (now_local() - from_iso(queued_at)).total_seconds() * 1000.0)
        self.db.update_screenshot(
            screenshot_id, status="analyzing", model=effective_model, error=None,
            status_reason="Analyzing locally",
        )
        self._emit("analysis_started", {
            "screenshot_id": screenshot_id, "app": rec.get("active_app", ""),
            "model": effective_model, "low_resource": low_resource,
        })

        try:
            max_dim = (
                settings.ai.low_resource_max_dimension if low_resource
                else settings.capture.max_dimension
            )
            image_bytes, width, height = prepare_for_inference(
                stored_path, max_dimension=min(max_dim, 1600), quality=84
            )
        except FileNotFoundError:
            self.db.update_screenshot(
                screenshot_id, status="expired", status_reason="Screenshot file disappeared before analysis"
            )
            self._emit("analysis_skipped", {"screenshot_id": screenshot_id, "reason": "file expired"})
            return
        except Exception as exc:
            message = f"Could not read screenshot image: {exc.__class__.__name__}"
            self.db.update_screenshot(
                screenshot_id, status="failed", error=message, status_reason="Image could not be decoded"
            )
            self.db.add_error("ai", exc.__class__.__name__, message)
            self.counters["failed"] += 1
            self._emit("analysis_failed", {"screenshot_id": screenshot_id, "error": message})
            return

        try:
            analysis, meta, repair_calls = self._infer_with_retries(
                rec, image_bytes, settings, effective_model, low_resource
            )
        except _DeferredInference as exc:
            reason = str(exc) or "Local AI temporarily unavailable"
            self.db.update_screenshot(
                screenshot_id, status="pending", error=reason[:300],
                status_reason="AI temporarily unavailable — will retry automatically",
            )
            self.counters["deferred"] += 1
            self.db.add_metric("failed_inference", 1, "count", context={"model": effective_model, "kind": "deferred"})
            self._emit("analysis_deferred", {"screenshot_id": screenshot_id, "reason": reason})
            logger.warning("Analysis deferred for #%s: %s", screenshot_id, reason)
            # Sleep before re-queueing so an unavailable model doesn't cause a hot loop.
            if not self._stop.is_set():
                self._sleep_or_wake(8.0)
                if not self._stop.is_set():
                    self._enqueue(screenshot_id, self._settings_provider())
            return
        except _InferenceFailed as exc:
            message = str(exc)[:500] or "Local model returned unusable results"
            self.db.update_screenshot(
                screenshot_id, status="failed", error=message, model=effective_model,
                status_reason="Analysis failed after retries", analyzed_at=to_iso(now_local()),
            )
            self.counters["failed"] += 1
            self.db.add_error("ai", "InferenceFailed", f"Screenshot #{screenshot_id}: {message}")
            self._emit("analysis_failed", {"screenshot_id": screenshot_id, "error": message})
            return

        self.counters["processed"] += 1
        if repair_calls:
            self.counters["repairs"] += repair_calls
        # Canonical category + confidence policy (low confidence becomes 'uncertain').
        enriched = self.classifier.enrich(
            analysis, active_app=rec.get("active_app", ""), captured_at=rec["captured_at"]
        )
        safe, sensitive = guard_sensitive_content(enriched)
        if not sensitive:
            safe = strip_for_safe_storage(safe)
        analyzed_at = to_iso(now_local())
        inference_ms = round(meta.inference_ms, 1)

        if sensitive:
            self._handle_sensitive(screenshot_id, rec, safe, meta, effective_model, analyzed_at)
            return

        try:
            with self.db.transaction() as conn:  # atomic metadata + analysis persistence
                self.db.save_analysis(
                    screenshot_id, safe.to_db_dict(), model=effective_model,
                    inference_ms=inference_ms, prompt_tokens=meta.prompt_tokens,
                    eval_tokens=meta.eval_tokens, raw_model="",
                )
                self.db.update_screenshot(
                    screenshot_id, status="analyzed", analyzed_at=analyzed_at, inference_ms=inference_ms,
                    model=effective_model, error=None, status_reason="",
                )
        except Exception:
            logger.exception("Could not save analysis for screenshot #%s", screenshot_id)
            self.db.update_screenshot(
                screenshot_id, status="failed", error="Could not save analysis result",
                status_reason="Database write failed",
            )
            self.counters["failed"] += 1
            self._emit("analysis_failed", {"screenshot_id": screenshot_id, "error": "Database write failed"})
            return

        self._last_inference_capture_at = captured_at
        self.db.note_application_analysis(safe.application or rec.get("active_app", "Unknown"), safe.activity_category)
        self.db.add_metric(
            "inference_duration_ms", inference_ms, "ms",
            context={
                "model": effective_model, "low_resource": low_resource,
                "prompt_tokens": meta.prompt_tokens, "eval_tokens": meta.eval_tokens,
                "calls": meta.calls, "repair_calls": repair_calls,
            },
        )
        self.db.add_metric("queue_wait_ms", round(queue_wait_ms, 1), "ms")
        self.db.add_metric("analyses_completed", 1, "count", context={"model": effective_model})

        if settings.capture.delete_after_analysis:
            ok, _freed, _missing = self.retention.purge_screenshot_file(
                screenshot_id, reason="after_analysis", expire_if_unanalyzed=False
            )
            if not ok:
                logger.warning("Delete-after-analysis could not purge file for #%s immediately", screenshot_id)

        day_str = rec["captured_at"][:10]
        self._rebuild_day(day_str)
        logger.info(
            "Analyzed #%s app=%s category=%s classification=%s conf=%.2f model=%s in %.0f ms",
            screenshot_id, safe.application or rec.get("active_app", "?"), safe.activity_category,
            safe.activity_classification, safe.confidence, effective_model, inference_ms,
        )
        self._emit("analysis_complete", {
            "screenshot_id": screenshot_id,
            "application": safe.application or rec.get("active_app", ""),
            "activity_category": safe.activity_category,
            "activity_classification": safe.activity_classification,
            "confidence": safe.confidence,
            "task_description": safe.task_description,
            "inference_ms": inference_ms,
            "model": effective_model,
            "low_resource": low_resource,
            "day": day_str,
        })

    def _handle_sensitive(
        self,
        screenshot_id: int,
        rec: dict[str, Any],
        scrubbed: AnalysisResult,
        meta: _InferenceMeta,
        model: str,
        analyzed_at: str,
    ) -> None:
        """Purge the raw image and persist only a neutral, detail-free record."""
        self.counters["sensitive"] += 1
        purge_ok, _freed, _missing = self.retention.purge_screenshot_file(
            screenshot_id, reason="sensitive", expire_if_unanalyzed=False
        )
        if not purge_ok:
            logger.error("Sensitive screenshot #%s could not be purged immediately", screenshot_id)
            self.db.add_error("privacy", "SensitivePurgeFailed", "A flagged screenshot could not be deleted immediately")
        inference_ms = round(meta.inference_ms, 1)
        try:
            with self.db.transaction():
                self.db.save_analysis(
                    screenshot_id, scrubbed.to_db_dict(), model=model, inference_ms=inference_ms,
                    prompt_tokens=meta.prompt_tokens, eval_tokens=meta.eval_tokens, raw_model="",
                )
                self.db.update_screenshot(
                    screenshot_id, status="sensitive", analyzed_at=analyzed_at, inference_ms=inference_ms,
                    model=model, error=None,
                    status_reason="Sensitive content detected — raw screenshot purged and details withheld",
                )
        except Exception:
            logger.exception("Could not persist sensitive-content marker for #%s", screenshot_id)
        self._last_inference_capture_at = from_iso(rec["captured_at"])
        self.db.add_metric("sensitive_content_purged", 1, "count")
        self.db.add_metric("inference_duration_ms", inference_ms, "ms", context={"model": model, "sensitive": True})
        self._emit("analysis_sensitive", {"screenshot_id": screenshot_id, "purged": purge_ok})

    def _rebuild_day(self, day_str: str) -> None:
        if not self._on_sessions_changed:
            return
        try:
            self._on_sessions_changed(day_str)
        except Exception:
            logger.exception("Session rebuild failed for %s", day_str)

    # ------------------------------------------------------------------ inference + retries/repair
    def _infer_with_retries(
        self,
        rec: dict[str, Any],
        image_bytes: bytes,
        settings: AppSettings,
        model: str,
        low_resource: bool,
    ) -> tuple[AnalysisResult, _InferenceMeta, int]:
        client = self.model_manager.client_for(settings)
        screenshot_id = int(rec["id"])
        image_b64 = client.encode_image_bytes(image_bytes)
        ai = settings.ai
        num_predict = ai.num_predict
        if low_resource:
            num_predict = max(240, min(ai.num_predict, 340))
        options: dict[str, Any] = {
            "temperature": 0,
            "top_p": 0.9,
            "seed": 42,
            "num_ctx": int(ai.num_ctx),
            "num_predict": int(num_predict),
            "num_thread": int(ai.effective_threads(low_resource)),
        }
        if ai.device == "cpu":
            # Explicitly disable GPU offload for CPU-first operation.
            options["num_gpu"] = 0
        prompt = analysis_prompts.build_analysis_prompt(low_resource)
        max_attempts = 1 + int(ai.retry_max)
        last_error = ""
        attempts_in_db = int(rec.get("analysis_attempts") or 0)
        repair_calls = 0
        meta = _InferenceMeta()

        for attempt in range(1, max_attempts + 1):
            if self._stop.is_set():
                raise _DeferredInference("DeskBuddy is shutting down")
            if not self._is_active(self._settings_provider()):
                raise _DeferredInference("Monitoring is paused")
            attempts_in_db += 1
            self.db.update_screenshot(screenshot_id, analysis_attempts=attempts_in_db)
            call_started = time.perf_counter()
            try:
                response = client.chat(
                    model, prompt, images_b64=[image_b64],
                    system=analysis_prompts.SYSTEM_PROMPT,
                    keep_alive=ai.keep_alive, options=options,
                    format_schema=analysis_prompts.ANALYSIS_JSON_SCHEMA,
                    think=False, timeout=ai.request_timeout_seconds,
                )
                meta.calls += 1
                meta.total_duration_ms += response.total_duration_ms
                meta.load_duration_ms += response.load_duration_ms
                meta.prompt_tokens += response.prompt_eval_count
                meta.eval_tokens += response.eval_count
                try:
                    parsed = parse_analysis_response(
                        response.content, fallback_application=rec.get("active_app", "")
                    )
                except AnalysisValidationError as first_error:
                    # Controlled repair: one text-only repair request per attempt, no image resent.
                    logger.info(
                        "Invalid model JSON for #%s (%s); requesting repair", screenshot_id, first_error
                    )
                    repair_response = client.chat(
                        model, build_repair_prompt(response.content),
                        system=analysis_prompts.SYSTEM_PROMPT,
                        keep_alive=ai.keep_alive,
                        options={**options, "num_predict": min(int(options["num_predict"]), 380)},
                        format_schema=analysis_prompts.ANALYSIS_JSON_SCHEMA,
                        think=False, timeout=ai.request_timeout_seconds,
                    )
                    meta.calls += 1
                    meta.total_duration_ms += repair_response.total_duration_ms
                    meta.prompt_tokens += repair_response.prompt_eval_count
                    meta.eval_tokens += repair_response.eval_count
                    repair_calls += 1
                    try:
                        parsed = parse_analysis_response(
                            repair_response.content, fallback_application=rec.get("active_app", "")
                        )
                    except AnalysisValidationError as repair_error:
                        raise AnalysisValidationError(
                            f"Repair failed: {repair_error}"
                        ) from repair_error
                meta.inference_ms += (time.perf_counter() - call_started) * 1000.0
                return parsed, meta, repair_calls
            except (OllamaUnavailableError, OllamaTimeoutError, OllamaModelNotFoundError) as exc:
                meta.inference_ms += (time.perf_counter() - call_started) * 1000.0
                raise _DeferredInference(str(exc)) from exc
            except (OllamaError, AnalysisValidationError) as exc:
                meta.inference_ms += (time.perf_counter() - call_started) * 1000.0
                last_error = str(exc)[:500] or exc.__class__.__name__
                self.db.add_metric(
                    "failed_inference", 1, "count",
                    context={"model": model, "attempt": attempt, "error_type": exc.__class__.__name__},
                )
                logger.warning(
                    "Inference attempt %s/%s failed for #%s: %s", attempt, max_attempts, screenshot_id, last_error
                )
                self.db.add_error(
                    "ai", exc.__class__.__name__,
                    f"Inference attempt {attempt}/{max_attempts} failed: {last_error}",
                    severity="warning" if attempt < max_attempts else "error",
                    context={"screenshot_id": screenshot_id, "model": model, "attempt": attempt},
                )
                if attempt >= max_attempts:
                    raise _InferenceFailed(last_error) from exc
                # Short exponential backoff before another model attempt.
                self._sleep_or_wake(min(4.0, 0.75 * attempt))
        raise _InferenceFailed(last_error or "Inference failed")
