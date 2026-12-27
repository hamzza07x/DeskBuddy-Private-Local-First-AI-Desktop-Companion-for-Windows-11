"""Email preview/approval/sending, SMTP handling and duplicate-send prevention tests."""

from __future__ import annotations

import smtplib
from datetime import datetime
from email.message import EmailMessage
from typing import Any

import pytest

from app.core.credentials import MemoryCredentialStore
from app.database.database import DuplicateEmailError
from app.email.email_service import (
    EmailApprovalRequiredError,
    EmailConnectionError,
    EmailDeliveryError,
    EmailError,
    EmailNotConfiguredError,
    EmailService,
)
from app.reports.report_generator import ReportGenerator
from tests.conftest import insert_analyzed, make_analysis

DAY = "2026-12-25"


class FakeSMTP:
    def __init__(self, factory: "FakeSMTPFactory", plan: dict[str, Any], args: tuple[Any, ...]):
        self.factory = factory
        self.plan = plan
        self.args = args
        self.calls: list[Any] = []
        self.sent: list[EmailMessage] = []
        self.quit_called = False
        self.send_errors = list(plan.get("send_errors", []))

    def ehlo(self):
        self.calls.append("ehlo")
        if self.plan.get("ehlo_error"):
            raise self.plan["ehlo_error"]
        return 250, b"ok"

    def starttls(self, context=None):
        self.calls.append("starttls")
        assert context is not None
        return 220, b"ready"

    def login(self, username, password):
        self.calls.append(("login", username, password))
        if self.plan.get("login_error"):
            raise self.plan["login_error"]
        return 235, b"ok"

    def noop(self):
        self.calls.append("noop")
        return 250, b"ok"

    def send_message(self, message):
        self.calls.append("send_message")
        if self.send_errors:
            error = self.send_errors.pop(0)
            if error is not None:
                raise error
        self.sent.append(message)
        return {}

    def quit(self):
        self.quit_called = True
        self.calls.append("quit")

    def close(self):
        self.calls.append("close")


class FakeSMTPFactory:
    def __init__(self, plans: list[dict[str, Any]] | None = None):
        self.plans = list(plans or [])
        self.connections: list[FakeSMTP] = []

    def __call__(self, host, port, security, timeout, password, username):
        plan = self.plans.pop(0) if self.plans else {}
        if plan.get("connect_error"):
            raise plan["connect_error"]
        connection = FakeSMTP(self, plan, (host, port, security, timeout, password, username))
        self.connections.append(connection)
        return connection


@pytest.fixture
def populated_report(enabled_app):
    db, paths = enabled_app.db, enabled_app.paths
    insert_analyzed(db, datetime(2026, 12, 25, 9, 0, 0), analysis=make_analysis(description="Editing main.py parser module"))
    insert_analyzed(db, datetime(2026, 12, 25, 9, 1, 0), analysis=make_analysis(description="Editing main.py parser module"))
    ReportGenerator(db, paths, enabled_app.current_settings).generate(DAY)
    return DAY


def _configure(app, **overrides: Any):
    settings = app.current_settings()
    email = settings.email
    email.enabled = True
    email.smtp_host = "smtp.example.com"
    email.smtp_port = 587
    email.security = "starttls"
    email.username = "bot@example.com"
    email.sender = "bot@example.com"
    email.recipient = "me@example.com"
    email.smtp_timeout_seconds = 10
    for key, value in overrides.items():
        setattr(email, key, value)
    app.save_settings(settings)
    return app.current_settings()


def _make_service(app, plans=None, *, password: str | None = "app-password"):
    factory = FakeSMTPFactory(plans)
    service = EmailService(
        db=app.db,
        paths=app.paths,
        credentials=app.credentials,
        settings_provider=app.current_settings,
        config_manager=app.config_manager,
        smtp_factory=factory,
    )
    if password is not None:
        settings = app.current_settings()
        if settings.email.username or settings.email.sender:
            service.store_password(password, settings)
    return service, factory


# --------------------------------------------------------------------------- validation & credentials
def test_validate_for_send_reports_missing_configuration(app_service):
    settings = app_service.current_settings()
    with pytest.raises(EmailNotConfiguredError) as excinfo:
        EmailService.validate_for_send(settings)
    message = str(excinfo.value)
    assert "disabled" in message and "SMTP host" in message and "sender" in message and "recipient" in message

    settings.email.enabled = True
    settings.email.smtp_host = "smtp.example.com"
    settings.email.sender = "bot@example.com"
    settings.email.recipient = "me@example.com"
    EmailService.validate_for_send(settings)  # no raise


