"""Canonical activity vocabulary and evidence-preserving enrichment rules."""

from __future__ import annotations

import re
from typing import Any

from app.database.models import AnalysisResult
from app.utils.time_utils import now_local, to_iso

CANONICAL_CATEGORIES: tuple[str, ...] = (
    "Programming",
    "Software Development",
    "Computer Science Learning",
    "Research",
    "Reading",
    "Writing",
    "University Work",
    "Project Development",
    "Design",
    "Content Creation",
    "Communication",
    "Administration",
    "Entertainment",
    "Social Media",
    "General Browsing",
    "Idle or Uncertain",
)

CLASSIFICATIONS: tuple[str, ...] = ("productive", "neutral", "distracting", "uncertain")

CATEGORY_DESCRIPTIONS: dict[str, str] = {
    "Programming": "Writing, debugging or running code",
    "Software Development": "Engineering work across tools, repositories and documentation",
    "Computer Science Learning": "Studying computing concepts, courses or exercises",
    "Research": "Searching for, comparing and collecting information",
    "Reading": "Reading articles, documentation, books or papers",
    "Writing": "Drafting or editing text",
    "University Work": "Coursework, assignments, lecture material or study",
    "Project Development": "Planning and building a multi-step project",
    "Design": "Visual, interface or product design work",
    "Content Creation": "Producing media, slides, posts or creative output",
    "Communication": "Reading or writing messages and collaborative conversation",
    "Administration": "Files, calendars, forms, settings and organisation",
    "Entertainment": "Videos, games, music or leisure reading",
    "Social Media": "Social feeds and community platforms",
    "General Browsing": "Undirected web browsing without a clear task",
    "Idle or Uncertain": "Little visible activity or not enough evidence to classify",
}

# Coarse clusters used only to decide whether an application switch may still
# belong to one continuous task. This is not a productivity ranking.
RELATED_CATEGORY_GROUPS: tuple[frozenset[str], ...] = (
    frozenset({"Programming", "Software Development", "Computer Science Learning", "Project Development", "Research"}),
    frozenset({"Writing", "Reading", "Research", "University Work", "Project Development", "Computer Science Learning"}),
    frozenset({"Design", "Content Creation", "Project Development"}),
    frozenset({"Communication", "Administration", "Project Development"}),
    frozenset({"General Browsing", "Research", "Reading", "Entertainment", "Social Media"}),
    frozenset({"Entertainment", "Social Media"}),
)

_ALIASES: dict[str, str] = {
    "code": "Programming",
    "coding": "Programming",
    "programming": "Programming",
    "development": "Programming",
    "debugging": "Programming",
    "software engineering": "Software Development",
    "software development": "Software Development",
    "devops": "Software Development",
    "computer science": "Computer Science Learning",
    "cs learning": "Computer Science Learning",
    "learning": "Computer Science Learning",
    "study": "University Work",
    "studying": "University Work",
    "university": "University Work",
    "coursework": "University Work",
    "homework": "University Work",
    "assignment": "University Work",
    "research": "Research",
    "researching": "Research",
    "information gathering": "Research",
    "reading": "Reading",
    "documentation": "Reading",
    "writing": "Writing",
    "editing": "Writing",
    "note taking": "Writing",
    "notes": "Writing",
    "project": "Project Development",
    "project development": "Project Development",
    "planning": "Project Development",
    "design": "Design",
    "ui design": "Design",
    "ux design": "Design",
    "graphic design": "Design",
    "content creation": "Content Creation",
    "creating": "Content Creation",
    "content": "Content Creation",
    "communication": "Communication",
    "messaging": "Communication",
    "email": "Communication",
    "chat": "Communication",
    "meeting": "Communication",
    "administration": "Administration",
    "admin": "Administration",
    "organisation": "Administration",
    "organization": "Administration",
    "file management": "Administration",
    "entertainment": "Entertainment",
    "watching": "Entertainment",
    "video": "Entertainment",
    "gaming": "Entertainment",
    "music": "Entertainment",
    "social media": "Social Media",
    "social": "Social Media",
    "general browsing": "General Browsing",
    "browsing": "General Browsing",
    "web browsing": "General Browsing",
    "idle": "Idle or Uncertain",
    "uncertain": "Idle or Uncertain",
    "unknown": "Idle or Uncertain",
    "idle or uncertain": "Idle or Uncertain",
    "other": "Idle or Uncertain",
}

_CANONICAL_LOOKUP = {category.lower(): category for category in CANONICAL_CATEGORIES}


