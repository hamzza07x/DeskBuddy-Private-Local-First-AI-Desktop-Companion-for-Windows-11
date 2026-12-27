"""JSON extraction and strict validation for local VLM responses."""

from __future__ import annotations

import json
import math
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.database.models import AnalysisResult

ALLOWED_CLASSIFICATIONS = ("productive", "neutral", "distracting", "uncertain")


class AnalysisValidationError(ValueError):
    """The model reply could not be parsed or did not match the required schema."""


class _ScreenshotAnalysisModel(BaseModel):
    model_config = ConfigDict(extra="ignore")

    timestamp: str = Field(default="", max_length=80)
    application: str = Field(default="", max_length=200)
    website: str = Field(default="", max_length=300)
    activity_category: str = Field(default="", max_length=120)
    task_description: str = Field(default="", max_length=600)
    activity_classification: str = Field(default="", max_length=30)
    confidence: float = Field(default=0.0)
    visible_evidence: list[str] = Field(default_factory=list)
    possible_task: str = Field(default="", max_length=600)
    observations: list[str] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)
    sensitive_content_detected: bool = False

    @field_validator("timestamp", "application", "website", "activity_category",
                     "task_description", "possible_task", mode="before")
    @classmethod
    def _coerce_text(cls, value: Any) -> str:
        if value is None:
            return ""
        if isinstance(value, (str, int, float)):
            return str(value).strip()
        return ""

    @field_validator("activity_classification", mode="before")
    @classmethod
    def _coerce_classification(cls, value: Any) -> str:
        return str(value or "").strip().lower()

    @field_validator("confidence", mode="before")
    @classmethod
    def _coerce_confidence(cls, value: Any) -> float:
        if value is None or value == "":
            return 0.0
        if isinstance(value, str):
            try:
                value = float(value.strip().rstrip("%"))
            except ValueError as exc:
                raise ValueError("confidence must be numeric") from exc
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("confidence must be numeric")
        number = float(value)
        if math.isnan(number) or math.isinf(number):
            raise ValueError("confidence must be finite")
        if 1.0 < number <= 100.0:
            # Some smaller models answer "85" meaning 85%; treat as a percentage.
            number /= 100.0
        if number < 0.0 or number > 1.0:
            raise ValueError("confidence must be between 0.0 and 1.0")
        return round(number, 4)

    @field_validator("visible_evidence", "observations", "recommendations", mode="before")
    @classmethod
    def _coerce_string_list(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            value = [value] if value.strip() else []
        if not isinstance(value, (list, tuple)):
            raise ValueError("must be an array of strings")
        cleaned: list[str] = []
        for item in value:
            if item is None:
                continue
            text = " ".join(str(item).split())
            if text:
                cleaned.append(text[:300])
        return cleaned[:8]

    @field_validator("sensitive_content_detected", mode="before")
    @classmethod
    def _coerce_bool(cls, value: Any) -> bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return bool(value)
        if isinstance(value, str):
            lowered = value.strip().lower()
            if lowered in {"true", "yes", "1"}:
                return True
            if lowered in {"false", "no", "0", ""}:
                return False
        raise ValueError("sensitive_content_detected must be boolean")


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Extract a JSON object from raw model output, tolerating fences/trailing commas."""
    if not raw_text or not isinstance(raw_text, str):
        raise AnalysisValidationError("Model returned an empty response")
    text = raw_text.strip()
    if not text:
        raise AnalysisValidationError("Model returned an empty response")

    # Strip a single fenced block if present; otherwise fall back to brace extraction.
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, flags=re.S | re.I)
    candidates: list[str] = []
    if fence:
        candidates.append(fence.group(1).strip())
    candidates.append(text)
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start:end + 1])

    errors: list[str] = []
    for candidate in candidates:
        for variant in (candidate, _strip_trailing_commas(candidate)):
            try:
                parsed = json.loads(variant)
            except (ValueError, TypeError) as exc:
                errors.append(str(exc))
                continue
            if isinstance(parsed, dict):
                return parsed
            errors.append("JSON root was not an object")
    raise AnalysisValidationError("Reply did not contain a valid JSON object")


def _strip_trailing_commas(text: str) -> str:
    # Remove trailing commas outside strings (conservative, line-oriented regex).
    return re.sub(r",(\s*[}\]])", r"\1", text)


def validate_analysis_payload(
    payload: dict[str, Any],
    *,
    fallback_application: str = "",
) -> AnalysisResult:
    if not isinstance(payload, dict):
        raise AnalysisValidationError("JSON root must be an object")
    required_core = {"activity_category", "task_description", "activity_classification", "confidence"}
    missing = required_core - set(payload)
    if missing:
        raise AnalysisValidationError(f"Missing required fields: {', '.join(sorted(missing))}")
    classification = str(payload.get("activity_classification", "")).strip().lower()
    if classification not in ALLOWED_CLASSIFICATIONS:
        raise AnalysisValidationError(
            "activity_classification must be productive, neutral, distracting or uncertain"
        )
    normalised = dict(payload)
    normalised["activity_classification"] = classification
    if not str(normalised.get("activity_category", "")).strip():
        raise AnalysisValidationError("activity_category cannot be empty")
    if not str(normalised.get("application", "")).strip() and fallback_application:
        normalised["application"] = fallback_application
    if isinstance(normalised.get("sensitive_content_detected"), str):
        # Pydantic validator handles accepted string booleans and rejects others.
        pass
    try:
        model = _ScreenshotAnalysisModel.model_validate(normalised)
    except ValidationError as exc:
        summary = "; ".join(f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()[:4])
        raise AnalysisValidationError(summary) from exc
    if not model.sensitive_content_detected and not model.task_description:
        # An empty task with no sensitivity flag gives the analyst nothing to use.
        model.activity_category = model.activity_category or "Idle or Uncertain"
    return AnalysisResult(
        timestamp=model.timestamp,
        application=model.application,
        website=model.website,
        activity_category=model.activity_category,
        task_description=model.task_description,
        activity_classification=model.activity_classification,  # type: ignore[arg-type]
        confidence=model.confidence,
        visible_evidence=model.visible_evidence,
        possible_task=model.possible_task,
        observations=model.observations,
        recommendations=model.recommendations,
        sensitive_content_detected=model.sensitive_content_detected,
    )


def parse_analysis_response(raw_text: str, *, fallback_application: str = "") -> AnalysisResult:
    payload = extract_json_object(raw_text)
    return validate_analysis_payload(payload, fallback_application=fallback_application)
