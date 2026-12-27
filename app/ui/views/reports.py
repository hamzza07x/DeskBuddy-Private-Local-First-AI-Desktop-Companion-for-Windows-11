"""Reports page: generate HTML/TXT reports, open them, preview + approve email, delivery history."""

from __future__ import annotations

from datetime import date
from typing import Any

from PySide6.QtCore import QDate, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDateEdit,
    QDialog,
    QFrame,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from app.ui import theme
from app.ui.context import UiContext
from app.ui.dialogs import ConfirmDialog, EmailPreviewDialog
from app.ui.widgets import GlassCard, Pill, make_button, make_label
from app.utils.time_utils import format_duration, now_local

STATUS_COLORS = {
    "sent": theme.MINT,
    "approved": theme.SKY,
    "sending": theme.SKY,
    "pending_approval": theme.GOLD,
    "failed": theme.DANGER,
    "cancelled": theme.MUTED,
}
STATUS_LABELS = {
    "sent": "Sent",
    "approved": "Approved",
    "sending": "Sending",
    "pending_approval": "Awaiting approval",
    "failed": "Failed",
    "cancelled": "Cancelled",
}


def _generated_stamp(value: str | None) -> str:
    if not value:
        return "—"
    text = str(value)
    return text[:16].replace("T", " ")


