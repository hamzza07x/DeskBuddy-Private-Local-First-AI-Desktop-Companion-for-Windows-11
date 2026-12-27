"""Validated, persistent application settings.

Secrets (SMTP passwords) are deliberately **not** part of this model: they live
in Windows Credential Manager through :mod:`app.core.credentials`.
"""

from __future__ import annotations

import json
import os
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.utils.time_utils import now_local, parse_hhmm, to_iso

MODEL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,79}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
HHMM_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}

DEFAULT_EXCLUDED_APPS: list[str] = [
    # Password managers and authenticators
    "*keepass*", "*1password*", "*bitwarden*", "*lastpass*", "*dashlane*",
    "*nordpass*", "*enpass*", "*roboform*", "*keeper*", "*proton pass*",
    # Banking, payments and wallets
    "*bank*", "*hsbc*", "*barclays*", "*chase*", "*wells fargo*", "*citibank*",
    "*santander*", "*natwest*", "*monzo*", "*revolut*", "*paypal*", "*venmo*",
    "*wise*", "*coinbase*", "*binance*",
    # Private messaging
    "signal.exe", "signal", "whatsapp.exe", "whatsapp", "telegram.exe", "telegram",
    # Desktop email clients
    "outlook.exe", "olk.exe", "thunderbird.exe", "ms-outlook*",
    # Windows security surfaces
    "credentialui.exe", "logonui.exe", "consent.exe", "lockapp.exe",
]

DEFAULT_EXCLUDED_TITLE_PATTERNS: list[str] = [
    "*password*", "*sign in*", "*log in*", "*login*", "*online banking*",
    "*bank account*", "*incognito*", "*inprivate*", "*private browsing*",
    "*gmail*", "*outlook*", "*proton mail*", "*authenticator*", "*2fa*",
    "*two-factor*", "*one-time*", "*verification code*", "*recovery code*",
    "*credit card*", "*checkout*", "*payment details*", "*private message*",
]


class _Section(BaseModel):
    model_config = ConfigDict(extra="ignore", validate_assignment=True)


class CaptureSettings(_Section):
    interval_seconds: int = Field(default=60, ge=15, le=3600)
    max_dimension: int = Field(default=1280, ge=640, le=3840)
    image_format: Literal["jpeg", "webp"] = "jpeg"
    jpeg_quality: int = Field(default=80, ge=40, le=95)
    retention_days: int = Field(default=3, ge=1, le=365)
    delete_after_analysis: bool = False
    dedupe_enabled: bool = True
    dedupe_hamming_threshold: int = Field(default=4, ge=0, le=20)
    dedupe_window_minutes: int = Field(default=15, ge=1, le=1440)
    capture_scope: Literal["active_monitor", "all_monitors"] = "active_monitor"
    min_free_disk_mb: int = Field(default=500, ge=100, le=100_000)


class ScheduleSettings(_Section):
    enabled: bool = False
    days: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4, 5, 6])
    start_time: str = "09:00"
    end_time: str = "22:00"

    @field_validator("days")
    @classmethod
    def _valid_days(cls, value: list[int]) -> list[int]:
        cleaned = sorted(set(int(day) for day in value))
        if any(day < 0 or day > 6 for day in cleaned):
            raise ValueError("Schedule days must be weekday numbers 0 (Monday) to 6 (Sunday)")
        return cleaned

    @field_validator("start_time", "end_time")
    @classmethod
    def _valid_time(cls, value: str) -> str:
        value = value.strip()
        if not HHMM_RE.match(value):
            raise ValueError("Time must use 24-hour HH:MM format")
        parse_hhmm(value)
        return value


