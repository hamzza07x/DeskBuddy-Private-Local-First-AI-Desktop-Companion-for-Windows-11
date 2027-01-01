"""Dialogs: onboarding/consent, confirmations, email preview approval, model download."""

from __future__ import annotations

import threading
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from app.mascot.states import MascotState
from app.ui import theme
from app.ui.async_utils import TaskRunner
from app.ui.widgets import GlassCard, LiquidBackground, MascotBadge, make_button, make_label


class _BaseDialog(QDialog):
    def __init__(self, parent: QWidget | None = None, *, title: str = "DeskBuddy", width: int = 560):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(width)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self._bg = LiquidBackground(self)
        outer.addWidget(self._bg)
        self.body = QVBoxLayout(self._bg)
        self.body.setContentsMargins(26, 24, 26, 22)
        self.body.setSpacing(14)


class OnboardingDialog(_BaseDialog):
    """First-run explanation and explicit consent choice. Never enables silently."""

    def __init__(self, parent: QWidget | None = None, *, settings: Any | None = None, data_root: str | None = None):
        super().__init__(parent, title="Welcome to DeskBuddy", width=680)
        self.enable_monitoring = False
        self._settings = settings
        interval = getattr(getattr(settings, "capture", None), "interval_seconds", 60)
        retention = getattr(getattr(settings, "capture", None), "retention_days", 3)
        model = "qwen3-vl:2b-instruct"
        if settings is not None:
            model = settings.ai.effective_model()

        header = QHBoxLayout()
        header.setSpacing(16)
        header.addWidget(MascotBadge(MascotState.HAPPY, size=126), 0, Qt.AlignmentFlag.AlignTop)
        title_col = QVBoxLayout()
        title_col.setSpacing(6)
        title_col.addWidget(make_label("Hi, I’m Pip — your DeskBuddy.", "pageTitle", wrap=True))
        title_col.addWidget(make_label(
            "A private, local-only companion that helps you understand where your computer time goes. "
            "You stay in control of every capture, report and email.",
            "pageSubtitle", wrap=True,
        ))
        header.addLayout(title_col, 1)
        self.body.addLayout(header)

        card = GlassCard(margins=(20, 16, 20, 16), spacing=9)
        card.vbox.addWidget(make_label("How DeskBuddy works", "sectionTitle"))
        points = [
            ("Explicit opt-in", "Nothing is captured until you enable monitoring below or in the dashboard. Pause or resume at any time — including from the mascot’s right-click menu."),
            ("Local screenshots, local AI", f"While enabled, DeskBuddy takes a screenshot every {interval} seconds and asks a local Ollama vision model ({model}) to describe the visible activity. Screenshots are never uploaded to any cloud service."),
            ("Private things are skipped", "Password managers, banking, private messaging, email apps, sign-in and payment screens, incognito windows and the lock screen are excluded by default. You can add your own exclusions."),
            ("Estimates, not surveillance", "Activity totals are estimates derived from periodic observations, not continuous recording. Reports describe visible evidence and never claim work was completed."),
            ("You own the data", f"Everything stays in a local folder. Screenshots are deleted automatically after {retention} day(s) (verified deletion), and you can delete all captures instantly from Settings."),
            ("Email only with approval", "DeskBuddy never sends email silently. You preview every report email and approve it explicitly; automatic daily sending is a separate opt-in."),
        ]
        for heading, text in points:
            row = QHBoxLayout()
            row.setSpacing(10)
            dot = QLabel("●")
            dot.setStyleSheet("color: #8be9d0; font-size: 10px; padding-top: 3px;")
            dot.setAlignment(Qt.AlignmentFlag.AlignTop)
            row.addWidget(dot, 0, Qt.AlignmentFlag.AlignTop)
            col = QVBoxLayout()
            col.setSpacing(1)
            col.addWidget(make_label(heading, "cardTitle"))
            col.addWidget(make_label(text, "muted", wrap=True))
            row.addLayout(col, 1)
            card.vbox.addLayout(row)
        self.body.addWidget(card)

        if data_root:
            self.body.addWidget(make_label(f"Data folder: {data_root}", "hintLabel", wrap=True, selectable=True))

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        off = make_button("Keep monitoring off for now", "ghostButton")
        off.clicked.connect(self._choose_off)
        buttons.addWidget(off)
        buttons.addStretch(1)
        on = make_button("Enable monitoring", "primaryButton")
        on.setToolTip("Start periodic local screenshots and local AI analysis. You can pause at any time.")
        on.clicked.connect(self._choose_on)
        buttons.addWidget(on)
        self.body.addLayout(buttons)
        self.body.addWidget(make_label(
            "Choosing “Keep monitoring off” opens the dashboard without capturing anything. "
            "This dialog will not appear again; you can enable monitoring later from the Overview page.",
            "hintLabel", wrap=True,
        ))

    def _choose_on(self) -> None:
        self.enable_monitoring = True
        self.accept()

    def _choose_off(self) -> None:
        self.enable_monitoring = False
        self.accept()


