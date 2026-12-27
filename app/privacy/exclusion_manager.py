"""Application/window exclusion rules checked before any pixels are captured."""

from __future__ import annotations

import fnmatch
import os
from dataclasses import dataclass

from app.core.configuration import PrivacySettings

SELF_PROCESS_NAMES = {"deskbuddy.exe", "deskbuddy"}


@dataclass(slots=True)
class ExclusionDecision:
    excluded: bool
    reason: str = ""
    rule: str = ""

    def __bool__(self) -> bool:
        return self.excluded


def _basename_lower(value: str) -> str:
    return os.path.basename((value or "").strip().replace("\\", "/")).lower()


class ExclusionManager:
    """Matches foreground apps/titles against user-editable rules.

    Application rules are matched against the executable name, its stem and the
    friendly display name. Title rules are matched against the visible window
    title. Rules are case-insensitive and support shell-style wildcards.
    """

    def __init__(self, privacy: PrivacySettings | None = None):
        privacy = privacy or PrivacySettings()
        self.app_rules = [rule.strip().lower() for rule in privacy.excluded_apps if rule.strip()]
        self.title_rules = [rule.strip().lower() for rule in privacy.excluded_title_patterns if rule.strip()]

    def _app_candidates(self, active_app: str, process_name: str) -> set[str]:
        process = _basename_lower(process_name)
        stem = os.path.splitext(process)[0]
        app = (active_app or "").strip().lower()
        return {value for value in (process, stem, app) if value}

    @staticmethod
    def _match(candidate: str, pattern: str) -> bool:
        if fnmatch.fnmatchcase(candidate, pattern):
            return True
        if "*" in pattern or "?" in pattern:
            return False
        return candidate == pattern or candidate.startswith(pattern + ".") or candidate.startswith(pattern + " ")

    def check(
        self,
        active_app: str,
        process_name: str,
        title: str = "",
        *,
        foreground_pid: int = 0,
        own_pid: int = 0,
    ) -> ExclusionDecision:
        process = _basename_lower(process_name)
        app = (active_app or "").strip().lower()
        if own_pid and foreground_pid and int(foreground_pid) == int(own_pid):
            return ExclusionDecision(True, "DeskBuddy's own window is never captured", "self")
        if process in SELF_PROCESS_NAMES or app == "deskbuddy":
            return ExclusionDecision(True, "DeskBuddy's own window is never captured", "self")

        candidates = self._app_candidates(active_app, process_name)
        # The executable name is the strongest identity: only apply "app" rules
        # to display names when the process name is empty.
        identity_candidates = {process, os.path.splitext(process)[0]} if process else {app}
        for pattern in self.app_rules:
            for candidate in identity_candidates:
                if candidate and self._match(candidate, pattern):
                    return ExclusionDecision(True, "Application is on your exclusion list", pattern)
            if not process and app and self._match(app, pattern):
                return ExclusionDecision(True, "Application is on your exclusion list", pattern)

        title_lower = " ".join((title or "").lower().split())
        if title_lower:
            for pattern in self.title_rules:
                if fnmatch.fnmatchcase(title_lower, pattern):
                    return ExclusionDecision(True, "Window title matches a sensitive exclusion rule", pattern)
                if "*" not in pattern and "?" not in pattern and pattern in title_lower:
                    return ExclusionDecision(True, "Window title matches a sensitive exclusion rule", pattern)
        return ExclusionDecision(False)

    @staticmethod
    def validate_rule(rule: str) -> str:
        value = " ".join((rule or "").split())
        if not value:
            raise ValueError("Exclusion rule cannot be empty")
        if len(value) > 200:
            raise ValueError("Exclusion rule is too long (maximum 200 characters)")
        return value
