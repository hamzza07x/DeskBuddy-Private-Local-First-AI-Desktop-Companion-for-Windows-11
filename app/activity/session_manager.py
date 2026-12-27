"""Group analyzed observations into evidence-based activity sessions.

Durations are *estimates*: each observation is credited with the time until the
next observation, capped at ``CREDIT_CAP_SECONDS``. Observed evidence is always
kept separately (timestamps, screenshot counts and cited descriptions).
"""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from app.activity.activity_classifier import (
    CLASSIFICATIONS,
    canonical_category,
    related_categories,
)
from app.database.database import Database
from app.utils.text_similarity import shared_keywords, task_similarity, tokenize
from app.utils.time_utils import format_duration, from_iso, to_iso

logger = logging.getLogger(__name__)

SEGMENT_GAP_SECONDS = 300          # 5 minutes: observations further apart start a new segment
SESSION_MERGE_GAP_SECONDS = 900    # 15 minutes: related segments may still form one session
CREDIT_CAP_SECONDS = 300           # Never attribute more than 5 minutes to one observation
INITIAL_CREDIT_SECONDS = 60        # A lone observation is credited with one minute (estimated)
RELATED_TASK_THRESHOLD = 0.34

_STOP_TOKENS = {
    "the", "and", "with", "from", "that", "this", "into", "onto", "over", "under",
    "using", "user", "screen", "window", "visible", "appears", "showing", "shows",
    "displayed", "application", "page", "website", "open", "opened", "viewing",
    "working", "work", "task", "file", "documents", "document",
}


@dataclass(slots=True)
class Observation:
    screenshot_id: int
    captured_at: str
    timestamp: datetime
    active_app: str
    process_name: str
    window_title: str
    capture_status: str
    duplicate_of: int | None
    application: str
    website: str
    category: str
    task_description: str
    classification: str
    confidence: float
    evidence: list[str] = field(default_factory=list)
    observations: list[str] = field(default_factory=list)
    recommendations: list[str] = field(default_factory=list)
    credit_seconds: float = 0.0
    model: str = ""

    @property
    def text(self) -> str:
        return " ".join(
            part for part in (self.application, self.website, self.task_description, self.window_title[:120]) if part
        )


def _weighted_mode(values: list[tuple[str, float]], allowed: tuple[str, ...] | None = None) -> str:
    totals: dict[str, float] = {}
    for value, weight in values:
        if allowed is not None and value not in allowed:
            continue
        totals[value] = totals.get(value, 0.0) + max(0.01, weight)
    if not totals:
        return allowed[-1] if allowed else "Idle or Uncertain"
    return max(totals.items(), key=lambda pair: (pair[1], pair[0]))[0]


def _unique(items: list[str], limit: int = 6) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        cleaned = " ".join(str(item).split())
        key = cleaned.lower()
        if cleaned and key not in seen:
            seen.add(key)
            result.append(cleaned)
        if len(result) >= limit:
            break
    return result


def _meaningful_tokens(text: str) -> set[str]:
    return {token for token in tokenize(text) if token not in _STOP_TOKENS and len(token) > 2}


def task_related(left_text: str, right_text: str, threshold: float = RELATED_TASK_THRESHOLD) -> bool:
    """Shared-topic test that ignores generic UI words."""
    left = _meaningful_tokens(left_text)
    right = _meaningful_tokens(right_text)
    if not left or not right:
        return False
    overlap = len(left & right)
    if overlap == 0:
        return False
    jaccard = overlap / len(left | right)
    if jaccard >= 0.22:
        return True
    smaller = min(len(left), len(right))
    if smaller >= 2 and overlap / smaller >= 0.5:
        return True
    return task_similarity(" ".join(sorted(left)), " ".join(sorted(right))) >= threshold


@dataclass(slots=True)
class _Segment:
    observations: list[Observation] = field(default_factory=list)

    def add(self, obs: Observation) -> None:
        self.observations.append(obs)

    @property
    def start_dt(self) -> datetime:
        return self.observations[0].timestamp

    @property
    def last_dt(self) -> datetime:
        return self.observations[-1].timestamp

    @property
    def end_dt(self) -> datetime:
        last = self.observations[-1]
        return last.timestamp + timedelta(seconds=max(1.0, last.credit_seconds))

    def category(self) -> str:
        return _weighted_mode(
            [(obs.category, obs.credit_seconds) for obs in self.observations]
        )

    def classification(self) -> str:
        return _weighted_mode(
            [(obs.classification, obs.credit_seconds) for obs in self.observations],
            allowed=CLASSIFICATIONS,
        )

    def primary_app(self) -> str:
        return _weighted_mode(
            [(obs.application or obs.active_app or "Unknown", obs.credit_seconds) for obs in self.observations]
        )

    def representative_text(self) -> str:
        scored: list[tuple[float, str]] = []
        for obs in self.observations:
            text = obs.task_description.strip()
            if not text:
                continue
            scored.append((obs.confidence * (1.0 + min(len(text), 180) / 360.0), text))
        if not scored:
            return ""
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return scored[0][1]