def test_password_is_stored_in_credential_store_not_config(app_service, populated_report):
    service, _factory = _make_service(app_service, password=None)
    settings = app_service.current_settings()  # no email username yet
    with pytest.raises(EmailNotConfiguredError):
        service.store_password("secret", settings)
    settings = _configure(app_service)
    assert isinstance(app_service.credentials, MemoryCredentialStore)
    service.store_password("app-password", settings)
    assert service.has_password(settings) is True
    assert service.get_password(settings) == "app-password"
    config_text = app_service.paths.config_path.read_text(encoding="utf-8")
    assert "app-password" not in config_text
    assert "smtp_password" not in config_text.lower()
    # Storing an empty password removes it.
    service.store_password("", settings)
    assert service.has_password(settings) is False
    service.store_password("second", settings)
    service.delete_password(settings)
    assert service.get_password(settings) is None


def test_missing_password_for_username_is_reported(app_service, populated_report):
    _configure(app_service)
    service, factory = _make_service(app_service, password=None)
    result = service.test_connection()
    assert result["ok"] is False and "password" in result["message"].lower()
    assert factory.connections == []


# --------------------------------------------------------------------------- connection tests
def test_test_connection_uses_starttls_and_login(app_service):
    _configure(app_service)
    service, factory = _make_service(app_service)
    result = service.test_connection()
    assert result == {"ok": True, "message": "Connected to smtp.example.com:587 (STARTTLS) successfully."}
    conn = factory.connections[0]
    assert conn.args == ("smtp.example.com", 587, "starttls", 10, "app-password", "bot@example.com")
    assert conn.calls == ["ehlo", "starttls", "ehlo", ("login", "bot@example.com", "app-password"), "noop", "quit"]
    assert conn.quit_called
    assert app_service.db.get_setting("email.last_test_status") == result["message"]


def test_test_connection_ssl_skips_starttls(app_service):
    _configure(app_service, security="ssl", smtp_port=465)
    service, factory = _make_service(app_service)
    result = service.test_connection()
    assert result["ok"] is True and "SSL" in result["message"]
    assert "starttls" not in factory.connections[0].calls


def test_test_connection_maps_auth_and_network_failures(app_service):
    _configure(app_service)
    auth = smtplib.SMTPAuthenticationError(535, b"bad credentials")
    service, factory = _make_service(app_service, plans=[{"login_error": auth}])
    result = service.test_connection()
    assert result["ok"] is False
    assert "sign-in failed" in result["message"] and "app password" in result["message"]
    assert "bad credentials" not in result["message"]
    assert factory.connections[0].quit_called

    service, factory = _make_service(app_service, plans=[{"connect_error": OSError("connection refused")}])
    result = service.test_connection()
    assert result["ok"] is False and "Could not connect to smtp.example.com:587" in result["message"]
    assert app_service.db.get_setting("email.last_test_status").startswith("Failed:")


def test_send_test_email_is_explicit_and_has_no_attachments(app_service):
    _configure(app_service)
    service, factory = _make_service(app_service)
    result = service.send_test_email()
    assert result["ok"] is True and "me@example.com" in result["message"]
    message = factory.connections[0].sent[0]
    assert message["To"] == "me@example.com" and message["From"] == "bot@example.com"
    assert message["Subject"] == "DeskBuddy SMTP test"
    assert message.get_content_type() == "text/plain"
    assert list(message.iter_attachments()) == []
    assert "No screenshots or reports are attached" in message.get_content()


def test_send_test_email_respects_disabled_email(app_service):
    service, factory = _make_service(app_service, password=None)
    result = service.send_test_email()
    assert result["ok"] is False and "disabled" in result["message"]
    assert factory.connections == []


# --------------------------------------------------------------------------- preview & approval
def test_prepare_preview_requires_report_and_addresses(app_service):
    service, _ = _make_service(app_service, password=None)
    with pytest.raises(EmailNotConfiguredError, match="recipient"):
        service.prepare_preview(DAY)
    _configure(app_service)
    with pytest.raises(EmailNotConfiguredError, match="No report exists yet"):
        service.prepare_preview(DAY)


