"""Deterministic, evidence-grounded daily activity analysis (sections A–H).

No LLM is used here: the analysis is computed from stored screenshot
observations and session groupings. Every duration is clearly labelled as an
estimate; the text avoids praise, scores and claims that work was completed.
"""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from app.activity.activity_aggregator import ActivityAggregator
from app.activity.activity_classifier import CATEGORY_DESCRIPTIONS, canonical_category
from app.activity.session_manager import CREDIT_CAP_SECONDS, INITIAL_CREDIT_SECONDS, Observation
from app.core.configuration import AppSettings, GoalsSettings
from app.database.database import Database
from app.utils.text_similarity import shared_keywords
from app.utils.time_utils import format_duration, from_iso, now_local, to_iso

logger = logging.getLogger(__name__)


def _hhmm(iso_value: str | None) -> str:
    if not iso_value:
        return "—"
    try:
        return from_iso(iso_value).strftime("%H:%M")
    except ValueError:
        return str(iso_value)[11:16]


def _pct(part: float, total: float) -> float:
    if total <= 0:
        return 0.0
    return round(100.0 * part / total, 1)


def _plural(count: int, singular: str, plural: str | None = None) -> str:
    return f"{count} {singular if count == 1 else (plural or singular + 's')}"


@dataclass(slots=True)
class _SessionView:
    start: str
    end: str
    start_time: str
    end_time: str
    primary_application: str
    applications: list[str]
    category: str
    task_description: str
    classification: str
    confidence: float
    screenshot_count: int
    observed_seconds: float
    evidence: list[str]
    duplicate_observations: int
    unique_observations: int
    is_estimate: bool = True

    def label(self) -> str:
        duration = format_duration(self.observed_seconds)
        return f"{self.start_time}–{self.end_time} (about {duration} est.) · {self.primary_application} · {self.category}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "start_time": self.start, "end_time": self.end,
            "primary_application": self.primary_application, "applications": self.applications,
            "activity_category": self.category, "task_description": self.task_description,
            "classification": self.classification, "confidence": self.confidence,
            "screenshot_count": self.screenshot_count, "observed_seconds": self.observed_seconds,
            "evidence": self.evidence, "duplicate_observations": self.duplicate_observations,
            "unique_observations": self.unique_observations,
        }