class AISettings(_Section):
    enabled: bool = True
    ollama_base_url: str = "http://127.0.0.1:11434"
    model: str = "qwen3-vl:2b-instruct"
    lightweight_model: str = "qwen3-vl:2b-instruct"
    upgrade_model: str = "qwen3-vl:4b-instruct"
    device: Literal["cpu", "auto", "gpu"] = "cpu"
    cpu_threads: int = Field(default=8, ge=1, le=64)
    max_concurrent: Literal[1] = 1
    max_queue_size: int = Field(default=20, ge=1, le=200)
    max_pending_backlog: int = Field(default=60, ge=5, le=1000)
    inference_min_interval_seconds: int = Field(default=60, ge=0, le=3600)
    low_resource_mode: bool = False
    low_resource_max_dimension: int = Field(default=960, ge=480, le=1920)
    low_resource_interval_seconds: int = Field(default=120, ge=30, le=3600)
    low_resource_cpu_threads: int = Field(default=6, ge=1, le=64)
    num_ctx: int = Field(default=4096, ge=2048, le=16384)
    # 768 tokens lets the optional 4B Instruct model finish its JSON without truncation
    # (measured on CPU); 2B finishes earlier and stops at EOS.
    num_predict: int = Field(default=768, ge=180, le=1200)
    # CPU inference with 4B can take several minutes; 900 s avoids spurious timeouts.
    request_timeout_seconds: int = Field(default=900, ge=30, le=3600)
    keep_alive: str = Field(default="15m", max_length=16)
    min_free_ram_mb: int = Field(default=1600, ge=512, le=32768)
    pause_on_high_load: bool = True
    high_load_cpu_percent: int = Field(default=85, ge=40, le=100)
    retry_max: int = Field(default=2, ge=0, le=5)
    auto_start_ollama: bool = True

    @field_validator("ollama_base_url")
    @classmethod
    def _loopback_only(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("Ollama URL must look like http://127.0.0.1:11434")
        if parsed.hostname.lower() not in LOOPBACK_HOSTS:
            raise ValueError(
                "For privacy, DeskBuddy only allows a local loopback Ollama server "
                "(127.0.0.1, localhost or ::1). Screenshots must never leave this PC."
            )
        return value

    @field_validator("model", "lightweight_model", "upgrade_model")
    @classmethod
    def _valid_model_name(cls, value: str) -> str:
        value = value.strip()
        if not MODEL_NAME_RE.match(value) or ".." in value or "//" in value:
            raise ValueError("Model must be a valid local Ollama model tag (e.g. qwen3-vl:2b-instruct)")
        return value

    @field_validator("keep_alive")
    @classmethod
    def _valid_keep_alive(cls, value: str) -> str:
        value = value.strip()
        if not re.match(r"^(-1|\d+[smh]?)$", value):
            raise ValueError("Keep-alive must look like 15m, 1h, or a number of seconds")
        return value

    def effective_model(self, low_resource_mode: bool | None = None) -> str:
        low = self.low_resource_mode if low_resource_mode is None else low_resource_mode
        return self.lightweight_model if low else self.model

    def effective_threads(self, low_resource_mode: bool | None = None) -> int:
        low = self.low_resource_mode if low_resource_mode is None else low_resource_mode
        return self.low_resource_cpu_threads if low else self.cpu_threads


class MascotSettings(_Section):
    size_px: int = Field(default=150, ge=96, le=260)
    opacity: float = Field(default=1.0, ge=0.45, le=1.0)
    x: int | None = None
    y: int | None = None
    animations: bool = True


class PrivacySettings(_Section):
    excluded_apps: list[str] = Field(default_factory=lambda: list(DEFAULT_EXCLUDED_APPS))
    excluded_title_patterns: list[str] = Field(
        default_factory=lambda: list(DEFAULT_EXCLUDED_TITLE_PATTERNS)
    )

    @field_validator("excluded_apps", "excluded_title_patterns")
    @classmethod
    def _clean_rules(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        seen: set[str] = set()
        for item in value:
            rule = str(item).strip()
            if rule and rule.lower() not in seen:
                seen.add(rule.lower())
                cleaned.append(rule[:200])
        return cleaned


class GoalsSettings(_Section):
    goals: list[str] = Field(default_factory=list)
    focus_topics: list[str] = Field(default_factory=list)

    @field_validator("goals", "focus_topics")
    @classmethod
    def _clean_items(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        for item in value:
            text = " ".join(str(item).split())[:240]
            if text and text not in cleaned:
                cleaned.append(text)
        return cleaned[:12]


class ReportSettings(_Section):
    daily_report_time: str = "22:00"
    auto_generate: bool = True
    attach_html_to_email: bool = True

    @field_validator("daily_report_time")
    @classmethod
    def _valid_report_time(cls, value: str) -> str:
        value = value.strip()
        if not HHMM_RE.match(value):
            raise ValueError("Daily report time must use 24-hour HH:MM format")
        return value


class EmailSettings(_Section):
    enabled: bool = False
    smtp_host: str = ""
    smtp_port: int = Field(default=587, ge=1, le=65535)
    security: Literal["starttls", "ssl"] = "starttls"
    username: str = ""
    sender: str = ""
    recipient: str = ""
    auto_send_enabled: bool = False
    auto_send_approved_at: str = ""
    auto_send_recipient: str = ""
    last_test_status: str = ""
    smtp_timeout_seconds: int = Field(default=30, ge=5, le=120)

    @field_validator("sender", "recipient")
    @classmethod
    def _valid_email(cls, value: str) -> str:
        value = value.strip()
        if value and not EMAIL_RE.match(value):
            raise ValueError("Enter a valid email address")
        return value

    @field_validator("smtp_host")
    @classmethod
    def _valid_host(cls, value: str) -> str:
        value = value.strip()
        if value and (" " in value or "://" in value or "/" in value):
            raise ValueError("SMTP host should be a hostname such as smtp.gmail.com")
        return value

    @model_validator(mode="before")
    @classmethod
    def _consistent_approval(cls, data: object) -> object:
        # Normalise before field assignment. A ``mode="after"`` validator that
        # mutates ``self`` would recurse forever under validate_assignment=True.
        if not isinstance(data, dict):
            return data
        values = dict(data)
        recipient = str(values.get("recipient") or "").strip()
        approved_recipient = str(values.get("auto_send_recipient") or "").strip()
        # Changing the recipient always revokes previous automatic-send approval.
        if approved_recipient and approved_recipient != recipient:
            values["auto_send_enabled"] = False
            values["auto_send_recipient"] = ""
            values["auto_send_approved_at"] = ""
        enabled = bool(values.get("auto_send_enabled", False))
        approved_at = str(values.get("auto_send_approved_at") or "").strip()
        if not enabled or not approved_at or not recipient:
            # Automatic sending requires an explicit approval record for this recipient.
            values["auto_send_enabled"] = False
            values["auto_send_approved_at"] = ""
        else:
            values["auto_send_recipient"] = approved_recipient or recipient
        return values


class AppSettings(_Section):
    schema_version: int = 1
    onboarding_complete: bool = False
    monitoring_enabled: bool = False
    startup_enabled: bool = False
    created_at: str = Field(default_factory=lambda: to_iso(now_local()))
    last_auto_report_date: str = ""
    capture: CaptureSettings = Field(default_factory=CaptureSettings)
    schedule: ScheduleSettings = Field(default_factory=ScheduleSettings)
    ai: AISettings = Field(default_factory=AISettings)
    privacy: PrivacySettings = Field(default_factory=PrivacySettings)
    goals: GoalsSettings = Field(default_factory=GoalsSettings)
    report: ReportSettings = Field(default_factory=ReportSettings)
    email: EmailSettings = Field(default_factory=EmailSettings)
    mascot: MascotSettings = Field(default_factory=MascotSettings)

    def effective_capture_interval(self) -> int:
        return self.capture.interval_seconds

    def effective_inference_interval(self) -> int:
        if self.ai.low_resource_mode:
            return max(self.ai.inference_min_interval_seconds, self.ai.low_resource_interval_seconds)
        return self.ai.inference_min_interval_seconds


class ConfigManager:
    """Loads/saves settings atomically and recovers from corrupted files."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> AppSettings:
        if not self.path.exists():
            return AppSettings()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("Configuration root must be an object")
            return AppSettings.model_validate(raw)
        except Exception:
            timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            backup = self.path.with_name(f"{self.path.name}.corrupt-{timestamp}")
            try:
                shutil.copy2(self.path, backup)
            except OSError:
                pass
            return AppSettings()

    def save(self, settings: AppSettings) -> AppSettings:
        if not isinstance(settings, AppSettings):
            settings = AppSettings.model_validate(settings)
        # Re-validate through the public model to catch any mutation bugs.
        validated = AppSettings.model_validate(settings.model_dump(mode="json"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        payload = json.dumps(validated.model_dump(mode="json"), indent=2, ensure_ascii=False)
        with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, self.path)
        return validated