def test_prepare_preview_builds_content_without_sending(app_service, populated_report):
    _configure(app_service)
    service, factory = _make_service(app_service)
    preview = service.prepare_preview(DAY)
    assert factory.connections == []  # nothing was sent
    assert preview.report_date == DAY
    assert preview.recipient == "me@example.com" and preview.sender == "bot@example.com"
    assert DAY in preview.subject and "DeskBuddy Daily Report" in preview.subject
    assert "Editing main.py parser module" in preview.text_body
    assert "No screenshot images or raw screen contents are attached" in preview.text_body
    assert "Full plain-text report" in preview.text_body
    assert "DESKBUDDY DAILY ACTIVITY REPORT" in preview.text_body  # full plain-text report included
    assert preview.html_body.startswith("<!DOCTYPE html>") and "Daily Activity Report" in preview.html_body
    assert preview.attach_html is True
    assert preview.attached_html.startswith("<!DOCTYPE html>")
    assert preview.attachment_name == f"DeskBuddy-Report-{DAY}.html"
    assert len(preview.content_hash) == 64
    assert preview.record_id and len(preview.approval_token) >= 24
    assert preview.report_path == f"reports/2026/12/{DAY}.html"

    record = app_service.db.get_email_by_id(preview.record_id)
    assert record["status"] == "pending_approval"
    assert record["recipient"] == "me@example.com"
    assert record["approval_token"] == preview.approval_token
    assert record["content_hash"] == preview.content_hash
    assert record["attempts"] == 0 and not record["sent_at"] and not record["approved_at"]
    # to_dict omits the attached HTML blob but includes everything needed by the dialog.
    data = preview.to_dict()
    assert data["record_id"] == preview.record_id and "attached_html" not in data


def test_re_previewing_pending_record_rotates_token(app_service, populated_report):
    _configure(app_service)
    service, factory = _make_service(app_service)
    first = service.prepare_preview(DAY)
    second = service.prepare_preview(DAY)
    assert second.record_id == first.record_id
    assert second.approval_token != first.approval_token
    with pytest.raises(EmailApprovalRequiredError):
        service.approve(first.record_id, first.approval_token)
    assert app_service.db.get_email_by_id(first.record_id)["status"] == "pending_approval"
    assert factory.connections == []


def test_approve_requires_matching_token_and_unchanged_addresses(app_service, populated_report):
    _configure(app_service)
    service, _ = _make_service(app_service)
    preview = service.prepare_preview(DAY)
    with pytest.raises(EmailApprovalRequiredError, match="token"):
        service.approve(preview.record_id, "wrong-token")
    with pytest.raises(EmailError, match="no longer exists"):
        service.approve(999999, preview.approval_token)
    approved = service.approve(preview.record_id, preview.approval_token)
    assert approved["status"] == "approved" and approved["approved_at"]
    # Idempotent for the same token; a different token is refused while approved.
    assert service.approve(preview.record_id, preview.approval_token)["status"] == "approved"
    with pytest.raises(EmailError, match="different send"):
        service.approve(preview.record_id, "another-token")


def test_approval_is_refused_after_recipient_changes(app_service, populated_report):
    _configure(app_service)
    service, _ = _make_service(app_service)
    preview = service.prepare_preview(DAY)
    settings = app_service.current_settings()
    settings.email.recipient = "someone-else@example.com"
    app_service.save_settings(settings)
    with pytest.raises(EmailApprovalRequiredError, match="changed"):
        service.approve(preview.record_id, preview.approval_token)
    assert app_service.db.get_email_by_id(preview.record_id)["status"] == "pending_approval"


# --------------------------------------------------------------------------- sending
def test_send_approved_requires_approval_and_correct_token(app_service, populated_report):
    _configure(app_service)
    service, factory = _make_service(app_service)
    preview = service.prepare_preview(DAY)
    with pytest.raises(EmailApprovalRequiredError, match="not been approved"):
        service.send_approved(preview.record_id, preview.approval_token)
    service.approve(preview.record_id, preview.approval_token)
    with pytest.raises(EmailApprovalRequiredError, match="token"):
        service.send_approved(preview.record_id, "wrong")
    with pytest.raises(EmailError, match="no longer exists"):
        service.send_approved(424242, preview.approval_token)
    assert factory.connections == []