class DailyAnalyzer:
    def __init__(
        self,
        db: Database,
        settings_provider: Any | None = None,
        aggregator: ActivityAggregator | None = None,
    ):
        self.db = db
        self.aggregator = aggregator or ActivityAggregator(db)
        self._settings_provider = settings_provider

    def _settings(self) -> AppSettings:
        if callable(self._settings_provider):
            try:
                return self._settings_provider()
            except Exception:
                logger.debug("Settings provider failed in analyzer", exc_info=True)
        return AppSettings()

    # ------------------------------------------------------------------ public API
    def analyze_day(self, day: date | str, *, persist: bool = True) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
        snapshot = self.aggregator.collect(day, rebuild_sessions=True)
        settings = self._settings()
        analysis, recommendations = self.build_analysis(snapshot, settings)
        if persist:
            self.aggregator.persist(snapshot, analysis, recommendations)
        return snapshot, analysis, recommendations

    def refresh_if_changed(self, day: date | str) -> bool:
        """Recompute the stored summary when capture counts changed since last analysis."""
        day_str = day.isoformat() if isinstance(day, date) else str(day)[:10]
        existing = self.db.get_daily_summary(day_str)
        counts = self.db.day_counts(day_str)
        if existing is None:
            self.analyze_day(day_str, persist=True)
            return True
        analysis = existing.get("analysis") or {}
        stored_counts = analysis.get("counts") or {}
        keys = ("total", "analyzed", "duplicate", "pending", "analyzing", "failed", "skipped", "expired", "sensitive")
        changed = any(int(stored_counts.get(key, 0)) != int(counts.get(key, 0)) for key in keys)
        if changed:
            self.analyze_day(day_str, persist=True)
        return changed

    # ------------------------------------------------------------------ analysis builder
    def build_analysis(
        self, snapshot: dict[str, Any], settings: AppSettings | None = None
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        settings = settings or AppSettings()
        day = snapshot["summary_date"]
        observations: list[Observation] = snapshot["observations"]
        sessions = self._session_views(snapshot["sessions"])
        counts = snapshot["counts"]
        observed = float(snapshot["observed_seconds"])
        coverage = float(snapshot["coverage_seconds"])
        unknown = float(snapshot["unknown_seconds"])

        sections = [
            self._section_a(snapshot, sessions),
            self._section_b(snapshot, sessions),
            self._section_c(snapshot),
            self._section_d(snapshot, sessions),
            self._section_e(snapshot, sessions, observations),
            self._section_f(snapshot, sessions, settings.goals),
            self._section_g(snapshot, sessions, observations),
        ]
        recommendations = self._recommendations(snapshot, sessions, settings, observations)
        sections.append(self._section_h(snapshot, recommendations, settings))

        quality = {
            "mean_model_confidence": snapshot["mean_confidence"],
            "unique_analysis_count": snapshot["unique_analysis_count"],
            "low_confidence_count": snapshot["low_confidence_count"],
            "model_used": snapshot["model_used"] or "no model analysis available",
            "pending_count": snapshot["pending_count"],
            "failed_count": snapshot["failed_count"],
            "expired_count": snapshot["expired_count"],
            "sensitive_count": snapshot["sensitive_count"],
            "coverage_is_estimate": True,
            "duration_method": (
                "Each observation is credited with the time until the next observation, capped at "
                f"{CREDIT_CAP_SECONDS // 60} minutes; the final observation is credited with "
                f"{INITIAL_CREDIT_SECONDS} seconds. These durations are estimates, not measured "
                "active time. Observation counts and timestamps are directly recorded evidence."
            ),
        }
        analysis: dict[str, Any] = {
            "report_date": day,
            "generated_at": snapshot["generated_at"],
            "generated_by": "deterministic evidence-based analyzer",
            "executive_summary": sections[0]["paragraphs"][0] if sections[0]["paragraphs"] else self._empty_summary(snapshot),
            "counts": dict(counts),
            "quality": quality,
            "sections": sections,
            "recommendations": [
                {k: v for k, v in rec.items()} for rec in recommendations
            ],
            "limitations": self._limitations(snapshot),
            "coverage": {
                "start": snapshot.get("coverage_start"),
                "end": snapshot.get("coverage_end"),
                "coverage_seconds": coverage,
                "observed_seconds": observed,
                "unknown_seconds": unknown,
                "method": "estimates from observation cadence; not continuous screen recording",
            },
        }
        return analysis, recommendations

    @staticmethod
    def _session_views(raw_sessions: list[dict[str, Any]]) -> list[_SessionView]:
        views: list[_SessionView] = []
        for s in raw_sessions:
            views.append(
                _SessionView(
                    start=s["start_time"], end=s["end_time"],
                    start_time=_hhmm(s["start_time"]), end_time=_hhmm(s["end_time"]),
                    primary_application=s.get("primary_application") or "Unknown",
                    applications=list(s.get("applications") or []),
                    category=canonical_category(s.get("activity_category") or ""),
                    task_description=s.get("task_description") or "",
                    classification=s.get("classification") or "uncertain",
                    confidence=float(s.get("confidence") or 0.0),
                    screenshot_count=int(s.get("screenshot_count") or 0),
                    observed_seconds=float(s.get("observed_seconds") or 0.0),
                    evidence=list(s.get("evidence") or []),
                    duplicate_observations=int(s.get("duplicate_observations") or 0),
                    unique_observations=int(s.get("unique_observations") or s.get("screenshot_count") or 0),
                )
            )
        return views

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _empty_summary(snapshot: dict[str, Any]) -> str:
        return (
            f"No analyzed activity was recorded for {snapshot['summary_date']}. "
            "DeskBuddy does not infer activity on days without observations."
        )

    @staticmethod
    def _top_items(mapping: dict[str, float], total: float, limit: int = 4) -> list[tuple[str, float, float]]:
        return [
            (name, value, _pct(value, total))
            for name, value in list(mapping.items())[:limit]
        ]

    # ------------------------------------------------------------------ sections
    def _section_a(self, snapshot: dict[str, Any], sessions: list[_SessionView]) -> dict[str, Any]:
        day = snapshot["summary_date"]
        observed = float(snapshot["observed_seconds"])
        coverage = float(snapshot["coverage_seconds"])
        unknown = float(snapshot["unknown_seconds"])
        counts = snapshot["counts"]
        facts = [
            {"label": "Screenshots recorded", "value": str(snapshot["capture_count"])},
            {"label": "Analyzed locally", "value": str(snapshot["analyzed_count"])},
            {"label": "Duplicate frames (same screen)", "value": str(snapshot["duplicate_count"])},
            {"label": "Observed period", "value": f"{_hhmm(snapshot.get('coverage_start'))}–{_hhmm(snapshot.get('coverage_end'))}" if snapshot.get("coverage_start") else "No observations"},
            {"label": "Estimated observed time", "value": format_duration(observed)},
            {"label": "Uncovered time in window (est.)", "value": format_duration(unknown)},
            {"label": "Activity sessions", "value": str(len(sessions))},
            {"label": "Model analyses", "value": str(snapshot["unique_analysis_count"])},
        ]
        paragraphs: list[str] = []
        bullets: list[str] = []
        if not snapshot["observation_count"]:
            paragraph = self._empty_summary(snapshot)
            paragraphs.append(paragraph)
            if snapshot["capture_count"]:
                bullets.append(
                    f"{snapshot['capture_count']} capture record(s) exist, but none had a usable local analysis "
                    f"(pending: {snapshot['pending_count']}, failed: {snapshot['failed_count']}, expired: {snapshot['expired_count']}, "
                    f"sensitive/withheld: {snapshot['sensitive_count']}, skipped: {counts.get('skipped', 0)})."
                )
            else:
                bullets.append("No screenshots were captured for this date. Monitoring may have been paused, outside schedule, or the app was not running.")
            return {"id": "A", "title": "Executive Summary", "paragraphs": paragraphs, "bullets": bullets, "facts": facts}

        top_categories = self._top_items(snapshot["category_distribution"], snapshot["observed_minutes"], limit=3)
        top_apps = self._top_items(snapshot["app_distribution"], snapshot["observed_minutes"], limit=3)
        cat_text = ", ".join(f"{name} (~{value:.0f} min est., {pct:.0f}%)" for name, value, pct in top_categories) or "no category data"
        app_text = ", ".join(f"{name} (~{value:.0f} min est.)" for name, value, _ in top_apps) or "no application data"
        paragraph = (
            f"On {day}, DeskBuddy recorded {_plural(snapshot['capture_count'], 'screenshot')} "
            f"({snapshot['analyzed_count']} analyzed locally, {snapshot['duplicate_count']} near-identical duplicates) "
            f"across {_plural(len(sessions), 'grouped session')}. The observed window runs from "
            f"{_hhmm(snapshot.get('coverage_start'))} to about {_hhmm(snapshot.get('coverage_end'))}, with an estimated "
            f"{format_duration(observed)} of observed activity and {format_duration(unknown)} not covered by observations. "
            f"The largest estimated categories were {cat_text}. Most represented applications: {app_text}."
        )
        paragraphs.append(paragraph)
        longest = max(sessions, key=lambda s: s.observed_seconds)
        bullets.append(
            f"Longest grouped session: {longest.start_time}–{longest.end_time} (about {format_duration(longest.observed_seconds)} est.) "
            f"in {longest.primary_application} ({longest.category}), supported by {_plural(longest.screenshot_count, 'observation')}."
        )
        if snapshot["skipped_count"] or snapshot["pending_count"] or snapshot["failed_count"] or snapshot["sensitive_count"]:
            bullets.append(
                "Not included in activity estimates: "
                f"{counts.get('skipped', 0)} skipped, {snapshot['pending_count']} awaiting analysis, "
                f"{snapshot['failed_count']} failed, {snapshot['sensitive_count']} sensitive/withheld, {snapshot['expired_count']} expired."
            )
        bullets.append(
            "All durations in this report are estimates derived from screenshot cadence; they are not stopwatch measurements. "
            "A task description reflects what was visible, not proof that a task was completed."
        )
        return {"id": "A", "title": "Executive Summary", "paragraphs": paragraphs, "bullets": bullets, "facts": facts}

    def _section_b(self, snapshot: dict[str, Any], sessions: list[_SessionView]) -> dict[str, Any]:
        if not sessions:
            return {
                "id": "B", "title": "Activity Timeline & Session Evidence",
                "paragraphs": ["No session could be formed because there were no analyzed observations."],
                "bullets": [],
            }
        paragraphs = [
            f"{_plural(len(sessions), 'session')} were grouped from consecutive observations. A session joins observations "
            "that are close in time and related by application, category or shared task keywords. "
            "Start and end times mark the first and last credited observation, so end times are estimates."
        ]
        bullets = []
        for session in sessions:
            line = (
                f"{session.start_time}–{session.end_time} (≈{format_duration(session.observed_seconds)} est.) — "
                f"{session.primary_application} · {session.category} · {session.classification} · "
                f"{_plural(session.screenshot_count, 'observation')} "
                f"({session.unique_observations} unique, {session.duplicate_observations} duplicate)"
            )
            if session.task_description:
                line += f". Visible task: {session.task_description}"
            if len(session.applications) > 1:
                line += f". Applications: {', '.join(session.applications[:5])}"
            if session.evidence:
                line += f". Evidence: {'; '.join(session.evidence[:2])}"
            bullets.append(line)
        return {
            "id": "B", "title": "Activity Timeline & Session Evidence",
            "paragraphs": paragraphs, "bullets": bullets,
        }

    def _section_c(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        total = float(snapshot["observed_seconds"])
        categories = snapshot["category_distribution"]
        apps = snapshot["app_distribution"]
        category_obs = snapshot.get("category_observations") or {}
        app_obs = snapshot.get("app_observations") or {}
        paragraphs: list[str] = []
        bullets: list[str] = []
        if not categories:
            paragraphs.append("No category or application data is available for this date.")
        else:
            paragraphs.append(
                "Shares are calculated against estimated observed time (not against the whole day). "
                "A category describes the kind of visible activity, not its value."
            )
            for name, minutes in categories.items():
                seconds = minutes * 60.0
                description = CATEGORY_DESCRIPTIONS.get(name, "")
                bullets.append(
                    f"{name}: ~{minutes:.1f} min est. ({_pct(seconds, total):.0f}% of observed estimate), "
                    f"{_plural(int(category_obs.get(name, 0)), 'observation')}"
                    + (f" — {description}" if description else "")
                )
        app_bullets = []
        for name, minutes in list(apps.items())[:10]:
            app_bullets.append(
                f"{name}: ~{minutes:.1f} min est. ({_pct(minutes * 60.0, total):.0f}%), "
                f"{_plural(int(app_obs.get(name, 0)), 'observation')}"
            )
        return {
            "id": "C", "title": "Category & Application Breakdown",
            "paragraphs": paragraphs, "bullets": bullets,
            "app_bullets": app_bullets,
        }

    def _section_d(self, snapshot: dict[str, Any], sessions: list[_SessionView]) -> dict[str, Any]:
        total = float(snapshot["observed_seconds"])
        distribution = snapshot["classification_distribution"]
        obs_dist = snapshot.get("classification_observations") or {}
        paragraphs = [
            "Productive, neutral, distracting and uncertain labels are judgements produced by the local model and "
            "constrained by DeskBuddy's confidence rules (confidence below 0.55 is always treated as uncertain). "
            "They are not objective measures of the value of your time, and DeskBuddy does not compute a productivity score."
        ]
        bullets = []
        for key in ("productive", "neutral", "distracting", "uncertain"):
            minutes = float(distribution.get(key, 0.0))
            seconds = minutes * 60.0
            bullets.append(
                f"{key.capitalize()}: ~{minutes:.1f} min est. ({_pct(seconds, total):.0f}%), "
                f"{_plural(int(obs_dist.get(key, 0)), 'observation')}"
            )
        examples = []
        for label in ("productive", "neutral", "distracting", "uncertain"):
            matches = [s for s in sessions if s.classification == label]
            if matches:
                sample = max(matches, key=lambda s: s.observed_seconds)
                examples.append(
                    f"{label.capitalize()} example: {sample.start_time}–{sample.end_time} in {sample.primary_application} "
                    f"({sample.category}) — {sample.task_description or 'no description'} "
                    f"[confidence {sample.confidence:.2f}, ≈{format_duration(sample.observed_seconds)} est.]"
                )
        return {
            "id": "D", "title": "Productivity Classification Analysis",
            "paragraphs": paragraphs, "bullets": bullets, "examples": examples,
        }

    def _section_e(
        self,
        snapshot: dict[str, Any],
        sessions: list[_SessionView],
        observations: list[Observation],
    ) -> dict[str, Any]:
        paragraphs = [
            "These patterns describe continuity of observed sessions. They are derived from estimated durations and "
            "application changes, not from an attention tracker."
        ]
        bullets: list[str] = []
        if not sessions:
            bullets.append("No sessions were available for pattern analysis.")
        else:
            total_obs = sum(s.screenshot_count for s in sessions) or 1
            avg = sum(s.observed_seconds for s in sessions) / len(sessions)
            longest = max(sessions, key=lambda s: s.observed_seconds)
            blocks_25 = [s for s in sessions if s.observed_seconds >= 25 * 60]
            blocks_45 = [s for s in sessions if s.observed_seconds >= 45 * 60]
            bullets.append(
                f"Longest continuous observed session: {longest.start_time}–{longest.end_time}, about "
                f"{format_duration(longest.observed_seconds)} est., {longest.primary_application} / {longest.category}."
            )
            bullets.append(
                f"Average grouped session length: about {format_duration(avg)} est. across {_plural(len(sessions), 'session')}."
            )
            bullets.append(
                f"Sessions lasting at least 25 minutes (est.): {len(blocks_25)}; at least 45 minutes (est.): {len(blocks_45)}. "
                "Window-filling gaps still count as uncovered time, so these are lower-bound estimates of sustained blocks."
            )
            # Application transitions across consecutive sessions / observations.
            app_switches = 0
            for left, right in zip(observations, observations[1:]):
                if (left.application or left.active_app) != (right.application or right.active_app):
                    app_switches += 1
            bullets.append(
                f"Foreground application changed between {app_switches} of {max(0, len(observations) - 1)} consecutive observation pairs "
                f"({_pct(app_switches, max(1, len(observations) - 1)):.0f}%)."
            )
            hourly = snapshot.get("hourly_seconds") or {}
            if hourly:
                best_hour, best_seconds = max(
                    ((int(h), sum(v.values())) for h, v in hourly.items()), key=lambda pair: pair[1]
                )
                bullets.append(
                    f"Hour with the most estimated observed activity: {best_hour:02d}:00–{(best_hour + 1) % 24:02d}:00 "
                    f"(~{best_seconds / 60.0:.1f} min est.)."
                )
        return {"id": "E", "title": "Focus & Work Pattern Analysis", "paragraphs": paragraphs, "bullets": bullets}

    def _section_f(
        self, snapshot: dict[str, Any], sessions: list[_SessionView], goals: GoalsSettings
    ) -> dict[str, Any]:
        learning_categories = {"Computer Science Learning", "University Work", "Reading", "Research", "Programming"}
        learning_sessions = [s for s in sessions if s.category in learning_categories]
        paragraphs = [
            "Learning and skill signals are inferred only when sessions fall into learning-related categories. "
            "DeskBuddy cannot verify understanding, progress or completion."
        ]
        bullets: list[str] = []
        if learning_sessions:
            seconds = sum(s.observed_seconds for s in learning_sessions)
            by_cat: Counter[str] = Counter()
            for s in learning_sessions:
                by_cat[s.category] += s.observed_seconds
            breakdown = ", ".join(
                f"{cat} ≈{format_duration(sec)} est." for cat, sec in by_cat.most_common()
            )
            bullets.append(
                f"{_plural(len(learning_sessions), 'session')} fell into learning-related categories, totaling about "
                f"{format_duration(seconds)} est. ({breakdown})."
            )
            for s in learning_sessions[:4]:
                topic = f" — visible topic: {s.task_description}" if s.task_description else ""
                bullets.append(
                    f"{s.start_time}–{s.end_time} · {s.primary_application} · {s.category}{topic} "
                    f"(≈{format_duration(s.observed_seconds)} est., confidence {s.confidence:.2f})."
                )
        else:
            bullets.append("No session was classified into a learning-related category today.")

        focus_topics = list(goals.focus_topics or [])
        goal_items = list(goals.goals or [])
        evidence_text = " ".join(
            [s.task_description + " " + " ".join(s.evidence) + " " + " ".join(s.applications) for s in sessions]
        )
        if focus_topics or goal_items:
            matches = []
            for topic in focus_topics + goal_items:
                overlap = shared_keywords(topic, evidence_text)
                if overlap:
                    matches.append(f"“{topic}” shares visible keywords: {', '.join(overlap[:5])}")
            if matches:
                bullets.extend(matches[:6])
            else:
                bullets.append(
                    "None of the configured goals or focus topics shared visible keywords with today's analyses. "
                    "This keyword check is approximate and cannot prove that no progress was made."
                )
        else:
            bullets.append("No goals or focus topics are configured in Settings, so goal alignment was not evaluated.")
        return {"id": "F", "title": "Learning & Skill Development Analysis", "paragraphs": paragraphs, "bullets": bullets}

    def _section_g(
        self,
        snapshot: dict[str, Any],
        sessions: list[_SessionView],
        observations: list[Observation],
    ) -> dict[str, Any]:
        paragraphs = [
            "Interruptions are inferred from app changes and gaps between observations. A gap can also mean "
            "monitoring was paused, the schedule ended, the screen was locked, an excluded app was open, or the PC was asleep."
        ]
        bullets: list[str] = []
        distracting = [s for s in sessions if s.classification == "distracting"]
        distracting_seconds = sum(s.observed_seconds for s in distracting)
        bullets.append(
            f"Distracting-classified sessions: {len(distracting)} totaling about {format_duration(distracting_seconds)} est. "
            f"({_pct(distracting_seconds, float(snapshot['observed_seconds'])):.0f}% of estimated observed time). "
            "This label is a model judgement, not a rule violation."
        )
        for s in sorted(distracting, key=lambda x: x.observed_seconds, reverse=True)[:4]:
            bullets.append(
                f"{s.start_time}–{s.end_time} · {s.primary_application} · {s.category} · ≈{format_duration(s.observed_seconds)} est."
                + (f" — {s.task_description}" if s.task_description else "")
            )
        # Gaps between observations larger than the credit cap.
        gaps: list[tuple[datetime, datetime, float]] = []
        for left, right in zip(observations, observations[1:]):
            gap = (right.timestamp - left.timestamp).total_seconds()
            if gap > CREDIT_CAP_SECONDS:
                gaps.append((left.timestamp, right.timestamp, gap))
        if gaps:
            bullets.append(
                f"{_plural(len(gaps), 'uncovered gap')} longer than {CREDIT_CAP_SECONDS // 60} minutes were found between observations, "
                f"totaling about {format_duration(sum(g[2] for g in gaps))}. During gaps no activity is claimed."
            )
            for start_dt, end_dt, gap in sorted(gaps, key=lambda g: g[2], reverse=True)[:3]:
                bullets.append(
                    f"Gap: {start_dt.strftime('%H:%M')}–{end_dt.strftime('%H:%M')} (~{format_duration(gap)}); reason not recorded."
                )
        else:
            bullets.append("No gap longer than the 5-minute observation credit appeared between analyzed observations.")
        multi_app = [s for s in sessions if len(s.applications) > 1]
        bullets.append(
            f"Cross-application sessions: {len(multi_app)}. "
            + (" They are listed in Section B with every application involved." if multi_app else " Every session used one application.")
        )
        if snapshot["sensitive_count"]:
            bullets.append(
                f"{snapshot['sensitive_count']} capture(s) were flagged as sensitive; their raw files were purged and no details are included."
            )
        return {"id": "G", "title": "Distractions, Interruptions & Context Switches", "paragraphs": paragraphs, "bullets": bullets}

    # ------------------------------------------------------------------ recommendations
    def _recommendations(
        self,
        snapshot: dict[str, Any],
        sessions: list[_SessionView],
        settings: AppSettings,
        observations: list[Observation],
    ) -> list[dict[str, Any]]:
        recs: list[dict[str, Any]] = []
        observed = float(snapshot["observed_seconds"])
        coverage = float(snapshot["coverage_seconds"])
        unknown = float(snapshot["unknown_seconds"])

        if not snapshot["observation_count"]:
            if snapshot["pending_count"]:
                recs.append({
                    "category": "ai_setup", "text": "Finish local model setup or wait for pending analyses before relying on today's summary.",
                    "rationale": f"{snapshot['pending_count']} capture(s) are still awaiting local analysis.",
                    "evidence": [f"pending={snapshot['pending_count']}"], "confidence": 0.9,
                })
            else:
                recs.append({
                    "category": "monitoring", "text": "If you expected activity today, check that monitoring is enabled and inside your schedule.",
                    "rationale": "No analyzed observations were stored for this date.",
                    "evidence": [f"captures={snapshot['capture_count']}"], "confidence": 0.8,
                })
            return recs

        # 1. Coverage quality.
        if coverage > 0 and unknown / coverage >= 0.35:
            recs.append({
                "category": "coverage",
                "text": "Review monitoring coverage if the gaps are unexpected: check pause state, schedule hours, exclusions and whether the PC slept.",
                "rationale": f"About {format_duration(unknown)} ({_pct(unknown, coverage):.0f}%) of the observed window was not covered by any observation.",
                "evidence": [f"coverage={format_duration(coverage)} est.", f"uncovered={format_duration(unknown)}"],
                "confidence": 0.75,
            })

        # 2. Dominant category alignment with focus topics/goals.
        cats = snapshot["category_distribution"]
        if cats:
            top_cat, top_min = next(iter(cats.items()))
            recs.append({
                "category": "awareness",
                "text": f"Decide whether the time in {top_cat} matched your priorities for today; it was the largest estimated category.",
                "rationale": f"About {top_min:.0f} minutes (est.) or {_pct(top_min * 60, observed):.0f}% of estimated observed time fell in {top_cat}.",
                "evidence": [f"{top_cat}={top_min:.1f} min est."], "confidence": 0.7,
            })
            if top_cat in {"Social Media", "Entertainment", "General Browsing"} and _pct(top_min * 60, observed) >= 30:
                recs.append({
                    "category": "focus",
                    "text": "Consider a deliberate boundary (a timer or a defined break) around non-task browsing or entertainment if it displaced planned work.",
                    "rationale": f"{top_cat} represented {_pct(top_min * 60, observed):.0f}% of estimated observed time; this is an observation, not a judgement.",
                    "evidence": [f"{top_cat}={top_min:.1f} min est."], "confidence": 0.65,
                })

        # 3. Context switching.
        if len(observations) >= 6:
            switches = sum(
                1 for left, right in zip(observations, observations[1:])
                if (left.application or left.active_app) != (right.application or right.active_app)
            )
            switch_ratio = switches / max(1, len(observations) - 1)
            if switch_ratio >= 0.35 and len(sessions) >= 4:
                recs.append({
                    "category": "focus",
                    "text": "Try grouping similar small tasks (messages, admin, lookups) into one block to reduce app switching.",
                    "rationale": f"Foreground applications changed in {_pct(switches, len(observations) - 1):.0f}% of consecutive observation pairs across {len(sessions)} sessions.",
                    "evidence": [f"app_changes={switches}/{len(observations) - 1}"], "confidence": 0.65,
                })

        # 4. Low confidence / model quality.
        if snapshot["unique_analysis_count"] >= 3:
            low_ratio = snapshot["low_confidence_count"] / max(1, snapshot["unique_analysis_count"])
            if low_ratio >= 0.3:
                recs.append({
                    "category": "data_quality",
                    "text": "Review a few captures manually or try the larger Qwen3-VL 4B Instruct model if your PC has RAM headroom; many descriptions were low-confidence.",
                    "rationale": f"{snapshot['low_confidence_count']} of {snapshot['unique_analysis_count']} unique analyses had confidence below 0.55.",
                    "evidence": [f"low_confidence={snapshot['low_confidence_count']}/{snapshot['unique_analysis_count']}"],
                    "confidence": 0.8,
                })

        # 5. Failures / pending.
        if snapshot["failed_count"]:
            recs.append({
                "category": "data_quality",
                "text": "Check the error log and Ollama status; some captures could not be analyzed after retries.",
                "rationale": f"{snapshot['failed_count']} capture(s) failed analysis and are excluded from activity estimates.",
                "evidence": [f"failed={snapshot['failed_count']}"], "confidence": 0.85,
            })
        if snapshot["pending_count"]:
            recs.append({
                "category": "data_quality",
                "text": "Allow the local analysis queue to finish before treating this report as complete.",
                "rationale": f"{snapshot['pending_count']} capture(s) are still pending or analyzing.",
                "evidence": [f"pending={snapshot['pending_count']}"], "confidence": 0.8,
            })

        # 6. Learning evidence.
        learning = [s for s in sessions if s.category in {"Computer Science Learning", "University Work", "Reading", "Research"}]
        if learning:
            recs.append({
                "category": "learning",
                "text": "Capture one concrete next step or open question from the learning/research sessions while the context is fresh.",
                "rationale": f"{len(learning)} session(s) involved learning, reading or research; notes make follow-up easier.",
                "evidence": [f"{s.category} at {s.start_time}" for s in learning[:3]], "confidence": 0.6,
            })

        # 7. Goal alignment hints.
        if settings.goals.focus_topics or settings.goals.goals:
            evidence_text = " ".join(s.task_description + " " + " ".join(s.evidence) for s in sessions)
            matched = [topic for topic in settings.goals.focus_topics + settings.goals.goals if shared_keywords(topic, evidence_text)]
            if matched:
                recs.append({
                    "category": "goals",
                    "text": "Note any progress or blockers tied to today's focus topics while the evidence is available.",
                    "rationale": "Visible keywords overlapped with: " + "; ".join(matched[:3]),
                    "evidence": matched[:3], "confidence": 0.55,
                })
            else:
                recs.append({
                    "category": "goals",
                    "text": "Compare today's sessions with your stated focus topics and decide whether an explicit time block is needed tomorrow.",
                    "rationale": "No configured goal keyword appeared in today's visible descriptions; keyword matching is approximate.",
                    "evidence": ["no keyword overlap"], "confidence": 0.55,
                })

        # 8. Break suggestion after long estimated stretch.
        if sessions:
            longest = max(sessions, key=lambda s: s.observed_seconds)
            if longest.observed_seconds >= 45 * 60:
                recs.append({
                    "category": "wellbeing",
                    "text": "Plan a short screen break after long stretches; the longest session ran for nearly an hour of estimated time.",
                    "rationale": f"The session from {longest.start_time} to {longest.end_time} in {longest.primary_application} had about {format_duration(longest.observed_seconds)} est. of continuous context.",
                    "evidence": [longest.label()], "confidence": 0.6,
                })
        return recs[:8]

    def _section_h(
        self,
        snapshot: dict[str, Any],
        recommendations: list[dict[str, Any]],
        settings: AppSettings,
    ) -> dict[str, Any]:
        paragraphs = [
            "These suggestions are generated by deterministic rules from the observed evidence above. "
            "They are optional prompts for reflection, not instructions or performance judgements."
        ]
        bullets = []
        for index, rec in enumerate(recommendations, start=1):
            bullets.append(
                f"{index}. {rec['text']} Rationale: {rec['rationale']} "
                f"(basis: {'; '.join(rec.get('evidence', [])[:2]) or 'session summary'}; confidence {rec.get('confidence', 0.0):.2f})"
            )
        quality_bullets = self._limitations(snapshot)
        return {
            "id": "H", "title": "Recommendations & Next Steps",
            "paragraphs": paragraphs, "bullets": bullets, "limitation_bullets": quality_bullets,
        }

    def _limitations(self, snapshot: dict[str, Any]) -> list[str]:
        limits = [
            "Durations and category shares are estimates from periodic screenshots, not continuous tracking. "
            f"Each observation is credited with at most {CREDIT_CAP_SECONDS // 60} minutes.",
            "A visible task description is evidence of what appeared on screen; it does not verify that work was completed or correct.",
            "Productivity labels are local-model judgements and may be wrong, especially when confidence is low.",
            "Coverage gaps can come from paused monitoring, schedules, excluded apps/titles, lock screen, sleep, or failures; reasons are not always recorded.",
            "Screenshots are taken only while monitoring is enabled and are processed locally. Reports and emails contain text summaries only — never screenshot images or raw screen content.",
        ]
        if snapshot["sensitive_count"]:
            limits.append(f"{snapshot['sensitive_count']} sensitive capture(s) were permanently purged and are excluded from details.")
        if snapshot["pending_count"] or snapshot["failed_count"] or snapshot["expired_count"]:
            limits.append(
                f"Unfinished captures excluded from estimates: {snapshot['pending_count']} pending, "
                f"{snapshot['failed_count']} failed, {snapshot['expired_count']} expired."
            )
        return limits
