"""Paths, credentials, event bus, Windows startup registry and single-instance tests."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from app.core import startup_manager as startup_module
from app.core.credentials import (
    KeyringCredentialStore,
    MemoryCredentialStore,
    smtp_account_key,
)
from app.core.event_bus import EventBus
from app.core.paths import RuntimePaths, default_home, resource_path, resource_root
from app.core.single_instance import (
    SingleInstanceLock,
    instance_key,
    mutex_name,
    server_name,
)
from app.core.startup_manager import StartupError, StartupManager, build_launch_command

# --------------------------------------------------------------------------- paths
def test_runtime_paths_create_layout_and_helpers(tmp_path: Path):
    paths = RuntimePaths.create(tmp_path / "home")
    for directory in (paths.data_dir, paths.screenshots_dir, paths.cache_dir, paths.reports_dir, paths.logs_dir):
        assert directory.is_dir()
    assert paths.db_path == paths.data_dir / "deskbuddy.db"
    assert paths.config_path == paths.data_dir / "config.json"
    html = paths.report_html_path("2026-12-25")
    assert html == paths.reports_dir / "2026" / "12" / "2026-12-25.html"
    assert paths.report_txt_path("2026-12-25") == html.with_suffix(".txt")
    assert paths.relative_report_path(html) == "reports/2026/12/2026-12-25.html"
    assert paths.resolve_report_path("reports/2026/12/2026-12-25.html") == html
    assert paths.resolve_report_path(html) == html


def test_screenshot_paths_are_confined_to_the_data_directory(paths: RuntimePaths):
    target = paths.screenshots_dir / "2026" / "12" / "25" / "shot.jpg"
    assert paths.screenshot_path("2026/12/25/shot.jpg") == target.resolve()
    assert paths.relative_screenshot_path(target) == "2026/12/25/shot.jpg"
    for bad in ("../config.json", "..\\config.json", "../../outside.jpg", "2026/../../x.jpg"):
        with pytest.raises(ValueError):
            paths.screenshot_path(bad)


def test_report_paths_reject_escapes(paths: RuntimePaths, tmp_path: Path):
    outside = tmp_path / "outside.html"
    for bad in ("../outside.html", "reports/../../outside.html", outside):
        with pytest.raises(ValueError):
            paths.resolve_report_path(bad)
    with pytest.raises(ValueError):
        paths.relative_report_path(outside)


def test_default_home_override_and_resource_root(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("DESKBUDDY_HOME", str(tmp_path / "custom-home"))
    assert default_home() == (tmp_path / "custom-home").resolve()
    monkeypatch.delenv("DESKBUDDY_HOME", raising=False)
    assert not getattr(sys, "frozen", False)
    assert default_home() == resource_root()
    assert resource_root().name == "Default Project" or (resource_root() / "app").is_dir()
    assert resource_path("app", "reports").is_dir()


def test_frozen_defaults_use_localappdata_and_meipass(tmp_path: Path, monkeypatch):
    import app.core.paths as paths_module

    monkeypatch.delenv("DESKBUDDY_HOME", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "LocalAppData"))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path / "bundle"), raising=False)
    assert paths_module.default_home() == (tmp_path / "LocalAppData" / "DeskBuddy").resolve()
    assert paths_module.resource_root() == tmp_path / "bundle"
    assert paths_module.resource_path("app", "reports", "templates") == tmp_path / "bundle" / "app" / "reports" / "templates"
    # An explicit DESKBUDDY_HOME still wins over the frozen default.
    monkeypatch.setenv("DESKBUDDY_HOME", str(tmp_path / "override"))
    assert paths_module.default_home() == (tmp_path / "override").resolve()


# --------------------------------------------------------------------------- credentials
def test_memory_credential_store_round_trip():
    store = MemoryCredentialStore()
    assert store.get_password("acct") is None
    store.set_password("acct", "secret")
    assert store.get_password("acct") == "secret"
    store.set_password("acct", "updated")
    assert store.get_password("acct") == "updated"
    store.delete_password("acct")
    assert store.get_password("acct") is None
    store.delete_password("missing")  # no error


def test_smtp_account_key_is_scoped_and_hides_password():
    key = smtp_account_key("bot@example.com", "bot@example.com")
    assert "bot@example.com" in key
    assert key == smtp_account_key("bot@example.com", "bot@example.com")
    assert key != smtp_account_key("other@example.com", "other@example.com")
    assert "password" not in key.lower()


def test_keyring_store_uses_service_name(monkeypatch):
    calls: list[tuple[str, ...]] = []

    class FakeKeyring:
        @staticmethod
        def set_password(service, account, password):
            calls.append(("set", service, account, password))

        @staticmethod
        def get_password(service, account):
            calls.append(("get", service, account))
            return "from-vault"

        @staticmethod
        def delete_password(service, account):
            calls.append(("delete", service, account))

    import app.core.credentials as creds

    monkeypatch.setattr(creds, "keyring", FakeKeyring, raising=False)
    store = KeyringCredentialStore()
    store.set_password("acct", "pw")
    assert store.get_password("acct") == "from-vault"
    store.delete_password("acct")
    assert calls == [
        ("set", "DeskBuddy", "acct", "pw"),
        ("get", "DeskBuddy", "acct"),
        ("delete", "DeskBuddy", "acct"),
    ]


# --------------------------------------------------------------------------- event bus
def test_event_bus_delivers_to_topic_and_global_listeners():
    bus = EventBus()
    topic_events: list[dict] = []
    global_events: list[tuple[str, dict]] = []
    other: list[dict] = []
    bus.subscribe("capture", topic_events.append)
    bus.subscribe("email", other.append)
    bus.subscribe_all(lambda topic, payload: global_events.append((topic, payload)))
    bus.publish("capture", {"id": 1})
    bus.publish("unknown-topic", {"x": 2})
    assert topic_events == [{"id": 1}]
    assert other == []
    assert global_events == [("capture", {"id": 1}), ("unknown-topic", {"x": 2})]


def test_event_bus_listener_errors_are_isolated():
    bus = EventBus()
    received: list[dict] = []

    def broken(_payload):
        raise RuntimeError("listener bug")

    bus.subscribe("capture", broken)
    bus.subscribe("capture", received.append)
    bus.publish("capture", {"ok": True})  # must not raise
    assert received == [{"ok": True}]


# --------------------------------------------------------------------------- startup manager
class FakeKey:
    def __init__(self, registry: "FakeWinreg", name: str):
        self.registry = registry
        self.name = name

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeWinreg:
    HKEY_CURRENT_USER = object()
    KEY_READ = 1
    KEY_SET_VALUE = 2
    REG_SZ = 1

    def __init__(self, values: dict[str, str] | None = None):
        self.values = dict(values or {})
        self.calls: list[tuple[str, ...]] = []
        self.fail_set = False
        self.fail_open = False

    def OpenKey(self, root, subkey, reserved, access):
        self.calls.append(("OpenKey", subkey, access))
        if self.fail_open or subkey not in self.registry_keys:
            raise FileNotFoundError("no key")
        return FakeKey(self, subkey)

    def CreateKeyEx(self, root, subkey, reserved, access):
        self.calls.append(("CreateKeyEx", subkey, access))
        self.registry_keys.add(subkey)
        return FakeKey(self, subkey)

    def QueryValueEx(self, key, name):
        if name not in self.values:
            raise FileNotFoundError(name)
        return self.values[name], self.REG_SZ

    def SetValueEx(self, key, name, reserved, kind, value):
        self.calls.append(("SetValueEx", name, value))
        if self.fail_set:
            raise OSError("access denied")
        self.values[name] = value

    def DeleteValue(self, key, name):
        self.calls.append(("DeleteValue", name))
        if name not in self.values:
            raise FileNotFoundError(name)
        del self.values[name]

    registry_keys: set[str] = set()


@pytest.fixture
def fake_winreg(monkeypatch):
    reg = FakeWinreg()
    reg.registry_keys = set()
    monkeypatch.setattr(startup_module, "_winreg", lambda: reg)
    return reg


def test_startup_enable_disable_and_sync(fake_winreg):
    manager = StartupManager(command_builder=lambda: '"C:\\Apps\\DeskBuddy.exe" --startup')
    assert manager.current_command() is None
    assert manager.is_enabled() is False
    command = manager.enable()
    assert command == '"C:\\Apps\\DeskBuddy.exe" --startup'
    assert fake_winreg.values["DeskBuddy"] == command
    assert manager.current_command() == command
    assert manager.is_enabled() is True
    # sync(True) with the same command does not rewrite the registry.
    fake_winreg.calls.clear()
    assert manager.sync(True) is True
    assert not any(call[0] == "SetValueEx" for call in fake_winreg.calls)
    # A stale command is replaced on sync.
    fake_winreg.values["DeskBuddy"] = '"C:\\Old\\DeskBuddy.exe" --startup'
    assert manager.is_enabled() is False
    assert manager.sync(True) is True
    assert fake_winreg.values["DeskBuddy"] == command
    assert manager.sync(False) is False
    assert "DeskBuddy" not in fake_winreg.values
    assert manager.sync(False) is False  # already absent -> no error
    assert manager.is_enabled() is False


def test_startup_value_is_scoped_to_current_user_run_key(fake_winreg):
    StartupManager(command_builder=lambda: "cmd").enable()
    assert startup_module.RUN_SUBKEY == r"Software\Microsoft\Windows\CurrentVersion\Run"
    assert ("CreateKeyEx", startup_module.RUN_SUBKEY, FakeWinreg.KEY_SET_VALUE) in fake_winreg.calls
    assert ("SetValueEx", "DeskBuddy", "cmd") in fake_winreg.calls


def test_startup_errors_are_wrapped(fake_winreg):
    manager = StartupManager(command_builder=lambda: "cmd")
    fake_winreg.fail_set = True
    with pytest.raises(StartupError, match="Could not enable Windows startup"):
        manager.enable()
    with pytest.raises(StartupError):
        manager.sync(True)
    fake_winreg.fail_set = False
    fake_winreg.fail_open = True
    manager.enable()  # CreateKeyEx works; reads fail
    manager.disable()  # missing value is ignored


def test_build_launch_command_source_and_frozen(tmp_path: Path, monkeypatch):
    script = tmp_path / "run_deskbuddy.py"
    script.write_text("print('hi')", encoding="utf-8")
    command = build_launch_command(script)
    assert command.endswith('" --startup')
    assert str(script.resolve()) in command
    assert "python" in command.lower()
    expected_python = Path(sys.executable).resolve()
    pythonw = expected_python.with_name("pythonw.exe")
    assert str(pythonw if pythonw.exists() else expected_python) in command

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "DeskBuddy.exe"), raising=False)
    frozen = build_launch_command()
    assert frozen == f'"{tmp_path / "DeskBuddy.exe"}" --startup'


def test_real_registry_round_trip_with_unique_value_name():
    """Exercise the real HKCU Run key through StartupManager and clean up after."""
    pytest.importorskip("winreg")
    if sys.platform != "win32":
        pytest.skip("Windows-only integration")
    import uuid

    name = f"DeskBuddyTest-{uuid.uuid4().hex[:10]}"
    manager = StartupManager(value_name=name, command_builder=lambda: '"C:\\Fake\\DeskBuddy.exe" --startup')
    try:
        assert manager.current_command() is None
        manager.enable()
        assert manager.is_enabled() is True
        assert manager.current_command() == '"C:\\Fake\\DeskBuddy.exe" --startup'
        manager.disable()
        assert manager.current_command() is None
    finally:
        manager.disable()


# --------------------------------------------------------------------------- single instance
def test_instance_names_are_scoped_to_resolved_home(tmp_path: Path):
    one, two = tmp_path / "one", tmp_path / "two"
    assert instance_key(one) == instance_key(one / ".")  # same resolved path
    assert instance_key(one) != instance_key(two)
    assert mutex_name(one) == f"Local\\DeskBuddy-{instance_key(one)}"
    assert server_name(one) == f"DeskBuddy-activate-{instance_key(one)}"
    assert len(instance_key(one)) == 16


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 named mutex")
def test_single_instance_lock_blocks_second_holder_until_released(tmp_path: Path):
    first = SingleInstanceLock(tmp_path / "home")
    second = SingleInstanceLock(tmp_path / "home")
    assert first.acquire() is True
    assert first.already_running is False
    try:
        assert second.acquire() is False
        assert second.already_running is True
    finally:
        second.release()
    # Once the first holder releases, a new instance can acquire.
    first.release()
    third = SingleInstanceLock(tmp_path / "home")
    try:
        assert third.acquire() is True
        assert third.already_running is False
    finally:
        third.release()


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 named mutex")
def test_single_instance_locks_are_independent_per_data_root(tmp_path: Path):
    a = SingleInstanceLock(tmp_path / "a")
    b = SingleInstanceLock(tmp_path / "b")
    try:
        assert a.acquire() is True
        assert b.acquire() is True
    finally:
        a.release()
        b.release()


def test_single_instance_release_is_idempotent(tmp_path: Path):
    lock = SingleInstanceLock(tmp_path / "home")
    lock.release()  # never acquired
    lock.release()


# --------------------------------------------------------------------------- CLI
def test_cli_help_and_version_work_without_starting_qt(capsys):
    from app import __version__
    from app.main import build_parser, main

    help_text = build_parser().format_help()
    assert "--data-dir" in help_text
    assert "%LOCALAPPDATA%\\DeskBuddy" in help_text
    with pytest.raises(SystemExit) as excinfo:
        build_parser().parse_args(["--help"])
    assert excinfo.value.code == 0
    assert main(["--version"]) == 0
    assert f"DeskBuddy {__version__}" in capsys.readouterr().out


def test_cli_tolerates_missing_stdio_in_windowed_build(monkeypatch):
    """Windowed PyInstaller builds can have sys.stdout/sys.stderr set to None."""
    import app.main as main_module

    monkeypatch.setattr(main_module, "_ensure_console_streams", lambda: None)
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)

    assert main_module.main(["--version"]) == 0
    with pytest.raises(SystemExit) as help_exit:
        main_module.build_parser().parse_args(["--help"])
    assert help_exit.value.code == 0
    with pytest.raises(SystemExit) as bad_exit:
        main_module.build_parser().parse_args(["--definitely-not-an-option"])
    assert bad_exit.value.code == 2


def test_smoke_test_flag_is_documented_and_parsed():
    from app.main import build_parser

    parser = build_parser()
    assert "--smoke-test" in parser.format_help()
    args = parser.parse_args(["--smoke-test"])
    assert args.smoke_test == 3.0
    assert parser.parse_args(["--smoke-test", "15"]).smoke_test == 15.0
    assert parser.parse_args(["--smoke-test", "15", "--minimized"]).smoke_test == 15.0
    assert parser.parse_args([]).smoke_test is None


def test_cli_smoke_test_initializes_runtime_and_exits_cleanly(tmp_path: Path):
    """Run the real entry point briefly using the offscreen Qt platform."""
    root = Path(__file__).resolve().parents[1]
    home = tmp_path / "smoke-home"
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["DESKBUDDY_HOME"] = str(home)
    completed = subprocess.run(
        [
            sys.executable,
            str(root / "run_deskbuddy.py"),
            "--smoke-test",
            "--minimized",
            "--data-dir",
            str(home),
        ],
        cwd=str(root),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=90,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    log_path = home / "logs" / "deskbuddy.log"
    assert log_path.is_file()
    log_text = log_path.read_text(encoding="utf-8")
    assert "Smoke-test mode: automatic exit scheduled" in log_text
    assert "Smoke-test complete (exit code 0)" in log_text
    config = json.loads((home / "data" / "config.json").read_text(encoding="utf-8"))
    assert config["monitoring_enabled"] is False


def test_application_reconciles_installer_created_startup_entry(paths: RuntimePaths):
    from app.core.application import DeskBuddyApplication
    from app.core.configuration import ConfigManager
    from app.core.credentials import MemoryCredentialStore
    from tests.conftest import FakeModelManager

    class FakeStartupManager:
        def __init__(self, enabled: bool):
            self.enabled = enabled
            self.sync_calls: list[bool] = []

        def is_enabled(self) -> bool:
            return self.enabled

        def sync(self, enabled: bool) -> bool:
            self.sync_calls.append(enabled)
            self.enabled = enabled
            return enabled

    startup = FakeStartupManager(enabled=True)
    application = DeskBuddyApplication(
        paths,
        startup_manager=startup,
        start_services=False,
        model_manager=FakeModelManager(),
        credentials=MemoryCredentialStore(),
    )
    try:
        assert application.current_settings().startup_enabled is False
        application.start_services()
        assert application.current_settings().startup_enabled is True
        assert startup.sync_calls == []
        saved = ConfigManager(paths.config_path).load()
        assert saved.startup_enabled is True
    finally:
        application.shutdown()


def test_application_syncs_saved_startup_preference_on_launch(paths: RuntimePaths):
    from app.core.application import DeskBuddyApplication
    from app.core.configuration import AppSettings, ConfigManager
    from app.core.credentials import MemoryCredentialStore
    from tests.conftest import FakeModelManager

    class FakeStartupManager:
        def __init__(self):
            self.enabled = False
            self.sync_calls: list[bool] = []

        def is_enabled(self) -> bool:
            return self.enabled

        def sync(self, enabled: bool) -> bool:
            self.sync_calls.append(enabled)
            self.enabled = enabled
            return enabled

    startup = FakeStartupManager()
    ConfigManager(paths.config_path).save(AppSettings(startup_enabled=True))
    application = DeskBuddyApplication(
        paths,
        startup_manager=startup,
        start_services=False,
        model_manager=FakeModelManager(),
        credentials=MemoryCredentialStore(),
    )
    try:
        application.start_services()
        assert startup.sync_calls == [True]
        assert startup.enabled is True
    finally:
        application.shutdown()