def canonical_category(raw: str) -> str:
    """Map a free-form model category onto DeskBuddy's canonical vocabulary."""
    text = " ".join((raw or "").strip().split())
    if not text:
        return "Idle or Uncertain"
    lowered = text.lower()
    if lowered in _CANONICAL_LOOKUP:
        return _CANONICAL_LOOKUP[lowered]
    if lowered in _ALIASES:
        return _ALIASES[lowered]
    normalized = re.sub(r"[_\-/]+", " ", lowered).strip()
    if normalized in _CANONICAL_LOOKUP:
        return _CANONICAL_LOOKUP[normalized]
    if normalized in _ALIASES:
        return _ALIASES[normalized]
    # Conservative keyword fallback for longer phrases like "debugging Python code".
    keyword_rules: list[tuple[tuple[str, ...], str]] = [
        (("programming code", "source code", "debugging", "python code", "ide", "compiler"), "Programming"),
        (("pull request", "repository", "git ", "deployment", "software develop"), "Software Development"),
        (("lecture", "algorithm", "data structure", "course", "tutorial", "learning"), "Computer Science Learning"),
        (("research", "search results", "literature", "comparing sources"), "Research"),
        (("reading", "article", "documentation", "book", "paper"), "Reading"),
        (("writing", "drafting", "editing", "document"), "Writing"),
        (("assignment", "homework", "university", "coursework", "studying", "study", "exam", "revision notes"), "University Work"),
        (("project", "planning", "roadmap", "milestone"), "Project Development"),
        (("design", "figma", "mockup", "wireframe", "illustrat"), "Design"),
        (("content creation", "video editing", "recording", "blog post", "presentation"), "Content Creation"),
        (("messaging", "email", "chat", "communication", "meeting"), "Communication"),
        (("settings", "file manager", "spreadsheet", "calendar", "admin"), "Administration"),
        (("video", "game", "gaming", "music", "streaming", "entertainment"), "Entertainment"),
        (("social media", "feed", "instagram", "tiktok", "twitter", "reddit"), "Social Media"),
        (("browsing", "search engine", "website"), "General Browsing"),
    ]
    for needles, category in keyword_rules:
        if any(needle in normalized for needle in needles):
            return category
    return "Idle or Uncertain"


def related_categories(left: str, right: str) -> bool:
    if left == right:
        return True
    return any(left in group and right in group for group in RELATED_CATEGORY_GROUPS)


class ActivityClassifier:
    """Deterministic policy layer applied after model validation."""

    def __init__(self, low_confidence_threshold: float = 0.55):
        self.low_confidence_threshold = float(low_confidence_threshold)

    def canonicalize_classification(self, value: str) -> str:
        lowered = (value or "").strip().lower()
        return lowered if lowered in CLASSIFICATIONS else "uncertain"

    def enrich(
        self,
        analysis: AnalysisResult,
        *,
        active_app: str = "",
        captured_at: str = "",
    ) -> AnalysisResult:
        category = canonical_category(analysis.activity_category)
        classification = self.canonicalize_classification(analysis.activity_classification)
        confidence = max(0.0, min(1.0, float(analysis.confidence or 0.0)))
        if confidence < self.low_confidence_threshold:
            # Low confidence never asserts a productivity judgement or a precise category.
            classification = "uncertain"
        description = " ".join((analysis.task_description or "").split())
        if not description and not analysis.sensitive_content_detected:
            description = "No task description was supported by the visible evidence."
        if category == "Idle or Uncertain":
            classification = "uncertain"
        if confidence < self.low_confidence_threshold and category != "Idle or Uncertain":
            # Keep the closest category for reporting, but make ambiguity explicit in the text.
            if not description.lower().startswith("uncertain"):
                description = f"Uncertain: {description}" if description else "Uncertain activity"
        application = " ".join((analysis.application or "").split()) or (active_app or "Unknown")
        return AnalysisResult(
            # The model cannot know the wall-clock time from a screenshot; the capture
            # record is authoritative. Never persist a hallucinated model timestamp.
            timestamp=captured_at or analysis.timestamp or to_iso(now_local()),
            application=application,
            website=" ".join((analysis.website or "").split()),
            activity_category=category,
            task_description=description,
            activity_classification=classification,  # type: ignore[arg-type]
            confidence=confidence,
            visible_evidence=[str(item).strip() for item in analysis.visible_evidence if str(item).strip()],
            possible_task=" ".join((analysis.possible_task or "").split()),
            observations=[str(item).strip() for item in analysis.observations if str(item).strip()],
            recommendations=[str(item).strip() for item in analysis.recommendations if str(item).strip()],
            sensitive_content_detected=bool(analysis.sensitive_content_detected),
        )

    def summarize_observations(self, observations: list[dict[str, Any]]) -> dict[str, Any]:
        """Small helper for tests and analytics."""
        counts: dict[str, int] = {}
        for obs in observations:
            category = canonical_category(obs.get("analysis", {}).get("activity_category", ""))
            counts[category] = counts.get(category, 0) + 1
        return counts
