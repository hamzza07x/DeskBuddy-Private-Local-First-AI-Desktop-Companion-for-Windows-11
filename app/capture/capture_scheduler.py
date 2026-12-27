"""Background scheduling (APScheduler) for capture, maintenance and report ticks."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Callable

from apscheduler.executors.pool import ThreadPoolExecutor
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger

logger = logging.getLogger(__name__)

Job = Callable[[], object]


class CaptureScheduler:
    """Runs blocking capture/AI-maintenance work off the Qt UI thread."""

    def __init__(
        self,
        *,
        capture_job: Job,
        interval_seconds: int = 60,
        maintenance_job: Job | None = None,
        report_tick_job: Job | None = None,
        resource_tick_job: Job | None = None,
        maintenance_seconds: int = 300,
        report_tick_seconds: int = 30,
        resource_tick_seconds: int = 20,
    ):
        self._capture_job = capture_job
        self._maintenance_job = maintenance_job
        self._report_tick_job = report_tick_job
        self._resource_tick_job = resource_tick_job
        self._interval = max(15, int(interval_seconds))
        self._maintenance_seconds = maintenance_seconds
        self._report_tick_seconds = report_tick_seconds
        self._resource_tick_seconds = resource_tick_seconds
        self._scheduler = BackgroundScheduler(
            executors={"default": ThreadPoolExecutor(max_workers=3)},
            job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 30},
            timezone=None,
        )
        self._started = False

    @staticmethod
    def _guarded(name: str, job: Job) -> Callable[[], None]:
        def runner() -> None:
            try:
                job()
            except Exception:
                logger.exception("Scheduled job '%s' failed", name)
        return runner

    def start(self) -> None:
        if self._started:
            return
        soon = datetime.now() + timedelta(seconds=5)
        self._scheduler.add_job(
            self._guarded("capture", self._capture_job),
            IntervalTrigger(seconds=self._interval),
            id="capture",
            name="Screenshot capture",
            next_run_time=soon,
        )
        if self._maintenance_job:
            self._scheduler.add_job(
                self._guarded("maintenance", self._maintenance_job),
                IntervalTrigger(seconds=self._maintenance_seconds),
                id="maintenance",
                next_run_time=datetime.now() + timedelta(seconds=20),
            )
        if self._report_tick_job:
            self._scheduler.add_job(
                self._guarded("report_tick", self._report_tick_job),
                IntervalTrigger(seconds=self._report_tick_seconds),
                id="report_tick",
                next_run_time=datetime.now() + timedelta(seconds=12),
            )
        if self._resource_tick_job:
            self._scheduler.add_job(
                self._guarded("resource_tick", self._resource_tick_job),
                IntervalTrigger(seconds=self._resource_tick_seconds),
                id="resource_tick",
                next_run_time=datetime.now() + timedelta(seconds=8),
            )
        self._scheduler.start()
        self._started = True
        logger.info("Background scheduler started (capture interval %ss)", self._interval)

    def reschedule_capture(self, interval_seconds: int) -> None:
        new_interval = max(15, int(interval_seconds))
        self._interval = new_interval
        if not self._started:
            return
        self._scheduler.reschedule_job("capture", trigger=IntervalTrigger(seconds=new_interval))
        logger.info("Capture schedule updated to %ss", new_interval)

    def trigger_capture_now(self) -> None:
        if self._started:
            self._scheduler.modify_job("capture", next_run_time=datetime.now())

    def next_capture_time(self) -> datetime | None:
        if not self._started:
            return None
        job = self._scheduler.get_job("capture")
        return getattr(job, "next_run_time", None) if job else None

    def shutdown(self) -> None:
        if self._started:
            try:
                self._scheduler.shutdown(wait=False)
            except Exception:
                logger.exception("Scheduler shutdown failed")
            self._started = False
            logger.info("Background scheduler stopped")

    @property
    def running(self) -> bool:
        return self._started
