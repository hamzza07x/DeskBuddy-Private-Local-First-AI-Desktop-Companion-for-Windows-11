# DeskBuddy

[![tests](https://github.com/hamzza07x/DeskBuddy-Private-Local-First-AI-Desktop-Companion-for-Windows-11/actions/workflows/tests.yml/badge.svg)](https://github.com/hamzza07x/DeskBuddy-Private-Local-First-AI-Desktop-Companion-for-Windows-11/actions/workflows/tests.yml)
[![release](https://img.shields.io/github/v/release/hamzza07x/DeskBuddy-Private-Local-First-AI-Desktop-Companion-for-Windows-11)](https://github.com/hamzza07x/DeskBuddy-Private-Local-First-AI-Desktop-Companion-for-Windows-11/releases/tag/v1.0.1)

**A private, local-first AI desktop companion for Windows 11.** DeskBuddy captures periodic screenshots *only while you have monitoring enabled*, understands them with a local vision model through [Ollama](https://ollama.com) (no cloud AI, no uploads), groups your activity into sessions, and writes evidence-based daily HTML/TXT reports. Email delivery is optional, manual by default, and only runs automatically after an explicit, revocable approval.

**Repository:** [hamzza07x/DeskBuddy-Private-Local-First-AI-Desktop-Companion-for-Windows-11](https://github.com/hamzza07x/DeskBuddy-Private-Local-First-AI-Desktop-Companion-for-Windows-11)

Pip, the desk companion, is an original transparent always-on-top mascot that never steals focus and shows at a glance whether monitoring is on, paused, thinking, or needs attention.

![Pip in all seven states](assets/mascot_states.png)

---

## Highlights

- **Explicitly opt-in capture.** First run captures nothing. Monitoring starts only after you finish onboarding and enable it; pause/resume is available from Pip, the tray icon and the dashboard. A persistent status pill on Pip and a pill in the dashboard title bar show the live state.
- **Local-only AI.** Requests go to a loopback-only Ollama URL (`127.0.0.1`, `localhost` or `::1`; any other host is rejected by validation). DeskBuddy uses `qwen3-vl:2b-instruct` by default on CPU, one inference at a time, with RAM/CPU pressure deferral, bounded queues and retries. On the reference laptop one 2B analysis takes about a minute; see [docs/BENCHMARKS.md](docs/BENCHMARKS.md). Model downloads require your approval and show progress.
- **Privacy controls built in.** Excluded apps/title patterns (password managers, banking, private messaging, email clients, incognito/2FA pages by default), secure-desktop/lock-screen checks, sensitive-content scrubbing, per-user data folder, 3-day raw-screenshot retention (verified deletion), and SMTP passwords stored in Windows Credential Manager — never in config, logs or source.
- **Evidence, not invented scores.** Reports distinguish *observed facts* (timestamps, apps, categories, descriptions) from *estimated durations* (each observation is credited at most 5 minutes). There is no productivity score, no praise padding and no screenshots or raw contents in reports or emails.
- **Five-page dark liquid-glass dashboard.** Overview, Activity Timeline, Productivity Insights, Reports and Settings, with vector charts drawn from real data only.
- **Email on your terms.** SMTP with STARTTLS or SSL, connection test, test email, preview and explicit approval before sending. Auto-send requires a separate confirmation and is revoked automatically if the recipient changes. Duplicate sends are blocked in the database, not only in the UI.
- **Windows integration.** System tray, optional per-user startup entry (`HKCU\...\Run`), single-instance guard with activation of the running window, and a standard per-machine Windows x64 installer (Start Menu, Installed Apps registration, optional desktop and startup tasks, safe uninstall that keeps your data) plus a portable ZIP. The app runs with `asInvoker` (no admin rights at runtime) and stores data in `%LOCALAPPDATA%\DeskBuddy`.

## Screenshots

| Dashboard | Mascot |
| --- | --- |
| ![Overview](docs/screenshots/overview.png) | ![Pip](assets/deskbuddy.png) |

More UI captures: [`docs/screenshots/`](docs/screenshots/).

## Quick start (from source)

Requirements: Windows 11 (64-bit), Python 3.12+, and [Ollama](https://ollama.com/download/windows) for local AI analysis. DeskBuddy runs without AI too (capture + reports with "AI disabled" notes), but the default mode expects Ollama.

```powershell
# 1. Get the code and create an isolated environment (optional but recommended)
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Install dependencies
python -m pip install -r requirements.txt

# 3. Install Ollama for Windows, then pull the vision model (about 1.9 GB)
ollama pull qwen3-vl:2b-instruct

# 4. Start DeskBuddy
python run_deskbuddy.py
```

On first launch an onboarding dialog explains what DeskBuddy does. Nothing is captured until you finish setup and choose **Enable monitoring**. If Ollama is installed but not running, DeskBuddy can start it for you (`auto_start_ollama`) and will show a clear status if something is missing.

> **Model tags matter.** Use the explicit `-instruct` tags. Unqualified `qwen3-vl:2b` / `qwen3-vl:4b` are *thinking* variants with different behaviour and much longer responses. DeskBuddy defaults to `qwen3-vl:2b-instruct` (the lighter, faster option on CPU) and lists `qwen3-vl:4b-instruct` as an optional larger model for users who accept several minutes of CPU time per analysis.

### Installed build (v1.0.1)

Prebuilt **v1.0.1** downloads are attached to the [GitHub release](https://github.com/hamzza07x/DeskBuddy-Private-Local-First-AI-Desktop-Companion-for-Windows-11/releases/tag/v1.0.1):

| Asset | Notes |
| --- | --- |
| `DeskBuddy-Setup-1.0.1.exe` | Recommended. Standard per-machine Windows x64 installer: installs to `C:\Program Files\DeskBuddy`, adds Start Menu shortcuts and Installed Apps registration, and offers optional desktop shortcut and optional per-user startup task. |
| `DeskBuddy-1.0.1-windows-x64-portable.zip` | Portable onedir PyInstaller build. Extract the whole `DeskBuddy` folder and run `DeskBuddy.exe`. |
| `SHA256SUMS.txt` | SHA-256 checksums for both packages, generated after the build is signed (or confirmed unsigned). |
| `build-info.json`, `RELEASE_NOTES.md` | Version, build metadata, artifact validation checks and explicit signature status (`signed` or `unsigned`). |
| `lifecycle-verification.txt` | CI installed-app lifecycle log: silent install, shortcuts, registry, packaged EXE smoke run, single-instance, upgrade from v1.0.0, uninstall/data preservation, reinstall. |

Verify downloads in PowerShell before running:

```powershell
Get-FileHash .\DeskBuddy-Setup-1.0.1.exe -Algorithm SHA256
Get-Content .\SHA256SUMS.txt
Get-AuthenticodeSignature .\DeskBuddy-Setup-1.0.1.exe | Format-List Status,StatusMessage,SignerCertificate
```

**v1.0.1 is published unsigned:** no publicly trusted code-signing certificate was available, so the release notes and `build-info.json` explicitly report `NotSigned`. On a PC with Smart App Control or Application Control enforced, Windows can refuse to start unsigned builds (`An Application Control policy has blocked this file`); SmartScreen may also warn. The supported fix is a publicly trusted certificate supplied by the project owner — see [docs/SIGNING.md](docs/SIGNING.md) and [docs/SECURITY.md](docs/SECURITY.md). Never disable Windows security controls to install DeskBuddy; run from source instead if you cannot use a signed build. If signing secrets are configured later, the same pipeline rebuilds and publishes signed artifacts; check the release's `build-info.json` / `RELEASE_NOTES.md` for the actual status.

Installed copies keep user data in `%LOCALAPPDATA%\DeskBuddy` so install, upgrade and uninstall never touch your settings, database, reports or logs. Upgrading from v1.0.0 removes the old per-user `%LOCALAPPDATA%\Programs\DeskBuddy` copy and preserves that data folder. See [docs/INSTALL.md](docs/INSTALL.md).

## Command line

```
python run_deskbuddy.py [--data-dir PATH] [--startup] [--minimized] [--show-dashboard] [--smoke-test [SECONDS]] [--version]
```

| Flag | Meaning |
| --- | --- |
| `--data-dir PATH` | Override the data root (same as `DESKBUDDY_HOME`). |
| `--startup` | Launched by Windows sign-in: start quietly in the tray (Pip still appears, the dashboard stays hidden). |
| `--minimized` | Start in the tray without opening the dashboard. |
| `--show-dashboard` | Force the dashboard open on launch. |
| `--version` | Print `DeskBuddy 1.0.1` and exit. |
| `--smoke-test [SECONDS]` | Diagnostics: start minimized, initialize the runtime, skip AI/model checks, then exit cleanly after `SECONDS` (default 3) with code 0. Used by the installed-lifecycle verifier. |

Running a second instance does not start a second copy: it signals the first instance to bring its dashboard to the front and exits.

## How it works

```
ScreenshotScheduler (APScheduler)
   │  only when: onboarding complete, monitoring enabled, inside schedule,
   │  desktop unlocked, active window not excluded, disk space OK
   ▼
ScreenshotEngine (mss + Pillow + pHash dedupe)
   │  JPEG/WebP ≤ 1280 px → data/screenshots/YYYY/MM/DD/
   │  row in SQLite + event on the bus
   ▼
ScreenshotAnalyzer (single worker, bounded queue)
   │  checks model availability + RAM/CPU pressure
   │  POST http://127.0.0.1:11434/api/chat  (JSON-schema structured output)
   │  validate → repair retry → confidence/category policy → sensitive scan
   ▼
Activity pipeline (deterministic, no LLM)
   │  classification → session grouping → durations (capped credit)
   │  → daily analyzer sections A–H → HTML + TXT report
   ▼
Reports (reports/YYYY/MM/YYYY-MM-DD.html/.txt) → optional SMTP email (preview → approval)
```

- **Capture** stores only a screenshot path and window metadata (active app, process, window title with sensitive patterns rejected *before* capture). The active window title is checked against your exclusion patterns before any pixel is read.
- **AI** sends the image only to the loopback Ollama server. The raw model reply is validated against a strict Pydantic schema, with one repair retry on malformed JSON, and is not stored raw in the database (`raw_model` stays empty). Confidence below 0.55 is forced to `uncertain`.
- **Sensitive content** that slips through (for example a Luhn-valid card number in a description) causes the analysis details to be scrubbed and the raw screenshot file to be purged immediately; only a `sensitive` status row remains.
- **Sessions** join related consecutive observations (same app, shared meaningful keywords, same category or a related-category cluster) within 5 minutes, then merge related segments separated by up to 15 minutes (measured from the previous segment's credited end).
- **Durations** are estimates: each observation is credited until the next observation, capped at 300 s; the final observation gets 60 s. Reports state this method and show coverage versus unknown time rather than pretending to measure every second.
- **Reports** are self-contained HTML (inline SVG charts only when data supports them) plus a plain-text mirror. They contain no images, HTML is autoescaped, and chart SVG is generated server-side from stored numbers.
- **Email** (optional) attaches the HTML report (or sends text), never screenshots. Manual send requires preview and an explicit click. Automatic sending is disabled until you confirm an approval dialog, is bound to the approved recipient, and is enforced with database unique indexes that prevent duplicate delivered mail for the same report date and recipient.

## Privacy model

| Concern | How DeskBuddy handles it |
| --- | --- |
| When capture happens | Only when onboarding is complete **and** monitoring is enabled, optionally within your schedule, never on the lock/secure desktop or when the scheduler skips. |
| What is excluded | Built-in and editable app/process patterns (password managers, banks, Signal/WhatsApp/Telegram, Outlook/Thunderbird, Windows credential/lock UI) and window-title patterns (password, sign in, incognito, banking, 2FA codes, checkout, etc.). Matching windows are skipped before capture. |
| Where AI runs | Local Ollama on loopback only. Remote Ollama URLs are rejected by settings validation. No telemetry, no analytics, no cloud calls. |
| Where data lives | From source: the project folder (`data/`, `reports/`, `logs/`). Installed: `%LOCALAPPDATA%\DeskBuddy`. You can override with `--data-dir` or `DESKBUDDY_HOME`. |
| Raw screenshots | Kept locally for `retention_days` (default 3), deleted by a verified retention job; can be purged immediately from Settings ("Delete today's captures" / "Delete all captures") or deleted right after analysis (`delete_after_analysis`). |
| SMTP password | Stored in Windows Credential Manager via `keyring` (`WinVaultKeyring`), service name `DeskBuddy`. Not written to config, database or logs. |
| Reports and email | Text-only summaries; no screenshot files, no base64 images, no raw model output. HTML output is autoescaped. |
| Permissions | The app runs as the signed-in user with `asInvoker` (no admin rights at runtime, no drivers, no keylogging, no hidden monitoring; the mascot pill and dashboard show the current state at all times). Only Setup requests elevation, to install under `Program Files` and write machine-wide shortcuts/registration. |

**Database-at-rest note:** the SQLite database (activity metadata and text analyses) is not encrypted with SQLCipher; it relies on your Windows account's per-user NTFS file permissions. Raw screenshots are plain JPEG/WebP files in your user profile until deleted. See [Limitations](#limitations).

## Project layout

```
app/
  main.py                  CLI entry point, single-instance guard, Qt bootstrap
  core/                    settings, paths, event bus, credentials, startup registry, single instance
  capture/                 scheduler, mss screenshot engine, window metadata, dedupe, image processing
  ai/                      Ollama client, model manager, response validator, analyzer worker, resource monitor
  privacy/                 exclusion rules, sensitive-content scan, retention, data controls
  activity/                classifier, session manager, aggregator
  reports/                 daily analyzer (sections A–H), charts, Jinja2 templates, generator
  email/                   SMTP service, previews, approvals, delivery tracking, auto-send policy
  mascot/                  7-state model, QPainter renderer, transparent non-activating window
  ui/                      theme, widgets, main window, controller, 5 pages, dialogs, tray
  database/                SQLite schema/migrations and data access
  utils/                   time and text helpers
assets/                    mascot PNG/ICO, tray icon, 7-state sheet
scripts/                   make_assets.py, ui_screenshots.py, verify_startup.py, build_release.py,
                           validate_artifacts.py, check_version.py, sign_windows.ps1,
                           verify_installed_lifecycle.ps1, make_launch_carousel.py
tests/                     pytest suite (offline; live Ollama tests gated by env var)
docs/                      install, security, signing, release, architecture, configuration,
                           troubleshooting, testing, benchmarks, research
installer/                 Inno Setup script for the Windows installer
DeskBuddy.spec             PyInstaller build specification
packaging/                 Windows version resource and application manifest used by the EXE
requirements.txt           runtime dependencies
requirements-dev.txt       test/build dependencies
```

## Configuration

All settings are in `<data-root>\data\config.json` — `<project>\data\config.json` from source, or `%LOCALAPPDATA%\DeskBuddy\data\config.json` for installed builds — and are editable from **Settings** in the dashboard. The file is validated by Pydantic and written atomically; a corrupted file is backed up and replaced with defaults. See [docs/CONFIGURATION.md](docs/CONFIGURATION.md) for every field and default.

Common tweaks:

- **Lighter footprint:** Settings → AI → Low-resource mode (uses `qwen3-vl:2b-instruct`, 960 px analysis images, 120 s analysis interval, 6 threads, 15 fps mascot).
- **Longer retention:** Settings → Privacy → Retention days (1–365).
- **Auto-send email:** Settings → Reports & Email → configure SMTP, save the password, **Test connection**, then enable auto-send and confirm the approval dialog. Changing the recipient revokes approval.

## Testing

```powershell
# Offline suite (no Ollama required; live tests skip automatically)
python -m pytest -q

# Live end-to-end tests + real 2B and 4B benchmarks against installed models
$env:DESKBUDDY_LIVE_AI = "1"
python -m pytest tests/test_live_ai.py -q -s
```

See [docs/TESTING.md](docs/TESTING.md) for the full test matrix and [docs/BENCHMARKS.md](docs/BENCHMARKS.md) for the measured numbers on the target hardware (i5-1334U, 16 GB RAM, Iris Xe, CPU inference). The same offline suite runs on GitHub Actions (Windows, Python 3.12) through [`.github/workflows/tests.yml`](.github/workflows/tests.yml).

## Building the Windows app

```powershell
python -m pip install -r requirements-dev.txt
python scripts\check_version.py
python scripts\build_release.py
# → release\v1.0.1\DeskBuddy-Setup-1.0.1.exe
# → release\v1.0.1\DeskBuddy-1.0.1-windows-x64-portable.zip
# → release\v1.0.1\SHA256SUMS.txt, build-info.json, RELEASE_NOTES.md
```

`scripts\build_release.py` runs PyInstaller (`DeskBuddy.spec`), optionally signs the
app EXE with Authenticode (SHA-256 + RFC 3161 timestamp) when signing secrets are
configured, creates the portable ZIP, compiles `installer\DeskBuddy.iss` with Inno
Setup 6, optionally signs the installer, and validates the real artifacts (version
metadata, embedded manifest, bundled resources, ZIP integrity, signature state)
before writing checksums. Without a configured certificate it explicitly labels the
artifacts **UNSIGNED**.

Alternatively, run the steps manually:

```powershell
python -m PyInstaller --noconfirm --clean DeskBuddy.spec
# → dist\DeskBuddy\DeskBuddy.exe

iscc installer\DeskBuddy.iss
# → installer\output\DeskBuddy-Setup-1.0.1.exe
```

The build is onedir + windowed with an embedded manifest (`asInvoker`,
`PerMonitorV2`, `longPathAware`, Windows 10/11 compatibility, Common Controls 6).
Installed copies live in `C:\Program Files\DeskBuddy`; user data goes to
`%LOCALAPPDATA%\DeskBuddy`; templates and icons are bundled read-only. See
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and [docs/RELEASE.md](docs/RELEASE.md).

## Documentation

- [Install guide](docs/INSTALL.md) — download, verify, install, upgrade, uninstall, first run and troubleshooting.
- [Security & Windows trust](docs/SECURITY.md) — Smart App Control diagnosis, privacy model, verification status.
- [Code signing](docs/SIGNING.md) — certificate options, costs, pipeline, secrets and remaining limits.
- [Release process](docs/RELEASE.md) — version declarations, build/sign/validate pipeline, CI/CD and release steps.
- [Architecture](docs/ARCHITECTURE.md) — components, threads, data flow, database schema, security boundaries.
- [Configuration](docs/CONFIGURATION.md) — every setting, data paths, environment variables, credentials.
- [Troubleshooting](docs/TROUBLESHOOTING.md) — Ollama/model issues, captures, reports, email, startup, install and build problems.
- [Testing](docs/TESTING.md) — how to run tests, what is covered, live test and installed-lifecycle verification.
- [Benchmarks](docs/BENCHMARKS.md) — measured latency, tokens/s, RAM and JSON validity for Qwen3-VL 2B/4B Instruct on the reference laptop.
- [Research notes](docs/RESEARCH.md) — sources and design decisions behind model choice, Windows APIs and UI.

## Limitations

- **CPU inference is slow.** Measured on the reference i5-1334U (Iris Xe not used; CPU-only), one schema-constrained 1280 px analysis takes **≈61 s with `qwen3-vl:2b-instruct`** (cold benchmark; 57 s in the production pipeline, ~2.8 GB peak Ollama RAM) and **≈116 s with `qwen3-vl:4b-instruct`** (~4.4 GB peak RAM). The default 2B model therefore roughly matches the 60 s capture interval on a quiet machine and falls behind when the laptop is busy; 4B cannot keep up with 60 s. When inference is slower than capture, the bounded queue/backlog policy marks older pending captures as skipped instead of growing without limit, and raw images still expire by retention. For more headroom, raise the capture interval, enable Low-resource mode, or close CPU-heavy apps. 4B is offered as an optional larger model, not as a measured accuracy improvement. See [docs/BENCHMARKS.md](docs/BENCHMARKS.md) for the full numbers and method.
- **Screenshots are periodic observations, not continuous tracking.** Durations are estimates capped at 5 minutes per observation; gaps can come from paused monitoring, schedule, lock screen, excluded windows, sleep or failures, and DeskBuddy cannot always tell which. Reports say so explicitly.
- **Model judgements can be wrong.** Categories, classifications and task descriptions are produced by a small local vision model. Low-confidence results are marked uncertain, but mistakes remain possible. Reports never treat them as objective truth.
- **Database not encrypted at rest.** Configuration (without secrets) and SQLite activity data rely on per-user NTFS permissions. SMTP passwords use Windows Credential Manager. Use BitLocker/Windows device encryption for full at-rest protection.
- **Sensitive-content detection is best-effort.** Exclusion lists, title checks, secure-desktop detection and pattern scans reduce risk but cannot guarantee that no sensitive pixel is ever captured if you disable defaults or open sensitive content in an allowed window.
- **Multi-monitor, DPI and mixed-scaling setups** use the active monitor by default (`capture_scope: active_monitor`); `all_monitors` captures the virtual desktop. Unusual display topologies may need testing on your hardware.
- **Email** delivery depends on your provider's SMTP rules (app passwords, less-secure-app settings, rate limits). DeskBuddy retries temporarily failed deliveries with backoff, but cannot guarantee delivery once a message leaves your SMTP server.
- **Windows-only integration.** Startup registry, WinVault credentials, named mutex single-instance, the per-machine installer and native window flags are Windows-specific. The core logic is testable elsewhere, but DeskBuddy targets Windows 11 x64.
- **Unsigned v1.0.1 artifacts (external signing blocker).** The Authenticode signing pipeline is implemented (SHA-256 + RFC 3161 timestamp + `signtool verify /pa /all`), but no publicly trusted code-signing certificate was available for this release, so the v1.0.1 EXE/installer/portable ZIP are explicitly **unsigned**. SmartScreen can warn on first launch, and machines with **Smart App Control enforced** may block them outright (`An Application Control policy has blocked this file`) — observed on the reference laptop. A self-signed certificate does not fix this. The owner must supply a publicly trusted certificate (OV/EV or Azure Artifact Signing) and rebuild; see [docs/SIGNING.md](docs/SIGNING.md), [docs/SECURITY.md](docs/SECURITY.md) and [docs/TESTING.md](docs/TESTING.md#packaging-verification).

## License / attribution

DeskBuddy is an original application built for this project. Third-party dependencies retain their own licenses (PySide6/Qt LGPLv3, Ollama MIT, Qwen3-VL model license, and others listed in `requirements.txt`). "Ollama" and "Qwen" are trademarks of their respective owners.
