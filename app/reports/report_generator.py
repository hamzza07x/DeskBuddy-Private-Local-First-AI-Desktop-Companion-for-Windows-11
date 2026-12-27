"""Generate and persist self-contained HTML + plain-text daily reports."""

from __future__ import annotations

import json
import logging
import os
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable

from jinja2 import Environment, FileSystemLoader, select_autoescape

from app.core.configuration import AppSettings
from app.core.paths import RuntimePaths, resource_path
from app.database.database import Database
from app.reports import charts
from app.reports.daily_analyzer import DailyAnalyzer
from app.utils.time_utils import format_duration, from_iso, now_local, to_iso

logger = logging.getLogger(__name__)

TEMPLATE_DIR = resource_path("app", "reports", "templates")


class ReportGenerationError(RuntimeError):
    pass


def _hhmm(value: str | None) -> str:
    if not value:
        return "—"
    try:
        return from_iso(value).strftime("%H:%M")
    except ValueError:
        return str(value)[11:16]


class ReportGenerator:
    def __init__(
        self,
        db: Database,
        paths: RuntimePaths,
        settings_provider: Callable[[], AppSettings] | None = None,
        analyzer: DailyAnalyzer | None = None,
    ):
        self.db = db
        self.paths = paths
        self._settings_provider = settings_provider or AppSettings
        self.analyzer = analyzer or DailyAnalyzer(db, settings_provider)
        # Templates are named *.html.j2, so extension-based autoescape selection would
        # miss them; force autoescaping for the HTML environment (charts are pre-escaped
        # and explicitly marked safe in the template).
        self._env = Environment(
            loader=FileSystemLoader(str(TEMPLATE_DIR)),
            autoescape=True,
            trim_blocks=True,
            lstrip_blocks=True,
            keep_trailing_newline=True,
        )
        self._env.filters["duration"] = format_duration
        self._text_env = Environment(
            loader=FileSystemLoader(str(TEMPLATE_DIR)),
            autoescape=False,
            trim_blocks=True,
            lstrip_blocks=True,
            keep_trailing_newline=True,
        )
        self._text_env.filters["duration"] = format_duration

    # ------------------------------------------------------------------ views
    @staticmethod
    def _session_views(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
        views: list[dict[str, Any]] = []
        for session in snapshot.get("sessions", []):
            views.append({
                "start_time": _hhmm(session.get("start_time")),
                "end_time": _hhmm(session.get("end_time")),
                "primary_application": session.get("primary_application") or "Unknown",
                "applications": list(session.get("applications") or []),
                "category": session.get("activity_category") or "Idle or Uncertain",
                "task_description": session.get("task_description") or "",
                "classification": session.get("classification") or "uncertain",
                "confidence": float(session.get("confidence") or 0.0),
                "screenshot_count": int(session.get("screenshot_count") or 0),
                "observed_seconds": float(session.get("observed_seconds") or 0.0),
                "evidence": list(session.get("evidence") or []),
                "duplicate_observations": int(session.get("duplicate_observations") or 0),
                "unique_observations": int(session.get("unique_observations") or session.get("screenshot_count") or 0),
            })
        return views

    @staticmethod
    def _build_charts(snapshot: dict[str, Any]) -> dict[str, Any]:
        total_seconds = float(snapshot.get("observed_seconds") or 0.0)
        category_dist = snapshot.get("category_distribution") or {}
        app_dist = snapshot.get("app_distribution") or {}
        classification_dist = snapshot.get("classification_distribution") or {}
        app_limit = 8
        return {
            "donut": charts.donut_chart(category_dist),
            "categories": charts.horizontal_bars(
                category_dist, total_seconds=total_seconds, limit=10, unit_suffix="min est."
            ),
            "apps": charts.horizontal_bars(
                app_dist, total_seconds=total_seconds, limit=app_limit, unit_suffix="min est.",
                default_color="#B9A7FF",
            ),
            "app_limit": app_limit,
            "classification": charts.classification_bar(classification_dist, total_seconds=total_seconds),
            "hourly": charts.hourly_chart(snapshot.get("hourly_seconds") or {}),
        }

    @staticmethod
    def _atomic_write(path: Path, content: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(path.name + ".tmp")
        with open(temp, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)

    # ------------------------------------------------------------------ generation
    def generate(self, day: date | str | datetime | None = None, *, persist: bool = True) -> dict[str, Any]:
        target = day or now_local()
        if isinstance(target, datetime):
            day_str = target.date().isoformat()
        elif isinstance(target, date):
            day_str = target.isoformat()
        else:
            day_str = str(target)[:10]
        report_day = date.fromisoformat(day_str)
        try:
            snapshot, analysis, recommendations = self.analyzer.analyze_day(day_str, persist=persist)
            sessions = self._session_views(snapshot)
            # The analysis session bullets come from the snapshot as well.
            context = {
                "report_date": day_str,
                "weekday": report_day.strftime("%A"),
                "generated_at": snapshot.get("generated_at") or to_iso(now_local()),
                "analysis": analysis,
                "snapshot": snapshot,
                "sessions": sessions,
                "charts": self._build_charts(snapshot),
            }
            html_content = self._env.get_template("report.html.j2").render(**context)
            txt_content = self._text_env.get_template("report.txt.j2").render(**context)
            html_file = self.paths.report_html_path(day_str)
            txt_file = self.paths.report_txt_path(day_str)
            self._atomic_write(html_file, html_content)
            self._atomic_write(txt_file, txt_content)
            html_rel = self.paths.relative_report_path(html_file)
            txt_rel = self.paths.relative_report_path(txt_file)
        except Exception as exc:
            logger.exception("Report generation failed for %s", day_str)
            raise ReportGenerationError(f"Could not generate the report for {day_str}: {exc}") from exc

        summary = self.db.get_daily_summary(day_str)
        self.db.save_report(
            report_date=day_str,
            summary_id=int(summary["id"]) if summary else None,
            html_path=html_rel,
            txt_path=txt_rel,
            generated_at=context["generated_at"],
            coverage_minutes=float(snapshot["coverage_minutes"]),
            observed_minutes=float(snapshot["observed_minutes"]),
            analyzed_count=int(snapshot["analyzed_count"]),
        )
        logger.info(
            "Report generated for %s (captures=%s analyzed=%s html=%s)",
            day_str, snapshot["capture_count"], snapshot["analyzed_count"], html_rel,
        )
        return {
            "report_date": day_str,
            "html_path": html_rel,
            "txt_path": txt_rel,
            "html_file": html_file,
            "txt_file": txt_file,
            "generated_at": context["generated_at"],
            "snapshot": snapshot,
            "analysis": analysis,
            "sessions": sessions,
        }

    def resolve_html(self, report: dict[str, Any]) -> Path:
        return self.paths.resolve_report_path(report["html_path"])

    def resolve_txt(self, report: dict[str, Any]) -> Path:
        return self.paths.resolve_report_path(report["txt_path"])
