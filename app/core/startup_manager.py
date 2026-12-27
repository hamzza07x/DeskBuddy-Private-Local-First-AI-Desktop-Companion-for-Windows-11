"""Per-user Windows startup integration (HKCU Run key, no admin rights)."""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

from app.core.paths import resource_root

logger = logging.getLogger(__name__)

RUN_SUBKEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
DEFAULT_VALUE_NAME = "DeskBuddy"


class StartupError(RuntimeError):
    pass


def _winreg():
    if sys.platform != "win32":
        raise StartupError("Windows startup integration is only available on Windows.")
    import winreg

    return winreg


def build_launch_command(entry_script: str | os.PathLike[str] | None = None) -> str:
    """Command stored in HKCU Run. Frozen builds launch the EXE; source runs pythonw + script."""
    if getattr(sys, "frozen", False):
        executable = Path(sys.executable).resolve()
        return f'"{executable}" --startup'
    script = Path(entry_script) if entry_script else resource_root() / "run_deskbuddy.py"
    python = Path(sys.executable).resolve()
    pythonw = python.with_name("pythonw.exe")
    interpreter = pythonw if pythonw.exists() else python
    return f'"{interpreter}" "{script.resolve()}" --startup'


class StartupManager:
    def __init__(
        self,
        value_name: str = DEFAULT_VALUE_NAME,
        entry_script: str | os.PathLike[str] | None = None,
        command_builder=None,
    ):
        self.value_name = value_name
        self.entry_script = entry_script
        self._command_builder = command_builder

    def desired_command(self) -> str:
        if self._command_builder is not None:
            return self._command_builder()
        return build_launch_command(self.entry_script)

    def current_command(self) -> str | None:
        winreg = _winreg()
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_SUBKEY, 0, winreg.KEY_READ) as key:
                value, _kind = winreg.QueryValueEx(key, self.value_name)
                return str(value) if value else None
        except FileNotFoundError:
            return None
        except OSError as exc:
            logger.warning("Could not read startup registry value: %s", exc)
            return None

    def is_enabled(self) -> bool:
        current = self.current_command()
        if not current:
            return False
        return current.strip().lower() == self.desired_command().strip().lower()

    def enable(self) -> str:
        winreg = _winreg()
        command = self.desired_command()
        try:
            with winreg.CreateKeyEx(
                winreg.HKEY_CURRENT_USER, RUN_SUBKEY, 0, winreg.KEY_SET_VALUE
            ) as key:
                winreg.SetValueEx(key, self.value_name, 0, winreg.REG_SZ, command)
        except OSError as exc:
            raise StartupError(f"Could not enable Windows startup: {exc}") from exc
        logger.info("Windows startup enabled for %s", self.value_name)
        return command

    def disable(self) -> None:
        winreg = _winreg()
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, RUN_SUBKEY, 0, winreg.KEY_SET_VALUE
            ) as key:
                winreg.DeleteValue(key, self.value_name)
        except FileNotFoundError:
            return
        except OSError as exc:
            raise StartupError(f"Could not disable Windows startup: {exc}") from exc
        logger.info("Windows startup disabled for %s", self.value_name)

    def sync(self, enabled: bool) -> bool:
        """Match the registry to the configured preference; returns the resulting state."""
        try:
            if enabled:
                if self.current_command() != self.desired_command():
                    self.enable()
                return self.is_enabled()
            self.disable()
            return False
        except StartupError:
            raise
        except Exception as exc:
            raise StartupError(f"Startup update failed: {exc}") from exc
