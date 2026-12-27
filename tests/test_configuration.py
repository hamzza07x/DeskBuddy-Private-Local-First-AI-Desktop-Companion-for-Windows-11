"""Settings model, validation and persistence tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.configuration import (
    AISettings,
    AppSettings,
    ConfigManager,
    EmailSettings,
    MascotSettings,
    PrivacySettings,
    ScheduleSettings,
)


def test_defaults_match_target_hardware_profile():
    settings = AppSettings()
    assert settings.onboarding_complete is False
    assert settings.monitoring_enabled is False
    assert settings.capture.interval_seconds == 60
    assert settings.capture.max_dimension == 1280
    assert settings.capture.image_format == "jpeg"
    assert settings.capture.retention_days == 3
    assert settings.ai.model == "qwen3-vl:2b-instruct"
    assert settings.ai.lightweight_model == "qwen3-vl:2b-instruct"
    assert settings.ai.upgrade_model == "qwen3-vl:4b-instruct"
    assert settings.ai.device == "cpu"
    assert settings.ai.max_concurrent == 1
    assert settings.ai.ollama_base_url == "http://127.0.0.1:11434"
    assert settings.ai.cpu_threads == 8
    assert settings.ai.num_ctx == 4096
    assert settings.ai.num_predict == 768
    assert settings.ai.request_timeout_seconds == 900
    assert settings.ai.keep_alive == "15m"
    assert settings.ai.low_resource_mode is False
    assert settings.email.enabled is False
    assert settings.email.auto_send_enabled is False
    assert settings.report.auto_generate is True
    assert settings.mascot.size_px == 150
    assert settings.mascot.opacity == 1.0


def test_loopback_only_ai_url():
    for url in ("http://127.0.0.1:11434", "http://localhost:11434/", "http://[::1]:11434"):
        ai = AISettings(ollama_base_url=url)
        assert ai.ollama_base_url.startswith("http")
    for url in (
        "http://192.168.1.20:11434",
        "https://ollama.example.com",
        "http://0.0.0.0:11434",
        "ftp://127.0.0.1:11434",
        "not a url",
    ):
        with pytest.raises(ValidationError):
            AISettings(ollama_base_url=url)


def test_model_name_validation():
    assert AISettings(model="qwen3-vl:4b-instruct").model == "qwen3-vl:4b-instruct"
    for bad in ("", "bad model", "../evil", "a//b", "x" * 90, "-leading"):
        with pytest.raises(ValidationError):
            AISettings(model=bad)


def test_effective_model_and_threads_follow_low_resource_mode():
    ai = AISettings(low_resource_mode=False)
    assert ai.effective_model() == "qwen3-vl:2b-instruct"
    assert ai.effective_threads() == 8
    ai.low_resource_mode = True
    assert ai.effective_model() == "qwen3-vl:2b-instruct"
    assert ai.effective_threads() == 6
    ai.lightweight_model = "qwen3-vl:4b-instruct"
    assert ai.effective_model() == "qwen3-vl:4b-instruct"
    assert ai.effective_model(low_resource_mode=False) == "qwen3-vl:2b-instruct"


def test_capture_bounds_are_enforced():
    settings = AppSettings()
    with pytest.raises(ValidationError):
        settings.capture.interval_seconds = 5  # below 15s floor
    with pytest.raises(ValidationError):
        settings.capture.retention_days = 0
    with pytest.raises(ValidationError):
        settings.capture.jpeg_quality = 99
    with pytest.raises(ValidationError):
        settings.ai.max_concurrent = 2  # single-flight inference only
    with pytest.raises(ValidationError):
        settings.mascot.opacity = 0.1


def test_schedule_validation():
    schedule = ScheduleSettings(days=[5, 1, 1, 3], start_time="08:30", end_time="17:45")
    assert schedule.days == [1, 3, 5]
    with pytest.raises(ValidationError):
        ScheduleSettings(days=[7])
    with pytest.raises(ValidationError):
        ScheduleSettings(start_time="25:00")
    with pytest.raises(ValidationError):
        ScheduleSettings(end_time="9:00")


def test_privacy_rules_are_cleaned_and_defaults_cover_sensitive_apps():
    privacy = PrivacySettings()
    joined = " ".join(privacy.excluded_apps).lower()
    for expected in ("keepass", "1password", "bitwarden", "bank", "paypal", "signal", "whatsapp", "outlook", "telegram"):
        assert expected in joined
    titles = " ".join(privacy.excluded_title_patterns).lower()
    for expected in ("password", "sign in", "incognito", "inprivate", "bank", "gmail", "2fa", "verification code"):
        assert expected in titles
    cleaned = PrivacySettings(excluded_apps=["  Foo.exe ", "foo.exe", "", "bar*"])
    assert cleaned.excluded_apps == ["Foo.exe", "bar*"]


def test_email_auto_send_requires_explicit_approval_record():
    # Enabling without an approval timestamp is silently refused (never auto-sends).
    email = EmailSettings(recipient="me@example.com", auto_send_enabled=True)
    assert email.auto_send_enabled is False
    assert email.auto_send_approved_at == ""

    approved = EmailSettings(
        recipient="me@example.com",
        auto_send_enabled=True,
        auto_send_approved_at="2026-12-25T10:00:00",
        auto_send_recipient="me@example.com",
    )
    assert approved.auto_send_enabled is True
    assert approved.auto_send_recipient == "me@example.com"


def test_changing_recipient_revokes_auto_send_approval():
    email = EmailSettings(
        recipient="me@example.com",
        auto_send_enabled=True,
        auto_send_approved_at="2026-12-25T10:00:00",
        auto_send_recipient="me@example.com",
    )
    email.recipient = "other@example.com"
    assert email.auto_send_enabled is False
    assert email.auto_send_approved_at == ""
    assert email.auto_send_recipient == ""


def test_email_validation_rejects_bad_addresses_and_hosts():
    with pytest.raises(ValidationError):
        EmailSettings(recipient="not-an-email")
    with pytest.raises(ValidationError):
        EmailSettings(sender="also bad")
    with pytest.raises(ValidationError):
        EmailSettings(smtp_host="smtp://smtp.example.com")
    with pytest.raises(ValidationError):
        EmailSettings(smtp_port=0)


def test_config_manager_round_trip_and_atomic_save(tmp_path: Path):
    manager = ConfigManager(tmp_path / "config.json")
    assert manager.load().onboarding_complete is False
    settings = AppSettings()
    settings.onboarding_complete = True
    settings.capture.interval_seconds = 90
    settings.ai.low_resource_mode = True
    settings.goals.goals = ["Finish thesis chapter 2", "Exercise 3x per week"]
    saved = manager.save(settings)
    assert saved.capture.interval_seconds == 90
    assert not (tmp_path / "config.json.tmp").exists()
    loaded = manager.load()
    assert loaded.onboarding_complete is True
    assert loaded.capture.interval_seconds == 90
    assert loaded.ai.low_resource_mode is True
    assert loaded.goals.goals == ["Finish thesis chapter 2", "Exercise 3x per week"]
    raw = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    # Secrets never belong in the config file: no password/token fields anywhere.
    assert "smtp_password" not in json.dumps(raw).lower()
    assert "password" not in raw["email"]
    assert set(raw["email"]) == set(AppSettings().email.model_dump().keys())


def test_config_manager_recovers_from_corrupt_file(tmp_path: Path):
    config_path = tmp_path / "config.json"
    config_path.write_text("{ this is not json", encoding="utf-8")
    manager = ConfigManager(config_path)
    settings = manager.load()
    assert isinstance(settings, AppSettings)
    assert settings.onboarding_complete is False
    backups = list(tmp_path.glob("config.json.corrupt-*"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == "{ this is not json"


def test_config_manager_rejects_invalid_values_and_falls_back(tmp_path: Path):
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps({"ai": {"ollama_base_url": "http://evil.example:11434"}}), encoding="utf-8")
    manager = ConfigManager(config_path)
    settings = manager.load()
    assert settings.ai.ollama_base_url == "http://127.0.0.1:11434"
    assert list(tmp_path.glob("config.json.corrupt-*"))


def test_mascot_settings_bounds():
    mascot = MascotSettings(size_px=96, opacity=0.45)
    assert mascot.size_px == 96
    with pytest.raises(ValidationError):
        MascotSettings(size_px=300)
