# Release process and verification pipeline

DeskBuddy Windows releases are built, validated and (when a publicly trusted
certificate is configured) signed by automated scripts. Release artifacts are
never committed to Git; they are attached to GitHub Releases.

## Version declarations

All version declarations must agree before a build or tag can pass:

| File | Declaration |
| --- | --- |
| `app/__init__.py` | `__version__ = "1.0.1"` |
| `packaging/version_info.txt` | `filevers`/`prodvers` `(1, 0, 1, 0)` and `FileVersion`/`ProductVersion` strings |
| `packaging/DeskBuddy.manifest` | `assemblyIdentity version="1.0.1.0"` |
| `installer/DeskBuddy.iss` | `#define MyAppVersion "1.0.1"`, `VersionInfoVersion=1.0.1.0`, `VersionInfoProductVersion=1.0.1.0`, `VersionInfoProductTextVersion={#MyAppVersion}` |

Check them locally:

```powershell
python scripts\check_version.py
python scripts\check_version.py --tag v1.0.1
```

`tests/test_packaging.py` runs the same consistency check in pytest.

## Local release build

Requirements: Windows 10/11 x64, Python 3.12 with `requirements-dev.txt`,
Inno Setup 6 (`ISCC.exe`; set `DESKBUDDY_ISCC_PATH` if it is not in a standard
location), and `signtool.exe` from the Windows SDK only if signing.

```powershell
python -m pip install -r requirements-dev.txt
python scripts\build_release.py
```

Steps performed, in order:

1. Cleans previous `build\DeskBuddy`, `dist\DeskBuddy`, `installer\output\DeskBuddy-Setup-<version>.exe`
   and `release\v<version>` so stale v1.0.0 artifacts can never be mixed in.
2. Runs PyInstaller with `DeskBuddy.spec` (onedir, windowed, custom manifest,
   version resource, bundled templates/icons/keyring metadata).
3. If signing is configured (`DESKBUDDY_SIGNING_CERT_THUMBPRINT`,
   `DESKBUDDY_SIGNING_PFX_PATH`, or `DESKBUDDY_SIGNING_PFX_BASE64` +
   `DESKBUDDY_SIGNING_PFX_PASSWORD`), signs every app `.exe` with Authenticode
   SHA-256 and RFC 3161 timestamping and verifies with `signtool verify /pa /all`.
   Without those variables, the build is explicitly marked unsigned.
4. Creates the portable ZIP from the built/signed `dist\DeskBuddy` folder plus
   README and docs.
5. Compiles `installer\DeskBuddy.iss` with Inno Setup and copies
   `DeskBuddy-Setup-<version>.exe` to `release\v<version>\`.
6. Signs the installer when signing is configured.
7. Runs `scripts\validate_artifacts.py` against the real files: PE version
   metadata, embedded manifest markers (`asInvoker`, `PerMonitorV2`,
   `longPathAware`, Windows 10/11 compatibility GUID, Common Controls 6),
   bundled resources/keyring metadata, ZIP CRC and layout, ZIP inner EXE hash
   and signature, installer metadata and signature status. A signed expectation
   fails unless every signature status is `Valid` with a timestamp; an unsigned
   expectation fails unless every status is `NotSigned`.
8. Writes `build-info.json` (includes validation checks and signature details),
   `SHA256SUMS.txt` (computed after signing), and `RELEASE_NOTES.md`.

Outputs (all under `release\v<version>\`, ignored by Git):

- `DeskBuddy-Setup-<version>.exe`
- `DeskBuddy-<version>-windows-x64-portable.zip`
- `SHA256SUMS.txt`
- `build-info.json`
- `RELEASE_NOTES.md`

Build the installer alone (after PyInstaller) with:

```powershell
& iscc installer\DeskBuddy.iss
# -> installer\output\DeskBuddy-Setup-1.0.1.exe
```

## Continuous integration (`tests.yml`)

Every push to `main`, pull request and `v*` tag runs the `tests` workflow on
`windows-latest` with Python 3.12:

1. **`offline-tests`** — installs dependencies, runs `scripts/check_version.py`
   and the full offline pytest suite (`python -m pytest -q`). Live Ollama tests
   skip automatically.
2. **`build-package`** (needs `offline-tests`) — checks the tag matches the
   version when triggered by a tag, ensures Inno Setup 6 is installed, runs
   `scripts/build_release.py` (signing only if signing secrets exist), and
   uploads `release\v<version>\` as artifact `deskbuddy-release-<version>`.
3. **`verify-installed`** (needs `build-package`) — downloads the built artifact
   and the published v1.0.0 installer (checking its SHA-256 against
   `3E2F0B4EB676ADD55C52253640AB1D5A80FC02B09D0B9574FD4EC20E7E281E09`), then
   runs `scripts\verify_installed_lifecycle.ps1` on the clean hosted Windows
   runner. The script writes `lifecycle-verification.txt` and uploads it as
   artifact `deskbuddy-lifecycle-<version>`.
4. **`publish-release`** (tag pushes only; needs both previous jobs) — verifies
   the version/tag again, requires `ALL INSTALLED LIFECYCLE CHECKS PASSED` in
   `lifecycle-verification.txt`, appends the CI run URL to `RELEASE_NOTES.md`,
   and creates or updates the GitHub Release for the tag with:
   - `DeskBuddy-Setup-<version>.exe`
   - `DeskBuddy-<version>-windows-x64-portable.zip`
   - `SHA256SUMS.txt`
   - `build-info.json`
   - `RELEASE_NOTES.md`
   - `lifecycle-verification.txt`

The release is only published after the tests, package validation and installed
lifecycle verification have all succeeded. Workflow-level permissions are
`contents: read`; only `publish-release` gets `contents: write`.

### CI secrets and variables for signing

| Name | Kind | Purpose |
| --- | --- | --- |
| `DESKBUDDY_SIGNING_PFX_BASE64` | secret | Base64 PFX (only if the CA allows exportable PFX/HSM-backed keys) |
| `DESKBUDDY_SIGNING_PFX_PASSWORD` | secret | PFX password |
| `DESKBUDDY_SIGNING_CERT_THUMBPRINT` | secret | SHA-1 thumbprint of a certificate already installed (self-hosted runner with token/certificate) |
| `DESKBUDDY_TIMESTAMP_URL` | repository variable (optional) | RFC 3161 timestamp URL; default `http://timestamp.digicert.com` |

