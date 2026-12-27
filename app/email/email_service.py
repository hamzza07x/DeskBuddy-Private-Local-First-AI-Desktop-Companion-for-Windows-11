"""SMTP delivery with explicit preview/approval and duplicate-send prevention.

Secrets are never stored in config, the database or logs: the SMTP password is
kept in the OS credential vault (see :mod:`app.core.credentials`). Emails carry
text summaries and optionally the generated HTML report; they never attach
screenshots or raw screen contents.
"""

from __future__ import annotations

import hashlib
import html as html_lib
import logging
import re
import secrets
import smtplib
import ssl
import threading
import time
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import make_msgid
from pathlib import Path
from typing import Any, Callable

from app.core.configuration import EMAIL_RE, AppSettings, ConfigManager
from app.core.credentials import CredentialStore, smtp_account_key
from app.core.paths import RuntimePaths
from app.database.database import Database, DuplicateEmailError
from app.utils.time_utils import now_local, to_iso

logger = logging.getLogger(__name__)


class EmailError(RuntimeError):
    """Base class for user-presentable email errors."""


class EmailNotConfiguredError(EmailError):
    pass


class EmailApprovalRequiredError(EmailError):
    pass


class EmailDeliveryError(EmailError):
    pass


class EmailConnectionError(EmailError):
    pass


@dataclass(slots=True)
class EmailPreview:
    report_date: str
    recipient: str
    sender: str
    subject: str
    text_body: str
    html_body: str
    report_path: str
    content_hash: str
    record_id: int | None = None
    approval_token: str = ""
    attachment_name: str = ""
    attach_html: bool = True
    attached_html: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "report_date": self.report_date,
            "recipient": self.recipient,
            "sender": self.sender,
            "subject": self.subject,
            "text_body": self.text_body,
            "html_body": self.html_body,
            "report_path": self.report_path,
            "content_hash": self.content_hash,
            "record_id": self.record_id,
            "approval_token": self.approval_token,
            "attachment_name": self.attachment_name,
            "attach_html": self.attach_html,
        }


def _sanitize_header(value: str) -> str:
    return re.sub(r"[\r\n]+", " ", value or "").strip()


