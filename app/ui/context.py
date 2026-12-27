"""Shared context passed to dashboard pages."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from app.ui.async_utils import TaskRunner


@dataclass
class UiContext:
    app: Any
    runner: TaskRunner
    notify: Callable[[str, str], None]
    navigate: Callable[[str, dict[str, Any] | None], None]
    refresh_shell: Callable[[], None]
    generate_report: Callable[[str], None]
    check_model: Callable[[bool], None]
    reset_mascot_position: Callable[[], None] | None = None
    model_status: Any = None
    model_checking: bool = False

    def settings(self) -> Any:
        return self.app.current_settings()


def page_scroll_style() -> str:
    return "QScrollArea { background: transparent; border: none; }"
