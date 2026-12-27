"""Post-inference sensitive-content guard.

The VLM prompt forbids reproducing personal data. As defence in depth this
module also scans structured output for payment-card-like numbers and secret
markers. When anything is flagged, every descriptive field is replaced by a
neutral placeholder and the caller purges the raw screenshot.
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Iterable

from app.database.models import AnalysisResult

SENSITIVE_PLACEHOLDER = "Sensitive content detected — details withheld."
_REDACTION_CATEGORY = "Idle or Uncertain"

_CARD_RE = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")
_SECRET_MARKERS = (
    "password:", "passwd:", "api key", "api_key", "secret key", "private key",
    "seed phrase", "recovery phrase", "one-time code", "otp code", "cvv", "security code",
)
_OTP_RE = re.compile(r"\b(?:otp|one[- ]time|verification)\s*(?:code)?\s*[:#]?\s*\d{4,8}\b", re.I)


def _looks_like_payment_card(text: str) -> bool:
    for match in _CARD_RE.finditer(text):
        digits = re.sub(r"\D", "", match.group(0))
        if 13 <= len(digits) <= 19 and len(set(digits)) > 3:
            # Most card numbers pass Luhn; only flag Luhn-valid sequences to limit false positives.
            total = 0
            reverse = digits[::-1]
            for index, char in enumerate(reverse):
                value = int(char)
                if index % 2 == 1:
                    value *= 2
                    if value > 9:
                        value -= 9
                total += value
            if total % 10 == 0:
                return True
    return False


def text_contains_secret(text: str) -> bool:
    lowered = (text or "").lower()
    if _looks_like_payment_card(lowered):
        return True
    if any(marker in lowered for marker in _SECRET_MARKERS):
        return True
    if _OTP_RE.search(lowered):
        return True
    return False


def _all_text(analysis: AnalysisResult) -> Iterable[str]:
    yield analysis.application
    yield analysis.website
    yield analysis.activity_category
    yield analysis.task_description
    yield analysis.possible_task
    yield from analysis.visible_evidence
    yield from analysis.observations
    yield from analysis.recommendations


def withheld_analysis(original: AnalysisResult) -> AnalysisResult:
    """Return a scrubbed analysis that carries no screenshot-derived details."""
    return AnalysisResult(
        timestamp=original.timestamp,
        application="",
        website="",
        activity_category=_REDACTION_CATEGORY,
        task_description=SENSITIVE_PLACEHOLDER,
        activity_classification="uncertain",
        confidence=0.0,
        visible_evidence=[],
        possible_task="",
        observations=[],
        recommendations=[],
        sensitive_content_detected=True,
    )


def guard_sensitive_content(analysis: AnalysisResult) -> tuple[AnalysisResult, bool]:
    """Scrub the analysis if the model flagged sensitive content or leaked secrets."""
    flagged = bool(analysis.sensitive_content_detected)
    if not flagged:
        for text in _all_text(analysis):
            if text and text_contains_secret(text):
                flagged = True
                break
    if flagged:
        return withheld_analysis(analysis), True
    return analysis, False


def strip_for_safe_storage(analysis: AnalysisResult) -> AnalysisResult:
    """Minor normalisation for non-sensitive storage; never returns secret text."""
    return replace(
        analysis,
        application=analysis.application[:160],
        website=analysis.website[:240],
        task_description=analysis.task_description[:500],
        possible_task=analysis.possible_task[:500],
        visible_evidence=analysis.visible_evidence[:6],
        observations=analysis.observations[:6],
        recommendations=analysis.recommendations[:4],
    )