class ConfirmDialog(_BaseDialog):
    def __init__(
        self,
        parent: QWidget | None,
        *,
        title: str,
        heading: str,
        body: str,
        confirm_text: str = "Confirm",
        cancel_text: str = "Cancel",
        danger: bool = False,
    ):
        super().__init__(parent, title=title, width=520)
        self.body.addWidget(make_label(heading, "sectionTitle", wrap=True))
        self.body.addWidget(make_label(body, "muted", wrap=True))
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = make_button(cancel_text, "ghostButton")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        confirm = make_button(confirm_text, "dangerButton" if danger else "primaryButton")
        confirm.clicked.connect(self.accept)
        confirm.setDefault(True)
        buttons.addWidget(confirm)
        self.body.addLayout(buttons)

    @staticmethod
    def ask(
        parent: QWidget | None,
        *,
        title: str,
        heading: str,
        body: str,
        confirm_text: str = "Confirm",
        danger: bool = False,
    ) -> bool:
        dialog = ConfirmDialog(
            parent, title=title, heading=heading, body=body, confirm_text=confirm_text, danger=danger,
        )
        return dialog.exec() == QDialog.DialogCode.Accepted


class EmailPreviewDialog(_BaseDialog):
    """Shows the exact email content; sending requires ticking an explicit approval box."""

    def __init__(self, parent: QWidget | None, preview: Any):
        super().__init__(parent, title="Preview report email", width=760)
        self.preview = preview
        self.approved = False

        self.body.addWidget(make_label("Review before sending", "sectionTitle"))
        self.body.addWidget(make_label(
            "Nothing is sent until you tick the approval box and choose “Approve & send”. "
            "Screenshots are never attached — only text and the generated HTML report.",
            "muted", wrap=True,
        ))

        meta = GlassCard(margins=(16, 12, 16, 12), spacing=4)
        for label, value in (
            ("To", preview.recipient),
            ("From", preview.sender),
            ("Subject", preview.subject),
            ("Attachment", f"{preview.attachment_name} — generated report HTML only" if preview.attach_html else "None (plain + HTML email body only)"),
        ):
            row = QHBoxLayout()
            tag = make_label(label.upper(), "statLabel")
            tag.setFixedWidth(86)
            row.addWidget(tag)
            val = make_label(str(value), "muted", wrap=True, selectable=True)
            row.addWidget(val, 1)
            meta.vbox.addLayout(row)
        self.body.addWidget(meta)

        toggle_row = QHBoxLayout()
        toggle_row.setSpacing(8)
        self._text_tab = make_button("HTML preview", "softButton")
        self._html_tab = make_button("Attached report", "ghostButton")
        self._text_tab.clicked.connect(lambda: self._show_mode(0))
        self._html_tab.clicked.connect(lambda: self._show_mode(1))
        toggle_row.addWidget(self._text_tab)
        toggle_row.addWidget(self._html_tab)
        toggle_row.addStretch(1)
        self.body.addLayout(toggle_row)

        self.browser = QTextBrowser()
        self.browser.setOpenExternalLinks(False)
        self.browser.setMinimumHeight(280)
        self.browser.setHtml(preview.html_body)
        self.body.addWidget(self.browser, 1)
        self._attached_html = ""
        if preview.attach_html:
            try:
                path = getattr(preview, "attached_html", "")
                self._attached_html = path or ""
            except Exception:
                self._attached_html = ""

        self.approve_check = QCheckBox(f"I approve sending this email to {preview.recipient}")
        self.approve_check.toggled.connect(self._on_toggle)
        self.body.addWidget(self.approve_check)

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        cancel = make_button("Cancel", "ghostButton")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        buttons.addStretch(1)
        self.send_button = make_button("Approve & send", "primaryButton")
        self.send_button.setEnabled(False)
        self.send_button.clicked.connect(self._approve)
        buttons.addWidget(self.send_button)
        self.body.addLayout(buttons)

    def _show_mode(self, mode: int) -> None:
        if mode == 0:
            self._text_tab.setObjectName("softButton")
            self._html_tab.setObjectName("ghostButton")
            self.browser.setHtml(self.preview.html_body)
        else:
            self._text_tab.setObjectName("ghostButton")
            self._html_tab.setObjectName("softButton")
            if self._attached_html:
                self.browser.setHtml(self._attached_html)
            else:
                self.browser.setHtml(
                    "<body style='background:#0b1222;color:#dbe4fb;font-family:Segoe UI;padding:18px'>"
                    "<h3>The generated report will be attached as an HTML file.</h3>"
                    "<p>The full formatted report is rendered to HTML by DeskBuddy and attached to the email. "
                    "Open it from the Reports page to preview the attached layout before sending.</p></body>"
                )
        for btn in (self._text_tab, self._html_tab):
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def _on_toggle(self, checked: bool) -> None:
        self.send_button.setEnabled(bool(checked))

    def _approve(self) -> None:
        if not self.approve_check.isChecked():
            return
        self.approved = True
        self.accept()