class EmailService:
    def __init__(
        self,
        *,
        db: Database,
        paths: RuntimePaths,
        credentials: CredentialStore,
        settings_provider: Callable[[], AppSettings] | None = None,
        config_manager: ConfigManager | None = None,
        smtp_factory: Callable[..., Any] | None = None,
    ):
        self.db = db
        self.paths = paths
        self.credentials = credentials
        self.config_manager = config_manager
        self._settings_provider = settings_provider or (config_manager.load if config_manager else AppSettings)
        self._smtp_factory = smtp_factory or self._default_smtp_factory
        self._send_lock = threading.Lock()

    # ------------------------------------------------------------------ settings/password
    def _settings(self, settings: AppSettings | None = None) -> AppSettings:
        return settings if settings is not None else self._settings_provider()

    @staticmethod
    def _account(settings: EmailSettingsLike) -> str:
        return smtp_account_key(settings.username, settings.sender)

    def store_password(self, password: str, settings: AppSettings | None = None) -> None:
        settings = self._settings(settings)
        account = self._account(settings.email)
        if not settings.email.username and not settings.email.sender:
            raise EmailNotConfiguredError("Set the SMTP username or sender before saving a password.")
        if password is None or password == "":
            self.credentials.delete_password(account)
            return
        self.credentials.set_password(account, password)

    def get_password(self, settings: AppSettings | None = None) -> str | None:
        settings = self._settings(settings)
        return self.credentials.get_password(self._account(settings.email))

    def has_password(self, settings: AppSettings | None = None) -> bool:
        return bool(self.get_password(settings))

    def delete_password(self, settings: AppSettings | None = None) -> None:
        settings = self._settings(settings)
        self.credentials.delete_password(self._account(settings.email))

    # ------------------------------------------------------------------ validation
    @staticmethod
    def validate_for_send(settings: AppSettings) -> None:
        email = settings.email
        missing: list[str] = []
        if not email.enabled:
            missing.append("email delivery is disabled")
        if not email.smtp_host:
            missing.append("SMTP host")
        if not email.sender or not EMAIL_RE.match(email.sender):
            missing.append("valid sender address")
        if not email.recipient or not EMAIL_RE.match(email.recipient):
            missing.append("valid recipient address")
        if missing:
            raise EmailNotConfiguredError("Email settings incomplete: " + ", ".join(missing) + ".")

    def _resolve_password(self, settings: AppSettings) -> str | None:
        password = self.get_password(settings)
        # If username exists, a password is required. Many local/test relays accept no auth.
        if settings.email.username and not password:
            raise EmailNotConfiguredError(
                "No SMTP password is saved for this account. Enter it in Settings → Email; it is stored in Windows Credential Manager."
            )
        return password

    @staticmethod
    def _default_smtp_factory(host: str, port: int, security: str, timeout: int, password: str | None, username: str) -> Any:
        context = ssl.create_default_context()
        if security == "ssl":
            client: smtplib.SMTP = smtplib.SMTP_SSL(host, port, timeout=timeout, context=context)
        else:
            client = smtplib.SMTP(host, port, timeout=timeout)
        return client

    def _connect(self, settings: AppSettings, password: str | None) -> Any:
        email = settings.email
        if not email.smtp_host:
            raise EmailNotConfiguredError("Enter an SMTP host first.")
        client = None
        try:
            client = self._smtp_factory(
                email.smtp_host, int(email.smtp_port), email.security,
                int(email.smtp_timeout_seconds), password, email.username,
            )
            client.ehlo()
            if email.security == "starttls":
                client.starttls(context=ssl.create_default_context())
                client.ehlo()
            if email.username:
                if not password:
                    raise EmailNotConfiguredError("An SMTP password is required for this username.")
                client.login(email.username, password)
            return client
        except EmailNotConfiguredError:
            self._safe_quit(client)
            raise
        except smtplib.SMTPAuthenticationError as exc:
            self._safe_quit(client)
            raise EmailConnectionError(
                "SMTP sign-in failed. Check the username and app password (Gmail and Outlook usually require an app password)."
            ) from exc
        except (smtplib.SMTPException, ssl.SSLError, OSError, TimeoutError) as exc:
            self._safe_quit(client)
            raise EmailConnectionError(f"Could not connect to {email.smtp_host}:{email.smtp_port}: {exc}") from exc

    @staticmethod
    def _safe_quit(client: Any) -> None:
        if client is None:
            return
        try:
            client.quit()
        except Exception:
            try:
                client.close()
            except Exception:
                pass

    def test_connection(self, settings: AppSettings | None = None) -> dict[str, Any]:
        settings = self._settings(settings)
        try:
            email = settings.email
            if not email.smtp_host:
                raise EmailNotConfiguredError("Enter an SMTP host first.")
            password = self._resolve_password(settings)
            client = self._connect(settings, password)
            try:
                code, _msg = client.noop()
            finally:
                self._safe_quit(client)
            result = {"ok": True, "message": f"Connected to {email.smtp_host}:{email.smtp_port} ({email.security.upper()}) successfully."}
            self._record_test(settings, result["message"])
            return result
        except EmailError as exc:
            message = str(exc)
            self._record_test(settings, f"Failed: {message}")
            return {"ok": False, "message": message}
        except Exception as exc:
            logger.exception("Unexpected SMTP connection test failure")
            message = f"Connection test failed: {exc.__class__.__name__}"
            self._record_test(settings, f"Failed: {message}")
            return {"ok": False, "message": message}

    def send_test_email(self, settings: AppSettings | None = None) -> dict[str, Any]:
        """Send a short test message to the configured recipient (explicit user action only)."""
        settings = self._settings(settings)
        try:
            self.validate_for_send(settings)
            password = self._resolve_password(settings)
            message = EmailMessage()
            message["Subject"] = "DeskBuddy SMTP test"
            message["From"] = settings.email.sender
            message["To"] = settings.email.recipient
            message["Message-ID"] = make_msgid(domain="deskbuddy.local")
            message.set_content(
                "This is a test email from DeskBuddy.\n\n"
                "If you received it, your SMTP settings work. No screenshots or reports are attached to this test."
            )
            client = self._connect(settings, password)
            try:
                client.send_message(message)
            finally:
                self._safe_quit(client)
            status = f"Test email sent to {settings.email.recipient}."
            self._record_test(settings, status)
            logger.info("SMTP test email sent to %s", _mask_email(settings.email.recipient))
            return {"ok": True, "message": status}
        except EmailError as exc:
            message = str(exc)
            self._record_test(settings, f"Test email failed: {message}")
            return {"ok": False, "message": message}
        except Exception as exc:
            logger.exception("Unexpected test email failure")
            message = f"Test email failed: {exc.__class__.__name__}"
            self._record_test(settings, f"Test email failed: {message}")
            return {"ok": False, "message": message}

    def _record_test(self, settings: AppSettings, status: str) -> None:
        # Store the status separately; never overwrite config.json with possibly unsaved form values.
        settings.email.last_test_status = status[:300]
        self.db.set_setting("email.last_test_status", status[:300])

    # ------------------------------------------------------------------ report helpers
    def _load_report(self, report_date: str) -> dict[str, Any]:
        report = self.db.get_report(report_date)
        if not report:
            raise EmailNotConfiguredError(
                f"No report exists yet for {report_date}. Generate the report before emailing it."
            )
        return report

    def _read_report_files(self, report: dict[str, Any]) -> tuple[Path, str, str]:
        html_file = self.paths.resolve_report_path(report["html_path"])
        txt_file = self.paths.resolve_report_path(report["txt_path"])
        if not html_file.exists() or not txt_file.exists():
            raise EmailNotConfiguredError(
                f"Report files for {report['report_date']} are missing. Generate the report again."
            )
        return html_file, html_file.read_text(encoding="utf-8"), txt_file.read_text(encoding="utf-8")

    @staticmethod
    def _content_hash(html_content: str, recipient: str, subject: str) -> str:
        digest = hashlib.sha256()
        digest.update(html_content.encode("utf-8"))
        digest.update(b"\0")
        digest.update(recipient.lower().encode("utf-8"))
        digest.update(b"\0")
        digest.update(subject.encode("utf-8"))
        return digest.hexdigest()

    @staticmethod
    def _compose_bodies(
        report_date: str, analysis_summary: str, recommendations: list[dict[str, Any]], txt_report: str,
    ) -> tuple[str, str]:
        rec_lines = [f"- {rec.get('text', '')}" for rec in recommendations[:3] if rec.get("text")]
        text_body = (
            f"DeskBuddy daily activity report — {report_date}\n"
            f"{'=' * 52}\n\n"
            f"{analysis_summary}\n\n"
        )
        if rec_lines:
            text_body += "Selected evidence-based prompts:\n" + "\n".join(rec_lines) + "\n\n"
        text_body += (
            "Durations in the report are estimates from periodic screenshots; task descriptions reflect visible "
            "activity and do not verify completion. No screenshot images or raw screen contents are attached.\n\n"
            "Full plain-text report:\n"
            "----------------------------------------\n"
            f"{txt_report.strip()}\n"
        )
        rec_html = "".join(
            f"<li>{html_lib.escape(str(rec.get('text', '')))}</li>" for rec in recommendations[:3] if rec.get("text")
        )
        html_body = (
            "<!DOCTYPE html><html><head><meta charset='utf-8'></head>"
            "<body style=\"margin:0;padding:24px;background:#080d1a;color:#e9eefc;font-family:'Segoe UI',Arial,sans-serif;line-height:1.6\">"
            "<div style=\"max-width:620px;margin:0 auto;background:#101829;border:1px solid #26324d;border-radius:18px;padding:26px\">"
            "<div style=\"font-size:12px;letter-spacing:.14em;text-transform:uppercase;color:#8be9d0;font-weight:700\">DeskBuddy · Local report</div>"
            f"<h1 style=\"margin:8px 0 4px;font-size:26px;color:#ffffff\">Daily Activity Report</h1>"
            f"<div style=\"color:#9aa8c7;margin-bottom:16px\">{html_lib.escape(report_date)}</div>"
            f"<p style=\"margin:0 0 14px;color:#d7ddf1\">{html_lib.escape(analysis_summary)}</p>"
            + (f"<div style=\"font-weight:700;margin-top:16px;color:#b9a7ff\">Selected prompts</div><ul style=\"margin:8px 0 0;padding-left:20px;color:#d7ddf1\">{rec_html}</ul>" if rec_html else "")
            + "<div style=\"margin-top:18px;padding:12px 14px;border-radius:12px;background:rgba(139,233,208,.08);border:1px solid rgba(139,233,208,.25);font-size:13px;color:#cfe9e2\">"
            "Durations are estimates. No screenshot images or raw screen contents are attached.</div>"
            "<div style=\"margin-top:16px;font-size:12.5px;color:#8b9abb\">The complete formatted report is attached as an HTML file and included below as plain text.</div>"
            "</div></body></html>"
        )
        return text_body, html_body

    # ------------------------------------------------------------------ preview / approval
    def prepare_preview(self, report_date: str, settings: AppSettings | None = None) -> EmailPreview:
        """Build the exact email content and create a pending-approval record (nothing sent)."""
        settings = self._settings(settings)
        email = settings.email
        if not email.recipient:
            raise EmailNotConfiguredError("Set a recipient address in Settings → Email first.")
        if not email.sender:
            raise EmailNotConfiguredError("Set a sender address in Settings → Email first.")
        if not EMAIL_RE.match(email.recipient) or not EMAIL_RE.match(email.sender):
            raise EmailNotConfiguredError("Sender or recipient address is not valid.")
        report = self._load_report(report_date)
        html_file, html_content, txt_content = self._read_report_files(report)
        summary = self.db.get_daily_summary(report_date)
        analysis = (summary or {}).get("analysis") or {}
        executive = str(analysis.get("executive_summary") or f"DeskBuddy report for {report_date}.")
        recommendations = self.db.list_recommendations(report_date)
        text_body, html_body = self._compose_bodies(report_date, executive, recommendations, txt_content)
        subject = _sanitize_header(f"DeskBuddy Daily Report — {report_date}")
        attachment_name = f"DeskBuddy-Report-{report_date}.html"
        content_hash = self._content_hash(html_content, email.recipient, subject)
        token = secrets.token_urlsafe(24)
        try:
            record = self.db.create_or_reset_email_record(
                report_date=report_date,
                recipient=email.recipient,
                sender=email.sender,
                subject=subject,
                report_path=report["html_path"],
                content_hash=content_hash,
                approval_token=token,
            )
        except DuplicateEmailError:
            raise
        return EmailPreview(
            report_date=report_date,
            recipient=email.recipient,
            sender=email.sender,
            subject=subject,
            text_body=text_body,
            html_body=html_body,
            report_path=report["html_path"],
            content_hash=content_hash,
            record_id=int(record["id"]),
            approval_token=token,
            attachment_name=attachment_name,
            attach_html=bool(settings.report.attach_html_to_email),
            attached_html=html_content,
        )

    def approve(self, record_id: int, approval_token: str, settings: AppSettings | None = None) -> dict[str, Any]:
        """Record the user's explicit approval for one specific preview token."""
        settings = self._settings(settings)
        record = self.db.get_email_by_id(record_id)
        if not record:
            raise EmailError("The email approval record no longer exists.")
        if record["status"] == "sent":
            raise DuplicateEmailError(f"The report for {record['report_date']} was already sent to {record['recipient']}.")
        if record["status"] in {"approved", "sending"}:
            if secrets.compare_digest(str(record.get("approval_token") or ""), str(approval_token or "")):
                return record
            raise EmailError("A different send for this report is already approved or in progress.")
        if not approval_token or not secrets.compare_digest(str(record.get("approval_token") or ""), str(approval_token or "")):
            raise EmailApprovalRequiredError("Approval token does not match the current email preview. Review the preview again.")
        if record["recipient"] != settings.email.recipient or record["sender"] != settings.email.sender:
            raise EmailApprovalRequiredError("The sender or recipient changed after the preview was created. Review the preview again.")
        self.validate_for_send(settings)
        stamp = to_iso(now_local())
        self.db.update_email_record(record_id, status="approved", approved_at=stamp, last_error="")
        updated = self.db.get_email_by_id(record_id)
        assert updated is not None
        return updated

    # ------------------------------------------------------------------ sending
    def _build_message(self, preview: EmailPreview, record: dict[str, Any]) -> EmailMessage:
        settings = self._settings()
        message = EmailMessage()
        message["Subject"] = preview.subject
        message["From"] = preview.sender
        message["To"] = preview.recipient
        message["Message-ID"] = make_msgid(domain="deskbuddy.local")
        message["X-DeskBuddy-Report-Date"] = preview.report_date
        message.set_content(preview.text_body)
        message.add_alternative(preview.html_body, subtype="html")
        if preview.attach_html:
            file_path = self.paths.resolve_report_path(record["report_path"])
            if not file_path.exists():
                raise EmailNotConfiguredError("The generated HTML report is missing; regenerate it before sending.")
            html_content = file_path.read_text(encoding="utf-8")
            # Pass text with an explicit charset: attaching raw bytes produced a
            # text/html part without a charset parameter, so non-ASCII characters
            # (— in the report title) were decoded as ASCII replacement characters.
            message.add_attachment(
                html_content, subtype="html", filename=preview.attachment_name, charset="utf-8",
            )
            # Custom attributes read back from messages created in tests.
            message._deskbuddy_attachment_name = preview.attachment_name
        return message

    def _preview_from_record(self, record: dict[str, Any], settings: AppSettings) -> EmailPreview:
        # ``record`` is an email_reports row (no report paths); the report row supplies them.
        report_date = record["report_date"]
        report = self._load_report(report_date)
        html_file, html_content, txt_content = self._read_report_files(report)
        summary = self.db.get_daily_summary(report_date)
        analysis = (summary or {}).get("analysis") or {}
        executive = str(analysis.get("executive_summary") or f"DeskBuddy report for {report_date}.")
        text_body, html_body = self._compose_bodies(report_date, executive, self.db.list_recommendations(report_date), txt_content)
        expected_hash = self._content_hash(html_content, record["recipient"], record["subject"])
        if expected_hash != record["content_hash"]:
            raise EmailApprovalRequiredError(
                "The report or recipient changed after approval. Review and approve the updated email preview before sending."
            )
        return EmailPreview(
            report_date=report_date,
            recipient=record["recipient"],
            sender=record["sender"],
            subject=record["subject"],
            text_body=text_body,
            html_body=html_body,
            report_path=record["report_path"],
            content_hash=record["content_hash"],
            record_id=int(record["id"]),
            approval_token=record["approval_token"],
            attachment_name=f"DeskBuddy-Report-{report_date}.html",
            attach_html=bool(settings.report.attach_html_to_email),
            attached_html=html_content,
        )

    def send_approved(
        self,
        record_id: int,
        approval_token: str,
        settings: AppSettings | None = None,
        *,
        max_attempts: int = 3,
        retry_delay_seconds: float = 1.0,
    ) -> dict[str, Any]:
        """Send an already-approved preview, with bounded retries and dedupe checks."""
        settings = self._settings(settings)
        with self._send_lock:
            record = self.db.get_email_by_id(record_id)
            if not record:
                raise EmailError("The email record no longer exists.")
            if record["status"] == "sent":
                raise DuplicateEmailError(
                    f"The report for {record['report_date']} was already sent to {record['recipient']}."
                )
            if record["status"] not in {"approved", "failed"}:
                raise EmailApprovalRequiredError(
                    "This email has not been approved. Preview it and approve before sending."
                )
            if record["status"] == "failed":
                # A failed delivery may be retried only with the same approval token.
                if not approval_token or not secrets.compare_digest(str(record.get("approval_token") or ""), str(approval_token)):
                    raise EmailApprovalRequiredError("Approval token does not match this delivery record.")
            elif not approval_token or not secrets.compare_digest(str(record.get("approval_token") or ""), str(approval_token)):
                raise EmailApprovalRequiredError("Approval token does not match this delivery record.")
            if self.db.has_sent_email(record["report_date"], record["recipient"]):
                self.db.update_email_record(record_id, status="sent")
                raise DuplicateEmailError(
                    f"The report for {record['report_date']} was already sent to {record['recipient']}."
                )
            self.validate_for_send(settings)
            if record["recipient"] != settings.email.recipient or record["sender"] != settings.email.sender:
                raise EmailApprovalRequiredError("Sender or recipient changed after approval. Create and approve a new preview.")
            preview = self._preview_from_record(record, settings)
            message = self._build_message(preview, record)
            password = self._resolve_password(settings)
            attempts_allowed = max(1, int(max_attempts))
            last_error = ""
            for attempt in range(1, attempts_allowed + 1):
                record = self.db.get_email_by_id(record_id)
                assert record is not None
                attempts = int(record.get("attempts") or 0) + 1
                stamp = to_iso(now_local())
                try:
                    self.db.update_email_record(
                        record_id, status="sending", attempts=attempts, last_error="", updated_at=stamp,
                    )
                except Exception as exc:
                    # Unique in-flight/sent indexes surface here as a last line of defence.
                    raise DuplicateEmailError("Another send of this report is already approved or in progress.") from exc
                client = None
                try:
                    client = self._connect(settings, password)
                    client.send_message(message)
                    message_id = str(message.get("Message-ID") or "")
                    sent_at = to_iso(now_local())
                    try:
                        self.db.update_email_record(
                            record_id, status="sent", message_id=message_id, sent_at=sent_at,
                            last_error="", updated_at=sent_at,
                        )
                    except Exception as exc:
                        raise DuplicateEmailError(
                            "The message was accepted by SMTP, but the delivery record could not be marked sent. "
                            "Check the Sent folder before trying again."
                        ) from exc
                    logger.info("Report email sent for %s to %s (attempts=%s)", record["report_date"], _mask_email(record["recipient"]), attempts)
                    return {
                        "ok": True, "status": "sent", "record_id": record_id, "attempts": attempts,
                        "message_id": message_id, "sent_at": sent_at, "recipient": record["recipient"],
                    }
                except (EmailError, smtplib.SMTPException, ssl.SSLError, OSError, TimeoutError) as exc:
                    last_error = str(exc)[:400] or exc.__class__.__name__
                    self._safe_quit(client)
                    logger.warning("Email attempt %s/%s failed for %s: %s", attempt, attempts_allowed, record["report_date"], exc.__class__.__name__)
                    if attempt < attempts_allowed:
                        self.db.update_email_record(
                            record_id, status="approved", last_error=last_error,
                            updated_at=to_iso(now_local()),
                        )
                        if retry_delay_seconds > 0:
                            time.sleep(retry_delay_seconds * attempt)
                    else:
                        self.db.update_email_record(
                            record_id, status="failed", last_error=last_error,
                            updated_at=to_iso(now_local()),
                        )
                        self.db.add_error("email", exc.__class__.__name__, f"Report email delivery failed: {last_error}")
                finally:
                    self._safe_quit(client)
            raise EmailDeliveryError(
                f"Could not send the report after {attempts_allowed} attempt(s): {last_error}. "
                "Review the delivery error, then preview and approve again to retry."
            )

    def approve_and_send(
        self, record_id: int, approval_token: str, settings: AppSettings | None = None,
        *, max_attempts: int = 3, retry_delay_seconds: float = 1.0,
    ) -> dict[str, Any]:
        """Approve a fresh preview and send it in one explicit user action."""
        settings = self._settings(settings)
        self.validate_for_send(settings)
        self.approve(record_id, approval_token, settings)
        return self.send_approved(record_id, approval_token, settings, max_attempts=max_attempts, retry_delay_seconds=retry_delay_seconds)

    # ------------------------------------------------------------------ automatic path
    def auto_send_eligible(self, settings: AppSettings | None = None) -> tuple[bool, str]:
        settings = self._settings(settings)
        email = settings.email
        if not email.enabled:
            return False, "Email delivery is disabled."
        if not email.auto_send_enabled or not email.auto_send_approved_at:
            return False, "Automatic sending has not been approved."
        if not email.auto_send_recipient or email.auto_send_recipient != email.recipient:
            return False, "Automatic sending approval does not match the current recipient."
        if not email.smtp_host or not email.sender or not email.recipient:
            return False, "Email configuration is incomplete."
        return True, "Approved for automatic delivery."

    def maybe_auto_send(self, report_date: str, settings: AppSettings | None = None) -> dict[str, Any]:
        """Send only when the user explicitly approved automatic delivery for this recipient.

        Returns a status dict; never raises for ineligible, duplicate or delivery states.
        """
        settings = self._settings(settings)
        eligible, reason = self.auto_send_eligible(settings)
        if not eligible:
            return {"ok": False, "status": "not_eligible", "reason": reason}
        recipient = settings.email.recipient
        if self.db.has_sent_email(report_date, recipient):
            return {"ok": True, "status": "skipped_duplicate", "reason": "Report was already emailed to this recipient."}
        existing = self.db.get_email_report(report_date, recipient)
        if existing and existing["status"] == "sending":
            return {"ok": False, "status": "skipped_in_progress", "reason": "A send is already in progress."}
        try:
            preview = self.prepare_preview(report_date, settings)
            result = self.approve_and_send(
                int(preview.record_id or 0), preview.approval_token, settings,
            )
            result["auto"] = True
            return result
        except DuplicateEmailError as exc:
            return {"ok": True, "status": "skipped_duplicate", "reason": str(exc)}
        except EmailError as exc:
            logger.warning("Automatic report email was not sent: %s", exc.__class__.__name__)
            return {"ok": False, "status": "failed", "reason": str(exc)}

    def delivery_history(self, limit: int = 50) -> list[dict[str, Any]]:
        return self.db.list_email_reports(limit=limit)


EmailSettingsLike = Any


def _mask_email(address: str) -> str:
    try:
        local, domain = address.split("@", 1)
        return (local[:2] + "***@" + domain) if len(local) > 2 else ("***@" + domain)
    except ValueError:
        return "***"
