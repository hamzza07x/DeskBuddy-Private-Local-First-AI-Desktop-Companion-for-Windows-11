"""Plain data containers shared by capture, AI, database and activity layers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# Allowed values for screenshots.status
SCREENSHOT_STATUSES = {
    "pending",
    "analyzing",
    "analyzed",
    "duplicate",
    "skipped",
    "failed",
    "expired",
    "sensitive",
}

# Screenshot columns that callers may update through Database.update_screenshot().
UPDATABLE_SCREENSHOT_FIELDS = {
    "file_path",
    "file_size",
    "width",
    "height",
    "phash",
    "active_app",
    "process_name",
    "window_title",
    "duplicate_of",
    "status",
    "status_reason",
    "analysis_attempts",
    "queued_at",
    "analyzed_at",
    "inference_ms",
    "model",
    "error",
    "file_deleted",
    "file_deleted_at",
    "session_id",
}


@dataclass(slots=True)
class ScreenshotInsert:
    captured_at: str
    file_path: str | None
    file_size: int = 0
    width: int = 0
    height: int = 0
    image_format: str = "JPEG"
    phash: str | None = None
    active_app: str = ""
    process_name: str = ""
    window_title: str = ""
    monitor_index: int = 0
    capture_duration_ms: float = 0.0
    duplicate_of: int | None = None
    status: str = "pending"
    status_reason: str = ""
    queued_at: str | None = None


@dataclass(slots=True)
class AnalysisResult:
    """Validated structured result returned by the local vision model."""

    timestamp: str = ""
    application: str = ""
    website: str = ""
    activity_category: str = "Idle or Uncertain"
    task_description: str = ""
    activity_classification: str = "uncertain"
    confidence: float = 0.0
    visible_evidence: list[str] = field(default_factory=list)
    possible_task: str = ""
    observations: list[str] = field(default_factory=list)
    recommendations: list[str] = field(default_factory=list)
    sensitive_content_detected: bool = False

    def to_db_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "application": self.application,
            "website": self.website,
            "activity_category": self.activity_category,
            "task_description": self.task_description,
            "activity_classification": self.activity_classification,
            "confidence": self.confidence,
            "visible_evidence": self.visible_evidence,
            "possible_task": self.possible_task,
            "observations": self.observations,
            "recommendations": self.recommendations,
            "sensitive_content_detected": self.sensitive_content_detected,
        }