class ModelDownloadDialog(_BaseDialog):
    """Explicit approval + progress for downloading an Ollama model."""

    progress = Signal(object)

    def __init__(
        self,
        parent: QWidget | None,
        *,
        runner: TaskRunner,
        model_manager: Any,
        settings: Any,
        model: str,
        label: str = "",
        download_gb: float = 0.0,
        peak_ram_mb: int = 0,
        note: str = "",
        local_only: bool = False,
    ):
        super().__init__(parent, title="Local AI model", width=600)
        self._runner = runner
        self._manager = model_manager
        self._settings = settings
        self._model = model
        self._local_only = local_only
        self._cancel: threading.Event | None = None
        self._running = False
        self.status_result: dict[str, Any] = {"ok": False, "message": ""}
        self.progress.connect(self._on_progress)

        self._intro = QWidget()
        intro_layout = QVBoxLayout(self._intro)
        intro_layout.setContentsMargins(0, 0, 0, 0)
        intro_layout.setSpacing(12)
        intro_layout.addWidget(make_label("Download local vision model?", "sectionTitle"))
        detail = f"<b>{label or model}</b><br><code>{model}</code>"
        if download_gb:
            detail += f" — approximately {download_gb:.1f} GB download"
        if peak_ram_mb:
            detail += f", about {peak_ram_mb / 1024:.1f} GB RAM when loaded"
        intro_layout.addWidget(make_label(detail, "muted", wrap=True))
        if self._local_only:
            intro_layout.addWidget(make_label(
                "Ollama does not have this model installed. You can download it now (requires internet access to "
                "Ollama’s model registry). Only model weights are downloaded — your screenshots never leave this PC.",
                "muted", wrap=True,
            ))
        else:
            intro_layout.addWidget(make_label(
                "This downloads model weights from Ollama’s registry and requires internet access. "
                "Your screenshots and reports are never uploaded — inference stays on this computer.",
                "muted", wrap=True,
            ))
        if note:
            intro_layout.addWidget(make_label(note, "hintLabel", wrap=True))
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = make_button("Cancel", "ghostButton")
        cancel.clicked.connect(self._cancel_clicked)
        buttons.addWidget(cancel)
        approve = make_button("Approve download", "primaryButton")
        approve.clicked.connect(self._start)
        buttons.addWidget(approve)
        intro_layout.addLayout(buttons)
        self._approve_button = approve
        self._intro_cancel = cancel
        self.body.addWidget(self._intro)

        self._progress_panel = QWidget()
        prog_layout = QVBoxLayout(self._progress_panel)
        prog_layout.setContentsMargins(0, 0, 0, 0)
        prog_layout.setSpacing(12)
        self._progress_title = make_label("Downloading model…", "sectionTitle")
        prog_layout.addWidget(self._progress_title)
        self._progress_bar = QProgressBar()
        self._progress_bar.setRange(0, 1000)
        self._progress_bar.setValue(0)
        prog_layout.addWidget(self._progress_bar)
        self._progress_status = make_label("Starting…", "muted", wrap=True)
        prog_layout.addWidget(self._progress_status)
        self._progress_hint = make_label(
            "You can keep using DeskBuddy while the download runs. Cancel stops the download; partial data may be discarded by Ollama.",
            "hintLabel", wrap=True,
        )
        prog_layout.addWidget(self._progress_hint)
        prog_buttons = QHBoxLayout()
        prog_buttons.addStretch(1)
        self._cancel_button = make_button("Cancel download", "ghostButton")
        self._cancel_button.clicked.connect(self._cancel_clicked)
        prog_buttons.addWidget(self._cancel_button)
        prog_layout.addLayout(prog_buttons)
        self._progress_panel.setVisible(False)
        self.body.addWidget(self._progress_panel)

    def _start(self) -> None:
        if self._running:
            return
        self._running = True
        self._intro.setVisible(False)
        self._progress_panel.setVisible(True)
        self._cancel = threading.Event()
        self._progress_bar.setValue(0)

        def _progress_callback(info: dict[str, Any]) -> None:
            try:
                self.progress.emit(dict(info or {}))
            except RuntimeError:
                pass

        def _work() -> Any:
            return self._manager.pull_model(
                self._model, approved=True, settings=self._settings,
                progress_callback=_progress_callback, cancel_event=self._cancel,
            )

        self._runner.run(
            _work,
            on_done=self._on_done,
            on_error=self._on_error,
            on_finally=self._on_finally,
        )

    def _on_progress(self, info: object) -> None:
        if not isinstance(info, dict):
            return
        status = str(info.get("status") or "")
        total = int(info.get("total") or 0)
        completed = int(info.get("completed") or 0)
        percent = info.get("percent")
        if percent is None:
            percent = (100.0 * completed / total) if total > 0 else 0.0
        try:
            pct = max(0.0, min(100.0, float(percent)))
        except (TypeError, ValueError):
            pct = 0.0
        self._progress_bar.setValue(int(pct * 10))
        if status == "success":
            self._progress_status.setText("Download complete. Verifying model…")
        elif total > 0:
            self._progress_status.setText(
                f"{status or 'pulling'} — {pct:.0f}% ({completed / 1e6:.0f} / {total / 1e6:.0f} MB)"
            )
        else:
            self._progress_status.setText(status or "Working…")

    def _on_done(self, result: object) -> None:
        status = result
        present = bool(getattr(status, "model_present", False))
        if present:
            self.status_result = {"ok": True, "message": f"{self._model} is installed and ready."}
            self._progress_title.setText("Model ready")
            self._progress_status.setText(self.status_result["message"])
            self._progress_bar.setValue(1000)
            self._cancel_button.setText("Done")
            try:
                self._cancel_button.clicked.disconnect()
            except RuntimeError:
                pass
            self._cancel_button.clicked.connect(self.accept)
            self._cancel_button.setObjectName("primaryButton")
            self._cancel_button.style().unpolish(self._cancel_button)
            self._cancel_button.style().polish(self._cancel_button)
        else:
            message = getattr(status, "message", "") or "The model does not appear to be available after the download."
            self.status_result = {"ok": False, "message": message}
            self._progress_title.setText("Download finished, but the model is not ready")
            self._progress_status.setText(message)
            self._cancel_button.setText("Close")
            try:
                self._cancel_button.clicked.disconnect()
            except RuntimeError:
                pass
            self._cancel_button.clicked.connect(self.reject)

    def _on_error(self, message: str) -> None:
        cancelled = "cancel" in message.lower()
        self.status_result = {"ok": False, "message": message, "cancelled": cancelled}
        self._progress_title.setText("Download cancelled" if cancelled else "Download failed")
        self._progress_status.setText(message)
        self._cancel_button.setText("Close")
        try:
            self._cancel_button.clicked.disconnect()
        except RuntimeError:
            pass
        self._cancel_button.clicked.connect(self.reject)

    def _on_finally(self) -> None:
        self._running = False
        self._cancel = None

    def _cancel_clicked(self) -> None:
        if self._running and self._cancel is not None:
            self._cancel.set()
            self._cancel_button.setEnabled(False)
            self._cancel_button.setText("Cancelling…")
            self._progress_status.setText("Cancelling the download…")
            return
        self.reject()

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._running and self._cancel is not None:
            self._cancel.set()
        super().closeEvent(event)
