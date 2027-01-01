# Security, privacy and Windows trust

DeskBuddy is a local-first Windows 11 desktop app. This document records its security model, the Windows trust findings from the v1.0.1/v1.0.2 audits, what is verified, and what still requires an external certificate.

## 1. Windows trust: exact v1.0.0/v1.0.1/v1.0.2 diagnosis

On the reference Windows 11 laptop (`Windows 11 Pro Insider Preview`, build 26340), the v1.0.0 and unsigned v1.0.1 packaged EXEs and installer are blocked by **Microsoft Smart App Control / Application Control policy enforcement**, not by Defender antivirus; the unsigned v1.0.2 release is built by the same pipeline and has the same external signing requirement:

- Launching the EXE or installer fails with `An Application Control policy has blocked this file.`
- `Microsoft-Windows-CodeIntegrity/Operational` records event **3077** naming the file and saying it did not meet the Enterprise signing level / code integrity policy, followed by event **3118** `Smart App Control Block Deteails` [sic].
- Registry state at the time: `HKLM\SYSTEM\CurrentControlSet\Control\CI\Policy\VerifiedAndReputablePolicyState = 1` (SAC enforced) and `UsermodeCodeIntegrityPolicyEnforcementStatus = 2`.
- Microsoft Defender (`AMServiceEnabled`, `RealTimeProtectionEnabled`, `AntivirusEnabled`) was enabled and did not report the file as malicious; no Defender exclusion or policy change was made.
- Therefore this is **not** fixed by icons, version resources, renaming, a manifest or a self-signed certificate. The supported fix is a legitimate Authenticode signature from a publicly trusted code-signing certificate (plus reputation over time), or running on a PC where the owner has chosen to turn SAC off (not something DeskBuddy asks users to do).

SmartScreen is a separate reputation-based layer: downloaded unsigned apps usually show a warning; newly signed apps may still show one until reputation accumulates. See [SIGNING.md](SIGNING.md).

## 2. Authenticode signing status

- The repository provides a complete signing pipeline (`scripts/sign_windows.ps1`, `scripts/build_release.py`, `.github/workflows/tests.yml`): SHA-256 Authenticode signing with RFC 3161 timestamping and mandatory `signtool verify /pa /all` verification. The app EXE is signed **before** the portable ZIP and installer are built, so both packages contain the signed EXE; the installer is signed after compilation.
- **No publicly trusted code-signing certificate was available on the build laptop or in repository secrets for the v1.0.1 and v1.0.2 releases.** No fake, self-signed or non-trusted certificate is used, and no private key is committed. The v1.0.1 and v1.0.2 artifacts are therefore explicitly reported as **UNSIGNED** (`build-info.json`, `RELEASE_NOTES.md`, `Get-AuthenticodeSignature` = `NotSigned`). The pipeline never labels an unsigned file signed, and signing alone is never claimed to guarantee Smart App Control or SmartScreen acceptance.
- Required external action, certificate types, costs and exact CI secrets are listed in [SIGNING.md](SIGNING.md).

## 3. Runtime security and privacy design

