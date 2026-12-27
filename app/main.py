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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="DeskBuddy",
        description="DeskBuddy — a private, local-only desktop companion that turns periodic screenshots into evidence-based activity insights and daily reports.",
    )
    # argparse applies %-formatting to help strings, so literal percent signs must be doubled.
    parser.add_argument("--data-dir", default=None, help="Override the DeskBuddy data folder (default: %%LOCALAPPDATA%%\\DeskBuddy when installed, project folder from source).")
    parser.add_argument("--startup", action="store_true", help="Launched by Windows sign-in: start quietly in the tray without opening the dashboard.")
    parser.add_argument("--minimized", action="store_true", help="Start in the tray without opening the dashboard (Pip still appears).")
    parser.add_argument("--show-dashboard", action="store_true", help="Open the dashboard on launch (default unless --startup/--minimized).")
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
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    if args.version:
        print(f"DeskBuddy {__version__}")
        return 0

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
        print(f"DeskBuddy could not start: {exc}", file=sys.stderr)
        return 2
    if not acquired:
        notified = notify_existing_instance(paths.root)
        logger.info("DeskBuddy is already running; activation request delivered=%s", notified)
        print("DeskBuddy is already running — asked the existing window to come to the front.")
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

        show_dashboard = bool(args.show_dashboard or not (args.startup or args.minimized))
        controller = DeskBuddyController(
            app_service,
            qt_app=qt_app,
            show_dashboard=show_dashboard,
            minimized=bool(args.minimized),
            startup=bool(args.startup),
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
        logger.info("DeskBuddy %s started (data root: %s)", __version__, paths.root)
        return int(qt_app.exec())
    except Exception as exc:  # noqa: BLE001
        logger.exception("Fatal startup error")
        try:
            print(f"DeskBuddy failed to start: {exc}", file=sys.stderr)
        except Exception:
            pass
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