def test_send_approved_delivers_text_html_and_report_attachment_only(app_service, populated_report):
    _configure(app_service)
    service, factory = _make_service(app_service)
    preview = service.prepare_preview(DAY)
    service.approve(preview.record_id, preview.approval_token)
    result = service.send_approved(preview.record_id, preview.approval_token)
    assert result["ok"] is True and result["status"] == "sent" and result["attempts"] == 1
    assert result["message_id"].startswith("<") and result["message_id"].endswith(">")
    assert result["recipient"] == "me@example.com" and result["sent_at"]

    conn = factory.connections[0]
    assert conn.args == ("smtp.example.com", 587, "starttls", 10, "app-password", "bot@example.com")
    assert conn.calls == ["ehlo", "starttls", "ehlo", ("login", "bot@example.com", "app-password"), "send_message", "quit"]
    message: EmailMessage = conn.sent[0]
    assert message["To"] == "me@example.com" and message["From"] == "bot@example.com"
    assert message["Subject"] == preview.subject
    assert message["X-DeskBuddy-Report-Date"] == DAY
    assert message["Message-ID"] == result["message_id"]
    assert message.get_body(preferencelist=("plain",)).get_content().startswith("DeskBuddy daily activity report")
    html_part = message.get_body(preferencelist=("html",))
    assert html_part is not None and "Daily Activity Report" in html_part.get_content()

    attachments = list(message.iter_attachments())
    assert len(attachments) == 1  # only the generated HTML report, never screenshots
    attachment = attachments[0]
    assert attachment.get_content_type() == "text/html"
    assert attachment.get_filename() == f"DeskBuddy-Report-{DAY}.html"
    report_html = (app_service.paths.reports_dir / "2026" / "12" / f"{DAY}.html").read_text(encoding="utf-8")
    assert attachment.get_content().strip() == report_html.strip()
    assert not any(part.get_content_maintype() == "image" for part in message.walk())

    record = app_service.db.get_email_by_id(preview.record_id)
    assert record["status"] == "sent"
    assert record["message_id"] == result["message_id"]
    assert record["sent_at"] == result["sent_at"]
    assert record["attempts"] == 1
    assert app_service.db.has_sent_email(DAY, "me@example.com") is True
    history = service.delivery_history()
    assert history[0]["status"] == "sent" and history[0]["report_date"] == DAY


def test_send_approved_without_attachment_when_disabled(app_service, populated_report):
    settings = _configure(app_service)
    settings.report.attach_html_to_email = False
    app_service.save_settings(settings)
    service, factory = _make_service(app_service)
    preview = service.prepare_preview(DAY)
    assert preview.attach_html is False
    service.approve(preview.record_id, preview.approval_token)
    result = service.send_approved(preview.record_id, preview.approval_token)
    assert result["status"] == "sent"
    message = factory.connections[0].sent[0]
    assert list(message.iter_attachments()) == []
    assert message.get_body(preferencelist=("html",)) is not None


def test_duplicate_send_is_prevented_in_service_and_database(app_service, populated_report):
    _configure(app_service)
    service, factory = _make_service(app_service)
    preview = service.prepare_preview(DAY)
    service.approve_and_send(preview.record_id, preview.approval_token)
    assert len(factory.connections) == 1
    with pytest.raises(DuplicateEmailError, match="already sent"):
        service.send_approved(preview.record_id, preview.approval_token)
    with pytest.raises(DuplicateEmailError, match="already sent"):
        service.approve(preview.record_id, preview.approval_token)
    with pytest.raises(DuplicateEmailError):
        service.prepare_preview(DAY)  # cannot even prepare another send for the same report+recipient
    with pytest.raises(DuplicateEmailError):
        service.approve_and_send(preview.record_id, preview.approval_token)
    assert len(factory.connections) == 1  # only one message ever reached SMTP

    # A different recipient is allowed independently.
    settings = app_service.current_settings()
    settings.email.recipient = "other@example.com"
    app_service.save_settings(settings)
    service.store_password("app-password")
    second = service.prepare_preview(DAY)
    assert second.recipient == "other@example.com" and second.record_id != preview.record_id
    assert service.approve_and_send(second.record_id, second.approval_token)["status"] == "sent"
    assert len(factory.connections) == 2


