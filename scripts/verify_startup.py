"""Verify the real per-user Windows startup registry value with the built EXE command.

Enables the value temporarily, reads it back with winreg, then removes it again
(unless a pre-existing DeskBuddy value was found, in which case it is restored).

    python scripts/verify_startup.py [path\\to\\DeskBuddy.exe]
"""

from __future__ import annotations

import sys
import winreg
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core.startup_manager import StartupManager  # noqa: E402


def main() -> int:
    exe = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else (ROOT / "dist" / "DeskBuddy" / "DeskBuddy.exe").resolve()
    command = f'"{exe}" --startup'
    manager = StartupManager(command_builder=lambda: command)
    before = manager.current_command()
    print("value_name:", manager.value_name)
    print("before:", repr(before))
    try:
        result = manager.enable()
        print("enabled command:", result)
        print("is_enabled:", manager.is_enabled())
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run") as key:
            value, kind = winreg.QueryValueEx(key, manager.value_name)
        print("registry read-back:", repr(value), "type", kind)
        assert value == command and manager.is_enabled()
    finally:
        if before is None:
            manager.disable()
        else:
            manager.disable()
            # Restore a pre-existing unrelated value exactly as it was.
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_SET_VALUE) as key:
                winreg.SetValueEx(key, manager.value_name, 0, winreg.REG_SZ, before)
        after = manager.current_command()
        print("after cleanup:", repr(after))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
