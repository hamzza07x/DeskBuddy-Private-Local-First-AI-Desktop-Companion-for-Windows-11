"""The seven mascot states and their presentation metadata."""

from __future__ import annotations

from enum import Enum


class MascotState(str, Enum):
    IDLE = "idle"
    WORKING = "working"
    THINKING = "thinking"
    HAPPY = "happy"
    SLEEPING = "sleeping"
    WARNING = "warning"
    REPORTING = "reporting"


STATE_LABELS: dict[MascotState, str] = {
    MascotState.IDLE: "Idle",
    MascotState.WORKING: "Working",
    MascotState.THINKING: "Thinking",
    MascotState.HAPPY: "Happy",
    MascotState.SLEEPING: "Sleeping",
    MascotState.WARNING: "Warning",
    MascotState.REPORTING: "Reporting",
}

STATE_DESCRIPTIONS: dict[MascotState, str] = {
    MascotState.IDLE: "DeskBuddy is ready and waiting for you to enable monitoring.",
    MascotState.WORKING: "Monitoring is active — local screenshots and analysis are running.",
    MascotState.THINKING: "The local vision model is analyzing a screenshot on this PC.",
    MascotState.HAPPY: "A local analysis or report finished successfully.",
    MascotState.SLEEPING: "Monitoring is paused, outside schedule, or the screen is locked.",
    MascotState.WARNING: "Something needs attention — open the dashboard to review.",
    MascotState.REPORTING: "Generating today's evidence-based report.",
}

# Expression / animation styles used by the renderer.
STATE_STYLE: dict[MascotState, dict[str, object]] = {
    MascotState.IDLE: {"bob_speed": 1.6, "bob_amp": 2.6, "badge": "Idle"},
    MascotState.WORKING: {"bob_speed": 2.4, "bob_amp": 1.8, "badge": "Working"},
    MascotState.THINKING: {"bob_speed": 1.9, "bob_amp": 2.2, "badge": "Thinking"},
    MascotState.HAPPY: {"bob_speed": 5.2, "bob_amp": 4.6, "badge": "Happy"},
    MascotState.SLEEPING: {"bob_speed": 0.9, "bob_amp": 2.0, "badge": "Sleeping"},
    MascotState.WARNING: {"bob_speed": 0.0, "bob_amp": 0.0, "badge": "Warning"},
    MascotState.REPORTING: {"bob_speed": 2.0, "bob_amp": 1.8, "badge": "Reporting"},
}

ANIMATION_INTERVAL_MS = 33          # ~30 fps normally
LOW_RESOURCE_INTERVAL_MS = 66       # ~15 fps in low-resource mode


def coerce_state(value: MascotState | str | None) -> MascotState:
    if isinstance(value, MascotState):
        return value
    try:
        return MascotState(str(value).lower())
    except ValueError:
        return MascotState.IDLE
