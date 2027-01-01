"""Build, optionally sign, package and validate DeskBuddy Windows releases.

Run from the project root:

    python scripts/build_release.py

Signing is automatic when one of these is set:
  DESKBUDDY_SIGNING_CERT_THUMBPRINT
  DESKBUDDY_SIGNING_PFX_BASE64 (+ DESKBUDDY_SIGNING_PFX_PASSWORD)
  DESKBUDDY_SIGNING_PFX_PATH   (+ DESKBUDDY_SIGNING_PFX_PASSWORD)

If no signing variables are set, the build is explicitly marked UNSIGNED in
build-info.json and RELEASE_NOTES.md; it never claims an unsigned file is signed.
Outputs go to ``release/v<version>/`` and are ignored by Git.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import platform
import shutil
import subprocess
import sys
import zipfile
from datetime import datetime, timezone
from importlib import metadata as importlib_metadata
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from release_common import artifact_names, sha256_file, version_metadata  # noqa: E402
from validate_artifacts import ValidationError, validate_artifacts, windows_file_details  # noqa: E402

PORTABLE_EXTRA_DOCS = [
    "README.md",
    "docs/INSTALL.md",
    "docs/CONFIGURATION.md",
    "docs/TROUBLESHOOTING.md",
    "docs/SECURITY.md",
    "docs/SIGNING.md",
]


def _quote_ps(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def signing_configured() -> bool:
    return any(
        (os.environ.get(name) or "").strip()
        for name in (
            "DESKBUDDY_SIGNING_CERT_THUMBPRINT",
            "DESKBUDDY_SIGNING_PFX_BASE64",
            "DESKBUDDY_SIGNING_PFX_PATH",
        )
    )


def find_iscc() -> Path:
    candidates: list[Path] = []
    env_path = (os.environ.get("DESKBUDDY_ISCC_PATH") or os.environ.get("ISCC_PATH") or "").strip()
    if env_path:
        candidates.append(Path(env_path))
    on_path = shutil.which("iscc") or shutil.which("ISCC.exe")
    if on_path:
        candidates.append(Path(on_path))
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        candidates.append(Path(local_app_data) / "Programs" / "Inno Setup 6" / "ISCC.exe")
    for root in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")):
        if root:
            candidates.append(Path(root) / "Inno Setup 6" / "ISCC.exe")
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise RuntimeError(
        "Inno Setup 6 (ISCC.exe) was not found. Install it or set DESKBUDDY_ISCC_PATH."
    )


def inno_setup_version(iscc: Path) -> str:
    """Return the Inno Setup compiler version.

    ISCC.exe itself ships with FileVersion 0.0.0.0 on some releases, so fall
    back to the Inno Setup uninstall registration and then the bundled
    unins000.exe ProductVersion.
    """
    try:
        version = str(windows_file_details(iscc).get("file_version") or "").strip()
        if version and not version.startswith("0.0.0"):
            return version
    except Exception:
        pass
    try:
        import winreg

        views = [winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY]
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            for view in views:
                try:
                    root = winreg.OpenKey(
                        hive,
                        r"Software\Microsoft\Windows\CurrentVersion\Uninstall",
                        0,
                        winreg.KEY_READ | view,
                    )
                except OSError:
                    continue
                with root:
                    index = 0
                    while True:
                        try:
                            name = winreg.EnumKey(root, index)
                        except OSError:
                            break
                        index += 1
                        if "inno setup" not in name.lower():
                            continue
                        try:
                            with winreg.OpenKey(root, name) as sub:
                                display_name, _ = winreg.QueryValueEx(sub, "DisplayName")
                                display_version, _ = winreg.QueryValueEx(sub, "DisplayVersion")
                        except OSError:
                            continue
                        if "inno setup" in str(display_name).lower() and str(display_version).strip():
                            return str(display_version).strip()
    except Exception:
        pass
    try:
        sibling = iscc.parent / "unins000.exe"
        version = str(windows_file_details(sibling).get("product_version") or "").strip()
        if version and not version.startswith("0.0.0"):
            return version
    except Exception:
        pass
    return "unknown"


def _run(command: list[str], *, cwd: Path = ROOT, env: dict[str, str] | None = None, timeout: int = 2400) -> None:
    print("+", " ".join(str(c) for c in command[:4]), "..." if len(command) > 4 else "", flush=True)
    subprocess.run(command, cwd=str(cwd), env=env, check=True, timeout=timeout)


def git_info() -> dict[str, Any]:
    def _git(*args: str) -> str:
        try:
            done = subprocess.run(
                ["git", *args], cwd=str(ROOT), capture_output=True, text=True, timeout=30
            )
            return done.stdout.strip() if done.returncode == 0 else ""
        except Exception:
            return ""

    commit = _git("rev-parse", "HEAD")
    status = _git("status", "--porcelain")
    return {
        "commit": commit or None,
        "branch": _git("rev-parse", "--abbrev-ref", "HEAD") or None,
        "describe": _git("describe", "--tags", "--always", "--dirty") or None,
        "dirty": bool(status) if commit else None,
    }


def sign_paths(paths: list[Path]) -> None:
    if not paths:
        raise RuntimeError("No files supplied to signing step")
    if sys.platform != "win32":
        raise RuntimeError("Windows Authenticode signing is only supported on Windows")
    script = SCRIPTS / "sign_windows.ps1"
    if not script.is_file():
        raise RuntimeError(f"Signing script missing: {script}")
    # Use one PowerShell invocation so a PFX is imported once for all files.
    ps = f"& {_quote_ps(str(script))} -Paths @(" + ", ".join(_quote_ps(str(p)) for p in paths) + ")"
    encoded = base64.b64encode(ps.encode("utf-16le")).decode("ascii")
    _run(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-EncodedCommand",
            encoded,
        ],
        env=os.environ.copy(),
        timeout=900,
    )


def build_portable_zip(dist_dir: Path, zip_path: Path) -> None:
    """Create the portable archive containing the signed/built app plus docs."""
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    if zip_path.exists():
        zip_path.unlink()
    files: list[tuple[Path, str]] = []
    for path in sorted(dist_dir.rglob("*")):
        if path.is_file():
            files.append((path, "DeskBuddy/" + path.relative_to(dist_dir).as_posix()))
    for relative in PORTABLE_EXTRA_DOCS:
        source = ROOT / relative
        if not source.is_file():
            raise RuntimeError(f"Missing documentation file for portable ZIP: {relative}")
        files.append((source, "DeskBuddy/" + relative))
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for source, arcname in files:
            zf.write(source, arcname)
    print(f"Portable ZIP: {zip_path} ({zip_path.stat().st_size} bytes, {len(files)} files)", flush=True)


def _package_versions() -> dict[str, str]:
    versions: dict[str, str] = {}
    for package in ("PySide6-Essentials", "pyinstaller", "keyring", "pydantic"):
        try:
            versions[package] = importlib_metadata.version(package)
        except Exception:
            versions[package] = "unknown"
    return versions


def write_checksums(release_dir: Path, info: dict[str, Any]) -> None:
    lines = [
        f"{info['artifacts']['installer']['sha256']}  {info['artifacts']['installer']['filename']}",
        f"{info['artifacts']['portable_zip']['sha256']}  {info['artifacts']['portable_zip']['filename']}",
    ]
    (release_dir / "SHA256SUMS.txt").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def render_release_notes(info: dict[str, Any]) -> str:
    version = info["version"]
    artifacts = info["artifacts"]
    signed = info["expected_signing"] == "signed"
    app_sig = info["app_exe"].get("signature_status") or info["app_exe"]["version_info"].get("signature_status")
    setup_sig = info["artifacts"]["installer"]["version_info"].get("signature_status")
    inner_sig = info["portable_inner_exe"].get("signature_status")
    lines: list[str] = []
    lines.append(f"# DeskBuddy {version}")
    lines.append("")
    lines.append("Private, local-first AI desktop companion for Windows 11 x64.")
    lines.append("")
    if signed:
        lines.append("## Signing status: SIGNED")
        lines.append("")
        lines.append(
            "Authenticode signatures were applied with SHA-256 file digests and RFC 3161 timestamping, "
            "then verified with `signtool verify /pa /all`."
        )
        lines.append("")
        lines.append(f"- App EXE (`DeskBuddy.exe`): **{app_sig}**, signer `{info['app_exe']['version_info'].get('signer_subject')}`")
        lines.append(f"- Portable ZIP inner EXE: **{inner_sig}**")
        lines.append(f"- Installer: **{setup_sig}**, signer `{info['artifacts']['installer']['version_info'].get('signer_subject')}`")
        lines.append("")
        lines.append(
            "A valid signature improves trust, but a newly released signed app can still show a SmartScreen "
            "reputation prompt; no certificate guarantees instant Smart App Control/SmartScreen acceptance."
        )
    else:
        lines.append("## Signing status: UNSIGNED")
        lines.append("")
        lines.append(
            "No publicly trusted code-signing certificate was configured for this build. These artifacts are "
            "**unsigned** and are reported as `NotSigned` by Windows. On a PC with **Smart App Control / "
            "Application Control enforced**, Windows can block them with *An Application Control policy has "
            "blocked this file*. No Windows security setting was disabled, bypassed or excluded."
        )
        lines.append("")
        lines.append(
            "The supported fix is a publicly trusted code-signing certificate supplied by the project owner. "
            "The signing pipeline is implemented and documented in `docs/SIGNING.md`; once the certificate is "
            "supplied via CI secrets or a certificate installed in the Windows certificate store, rebuild and "
            "verify with `Get-AuthenticodeSignature` / `signtool verify /pa /all`."
        )
    lines.append("")
    lines.append("## Downloads")
    lines.append("")
    lines.append("| File | Size | SHA-256 |")
    lines.append("| --- | ---: | --- |")
    lines.append(
        f"| `{artifacts['installer']['filename']}` | {artifacts['installer']['size_bytes']:,} bytes | `{artifacts['installer']['sha256']}` |"
    )
    lines.append(
        f"| `{artifacts['portable_zip']['filename']}` | {artifacts['portable_zip']['size_bytes']:,} bytes | `{artifacts['portable_zip']['sha256']}` |"
    )
    lines.append("")
    lines.append(f"Portable ZIP inner `DeskBuddy/DeskBuddy.exe` SHA-256: `{info['portable_inner_exe']['sha256']}`")
    lines.append("")
    lines.append("The same hashes are in `SHA256SUMS.txt`; detailed build and signature verification data is in `build-info.json`.")
    lines.append("")
    lines.append("## What changed in 1.0.1")
    lines.append("")
    lines.append(
        "- Installer now performs a standard per-machine Windows x64 install in `C:\\Program Files\\DeskBuddy`, "
        "registers in Installed Apps, creates the Start Menu shortcut, optional desktop shortcut and optional per-user startup entry."
    )
    lines.append(
        "- Upgrading from 1.0.0 cleanly removes the old per-user `%LOCALAPPDATA%\\Programs\\DeskBuddy` install and "
        "keeps user data in `%LOCALAPPDATA%\\DeskBuddy`."
    )
    lines.append(
        "- Uninstaller removes binaries, shortcuts and registration, removes startup only when it points to the "
        "uninstalling copy, and never deletes personal data automatically."
    )
    lines.append(
        "- Custom Windows manifest (asInvoker, PerMonitorV2 DPI awareness, longPathAware, Windows 10/11 compatibility, Common Controls 6) and updated version/publisher metadata for 1.0.1."
    )
    lines.append(
        "- Windowed frozen EXE no longer crashes when Windows gives it no `stdout`/`stderr` for CLI flags; added a "
        "`--smoke-test` diagnostics mode for automated packaged-app checks."
    )
    lines.append(
        "- Ollama servers started by DeskBuddy are now tracked and stopped with their process tree on clean exit; "
        "a server the user started is left running. Installer/detected startup settings are reconciled on launch."
    )
    lines.append(
        "- Added Authenticode signing pipeline (SHA-256 + RFC 3161 timestamp, verify `/pa /all`), release build/validation "
        "scripts, expanded GitHub Actions pipeline and installed-lifecycle verification script."
    )
    lines.append("")
    lines.append("## Verification summary")
    lines.append("")
    lines.append(f"- Static artifact validation: **PASSED** ({info['validation']['checks_passed']} checks) — version metadata, manifest markers, bundled templates/assets/keyring metadata, ZIP integrity, inner EXE match, installer metadata, signature status.")
    lines.append(f"- App EXE signature check: `{app_sig}`; installer signature check: `{setup_sig}`; portable inner EXE signature check: `{inner_sig}`.")
    lines.append(
        "- Installed lifecycle verification (silent install, shortcuts, Installed Apps, packaged EXE smoke run, single-instance, uninstall/data preservation, upgrade from 1.0.0) is performed separately by `scripts/verify_installed_lifecycle.ps1`. In CI it runs on the clean GitHub-hosted Windows runner and writes `lifecycle-verification.txt`; a local build without that file has not run installed-lifecycle verification locally."
    )
    lines.append("- Offline pytest suite is run separately before packaging in CI (see the workflow run and `docs/TESTING.md`).")
    lines.append("")
    lines.append("## Install")
    lines.append("")
    lines.append("1. Verify the SHA-256 against `SHA256SUMS.txt`.")
    lines.append("2. Run `DeskBuddy-Setup-1.0.1.exe` (administrator permission is requested for `Program Files`).")
    lines.append("3. Choose optional desktop shortcut and startup task; finish and launch DeskBuddy.")
    lines.append("4. First run captures nothing until you complete onboarding and enable monitoring. Local AI requires separately installed Ollama and an explicitly approved model download.")
    lines.append("5. Uninstall via Windows Settings → Apps → Installed apps; personal data in `%LOCALAPPDATA%\\DeskBuddy` is preserved by design.")
    lines.append("")
    lines.append("Full guide: `docs/INSTALL.md`. Security/signing details: `docs/SECURITY.md` and `docs/SIGNING.md`.")
    lines.append("")
    lines.append("## Build details")
    lines.append("")
    commit = info.get("git", {}).get("commit")
    lines.append(f"- Version: `{version}`")
    lines.append(f"- Built (UTC): `{info.get('build_utc')}`")
    lines.append(f"- Git commit: `{commit}`" + (" (working tree had uncommitted changes)" if info.get("git", {}).get("dirty") else ""))
    lines.append(f"- Python: `{info.get('python')}`; PyInstaller: `{info.get('package_versions', {}).get('pyinstaller')}`; Inno Setup: `{info.get('inno_setup_version')}`")
    lines.append("- Build info: `build-info.json`")
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", default=None, help="Expected app version (must match project metadata)")
    args = parser.parse_args(argv)

    if sys.platform != "win32":
        print("DeskBuddy Windows packages must be built on Windows.", file=sys.stderr)
        return 2

    version = version_metadata()["app.__version__"]
    if args.version and args.version != version:
        print(f"Version mismatch: --version {args.version} != project version {version}", file=sys.stderr)
        return 2
    names = artifact_names(version)
    release_dir = ROOT / "release" / f"v{version}"
    dist_dir = ROOT / "dist" / "DeskBuddy"
    setup_output = ROOT / "installer" / "output" / names["setup"]
    zip_path = release_dir / names["portable_zip"]

    print(f"Building DeskBuddy {version} release", flush=True)
    print(f"  release dir: {release_dir}", flush=True)
    print(f"  signing configured: {signing_configured()}", flush=True)

    # Start clean so stale artifacts can never be mistaken for this build.
    for stale in (ROOT / "build" / "DeskBuddy", dist_dir):
        if stale.exists():
            shutil.rmtree(stale)
    if setup_output.exists():
        setup_output.unlink()
    if release_dir.exists():
        shutil.rmtree(release_dir)
    release_dir.mkdir(parents=True, exist_ok=True)

    # 1. PyInstaller app build -------------------------------------------------
    _run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "DeskBuddy.spec"])
    if not (dist_dir / "DeskBuddy.exe").is_file():
        raise RuntimeError("PyInstaller did not produce dist/DeskBuddy/DeskBuddy.exe")

    # 2. Sign app executable(s) BEFORE creating ZIP / installer ----------------
    signing_enabled = signing_configured()
    expected_signing = "signed" if signing_enabled else "unsigned"
    if signing_enabled:
        app_exes = sorted(p for p in dist_dir.rglob("*.exe") if p.is_file())
        print(f"Signing app executable(s): {[str(p.relative_to(ROOT)) for p in app_exes]}", flush=True)
        sign_paths(app_exes)
    else:
        print("SIGNING: no certificate secrets configured -> building UNSIGNED artifacts (documented, not hidden).", flush=True)

    # 3. Portable ZIP containing the signed/built app --------------------------
    build_portable_zip(dist_dir, zip_path)

    # 4. Inno Setup installer (bundles dist/DeskBuddy) --------------------------
    iscc = find_iscc()
    print(f"ISCC: {iscc}", flush=True)
    _run([str(iscc), str(ROOT / "installer" / "DeskBuddy.iss")])
    if not setup_output.is_file():
        raise RuntimeError(f"Inno Setup did not produce {setup_output}")
    setup_path = release_dir / names["setup"]
    shutil.copy2(setup_output, setup_path)

    # 5. Sign installer AFTER compilation --------------------------------------
    if signing_enabled:
        sign_paths([setup_path])
    else:
        # Make sure a stale signature can never survive a copy.
        pass

    # 6. Validate generated artifacts (metadata, resources, ZIP, signatures) ---
    try:
        info = validate_artifacts(
            release_dir,
            dist_dir,
            expected_version=version,
            expected_signing=expected_signing,
        )
    except ValidationError as exc:
        print(f"VALIDATION FAILED: {exc}", file=sys.stderr)
        return 1

    info["build_utc"] = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    info["git"] = git_info()
    info["package_versions"] = _package_versions()
    info["inno_setup_version"] = inno_setup_version(iscc)
    info["signing"] = {
        "configured": signing_enabled,
        "expected": expected_signing,
        "signing_status": info["app_exe"]["version_info"].get("signature_status"),
        "signer_subject": info["app_exe"]["version_info"].get("signer_subject"),
        "signer_thumbprint": info["app_exe"]["version_info"].get("signer_thumbprint"),
        "installer_status": info["artifacts"]["installer"]["version_info"].get("signature_status"),
        "portable_inner_exe_status": info["portable_inner_exe"].get("signature_status"),
        "timestamp_subject": info["app_exe"]["version_info"].get("timestamp_subject"),
    }

    (release_dir / names["build_info"]).write_text(json.dumps(info, indent=2), encoding="utf-8", newline="\n")
    write_checksums(release_dir, info)
    (release_dir / names["release_notes"]).write_text(render_release_notes(info), encoding="utf-8", newline="\n")

    print("")
    print(f"RELEASE READY: DeskBuddy {version} ({expected_signing})")
    print(f"  installer    : {setup_path}")
    print(f"  sha256       : {info['artifacts']['installer']['sha256']}")
    print(f"  portable zip : {zip_path}")
    print(f"  sha256       : {info['artifacts']['portable_zip']['sha256']}")
    print(f"  checksums    : {release_dir / names['checksums']}")
    print(f"  build info   : {release_dir / names['build_info']}")
    print(f"  release notes: {release_dir / names['release_notes']}")
    gh_output = os.environ.get("GITHUB_OUTPUT")
    if gh_output:
        with open(gh_output, "a", encoding="utf-8") as handle:
            handle.write(f"signing_status={expected_signing}\n")
            handle.write(f"version={version}\n")
            handle.write(f"release_dir=release/v{version}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