| Area | Behaviour |
| --- | --- |
| Capture consent | First run captures nothing. Monitoring starts only after onboarding and explicit enable; pause/resume from Pip, tray or dashboard. |
| Exclusions | Built-in editable app/process rules (password managers, banking/wallets, Signal/WhatsApp/Telegram, Outlook/Thunderbird, credential/lock UI) and title patterns (password, sign in, incognito, banking, 2FA, checkout, etc.) are checked **before** a screenshot is taken. |
| AI locality | Validation accepts only loopback Ollama URLs (`127.0.0.1`, `localhost`, `::1`). Analysis images/prompts go only to that local server. No telemetry, analytics or cloud AI calls exist. |
| Model downloads | Multi-gigabyte model pulls require explicit user approval; nothing downloads silently. Ollama runtime startup uses loopback `OLLAMA_HOST` and `OLLAMA_NO_CLOUD=1`. |
| Data location | Installed: `%LOCALAPPDATA%\DeskBuddy`; source: project folder; override with `--data-dir`/`DESKBUDDY_HOME`. Program Files is read-only at runtime. Path helpers reject path traversal. |
| Secrets | SMTP password is stored in Windows Credential Manager via `keyring` (`WinVaultKeyring`, service `DeskBuddy`); it is not in config, DB, logs or reports. Logs pass through a redaction filter for password/token/email patterns. |
| Reports/email | Self-contained text/HTML reports with inline SVG only; autoescaped HTML; no screenshots or base64 images in reports/emails. Automatic email requires explicit approval for a specific recipient and is revoked if the recipient changes. Duplicate sends are blocked in SQLite. |
| Local exposure | Ollama is contacted on loopback only. Single-instance activation uses a per-user local socket and mutex scoped to the data root. No inbound listening service is created by DeskBuddy. |
| Privileges | App runtime runs as the signed-in user with `asInvoker` (no admin, no services, no drivers, no keylogging). Only the installer requests elevation, to write `Program Files` and machine-wide shortcuts/registration. |
| Registry | App writes only its own `HKCU\...\Run\DeskBuddy` value when startup is enabled (and removes it when disabled/uninstalled if it points to the app). Installer writes standard Inno Uninstall entries and one optional Run value. No security-policy changes or broad exclusions. |
| Child processes | Ollama is run only if installed. A server started by DeskBuddy is tracked and its process tree is stopped on clean exit; an Ollama server the user started is left running. |
| Temporary files | Python/PyInstaller/Qt runtime only; installer/portfolio builds use OS temp folders. Config writes are atomic (temp + `os.replace`) with corrupt-file backup. |

### Known limits

- SQLite activity data and raw screenshot JPEG/WebP files are **not encrypted at rest** by DeskBuddy; they rely on per-user NTFS permissions. Use BitLocker/device encryption for full at-rest protection. Raw screenshots expire by retention (default 3 days) or can be purged immediately; `delete_after_analysis` is available.
- Sensitive-content detection and exclusion lists are best-effort, not a guarantee against every sensitive pixel if defaults are weakened.
- Ollama models and the Ollama app are third-party components with their own updates and security posture; models live in `%USERPROFILE%\.ollama`.
- The generated installer/portable build must be protected by Windows trust (signing/reputation) as described above; the pipeline documents honestly when signatures are absent.
- Local AI accuracy limits are documented in the README; reports distinguish observed facts from estimated durations.

## 4. Security verification performed

- Offline pytest suite including security-focused tests: loopback-only URL validation, exclusions before capture, path traversal rejection, credential separation, log redaction, email approval/duplicate guards, startup behavior, installer/manifest/build-script static checks.
- Local build verification (`scripts/validate_artifacts.py`): checks PE version metadata, embedded manifest markers (`asInvoker`, `PerMonitorV2`, `longPathAware`), bundled templates/assets, ZIP integrity, installer metadata, and `Get-AuthenticodeSignature` status. It fails if signing is expected but invalid; it reports `NotSigned` explicitly when unsigned.
- Installed-app lifecycle verification runs on the clean GitHub Actions Windows runner (`scripts/verify_installed_lifecycle.ps1`): silent install, Start Menu/Desktop shortcut targets, Installed Apps registry values, packaged EXE smoke run, single-instance hand-off, startup entry, uninstall cleanup, data preservation, and upgrade from the published v1.0.0 installer. This runner does **not** enforce Smart App Control. On the reference laptop, local execution of the unsigned v1.0.1/v1.0.2 installer/EXE is blocked by the same SAC policy as v1.0.0, so local installed-app verification remains impossible until a signed build exists.
- On-host SAC enforcement on the reference laptop could not be re-tested with a signed build because no publicly trusted certificate is available. This is reported as an external blocker, not as success.
- If Microsoft Defender flags a legitimate build, verify the SHA-256 and signature (if signed) against the release, then submit the file to Microsoft as a software developer false positive; do not tell users to disable protection or add broad exclusions.

See [TESTING.md](TESTING.md) for exact recorded results and commands.
