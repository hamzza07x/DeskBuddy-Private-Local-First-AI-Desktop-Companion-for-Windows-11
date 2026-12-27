"""Settings page: monitoring, local AI model, privacy/data, goals, reports/email, companion."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QTime, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QScrollArea,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from app.ai.model_manager import MODEL_CATALOG, spec_for_model
from app.core.configuration import (
    DEFAULT_EXCLUDED_APPS,
    DEFAULT_EXCLUDED_TITLE_PATTERNS,
    AppSettings,
)
from app.mascot.states import MascotState
from app.ui import theme
from app.ui.context import UiContext
from app.ui.dialogs import ConfirmDialog, ModelDownloadDialog
from app.ui.widgets import GlassCard, MascotBadge, Pill, make_button, make_label
from app.utils.time_utils import format_duration, now_local, to_iso

SECTIONS: list[tuple[str, str, str]] = [
    ("monitoring", "Monitoring & Capture", "Control what is captured, how often, and when. Nothing is captured unless monitoring is enabled."),
    ("ai", "Local AI & Model", "Choose and download the local Ollama vision model. Screenshots never leave this PC."),
    ("privacy", "Privacy & Data", "Excluded apps and windows, plus full control over the screenshots stored on this PC."),
    ("goals", "Goals & Focus", "Optional context that helps interpretations stay relevant to what you care about."),
    ("reports", "Reports & Email", "Daily report timing and SMTP delivery. Emails are only sent after your explicit approval."),
    ("companion", "Companion", "Pip's size, opacity, animation and position on your desktop."),
]


def _spin(minimum: int, maximum: int, *, step: int = 1, suffix: str = "", special: str = "") -> QSpinBox:
    box = QSpinBox()
    box.setRange(minimum, maximum)
    box.setSingleStep(step)
    if suffix:
        box.setSuffix(suffix)
    if special:
        box.setSpecialValueText(special)
    return box


def _time_edit(value: str) -> QTimeEdit:
    try:
        hour, minute = (int(part) for part in value.split(":")[:2])
    except Exception:
        hour, minute = 9, 0
    edit = QTimeEdit(QTime(hour, minute))
    edit.setDisplayFormat("HH:mm")
    return edit


def _form() -> QFormLayout:
    form = QFormLayout()
    form.setContentsMargins(0, 0, 0, 0)
    form.setHorizontalSpacing(20)
    form.setVerticalSpacing(10)
    form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
    return form


def _row(label: str, widget: QWidget, tooltip: str = "") -> tuple[QLabel, QWidget]:
    caption = make_label(label, "fieldLabel")
    if tooltip:
        caption.setToolTip(tooltip)
        widget.setToolTip(tooltip)
    return caption, widget


def _lines(text: str) -> list[str]:
    return [line.strip() for line in text.replace(",", "\n").splitlines() if line.strip()]


def _scroll_canvas() -> tuple[QScrollArea, QVBoxLayout]:
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setObjectName("pageScroll")
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    canvas = QWidget()
    canvas.setObjectName("pageCanvas")
    layout = QVBoxLayout(canvas)
    layout.setContentsMargins(0, 4, 6, 26)
    layout.setSpacing(14)
    scroll.setWidget(canvas)
    return scroll, layout


class SettingsPage(QWidget):
    def __init__(self, ctx: UiContext, parent: QWidget | None = None):
        super().__init__(parent)
        self.ctx = ctx
        self._loading = False
        self._dirty = False
        self._auto_send_enabled = False
        self._auto_send_approved_at = ""
        self._auto_send_recipient = ""
        self._section_widgets: dict[str, QWidget] = {}
        self._build()
        self.refresh()

    # ================================================================== layout
    def _build(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(28, 22, 28, 20)
        root.setSpacing(20)

        # left navigation
        left = QVBoxLayout()
        left.setSpacing(10)
        left.addWidget(make_label("Settings", "pageTitle"))
        self.nav = QListWidget()
        self.nav.setObjectName("settingsNav")
        self.nav.setFixedWidth(206)
        self.nav.setStyleSheet(
            "QListWidget#settingsNav { background: rgba(255,255,255,0.035); border: 1px solid rgba(255,255,255,0.08);"
            " border-radius: 16px; padding: 8px; }"
            "QListWidget#settingsNav::item { padding: 11px 12px; border-radius: 11px; font-size: 13px; font-weight: 600; color: #b9c5e2; }"
            "QListWidget#settingsNav::item:selected { background: rgba(139,233,208,0.14); color: #a9f4e5; }"
        )
        for key, title, _subtitle in SECTIONS:
            item = QListWidgetItem(title)
            item.setData(Qt.ItemDataRole.UserRole, key)
            self.nav.addItem(item)
        self.nav.currentRowChanged.connect(self._on_nav_changed)
        left.addWidget(self.nav, 1)
        data_dir_btn = make_button("Open data folder", "ghostButton")
        data_dir_btn.clicked.connect(self._open_data_folder)
        left.addWidget(data_dir_btn)
        root.addLayout(left)

        # right column
        right = QVBoxLayout()
        right.setSpacing(10)
        header = QVBoxLayout()
        header.setSpacing(3)
        self.section_title = make_label("Monitoring & Capture", "pageTitle")
        self.section_title.setStyleSheet("font-size: 24px;")
        header.addWidget(self.section_title)
        self.section_subtitle = make_label("", "pageSubtitle", wrap=True)
        header.addWidget(self.section_subtitle)
        right.addLayout(header)

        self.stack = QStackedWidget()
        builders = {
            "monitoring": self._build_monitoring,
            "ai": self._build_ai,
            "privacy": self._build_privacy,
            "goals": self._build_goals,
            "reports": self._build_reports,
            "companion": self._build_companion,
        }
        for key, _title, _subtitle in SECTIONS:
            scroll, layout = _scroll_canvas()
            builders[key](layout)
            layout.addStretch(1)
            self._section_widgets[key] = scroll
            self.stack.addWidget(scroll)
        right.addWidget(self.stack, 1)

        # save bar
        bar = QFrame()
        bar.setObjectName("inlineBox")
        bar_layout = QHBoxLayout(bar)
        bar_layout.setContentsMargins(16, 10, 12, 10)
        bar_layout.setSpacing(10)
        self.save_status = make_label("All changes saved.", "hintLabel", wrap=True)
        bar_layout.addWidget(self.save_status, 1)
        self.revert_btn = make_button("Discard changes", "ghostButton")
        self.revert_btn.clicked.connect(self.refresh)
        bar_layout.addWidget(self.revert_btn)
        self.save_btn = make_button("Save changes", "primaryButton")
        self.save_btn.clicked.connect(self._save)
        bar_layout.addWidget(self.save_btn)
        right.addWidget(bar)
        root.addLayout(right, 1)

    def _card(self, title: str | None = None, subtitle: str | None = None) -> GlassCard:
        card = GlassCard()
        if title:
            card.add_header(title, subtitle=subtitle)
        return card

    # ================================================================== monitoring
    def _build_monitoring(self, layout: QVBoxLayout) -> None:
        card = self._card("Monitoring")
        row = QHBoxLayout()
        row.setSpacing(12)
        self.mon_pill = Pill("Monitoring off", theme.MUTED)
        row.addWidget(self.mon_pill, 0, Qt.AlignmentFlag.AlignTop)
        self.mon_detail = make_label("", "muted", wrap=True)
        row.addWidget(self.mon_detail, 1)
        card.vbox.addLayout(row)
        actions = QHBoxLayout()
        self.mon_btn = make_button("Enable monitoring", "primaryButton")
        self.mon_btn.clicked.connect(self._toggle_monitoring)
        actions.addWidget(self.mon_btn)
        actions.addStretch(1)
        card.vbox.addLayout(actions)
        self.startup_check = QCheckBox("Start DeskBuddy automatically when I sign in to Windows")
        self.startup_check.toggled.connect(self._mark_dirty)
        card.vbox.addWidget(self.startup_check)
        card.vbox.addWidget(make_label(
            "Startup opens DeskBuddy quietly in the system tray. It does not change your monitoring setting — "
            "monitoring stays paused if you paused it.",
            "hintLabel", wrap=True,
        ))
        layout.addWidget(card)

        # Capture card
        card = self._card("Capture", "Screenshots are JPEG files stored in your local data folder. Only the visible screen is captured while monitoring is active.")
        form = _form()
        self.cap_interval = _spin(15, 3600, step=5, suffix=" s")
        form.addRow(*_row("Capture interval", self.cap_interval, "Seconds between screenshots while monitoring is active (15–3600)."))
        self.cap_dimension = _spin(640, 3840, step=64, suffix=" px")
        form.addRow(*_row("Max image dimension", self.cap_dimension, "Longest edge of the stored image. Smaller images use less disk and RAM."))
        self.cap_quality = _spin(40, 95, suffix=" %")
        form.addRow(*_row("JPEG quality", self.cap_quality))
        self.cap_retention = _spin(1, 365, suffix=" day(s)")
        form.addRow(*_row("Delete screenshots after", self.cap_retention, "Raw screenshots older than this are deleted automatically and the deletion is verified."))
        self.cap_scope = QComboBox()
        self.cap_scope.addItem("Active monitor (where the cursor is)", "active_monitor")
        self.cap_scope.addItem("All monitors combined", "all_monitors")
        form.addRow(*_row("Capture scope", self.cap_scope))
        self.cap_delete_after = QCheckBox("Delete the raw image immediately after a successful analysis (keeps the text analysis)")
        form.addRow(self.cap_delete_after)
        self.cap_dedupe = QCheckBox("Skip near-identical screenshots with perceptual hashing (pHash), but count them as observations")
        form.addRow(self.cap_dedupe)
        self.cap_dedupe_threshold = _spin(0, 20)
        form.addRow(*_row("pHash tolerance (Hamming distance)", self.cap_dedupe_threshold, "0 = identical only; 4 is a good default for small UI changes."))
        self.cap_dedupe_window = _spin(1, 1440, suffix=" min")
        form.addRow(*_row("Duplicate comparison window", self.cap_dedupe_window))
        self.cap_min_disk = _spin(100, 100000, step=100, suffix=" MB")
        form.addRow(*_row("Pause if free disk space is below", self.cap_min_disk))
        card.vbox.addLayout(form)
        layout.addWidget(card)

        # Schedule card
        card = self._card("Active schedule", "Optional. When enabled, captures only happen on selected days inside the time window. Captures never happen while Windows is locked or a UAC/secure prompt is showing.")
        self.sched_enabled = QCheckBox("Only capture during the days and hours below")
        card.vbox.addWidget(self.sched_enabled)
        days_row = QHBoxLayout()
        days_row.setSpacing(8)
        self.day_checks: list[QCheckBox] = []
        for label in ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"):
            check = QCheckBox(label)
            self.day_checks.append(check)
            days_row.addWidget(check)
        days_row.addStretch(1)
        card.vbox.addLayout(days_row)
        times = QHBoxLayout()
        times.setSpacing(10)
        times.addWidget(make_label("From", "fieldLabel"))
        self.sched_start = _time_edit("09:00")
        times.addWidget(self.sched_start)
        times.addSpacing(8)
        times.addWidget(make_label("to", "fieldLabel"))
        self.sched_end = _time_edit("22:00")
        times.addWidget(self.sched_end)
        times.addStretch(1)
        card.vbox.addLayout(times)
        layout.addWidget(card)

    def _toggle_monitoring(self) -> None:
        settings = self.ctx.settings()
        if not settings.onboarding_complete:
            self.ctx.navigate("onboarding", None)
            return
        try:
            if settings.monitoring_enabled:
                self.ctx.app.pause_monitoring()
                self.ctx.notify("Monitoring paused. Nothing is being captured or analyzed.", "info")
            else:
                self.ctx.app.resume_monitoring()
                self.ctx.notify("Monitoring resumed — captures are starting.", "info")
        except Exception as exc:  # noqa: BLE001
            self.ctx.notify(f"Could not change monitoring: {exc}", "error")
        self._refresh_monitoring(settings=self.ctx.settings())
        self.ctx.refresh_shell()

    def _refresh_monitoring(self, settings: AppSettings) -> None:
        monitoring = self.ctx.app.monitoring_state()
        active = bool(monitoring.active)
        accent = theme.MINT if active else (theme.GOLD if monitoring.reason in {"paused", "outside_schedule"} else theme.MUTED)
        self.mon_pill.set_accent(accent, monitoring.label)
        self.mon_detail.setText(monitoring.detail)
        if not settings.onboarding_complete:
            self.mon_btn.setText("Set up monitoring")
            self.mon_btn.setObjectName("primaryButton")
        elif settings.monitoring_enabled:
            self.mon_btn.setText("Pause monitoring")
            self.mon_btn.setObjectName("ghostButton")
        else:
            self.mon_btn.setText("Resume monitoring")
            self.mon_btn.setObjectName("primaryButton")
        self.mon_btn.style().unpolish(self.mon_btn)
        self.mon_btn.style().polish(self.mon_btn)

    # ================================================================== AI
    def _build_ai(self, layout: QVBoxLayout) -> None:
        card = self._card("Local AI engine")
        row = QHBoxLayout()
        row.setSpacing(12)
        self.ai_pill = Pill("Checking…", theme.MUTED)
        row.addWidget(self.ai_pill, 0, Qt.AlignmentFlag.AlignTop)
        text_col = QVBoxLayout()
        text_col.setSpacing(3)
        self.ai_message = make_label("Checking local Ollama status…", "cardTitle", wrap=True)
        text_col.addWidget(self.ai_message)
        self.ai_hint = make_label("", "hintLabel", wrap=True)
        self.ai_hint.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        text_col.addWidget(self.ai_hint)
        row.addLayout(text_col, 1)
        card.vbox.addLayout(row)
        self.ai_hw = make_label("", "hintLabel", wrap=True)
        card.vbox.addWidget(self.ai_hw)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.ai_refresh_btn = make_button("Refresh status", "softButton")
        self.ai_refresh_btn.clicked.connect(lambda: self._fetch_model_status(auto_start=False, announce=True))
        actions.addWidget(self.ai_refresh_btn)
        self.ai_start_btn = make_button("Start Ollama", "ghostButton", tooltip="Launch the local Ollama background server")
        self.ai_start_btn.clicked.connect(lambda: self._fetch_model_status(auto_start=True, announce=True))
        actions.addWidget(self.ai_start_btn)
        self.ai_download_btn = make_button("Download model…", "lilacButton")
        self.ai_download_btn.clicked.connect(lambda: self._download_model(self.ai_model.currentText().strip()))
        actions.addWidget(self.ai_download_btn)
        actions.addStretch(1)
        card.vbox.addLayout(actions)
        layout.addWidget(card)

        # Model catalog
        card = self._card("Model catalog", "Larger models give richer descriptions but are slower on CPU and need more RAM. Nothing is downloaded until you approve it.")
        self.catalog_box = QVBoxLayout()
        self.catalog_box.setSpacing(9)
        card.vbox.addLayout(self.catalog_box)
        layout.addWidget(card)

        # Engine form
        card = self._card("Model & performance", "Defaults are tuned for a 16 GB CPU-only laptop: Qwen3-VL 2B Instruct, one analysis at a time, CPU-first.")
        form = _form()
        self.ai_base_url = QLineEdit()
        self.ai_base_url.setPlaceholderText("http://127.0.0.1:11434")
        form.addRow(*_row("Ollama URL (loopback only)", self.ai_base_url, "Only 127.0.0.1, localhost or ::1 are accepted so screenshots can never be sent to a remote server."))
        self.ai_model = QComboBox()
        self.ai_model.setEditable(True)
        for name in MODEL_CATALOG:
            self.ai_model.addItem(name)
        self.ai_model.currentTextChanged.connect(self._mark_dirty)
        form.addRow(*_row("Primary model", self.ai_model, "Used for normal analysis. qwen3-vl:2b-instruct is recommended on this hardware."))
        self.ai_light_model = QComboBox()
        self.ai_light_model.setEditable(True)
        for name in MODEL_CATALOG:
            self.ai_light_model.addItem(name)
        self.ai_light_model.currentTextChanged.connect(self._mark_dirty)
        form.addRow(*_row("Low-resource model", self.ai_light_model, "Used automatically when Low-resource mode is on."))
        self.ai_device = QComboBox()
        self.ai_device.addItem("CPU only (recommended — keeps the iGPU free)", "cpu")
        self.ai_device.addItem("Auto (let Ollama choose)", "auto")
        self.ai_device.addItem("GPU first (only if Ollama supports your GPU)", "gpu")
        form.addRow(*_row("Compute device hint", self.ai_device))
        self.ai_threads = _spin(1, 64)
        form.addRow(*_row("CPU threads", self.ai_threads, "Leave a few logical cores free for Windows and your apps. 8 of 12 is a good default."))
        self.ai_low_resource = QCheckBox("Low-resource mode: smaller images, less frequent analysis, fewer threads, sequential queue")
        form.addRow(self.ai_low_resource)
        self.ai_low_interval = _spin(30, 3600, step=10, suffix=" s")
        form.addRow(*_row("Low-resource analysis interval", self.ai_low_interval, "Minimum seconds between analyses while low-resource mode is on."))
        self.ai_low_threads = _spin(1, 64)
        form.addRow(*_row("Low-resource CPU threads", self.ai_low_threads))
        self.ai_low_dimension = _spin(480, 1920, step=64, suffix=" px")
        form.addRow(*_row("Low-resource image size", self.ai_low_dimension))
        self.ai_min_interval = _spin(0, 3600, step=5, suffix=" s")
        form.addRow(*_row("Minimum analysis interval", self.ai_min_interval, "Lower bound between inference starts. 0 means as fast as the queue allows."))
        self.ai_queue = _spin(1, 200)
        form.addRow(*_row("In-memory AI queue size", self.ai_queue))
        self.ai_backlog = _spin(5, 1000)
        form.addRow(*_row("Maximum pending backlog", self.ai_backlog, "If more screenshots than this wait for analysis, new captures are skipped with a clear status instead of growing without bound."))
        self.ai_num_ctx = _spin(2048, 16384, step=512)
        form.addRow(*_row("Context tokens", self.ai_num_ctx))
        self.ai_timeout = _spin(30, 3600, step=10, suffix=" s")
        form.addRow(*_row("Inference timeout", self.ai_timeout, "How long to wait for one analysis before cancelling and retrying."))
        self.ai_keep_alive = QLineEdit()
        self.ai_keep_alive.setPlaceholderText("15m")
        form.addRow(*_row("Keep model loaded for", self.ai_keep_alive, "How long Ollama keeps the model in RAM after an analysis (e.g. 15m, 1h)."))
        self.ai_auto_start = QCheckBox("Start the local Ollama server automatically if it isn't running")
        form.addRow(self.ai_auto_start)
        self.ai_pause_load = QCheckBox("Defer analysis while the PC is busy (high CPU load or low free RAM)")
        form.addRow(self.ai_pause_load)
        self.ai_high_load = _spin(40, 100, suffix=" %")
        form.addRow(*_row("High-load CPU threshold", self.ai_high_load))
        self.ai_min_free_ram = _spin(512, 32768, step=128, suffix=" MB")
        form.addRow(*_row("Minimum free RAM before analyzing", self.ai_min_free_ram))
        card.vbox.addLayout(form)
        layout.addWidget(card)

    def _render_catalog(self, status: Any) -> None:
        while self.catalog_box.count():
            item = self.catalog_box.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        installed = [str(name) for name in (getattr(status, "models_installed", None) or [])]
        loaded = [str(name) for name in (getattr(status, "loaded_models", None) or [])]
        specs = [MODEL_CATALOG[name] for name in ("qwen3-vl:2b-instruct", "qwen3-vl:4b-instruct", "qwen3-vl:8b-instruct")]
        for spec in specs:
            frame = QFrame()
            frame.setObjectName("inlineBox")
            box = QVBoxLayout(frame)
            box.setContentsMargins(14, 11, 14, 11)
            box.setSpacing(5)
            top = QHBoxLayout()
            top.setSpacing(8)
            top.addWidget(make_label(spec.label, "cardTitle"))
            top.addWidget(Pill(f"{spec.parameters} params", theme.LILAC))
            is_installed = any(name == spec.name or name.startswith(spec.name.split(":")[0] + ":" + spec.name.split(":")[1] + "-") for name in installed)
            if any(name == spec.name for name in installed):
                top.addWidget(Pill("Installed", theme.MINT))
            elif spec.recommended_default:
                top.addWidget(Pill("Recommended", theme.MINT))
            if any(name == spec.name for name in loaded):
                top.addWidget(Pill("Loaded in RAM", theme.SKY))
            top.addStretch(1)
            box.addLayout(top)
            box.addWidget(make_label(
                f"{spec.speed} · {spec.quality}. Download about {spec.download_gb:.1f} GB; roughly "
                f"{spec.peak_ram_mb / 1024:.1f} GB RAM when loaded. Needs a PC with at least {spec.min_total_ram_gb:.0f} GB RAM. {spec.note}",
                "muted", wrap=True,
            ))
            buttons = QHBoxLayout()
            buttons.setSpacing(8)
            use_btn = make_button("Use as primary", "softButton")
            use_btn.clicked.connect(lambda _=False, name=spec.name: self._use_model(name, primary=True))
            buttons.addWidget(use_btn)
            light_btn = make_button("Use in low-resource mode", "ghostButton")
            light_btn.clicked.connect(lambda _=False, name=spec.name: self._use_model(name, primary=False))
            buttons.addWidget(light_btn)
            buttons.addStretch(1)
            dl_btn = make_button("Installed" if is_installed else "Download…", "ghostButton" if is_installed else "lilacButton")
            dl_btn.setEnabled(not is_installed)
            dl_btn.clicked.connect(lambda _=False, name=spec.name: self._download_model(name))
            buttons.addWidget(dl_btn)
            box.addLayout(buttons)
            self.catalog_box.addWidget(frame)

    def _use_model(self, name: str, *, primary: bool) -> None:
        target = self.ai_model if primary else self.ai_light_model
        target.setCurrentText(name)
        self._mark_dirty()
        self.ctx.notify(
            f"{'Primary' if primary else 'Low-resource'} model set to {name}. Click “Save changes” to apply.",
            "info",
        )

    def _download_model(self, model: str) -> None:
        model = (model or "").strip()
        if not model:
            self.ctx.notify("Choose a model first.", "warn")
            return
        settings = self._try_build_settings()
        if settings is None:
            return
        spec = spec_for_model(model)
        dialog = ModelDownloadDialog(
            self,
            runner=self.ctx.runner,
            model_manager=self.ctx.app.model_manager,
            settings=settings,
            model=model,
            label=spec.label,
            download_gb=spec.download_gb,
            peak_ram_mb=spec.peak_ram_mb,
            note=spec.note,
        )
        dialog.exec()
        result = dialog.status_result or {}
        if result.get("ok"):
            self.ctx.notify(f"{model} is installed and ready.", "info")
            self._fetch_model_status(auto_start=False, announce=False)
        elif result.get("message") and not result.get("cancelled"):
            self.ctx.notify(f"Model download did not complete: {result.get('message')}", "warn")

    def _fetch_model_status(self, *, auto_start: bool = False, announce: bool = False) -> None:
        app = self.ctx.app
        settings = self._try_build_settings(silent=True) or self.ctx.settings()
        self.ctx.model_checking = True
        self.ai_refresh_btn.setEnabled(False)
        self.ai_refresh_btn.setText("Checking…")
        self.ai_message.setText("Checking local Ollama status…")

        def _work() -> Any:
            return app.model_manager.refresh_status(settings, auto_start_server=auto_start)

        def _done(status: Any) -> None:
            self.ai_refresh_btn.setEnabled(True)
            self.ai_refresh_btn.setText("Refresh status")
            self.ctx.model_checking = False
            self.ctx.model_status = status
            self._render_model_status(status)
            self.ctx.refresh_shell()
            if announce:
                self.ctx.notify(status.message, "info" if status.model_available else "warn")

        def _error(message: str) -> None:
            self.ai_refresh_btn.setEnabled(True)
            self.ai_refresh_btn.setText("Refresh status")
            self.ctx.model_checking = False
            self.ctx.notify(f"Could not check Ollama: {message}", "error")

        self.ctx.runner.run(_work, on_done=_done, on_error=_error)

    def update_model_status(self, status: Any | None = None) -> None:
        """Called by the controller when a background model check completes."""
        status = status or self.ctx.model_status
        if self.ctx.model_checking and status is None:
            return
        self.ai_refresh_btn.setEnabled(not self.ctx.model_checking)
        self.ai_refresh_btn.setText("Checking…" if self.ctx.model_checking else "Refresh status")
        if status is not None:
            self.ctx.model_status = status
            self._render_model_status(status)
        else:
            self.ai_message.setText("Status has not been checked yet. Click “Refresh status”.")

    def _render_model_status(self, status: Any) -> None:
        self._render_catalog(status)
        if not status.ollama_installed:
            self.ai_pill.set_accent(theme.DANGER, "Ollama missing")
        elif not status.server_available:
            self.ai_pill.set_accent(theme.GOLD, "Server offline")
        elif not status.model_present:
            self.ai_pill.set_accent(theme.GOLD, "Model not downloaded")
        elif not status.model_available:
            self.ai_pill.set_accent(theme.DANGER, "Not usable")
        else:
            self.ai_pill.set_accent(theme.MINT, "Ready — loaded" if status.model_loaded else "Ready")
        self.ai_message.setText(status.message or "")
        self.ai_hint.setText(status.hint or "")
        self.ai_hint.setVisible(bool(status.hint))
        hw = self.ctx.app.model_manager.hardware()
        gpu = ", ".join(hw.gpu_names) if hw.gpu_names else "no dedicated GPU detected"
        self.ai_hw.setText(
            f"Hardware: {hw.cpu_name} · {hw.physical_cores} cores / {hw.logical_cores} threads · "
            f"{hw.total_ram_gb:.1f} GB RAM · {gpu} · free RAM now {status.free_ram_mb / 1024:.1f} GB. "
            f"Ollama: {status.ollama_path or 'not found'}. Effective model: {status.effective_model}."
        )
        self.ai_start_btn.setVisible(bool(status.ollama_installed and not status.server_available))
        self.ai_download_btn.setEnabled(bool(status.ollama_installed and status.server_available))

    # ================================================================== privacy
    def _build_privacy(self, layout: QVBoxLayout) -> None:
        card = self._card("Excluded apps & windows", "Matching windows are skipped before any image is taken. Patterns are case-insensitive and support * wildcards (e.g. *bank*, signal.exe).")
        card.vbox.addWidget(make_label("Excluded applications (process name or window-app pattern, one per line)", "fieldLabel", wrap=True))
        self.excl_apps = QPlainTextEdit()
        self.excl_apps.setFixedHeight(132)
        self.excl_apps.setPlaceholderText("*keepass*\n*signal*\n…")
        self.excl_apps.textChanged.connect(self._mark_dirty)
        card.vbox.addWidget(self.excl_apps)
        card.vbox.addWidget(make_label("Excluded window title patterns (one per line)", "fieldLabel", wrap=True))
        self.excl_titles = QPlainTextEdit()
        self.excl_titles.setFixedHeight(132)
        self.excl_titles.setPlaceholderText("*password*\n*incognito*\n…")
        self.excl_titles.textChanged.connect(self._mark_dirty)
        card.vbox.addWidget(self.excl_titles)
        buttons = QHBoxLayout()
        restore = make_button("Restore default exclusions", "ghostButton")
        restore.clicked.connect(self._restore_exclusions)
        buttons.addWidget(restore)
        buttons.addStretch(1)
        card.vbox.addLayout(buttons)
        card.vbox.addWidget(make_label(
            "Also always excluded, regardless of these lists: DeskBuddy's own windows, Windows lock / UAC secure desktops, "
            "password fields detected in a capture (sensitive content is purged before storage), and desktop email/password-manager "
            "apps listed by default. On-screen passwords are never readable from a screenshot anyway — only dots are shown.",
            "hintLabel", wrap=True,
        ))
        layout.addWidget(card)

        card = self._card("Stored data on this PC", "Everything lives in your local DeskBuddy data folder. No cloud service receives screenshots, analyses or reports.")
        self.data_label = make_label("", "muted", wrap=True, selectable=True)
        card.vbox.addWidget(self.data_label)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.delete_today_btn = make_button("Delete today's captures…", "ghostButton")
        self.delete_today_btn.clicked.connect(self._delete_today)
        row.addWidget(self.delete_today_btn)
        self.delete_all_btn = make_button("Delete all captures…", "dangerButton")
        self.delete_all_btn.clicked.connect(self._delete_all)
        row.addWidget(self.delete_all_btn)
        self.retention_btn = make_button("Run retention check now", "ghostButton")
        self.retention_btn.clicked.connect(self._run_retention)
        row.addWidget(self.retention_btn)
        row.addStretch(1)
        card.vbox.addLayout(row)
        card.vbox.addWidget(make_label(
            "Deleting captures removes the raw images and their records immediately, and rebuilds affected daily summaries and reports. "
            "Already generated report files stay on disk until you regenerate or delete them.",
            "hintLabel", wrap=True,
        ))
        layout.addWidget(card)

    def _restore_exclusions(self) -> None:
        self.excl_apps.setPlainText("\n".join(DEFAULT_EXCLUDED_APPS))
        self.excl_titles.setPlainText("\n".join(DEFAULT_EXCLUDED_TITLE_PATTERNS))
        self.ctx.notify("Default exclusions restored in the form. Click “Save changes” to apply.", "info")

    def _refresh_data_card(self) -> None:
        app = self.ctx.app
        try:
            info = app.retention_summary()
        except Exception as exc:  # noqa: BLE001
            self.data_label.setText(f"Could not read data summary: {exc}")
            return
        data = info.get("data") or {}
        cutoff = str(info.get("cutoff_iso") or "")[:16].replace("T", " ")
        size_mb = float(data.get("bytes") or 0) / (1024 * 1024)
        self.data_label.setText(
            f"Data folder: {app.paths.root}\n"
            f"Capture records kept: {int(data.get('rows') or 0)} · raw images on disk: {int(data.get('files') or 0)} "
            f"({size_mb:.1f} MB).\n"
            f"Retention: raw screenshots older than {info.get('retention_days')} day(s) are deleted automatically (cutoff {cutoff}).\n"
            "An SQLite database (deskbuddy.db) and rotating logs live beside the screenshots folder. Passwords are never stored there — "
            "email passwords are kept in Windows Credential Manager."
        )

    def _delete_today(self) -> None:
        today = now_local().date().isoformat()
        if not ConfirmDialog.ask(
            self, title="Delete today's captures",
            heading="Delete all raw screenshots and capture records from today?",
            body="This cannot be undone. Today's sessions and insights will be rebuilt from what remains (which may be nothing). Generated report files are not removed.",
            confirm_text="Delete today's captures", danger=True,
        ):
            return
        self._run_delete(today)

    def _delete_all(self) -> None:
        if not ConfirmDialog.ask(
            self, title="Delete all captures",
            heading="Delete every raw screenshot and capture record?",
            body="This permanently removes all stored screenshots and their analyses from DeskBuddy on this PC. Generated HTML/TXT report files and sent-email history remain in your data folder. This cannot be undone.",
            confirm_text="Delete everything", danger=True,
        ):
            return
        self._run_delete(None)

    def _run_delete(self, day: str | None) -> None:
        app = self.ctx.app
        self.delete_all_btn.setEnabled(False)
        self.delete_today_btn.setEnabled(False)
        self.save_status.setText("Deleting captures…")

        def _work():
            return app.delete_captures(day)

        def _done(report: Any) -> None:
            self.delete_all_btn.setEnabled(True)
            self.delete_today_btn.setEnabled(True)
            self.save_status.setText("All changes saved.")
            self.ctx.notify(
                f"Deleted {getattr(report, 'rows_deleted', 0)} capture record(s) and {getattr(report, 'files_deleted', 0)} image file(s)."
                + (f" {getattr(report, 'failed', 0)} file(s) could not be deleted." if getattr(report, "failed", 0) else ""),
                "warn" if getattr(report, "failed", 0) else "info",
            )
            self._refresh_data_card()
            self.ctx.refresh_shell()

        def _error(message: str) -> None:
            self.delete_all_btn.setEnabled(True)
            self.delete_today_btn.setEnabled(True)
            self.ctx.notify(f"Deleting captures failed: {message}", "error")
            self._refresh_data_card()

        self.ctx.runner.run(_work, on_done=_done, on_error=_error)

    def _run_retention(self) -> None:
        app = self.ctx.app
        self.retention_btn.setEnabled(False)

        def _work():
            return app.check_retention()

        def _done(report: Any) -> None:
            self.retention_btn.setEnabled(True)
            self._refresh_data_card()
            message = (
                f"Retention check finished: {getattr(report, 'files_deleted', 0)} expired image(s) deleted, "
                f"{getattr(report, 'rows_updated', 0)} record(s) updated, "
                f"{getattr(report, 'bytes_freed', 0) / (1024 * 1024):.2f} MB freed."
            )
            if getattr(report, "failed", 0):
                message += f" {report.failed} file(s) could not be deleted and will be retried."
            self.ctx.notify(message, "warn" if getattr(report, "failed", 0) else "info")

        def _error(message: str) -> None:
            self.retention_btn.setEnabled(True)
            self.ctx.notify(f"Retention check failed: {message}", "error")

        self.ctx.runner.run(_work, on_done=_done, on_error=_error)

    # ================================================================== goals
    def _build_goals(self, layout: QVBoxLayout) -> None:
        card = self._card("Goals", "Optional. Up to 12 short statements describing what you are working towards (e.g. “Finish the data structures assignment”, “Prepare for the calculus midterm”). They are local-only context used when reports suggest next steps.")
        self.goals_edit = QPlainTextEdit()
        self.goals_edit.setFixedHeight(150)
        self.goals_edit.setPlaceholderText("One goal per line…")
        self.goals_edit.textChanged.connect(self._mark_dirty)
        card.vbox.addWidget(self.goals_edit)
        layout.addWidget(card)
        card = self._card("Focus topics", "Optional. Topics you want to spend more focused time on (e.g. “Python asyncio”, “Linear algebra”, “Thesis chapter 2”).")
        self.focus_edit = QPlainTextEdit()
        self.focus_edit.setFixedHeight(150)
        self.focus_edit.setPlaceholderText("One focus topic per line…")
        self.focus_edit.textChanged.connect(self._mark_dirty)
        card.vbox.addWidget(self.focus_edit)
        layout.addWidget(card)
        layout.addWidget(make_label(
            "Goals and focus topics never leave your PC and are not sent to any AI service. They are saved in your local config file.",
            "hintLabel", wrap=True,
        ))

    # ================================================================== reports & email
    def _build_reports(self, layout: QVBoxLayout) -> None:
        card = self._card("Daily report", "Reports are generated from stored local analyses as self-contained HTML and TXT files (no screenshots embedded).")
        form = _form()
        self.rep_time = _time_edit("22:00")
        form.addRow(*_row("Daily report time", self.rep_time, "On each check after this time, today's report is (re)generated automatically."))
        self.rep_auto = QCheckBox("Generate the daily report automatically")
        form.addRow(self.rep_auto)
        self.rep_attach = QCheckBox("Attach the generated HTML report to report emails (plain-text + HTML body are always included)")
        form.addRow(self.rep_attach)
        card.vbox.addLayout(form)
        layout.addWidget(card)

        card = self._card("Email delivery (SMTP)", "DeskBuddy never sends email silently. You preview every report email and approve it explicitly. Screenshots are never attached.")
        self.email_enabled = QCheckBox("Enable email delivery for reports")
        card.vbox.addWidget(self.email_enabled)
        form = _form()
        self.email_host = QLineEdit()
        self.email_host.setPlaceholderText("smtp.gmail.com")
        form.addRow(*_row("SMTP host", self.email_host))
        self.email_port = _spin(1, 65535)
        form.addRow(*_row("SMTP port", self.email_port, "587 for STARTTLS, 465 for SSL/TLS."))
        self.email_security = QComboBox()
        self.email_security.addItem("STARTTLS (port 587)", "starttls")
        self.email_security.addItem("SSL/TLS (port 465)", "ssl")
        form.addRow(*_row("Security", self.email_security))
        self.email_username = QLineEdit()
        self.email_username.setPlaceholderText("your account or full email address")
        form.addRow(*_row("Username", self.email_username))
        self.email_sender = QLineEdit()
        self.email_sender.setPlaceholderText("you@example.com")
        form.addRow(*_row("From (sender)", self.email_sender))
        self.email_recipient = QLineEdit()
        self.email_recipient.setPlaceholderText("reports@example.com")
        self.email_recipient.textChanged.connect(self._render_auto_send)
        form.addRow(*_row("To (recipient)", self.email_recipient))
        self.email_timeout = _spin(5, 120, suffix=" s")
        form.addRow(*_row("SMTP timeout", self.email_timeout))
        card.vbox.addLayout(form)

        # password row
        pwd_row = QHBoxLayout()
        pwd_row.setSpacing(8)
        pwd_row.addWidget(make_label("SMTP password / app password", "fieldLabel"))
        self.email_password = QLineEdit()
        self.email_password.setEchoMode(QLineEdit.EchoMode.Password)
        self.email_password.setPlaceholderText("Stored in Windows Credential Manager")
        pwd_row.addWidget(self.email_password, 1)
        self.save_pwd_btn = make_button("Save password", "softButton")
        self.save_pwd_btn.clicked.connect(self._save_password)
        pwd_row.addWidget(self.save_pwd_btn)
        self.clear_pwd_btn = make_button("Forget", "ghostButton")
        self.clear_pwd_btn.clicked.connect(self._clear_password)
        pwd_row.addWidget(self.clear_pwd_btn)
        card.vbox.addLayout(pwd_row)
        self.password_state = make_label("", "hintLabel", wrap=True)
        card.vbox.addWidget(self.password_state)
        card.vbox.addWidget(make_label(
            "The password is never written to config.json, logs, the database or source code. Gmail and Outlook usually require an app password "
            "with 2-step verification enabled. Many providers use port 587 + STARTTLS; some use port 465 + SSL/TLS.",
            "hintLabel", wrap=True,
        ))

        test_row = QHBoxLayout()
        test_row.setSpacing(8)
        self.test_conn_btn = make_button("Test connection", "softButton")
        self.test_conn_btn.clicked.connect(self._test_connection)
        test_row.addWidget(self.test_conn_btn)
        self.test_mail_btn = make_button("Send test email…", "ghostButton")
        self.test_mail_btn.clicked.connect(self._send_test_email)
        test_row.addWidget(self.test_mail_btn)
        test_row.addStretch(1)
        card.vbox.addLayout(test_row)
        self.email_test_result = make_label("", "hintLabel", wrap=True)
        card.vbox.addWidget(self.email_test_result)
        layout.addWidget(card)

        # Auto-send
        card = self._card("Automatic sending", "A separate, explicit opt-in. Without it, every report email needs your approval in the preview dialog.")
        self.auto_send_state = make_label("", "muted", wrap=True)
        card.vbox.addWidget(self.auto_send_state)
        row = QHBoxLayout()
        self.auto_send_btn = make_button("Enable automatic daily sending…", "ghostButton")
        self.auto_send_btn.clicked.connect(self._toggle_auto_send)
        row.addWidget(self.auto_send_btn)
        row.addStretch(1)
        card.vbox.addLayout(row)
        card.vbox.addWidget(make_label(
            "When enabled and saved, DeskBuddy may email each day's report to the approved recipient right after the report is generated — once per "
            "report date and recipient. Duplicate sends are blocked in the database, and changing the recipient or regenerating a report after sending "
            "does not bypass that protection. You can revoke this at any time.",
            "hintLabel", wrap=True,
        ))
        layout.addWidget(card)

    def _render_auto_send(self) -> None:
        if not hasattr(self, "auto_send_state"):
            return
        recipient = self.email_recipient.text().strip() if hasattr(self, "email_recipient") else ""
        if self._auto_send_enabled and self._auto_send_approved_at:
            if self._auto_send_recipient and recipient and self._auto_send_recipient != recipient:
                self.auto_send_state.setText(
                    f"Approved for {self._auto_send_recipient} at {self._auto_send_approved_at[:16].replace('T', ' ')} — "
                    f"but the recipient field now says {recipient}. Saving will revoke the approval because the recipient changed."
                )
            else:
                self.auto_send_state.setText(
                    f"Automatic daily sending is approved for {self._auto_send_recipient or recipient} "
                    f"(approved {self._auto_send_approved_at[:16].replace('T', ' ')}). Click “Save changes” to persist."
                )
            self.auto_send_btn.setText("Revoke automatic sending")
            self.auto_send_btn.setObjectName("dangerButton")
        else:
            self.auto_send_state.setText(
                "Automatic daily sending is off. Reports are only emailed after you preview and approve each one."
            )
            self.auto_send_btn.setText("Enable automatic daily sending…")
            self.auto_send_btn.setObjectName("ghostButton")
        self.auto_send_btn.style().unpolish(self.auto_send_btn)
        self.auto_send_btn.style().polish(self.auto_send_btn)

    def _toggle_auto_send(self) -> None:
        if self._auto_send_enabled:
            if not ConfirmDialog.ask(
                self, title="Revoke automatic sending",
                heading="Revoke approval for automatic daily emails?",
                body="Reports will only be emailed after you preview and approve each email. Click “Save changes” to persist this.",
                confirm_text="Revoke approval", danger=True,
            ):
                return
            self._auto_send_enabled = False
            self._auto_send_approved_at = ""
            self._auto_send_recipient = ""
            self._mark_dirty()
            self._render_auto_send()
            return
        recipient = self.email_recipient.text().strip()
        if not recipient or "@" not in recipient:
            self.ctx.notify("Enter the recipient email address first, then approve automatic sending.", "warn")
            return
        try:
            settings = self._try_build_settings()
        except Exception:
            settings = None
        if settings is None:
            return
        if not (settings.email.smtp_host and settings.email.sender and settings.email.enabled):
            self.ctx.notify("Enable email delivery and enter the SMTP host and sender address first.", "warn")
            return
        if not ConfirmDialog.ask(
            self, title="Enable automatic daily sending",
            heading=f"Allow DeskBuddy to email reports to {recipient} automatically?",
            body=(
                "After a daily report is generated, DeskBuddy will send it to this recipient without showing the preview dialog first. "
                "Each report date can only be sent once to this recipient; duplicates are blocked. Screenshots are never attached. "
                "You can revoke this approval here at any time."
            ),
            confirm_text="Approve automatic sending",
        ):
            return
        self._auto_send_enabled = True
        self._auto_send_approved_at = to_iso(now_local())
        self._auto_send_recipient = recipient
        self._mark_dirty()
        self._render_auto_send()
        self.ctx.notify("Automatic sending approved in the form. Click “Save changes” to persist it.", "info")

    def _refresh_password_state(self) -> None:
        app = self.ctx.app
        settings = self._try_build_settings(silent=True)
        if settings is None:
            self.password_state.setText("Complete the SMTP username / sender fields, then save a password.")
            self.clear_pwd_btn.setEnabled(False)
            return
        try:
            has = app.email_service.has_password(settings)
        except Exception as exc:  # noqa: BLE001
            self.password_state.setText(f"Windows Credential Manager is unavailable: {exc}")
            self.clear_pwd_btn.setEnabled(False)
            return
        account = app.email_service._account(settings.email)
        if has:
            self.password_state.setText(
                f"A password is saved in Windows Credential Manager for “{account}”. Leave the field blank to keep it."
            )
            self.clear_pwd_btn.setEnabled(True)
        else:
            self.password_state.setText(
                f"No password is saved for “{account}”. "
                + ("No password is needed only if your SMTP server allows unauthenticated relay." if settings.email.username else "Enter an app password if your provider requires authentication.")
            )
            self.clear_pwd_btn.setEnabled(False)

    def _save_password(self) -> None:
        password = self.email_password.text()
        if not password:
            self.ctx.notify("Type the SMTP password or app password first.", "warn")
            return
        settings = self._try_build_settings()
        if settings is None:
            return
        if not (settings.email.username or settings.email.sender):
            self.ctx.notify("Enter the SMTP username or sender address before saving a password.", "warn")
            return
        try:
            self.ctx.app.email_service.store_password(password, settings)
        except Exception as exc:  # noqa: BLE001
            self.ctx.notify(f"Could not save the password in Windows Credential Manager: {exc}", "error")
            return
        self.email_password.clear()
        self._refresh_password_state()
        self.ctx.notify("Password saved in Windows Credential Manager.", "info")

    def _clear_password(self) -> None:
        settings = self._try_build_settings(silent=True)
        if settings is None:
            return
        if not ConfirmDialog.ask(
            self, title="Forget SMTP password", heading="Remove the saved SMTP password from Windows Credential Manager?",
            body="DeskBuddy will not be able to sign in to your SMTP server until you save a password again.",
            confirm_text="Forget password", danger=True,
        ):
            return
        try:
            self.ctx.app.email_service.delete_password(settings)
        except Exception as exc:  # noqa: BLE001
            self.ctx.notify(f"Could not remove the saved password: {exc}", "error")
            return
        self._refresh_password_state()
        self.ctx.notify("Saved SMTP password removed.", "info")

    def _test_connection(self) -> None:
        settings = self._try_build_settings()
        if settings is None:
            return
        self.test_conn_btn.setEnabled(False)
        self.email_test_result.setText("Connecting to the SMTP server…")
        app = self.ctx.app

        def _work():
            return app.email_service.test_connection(settings)

        def _done(result: Any) -> None:
            self.test_conn_btn.setEnabled(True)
            ok = bool((result or {}).get("ok"))
            message = str((result or {}).get("message") or "")
            self.email_test_result.setText(message)
            self.ctx.notify(message, "info" if ok else "error")
            self.ctx.refresh_shell()

        def _error(message: str) -> None:
            self.test_conn_btn.setEnabled(True)
            self.email_test_result.setText(f"Connection test failed: {message}")
            self.ctx.notify(f"Connection test failed: {message}", "error")

        self.ctx.runner.run(_work, on_done=_done, on_error=_error)

    def _send_test_email(self) -> None:
        settings = self._try_build_settings()
        if settings is None:
            return
        recipient = settings.email.recipient
        if not recipient:
            self.ctx.notify("Enter the recipient email address first.", "warn")
            return
        if not ConfirmDialog.ask(
            self, title="Send test email", heading=f"Send a short test email to {recipient}?",
            body="This sends one small message using the SMTP details currently in the form (save them afterwards to keep them). It contains no report or screenshot.",
            confirm_text="Send test email",
        ):
            return
        self.test_mail_btn.setEnabled(False)
        self.email_test_result.setText("Sending test email…")
        app = self.ctx.app

        def _work():
            return app.email_service.send_test_email(settings)

        def _done(result: Any) -> None:
            self.test_mail_btn.setEnabled(True)
            ok = bool((result or {}).get("ok"))
            message = str((result or {}).get("message") or "")
            self.email_test_result.setText(message)
            self.ctx.notify(message, "info" if ok else "error")
            self.ctx.refresh_shell()

        def _error(message: str) -> None:
            self.test_mail_btn.setEnabled(True)
            self.email_test_result.setText(f"Test email failed: {message}")
            self.ctx.notify(f"Test email failed: {message}", "error")

        self.ctx.runner.run(_work, on_done=_done, on_error=_error)

    # ================================================================== companion
    def _build_companion(self, layout: QVBoxLayout) -> None:
        card = self._card("Pip on your desktop", "Pip is a frameless, always-on-top, click-through-friendly companion that never steals keyboard focus. Drag to move; click or right-click for actions.")
        form = _form()
        size_row = QHBoxLayout()
        size_row.setSpacing(10)
        self.mascot_size = QSlider(Qt.Orientation.Horizontal)
        self.mascot_size.setRange(96, 260)
        self.mascot_size.setSingleStep(2)
        size_row.addWidget(self.mascot_size, 1)
        self.mascot_size_value = make_label("150 px", "hintLabel")
        self.mascot_size_value.setFixedWidth(52)
        size_row.addWidget(self.mascot_size_value)
        form.addRow(*_row("Size", size_row))
        opacity_row = QHBoxLayout()
        opacity_row.setSpacing(10)
        self.mascot_opacity = QSlider(Qt.Orientation.Horizontal)
        self.mascot_opacity.setRange(45, 100)
        opacity_row.addWidget(self.mascot_opacity, 1)
        self.mascot_opacity_value = make_label("100%", "hintLabel")
        self.mascot_opacity_value.setFixedWidth(52)
        opacity_row.addWidget(self.mascot_opacity_value)
        form.addRow(*_row("Opacity", opacity_row))
        card.vbox.addLayout(form)
        self.mascot_animations = QCheckBox("Animate Pip (pause gentle motion in low-resource mode is automatic)")
        card.vbox.addWidget(self.mascot_animations)
        self.mascot_size.valueChanged.connect(lambda value: self.mascot_size_value.setText(f"{value} px"))
        self.mascot_opacity.valueChanged.connect(lambda value: self.mascot_opacity_value.setText(f"{value}%"))
        for widget in (self.mascot_size, self.mascot_opacity):
            widget.sliderReleased.connect(self._mark_dirty)
            widget.valueChanged.connect(self._mark_dirty)
        self.mascot_animations.toggled.connect(self._mark_dirty)
        row = QHBoxLayout()
        reset_btn = make_button("Reset position to bottom-right", "ghostButton")
        reset_btn.clicked.connect(self._reset_mascot_position)
        row.addWidget(reset_btn)
        row.addStretch(1)
        card.vbox.addLayout(row)
        layout.addWidget(card)

        card = self._card("Pip's moods", "The companion reflects what DeskBuddy is doing — never invented praise. “Uncertain” analysis shows Thinking; problems show Warning.")
        grid = QHBoxLayout()
        grid.setSpacing(4)
        captions = {
            MascotState.IDLE: "Idle — waiting",
            MascotState.WORKING: "Working — capturing",
            MascotState.THINKING: "Thinking — analyzing",
            MascotState.HAPPY: "Happy — report ready",
            MascotState.SLEEPING: "Sleeping — paused",
            MascotState.WARNING: "Warning — attention",
            MascotState.REPORTING: "Reporting — generating",
        }
        for state in MascotState:
            col = QVBoxLayout()
            col.setSpacing(4)
            col.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            col.addWidget(MascotBadge(state, size=78), 0, Qt.AlignmentFlag.AlignHCenter)
            caption = make_label(captions.get(state, state.value.title()), "hintLabel", wrap=True, align=Qt.AlignmentFlag.AlignHCenter)
            caption.setFixedWidth(92)
            col.addWidget(caption)
            grid.addLayout(col)
        card.vbox.addLayout(grid)
        layout.addWidget(card)

    def _reset_mascot_position(self) -> None:
        reset = getattr(self.ctx, "reset_mascot_position", None)
        if callable(reset):
            reset()
            self.ctx.notify("Pip moved back to the bottom-right corner.", "info")
        else:
            self.ctx.notify("Position reset is unavailable.", "warn")

    # ================================================================== load / save
    def _mark_dirty(self, *args: Any) -> None:
        if self._loading:
            return
        self._dirty = True
        self.save_status.setText("Unsaved changes — click “Save changes” to apply.")
        self.save_btn.setEnabled(True)
        self.revert_btn.setEnabled(True)

    def show_section(self, key: str) -> None:
        keys = [item[0] for item in SECTIONS]
        if key in keys:
            self.nav.setCurrentRow(keys.index(key))

    def _on_nav_changed(self, row: int) -> None:
        if row < 0 or row >= len(SECTIONS):
            return
        _key, title, subtitle = SECTIONS[row]
        self.stack.setCurrentIndex(row)
        self.section_title.setText(title)
        self.section_subtitle.setText(subtitle)

    def refresh(self) -> None:
        """Reload every control from the saved settings."""
        self._loading = True
        try:
            settings = self.ctx.settings()
            self.startup_check.setChecked(bool(settings.startup_enabled))

            cap = settings.capture
            self.cap_interval.setValue(int(cap.interval_seconds))
            self.cap_dimension.setValue(int(cap.max_dimension))
            self.cap_quality.setValue(int(cap.jpeg_quality))
            self.cap_retention.setValue(int(cap.retention_days))
            idx = self.cap_scope.findData(cap.capture_scope)
            self.cap_scope.setCurrentIndex(max(0, idx))
            self.cap_delete_after.setChecked(bool(cap.delete_after_analysis))
            self.cap_dedupe.setChecked(bool(cap.dedupe_enabled))
            self.cap_dedupe_threshold.setValue(int(cap.dedupe_hamming_threshold))
            self.cap_dedupe_window.setValue(int(cap.dedupe_window_minutes))
            self.cap_min_disk.setValue(int(cap.min_free_disk_mb))

            sched = settings.schedule
            self.sched_enabled.setChecked(bool(sched.enabled))
            days = set(int(day) for day in sched.days)
            for index, check in enumerate(self.day_checks):
                check.setChecked(index in days)
            self.sched_start.setTime(_time_edit(sched.start_time).time())
            self.sched_end.setTime(_time_edit(sched.end_time).time())

            ai = settings.ai
            self.ai_base_url.setText(ai.ollama_base_url)
            self.ai_model.setCurrentText(ai.model)
            self.ai_light_model.setCurrentText(ai.lightweight_model)
            dev_idx = self.ai_device.findData(ai.device)
            self.ai_device.setCurrentIndex(max(0, dev_idx))
            self.ai_threads.setValue(int(ai.cpu_threads))
            self.ai_low_resource.setChecked(bool(ai.low_resource_mode))
            self.ai_low_interval.setValue(int(ai.low_resource_interval_seconds))
            self.ai_low_threads.setValue(int(ai.low_resource_cpu_threads))
            self.ai_low_dimension.setValue(int(ai.low_resource_max_dimension))
            self.ai_min_interval.setValue(int(ai.inference_min_interval_seconds))
            self.ai_queue.setValue(int(ai.max_queue_size))
            self.ai_backlog.setValue(int(ai.max_pending_backlog))
            self.ai_num_ctx.setValue(int(ai.num_ctx))
            self.ai_timeout.setValue(int(ai.request_timeout_seconds))
            self.ai_keep_alive.setText(ai.keep_alive)
            self.ai_auto_start.setChecked(bool(ai.auto_start_ollama))
            self.ai_pause_load.setChecked(bool(ai.pause_on_high_load))
            self.ai_high_load.setValue(int(ai.high_load_cpu_percent))
            self.ai_min_free_ram.setValue(int(ai.min_free_ram_mb))

            self.excl_apps.setPlainText("\n".join(settings.privacy.excluded_apps))
            self.excl_titles.setPlainText("\n".join(settings.privacy.excluded_title_patterns))
            self.goals_edit.setPlainText("\n".join(settings.goals.goals))
            self.focus_edit.setPlainText("\n".join(settings.goals.focus_topics))

            rep = settings.report
            self.rep_time.setTime(_time_edit(rep.daily_report_time).time())
            self.rep_auto.setChecked(bool(rep.auto_generate))
            self.rep_attach.setChecked(bool(rep.attach_html_to_email))

            email = settings.email
            self.email_enabled.setChecked(bool(email.enabled))
            self.email_host.setText(email.smtp_host)
            self.email_port.setValue(int(email.smtp_port))
            sec_idx = self.email_security.findData(email.security)
            self.email_security.setCurrentIndex(max(0, sec_idx))
            self.email_username.setText(email.username)
            self.email_sender.setText(email.sender)
            self.email_recipient.setText(email.recipient)
            self.email_timeout.setValue(int(email.smtp_timeout_seconds))
            self.email_password.clear()
            self._auto_send_enabled = bool(email.auto_send_enabled)
            self._auto_send_approved_at = email.auto_send_approved_at if self._auto_send_enabled else ""
            self._auto_send_recipient = email.auto_send_recipient if self._auto_send_enabled else ""
            self.email_test_result.setText(email.last_test_status or self.ctx.app.db.get_setting("email.last_test_status", "") or "")

            mascot = settings.mascot
            self.mascot_size.setValue(int(mascot.size_px))
            self.mascot_size_value.setText(f"{int(mascot.size_px)} px")
            self.mascot_opacity.setValue(int(round(float(mascot.opacity) * 100)))
            self.mascot_opacity_value.setText(f"{int(round(float(mascot.opacity) * 100))}%")
            self.mascot_animations.setChecked(bool(mascot.animations))
        finally:
            self._loading = False
        self._dirty = False
        self.save_status.setText("All changes saved.")
        self.save_btn.setEnabled(False)
        self.revert_btn.setEnabled(False)
        self._refresh_monitoring(settings=self.ctx.settings())
        self.update_model_status()
        self._render_auto_send()
        self._refresh_password_state()
        self._refresh_data_card()

    def _build_settings(self) -> AppSettings:
        """Collect all form values into a validated AppSettings (raises ValueError on invalid input)."""
        base = self.ctx.settings().model_copy(deep=True)
        data = base.model_dump(mode="json")

        data["startup_enabled"] = bool(self.startup_check.isChecked())

        cap = data["capture"]
        cap["interval_seconds"] = int(self.cap_interval.value())
        cap["max_dimension"] = int(self.cap_dimension.value())
        cap["jpeg_quality"] = int(self.cap_quality.value())
        cap["retention_days"] = int(self.cap_retention.value())
        cap["capture_scope"] = self.cap_scope.currentData() or "active_monitor"
        cap["delete_after_analysis"] = bool(self.cap_delete_after.isChecked())
        cap["dedupe_enabled"] = bool(self.cap_dedupe.isChecked())
        cap["dedupe_hamming_threshold"] = int(self.cap_dedupe_threshold.value())
        cap["dedupe_window_minutes"] = int(self.cap_dedupe_window.value())
        cap["min_free_disk_mb"] = int(self.cap_min_disk.value())

        sched = data["schedule"]
        sched["enabled"] = bool(self.sched_enabled.isChecked())
        sched["days"] = [index for index, check in enumerate(self.day_checks) if check.isChecked()]
        if sched["enabled"] and not sched["days"]:
            raise ValueError("Choose at least one day for the active schedule, or turn the schedule off.")
        sched["start_time"] = self.sched_start.time().toString("HH:mm")
        sched["end_time"] = self.sched_end.time().toString("HH:mm")

        ai = data["ai"]
        ai["ollama_base_url"] = self.ai_base_url.text().strip()
        ai["model"] = self.ai_model.currentText().strip()
        ai["lightweight_model"] = self.ai_light_model.currentText().strip()
        ai["device"] = self.ai_device.currentData() or "cpu"
        ai["cpu_threads"] = int(self.ai_threads.value())
        ai["low_resource_mode"] = bool(self.ai_low_resource.isChecked())
        ai["low_resource_interval_seconds"] = int(self.ai_low_interval.value())
        ai["low_resource_cpu_threads"] = int(self.ai_low_threads.value())
        ai["low_resource_max_dimension"] = int(self.ai_low_dimension.value())
        ai["inference_min_interval_seconds"] = int(self.ai_min_interval.value())
        ai["max_queue_size"] = int(self.ai_queue.value())
        ai["max_pending_backlog"] = int(self.ai_backlog.value())
        ai["num_ctx"] = int(self.ai_num_ctx.value())
        ai["request_timeout_seconds"] = int(self.ai_timeout.value())
        ai["keep_alive"] = self.ai_keep_alive.text().strip()
        ai["auto_start_ollama"] = bool(self.ai_auto_start.isChecked())
        ai["pause_on_high_load"] = bool(self.ai_pause_load.isChecked())
        ai["high_load_cpu_percent"] = int(self.ai_high_load.value())
        ai["min_free_ram_mb"] = int(self.ai_min_free_ram.value())

        data["privacy"]["excluded_apps"] = _lines(self.excl_apps.toPlainText())
        data["privacy"]["excluded_title_patterns"] = _lines(self.excl_titles.toPlainText())
        data["goals"]["goals"] = _lines(self.goals_edit.toPlainText())
        data["goals"]["focus_topics"] = _lines(self.focus_edit.toPlainText())

        rep = data["report"]
        rep["daily_report_time"] = self.rep_time.time().toString("HH:mm")
        rep["auto_generate"] = bool(self.rep_auto.isChecked())
        rep["attach_html_to_email"] = bool(self.rep_attach.isChecked())

        email = data["email"]
        email["enabled"] = bool(self.email_enabled.isChecked())
        email["smtp_host"] = self.email_host.text().strip()
        email["smtp_port"] = int(self.email_port.value())
        email["security"] = self.email_security.currentData() or "starttls"
        email["username"] = self.email_username.text().strip()
        email["sender"] = self.email_sender.text().strip()
        email["recipient"] = self.email_recipient.text().strip()
        email["smtp_timeout_seconds"] = int(self.email_timeout.value())
        recipient_now = email["recipient"]
        if (
            self._auto_send_enabled
            and self._auto_send_approved_at
            and self._auto_send_recipient
            and self._auto_send_recipient == recipient_now
        ):
            email["auto_send_enabled"] = True
            email["auto_send_approved_at"] = self._auto_send_approved_at
            email["auto_send_recipient"] = self._auto_send_recipient
        else:
            email["auto_send_enabled"] = False
            email["auto_send_approved_at"] = ""
            email["auto_send_recipient"] = ""

        mascot = data["mascot"]
        mascot["size_px"] = int(self.mascot_size.value())
        mascot["opacity"] = round(int(self.mascot_opacity.value()) / 100.0, 2)
        mascot["animations"] = bool(self.mascot_animations.isChecked())

        try:
            return AppSettings.model_validate(data)
        except Exception as exc:  # pydantic ValidationError or ValueError
            raise ValueError(self._format_validation_error(exc)) from exc

    @staticmethod
    def _format_validation_error(exc: Exception) -> str:
        errors = getattr(exc, "errors", None)
        if callable(errors):
            try:
                items = errors()
                if items:
                    parts = []
                    for item in items[:4]:
                        loc = " → ".join(str(part) for part in item.get("loc", ()) if part != "__root__")
                        parts.append(f"{loc}: {item.get('msg', 'invalid value')}" if loc else str(item.get("msg", "invalid value")))
                    return "Please fix: " + "; ".join(parts)
            except Exception:
                pass
        return str(exc) or "Invalid settings"

    def _try_build_settings(self, *, silent: bool = False) -> AppSettings | None:
        try:
            return self._build_settings()
        except ValueError as exc:
            if not silent:
                self.ctx.notify(str(exc), "warn")
            return None

    def _save(self) -> None:
        settings = self._try_build_settings()
        if settings is None:
            return
        old = self.ctx.settings()
        try:
            saved = self.ctx.app.save_settings(settings)
        except Exception as exc:  # noqa: BLE001
            self.ctx.notify(f"Could not save settings: {exc}", "error")
            return
        self._dirty = False
        self.ctx.notify("Settings saved.", "info")
        # Reflect automatic revocations (e.g. recipient changed after auto-send approval).
        if old.email.auto_send_enabled and not saved.email.auto_send_enabled:
            self.ctx.notify("Automatic sending approval was revoked because the recipient changed.", "warn")
        self.refresh()
        self.ctx.refresh_shell()
        reschedule = old.capture.interval_seconds != saved.capture.interval_seconds
        model_changed = (
            old.ai.ollama_base_url != saved.ai.ollama_base_url
            or old.ai.model != saved.ai.model
            or old.ai.lightweight_model != saved.ai.lightweight_model
            or old.ai.low_resource_mode != saved.ai.low_resource_mode
            or old.ai.auto_start_ollama != saved.ai.auto_start_ollama
        )
        if reschedule or model_changed:
            self.ctx.check_model(True)

    def _open_data_folder(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.ctx.app.paths.root)))