def test_report_change_after_approval_invalidates_send(app_service, populated_report):
    _configure(app_service)
    service, factory = _make_service(app_service)
    preview = service.prepare_preview(DAY)
    service.approve(preview.record_id, preview.approval_token)
    # The report file is rewritten with different content after approval.
    report_file = app_service.paths.reports_dir / "2026" / "12" / f"{DAY}.html"
    report_file.write_text(report_file.read_text(encoding="utf-8") + "\n<!-- changed -->\n", encoding="utf-8")
    with pytest.raises(EmailApprovalRequiredError, match="changed after approval"):
        service.send_approved(preview.record_id, preview.approval_token)
    assert factory.connections == []
    assert app_service.db.get_email_by_id(preview.record_id)["status"] == "approved"


def test_send_retries_transient_failures_then_succeeds(app_service, populated_report):
    _configure(app_service)
    plans = [
        {"send_errors": [smtplib.SMTPServerDisconnected("connection dropped")]},
        {},  # second connection succeeds
    ]
    service, factory = _make_service(app_service, plans=plans)
    preview = service.prepare_preview(DAY)
    service.approve(preview.record_id, preview.approval_token)
    result = service.send_approved(preview.record_id, preview.approval_token, retry_delay_seconds=0)
    assert result["ok"] is True and result["status"] == "sent" and result["attempts"] == 2
    assert len(factory.connections) == 2
    assert len(factory.connections[0].sent) == 0 and len(factory.connections[1].sent) == 1
    record = app_service.db.get_email_by_id(preview.record_id)
    assert record["status"] == "sent" and record["attempts"] == 2 and record["last_error"] == ""


def test_send_marks_failed_after_bounded_retries_and_can_be_retried(app_service, populated_report):
    _configure(app_service)
    # Each delivery attempt opens a fresh SMTP connection, so script three failing
    # connections followed by one healthy connection.
    plans = [{"send_errors": [smtplib.SMTPServerDisconnected("server down")]} for _ in range(3)] + [{}]
    service, factory = _make_service(app_service, plans=plans)
    preview = service.prepare_preview(DAY)
    service.approve(preview.record_id, preview.approval_token)
    with pytest.raises(EmailDeliveryError, match="after 3 attempt"):
        service.send_approved(preview.record_id, preview.approval_token, max_attempts=3, retry_delay_seconds=0)
    record = app_service.db.get_email_by_id(preview.record_id)
    assert record["status"] == "failed" and record["attempts"] == 3
    assert "server down" in record["last_error"]
    assert len(factory.connections) == 3
    errors = app_service.db.list_errors()
    assert errors and errors[0]["component"] == "email" and "delivery failed" in errors[0]["message"]
    assert app_service.db.has_sent_email(DAY, "me@example.com") is False

    # Retrying a failed record still requires the same approval token...
    with pytest.raises(EmailApprovalRequiredError):
        service.send_approved(preview.record_id, "wrong-token")
    # ...and succeeds on a later attempt with a healthy server.
    retry = service.send_approved(preview.record_id, preview.approval_token, retry_delay_seconds=0)
    assert retry["ok"] is True and retry["status"] == "sent" and retry["attempts"] == 4
    assert len(factory.connections) == 4 and len(factory.connections[-1].sent) == 1
    assert app_service.db.get_email_by_id(preview.record_id)["status"] == "sent"


def test_approve_and_send_is_single_explicit_step(app_service, populated_report):
    _configure(app_service)
    service, factory = _make_service(app_service)
    preview = service.prepare_preview(DAY)
    with pytest.raises(EmailApprovalRequiredError):
        service.approve_and_send(preview.record_id, "bad-token")
    assert factory.connections == []
    result = service.approve_and_send(preview.record_id, preview.approval_token)
    assert result["ok"] is True and result["status"] == "sent"
    assert app_service.db.get_email_by_id(preview.record_id)["status"] == "sent"


# --------------------------------------------------------------------------- automatic delivery
def _approve_auto_send(app, recipient: str = "me@example.com"):
    settings = app.current_settings()
    settings.email.auto_send_enabled = True
    settings.email.auto_send_approved_at = "2026-12-25T08:00:00"
    settings.email.auto_send_recipient = recipient
    app.save_settings(settings)
    return app.current_settings()


