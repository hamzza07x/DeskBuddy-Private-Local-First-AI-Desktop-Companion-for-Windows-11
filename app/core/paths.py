"""Filesystem layout for DeskBuddy.

Development runs keep user data inside the project folder (``<project>/data``,
``reports`` and ``logs``). Frozen/installed builds always keep user data in
``%LOCALAPPDATA%\\DeskBuddy`` so application updates never overwrite settings,
reports or the database. ``DESKBUDDY_HOME`` (or ``--data-dir``) overrides both.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path


def resource_root() -> Path:
    """Return the directory that contains bundled read-only resources."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)  # type: ignore[attr-defined]
    return Path(__file__).resolve().parents[2]


def resource_path(*parts: str) -> Path:
    """Resolve a bundled asset/template path in source and frozen builds."""
    return resource_root().joinpath(*parts)


def default_home() -> Path:
    """Default writable data root, independent from install location when frozen."""
    env_home = os.environ.get("DESKBUDDY_HOME", "").strip()
    if env_home:
        return Path(env_home).expanduser().resolve()
    if getattr(sys, "frozen", False):
        local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return (Path(local) / "DeskBuddy").resolve()
    return resource_root()


@dataclass(frozen=True, slots=True)
class RuntimePaths:
    """Resolved, self-contained set of paths used by all DeskBuddy components."""

    root: Path

    @classmethod
    def create(cls, home: str | os.PathLike[str] | None = None) -> "RuntimePaths":
        root = Path(home).expanduser().resolve() if home else default_home()
        instance = cls(root=root)
        instance.ensure()
        return instance

    # Top-level directories -------------------------------------------------
    @property
    def data_dir(self) -> Path:
        return self.root / "data"

    @property
    def screenshots_dir(self) -> Path:
        return self.data_dir / "screenshots"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def reports_dir(self) -> Path:
        return self.root / "reports"

    @property
    def logs_dir(self) -> Path:
        return self.root / "logs"

    # Files -----------------------------------------------------------------
    @property
    def db_path(self) -> Path:
        return self.data_dir / "deskbuddy.db"

    @property
    def config_path(self) -> Path:
        return self.data_dir / "config.json"

    def screenshot_path(self, relative: str) -> Path:
        """Resolve a screenshot path while refusing path traversal."""
        base = self.screenshots_dir.resolve()
        candidate = (base / relative).resolve()
        if candidate != base and base not in candidate.parents:
            raise ValueError("Screenshot path escapes the managed data directory")
        return candidate

    def relative_screenshot_path(self, path: Path) -> str:
        return path.resolve().relative_to(self.screenshots_dir.resolve()).as_posix()

    # Reports ---------------------------------------------------------------
    def report_html_path(self, day: date | str) -> Path:
        day_str = day.isoformat() if isinstance(day, date) else str(day)[:10]
        year, month, _ = day_str.split("-")
        return self.reports_dir / year / month / f"{day_str}.html"

    def report_txt_path(self, day: date | str) -> Path:
        return self.report_html_path(day).with_suffix(".txt")

    def relative_report_path(self, path: Path) -> str:
        candidate = path.resolve()
        root = self.root.resolve()
        if candidate != root and root not in candidate.parents:
            raise ValueError("Report path escapes the DeskBuddy home directory")
        return candidate.relative_to(root).as_posix()

    def resolve_report_path(self, stored_path: str | Path) -> Path:
        """Resolve a report path stored relative to the home root (or absolute inside it)."""
        raw = Path(stored_path)
        root = self.root.resolve()
        candidate = (raw if raw.is_absolute() else root / raw).resolve()
        if candidate != root and root not in candidate.parents:
            raise ValueError("Report path escapes the DeskBuddy home directory")
        return candidate

    def ensure(self) -> None:
        for directory in (
            self.data_dir,
            self.screenshots_dir,
            self.cache_dir,
            self.reports_dir,
            self.logs_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)