def is_related(left_cat: str, left_app: str, left_text: str, right_cat: str, right_app: str, right_text: str) -> bool:
    left_cat = canonical_category(left_cat)
    right_cat = canonical_category(right_cat)
    left_app = (left_app or "").strip().lower()
    right_app = (right_app or "").strip().lower()
    if left_app and left_app == right_app:
        return True
    if task_related(left_text, right_text):
        return True
    if left_cat == right_cat:
        # Same category but completely different apps and no shared topic is only
        # weakly related; keep same-app runs together, allow related app switches
        # (e.g. browser research -> docs) when the coarse cluster matches.
        return True
    if related_categories(left_cat, right_cat):
        if shared_keywords(left_text, right_text):
            return True
        # Generic bridge: programming/research cluster etc. without any topic match
        # must not glue unrelated activities together.
        return False
    return False


def _assign_credit(observations: list[Observation]) -> None:
    for index, obs in enumerate(observations):
        if obs.capture_status == "duplicate":
            # Duplicate frames are real "still the same activity" observations, so
            # they receive normal credit like an analyzed frame.
            pass
        if index + 1 < len(observations):
            diff = (observations[index + 1].timestamp - obs.timestamp).total_seconds()
            obs.credit_seconds = float(min(CREDIT_CAP_SECONDS, max(0.0, diff)))
        else:
            obs.credit_seconds = float(INITIAL_CREDIT_SECONDS)