def test_auto_send_eligibility_rules(app_service, populated_report):
    service, _ = _make_service(app_service)
    ok, reason = service.auto_send_eligible()
    assert ok is False and "disabled" in reason
    settings = _configure(app_service)
    ok, reason = service.auto_send_eligible(settings)
    assert ok is False and "not been approved" in reason
    # Enabling the flag alone (no approval timestamp) is never enough.
    settings.email.auto_send_enabled = True
    ok, reason = service.auto_send_eligible(settings)
    assert ok is False and "not been approved" in reason
    # A timestamp without the enabled flag is never enough either.
    settings.email.auto_send_enabled = False
    settings.email.auto_send_approved_at = "2026-12-25T08:00:00"
    ok, reason = service.auto_send_eligible(settings)
    assert ok is False and "not been approved" in reason
    # Explicit approval needs enabled + timestamp; the recipient is bound at approval time.
    settings.email.auto_send_enabled = True
    assert settings.email.auto_send_recipient == "me@example.com"
    assert service.auto_send_eligible(settings) == (True, "Approved for automatic delivery.")
    # Defence in depth: an approval bound to a different recipient is rejected even if
    # it somehow bypassed the model validator.
    tampered = app_service.current_settings().model_copy(deep=True)
    tampered.email.__dict__["auto_send_recipient"] = "someone-else@example.com"
    ok, reason = service.auto_send_eligible(tampered)
    assert ok is False and "does not match" in reason
    settings.email.smtp_host = ""
    ok, reason = service.auto_send_eligible(settings)
    assert ok is False and "incomplete" in reason


def test_maybe_auto_send_does_nothing_without_approval(app_service, populated_report):
    _configure(app_service)
    service, factory = _make_service(app_service)
    result = service.maybe_auto_send(DAY)
    assert result["ok"] is False and result["status"] == "not_eligible"
    assert factory.connections == []
    assert app_service.db.has_sent_email(DAY, "me@example.com") is False
    assert app_service.db.list_email_reports() == []


def test_maybe_auto_send_sends_once_when_explicitly_approved(app_service, populated_report):
    _configure(app_service)
    _approve_auto_send(app_service)
    service, factory = _make_service(app_service)
    result = service.maybe_auto_send(DAY)
    assert result["ok"] is True and result["status"] == "sent" and result.get("auto") is True
    assert len(factory.connections) == 1
    record = app_service.db.get_email_report(DAY, "me@example.com")
    assert record["status"] == "sent" and record["approved_at"] and record["sent_at"]
    # Running the automatic path again never sends a duplicate.
    again = service.maybe_auto_send(DAY)
    assert again["ok"] is True and again["status"] == "skipped_duplicate"
    assert len(factory.connections) == 1
    # Changing the recipient revokes the stored approval and blocks auto-send.
    settings = app_service.current_settings()
    settings.email.recipient = "new@example.com"
    app_service.save_settings(settings)
    assert settings.email.auto_send_enabled is False and settings.email.auto_send_approved_at == ""
    blocked = service.maybe_auto_send(DAY, app_service.current_settings())
    assert blocked["status"] == "not_eligible"
    assert len(factory.connections) == 1


def test_maybe_auto_send_reports_delivery_failure_without_raising(app_service, populated_report):
    _configure(app_service)
    _approve_auto_send(app_service)
    plans = [{"send_errors": [smtplib.SMTPServerDisconnected("offline")]} for _ in range(3)]
    service, factory = _make_service(app_service, plans=plans)
    result = service.maybe_auto_send(DAY)
    assert result["ok"] is False and result["status"] == "failed"
    assert "Could not send" in result["reason"]
    assert app_service.db.get_email_report(DAY, "me@example.com")["status"] == "failed"
    assert app_service.db.has_sent_email(DAY, "me@example.com") is False


def test_auto_send_skips_when_ineligible_because_email_disabled(app_service, populated_report):
    settings = _configure(app_service)
    _approve_auto_send(app_service)
    settings = app_service.current_settings()
    settings.email.enabled = False
    app_service.save_settings(settings)
    service, factory = _make_service(app_service)
    result = service.maybe_auto_send(DAY)
    assert result["status"] == "not_eligible" and "disabled" in result["reason"]
    assert factory.connections == []
