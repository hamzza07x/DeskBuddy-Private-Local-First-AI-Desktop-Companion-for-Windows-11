"""Overview page: monitoring state, today's key numbers, charts, latest sessions, week strip."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.mascot.states import MascotState
from app.ui import theme
from app.ui.context import UiContext
from app.ui.widgets import (
    Banner,
    BarList,
    DonutChart,
    EmptyState,
    GlassCard,
    MascotBadge,
    MiniBars,
    Pill,
    StatCard,
    make_button,
    make_label,
)
from app.utils.time_utils import format_duration, from_iso, now_local


def hhmm(iso_value: str | None) -> str:
    if not iso_value:
        return "—"
    try:
        return from_iso(iso_value).strftime("%H:%M")
    except Exception:
        text = str(iso_value)
        return text[11:16] if len(text) >= 16 else text


def greeting_for_hour(hour: int) -> str:
    if hour < 5:
        return "Still up"
    if hour < 12:
        return "Good morning"
    if hour < 18:
        return "Good afternoon"
    return "Good evening"


class OverviewPage(QWidget):
    def __init__(self, ctx: UiContext, parent: QWidget | None = None):
        super().__init__(parent)
        self.ctx = ctx
        self._snapshot: dict[str, Any] | None = None
        self._build()

    # ------------------------------------------------------------------ layout
    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setObjectName("pageScroll")
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        canvas = QWidget()
        canvas.setObjectName("pageCanvas")
        self.canvas_layout = QVBoxLayout(canvas)
        self.canvas_layout.setContentsMargins(28, 22, 28, 30)
        self.canvas_layout.setSpacing(16)
        scroll.setWidget(canvas)
        outer.addWidget(scroll)

        # Banner
        self.banner = Banner()
        self.banner.setVisible(False)
        self.canvas_layout.addWidget(self.banner)

        # Hero
        hero = GlassCard(margins=(24, 20, 22, 20), spacing=12)
        hero_row = QHBoxLayout()
        hero_row.setSpacing(18)
        left = QVBoxLayout()
        left.setSpacing(8)
        self.greeting = make_label("Good day", "pageTitle")
        left.addWidget(self.greeting)
        self.hero_sub = make_label("", "pageSubtitle", wrap=True)
        left.addWidget(self.hero_sub)
        status_row = QHBoxLayout()
        status_row.setSpacing(10)
        self.status_pill = Pill("Monitoring off", theme.MUTED)
        status_row.addWidget(self.status_pill)
        self.status_detail = make_label("", "muted", wrap=True)
        status_row.addWidget(self.status_detail, 1)
        left.addLayout(status_row)
        buttons = QHBoxLayout()
        buttons.setSpacing(9)
        self.toggle_btn = make_button("Enable monitoring", "primaryButton")
        self.toggle_btn.clicked.connect(self._on_toggle_monitoring)
        buttons.addWidget(self.toggle_btn)
        self.capture_btn = make_button("Capture now", "softButton", tooltip="Take one local screenshot immediately (only while monitoring is active)")
        self.capture_btn.clicked.connect(self._on_capture_now)
        buttons.addWidget(self.capture_btn)
        self.report_btn = make_button("Generate today’s report", "ghostButton")
        self.report_btn.clicked.connect(self._on_generate_report)
        buttons.addWidget(self.report_btn)
        buttons.addStretch(1)
        left.addLayout(buttons)
        left.addStretch(1)
        hero_row.addLayout(left, 1)
        self.hero_mascot = MascotBadge(MascotState.IDLE, size=126)
        hero_row.addWidget(self.hero_mascot, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        hero.vbox.addLayout(hero_row)
        self.canvas_layout.addWidget(hero)

        # Stats
        stats_row = QHBoxLayout()
        stats_row.setSpacing(12)
        self.stat_observed = StatCard("Observed today (est.)", theme.MINT)
        self.stat_sessions = StatCard("Sessions", theme.LILAC)
        self.stat_captures = StatCard("Screenshots", theme.PEACH)
        self.stat_model = StatCard("Local AI", theme.SKY)
        for card in (self.stat_observed, self.stat_sessions, self.stat_captures, self.stat_model):
            stats_row.addWidget(card, 1)
        self.canvas_layout.addLayout(stats_row)

        # Charts row
        charts_row = QHBoxLayout()
        charts_row.setSpacing(14)
        cat_card = GlassCard()
        cat_card.add_header("Where today went", subtitle="Estimated share of observed time — an estimate from periodic captures")
        self.donut = DonutChart(height=214)
        cat_card.vbox.addWidget(self.donut)
        charts_row.addWidget(cat_card, 5)

        apps_card = GlassCard()
        apps_card.add_header("Top applications", subtitle="Estimated time attributed to each visible app")
        self.app_bars = BarList(empty_text="No application data yet")
        apps_card.vbox.addWidget(self.app_bars)
        apps_card.vbox.addStretch(1)
        charts_row.addWidget(apps_card, 4)
        self.canvas_layout.addLayout(charts_row)

        # Latest activity
        latest_card = GlassCard()
        view_all = make_button("View timeline  →", "linkButton")
        view_all.clicked.connect(lambda: self.ctx.navigate("activity", None))
        latest_card.add_header("Latest activity", right_widget=view_all)
        self.latest_box = QVBoxLayout()
        self.latest_box.setSpacing(9)
        latest_card.vbox.addLayout(self.latest_box)
        self.latest_empty = EmptyState(
            "No activity recorded yet",
            "When monitoring is active, DeskBuddy captures a screenshot every interval, analyzes it locally, "
            "and groups related observations into sessions that appear here.",
            mascot_state=MascotState.SLEEPING,
        )
        self.latest_empty.setVisible(False)
        latest_card.vbox.addWidget(self.latest_empty)
        self.canvas_layout.addWidget(latest_card)

        # Week card
        week_card = GlassCard()
        self.open_report_btn = make_button("Open reports  →", "linkButton")
        self.open_report_btn.clicked.connect(lambda: self.ctx.navigate("reports", None))
        week_card.add_header(
            "Last 7 days", right_widget=self.open_report_btn,
            subtitle="Estimated observed minutes per day from stored analyses. Click a day in Activity Timeline for details.",
        )
        self.week_bars = MiniBars(height=104)
        week_card.vbox.addWidget(self.week_bars)
        self.week_note = make_label("", "hintLabel", wrap=True)
        week_card.vbox.addWidget(self.week_note)
        self.canvas_layout.addWidget(week_card)
        self.canvas_layout.addStretch(1)

    # ------------------------------------------------------------------ helpers
    def _clear_latest(self) -> None:
        while self.latest_box.count():
            item = self.latest_box.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def _session_row(self, session: dict[str, Any]) -> QFrame:
        frame = QFrame()
        frame.setObjectName("sessionCard")
        row = QHBoxLayout(frame)
        row.setContentsMargins(14, 11, 14, 11)
        row.setSpacing(12)
        time_col = QVBoxLayout()
        time_col.setSpacing(1)
        time_col.addWidget(make_label(f"{hhmm(session.get('start_time'))} – {hhmm(session.get('end_time'))}", "cardTitle"))
        time_col.addWidget(make_label(f"~{format_duration(session.get('observed_seconds', 0))} est.", "hintLabel"))
        time_col.setAlignment(Qt.AlignmentFlag.AlignTop)
        row.addLayout(time_col)
        info = QVBoxLayout()
        info.setSpacing(3)
        top = QHBoxLayout()
        top.setSpacing(7)
        top.addWidget(make_label(str(session.get("primary_application") or "Unknown"), "cardTitle"))
        category = str(session.get("activity_category") or "Idle or Uncertain")
        cat_pill = Pill(category, theme.category_color(category))
        top.addWidget(cat_pill)
        top.addStretch(1)
        info.addLayout(top)
        desc = str(session.get("task_description") or "No description available.")
        desc_label = make_label(desc, "muted", wrap=True)
        desc_label.setMaximumHeight(42)
        info.addWidget(desc_label)
        row.addLayout(info, 1)
        conf_col = QVBoxLayout()
        conf_col.setSpacing(2)
        conf = float(session.get("confidence") or 0.0)
        conf_col.addWidget(make_label(f"{conf * 100:.0f}% conf.", "hintLabel"), 0, Qt.AlignmentFlag.AlignRight)
        conf_col.addWidget(make_label(f"{int(session.get('screenshot_count') or 0)} obs.", "hintLabel"), 0, Qt.AlignmentFlag.AlignRight)
        row.addLayout(conf_col)
        return frame

    # ------------------------------------------------------------------ refresh
    def refresh(self) -> None:
        app = self.ctx.app
        today = now_local().date()
        day_str = today.isoformat()
        # Make sure a summary exists if there are captures for today.
        try:
            counts_now = app.db.day_counts(day_str)
            if int(counts_now.get("total", 0)) > 0 and app.db.get_daily_summary(day_str) is None:
                app.daily_analyzer.refresh_if_changed(day_str)
        except Exception:
            pass
        snap = app.dashboard_snapshot(today)
        self._snapshot = snap
        settings = snap["settings"]
        monitoring = snap["monitoring"]
        summary = snap.get("summary")
        sessions = snap.get("sessions") or []
        counts = snap.get("counts") or {}

        # Greeting
        now = now_local()
        self.greeting.setText(f"{greeting_for_hour(now.hour)} — {today.strftime('%A, %d %B')}")
        self.hero_sub.setText(
            f"DeskBuddy captures a local screenshot every {settings.capture.interval_seconds}s while monitoring is on, "
            f"analyzes it with {settings.ai.effective_model()} on this PC, and keeps captures for {settings.capture.retention_days} day(s)."
        )

        # Monitoring state
        reason = monitoring.reason
        active = bool(monitoring.active)
        self.status_pill.set_accent(
            theme.MINT if active else (theme.GOLD if reason in {"paused", "outside_schedule"} else theme.MUTED),
            monitoring.label,
        )
        detail = monitoring.detail
        if active:
            nxt = app.next_capture_at()
            if nxt is not None:
                # APScheduler returns timezone-aware local datetimes; DeskBuddy's
                # UI and time helpers use local naive datetimes.
                if nxt.tzinfo is not None:
                    nxt = nxt.astimezone().replace(tzinfo=None)
                secs = max(0, int((nxt - now).total_seconds()))
                detail += f" Next capture in about {secs}s."
        self.status_detail.setText(detail)

        if not monitoring.monitoring_enabled:
            self.toggle_btn.setText("Enable monitoring" if settings.onboarding_complete else "Set up monitoring")
            self.toggle_btn.setObjectName("primaryButton")
        else:
            self.toggle_btn.setText("Pause monitoring")
            self.toggle_btn.setObjectName("ghostButton")
        self.toggle_btn.style().unpolish(self.toggle_btn)
        self.toggle_btn.style().polish(self.toggle_btn)
        self.capture_btn.setEnabled(active)
        self.capture_btn.setToolTip(
            "Take one local screenshot immediately" if active else "Available only while monitoring is active"
        )
        self.report_btn.setEnabled(int(counts.get("total", 0)) > 0 or summary is not None)
        self.report_btn.setText("Generate today’s report")

        # Mascot in hero
        if active:
            mascot_state = MascotState.WORKING
        elif reason in {"paused", "outside_schedule"} and settings.onboarding_complete:
            mascot_state = MascotState.SLEEPING
        else:
            mascot_state = MascotState.IDLE
        self.hero_mascot.set_state(mascot_state)

        # Stats
        observed_min = float((summary or {}).get("observed_minutes") or 0.0)
        coverage_min = float((summary or {}).get("coverage_minutes") or 0.0)
        unknown_min = float((summary or {}).get("unknown_minutes") or 0.0)
        if summary and (summary.get("capture_count") or 0) > 0:
            sub = f"Coverage {format_duration(coverage_min * 60)} · {format_duration(unknown_min * 60)} inside coverage not directly observed"
            if int(counts.get("pending", 0)) + int(counts.get("analyzing", 0)) > 0:
                sub += f" · {int(counts.get('pending', 0)) + int(counts.get('analyzing', 0))} still analyzing"
            self.stat_observed.set_data(format_duration(observed_min * 60), sub)
        else:
            self.stat_observed.set_data("0m", "No analyzed activity yet today")

        sess_count = len(sessions)
        if sess_count:
            longest = max(sessions, key=lambda s: float(s.get("observed_seconds") or 0.0))
            self.stat_sessions.set_data(
                str(sess_count),
                f"Longest ~{format_duration(longest.get('observed_seconds', 0))} est. · {longest.get('primary_application') or 'Unknown'}",
            )
        else:
            self.stat_sessions.set_data("0", "Sessions group related observations automatically")

        total = int(counts.get("total", 0))
        analyzed = int(counts.get("analyzed", 0))
        duplicates = int(counts.get("duplicate", 0))
        pending = int(counts.get("pending", 0)) + int(counts.get("analyzing", 0))
        skipped = int(counts.get("skipped", 0)) + int(counts.get("sensitive", 0))
        failed = int(counts.get("failed", 0))
        if total:
            self.stat_captures.set_data(
                str(total),
                f"{analyzed} analyzed · {duplicates} near-duplicate · {pending} pending · {skipped} skipped · {failed} failed",
            )
        else:
            self.stat_captures.set_data("0", "Captured locally, deduplicated with pHash")

        self._refresh_model_card()

        # Charts
        if summary:
            self.donut.set_data(summary.get("category_distribution") or {})
            app_dist = summary.get("app_distribution") or {}
            items = sorted(app_dist.items(), key=lambda kv: -float(kv[1] or 0))[:7]
            max_val = max([float(v or 0) for _k, v in items] + [0.0001])
            self.app_bars.set_rows([
                {
                    "label": name,
                    "value_text": f"{format_duration(float(minutes or 0) * 60)} est.",
                    "fraction": float(minutes or 0) / max_val,
                    "color": theme.LILAC if idx == 0 else "#8FA6E8",
                }
                for idx, (name, minutes) in enumerate(items)
            ])
        else:
            self.donut.set_data({})
            self.app_bars.set_rows([])

        # Latest activity
        self._clear_latest()
        if sessions:
            self.latest_empty.setVisible(False)
            for session in sessions[-3:][::-1]:
                self.latest_box.addWidget(self._session_row(session))
        else:
            # latest_empty lives in the card layout, not latest_box: _clear_latest()
            # deletes every widget in latest_box, so the empty state must stay out of it.
            self.latest_empty.setVisible(True)

        # Week strip
        start = today - timedelta(days=6)
        summaries = {s["summary_date"]: s for s in app.db.list_summaries(limit=14)}
        items: list[tuple[str, float, bool]] = []
        for offset in range(7):
            ds = (start + timedelta(days=offset)).isoformat()
            row = summaries.get(ds)
            minutes = float(row.get("observed_minutes") or 0.0) if row else 0.0
            label = (start + timedelta(days=offset)).strftime("%a")
            items.append((label, minutes, ds == day_str))
        self.week_bars.set_data(items)
        total_week = sum(value for _l, value, _s in items)
        if total_week > 0:
            self.week_note.setText(
                f"Last 7 days: ~{format_duration(total_week * 60)} observed in total (estimate). "
                "Days without reports simply have no analyzed activity yet."
            )
        else:
            self.week_note.setText("No analyzed activity in the last 7 days yet.")

        self._refresh_banner(snap)

    def _refresh_model_card(self) -> None:
        status = self.ctx.model_status
        settings = self.ctx.settings()
        mode = "low-resource" if settings.ai.low_resource_mode else f"{settings.ai.device.upper()}-first"
        if self.ctx.model_checking and status is None:
            self.stat_model.set_data("Checking…", "Looking for Ollama on this PC")
            return
        if status is None:
            self.stat_model.set_data("Not checked", f"{settings.ai.effective_model()} · {mode}")
            return
        if not status.ollama_installed:
            self.stat_model.set_data("Ollama missing", "Install Ollama to analyze screenshots locally")
        elif not status.server_available:
            self.stat_model.set_data("Server offline", status.effective_model)
        elif not status.model_present:
            self.stat_model.set_data("Model missing", f"Download {status.effective_model} after approval")
        elif status.model_loaded:
            self.stat_model.set_data("Ready (loaded)", f"{status.effective_model} · {mode}")
        else:
            self.stat_model.set_data("Ready", f"{status.effective_model} · {mode} · loads on first use")

    def _refresh_banner(self, snap: dict[str, Any]) -> None:
        settings = snap["settings"]
        monitoring = snap["monitoring"]
        status = self.ctx.model_status
        model_issue = False
        model_msg = ""
        if status is not None:
            if not status.ollama_installed:
                model_issue, model_msg = True, "Ollama isn’t installed, so screenshots can’t be analyzed yet. Captures stay pending in the local queue."
            elif not status.server_available:
                model_issue, model_msg = True, "The local Ollama server isn’t reachable. DeskBuddy will retry automatically."
            elif not status.model_present:
                model_issue, model_msg = True, f"The model {status.effective_model} isn’t installed. Approve a download in Local AI settings to enable analysis."

        if not settings.onboarding_complete:
            self.banner.set_content(
                "Finish setup",
                "Choose whether DeskBuddy may observe your screen. Nothing is captured until you enable monitoring.",
                kind="info", action_text="Open setup",
                action=lambda: self.ctx.navigate("onboarding", None),
            )
        elif monitoring.reason == "paused":
            self.banner.set_content(
                "Monitoring is paused",
                "Nothing is being captured or analyzed. Resume whenever you are ready.",
                kind="warn", action_text="Resume monitoring", action=self._resume,
            )
        elif monitoring.reason == "outside_schedule":
            self.banner.set_content(
                "Outside your active schedule",
                f"Monitoring is enabled but only runs {settings.schedule.start_time}–{settings.schedule.end_time} on selected days.",
                kind="lilac", action_text="Edit schedule",
                action=lambda: self.ctx.navigate("settings", {"section": "monitoring"}),
            )
        elif model_issue:
            self.banner.set_content(
                "Local AI needs attention", model_msg,
                kind="warn", action_text="Fix in settings",
                action=lambda: self.ctx.navigate("settings", {"section": "ai"}),
            )
        elif settings.ai.low_resource_mode and monitoring.active:
            self.banner.set_content(
                "Low-resource mode is on",
                f"DeskBuddy analyzes smaller images less often (at most one analysis every {settings.effective_inference_interval()}s) to keep this PC responsive.",
                kind="lilac", action_text="AI settings",
                action=lambda: self.ctx.navigate("settings", {"section": "ai"}),
            )
        else:
            self.banner.setVisible(False)
            return
        self.banner.setVisible(True)

    # ------------------------------------------------------------------ actions
    def _resume(self) -> None:
        try:
            self.ctx.app.resume_monitoring()
            self.ctx.notify("Monitoring resumed — captures are starting.", "info")
        except Exception as exc:  # noqa: BLE001
            self.ctx.notify(f"Could not resume monitoring: {exc}", "error")
        self.ctx.refresh_shell()
        self.refresh()

    def _on_toggle_monitoring(self) -> None:
        settings = self.ctx.settings()
        if not settings.onboarding_complete:
            self.ctx.navigate("onboarding", None)
            return
        if settings.monitoring_enabled:
            try:
                self.ctx.app.pause_monitoring()
                self.ctx.notify("Monitoring paused. Nothing is being captured or analyzed.", "info")
            except Exception as exc:  # noqa: BLE001
                self.ctx.notify(f"Could not pause monitoring: {exc}", "error")
        else:
            self._resume()
            return
        self.ctx.refresh_shell()
        self.refresh()

    def _on_capture_now(self) -> None:
        app = self.ctx.app
        self.capture_btn.setEnabled(False)
        self.capture_btn.setText("Capturing…")

        def _work():
            return app.capture_engine.capture_once()

        def _done(outcome: Any) -> None:
            self.capture_btn.setText("Capture now")
            status = getattr(outcome, "status", "")
            reason = getattr(outcome, "reason", "")
            mapping = {
                "captured": ("Screenshot captured — queued for local analysis.", "info"),
                "duplicate": ("Near-identical to a recent screenshot — recorded as a duplicate observation.", "info"),
                "skipped": (f"Capture skipped: {reason or 'excluded or inactive'}", "warn"),
                "failed": (f"Capture failed: {reason or 'unknown error'}", "error"),
            }
            message, kind = mapping.get(status, (f"Capture result: {status}", "info"))
            self.ctx.notify(message, kind)
            self.refresh()

        def _error(message: str) -> None:
            self.capture_btn.setText("Capture now")
            self.ctx.notify(f"Capture failed: {message}", "error")
            self.refresh()

        self.ctx.runner.run(_work, on_done=_done, on_error=_error)

    def _on_generate_report(self) -> None:
        self.ctx.generate_report(now_local().date().isoformat())