class ReportsPage(QWidget):
    def __init__(self, ctx: UiContext, parent: QWidget | None = None):
        super().__init__(parent)
        self.ctx = ctx
        self._reports: list[dict[str, Any]] = []
        self._selected_date: str | None = None
        self._busy = False
        self._build()
        self.refresh()

    # ------------------------------------------------------------------ layout
    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 22, 28, 0)
        outer.setSpacing(12)

        controls = QHBoxLayout()
        controls.setSpacing(8)
        controls.addWidget(make_label("Report date", "fieldLabel"))
        self.date_edit = QDateEdit()
        today = now_local().date()
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("ddd, dd MMM yyyy")
        self.date_edit.setDate(QDate(today.year, today.month, today.day))
        self.date_edit.setFixedWidth(168)
        controls.addWidget(self.date_edit)
        self.generate_btn = make_button("Generate report", "primaryButton")
        self.generate_btn.clicked.connect(self._on_generate)
        controls.addWidget(self.generate_btn)
        self.gen_hint = make_label(
            "Builds the self-contained HTML + TXT report from stored analyses. No screenshots are embedded.",
            "hintLabel",
        )
        controls.addWidget(self.gen_hint)
        controls.addStretch(1)
        outer.addLayout(controls)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setObjectName("pageScroll")
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        canvas = QWidget()
        canvas.setObjectName("pageCanvas")
        layout = QVBoxLayout(canvas)
        layout.setContentsMargins(0, 4, 0, 28)
        layout.setSpacing(14)
        scroll.setWidget(canvas)
        outer.addWidget(scroll, 1)

        # Generated reports
        reports_card = GlassCard()
        reports_card.add_header(
            "Generated reports",
            subtitle="Saved under reports/YYYY/MM/ inside your DeskBuddy data folder. Select a report to open, regenerate or email it.",
        )
        self.report_list = QListWidget()
        self.report_list.setMinimumHeight(132)
        self.report_list.setMaximumHeight(190)
        self.report_list.currentItemChanged.connect(self._on_selection_changed)
        reports_card.vbox.addWidget(self.report_list)
        self.reports_empty = make_label(
            "No reports yet. Generate one after DeskBuddy has analyzed some activity — or use the button above to create an empty report.",
            "muted", wrap=True,
        )
        reports_card.vbox.addWidget(self.reports_empty)

        self.selected_label = make_label("", "hintLabel", wrap=True, selectable=True)
        reports_card.vbox.addWidget(self.selected_label)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.open_html_btn = make_button("Open HTML report", "softButton")
        self.open_html_btn.clicked.connect(lambda: self._open_selected("html"))
        actions.addWidget(self.open_html_btn)
        self.open_txt_btn = make_button("Open TXT", "ghostButton")
        self.open_txt_btn.clicked.connect(lambda: self._open_selected("txt"))
        actions.addWidget(self.open_txt_btn)
        self.open_folder_btn = make_button("Show folder", "ghostButton")
        self.open_folder_btn.clicked.connect(self._open_folder)
        actions.addWidget(self.open_folder_btn)
        self.regenerate_btn = make_button("Regenerate", "ghostButton")
        self.regenerate_btn.clicked.connect(self._on_regenerate)
        actions.addWidget(self.regenerate_btn)
        actions.addStretch(1)
        self.email_btn = make_button("Preview & email report…", "lilacButton")
        self.email_btn.clicked.connect(self._on_preview_email)
        actions.addWidget(self.email_btn)
        reports_card.vbox.addLayout(actions)
        layout.addWidget(reports_card)

        # Email card
        email_card = GlassCard()
        email_card.add_header(
            "Email delivery",
            subtitle="Every report email is previewed and approved by you before it is sent. Passwords live in Windows Credential Manager; screenshots are never attached.",
        )
        self.email_state_label = make_label("", "muted", wrap=True)
        email_card.vbox.addWidget(self.email_state_label)
        self.auto_state_label = make_label("", "hintLabel", wrap=True)
        email_card.vbox.addWidget(self.auto_state_label)
        email_actions = QHBoxLayout()
        email_actions.setSpacing(8)
        self.email_settings_btn = make_button("Email settings", "ghostButton")
        self.email_settings_btn.clicked.connect(lambda: self.ctx.navigate("settings", {"section": "email"}))
        email_actions.addWidget(self.email_settings_btn)
        self.test_email_btn = make_button("Send test email…", "ghostButton")
        self.test_email_btn.clicked.connect(self._on_test_email)
        email_actions.addWidget(self.test_email_btn)
        email_actions.addStretch(1)
        email_card.vbox.addLayout(email_actions)
        self.email_status_label = make_label("", "hintLabel", wrap=True, selectable=True)
        email_card.vbox.addWidget(self.email_status_label)
        layout.addWidget(email_card)

        # Delivery history
        history_card = GlassCard()
        history_card.add_header(
            "Delivery history",
            subtitle="Duplicate sends are blocked by the database for each report date and recipient.",
        )
        self.history_box = QVBoxLayout()
        self.history_box.setSpacing(7)
        history_card.vbox.addLayout(self.history_box)
        self.history_empty = make_label("No emails have been prepared or sent yet.", "muted")
        history_card.vbox.addWidget(self.history_empty)
        layout.addWidget(history_card)
        layout.addStretch(1)

    # ------------------------------------------------------------------ data
    def show_date(self, day_str: str) -> None:
        try:
            target = date.fromisoformat(str(day_str)[:10])
        except ValueError:
            return
        self.date_edit.setDate(QDate(target.year, target.month, target.day))
        self._selected_date = target.isoformat()
        self.refresh()

    def selected_date(self) -> str | None:
        return self._selected_date

    def refresh(self) -> None:
        app = self.ctx.app
        self._reports = app.db.list_reports(limit=120)
        keep = self._selected_date
        self.report_list.blockSignals(True)
        self.report_list.clear()
        selected_row = -1
        for index, report in enumerate(self._reports):
            text = (
                f"{report['report_date']}   ·   generated {_generated_stamp(report.get('generated_at'))}   ·   "
                f"observed ~{format_duration(float(report.get('observed_minutes') or 0) * 60)} est.   ·   "
                f"{int(report.get('analyzed_count') or 0)} analyzed"
            )
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, report["report_date"])
            self.report_list.addItem(item)
            if report["report_date"] == keep:
                selected_row = index
        if selected_row < 0 and self._reports:
            wanted = self.date_edit.date().toString("yyyy-MM-dd")
            dates = [r["report_date"] for r in self._reports]
            selected_row = dates.index(wanted) if wanted in dates else 0
        if selected_row >= 0:
            self.report_list.setCurrentRow(selected_row)
            # Signals are blocked while repopulating, so keep the selection in sync explicitly.
            self._selected_date = self.report_list.item(selected_row).data(Qt.ItemDataRole.UserRole)
        else:
            self._selected_date = None
        self.report_list.blockSignals(False)
        self.reports_empty.setVisible(not self._reports)
        self.report_list.setVisible(bool(self._reports))
        self._update_selected()
        self._refresh_email_state()
        self._refresh_history()

    def _on_selection_changed(self, current: QListWidgetItem | None, previous: QListWidgetItem | None = None) -> None:
        self._selected_date = current.data(Qt.ItemDataRole.UserRole) if current is not None else None
        self._update_selected()

    def _current_report(self) -> dict[str, Any] | None:
        if not self._selected_date:
            return None
        for report in self._reports:
            if report["report_date"] == self._selected_date:
                return report
        return None

    def _update_selected(self) -> None:
        report = self._current_report()
        has = report is not None
        for btn in (self.open_html_btn, self.open_txt_btn, self.open_folder_btn, self.regenerate_btn):
            btn.setEnabled(has and not self._busy)
        settings = self.ctx.settings()
        email_ready = bool(settings.email.enabled and settings.email.smtp_host and settings.email.sender and settings.email.recipient)
        self.email_btn.setEnabled(has and not self._busy and email_ready)
        self.email_btn.setToolTip(
            "Preview and approve sending this report by email" if (has and email_ready)
            else ("No report selected" if not has else "Configure email settings first")
        )
        self.generate_btn.setEnabled(not self._busy)
        if has:
            self.selected_label.setText(
                f"Selected {report['report_date']} · HTML: {report['html_path']} · TXT: {report['txt_path']} · "
                f"coverage {format_duration(float(report.get('coverage_minutes') or 0) * 60)} est., "
                f"observed {format_duration(float(report.get('observed_minutes') or 0) * 60)} est. "
                "(durations are estimates; the report contains no screenshots)."
            )
        else:
            self.selected_label.setText("No report selected.")

    def _refresh_email_state(self) -> None:
        settings = self.ctx.settings()
        email = settings.email
        configured = bool(email.enabled and email.smtp_host and email.sender and email.recipient)
        if configured:
            self.email_state_label.setText(
                f"Email is enabled: {email.sender} → {email.recipient} via {email.smtp_host}:{email.smtp_port} "
                f"({email.security.upper()}). HTML report attachment: "
                f"{'on' if settings.report.attach_html_to_email else 'off'}. Password is read from Windows Credential Manager only when sending."
            )
            self.test_email_btn.setEnabled(not self._busy)
        elif not email.enabled:
            self.email_state_label.setText(
                "Email delivery is disabled. Enable it in Settings → Reports & Email and enter SMTP details to email reports."
            )
            self.test_email_btn.setEnabled(False)
        else:
            self.email_state_label.setText(
                "Email is enabled but incomplete: set SMTP host, sender and recipient in Settings → Reports & Email."
            )
            self.test_email_btn.setEnabled(False)
        if email.auto_send_enabled and email.auto_send_approved_at:
            self.auto_state_label.setText(
                f"Automatic sending is approved for {email.auto_send_recipient or email.recipient} since "
                f"{_generated_stamp(email.auto_send_approved_at)}. It runs after the daily report is generated and still checks duplicate-send protection. "
                "Revoke it in Settings → Reports & Email at any time."
            )
        else:
            self.auto_state_label.setText(
                "Automatic sending is off. Reports are only emailed after you preview and approve each email. "
                "You can separately opt in to automatic daily delivery in Settings → Reports & Email."
            )
        last_test = email.last_test_status or str(self.ctx.app.db.get_setting("email.last_test_status", "") or "")
        self.email_status_label.setText(f"Last email test: {last_test}" if last_test else "Last email test: not run yet.")
        self._update_selected()

    def _refresh_history(self) -> None:
        while self.history_box.count():
            item = self.history_box.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        rows = self.ctx.app.db.list_email_reports(limit=25)
        self.history_empty.setVisible(not rows)
        for row in rows:
            frame = QFrame()
            frame.setObjectName("inlineBox")
            box = QVBoxLayout(frame)
            box.setContentsMargins(13, 9, 13, 9)
            box.setSpacing(3)
            top = QHBoxLayout()
            top.setSpacing(8)
            top.addWidget(make_label(str(row.get("report_date") or ""), "cardTitle"))
            top.addWidget(make_label(f"to {row.get('recipient') or '—'}", "muted"))
            status = str(row.get("status") or "")
            top.addWidget(Pill(STATUS_LABELS.get(status, status or "unknown"), STATUS_COLORS.get(status, theme.MUTED)))
            top.addStretch(1)
            attempts = int(row.get("attempts") or 0)
            meta = f"attempts {attempts}"
            if row.get("sent_at"):
                meta += f" · sent {_generated_stamp(row.get('sent_at'))}"
            elif row.get("approved_at"):
                meta += f" · approved {_generated_stamp(row.get('approved_at'))}"
            elif row.get("created_at"):
                meta += f" · created {_generated_stamp(row.get('created_at'))}"
            top.addWidget(make_label(meta, "hintLabel"))
            box.addLayout(top)
            if row.get("last_error"):
                box.addWidget(make_label(f"Last error: {row.get('last_error')}", "hintLabel", wrap=True))
            if row.get("message_id"):
                box.addWidget(make_label(f"Message-ID: {row.get('message_id')}", "hintLabel", wrap=True, selectable=True))
            self.history_box.addWidget(frame)

    # ------------------------------------------------------------------ generating / opening
    def _on_generate(self) -> None:
        day_str = self.date_edit.date().toString("yyyy-MM-dd")
        self._selected_date = day_str
        self.ctx.generate_report(day_str)

    def _on_regenerate(self) -> None:
        if not self._selected_date:
            return
        day_str = self._selected_date
        if ConfirmDialog.ask(
            self, title="Regenerate report",
            heading=f"Regenerate the report for {day_str}?",
            body="The stored HTML and TXT files will be rebuilt from the latest stored analyses. Any previous email approval stays tied to the old report content and will be rejected if the report changed.",
            confirm_text="Regenerate",
        ):
            self.ctx.generate_report(day_str)

    def _report_path(self, kind: str):
        report = self._current_report()
        if report is None:
            return None
        try:
            path = self.ctx.app.paths.resolve_report_path(report[f"{kind}_path"])
        except Exception:
            return None
        if not path.exists():
            QMessageBox.warning(self, "Report file missing", f"The {kind.upper()} file is missing:\n{path}\n\nUse Regenerate to rebuild it.")
            return None
        return path

    def _open_selected(self, kind: str) -> None:
        path = self._report_path(kind)
        if path is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _open_folder(self) -> None:
        path = self._report_path("html")
        if path is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))

    # ------------------------------------------------------------------ email
    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.generate_btn.setEnabled(not busy)
        self.test_email_btn.setEnabled(not busy and self.ctx.settings().email.enabled)
        self._update_selected()

    def _on_preview_email(self) -> None:
        day_str = self._selected_date
        if not day_str or self._busy:
            return
        settings = self.ctx.settings()
        self._set_busy(True)
        self.email_status_label.setText("Preparing the email preview…")
        app = self.ctx.app

        def _work():
            return app.email_service.prepare_preview(day_str, settings)

        def _done(preview: Any) -> None:
            self._set_busy(False)
            self.email_status_label.setText("Preview created — nothing has been sent yet.")
            dialog = EmailPreviewDialog(self, preview)
            if dialog.exec() == QDialog.DialogCode.Accepted and dialog.approved:
                self._send_approved(preview)
            else:
                self._refresh_history()
                self.ctx.notify("Email not sent — approval was cancelled.", "info")

        def _error(message: str) -> None:
            self._set_busy(False)
            self._refresh_history()
            if "already sent" in message.lower():
                QMessageBox.information(self, "Already sent", message)
            else:
                QMessageBox.warning(self, "Could not prepare email", message)
            self.email_status_label.setText(f"Email preview failed: {message}")

        self.ctx.runner.run(_work, on_done=_done, on_error=_error)

    def _send_approved(self, preview: Any) -> None:
        settings = self.ctx.settings()
        self._set_busy(True)
        self.email_status_label.setText(f"Sending approved report email to {preview.recipient}…")
        app = self.ctx.app

        def _work():
            return app.email_service.approve_and_send(int(preview.record_id), preview.approval_token, settings)

        def _done(result: Any) -> None:
            self._set_busy(False)
            attempts = (result or {}).get("attempts", 1) if isinstance(result, dict) else 1
            self.ctx.notify(f"Report emailed to {preview.recipient} (attempts: {attempts}).", "info")
            self.email_status_label.setText(
                f"Sent {preview.report_date} to {preview.recipient} at {_generated_stamp((result or {}).get('sent_at'))}."
            )
            app.events.publish("email_status", {"report_date": preview.report_date, "auto": False, **(result or {})})
            self.refresh()

        def _error(message: str) -> None:
            self._set_busy(False)
            self.email_status_label.setText(f"Sending failed: {message}")
            app.events.publish("email_status", {"report_date": preview.report_date, "auto": False, "ok": False, "reason": message})
            QMessageBox.warning(self, "Email not sent", message)
            self.refresh()

        self.ctx.runner.run(_work, on_done=_done, on_error=_error)

    def _on_test_email(self) -> None:
        settings = self.ctx.settings()
        recipient = settings.email.recipient
        if not recipient:
            return
        if not ConfirmDialog.ask(
            self, title="Send test email",
            heading=f"Send a short test email to {recipient}?",
            body="This sends one small message using your saved SMTP settings to verify the connection. It contains no report or screenshot. The password is read from Windows Credential Manager.",
            confirm_text="Send test email",
        ):
            return
        self._set_busy(True)
        self.email_status_label.setText("Sending test email…")
        app = self.ctx.app

        def _work():
            return app.email_service.send_test_email(settings)

        def _done(result: Any) -> None:
            self._set_busy(False)
            ok = bool((result or {}).get("ok")) if isinstance(result, dict) else False
            message = str((result or {}).get("message", "")) if isinstance(result, dict) else ""
            self.ctx.notify(message or ("Test email sent." if ok else "Test email failed."), "info" if ok else "error")
            self.refresh()

        def _error(message: str) -> None:
            self._set_busy(False)
            self.email_status_label.setText(f"Test email failed: {message}")
            self.ctx.notify(f"Test email failed: {message}", "error")
            self.refresh()

        self.ctx.runner.run(_work, on_done=_done, on_error=_error)
