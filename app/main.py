"""DeskBuddy entry point: CLI parsing, single-instance guard and Qt bootstrap."""

from __future__ import annotations

import argparse
import logging
import os
import sys
import traceback
from typing import Sequence

from app import __version__

logger = logging.getLogger("app.main")

_console_streams_checked = False


def _ensure_console_streams() -> None:
    """Attach stdout/stderr when the windowed frozen EXE is started from a console.

    PyInstaller's windowed bootloader sets ``sys.stdout`` and ``sys.stderr`` to
    ``None`` because there is no console attached. CLI flags such as
    ``--version`` and ``--help`` would then fail when argparse tries to write,
    so for those informational paths we attach to the parent console when one
    exists and reopen the standard streams. If no parent console exists (for
    example a double-click launch), the streams stay ``None`` and
    ``_SafeArgumentParser`` silently drops the message.
    """
    global _console_streams_checked
    if _console_streams_checked:
        return
    _console_streams_checked = True
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return
    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        import ctypes

        ATTACH_PARENT_PROCESS = -1
        if ctypes.windll.kernel32.AttachConsole(ATTACH_PARENT_PROCESS):
            if sys.stdout is None:
                sys.stdout = open("CONOUT$", "w", encoding="utf-8", errors="replace")
            if sys.stderr is None:
                sys.stderr = open("CONOUT$", "w", encoding="utf-8", errors="replace")
    except Exception:
        pass


def _safe_print(message: str, *, error: bool = False) -> None:
    """Write to a standard stream only if it exists (windowed builds may have none)."""
    target = sys.stderr if error else sys.stdout
    if target is None:
        _ensure_console_streams()
        target = sys.stderr if error else sys.stdout
    if target is None:
        return
    try:
        print(message, file=target)
        try:
            target.flush()
        except Exception:
            pass
    except Exception:
        pass


class _SafeArgumentParser(argparse.ArgumentParser):
    """ArgumentParser that tolerates missing stdio in windowed frozen builds."""

    def _print_message(self, message, file=None):  # type: ignore[override]
        if not message:
            return
        target = file
        if target is None:
            target = sys.stdout
        if target is None:
            _ensure_console_streams()
            target = sys.stdout if file is None else sys.stderr
        if target is None:
            return
        try:
            target.write(message)
            try:
                target.flush()
            except Exception:
                pass
        except Exception:
            pass


def build_parser() -> argparse.ArgumentParser:
    parser = _SafeArgumentParser(
        prog="DeskBuddy",
        description="DeskBuddy — a private, local-only desktop companion that turns periodic screenshots into evidence-based activity insights and daily reports.",
    )
    # argparse applies %-formatting to help strings, so literal percent signs must be doubled.
    parser.add_argument("--data-dir", default=None, help="Override the DeskBuddy data folder (default: %%LOCALAPPDATA%%\\DeskBuddy when installed, project folder from source).")
    parser.add_argument("--startup", action="store_true", help="Launched by Windows sign-in: start quietly in the tray without opening the dashboard.")
    parser.add_argument("--minimized", action="store_true", help="Start in the tray without opening the dashboard (Pip still appears).")
    parser.add_argument("--show-dashboard", action="store_true", help="Open the dashboard on launch (default unless --startup/--minimized).")
    parser.add_argument(
        "--smoke-test",
        nargs="?",
        const=3.0,
        default=None,
        type=float,
        metavar="SECONDS",
        help="Start minimized, initialize the runtime and exit automatically after SECONDS (default 3; for packaged-app diagnostics).",
    )
    parser.add_argument("--version", action="store_true", help="Print the version and exit.")
    return parser


def _set_windows_app_id() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("DeskBuddy.Desktop." + __version__)
    except Exception:
        pass


def _load_app_icon():
    from PySide6.QtGui import QIcon

    from app.core.paths import resource_path
    from app.mascot.window import render_mascot_pixmap

    icon_path = resource_path("assets", "deskbuddy.ico")
    if icon_path.exists():
        icon = QIcon(str(icon_path))
        if not icon.isNull():
            return icon
    png_path = resource_path("assets", "deskbuddy.png")
    if png_path.exists():
        icon = QIcon(str(png_path))
        if not icon.isNull():
            return icon
    icon = QIcon()
    for size in (24, 32, 48, 64, 128, 256):
        icon.addPixmap(render_mascot_pixmap("idle", size, phase=0.8))
    return icon