When none of the signing secrets are present the workflow still builds and
verifies the packages, but they are published explicitly as **UNSIGNED**. Never
add self-signed certificates or disable Windows security controls. See
[SIGNING.md](SIGNING.md).

## Installed-app lifecycle verification

`scripts\verify_installed_lifecycle.ps1` tests the real installer end to end on
a disposable Windows machine (Windows Sandbox, VM, or a clean GitHub-hosted
Windows runner). It requires an elevated PowerShell session and is
**destructive**: it removes any existing DeskBuddy installation and
`%LOCALAPPDATA%\DeskBuddy` test data unless run in CI (`GITHUB_ACTIONS=true`),
so pass `-Force` explicitly only in a disposable environment.

```powershell
# On a disposable elevated Windows VM / Sandbox only:
.\scripts\verify_installed_lifecycle.ps1 `
  -InstallerPath .\release\v1.0.1\DeskBuddy-Setup-1.0.1.exe `
  -ReleaseDir .\release\v1.0.1 `
  -LegacyInstallerPath .\path\to\DeskBuddy-Setup-1.0.0.exe `
  -Force
```

The script checks:

- installer and installed EXE: version metadata and signature state matching
  `build-info.json` (unsigned `NotSigned`, or signed `Valid` + timestamp + signer
  thumbprint), embedded manifest markers, and required bundled resources;
- Start Menu shortcuts (app, README, Uninstall), optional desktop shortcut
  (created only when the `desktopicon` task is selected), working directory and
  icon;
- Installed Apps registration (`DisplayName`, `DisplayVersion`, `Publisher`,
  `InstallLocation`, `DisplayIcon`, `UninstallString`, `EstimatedSize`,
  `InstallDate`, `URLInfoAbout`) and absence of a duplicate Startup-folder
  shortcut;
- optional autostart (`HKCU\...\Run\DeskBuddy` pointing to the installed EXE),
  reconciled into `config.json` on first launch;
- first launch via the packaged `DeskBuddy.exe --smoke-test --minimized`:
  exit code 0, log file, SQLite database, `config.json` under
  `%LOCALAPPDATA%\DeskBuddy`, `monitoring_enabled=false`;
- single-instance hand-off between two real packaged processes;
- upgrade from the published v1.0.0 per-user install: legacy program files,
  per-user shortcuts and per-user Installed Apps key are removed, v1.0.1 is
  installed per-machine, and data markers in `%LOCALAPPDATA%\DeskBuddy` survive;
- silent uninstall: binaries, Start Menu/desktop shortcuts, Installed Apps key
  and the matching startup value are removed; `%LOCALAPPDATA%\DeskBuddy` data,
  logs and database are preserved (never auto-deleted);
- reinstall without optional tasks: data is reused, desktop shortcut stays
  absent, and final uninstall again preserves data.

Exit code is 0 only when every assertion passes, and the report ends with
`ALL INSTALLED LIFECYCLE CHECKS PASSED`. This verifies installation and
lifecycle behaviour; it does **not** prove Smart App Control acceptance, which
depends on a publicly trusted signature and Microsoft's reputation system.

## Releasing a new version

1. Update every declaration listed under [Version declarations](#version-declarations)
   and update `tests/test_packaging.py` only if structure changes.
2. Run `python -m pytest -q`, `python scripts/check_version.py`, and
   `python scripts/build_release.py` locally (unsigned is fine for local checks).
3. Review `build-info.json`, `RELEASE_NOTES.md` and any signing status wording.
   Never describe unsigned artifacts as signed.
4. Commit, push `main`, and wait for the `tests` workflow (offline tests, build,
   validation, installed lifecycle) to pass.
5. Tag `v<version>` and push the tag. The tag run repeats all jobs and then
   publishes the GitHub Release from the verified artifact.
6. Confirm the release assets, `SHA256SUMS.txt`, `build-info.json`,
   `lifecycle-verification.txt`, and the release URL. Check the published
   hashes by downloading the assets and recomputing SHA-256.
