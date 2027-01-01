"""Static/structural checks for Windows packaging, installer, signing and CI.

These tests do not build or launch binaries. They guard against accidental
regressions in version metadata, the embedded manifest, Inno Setup script
safety rules, the Authenticode signing pipeline and the GitHub Actions
workflow structure. Real packaged-artifact validation lives in
``scripts/validate_artifacts.py`` and installed lifecycle checks live in
``scripts/verify_installed_lifecycle.ps1``.
"""

from __future__ import annotations

import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


# --------------------------------------------------------------------------- version metadata
def test_version_metadata_is_consistent_across_all_declarations():
    from app import __version__
    from release_common import version_metadata

    values = version_metadata()
    assert values["app.__version__"] == __version__
    assert re.fullmatch(r"\d+\.\d+\.\d+", values["app.__version__"])
    for key, value in values.items():
        assert value, f"{key} is empty"
    four = values["app.__version__"] + ".0"
    assert values["version_info.filevers"] == four
    assert values["version_info.prodvers"] == four
    assert values["installer.VersionInfoVersion"] == four
    assert values["installer.VersionInfoProductVersion"] == four
    assert values["manifest.assemblyIdentity"] == four


def test_version_metadata_rejects_tag_mismatch(tmp_path: Path):
    completed = subprocess.run(
        [sys.executable, str(SCRIPTS / "check_version.py"), "--tag", "v0.0.0"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert completed.returncode == 1
    assert "VERSION CHECK FAILED" in completed.stderr


def test_check_version_accepts_matching_tag():
    from app import __version__

    completed = subprocess.run(
        [sys.executable, str(SCRIPTS / "check_version.py"), "--tag", f"v{__version__}"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "VERSION CHECK PASSED" in completed.stdout


def test_artifact_names_use_version():
    from app import __version__
    from release_common import artifact_names

    names = artifact_names(__version__)
    assert names["setup"] == f"DeskBuddy-Setup-{__version__}.exe"
    assert names["portable_zip"] == f"DeskBuddy-{__version__}-windows-x64-portable.zip"
    assert names["checksums"] == "SHA256SUMS.txt"
    assert names["build_info"] == "build-info.json"
    assert names["release_notes"] == "RELEASE_NOTES.md"


def test_sha256_file_matches_hashlib(tmp_path: Path):
    import hashlib

    from release_common import sha256_file

    target = tmp_path / "blob.bin"
    payload = b"DeskBuddy" * 1000
    target.write_bytes(payload)
    assert sha256_file(target) == hashlib.sha256(payload).hexdigest()


def test_signature_verification_states_are_enforced():
    from validate_artifacts import _signature_ok

    unsigned = {"signature_status": "NotSigned"}
    assert _signature_ok(unsigned, "unsigned")[0] is True
    assert _signature_ok(unsigned, "signed")[0] is False
    valid = {
        "signature_status": "Valid",
        "signer_subject": "CN=Example Publisher",
        "timestamp_subject": "CN=Timestamp Authority",
    }
    assert _signature_ok(valid, "signed")[0] is True
    assert _signature_ok(valid, "unsigned")[0] is False
    assert _signature_ok({"signature_status": "Valid", "signer_subject": "CN=X"}, "signed")[0] is False
    assert _signature_ok({"signature_status": "HashMismatch", "signer_subject": "CN=X"}, "signed")[0] is False
    with pytest.raises(Exception):
        _signature_ok(valid, "maybe")


# --------------------------------------------------------------------------- manifest + spec
def test_windows_manifest_requests_least_privilege_and_dpi_awareness():
    manifest_path = ROOT / "packaging" / "DeskBuddy.manifest"
    assert manifest_path.is_file()
    manifest_text = manifest_path.read_text(encoding="utf-8")
    tree = ET.fromstring(manifest_text)
    assert tree.tag.endswith("assembly")

    # Requested execution level must be asInvoker with uiAccess disabled.
    level = tree.find(".//{urn:schemas-microsoft-com:asm.v3}requestedExecutionLevel")
    assert level is not None, "requestedExecutionLevel missing from manifest"
    assert level.attrib.get("level") == "asInvoker"
    assert level.attrib.get("uiAccess") == "false"

    # Windows 10/11 compatibility GUID.
    supported = [
        element.attrib.get("Id", "").lower()
        for element in tree.findall(".//{urn:schemas-microsoft-com:compatibility.v1}supportedOS")
    ]
    assert "{8e0f7a12-bfb3-4fe8-b9a5-48fd50a15a9a}" in supported

    # DPI awareness and long path support.
    assert "PerMonitorV2" in manifest_text
    assert "longPathAware" in manifest_text

    # Common Controls 6 dependency.
    dependencies = [
        element.attrib.get("name")
        for element in tree.findall(".//{urn:schemas-microsoft-com:asm.v1}assemblyIdentity")
    ]
    assert "Microsoft.Windows.Common-Controls" in dependencies

    from app import __version__

    identity = tree.find("{urn:schemas-microsoft-com:asm.v1}assemblyIdentity")
    assert identity is not None
    assert identity.attrib.get("version") == f"{__version__}.0"


def test_pyinstaller_spec_embeds_manifest_and_resources():
    spec = (ROOT / "DeskBuddy.spec").read_text(encoding="utf-8")
    assert "packaging" in spec and "DeskBuddy.manifest" in spec
    assert "manifest=" in spec
    assert "app/reports/templates" in spec or '"app" / "reports" / "templates"' in spec
    assert "deskbuddy.ico" in spec
    assert "deskbuddy.png" in spec
    assert "tray.png" in spec
    assert "version_info.txt" in spec
    assert "keyring.backends.Windows" in spec
    # Must remain a windowed (GUI) application with the DeskBuddy icon.
    assert "console=False" in spec
    assert 'icon=str(ROOT / "assets" / "deskbuddy.ico")' in spec or "deskbuddy.ico" in spec
    # No shell/console wrapper or admin escalation in the specification.
    assert "uac_admin" not in spec


# --------------------------------------------------------------------------- installer
def _installer_text() -> str:
    return (ROOT / "installer" / "DeskBuddy.iss").read_text(encoding="utf-8")


def test_installer_is_documented_per_machine_x64_install():
    text = _installer_text()
    from app import __version__

    assert f'#define MyAppVersion "{__version__}"' in text
    assert "DefaultDirName={autopf}\\{#MyAppName}" in text
    assert "PrivilegesRequired=admin" in text
    assert "PrivilegesRequiredOverridesAllowed" not in text
    assert "ArchitecturesAllowed=x64compatible" in text
    assert "ArchitecturesInstallIn64BitMode=x64compatible" in text
    assert "UsePreviousAppDir=no" in text
    assert "UsePreviousTasks=no" in text
    assert "Uninstallable=yes" in text
    assert "OutputBaseFilename=DeskBuddy-Setup-{#MyAppVersion}" in text
    assert "SetupIconFile=..\\assets\\deskbuddy.ico" in text
    # The installer never asks to delete user data on uninstall.
    assert "MsgBox(" not in text
    assert "DelTree(ExpandConstant('{localappdata}\\DeskBuddy')" not in text
    assert "{localappdata}\\DeskBuddy" not in text.split("[UninstallDelete]")[1].split("[Code]")[0]


def test_installer_creates_expected_shortcuts_and_registration():
    text = _installer_text()
    icons = text.split("[Icons]")[1].split("[Registry]")[0]
    assert 'Name: "{group}\\{#MyAppName}"' in icons
    assert 'Name: "{group}\\Uninstall {#MyAppName}"' in icons
    assert 'Name: "{autodesktop}\\{#MyAppName}"' in icons
    assert "Tasks: desktopicon" in icons
    assert "{userstartup}" not in icons, "autostart must use HKCU Run, not a duplicate Startup shortcut"

    registry = text.split("[Registry]")[1].split("[Run]")[0]
    assert 'Root: HKCU; Subkey: "Software\\Microsoft\\Windows\\CurrentVersion\\Run"' in registry
    assert 'ValueName: "DeskBuddy"' in registry
    assert "Tasks: autostart" in registry
    assert "uninsdeletevalue" not in registry, "uninstaller code removes the value only when it targets this install"

    # Desktop shortcut and autostart are optional (unchecked by default).
    tasks = text.split("[Tasks]")[1].split("[Files]")[0]
    assert re.search(r'Name: "desktopicon".*Flags:\s*unchecked', tasks)
    assert re.search(r'Name: "autostart".*Flags:\s*unchecked', tasks)

    # Installed Apps details are written (Inno doesn't provide these itself).
    assert "RegWriteStringValue(HKLM64, UninstallKey, 'InstallLocation'" in text
    assert "RegWriteStringValue(HKLM64, UninstallKey, 'URLInfoAbout'" in text
    assert "RegWriteStringValue(HKLM64, UninstallKey, 'InstallDate'" in text


def test_installer_migrates_legacy_per_user_install_safely():
    text = _installer_text()
    code = text.split("[Code]")[1]
    assert "function PrepareToInstall(var NeedsRestart: Boolean): String;" in code
    assert "MigrateLegacyPerUserInstall" in code
    # Only the known legacy per-user directory may be deleted, and only if it
    # looks like the previous DeskBuddy install.
    assert "ExpandConstant('{localappdata}\\Programs\\DeskBuddy')" in code
    assert "FileExists(LegacyDir + '\\DeskBuddy.exe') or FileExists(LegacyUninstaller)" in code
    # Never execute an uninstaller path read from a user-writable registry key.
    assert "ShellExec(" not in code and "Exec(" not in code
    # Both registry views are handled so no stale per-user Installed Apps entry remains.
    assert "RegKeyExists(HKCU32, LegacyUninstallKey)" in code
    assert "RegKeyExists(HKCU64, LegacyUninstallKey)" in code
    assert "DelTree(ExpandConstant('{userprograms}\\DeskBuddy')" in code
    assert "DeleteFile(ExpandConstant('{userdesktop}\\DeskBuddy.lnk'))" in code
    assert "DeleteFile(ExpandConstant('{userstartup}\\DeskBuddy.lnk'))" in code
    # Run value is removed only if it references the old install directory.
    assert "if Pos(Lowercase(LegacyDir), Lowercase(RunValue)) > 0 then" in code


def test_installer_uninstall_removes_run_value_only_when_it_matches_this_install():
    text = _installer_text()
    code = text.split("[Code]")[1]
    uninstall_block = code.split("CurUninstallStepChanged")[1]
    assert "RegQueryStringValue(HKCU, RunKey, 'DeskBuddy', RunValue)" in uninstall_block
    assert "if Pos(Lowercase(AppExe), Lowercase(RunValue)) > 0 then" in uninstall_block
    assert "RegDeleteValue(HKCU, RunKey, 'DeskBuddy')" in uninstall_block
    # Data folder is intentionally preserved; no deletion of %LOCALAPPDATA%\DeskBuddy.
    assert "{localappdata}\\DeskBuddy" not in uninstall_block
    assert "DelTree" not in uninstall_block


def test_installer_runs_postinstall_launch_as_original_user():
    text = _installer_text()
    run_section = text.split("[Run]")[1].split("[UninstallDelete]")[0]
    assert "runasoriginaluser" in run_section
    assert "skipifsilent" in run_section
    assert "https://ollama.com/download/windows" in run_section


# --------------------------------------------------------------------------- signing pipeline
def test_signing_script_exists_and_uses_authenticode_with_timestamping():
    script = (SCRIPTS / "sign_windows.ps1").read_text(encoding="utf-8")
    assert "/fd SHA256" in script
    assert "/td SHA256" in script
    assert "/tr $TimestampUrl" in script
    assert "/sha1 $thumb" in script
    assert "verify /pa /all /v" in script
    assert "timestamp.digicert.com" in script
    # Script must never mint its own certificate or weaken trust checks.
    assert "New-SelfSignedCertificate" not in script
    assert "Set-AuthenticodeSignature" not in script
    assert "TrustedPeople" not in script
    assert "Cert:\\LocalMachine\\Root" not in script
    # Supports PFX via base64/path and thumbprint, with /sm for LocalMachine store.
    assert "DESKBUDDY_SIGNING_PFX_BASE64" in script
    assert "DESKBUDDY_SIGNING_PFX_PATH" in script
    assert "DESKBUDDY_SIGNING_CERT_THUMBPRINT" in script
    assert "DESKBUDDY_SIGNING_PFX_PASSWORD" in script
    assert "$storeArgs = @('/sm')" in script
    assert "VERIFIED:" in script


def test_build_script_signs_before_packaging_and_validates_before_release():
    script = (SCRIPTS / "build_release.py").read_text(encoding="utf-8")
    # Build order: PyInstaller -> sign app EXE -> portable ZIP -> Inno -> sign installer -> validate.
    positions = [
        script.index("PyInstaller"),
        script.index("sign_paths(app_exes)"),
        script.index("build_portable_zip(dist_dir, zip_path)"),
        script.index('_run([str(iscc), str(ROOT / "installer" / "DeskBuddy.iss")])'),
        script.index("sign_paths([setup_path])"),
        script.index("validate_artifacts("),
    ]
    assert positions == sorted(positions), "release build steps must stay in the documented order"
    assert "unsigned" in script and "signed" in script
    assert "DESKBUDDY_SIGNING_CERT_THUMBPRINT" in script
    assert "DESKBUDDY_SIGNING_PFX_BASE64" in script


def test_sign_script_never_echoes_secret_values():
    script = (SCRIPTS / "sign_windows.ps1").read_text(encoding="utf-8")
    for line in script.splitlines():
        stripped = line.strip()
        if stripped.lower().startswith("write-host") or "write-output" in stripped.lower():
            assert "PfxPassword" not in line
            assert "$password" not in line
            assert "$PfxBase64" not in line


def test_signing_docs_and_security_docs_describe_real_requirements():
    for name in ("INSTALL.md", "SECURITY.md", "SIGNING.md"):
        assert (ROOT / "docs" / name).is_file(), f"missing docs/{name}"
    signing = (ROOT / "docs" / "SIGNING.md").read_text(encoding="utf-8").lower()
    assert "publicly trusted" in signing
    assert "does not" in signing or "cannot" in signing
    assert "smart app control" in signing
    assert "pfx" in signing


def test_gitignore_blocks_signing_material_and_build_outputs():
    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    for pattern in ("/release/", "*.pfx", "*.p12", "*.pem", "*.key", "dist/", "build/"):
        assert pattern in gitignore


# --------------------------------------------------------------------------- CI workflow
def _workflow_text() -> str:
    return (ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")


def test_workflow_runs_offline_tests_then_builds_and_verifies_before_release():
    text = _workflow_text()
    assert "name: tests" in text
    assert "actions/checkout@v7" in text
    assert "actions/setup-python@v7" in text
    assert "actions/upload-artifact@v7" in text
    assert "actions/download-artifact@v8" in text
    assert 'python-version: "3.12"' in text
    assert "pull_request_target" not in text

    jobs = ["offline-tests:", "build-package:", "verify-installed:", "publish-release:"]
    positions = [text.index(f"\n  {job}") for job in jobs]
    assert positions == sorted(positions)
    assert "needs: offline-tests" in text
    assert "needs: build-package" in text
    assert "needs: [build-package, verify-installed]" in text
    assert "if: startsWith(github.ref, 'refs/tags/v')" in text
    assert "python scripts/build_release.py" in text
    assert "scripts\\verify_installed_lifecycle.ps1" in text
    assert "ALL INSTALLED LIFECYCLE CHECKS PASSED" in text
    assert "gh release create" in text
    assert "gh release upload" in text
    assert 'cmd /c "gh release view' in text
    assert "*> $null" not in text
    assert "--clobber" in text
    assert "SHA256SUMS.txt" in text
    # workflow-level permissions stay read-only; only publish-release gets write.
    top = text.split("jobs:")[0]
    assert "contents: read" in top
    assert "contents: write" not in top
    publish = text.split("publish-release:")[1]
    assert "contents: write" in publish


def test_workflow_signing_secrets_are_optional_and_never_hardcoded():
    text = _workflow_text()
    assert "secrets.DESKBUDDY_SIGNING_PFX_BASE64" in text
    assert "secrets.DESKBUDDY_SIGNING_PFX_PASSWORD" in text
    assert "secrets.DESKBUDDY_SIGNING_CERT_THUMBPRINT" in text
    # No certificate material may be embedded in the workflow.
    assert "BEGIN CERTIFICATE" not in text
    assert "MIIK" not in text  # common PFX base64 prefix guard


# --------------------------------------------------------------------------- PowerShell syntax
def _assert_powershell_parses(path: Path) -> None:
    command = (
        "$tokens=$null; $errors=$null; "
        f"[System.Management.Automation.Language.Parser]::ParseFile('{str(path)}', [ref]$tokens, [ref]$errors) | Out-Null; "
        "if ($errors.Count -gt 0) { $errors | ForEach-Object { Write-Error $_.Message }; exit 1 }"
    )
    completed = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    assert completed.returncode == 0, completed.stderr or completed.stdout


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell parsing test requires Windows PowerShell")
@pytest.mark.parametrize("script_name", ["sign_windows.ps1", "verify_installed_lifecycle.ps1"])
def test_powershell_release_scripts_parse(script_name: str):
    path = SCRIPTS / script_name
    assert path.is_file()
    _assert_powershell_parses(path)


def test_lifecycle_script_checks_key_behaviours_and_preserves_data():
    text = (SCRIPTS / "verify_installed_lifecycle.ps1").read_text(encoding="utf-8")
    for marker in (
        "ALL INSTALLED LIFECYCLE CHECKS PASSED",
        "Reset-TestEnvironment",
        "LegacyInstallerPath",
        "Invoke-SmokeRun",
        "Single-instance test",
        "Installed Apps DisplayName",
        "uninstall preserved %LOCALAPPDATA%\\DeskBuddy",
        "upgrade preserved settings/report data marker",
        "first launch keeps monitoring disabled",
        "Reinstall without optional tasks",
    ):
        assert marker in text, f"lifecycle verification marker missing: {marker}"
    # Set-StrictMode throws when a missing Run value is accessed as a property;
    # the verifier must read it through its null-safe helper.
    assert "function Get-DeskBuddyRunValue" in text
    assert ").DeskBuddy" not in text
    # The verifier must never delete the user data directory without reinstalling the app.
    assert "Remove-Item -LiteralPath $path -Recurse -Force" in text
