"""Activity Timeline page: day navigation, filters and grouped session evidence."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDateEdit,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from app.activity.activity_classifier import CANONICAL_CATEGORIES as CATEGORIES
from app.ui import theme
from app.ui.context import UiContext
from app.ui.widgets import (
    BarList,
    EmptyState,
    GlassCard,
    Pill,
    StackedBar,
    classification_rows,
    make_button,
    make_label,
)
from app.ui.views.overview import hhmm
from app.utils.time_utils import format_duration, now_local

CLASSIFICATION_LABELS = {
    "productive": "Productive",
    "neutral": "Neutral",
    "distracting": "Distracting",
    "uncertain": "Uncertain",
}


class ActivityPage(QWidget):
    def __init__(self, ctx: UiContext, parent: QWidget | None = None):
        super().__init__(parent)
        self.ctx = ctx
        self._date: date = now_local().date()
        self._sessions: list[dict[str, Any]] = []
        self._cards: list[tuple[dict[str, Any], QFrame]] = []
        self._build()
        self.refresh()

    # ------------------------------------------------------------------ layout
    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 22, 28, 0)
        outer.setSpacing(12)

        controls = QHBoxLayout()
        controls.setSpacing(8)
        self.prev_btn = make_button("‹", "ghostButton", tooltip="Previous day")
        self.prev_btn.setFixedWidth(38)
        self.prev_btn.clicked.connect(lambda: self._shift_day(-1))
        controls.addWidget(self.prev_btn)
        self.date_edit = QDateEdit()
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("ddd, dd MMM yyyy")
        self.date_edit.setDate(QDate(self._date.year, self._date.month, self._date.day))
        self.date_edit.setFixedWidth(168)
        self.date_edit.dateChanged.connect(self._on_date_edit)
        controls.addWidget(self.date_edit)
        self.next_btn = make_button("›", "ghostButton", tooltip="Next day")
        self.next_btn.setFixedWidth(38)
        self.next_btn.clicked.connect(lambda: self._shift_day(1))
        controls.addWidget(self.next_btn)
        self.today_btn = make_button("Today", "softButton")
        self.today_btn.clicked.connect(lambda: self.show_date(now_local().date()))
        controls.addWidget(self.today_btn)
        controls.addStretch(1)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Filter by app, task or evidence…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setFixedWidth(240)
        self.search_edit.textChanged.connect(self._apply_filters)
        controls.addWidget(self.search_edit)
        self.category_filter = QComboBox()
        self.category_filter.addItem("All categories", "")
        for category in CATEGORIES:
            self.category_filter.addItem(category, category)
        self.category_filter.setFixedWidth(190)
        self.category_filter.currentIndexChanged.connect(self._apply_filters)
        controls.addWidget(self.category_filter)
        self.class_filter = QComboBox()
        self.class_filter.addItem("All classifications", "")
        for key in ("productive", "neutral", "distracting", "uncertain"):
            self.class_filter.addItem(CLASSIFICATION_LABELS[key], key)
        self.class_filter.setFixedWidth(160)
        self.class_filter.currentIndexChanged.connect(self._apply_filters)
        controls.addWidget(self.class_filter)
        outer.addLayout(controls)

        # Scrollable content
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setObjectName("pageScroll")
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        canvas = QWidget()
        canvas.setObjectName("pageCanvas")
        self.canvas_layout = QVBoxLayout(canvas)
        self.canvas_layout.setContentsMargins(0, 4, 0, 26)
        self.canvas_layout.setSpacing(14)
        scroll.setWidget(canvas)
        outer.addWidget(scroll, 1)

        # Summary card
        summary_card = GlassCard(margins=(20, 16, 20, 16), spacing=12)
        self.summary_title = make_label("Day summary", "cardTitle")
        summary_card.vbox.addWidget(self.summary_title)
        self.summary_facts = make_label("", "muted", wrap=True)
        summary_card.vbox.addWidget(self.summary_facts)
        self.class_bar = StackedBar(height=72, empty_text="Classification appears after local AI analysis")
        summary_card.vbox.addWidget(self.class_bar)
        self.canvas_layout.addWidget(summary_card)

        # Empty state
        self.empty = EmptyState(
            "No sessions for this day",
            "Nothing has been captured and analyzed for the selected date. Enable monitoring on the Overview page and "
            "come back after a few captures — sessions are built automatically from related observations.",
            action_text="Go to Overview",
            mascot_state="sleeping",
        )
        self.empty.actionClicked.connect(lambda: self.ctx.navigate("overview", None))
        self.empty.setVisible(False)
        self.canvas_layout.addWidget(self.empty)

        self.filter_empty = make_label("No sessions match the current filters.", "muted", align=Qt.AlignmentFlag.AlignCenter)
        self.filter_empty.setVisible(False)
        self.canvas_layout.addWidget(self.filter_empty)

        self.sessions_layout = QVBoxLayout()
        self.sessions_layout.setSpacing(12)
        self.canvas_layout.addLayout(self.sessions_layout)
        self.canvas_layout.addStretch(1)

    # ------------------------------------------------------------------ date controls
    def show_date(self, day: date | str) -> None:
        target = date.fromisoformat(str(day)[:10]) if isinstance(day, str) else day
        self._date = target
        qdate = QDate(target.year, target.month, target.day)
        self.date_edit.blockSignals(True)
        self.date_edit.setDate(qdate)
        self.date_edit.blockSignals(False)
        self.refresh()

    def _shift_day(self, days: int) -> None:
        self.show_date(self._date + timedelta(days=days))

    def _on_date_edit(self, qdate: QDate) -> None:
        target = date(qdate.year(), qdate.month(), qdate.day())
        if target != self._date:
            self._date = target
            self.refresh()

    # ------------------------------------------------------------------ data
    def refresh(self) -> None:
        app = self.ctx.app
        day_str = self._date.isoformat()
        try:
            app.daily_analyzer.refresh_if_changed(day_str)
        except Exception:
            pass
        summary = app.db.get_daily_summary(day_str)
        counts = app.db.day_counts(day_str)
        self._sessions = app.db.list_sessions(day_str)
        self.today_btn.setEnabled(self._date != now_local().date())
        self.next_btn.setEnabled(self._date < now_local().date())

        if summary:
            observed = float(summary.get("observed_minutes") or 0.0)
            coverage = float(summary.get("coverage_minutes") or 0.0)
            unknown = float(summary.get("unknown_minutes") or 0.0)
            analyzed = int(summary.get("analyzed_count") or 0)
            duplicates = int(summary.get("duplicate_count") or 0)
            conf = float(summary.get("data_confidence") or 0.0)
            self.summary_title.setText(
                f"{self._date.strftime('%A, %d %B %Y')} · {len(self._sessions)} session{'s' if len(self._sessions) != 1 else ''}"
            )
            self.summary_facts.setText(
                f"Estimated observed time: {format_duration(observed * 60)} · coverage {format_duration(coverage * 60)} · "
                f"{format_duration(unknown * 60)} inside the observed window without direct observations. "
                f"{int(counts.get('total', 0))} captures: {analyzed} locally analyzed, {duplicates} near-identical duplicates, "
                f"{int(counts.get('pending', 0)) + int(counts.get('analyzing', 0))} pending, "
                f"{int(counts.get('skipped', 0))} skipped, {int(counts.get('failed', 0))} failed. "
                f"Mean model confidence {conf * 100:.0f}%. All durations are estimates."
            )
            rows = classification_rows(summary.get("classification_distribution") or {})
            self.class_bar.set_rows(rows)
        else:
            self.summary_title.setText(f"{self._date.strftime('%A, %d %B %Y')} · no analyzed activity yet")
            total = int(counts.get("total", 0))
            if total:
                self.summary_facts.setText(
                    f"{total} capture(s) recorded, {int(counts.get('pending', 0)) + int(counts.get('analyzing', 0))} waiting for local analysis. "
                    "Sessions and estimates appear once the local model has analyzed them."
                )
            else:
                self.summary_facts.setText("No captures were recorded on this date.")
            self.class_bar.set_rows([])

        # rebuild session cards
        while self.sessions_layout.count():
            item = self.sessions_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._cards = []
        for session in self._sessions:
            card = self._session_card(session)
            self.sessions_layout.addWidget(card)
            self._cards.append((session, card))
        has_sessions = bool(self._sessions)
        self.empty.setVisible(not has_sessions)
        self._apply_filters()
        try:
            self.ctx.refresh_shell()
        except Exception:
            pass

    def _session_card(self, session: dict[str, Any]) -> QFrame:
        card = QFrame()
        card.setObjectName("glassCard")
        card.setStyleSheet(
            "QFrame#glassCard { background: qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 rgba(255,255,255,0.06), stop:1 rgba(255,255,255,0.03));"
            " border: 1px solid rgba(255,255,255,0.10); border-radius: 18px; }"
        )
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 15, 18, 15)
        layout.setSpacing(8)

        header = QHBoxLayout()
        header.setSpacing(8)
        start_s, end_s = hhmm(session.get("start_time")), hhmm(session.get("end_time"))
        header.addWidget(make_label(f"{start_s} – {end_s}", "sectionTitle"))
        header.addWidget(Pill(f"~{format_duration(session.get('observed_seconds', 0))} est.", theme.MINT))
        category = str(session.get("activity_category") or "Idle or Uncertain")
        header.addWidget(Pill(category, theme.category_color(category)))
        classification = str(session.get("classification") or "uncertain").lower()
        header.addWidget(Pill(CLASSIFICATION_LABELS.get(classification, classification.title()), theme.classification_color(classification)))
        header.addStretch(1)
        conf = float(session.get("confidence") or 0.0)
        header.addWidget(make_label(f"{conf * 100:.0f}% confidence", "hintLabel"))
        layout.addLayout(header)

        desc_row = QHBoxLayout()
        desc_row.setSpacing(10)
        app_name = str(session.get("primary_application") or "Unknown")
        app_label = make_label(app_name, "cardTitle")
        app_label.setMinimumWidth(150)
        desc_row.addWidget(app_label, 0, Qt.AlignmentFlag.AlignTop)
        desc = make_label(str(session.get("task_description") or "No description available."), "muted", wrap=True)
        desc_row.addWidget(desc, 1)
        layout.addLayout(desc_row)

        apps = [str(a) for a in (session.get("applications") or []) if a]
        if len(apps) > 1:
            layout.addWidget(make_label("Applications seen: " + "  ·  ".join(apps[:8]), "hintLabel", wrap=True))

        evidence = [str(e) for e in (session.get("evidence") or []) if e][:4]
        if evidence:
            ev_box = QVBoxLayout()
            ev_box.setSpacing(2)
            ev_box.addWidget(make_label("Observed evidence", "statLabel"))
            for line in evidence:
                row = QHBoxLayout()
                row.setSpacing(8)
                dot = make_label("•", "hintLabel")
                dot.setStyleSheet("color: #8be9d0;")
                dot.setAlignment(Qt.AlignmentFlag.AlignTop)
                row.addWidget(dot, 0, Qt.AlignmentFlag.AlignTop)
                row.addWidget(make_label(line, "muted", wrap=True), 1)
                ev_box.addLayout(row)
            layout.addLayout(ev_box)

        segments = session.get("segments") or []
        if len(segments) > 1:
            seg_lines = []
            for segment in segments[:6]:
                seg_lines.append(
                    f"{hhmm(segment.get('start_time'))}–{hhmm(segment.get('end_time'))} · "
                    f"{segment.get('application') or 'Unknown'} · {segment.get('activity_category') or ''} · "
                    f"~{format_duration(segment.get('observed_seconds', 0))} est."
                )
            if len(segments) > 6:
                seg_lines.append(f"+ {len(segments) - 6} more segment(s)")
            layout.addWidget(make_label("Sub-segments\n" + "\n".join(seg_lines), "hintLabel", wrap=True))

        unique_n = session.get("unique_observations")
        dup_n = session.get("duplicate_observations")
        if unique_n is None and dup_n is None:
            footer = f"{int(session.get('screenshot_count') or 0)} observation(s) · durations are estimates"
        else:
            footer = (
                f"{int(session.get('screenshot_count') or 0)} observations "
                f"({int(unique_n or 0)} unique analyzed, {int(dup_n or 0)} near-identical duplicates) · "
                "durations are estimates derived from observation cadence"
            )
        layout.addWidget(make_label(footer, "hintLabel", wrap=True))
        return card

    def _apply_filters(self) -> None:
        query = self.search_edit.text().strip().lower()
        category = self.category_filter.currentData() or ""
        classification = self.class_filter.currentData() or ""
        visible = 0
        for session, card in self._cards:
            haystack = " ".join([
                str(session.get("primary_application") or ""),
                str(session.get("task_description") or ""),
                " ".join(str(a) for a in (session.get("applications") or [])),
                " ".join(str(e) for e in (session.get("evidence") or [])),
                str(session.get("activity_category") or ""),
            ]).lower()
            match = True
            if query and query not in haystack:
                match = False
            if category and str(session.get("activity_category") or "") != category:
                match = False
            if classification and str(session.get("classification") or "").lower() != classification:
                match = False
            card.setVisible(match)
            if match:
                visible += 1
        self.filter_empty.setVisible(bool(self._sessions) and visible == 0)
