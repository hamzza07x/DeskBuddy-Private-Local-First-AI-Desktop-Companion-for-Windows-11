"""Rotating logs with conservative redaction.

Logs never contain screenshots, OCR output, task descriptions, passwords or
tokens. The redaction filter is a second line of defence for accidental leaks.
"""

from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path

_SECRET_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?i)(password|passwd|pwd|secret|token|api[_-]?key)\s*[=:]\s*\S+"), r"\1=[REDACTED]"),
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]+"), "Bearer [REDACTED]"),
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "[EMAIL]"),
    (re.compile(r"(?i)(smtp[_-]?pass(?:word)?\s*[=:]\s*)\S+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(authorization\s*[=:]\s*)\S+"), r"\1[REDACTED]"),
]
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def redact_text(text: str) -> str:
    result = str(text)
    for pattern, replacement in _SECRET_PATTERNS:
        result = pattern.sub(replacement, result)
    return result


def redact_email(value: str) -> str:
    """Mask an email address for logs and UI status while keeping it recognizable."""
    if "@" not in value:
        return value
    local, domain = value.split("@", 1)
    masked = (local[:1] + "***") if local else "***"
    return f"{masked}@{domain}"


class RedactionFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
            record.msg = redact_text(message)
            record.args = ()
        except Exception:
            record.msg = "[unprintable log record]"
            record.args = ()
        return True


def setup_logging(logs_dir: Path, level: int = logging.INFO) -> logging.Logger:
    """Configure rotating app + error logs. Safe to call more than once.

    Both the ``deskbuddy`` logger and the ``app`` package logger tree receive the
    rotating handlers so module loggers (``app.capture...``) reach disk.
    """
    logs_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger("deskbuddy")
    root.setLevel(level)
    root.propagate = False
    if getattr(root, "_deskbuddy_configured", False):
        return root

    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    redactor = RedactionFilter()

    app_handler = RotatingFileHandler(
        logs_dir / "deskbuddy.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8"
    )
    app_handler.setLevel(logging.DEBUG)
    app_handler.setFormatter(formatter)
    app_handler.addFilter(redactor)

    error_handler = RotatingFileHandler(
        logs_dir / "errors.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )
    error_handler.setLevel(logging.ERROR)
    error_handler.setFormatter(formatter)
    error_handler.addFilter(redactor)

    for logger_name in ("deskbuddy", "app"):
        target = logging.getLogger(logger_name)
        target.setLevel(min(target.level, level) if target.level != logging.NOTSET else level)
        target.propagate = False
        target.addHandler(app_handler)
        target.addHandler(error_handler)
        target._deskbuddy_configured = True  # type: ignore[attr-defined]
    return root


def attach_console_logging(level: int = logging.INFO) -> None:
    logger = logging.getLogger("deskbuddy")
    if any(isinstance(h, logging.StreamHandler) and not isinstance(h, RotatingFileHandler) for h in logger.handlers):
        return
    handler = logging.StreamHandler()
    handler.setLevel(level)
    handler.setFormatter(logging.Formatter("%(asctime)s | %(levelname)-7s | %(name)s | %(message)s", "%H:%M:%S"))
    handler.addFilter(RedactionFilter())
    for logger_name in ("deskbuddy", "app"):
        logging.getLogger(logger_name).addHandler(handler)