class SessionManager:
    def __init__(self, db: Database | None = None):
        self.db = db

    def build_observations(self, raw_observations: list[dict[str, Any]]) -> list[Observation]:
        result: list[Observation] = []
        for raw in raw_observations:
            try:
                timestamp = from_iso(str(raw["captured_at"]))
            except (KeyError, ValueError):
                continue
            analysis = raw.get("analysis") or {}
            evidence_raw = analysis.get("visible_evidence") or []
            observations_raw = analysis.get("observations") or []
            recommendations_raw = analysis.get("recommendations") or []
            category = canonical_category(str(analysis.get("activity_category") or "Idle or Uncertain"))
            classification = str(analysis.get("activity_classification") or "uncertain").lower()
            if classification not in CLASSIFICATIONS:
                classification = "uncertain"
            confidence = max(0.0, min(1.0, float(analysis.get("confidence") or 0.0)))
            if confidence < 0.55:
                classification = "uncertain"
            if category == "Idle or Uncertain":
                classification = "uncertain"
            result.append(
                Observation(
                    screenshot_id=int(raw.get("screenshot_id") or 0),
                    captured_at=str(raw["captured_at"]),
                    timestamp=timestamp,
                    active_app=str(raw.get("active_app") or ""),
                    process_name=str(raw.get("process_name") or ""),
                    window_title=str(raw.get("window_title") or ""),
                    capture_status=str(raw.get("capture_status") or "analyzed"),
                    duplicate_of=raw.get("duplicate_of"),
                    application=str(analysis.get("application") or raw.get("active_app") or "Unknown"),
                    website=str(analysis.get("website") or ""),
                    category=category,
                    task_description=str(analysis.get("task_description") or "").strip(),
                    classification=classification,
                    confidence=confidence,
                    evidence=[str(i) for i in evidence_raw if str(i).strip()],
                    observations=[str(i) for i in observations_raw if str(i).strip()],
                    recommendations=[str(i) for i in recommendations_raw if str(i).strip()],
                    model=str(analysis.get("model") or ""),
                )
            )
        # The SQL already orders by time; enforce it here for callers passing unsorted data.
        result.sort(key=lambda obs: (obs.timestamp, obs.screenshot_id))
        return result

    def _build_segments(self, observations: list[Observation]) -> list[_Segment]:
        segments: list[_Segment] = []
        for obs in observations:
            if not segments:
                segments.append(_Segment([obs]))
                continue
            current = segments[-1]
            previous = current.observations[-1]
            gap = (obs.timestamp - previous.timestamp).total_seconds()
            same_or_related = is_related(
                previous.category, previous.application or previous.active_app, previous.text,
                obs.category, obs.application or obs.active_app, obs.text,
            )
            if gap <= SEGMENT_GAP_SECONDS and same_or_related and gap >= 0:
                current.add(obs)
            else:
                segments.append(_Segment([obs]))
        return segments

    def _merge_segments(self, segments: list[_Segment]) -> list[list[_Segment]]:
        sessions: list[list[_Segment]] = []
        for segment in segments:
            if not sessions:
                sessions.append([segment])
                continue
            current = sessions[-1]
            last_segment = current[-1]
            gap = (segment.start_dt - last_segment.end_dt).total_seconds()
            if gap > SESSION_MERGE_GAP_SECONDS or gap < -60:
                sessions.append([segment])
                continue
            # Compare the new segment with the running session's members.
            related = False
            new_cat, new_app, new_text = segment.category(), segment.primary_app(), segment.representative_text()
            for existing in current:
                if is_related(
                    existing.category(), existing.primary_app(), existing.representative_text(),
                    new_cat, new_app, new_text,
                ):
                    related = True
                    break
            if related:
                current.append(segment)
            else:
                sessions.append([segment])
        return sessions

    @staticmethod
    def _session_payload(parts: list[_Segment]) -> dict[str, Any]:
        observations: list[Observation] = [obs for seg in parts for obs in seg.observations]
        if not observations:
            raise ValueError("Cannot build a session without observations")
        credits = [obs.credit_seconds for obs in observations]
        start_dt = observations[0].timestamp
        end_dt = observations[-1].timestamp + timedelta(seconds=max(1.0, observations[-1].credit_seconds))
        category = _weighted_mode([(obs.category, obs.credit_seconds) for obs in observations])
        classification = _weighted_mode(
            [(obs.classification, obs.credit_seconds) for obs in observations], allowed=CLASSIFICATIONS
        )
        if category == "Idle or Uncertain":
            classification = "uncertain"
        total_weight = sum(max(0.01, w) for w in credits) or 1.0
        confidence = sum(obs.confidence * max(0.01, w) for obs, w in zip(observations, credits)) / total_weight
        app_counts: Counter[str] = Counter()
        for obs, weight in zip(observations, credits):
            name = obs.application or obs.active_app or "Unknown"
            app_counts[name] += max(0.01, weight)
        applications = [name for name, _ in app_counts.most_common()]
        primary_application = applications[0] if applications else "Unknown"

        # Representative description comes from the strongest evidence in the session.
        scored = sorted(
            ((obs.confidence * (1.0 + min(len(obs.task_description), 180) / 360.0), obs.task_description)
             for obs in observations if obs.task_description),
            key=lambda pair: pair[0], reverse=True,
        )
        task_description = scored[0][1] if scored else ""
        evidence: list[str] = []
        for obs in observations:
            evidence.extend(obs.evidence[:2])
            if obs.task_description and obs.task_description not in evidence:
                evidence.append(obs.task_description)
        evidence = _unique(evidence, limit=8)

        segments_payload = []
        for seg in parts:
            seg_obs = seg.observations
            segments_payload.append({
                "start_time": to_iso(seg_obs[0].timestamp),
                "end_time": to_iso(seg_obs[-1].timestamp + timedelta(seconds=max(1.0, seg_obs[-1].credit_seconds))),
                "application": seg.primary_app(),
                "applications": _unique([o.application or o.active_app or "Unknown" for o in seg_obs], limit=6),
                "activity_category": seg.category(),
                "classification": seg.classification(),
                "task_description": seg.representative_text(),
                "screenshot_count": len(seg_obs),
                "observed_seconds": round(sum(o.credit_seconds for o in seg_obs), 1),
            })
        return {
            "start_time": to_iso(start_dt),
            "end_time": to_iso(end_dt),
            "primary_application": primary_application,
            "applications": applications[:8],
            "activity_category": category,
            "task_description": task_description,
            "classification": classification,
            "confidence": round(confidence, 3),
            "screenshot_count": len(observations),
            "observed_seconds": round(sum(credits), 1),
            "segments": segments_payload,
            "evidence": evidence,
            "screenshot_ids": [obs.screenshot_id for obs in observations if obs.screenshot_id],
            "first_observed": observations[0].captured_at,
            "last_observed": observations[-1].captured_at,
            "duplicate_observations": sum(1 for obs in observations if obs.capture_status == "duplicate"),
            "unique_observations": sum(1 for obs in observations if obs.capture_status != "duplicate"),
            "duration_is_estimate": True,
        }

    def group_observations(self, raw_observations: list[dict[str, Any]]) -> list[dict[str, Any]]:
        observations = self.build_observations(raw_observations)
        if not observations:
            return []
        _assign_credit(observations)
        segments = self._build_segments(observations)
        merged = self._merge_segments(segments)
        sessions = [self._session_payload(parts) for parts in merged]
        sessions.sort(key=lambda item: item["start_time"])
        return sessions

    def rebuild_day(self, day: str) -> list[dict[str, Any]]:
        """Recompute and persist sessions for one local date (YYYY-MM-DD)."""
        if self.db is None:
            raise RuntimeError("SessionManager.rebuild_day requires a Database")
        raw = self.db.list_observations_for_day(day)
        sessions = self.group_observations(raw)
        if sessions:
            self.db.replace_sessions(day, sessions)
        else:
            # Clear stale sessions when all captures were removed.
            self.db.replace_sessions(day, [])
        logger.info("Rebuilt %s session(s) for %s from %s observation(s)", len(sessions), day, len(raw))
        return sessions

    @staticmethod
    def session_human_duration(session: dict[str, Any]) -> str:
        return format_duration(session.get("observed_seconds", 0))
