"""Secure credential storage backed by Windows Credential Manager (keyring)."""

from __future__ import annotations

import logging
from typing import Protocol

import keyring
from keyring.errors import KeyringError

logger = logging.getLogger(__name__)

SERVICE_NAME = "DeskBuddy"


class CredentialStore(Protocol):
    def set_password(self, account: str, password: str) -> None: ...
    def get_password(self, account: str) -> str | None: ...
    def delete_password(self, account: str) -> None: ...


class KeyringCredentialStore:
    """Production store using the OS keychain (Windows Credential Manager)."""

    def __init__(self, service: str = SERVICE_NAME):
        self.service = service

    def set_password(self, account: str, password: str) -> None:
        keyring.set_password(self.service, account, password)

    def get_password(self, account: str) -> str | None:
        try:
            return keyring.get_password(self.service, account)
        except KeyringError:
            logger.exception("Could not read credential for account %s", account)
            return None

    def delete_password(self, account: str) -> None:
        try:
            keyring.delete_password(self.service, account)
        except Exception:
            # Deleting a missing credential is not an error for callers.
            logger.debug("Credential deletion skipped", exc_info=True)


class MemoryCredentialStore:
    """In-memory store used by tests and as a safe fallback if keyring is unavailable."""

    def __init__(self) -> None:
        self._data: dict[str, str] = {}

    def set_password(self, account: str, password: str) -> None:
        self._data[account] = password

    def get_password(self, account: str) -> str | None:
        return self._data.get(account)

    def delete_password(self, account: str) -> None:
        self._data.pop(account, None)


def smtp_account_key(username: str, sender: str) -> str:
    """Stable, non-secret key for the SMTP password credential."""
    return f"smtp:{(username or sender).strip().lower()}"


def create_credential_store() -> CredentialStore:
    try:
        backend = keyring.get_keyring()
        # Fail early if keyring fell back to a non-persistent fail backend.
        if backend.__class__.__name__.lower().startswith("fail"):
            logger.warning("OS keyring backend unavailable; using in-memory credentials")
            return MemoryCredentialStore()
        return KeyringCredentialStore()
    except Exception:
        logger.exception("OS keyring unavailable; using in-memory credentials")
        return MemoryCredentialStore()
