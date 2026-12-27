"""Process/system resource sampling and resource-aware inference gating."""

from __future__ import annotations

import logging
import shutil
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import psutil

from app.core.configuration import AppSettings
from app.core.paths import RuntimePaths
from app.database.database import Database
from app.utils.time_utils import now_local, to_iso

logger = logging.getLogger(__name__)

_OLLAMA_PROCESS_HINTS = ("ollama", "llama", "ggml")


@dataclass(slots=True)
class ResourceSnapshot:
    recorded_at: str
    cpu_percent: float
    available_ram_mb: float
    total_ram_mb: float
    process_rss_mb: float
    ollama_rss_mb: float
    disk_free_gb: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "recorded_at": self.recorded_at,
            "cpu_percent": self.cpu_percent,
            "available_ram_mb": self.available_ram_mb,
            "total_ram_mb": self.total_ram_mb,
            "process_rss_mb": self.process_rss_mb,
            "ollama_rss_mb": self.ollama_rss_mb,
            "disk_free_gb": self.disk_free_gb,
        }


def ollama_rss_mb() -> float:
    """Sum resident memory of local Ollama/llama runner processes."""
    total = 0
    for proc in psutil.process_iter(["name", "memory_info"]):
        try:
            name = (proc.info.get("name") or "").lower()
            if any(hint in name for hint in _OLLAMA_PROCESS_HINTS):
                info = proc.info.get("memory_info")
                if info is not None:
                    total += int(getattr(info, "rss", 0))
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    return total / (1024 * 1024)


class ResourceMonitor:
    """Lightweight sampler used by the AI worker, scheduler and dashboard."""

    def __init__(self, sample_cpu_blocking: bool = True):
        self.sample_cpu_blocking = sample_cpu_blocking
        self._process = psutil.Process()
        try:
            psutil.cpu_percent(interval=None)
        except Exception:
            pass

    def cpu_percent(self, interval: float | None = 0.2) -> float:
        try:
            return float(psutil.cpu_percent(interval=interval if self.sample_cpu_blocking else None))
        except Exception:
            return 0.0

    @staticmethod
    def available_ram_mb() -> float:
        return float(psutil.virtual_memory().available) / (1024 * 1024)

    @staticmethod
    def total_ram_mb() -> float:
        return float(psutil.virtual_memory().total) / (1024 * 1024)

    def process_rss_mb(self) -> float:
        try:
            return float(self._process.memory_info().rss) / (1024 * 1024)
        except Exception:
            return 0.0

    def snapshot(self, *, cpu_interval: float | None = None, paths: RuntimePaths | None = None) -> ResourceSnapshot:
        disk_gb = 0.0
        if paths is not None:
            try:
                disk_gb = shutil.disk_usage(paths.root).free / (1024 ** 3)
            except OSError:
                disk_gb = 0.0
        return ResourceSnapshot(
            recorded_at=to_iso(now_local()),
            cpu_percent=self.cpu_percent(cpu_interval),
            available_ram_mb=self.available_ram_mb(),
            total_ram_mb=self.total_ram_mb(),
            process_rss_mb=self.process_rss_mb(),
            ollama_rss_mb=ollama_rss_mb(),
            disk_free_gb=disk_gb,
        )

    def should_defer(
        self,
        settings: AppSettings,
        *,
        model_loaded: bool,
        required_load_ram_mb: float,
    ) -> tuple[bool, str]:
        """Decide whether inference should wait to keep the desktop responsive."""
        ai = settings.ai
        available = self.available_ram_mb()
        required_ram = (
            float(ai.min_free_ram_mb) if model_loaded
            else max(float(ai.min_free_ram_mb), float(required_load_ram_mb))
        )
        if available < required_ram:
            return True, (
                f"Waiting for memory: {available:.0f} MB available, about {required_ram:.0f} MB recommended "
                f"to {'keep' if model_loaded else 'load'} the model."
            )
        if ai.pause_on_high_load:
            cpu = self.cpu_percent(0.2)
            if cpu >= ai.high_load_cpu_percent:
                return True, (
                    f"Waiting for CPU headroom: {cpu:.0f}% busy (threshold {ai.high_load_cpu_percent}%)."
                )
        return False, ""

    def log_resources(self, db: Database, paths: RuntimePaths, *, low_resource: bool = False) -> ResourceSnapshot:
        snap = self.snapshot(cpu_interval=None, paths=paths)
        context = {"low_resource_mode": low_resource}
        db.add_metric("cpu_percent", snap.cpu_percent, "%", context=context)
        db.add_metric("available_ram_mb", snap.available_ram_mb, "MB")
        db.add_metric("process_rss_mb", snap.process_rss_mb, "MB")
        db.add_metric("ollama_rss_mb", snap.ollama_rss_mb, "MB")
        if snap.disk_free_gb:
            db.add_metric("disk_free_gb", snap.disk_free_gb, "GB")
        return snap

    @staticmethod
    def prune_metrics(db: Database, keep_days: int = 14) -> int:
        cutoff = to_iso(now_local() - timedelta(days=max(1, keep_days)))
        cur = db.conn.execute("DELETE FROM performance_metrics WHERE recorded_at < ?", (cutoff,))
        return int(cur.rowcount or 0)
