# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller build specification for DeskBuddy (Windows, onedir, windowed).

Build from the project root:

    pyinstaller --noconfirm --clean DeskBuddy.spec

Output: ``dist/DeskBuddy/DeskBuddy.exe`` (plus its ``_internal`` folder).
Frozen builds store user data in ``%LOCALAPPDATA%\\DeskBuddy``; the read-only
report templates and icon assets are bundled inside ``_internal``.
"""

from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules, copy_metadata

ROOT = Path(SPECPATH).resolve()  # noqa: F821 - injected by PyInstaller

datas = [
    (str(ROOT / "app" / "reports" / "templates"), "app/reports/templates"),
    (str(ROOT / "assets" / "deskbuddy.ico"), "assets"),
    (str(ROOT / "assets" / "deskbuddy.png"), "assets"),
    (str(ROOT / "assets" / "tray.png"), "assets"),
]
# keyring resolves its Windows backend through package metadata / entry points.
datas += copy_metadata("keyring")
datas += copy_metadata("jaraco.classes")
datas += copy_metadata("jaraco.context")
datas += copy_metadata("jaraco.functools")

hiddenimports = [
    "keyring.backends.Windows",
    "keyring.backends.null",
    "keyring.backends.fail",
    "win32ctypes.pywin32.win32cred",
    "win32ctypes.pywin32.win32api",
    "win32ctypes.pywin32.win32crypt",
]
hiddenimports += collect_submodules("win32ctypes")

excludes = [
    "tkinter",
    "pytest",
    "_pytest",
    "pytestqt",
    "IPython",
    "matplotlib",
    "pandas",
    "scipy",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtQuick",
    "PySide6.QtQml",
    "PySide6.Qt3DCore",
    "PySide6.QtMultimedia",
    "PySide6.QtCharts",
    "PySide6.QtSql",
    "PySide6.QtTest",
    "PySide6.QtBluetooth",
    "PySide6.QtPositioning",
    "PySide6.QtSensors",
    "PySide6.QtSerialPort",
    "PySide6.QtDesigner",
    "PySide6.QtHelp",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
]

a = Analysis(
    [str(ROOT / "run_deskbuddy.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="DeskBuddy",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ROOT / "assets" / "deskbuddy.ico"),
    version=str(ROOT / "packaging" / "version_info.txt"),
    manifest=str(ROOT / "packaging" / "DeskBuddy.manifest"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="DeskBuddy",
)
