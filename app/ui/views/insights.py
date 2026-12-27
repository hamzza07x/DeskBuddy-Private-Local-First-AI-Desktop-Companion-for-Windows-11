"""Productivity Insights page: deterministic, evidence-based day analysis (sections A–H)."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QDateEdit,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from app.ui import theme
from app.ui.context import UiContext
from app.ui.widgets import (
    BarList,
    EmptyState,
    GlassCard,
    HourlyChart,
    Pill,
    StackedBar,
    classification_rows,
    make_button,
    make_label,
)
from app.utils.time_utils import format_duration, now_local


class InsightsPage(QWidget):
    def __init__(self, ctx: UiContext, parent: QWidget | None = None):
        super().__init__(parent)
        self.ctx = ctx
        self._date: date = now_local().date()
        self._build()
        self.refresh()

    # ------------------------------------------------------------------ layout
    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 22, 28, 0)
        outer.setSpacing(12)

        controls = QHBoxLayout()
        controls.setSpacing(8)
        prev_btn = make_button("‹", "ghostButton", tooltip="Previous day")
        prev_btn.setFixedWidth(38)
        prev_btn.clicked.connect(lambda: self._shift_day(-1))
        controls.addWidget(prev_btn)
        self.date_edit = QDateEdit()
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("ddd, dd MMM yyyy")
        self.date_edit.setDate(QDate(self._date.year, self._date.month, self._date.day))
        self.date_edit.setFixedWidth(168)
        self.date_edit.dateChanged.connect(self._on_date_edit)
        controls.addWidget(self.date_edit)
        next_btn = make_button("›", "ghostButton", tooltip="Next day")
        next_btn.setFixedWidth(38)
        next_btn.clicked.connect(lambda: self._shift_day(1))
        controls.addWidget(next_btn)
        today_btn = make_button("Today", "softButton")
        today_btn.clicked.connect(lambda: self.show_date(now_local().date()))
        controls.addWidget(today_btn)
        controls.addSpacing(8)
        self.how_btn = make_button("How estimates work", "linkButton")
        self.how_btn.clicked.connect(self._toggle_explain)
        controls.addWidget(self.how_btn)
        controls.addStretch(1)
        outer.addLayout(controls)

        self.explain = make_label(
            "Durations are estimates, not measured active time: each analyzed observation (or near-identical duplicate) "
            "is credited with the time until the next observation, capped at 5 minutes, and the final observation with 60 seconds. "
            "Coverage is the span from the first observation to the end of the last credited one; any time inside that span "
            "without a direct observation is reported as uncovered. Insights are computed by deterministic rules from stored "
            "analyses — not by an LLM — and describe visible evidence without claims that tasks were completed.",
            "hintLabel", wrap=True,
        )
        self.explain.setVisible(False)
        outer.addWidget(self.explain)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setObjectName("pageScroll")
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        canvas = QWidget()
        canvas.setObjectName("pageCanvas")
        self.canvas_layout = QVBoxLayout(canvas)
        self.canvas_layout.setContentsMargins(0, 4, 0, 28)
        self.canvas_layout.setSpacing(14)
        scroll.setWidget(canvas)
        outer.addWidget(scroll, 1)

        # Empty state
        self.empty = EmptyState(
            "No analysis for this day yet",
            "Productivity Insights are computed from locally analyzed observations. Enable monitoring, let a few captures "
            "be analyzed, then return here — no scores or praise are invented when the evidence is thin.",
            action_text="Go to Overview",
            mascot_state="thinking",
        )
        self.empty.actionClicked.connect(lambda: self.ctx.navigate("overview", None))
        self.empty.setVisible(False)
        self.canvas_layout.addWidget(self.empty)

        self.content = QWidget()
        self.content_layout = QVBoxLayout(self.content)
        self.content_layout.setContentsMargins(0, 0, 0, 0)
        self.content_layout.setSpacing(14)
        self.canvas_layout.addWidget(self.content)

        # Executive summary
        exec_card = GlassCard()
        self.exec_title = make_label("Executive summary", "sectionTitle")
        exec_card.vbox.addWidget(self.exec_title)
        self.exec_summary = make_label("", "muted", wrap=True, selectable=True)
        exec_card.vbox.addWidget(self.exec_summary)
        self.exec_facts = make_label("", "hintLabel", wrap=True, selectable=True)
        exec_card.vbox.addWidget(self.exec_facts)
        self.content_layout.addWidget(exec_card)

        # Charts row
        charts_row = QHBoxLayout()
        charts_row.setSpacing(14)
        class_card = GlassCard()
        class_card.add_header("Productivity classification (D)", subtitle="Estimated time by classification; uncertain stays uncertain")
        self.class_bar = StackedBar(height=86)
        class_card.vbox.addWidget(self.class_bar)
        self.class_note = make_label("", "hintLabel", wrap=True)
        class_card.vbox.addWidget(self.class_note)
        class_card.vbox.addStretch(1)
        charts_row.addWidget(class_card, 4)

        cat_card = GlassCard()
        cat_card.add_header("Time by category (C)", subtitle="Estimated minutes attributed to each canonical category")
        self.cat_bars = BarList(empty_text="No category data")
        cat_card.vbox.addWidget(self.cat_bars)
        cat_card.vbox.addStretch(1)
        charts_row.addWidget(cat_card, 4)
        self.content_layout.addLayout(charts_row)

        hourly_card = GlassCard()
        hourly_card.add_header("Activity by hour (B)", subtitle="Observed evidence grouped by hour; bar segments show categories, heights show estimated minutes")
        self.hourly = HourlyChart(height=196)
        hourly_card.vbox.addWidget(self.hourly)
        self.content_layout.addWidget(hourly_card)

        # Section cards D–G in a grid
        self.section_cards: dict[str, dict[str, Any]] = {}
        grid = QGridLayout()
        grid.setSpacing(14)
        for index, (letter, title) in enumerate([
            ("D", "Productivity Classification Analysis"),
            ("E", "Focus & Work Pattern Analysis"),
            ("F", "Learning & Skill Development Analysis"),
            ("G", "Distractions, Interruptions & Context Switches"),
        ]):
            card = GlassCard()
            card.add_header(title)
            paragraphs = make_label("", "muted", wrap=True, selectable=True)
            card.vbox.addWidget(paragraphs)
            bullets = make_label("", "hintLabel", wrap=True, selectable=True)
            card.vbox.addWidget(bullets)
            card.vbox.addStretch(1)
            grid.addWidget(card, index // 2, index % 2)
            self.section_cards[letter] = {"card": card, "paragraphs": paragraphs, "bullets": bullets}
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        self.content_layout.addLayout(grid)

        # Recommendations
        rec_card = GlassCard()
        rec_card.add_header("Recommendations & next steps (H)", subtitle="Evidence-based prompts generated by deterministic rules, each linked to the observation that triggered it")
        self.rec_box = QVBoxLayout()
        self.rec_box.setSpacing(9)
        rec_card.vbox.addLayout(self.rec_box)
        self.rec_empty = make_label(
            "No recommendation was generated because the day has too little evidence for specific suggestions.",
            "muted", wrap=True,
        )
        rec_card.vbox.addWidget(self.rec_empty)
        self.content_layout.addWidget(rec_card)

        # Quality and limitations
        quality_card = GlassCard()
        quality_card.add_header("Data quality & limitations")
        self.quality_label = make_label("", "muted", wrap=True, selectable=True)
        quality_card.vbox.addWidget(self.quality_label)
        self.limitations_label = make_label("", "hintLabel", wrap=True, selectable=True)
        quality_card.vbox.addWidget(self.limitations_label)
        self.content_layout.addWidget(quality_card)
        self.content_layout.addStretch(1)

    # ------------------------------------------------------------------ navigation
    def show_date(self, day: date | str) -> None:
        target = date.fromisoformat(str(day)[:10]) if isinstance(day, str) else day
        self._date = target
        self.date_edit.blockSignals(True)
        self.date_edit.setDate(QDate(target.year, target.month, target.day))
        self.date_edit.blockSignals(False)
        self.refresh()

    def _shift_day(self, days: int) -> None:
        self.show_date(self._date + timedelta(days=days))

    def _on_date_edit(self, qdate: QDate) -> None:
        target = date(qdate.year(), qdate.month(), qdate.day())
        if target != self._date:
            self._date = target
            self.refresh()

    def _toggle_explain(self) -> None:
        self.explain.setVisible(not self.explain.isVisible())

    # ------------------------------------------------------------------ refresh
    def refresh(self) -> None:
        app = self.ctx.app
        day_str = self._date.isoformat()
        try:
            app.daily_analyzer.refresh_if_changed(day_str)
        except Exception:
            pass
        summary = app.db.get_daily_summary(day_str)
        analysis = (summary or {}).get("analysis") or {}
        has_analysis = bool(analysis.get("sections"))
        self.content.setVisible(has_analysis)
        self.empty.setVisible(not has_analysis)
        if not has_analysis:
            return

        sections = {str(sec.get("id")): sec for sec in analysis.get("sections", []) if isinstance(sec, dict)}
        sec_a = sections.get("A") or {}
        self.exec_title.setText(f"Executive summary — {self._date.strftime('%A, %d %B %Y')}")
        self.exec_summary.setText("\n\n".join(sec_a.get("paragraphs") or []))
        fact_lines: list[str] = []
        for fact in sec_a.get("facts") or []:
            if isinstance(fact, dict):
                label = str(fact.get("label") or "").strip()
                value = str(fact.get("value") or "").strip()
                if label or value:
                    fact_lines.append(f"• {label}: {value}" if label else f"• {value}")
            elif fact:
                fact_lines.append(f"• {fact}")
        self.exec_facts.setText("\n".join(fact_lines))
        facts = fact_lines
        self.exec_facts.setVisible(bool(facts))

        # Classification
        class_dist = summary.get("classification_distribution") or {}
        self.class_bar.set_rows(classification_rows(class_dist))
        quality = analysis.get("quality") or {}
        conf = float(quality.get("mean_model_confidence") or 0.0)
        low = int(quality.get("low_confidence_count") or 0)
        unique_n = int(quality.get("unique_analysis_count") or 0)
        self.class_note.setText(
            f"Mean model confidence {conf * 100:.0f}% across {unique_n} unique analysis/analyses "
            f"({low} low-confidence observation{'s' if low != 1 else ''}). Low-confidence or unclassifiable observations are kept as "
            "“uncertain” instead of being guessed into productive or distracting."
        )

        # Category bars
        cat_dist = summary.get("category_distribution") or {}
        total_min = float(summary.get("observed_minutes") or 0.0) or 1.0
        items = sorted(cat_dist.items(), key=lambda kv: -float(kv[1] or 0))[:9]
        max_val = max([float(v or 0) for _k, v in items] + [0.0001])
        self.cat_bars.set_rows([
            {
                "label": name,
                "value_text": f"{float(mins or 0):.1f} min est. · {100 * float(mins or 0) / total_min:.0f}%",
                "fraction": float(mins or 0) / max_val,
                "color": theme.category_color(name),
            }
            for name, mins in items
        ])

        # Hourly chart from a fresh non-persisting aggregation
        try:
            snapshot = app.aggregator.collect(self._date, rebuild_sessions=False)
            self.hourly.set_data(snapshot.get("hourly_seconds") or {})
        except Exception:
            self.hourly.set_data({})

        # Section cards D–G
        for letter in ("D", "E", "F", "G"):
            section = sections.get(letter) or {}
            refs = self.section_cards[letter]
            paragraphs = [str(p) for p in (section.get("paragraphs") or []) if p]
            bullets = [str(b) for b in (section.get("bullets") or []) if b]
            if not paragraphs and not bullets:
                refs["card"].setVisible(False)
                continue
            refs["card"].setVisible(True)
            refs["paragraphs"].setText("\n\n".join(paragraphs))
            refs["bullets"].setText("\n".join(f"• {b}" for b in bullets))
            refs["bullets"].setVisible(bool(bullets))

        # Recommendations
        while self.rec_box.count():
            item = self.rec_box.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        recs = analysis.get("recommendations") or app.db.list_recommendations(day_str)
        self.rec_empty.setVisible(not recs)
        for rec in recs[:8]:
            self.rec_box.addWidget(self._rec_row(rec))

        # Quality / limitations
        counts = analysis.get("counts") or {}
        q_lines = [
            f"Model used for vision analysis: {quality.get('model_used') or 'none yet'}. "
            f"Analyses: {unique_n} unique, {int(quality.get('low_confidence_count') or 0)} low-confidence.",
            f"Captures: {int(counts.get('total', 0))} total · {int(counts.get('analyzed', 0))} analyzed · "
            f"{int(counts.get('duplicate', 0))} near-identical duplicates · "
            f"{int(counts.get('pending', 0)) + int(counts.get('analyzing', 0))} pending · "
            f"{int(counts.get('failed', 0))} failed · {int(counts.get('sensitive', 0))} sensitive (withheld) · "
            f"{int(counts.get('skipped', 0))} excluded by privacy rules.",
        ]
        if counts.get("pending") or counts.get("analyzing"):
            q_lines.append("Some captures are still waiting for local analysis; totals may change when they finish.")
        self.quality_label.setText("\n".join(q_lines))
        limitations = [str(item) for item in (analysis.get("limitations") or []) if item]
        self.limitations_label.setText("\n".join(f"• {lim}" for lim in limitations))
        self.limitations_label.setVisible(bool(limitations))

    def _rec_row(self, rec: dict[str, Any]) -> QFrame:
        frame = QFrame()
        frame.setObjectName("recCard")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(14, 11, 14, 11)
        layout.setSpacing(4)
        top = QHBoxLayout()
        top.setSpacing(8)
        category = str(rec.get("category") or "general").replace("_", " ").title()
        accent = {
            "focus": theme.MINT,
            "breaks": theme.SKY,
            "distraction": theme.PEACH,
            "learning": theme.LILAC,
            "planning": theme.GOLD,
            "data_quality": theme.MUTED,
            "wellbeing": theme.PINK,
        }.get(str(rec.get("category") or ""), theme.MINT)
        top.addWidget(Pill(category, accent))
        top.addStretch(1)
        confidence = float(rec.get("confidence") or 0.0)
        if confidence:
            top.addWidget(make_label(f"rule confidence {confidence * 100:.0f}%", "hintLabel"))
        layout.addLayout(top)
        layout.addWidget(make_label(str(rec.get("text") or ""), "cardTitle", wrap=True))
        rationale = str(rec.get("rationale") or "")
        if rationale:
            layout.addWidget(make_label(rationale, "muted", wrap=True))
        evidence = [str(e) for e in (rec.get("evidence") or []) if e]
        if evidence:
            layout.addWidget(make_label("Evidence: " + " · ".join(evidence[:4]), "hintLabel", wrap=True))
        return frame
