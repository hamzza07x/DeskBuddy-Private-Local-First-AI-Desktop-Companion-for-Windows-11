"""Daily aggregation from stored analyses into evidence-based statistics."""

from __future__ import annotations

import logging
from collections import Counter
from datetime import date, datetime, timedelta
from typing import Any

from app.activity.activity_classifier import CLASSIFICATIONS, canonical_category
from app.activity.session_manager import CREDIT_CAP_SECONDS, SessionManager, _assign_credit
from app.database.database import Database
from app.utils.time_utils import day_bounds, format_duration, from_iso, now_local, to_iso

logger = logging.getLogger(__name__)


class ActivityAggregator:
    """Builds session/summary statistics; durations are always estimates.

    * Observations are captured screenshots (including perceptual duplicates,
      which still prove the same activity was on screen).
    * ``observed_seconds`` credits each observation with the gap to the next one,
      capped at 5 minutes, and the final observation with 60 seconds.
    * ``coverage_seconds`` is the elapsed span from the first observation to the
      end of the last credited observation. ``unknown_seconds`` is uncovered time
      inside that span, not time outside monitoring.
    """

    def __init__(self, db: Database, session_manager: SessionManager | None = None):
        self.db = db
        self.sessions = session_manager or SessionManager(db)

    def collect(self, day: date | str, *, rebuild_sessions: bool = True) -> dict[str, Any]:
        day_str = day.isoformat() if isinstance(day, date) else str(day)[:10]
        raw_observations = self.db.list_observations_for_day(day_str)
        observations = self.sessions.build_observations(raw_observations)
        _assign_credit(observations)
        if rebuild_sessions:
            rebuilt = self.sessions.rebuild_day(day_str)
            stored_sessions = self.db.list_sessions(day_str)
            extras = {
                (str(s["start_time"]), str(s["end_time"]), str(s.get("primary_application", ""))): s
                for s in rebuilt
            }
            for session in stored_sessions:
                key = (str(session["start_time"]), str(session["end_time"]), str(session.get("primary_application", "")))
                extra = extras.get(key)
                if extra:
                    for field in ("duplicate_observations", "unique_observations", "first_observed", "last_observed"):
                        session[field] = extra.get(field, 0 if field.endswith("observations") else "")
        else:
            stored_sessions = self.db.list_sessions(day_str) or self.sessions.group_observations(raw_observations)
        counts = self.db.day_counts(day_str)

        category_seconds: dict[str, float] = {}
        app_seconds: dict[str, float] = {}
        class_seconds: dict[str, float] = {}
        category_observations: Counter[str] = Counter()
        app_observations: Counter[str] = Counter()
        class_observations: Counter[str] = Counter()
        hourly: dict[int, dict[str, float]] = {}
        for obs in observations:
            credit = max(0.0, float(obs.credit_seconds))
            app_name = obs.application or obs.active_app or "Unknown"
            category_seconds[obs.category] = category_seconds.get(obs.category, 0.0) + credit
            app_seconds[app_name] = app_seconds.get(app_name, 0.0) + credit
            class_seconds[obs.classification] = class_seconds.get(obs.classification, 0.0) + credit
            category_observations[obs.category] += 1
            app_observations[app_name] += 1
            class_observations[obs.classification] += 1
            bucket = hourly.setdefault(obs.timestamp.hour, {})
            bucket[obs.category] = bucket.get(obs.category, 0.0) + credit

        observed_seconds = round(sum(max(0.0, o.credit_seconds) for o in observations), 1)
        if observations:
            coverage_start = observations[0].timestamp
            coverage_end = observations[-1].timestamp + timedelta(
                seconds=max(1.0, observations[-1].credit_seconds)
            )
            coverage_seconds = max(0.0, (coverage_end - coverage_start).total_seconds())
        else:
            coverage_start = None
            coverage_end = None
            coverage_seconds = 0.0
        unknown_seconds = max(0.0, coverage_seconds - observed_seconds)

        # Confidence statistics use unique model analyses (duplicates reuse an analysis).
        unique_obs = [o for o in observations if o.capture_status != "duplicate"]
        confidences = [o.confidence for o in unique_obs]
        mean_confidence = sum(confidences) / len(confidences) if confidences else 0.0
        low_confidence = sum(1 for o in unique_obs if o.confidence < 0.55)
        model_counts = Counter(o.model for o in observations if o.model)
        model_used = model_counts.most_common(1)[0][0] if model_counts else ""

        sensitive_count = int(counts.get("sensitive", 0))
        pending_count = int(counts.get("pending", 0)) + int(counts.get("analyzing", 0))
        failed_count = int(counts.get("failed", 0))
        expired_count = int(counts.get("expired", 0))
        skipped_total = int(counts.get("skipped", 0))

        def _minutes(mapping: dict[str, float]) -> dict[str, float]:
            return {
                key: round(value / 60.0, 2)
                for key, value in sorted(mapping.items(), key=lambda pair: (-pair[1], pair[0]))
                if value > 0
            }

        return {
            "summary_date": day_str,
            "generated_at": to_iso(now_local()),
            "counts": counts,
            "capture_count": int(counts.get("total", 0)),
            "analyzed_count": int(counts.get("analyzed", 0)),
            "duplicate_count": int(counts.get("duplicate", 0)),
            "skipped_count": skipped_total + int(counts.get("sensitive", 0)) + int(counts.get("expired", 0)),
            "sensitive_count": sensitive_count,
            "pending_count": pending_count,
            "failed_count": failed_count,
            "expired_count": expired_count,
            "observation_count": len(observations),
            "unique_analysis_count": len(unique_obs),
            "observed_seconds": observed_seconds,
            "observed_minutes": round(observed_seconds / 60.0, 2),
            "coverage_seconds": round(coverage_seconds, 1),
            "coverage_minutes": round(coverage_seconds / 60.0, 2),
            "unknown_seconds": round(unknown_seconds, 1),
            "unknown_minutes": round(unknown_seconds / 60.0, 2),
            "coverage_start": to_iso(coverage_start) if coverage_start else None,
            "coverage_end": to_iso(coverage_end) if coverage_end else None,
            "category_seconds": {k: round(v, 1) for k, v in category_seconds.items()},
            "app_seconds": {k: round(v, 1) for k, v in app_seconds.items()},
            "classification_seconds": {k: round(v, 1) for k, v in class_seconds.items()},
            "category_observations": dict(category_observations),
            "app_observations": dict(app_observations),
            "classification_observations": dict(class_observations),
            "category_distribution": _minutes(category_seconds),
            "app_distribution": _minutes(app_seconds),
            "classification_distribution": _minutes(class_seconds),
            "hourly_seconds": {
                str(hour): {cat: round(sec, 1) for cat, sec in sorted(bucket.items(), key=lambda p: -p[1])}
                for hour, bucket in sorted(hourly.items())
            },
            "mean_confidence": round(mean_confidence, 3),
            "low_confidence_count": low_confidence,
            "model_used": model_used,
            "observations": observations,
            "sessions": stored_sessions,
        }

    def persist(
        self,
        snapshot: dict[str, Any],
        analysis: dict[str, Any],
        recommendations: list[dict[str, Any]],
    ) -> int:
        """Save the daily summary + recommendations atomically enough for UI use."""
        day_str = snapshot["summary_date"]
        summary_payload = {
            "summary_date": day_str,
            "generated_at": snapshot.get("generated_at", to_iso(now_local())),
            "capture_count": snapshot["capture_count"],
            "analyzed_count": snapshot["analyzed_count"],
            "duplicate_count": snapshot["duplicate_count"],
            "skipped_count": snapshot["skipped_count"],
            "coverage_minutes": snapshot["coverage_minutes"],
            "observed_minutes": snapshot["observed_minutes"],
            "unknown_minutes": snapshot["unknown_minutes"],
            "category_distribution": snapshot["category_distribution"],
            "app_distribution": snapshot["app_distribution"],
            "classification_distribution": snapshot["classification_distribution"],
            "analysis": analysis,
            "data_confidence": snapshot["mean_confidence"],
            "model_used": snapshot["model_used"],
        }
        summary_id = self.db.save_daily_summary(summary_payload)
        self.db.replace_recommendations(day_str, recommendations)
        return summary_id

    @staticmethod
    def describe_snapshot(snapshot: dict[str, Any]) -> dict[str, str]:
        """Human-readable format helpers used by UI cards."""
        return {
            "observed": format_duration(snapshot.get("observed_seconds", 0)),
            "coverage": format_duration(snapshot.get("coverage_seconds", 0)),
            "unknown": format_duration(snapshot.get("unknown_seconds", 0)),
        }