def main(argv: Sequence[str] | None = None) -> int:
    raw_args = list(argv) if argv is not None else sys.argv[1:]
    if any(arg in {"-h", "--help", "--version"} for arg in raw_args):
        _ensure_console_streams()
    parser = build_parser()
    args = parser.parse_args(raw_args)
    if args.version:
        _safe_print(f"DeskBuddy {__version__}")
        return 0
    smoke_test = args.smoke_test is not None
    smoke_delay = float(args.smoke_test) if smoke_test else 3.0
    if smoke_test and not (0.5 <= smoke_delay <= 3600.0):
        parser.error("--smoke-test SECONDS must be between 0.5 and 3600")

    _set_windows_app_id()

    from app.core.logging_config import attach_console_logging, setup_logging
    from app.core.paths import RuntimePaths
    from app.core.single_instance import SingleInstanceLock, create_activation_server, notify_existing_instance

    paths = RuntimePaths.create(args.data_dir)
    setup_logging(paths.logs_dir)
    if not getattr(sys, "frozen", False):
        attach_console_logging()

    def _excepthook(exc_type, exc, tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
            return
        logger.error("Unhandled exception: %s\n%s", exc, "".join(traceback.format_exception(exc_type, exc, tb))[:6000])
        try:
            sys.__excepthook__(exc_type, exc, tb)
        except Exception:
            pass

    sys.excepthook = _excepthook

    lock = SingleInstanceLock(paths.root)
    try:
        acquired = lock.acquire()
    except OSError as exc:
        logger.exception("Single-instance check failed")
        _safe_print(f"DeskBuddy could not start: {exc}", error=True)
        return 2
    if not acquired:
        notified = notify_existing_instance(paths.root)
        logger.info("DeskBuddy is already running; activation request delivered=%s", notified)
        _safe_print("DeskBuddy is already running — asked the existing window to come to the front.")
        return 0

    qt_app = None
    activation = None
    app_service = None
    controller = None
    try:
        from PySide6.QtCore import Qt, QTimer
        from PySide6.QtWidgets import QApplication, QMessageBox

        qt_app = QApplication.instance() or QApplication(sys.argv[:1])
        qt_app.setApplicationName("DeskBuddy")
        qt_app.setApplicationDisplayName("DeskBuddy")
        qt_app.setOrganizationName("DeskBuddy")
        qt_app.setQuitOnLastWindowClosed(False)
        qt_app.setWindowIcon(_load_app_icon())

        from app.ui import theme

        theme.apply_theme(qt_app)

        from app.core.application import DeskBuddyApplication

        app_service = DeskBuddyApplication(paths)

        from app.ui import controller as controller_module
        from app.ui.controller import DeskBuddyController

        show_dashboard = bool(
            args.show_dashboard or not (args.startup or args.minimized or smoke_test)
        )
        controller = DeskBuddyController(
            app_service,
            qt_app=qt_app,
            show_dashboard=show_dashboard,
            minimized=bool(args.minimized or smoke_test),
            startup=bool(args.startup),
            smoke_test=smoke_test,
        )
        activation = create_activation_server(paths.root)
        if activation.start():
            activation.messageReceived.connect(lambda _msg="": controller.on_activate_requested())
        else:
            logger.warning("Single-instance activation socket unavailable; second launches cannot surface this window.")

        shutdown_state = {"done": False}

        def _final_shutdown() -> None:
            if shutdown_state["done"]:
                return
            shutdown_state["done"] = True
            try:
                if controller is not None and not controller._exiting:
                    controller._persist_mascot_position()
            except Exception:
                pass
            try:
                if activation is not None:
                    activation.close()
            except Exception:
                pass
            try:
                if app_service is not None:
                    app_service.shutdown()
            except Exception:
                logger.exception("Error during final shutdown")

        qt_app.aboutToQuit.connect(_final_shutdown)
        controller.start()
        if smoke_test:
            QTimer.singleShot(int(smoke_delay * 1000), controller.request_exit)
            logger.info("Smoke-test mode: automatic exit scheduled")
        logger.info("DeskBuddy %s started (data root: %s)", __version__, paths.root)
        exit_code = int(qt_app.exec())
        if smoke_test:
            logger.info("Smoke-test complete (exit code %s)", exit_code)
        return exit_code
    except Exception as exc:  # noqa: BLE001
        logger.exception("Fatal startup error")
        _safe_print(f"DeskBuddy failed to start: {exc}", error=True)
        try:
            if app_service is not None:
                app_service.shutdown()
        except Exception:
            pass
        return 1
    finally:
        try:
            if activation is not None:
                activation.close()
        except Exception:
            pass
        try:
            lock.release()
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
