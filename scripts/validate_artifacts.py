"""Validate packaged DeskBuddy release artifacts.

This is intentionally separate from the pytest suite: it checks the actual
PyInstaller output, portable ZIP and Inno Setup installer in ``release/vX``.
It fails on wrong version metadata, missing bundled resources, ZIP corruption,
or a signature state that does not match the expected signing status.
"""

from __future__ import annotations

import argparse
import base64
import json
import platform
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from release_common import artifact_names, sha256_file, version_metadata  # noqa: E402


class ValidationError(RuntimeError):
    pass


def _ps_json(script: str) -> Any:
    """Run a short PowerShell snippet and parse its JSON output."""
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    completed = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-EncodedCommand",
            encoded,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    if completed.returncode != 0:
        raise ValidationError(
            f"PowerShell helper failed ({completed.returncode}): {completed.stderr.strip() or completed.stdout.strip()}"
        )
    text = completed.stdout.strip().lstrip("\ufeff")
    if not text:
        raise ValidationError("PowerShell helper returned no output")
    return json.loads(text)


def _quote_ps(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def windows_file_details(path: Path) -> dict[str, Any]:
    """Read version info and Authenticode status for a Windows PE file."""
    script = f"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$p = {_quote_ps(str(path))}
$item = Get-Item -LiteralPath $p
$v = $item.VersionInfo
$sig = Get-AuthenticodeSignature -LiteralPath $p
# Inno Setup pads fixed-width version resources with trailing spaces; strip them.
$out = [ordered]@{{
  file_version = ([string]$v.FileVersion).Trim()
  product_version = ([string]$v.ProductVersion).Trim()
  file_description = ([string]$v.FileDescription).Trim()
  product_name = ([string]$v.ProductName).Trim()
  company_name = ([string]$v.CompanyName).Trim()
  legal_copyright = ([string]$v.LegalCopyright).Trim()
  original_filename = ([string]$v.OriginalFilename).Trim()
  internal_name = ([string]$v.InternalName).Trim()
  signature_status = [string]$sig.Status
  signature_message = [string]$sig.StatusMessage
  signer_subject = if ($sig.SignerCertificate) {{ [string]$sig.SignerCertificate.Subject }} else {{ $null }}
  signer_thumbprint = if ($sig.SignerCertificate) {{ [string]$sig.SignerCertificate.Thumbprint }} else {{ $null }}
  timestamp_subject = if ($sig.TimeStamperCertificate) {{ [string]$sig.TimeStamperCertificate.Subject }} else {{ $null }}
}}
$out | ConvertTo-Json -Compress -Depth 4
"""
    return _ps_json(script)


def _check(condition: bool, message: str, checks: list[str]) -> None:
    if not condition:
        raise ValidationError(message)
    checks.append(message)


def _signature_ok(details: dict[str, Any], expected: str) -> tuple[bool, str]:
    status = str(details.get("signature_status") or "")
    if expected == "unsigned":
        return status == "NotSigned", f"expected NotSigned, got {status or 'unknown'}"
    if expected == "signed":
        if status != "Valid":
            return False, f"expected Valid signature, got {status or 'unknown'}"
        if not details.get("signer_subject"):
            return False, "missing signer certificate subject"
        if not details.get("timestamp_subject"):
            return False, "missing timestamp countersignature"
        return True, "Valid signed and timestamped"
    raise ValidationError(f"Unsupported expected signing status: {expected}")


def validate_artifacts(
    release_dir: Path,
    dist_dir: Path,
    expected_version: str | None = None,
    expected_signing: str = "unsigned",
) -> dict[str, Any]:
    """Validate the built EXE, portable ZIP and installer; return build metadata."""
    release_dir = Path(release_dir).resolve()
    dist_dir = Path(dist_dir).resolve()
    if expected_signing not in {"signed", "unsigned"}:
        raise ValidationError("expected_signing must be 'signed' or 'unsigned'")

    metadata = version_metadata()
    version = metadata["app.__version__"]
    if expected_version and version != expected_version:
        raise ValidationError(f"Requested version {expected_version} != project version {version}")
    names = artifact_names(version)
    setup_path = release_dir / names["setup"]
    zip_path = release_dir / names["portable_zip"]
    checks: list[str] = []

    _check(setup_path.is_file(), f"installer exists: {names['setup']}", checks)
    _check(zip_path.is_file(), f"portable zip exists: {names['portable_zip']}", checks)
    _check((dist_dir / "DeskBuddy.exe").is_file(), "dist/DeskBuddy/DeskBuddy.exe exists", checks)

    # --- dist tree and bundled resources ---------------------------------
    internal = dist_dir / "_internal"
    required_internal = [
        internal / "app" / "reports" / "templates" / "report.html.j2",
        internal / "app" / "reports" / "templates" / "report.txt.j2",
        internal / "assets" / "deskbuddy.ico",
        internal / "assets" / "deskbuddy.png",
        internal / "assets" / "tray.png",
    ]
    for item in required_internal:
        _check(item.is_file() and item.stat().st_size > 0, f"bundled resource: {item.relative_to(dist_dir)}", checks)
    dist_info_names = [p.name.lower() for p in internal.iterdir() if p.is_dir()] if internal.is_dir() else []
    _check(any(n.startswith("keyring-") and n.endswith(".dist-info") for n in dist_info_names), "keyring package metadata bundled", checks)
    for package in ("jaraco.classes", "jaraco.context", "jaraco.functools"):
        # Wheel metadata directory names may keep dots or normalise them to underscores.
        prefixes = (package.lower(), package.replace(".", "_").lower())
        _check(
            any(
                n.startswith(prefix + "-") and n.endswith(".dist-info")
                for prefix in prefixes
                for n in dist_info_names
            ),
            f"{package} metadata bundled",
            checks,
        )

    # --- app EXE metadata, manifest markers and signature ----------------
    app_exe = dist_dir / "DeskBuddy.exe"
    app_details = windows_file_details(app_exe)
    file_version = app_details.get("file_version") or ""
    product_version = app_details.get("product_version") or ""
    _check(file_version.startswith(version), f"app FileVersion {file_version!r} matches {version}", checks)
    _check(product_version.startswith(version), f"app ProductVersion {product_version!r} matches {version}", checks)
    _check((app_details.get("product_name") or "") == "DeskBuddy", "app ProductName is DeskBuddy", checks)
    _check((app_details.get("company_name") or "") == "DeskBuddy", "app CompanyName is DeskBuddy", checks)
    _check((app_details.get("original_filename") or "") == "DeskBuddy.exe", "app OriginalFilename is DeskBuddy.exe", checks)
    _check("DeskBuddy" in (app_details.get("file_description") or ""), "app FileDescription mentions DeskBuddy", checks)

    pe_bytes = app_exe.read_bytes()
    for marker in (
        b'level="asInvoker"',
        b"PerMonitorV2",
        b"longPathAware",
        b"8e0f7a12-bfb3-4fe8-b9a5-48fd50a15a9a",
        b"Microsoft.Windows.Common-Controls",
    ):
        _check(marker in pe_bytes, f"embedded manifest marker: {marker.decode('ascii')}", checks)

    app_ok, app_msg = _signature_ok(app_details, expected_signing)
    _check(app_ok, f"app EXE signature ({expected_signing}): {app_msg}", checks)

    # --- installer metadata and signature --------------------------------
    setup_details = windows_file_details(setup_path)
    setup_file_version = setup_details.get("file_version") or ""
    setup_product_version = setup_details.get("product_version") or ""
    _check(setup_file_version.startswith(version), f"installer FileVersion {setup_file_version!r} matches {version}", checks)
    _check(setup_product_version.startswith(version), f"installer ProductVersion {setup_product_version!r} matches {version}", checks)
    _check((setup_details.get("product_name") or "") == "DeskBuddy", "installer ProductName is DeskBuddy", checks)
    _check((setup_details.get("company_name") or "") == "DeskBuddy", "installer CompanyName is DeskBuddy", checks)
    _check((setup_details.get("file_description") or "") == "DeskBuddy Setup", "installer FileDescription is DeskBuddy Setup", checks)
    _check((setup_details.get("original_filename") or "") == names["setup"], "installer OriginalFilename matches file name", checks)
    setup_ok, setup_msg = _signature_ok(setup_details, expected_signing)
    _check(setup_ok, f"installer signature ({expected_signing}): {setup_msg}", checks)

    # --- portable ZIP integrity, layout and inner EXE ---------------------
    dist_app_hash = sha256_file(app_exe)
    with zipfile.ZipFile(zip_path) as zf:
        bad = zf.testzip()
        _check(bad is None, "portable ZIP passes CRC test", checks)
        names_in_zip = zf.namelist()
        _check("DeskBuddy/DeskBuddy.exe" in names_in_zip, "portable ZIP contains DeskBuddy/DeskBuddy.exe", checks)
        _check("DeskBuddy/README.md" in names_in_zip, "portable ZIP contains README.md", checks)
        _check("DeskBuddy/docs/INSTALL.md" in names_in_zip, "portable ZIP contains docs/INSTALL.md", checks)
        _check("DeskBuddy/_internal/app/reports/templates/report.html.j2" in names_in_zip, "portable ZIP contains report template", checks)
        unsafe = [n for n in names_in_zip if not n.startswith("DeskBuddy/") or ".." in n.replace("\\", "/").split("/") or n.startswith("/")]
        _check(not unsafe, f"portable ZIP entries are relative and under DeskBuddy/ (unsafe: {unsafe[:3]})", checks)
        _check(len(names_in_zip) >= 300, f"portable ZIP has full onedir payload ({len(names_in_zip)} entries)", checks)
        zip_inner_hash = sha256_file_from_zip(zf, "DeskBuddy/DeskBuddy.exe")
    _check(zip_inner_hash == dist_app_hash, "portable ZIP DeskBuddy.exe matches signed/built dist EXE", checks)

    with tempfile.TemporaryDirectory(prefix="deskbuddy-validate-") as tmp:
        inner_path = Path(tmp) / "DeskBuddy.exe"
        with zipfile.ZipFile(zip_path) as zf:
            inner_path.write_bytes(zf.read("DeskBuddy/DeskBuddy.exe"))
        inner_details = windows_file_details(inner_path)
    inner_ok, inner_msg = _signature_ok(inner_details, expected_signing)
    _check(inner_ok, f"portable ZIP inner EXE signature ({expected_signing}): {inner_msg}", checks)
    _check((inner_details.get("product_version") or "").startswith(version), "portable ZIP inner EXE version matches", checks)

    # --- sizes (sanity, not brittle exact numbers) ------------------------
    _check(app_exe.stat().st_size > 5_000_000, f"app EXE size is plausible ({app_exe.stat().st_size} bytes)", checks)
    _check(zip_path.stat().st_size > 30_000_000, f"portable ZIP size is plausible ({zip_path.stat().st_size} bytes)", checks)
    _check(setup_path.stat().st_size > 20_000_000, f"installer size is plausible ({setup_path.stat().st_size} bytes)", checks)

    missing = [m for m in ("_internal",) if not (dist_dir / m).is_dir()]
    _check(not missing, "PyInstaller _internal folder present", checks)

    return {
        "schema": 1,
        "app": "DeskBuddy",
        "version": version,
        "version_metadata": metadata,
        "platform": platform.platform(),
        "python": platform.python_version(),
        "expected_signing": expected_signing,
        "artifacts": {
            "installer": {
                "filename": names["setup"],
                "size_bytes": setup_path.stat().st_size,
                "sha256": sha256_file(setup_path),
                "version_info": setup_details,
            },
            "portable_zip": {
                "filename": names["portable_zip"],
                "size_bytes": zip_path.stat().st_size,
                "sha256": sha256_file(zip_path),
                "zip_entries": len(names_in_zip),
            },
        },
        "app_exe": {
            "filename": "DeskBuddy.exe",
            "size_bytes": app_exe.stat().st_size,
            "sha256": dist_app_hash,
            "signature_status": app_details.get("signature_status"),
            "version_info": app_details,
        },
        "portable_inner_exe": {
            "path": "DeskBuddy/DeskBuddy.exe",
            "sha256": zip_inner_hash,
            "signature_status": inner_details.get("signature_status"),
            "version_info": inner_details,
        },
        "validation": {
            "passed": True,
            "checks_passed": len(checks),
            "checks": checks,
        },
    }


def sha256_file_from_zip(zf: zipfile.ZipFile, name: str) -> str:
    import hashlib

    digest = hashlib.sha256()
    with zf.open(name) as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release-dir", required=True, type=Path)
    parser.add_argument("--dist-dir", default=ROOT / "dist" / "DeskBuddy", type=Path)
    parser.add_argument("--expected-version", default=None)
    parser.add_argument("--signing-status", choices=["signed", "unsigned"], required=True)
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args(argv)
    try:
        result = validate_artifacts(
            args.release_dir,
            args.dist_dir,
            expected_version=args.expected_version,
            expected_signing=args.signing_status,
        )
    except ValidationError as exc:
        print(f"VALIDATION FAILED: {exc}", file=sys.stderr)
        return 1
    if args.json_out:
        args.json_out.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"VALIDATION PASSED: {result['version']} artifacts, signing={args.signing_status}")
    print(f"  installer : {result['artifacts']['installer']['filename']} ({result['artifacts']['installer']['size_bytes']} bytes)")
    print(f"  sha256    : {result['artifacts']['installer']['sha256']}")
    print(f"  portable  : {result['artifacts']['portable_zip']['filename']} ({result['artifacts']['portable_zip']['size_bytes']} bytes)")
    print(f"  sha256    : {result['artifacts']['portable_zip']['sha256']}")
    print(f"  checks    : {result['validation']['checks_passed']} passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
