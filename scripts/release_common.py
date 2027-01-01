"""Shared version, naming and hashing helpers for the DeskBuddy release tooling."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read_app_version() -> str:
    init = (ROOT / "app" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'^__version__\s*=\s*"([^"]+)"', init, re.MULTILINE)
    if not match:
        raise ValueError("Could not read __version__ from app/__init__.py")
    return match.group(1)


def _version_tuple(value: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", value))


def _normalize_four_part(value: tuple[int, ...]) -> str:
    values = list(value[:4])
    while len(values) < 4:
        values.append(0)
    return ".".join(str(v) for v in values)


def version_metadata() -> dict[str, str]:
    """Collect all authoritative version declarations and normalise them."""
    version = read_app_version()
    expected4 = _normalize_four_part(tuple(int(x) for x in version.split(".")))

    version_info_text = (ROOT / "packaging" / "version_info.txt").read_text(encoding="utf-8")
    filevers = re.search(r"filevers=\((\d+),\s*(\d+),\s*(\d+),\s*(\d+)\)", version_info_text)
    prodvers = re.search(r"prodvers=\((\d+),\s*(\d+),\s*(\d+),\s*(\d+)\)", version_info_text)
    if not filevers or not prodvers:
        raise ValueError("Could not read filevers/prodvers from packaging/version_info.txt")
    vi_file4 = ".".join(filevers.groups())
    vi_prod4 = ".".join(prodvers.groups())
    vi_file_text = re.search(r"StringStruct\(u'FileVersion',\s*u'([^']+)'\)", version_info_text)
    vi_prod_text = re.search(r"StringStruct\(u'ProductVersion',\s*u'([^']+)'\)", version_info_text)
    if not vi_file_text or not vi_prod_text:
        raise ValueError("Could not read FileVersion/ProductVersion strings from packaging/version_info.txt")

    manifest_text = (ROOT / "packaging" / "DeskBuddy.manifest").read_text(encoding="utf-8")
    # Match the assemblyIdentity version specifically (not the XML declaration's version="1.0").
    manifest_match = re.search(
        r"<assemblyIdentity\b[^>]*\bversion=\"([^\"]+)\"", manifest_text, re.DOTALL
    )
    if not manifest_match:
        raise ValueError("Could not read assemblyIdentity version from packaging/DeskBuddy.manifest")

    iss_text = (ROOT / "installer" / "DeskBuddy.iss").read_text(encoding="utf-8")
    iss_version = re.search(r'^#define\s+MyAppVersion\s+"([^"]+)"', iss_text, re.MULTILINE)
    iss_file4 = re.search(r"^VersionInfoVersion=(\d+\.\d+\.\d+\.\d+)", iss_text, re.MULTILINE)
    iss_prod4 = re.search(r"^VersionInfoProductVersion=(\d+\.\d+\.\d+\.\d+)", iss_text, re.MULTILINE)
    iss_text_version = re.search(r"^VersionInfoProductTextVersion=([^\r\n]+)", iss_text, re.MULTILINE)
    if not iss_version or not iss_file4 or not iss_prod4 or not iss_text_version:
        raise ValueError("Could not read version directives from installer/DeskBuddy.iss")
    # The installer may reference the Inno preprocessor define instead of a literal.
    iss_product_text = iss_text_version.group(1).strip().replace(
        "{#MyAppVersion}", iss_version.group(1).strip()
    )

    values = {
        "app.__version__": version,
        "version_info.filevers": vi_file4,
        "version_info.prodvers": vi_prod4,
        "version_info.FileVersion": vi_file_text.group(1),
        "version_info.ProductVersion": vi_prod_text.group(1),
        "manifest.assemblyIdentity": manifest_match.group(1),
        "installer.MyAppVersion": iss_version.group(1),
        "installer.VersionInfoVersion": iss_file4.group(1),
        "installer.VersionInfoProductVersion": iss_prod4.group(1),
        "installer.VersionInfoProductTextVersion": iss_product_text,
    }

    numeric_values = {
        "app.__version__": _normalize_four_part(_version_tuple(version)),
        "version_info.filevers": vi_file4,
        "version_info.prodvers": vi_prod4,
        "version_info.FileVersion": _normalize_four_part(_version_tuple(vi_file_text.group(1))),
        "version_info.ProductVersion": _normalize_four_part(_version_tuple(vi_prod_text.group(1))),
        "manifest.assemblyIdentity": _normalize_four_part(_version_tuple(manifest_match.group(1))),
        "installer.MyAppVersion": _normalize_four_part(_version_tuple(iss_version.group(1))),
        "installer.VersionInfoVersion": iss_file4.group(1),
        "installer.VersionInfoProductVersion": iss_prod4.group(1),
        "installer.VersionInfoProductTextVersion": _normalize_four_part(
            _version_tuple(iss_product_text)
        ),
    }
    mismatched = {key: value for key, value in numeric_values.items() if value != expected4}
    if mismatched:
        raise ValueError(
            f"Version metadata is inconsistent; expected numeric {expected4}: {mismatched}"
        )
    return values


def artifact_names(version: str) -> dict[str, str]:
    return {
        "setup": f"DeskBuddy-Setup-{version}.exe",
        "portable_zip": f"DeskBuddy-{version}-windows-x64-portable.zip",
        "checksums": "SHA256SUMS.txt",
        "build_info": "build-info.json",
        "release_notes": "RELEASE_NOTES.md",
    }


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
