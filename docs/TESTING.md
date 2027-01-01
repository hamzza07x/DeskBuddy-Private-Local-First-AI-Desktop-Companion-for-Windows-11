# Testing & Verification

This page records how DeskBuddy is tested, the exact commands, and what was actually observed. v1.0.1/v1.0.2 results were recorded on 1 January 2027 on the reference Windows 11 laptop and on the clean GitHub-hosted Windows runner. Numeric AI benchmark results live in [BENCHMARKS.md](BENCHMARKS.md).

## v1.0.2 regression fixes (1 January 2027)

v1.0.2 fixes the v1.0.1 onboarding and Overview crashes reported while testing the installed app:

- `OnboardingDialog` called `addWidget` on `GlassCard` instead of its `vbox`, raising `AttributeError` inside the exception-swallowing `show_onboarding()` path so **Set up monitoring** / **Open setup** appeared to do nothing. Fixed in commit `5ba49e5`.
- Overview inserted its empty-activity widget into the same layout that refresh deletes, causing `RuntimeError: libshiboken: Internal C++ object (EmptyState) already deleted` on later refreshes. Fixed in commit `5ba49e5`.
- Overview subtracted the timezone-aware APScheduler `next_run_time` from the local naive UI clock, causing `TypeError: can't subtract offset-naive and offset-aware datetimes` as soon as monitoring became active. Fixed in commit `92c7573`.

Regression tests added in `tests/test_ui.py`:

- clicking **Set up monitoring** constructs the real `OnboardingDialog` and completes onboarding with monitoring enabled;
- repeated Overview refresh with empty activity survives deferred deletes and keeps the empty state visible;
- active Overview refresh accepts a timezone-aware next-capture time and reports the countdown.

Local verification (source, reference Windows 11 laptop): `python -m pytest tests/test_ui.py -q` -> `13 passed`; `python -m pytest -q` -> `218 passed, 4 skipped`; `python scripts\check_version.py` -> `VERSION CHECK PASSED: 1.0.2`; `python run_deskbuddy.py --version` -> `DeskBuddy 1.0.2`. A native Qt source launch with `--data-dir %LOCALAPPDATA%\DeskBuddy` displayed the `Welcome to DeskBuddy` dialog, and enabling monitoring captured screenshots (analyzed by local `qwen3-vl:2b-instruct`) without Overview refresh errors. The unsigned frozen EXE/installer remains blocked by SAC on this laptop.

CI verification of tag `v1.0.2` ([workflow run `53144998490`](https://github.com/hamzza07x/DeskBuddy-Private-Local-First-AI-Desktop-Companion-for-Windows-11/actions/runs/53144998490), commit `f8fcc89`): **all four jobs passed** — Offline test suite, Build/validate/package release artifacts, Installed-app lifecycle test on the clean Windows runner (`ALL INSTALLED LIFECYCLE CHECKS PASSED`), and Publish verified GitHub release. Published release [v1.0.2](https://github.com/hamzza07x/DeskBuddy-Private-Local-First-AI-Desktop-Companion-for-Windows-11/releases/tag/v1.0.2) contains 6 assets and is explicitly **UNSIGNED** (`build-info.json`: `signing_status: NotSigned`, commit `f8fcc89`, `dirty: false`, 45 static validation checks passed):

- `DeskBuddy-Setup-1.0.2.exe` — 48,799,689 bytes — SHA-256 `a4ce585045788cc464f222e7f03bd39cf0b93da56acad3859382194608ac32ab`
- `DeskBuddy-1.0.2-windows-x64-portable.zip` — 69,507,051 bytes — SHA-256 `6eb57b527c33772901a2c6aa96716a500697ef3e88c79683eea9e3918e0260c7`

Local v1.0.2 build validation also passed (45 checks) and produced unsigned artifacts; local and CI artifacts are not byte-identical (PyInstaller/Inno build timestamps), so the published hashes above are authoritative. The signing blocker is unchanged: on the reference laptop with SAC enforced, local execution of the unsigned v1.0.2 installer and frozen EXE is blocked (`An Application Control policy has blocked this file`), so installed-app verification on the reference laptop is **BLOCKED BY EXTERNAL REQUIREMENT**; the installed lifecycle was verified only on the clean CI runner, which does not enforce SAC. The v1.0.1 records that follow remain as history.

- **Reference OS:** Windows 11 Pro Insider Preview (64-bit), build 26340, Windows PowerShell 5.1; Smart App Control / Application Control enforced and the shell is not elevated.
- **CI OS:** GitHub-hosted `windows-latest` runner (clean disposable Windows machine, administrator session, no Smart App Control enforcement).
- **Python:** 3.12.10 (global interpreter; no virtualenv used for the recorded local runs)
- **Key packages:** `PySide6-Essentials 6.12.1`, `pydantic 2.14.4`, `pytest 9.2.0`, `pytest-qt 4.5.0`, `PyInstaller 6.22.3`, `keyring 25.7.0`, `APScheduler 3.11.4`, `mss 10.2.0`, `Pillow`, `numpy`, `psutil`, `requests`, `Jinja2`
- **Local AI:** Ollama `0.40.26`, models `qwen3-vl:2b-instruct` (1.9 GB) and `qwen3-vl:4b-instruct` (3.3 GB), CPU inference
- **Packaging:** PyInstaller 6.22.3, Inno Setup 6.7.3

## Running the automated tests

```powershell
# From the project root. Offline suite: no Ollama, no network, no real credentials.
python -m pytest -q

# Live suite: real Ollama on 127.0.0.1:11434 with the installed models.
$env:DESKBUDDY_LIVE_AI = "1"
python -m pytest tests/test_live_ai.py -q -s

# Live 4B verification using the same end-to-end tests (benchmarks stay 2B + 4B).
$env:DESKBUDDY_LIVE_MODEL = "qwen3-vl:4b-instruct"
python -m pytest tests/test_live_ai.py -q -s -k "status or process_one"
```

The offline suite sets `QT_QPA_PLATFORM=offscreen` itself (see `tests/conftest.py`), uses temporary data folders, an in-memory credential store and fake SMTP/Ollama/desktop doubles, and never writes to Windows Credential Manager. Live tests generate a synthetic IDE screenshot with `generate_benchmark_image`; no real screen content is captured or sent anywhere.

### Offline suite (recorded 1 Jan 2027, v1.0.1)

```powershell
python -m pytest -q
# 215 passed, 4 skipped in 24.26s
```

The 4 skipped tests are `tests/test_live_ai.py`, which is gated by `DESKBUDDY_LIVE_AI=1`. Collection is 219 tests total (215 offline + 4 live). The 33 new offline tests since v1.0.0 cover `--smoke-test` and missing-stdio CLI handling, first-run config persistence, installer-created startup reconciliation, owned-Ollama process shutdown, and 23 static/structural packaging checks (`tests/test_packaging.py`: version metadata, manifest, PyInstaller spec, Inno Setup safety rules, signing pipeline order, CI workflow, PowerShell syntax).

### Live AI suite (recorded 1 Jan 2027, v1.0.1 source)

```powershell
$env:DESKBUDDY_LIVE_AI = "1"
python -m pytest tests/test_live_ai.py -q -s
# 4 passed in 561.13s (0:09:21)
```

Observed output (full numbers and method in [BENCHMARKS.md](BENCHMARKS.md)):

- `LIVE_STATUS`: `ollama_installed=true`, `server_available=true`, `model_present=true`, `model_available=true`, `effective_model=qwen3-vl:2b-instruct`, `vision_supported=true`, `fits_ram=true`, `free_ram_mb=4743.0`, `total_ram_gb=15.7`, `download_gb=1.9`, `models_installed=["qwen3-vl:4b-instruct","qwen3-vl:2b-instruct"]`, `checked_at=2027-01-01T13:35:20`.
- `.LIVE_ANALYSIS` (2B pipeline): `status=analyzed`, `inference_ms=156354.9`, `prompt_tokens=1640`, `eval_tokens=270`, `low_confidence=false`, `raw_model` empty, application `Visual Studio Code`, category `Programming`, classification `productive`, `confidence=0.95`. The stored timestamp was `2027-01-01T09:00:00`, exactly the inserted `captured_at`, and the daily report HTML + TXT was generated.
- `.LIVE_BENCHMARK qwen3-vl:2b-instruct`: `elapsed_ms=139249.5`, `eval_count=253`, `eval_tokens_per_s=7.88`, `peak_ollama_rss_mb=2847.6`, `valid_json=true`, `format=json-schema`, `num_predict=768`.
- `.LIVE_BENCHMARK qwen3-vl:4b-instruct`: `elapsed_ms=260948.1`, `eval_count=190`, `eval_tokens_per_s=2.51`, `peak_ollama_rss_mb=4328.1`, `valid_json=true`, `format=json-schema`, `num_predict=768`.
- Timings on this run were slower than the 26 Dec 2026 baseline (the laptop was busy, including a concurrent local offline test run early in the suite), so they are not directly comparable to the benchmark table. The 26 Dec baseline remains the reference measurement; the v1.0.1 live run confirms functional correctness and schema-valid output with both installed models.

### Live AI suite (26 Dec 2026 baseline, recorded before the v1.0.1 packaging changes)

```powershell
$env:DESKBUDDY_LIVE_AI = "1"
python -m pytest tests/test_live_ai.py -q -s
# 4 passed in 239.41s (0:03:59)
```

Observed output (full numbers and method in [BENCHMARKS.md](BENCHMARKS.md)):

- `LIVE_STATUS`: `ollama_installed=true`, `ollama_path=C:\Users\hamzz\AppData\Local\Programs\Ollama\ollama.EXE`, `server_available=true`, `model_present=true`, `model_available=true`, `effective_model=qwen3-vl:2b-instruct`, `vision_supported=true`, `fits_ram=true`, `free_ram_mb=6607.0`, `total_ram_gb=15.7`, `download_gb=1.9`, `models_installed=["qwen3-vl:4b-instruct","qwen3-vl:2b-instruct"]`, `checked_at=2026-12-26T09:37:06`.
- `.LIVE_ANALYSIS` (2B pipeline): `status=analyzed`, `inference_ms=57449.3`, `prompt_tokens=1640`, `eval_tokens=270`, `low_confidence=false`, `raw_model` empty, application `Visual Studio Code`, category `Programming`, classification `productive`, `confidence=0.95`. The stored timestamp was `2026-12-26T09:00:00`, exactly the inserted `captured_at`, even though the model's raw JSON claimed `2024-04-05T12:00:00Z`; the test asserts this. The daily report was generated as self-contained HTML + TXT (no base64/data images, sections A–H).
- `.LIVE_BENCHMARK qwen3-vl:2b-instruct`: `elapsed_ms=61178.0`, `eval_count=253`, `eval_tokens_per_s=15.41`, `peak_ollama_rss_mb=2818.2`, `valid_json=true`, `format=json-schema`, `num_predict=768`.
- `.LIVE_BENCHMARK qwen3-vl:4b-instruct`: `elapsed_ms=116494.3`, `eval_count=190`, `eval_tokens_per_s=5.41`, `peak_ollama_rss_mb=4359.2`, `valid_json=true`, `format=json-schema`, `num_predict=768`.
- Live 4B end-to-end run: `2 passed, 2 deselected in 133.58s`; `LIVE_ANALYSIS` `status=analyzed`, `analysis_attempts=1`, `inference_ms=132639.4`, `prompt_tokens=1640`, `eval_tokens=192`, application `Desktop IDE`, category `Programming`, classification `productive`, `confidence=0.95`; the stored timestamp stayed the real capture time (`2026-12-26T09:00:00`).

## Test matrix

`tests/test_live_ai.py` is skipped unless `DESKBUDDY_LIVE_AI=1`; the other 215 tests always run offline (219 collected in total). Counts below are for v1.0.1 (1 Jan 2027) with the v1.0.0 baseline in parentheses where it changed.

| Test file | Tests | Coverage |
| --- | --- | --- |
| `tests/test_configuration.py` | 14 | Hardware-profile defaults (interval, resolution, retention, CPU-first, concurrency 1, token budget/timeout), loopback-only AI URL, model-tag validation, low-resource overrides, capture/schedule/mascot bounds, privacy rule cleanup and default sensitive-app coverage, auto-send approval record and recipient-change revocation, bad email/host rejection, atomic config save, corrupt-file backup and fallback, invalid-value fallback. |
| `tests/test_database.py` | 18 | Schema v2 creation in WAL mode, idempotent migrations, refusal of newer schemas, settings mirror, screenshot insert/update/field guard, pending recovery and day counts, analysis round-trip, duplicate captures inheriting the original analysis, pHash queries, application tracking, session replace/decode, daily summary/recommendations, report upsert/listing, email record lifecycle, SQLite unique indexes blocking duplicate sent/in-flight mail, failed-email retry with new token, error redaction and metric aggregation, cascade delete. |
| `tests/test_core.py` | 25 (was 20) | Runtime path layout and helpers, screenshot/report path confinement, data-root override, frozen `%LOCALAPPDATA%` + `_MEIPASS` resolution, memory credential store, scoped SMTP account key with hidden password, keyring store service name, event bus delivery/isolation, startup manager with fake `winreg` (enable/disable/sync/value name/error wrapping), real HKCU registry round-trip under a unique value name, launch-command building for source/frozen, single-instance names scoped to resolved data root, mutex exclusion and idempotent release, CLI `--help`/`--version`/`--smoke-test [SECONDS]` without starting Qt (including literal `%LOCALAPPDATA%` rendering), missing `stdout`/`stderr` tolerance, in-process `--smoke-test` subprocess run, first-run `config.json` persistence, startup reconciliation of an installer-created Run entry. |
| `tests/test_capture_privacy.py` | 28 | Resize-only-downscale, JPEG/WebP encoding, inference JPEG preparation, pHash stability, blank-frame detection, duplicate detector choosing closest match, exclusion rules (sensitive apps, titles, self-exclusion, custom wildcards), capture consent/monitoring gate, schedule windows, excluded app skipped *before* grabbing, locked/secure desktop skip, fail-closed when the lock check raises, stored file + metadata, dedupe on/off, blank-frame skip, grab-failure handling, low-disk skip, secret detection (cards, markers, OTP), sensitive-result scrubbing, verified retention deletion, unanalyzed expiry, path-escape refusal, purge-all verification, monitoring state transitions, delete-today and delete-all captures. |
| `tests/test_ai.py` | 39 (was 34) | JSON extraction (fenced/trailing commas/non-JSON), schema validation, confidence clamping, list/bool coercion, fallback application; Ollama client loopback enforcement, request payload/metrics parsing, schema→`json` fallback on HTTP 400, error mapping, unavailable server; model listing/finding, pull progress and cancellation; resource deferral on RAM/CPU; model status ready/missing/offline/non-vision, pull approval requirement, model catalog, synthetic benchmark image; `benchmark_model` uses production prompt, JSON schema, configured `num_predict`, CPU-only options and unloads afterwards; analyzer success persistence and request shape (768-token budget, 900 s timeout, capture-timestamp authority), JSON repair without resending the image, retries→failure, server deferral, expired file, sensitive scrub + immediate purge, low-confidence policy, low-resource budget, delete-after-analysis, bounded queue and dedupe, worker thread lifecycle, inference-interval skipping; ModelManager-owned `ollama serve` tracking, process-tree stop on shutdown, and leaving a user-started server running. |
| `tests/test_activity_reports.py` | 20 | Canonical 16 categories and alias mapping, related-category clusters, enrichment policies (low confidence → uncertain, idle/uncertain category → uncertain, description prefixing, capture timestamp wins over model timestamp), duration credit caps/final 60 s, cross-cluster relatedness, session segmentation/merging/splitting, low-confidence judgements ignored in session scoring, aggregator observed/unknown time and distributions, daily analyzer sections A–H with evidence, determinism, empty-day honesty, low-confidence recommendation, refresh-if-changed, report generator writing self-contained HTML + TXT, `date`/`datetime` inputs, empty-day and regeneration behaviour, wrapped failures, HTML escaping of model text. |
| `tests/test_email.py` | 26 | Configuration validation, password stored in credential store and absent from config, missing-password handling, STARTTLS and SSL flows, auth/network error mapping, explicit test email with no attachments, disabled-email refusal, preview generation without sending, re-preview token rotation, approval token/address checks, recipient-change invalidation, approved send delivering text + HTML + report attachment only (never screenshots), attachment-disabled send, duplicate-send prevention in service and DB, report-change invalidation, transient retry then success, bounded retries then failure/retry, single-step approve+send, auto-send eligibility/no-approval no-op/single send/disabled/failure reporting. |
| `tests/test_mascot.py` | 12 | Exactly seven states and metadata, state coercion, transparent and state-specific rendering, status badge, frameless/topmost/tool/non-focus flags + native `WS_EX_NOACTIVATE`/`WS_EX_TOOLWINDOW`, size/opacity clamping, base-state mapping, flash/revert/supersede/timer revert, persistent monitoring indicator, animation and low-resource 15 fps timer, position clamping, context-menu actions and signals. |
| `tests/test_ui.py` | 10 | Five-page navigation (Overview, Activity Timeline, Productivity Insights, Reports, Settings), Settings AI/email sections, toast + capture-failure notification, flashing all seven states, controller event → mascot/window updates, report generation + Reports selection + Insights facts rendering, pause/resume monitoring, empty-day report guard, `_compute_base_state` indicators, mascot position persistence. |
| `tests/test_packaging.py` | 23 (new) | Version declarations agree across `app/__init__.py`, `packaging/version_info.txt`, `packaging/DeskBuddy.manifest`, `installer/DeskBuddy.iss`; tag check; artifact names; SHA-256 helper; signature-state enforcement (signed vs unsigned); manifest least privilege/DPI/longPath/Common Controls/Windows 10+11 GUID; PyInstaller spec manifest/resources/console=False/no uac_admin; Inno Setup per-machine x64 layout, shortcuts/autostart/Installed Apps details, safe legacy migration, uninstall Run-value matching and data preservation, post-install de-elevated launch; signing script SHA-256/RFC 3161/`verify /pa /all`, secret hygiene, build order (sign EXE before ZIP/installer, validate after signing); `.gitignore` signing-material patterns; workflow job order/permissions/secrets; PowerShell AST parse of both release scripts; lifecycle-script assertions. |
| `tests/test_live_ai.py` | 4 (live only) | Real `ModelManager.refresh_status` against loopback Ollama (`LIVE_STATUS`), real `ScreenshotAnalyzer.process_one` end-to-end on 2B (or `DESKBUDDY_LIVE_MODEL`) with report generation (`LIVE_ANALYSIS`), and real benchmark runs for `qwen3-vl:2b-instruct` and `qwen3-vl:4b-instruct` (`LIVE_BENCHMARK`). |

## Packaging verification (v1.0.1, local reference laptop)

Recorded 1 January 2027 from `D:\hamzza07x\Deskbuddy` with the release pipeline:

```powershell
python scripts\check_version.py --tag v1.0.1
# tag: v1.0.1 matches v1.0.1
# VERSION CHECK PASSED: 1.0.1

python scripts\build_release.py
# SIGNING: no certificate secrets configured -> building UNSIGNED artifacts (documented, not hidden).
# Portable ZIP: release\v1.0.1\DeskBuddy-1.0.1-windows-x64-portable.zip (65572368 bytes, 892 files)
# ... Inno Setup 6.7.3: Successful compile ...
```

Local release output in `release\v1.0.1\` (ignored by Git, not the published CI assets):

| File | Bytes | SHA-256 |
| --- | ---: | --- |
| `DeskBuddy-Setup-1.0.1.exe` | 46,830,011 | `c697c916b42ed095eb700ed0c6c624c08e407f71ea70d99f896dfd4c0e611a42` |
| `DeskBuddy-1.0.1-windows-x64-portable.zip` | 65,572,368 | `dac34924a396fe27dcc9a148b47e6a4dcc538bea7b72318d78ebf98fcebbdf87` |

- `dist\DeskBuddy\DeskBuddy.exe`: 9,590,515 bytes, SHA-256 `ab127189d7ffb05c09cbecb20dba36c508914cdaa2a795590ea0ee505408adfb`; identical to the EXE inside the portable ZIP.
- `python scripts\validate_artifacts.py --release-dir release\v1.0.1 --dist-dir dist\DeskBuddy --expected-version 1.0.1 --signing-status unsigned` -> **VALIDATION PASSED**, **45 checks**: bundled templates/assets and keyring/jaraco package metadata, PE version metadata, embedded manifest markers (`asInvoker`, `PerMonitorV2`, `longPathAware`, Windows 10/11 compatibility GUID, Common Controls 6), ZIP CRC/layout/full payload/inner-EXE hash, installer version metadata, and explicit signature state. App EXE, portable inner EXE and installer all report `NotSigned` (`expected_signing: "unsigned"` in `build-info.json`).
- `build-info.json` for the local build: build UTC `2027-01-01T08:34:43Z`, Python 3.12.10, PyInstaller 6.22.3, PySide6-Essentials 6.12.1, keyring 25.7.0, pydantic 2.14.4, git commit `6396b5b` with `dirty: true` (built before committing). The published v1.0.1 release is rebuilt from the tag commit by CI, so its hashes and clean commit metadata are recorded from that run below.

### Inno Setup installer and Windows integration

- Per-machine x64 install into `C:\Program Files\DeskBuddy` (`PrivilegesRequired=admin`, `ArchitecturesAllowed=x64compatible`, `ArchitecturesInstallIn64BitMode=x64compatible`, `MinVersion=10.0.19041`), Start Menu group `DeskBuddy` (app, README, Uninstall), optional desktop shortcut (unchecked by default), optional per-user `HKCU\Software\Microsoft\Windows\CurrentVersion\Run\DeskBuddy` autostart (unchecked by default; no duplicate Startup-folder shortcut).
- Installed Apps metadata: `DisplayName`, `DisplayVersion=1.0.1`, `Publisher=DeskBuddy`, `InstallLocation`, `DisplayIcon`, `UninstallString`, plus `InstallDate` (`yyyymmdd`), `URLInfoAbout`, `HelpLink` written post-install.
- Upgrade from v1.0.0: `UsePreviousAppDir/Group/Tasks=no`; `PrepareToInstall` removes the known legacy per-user folder `%LOCALAPPDATA%\Programs\DeskBuddy`, its Start Menu folder, desktop/Startup shortcuts, a startup value referencing the old folder, and the legacy HKCU/HKCU32/HKCU64 uninstall key. `%LOCALAPPDATA%\DeskBuddy` data is preserved.
- Uninstall: removes binaries, installer-created docs/Start Menu folder, registration and the Run value only when it points to this installation; `%LOCALAPPDATA%\DeskBuddy` is never deleted. Post-install launch uses `runasoriginaluser` so the app is not left elevated.
- Inno Setup emits its standard `UsedUserAreasWarning` because an admin-mode installer also writes optional per-user HKCU areas; the task is intentionally per-user (the installing user's hive).

### Local launch on the reference laptop — still blocked by Smart App Control

The local v1.0.1 build is **unsigned** (no code-signing certificate is available on this laptop or in repository secrets). This laptop enforces Smart App Control / Application Control, and Windows blocked both v1.0.1 packaged binaries:

```powershell
Start-Process .\dist\DeskBuddy\DeskBuddy.exe -ArgumentList '--version'
# Start-Process : This command cannot be run due to the error:
# An Application Control policy has blocked this file.

Start-Process .\release\v1.0.1\DeskBuddy-Setup-1.0.1.exe -ArgumentList '/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART'
# Start-Process : This command cannot be run due to the error:
# An Application Control policy has blocked this file.
```

- Windows CodeIntegrity Operational events `3077`/`3033`/`3089`/`3118` were recorded for the blocked v1.0.1 EXE and installer. Policy state observed earlier: `HKLM\SYSTEM\CurrentControlSet\Control\CI\Policy\VerifiedAndReputablePolicyState=1`, `UsermodeCodeIntegrityPolicyEnforcementStatus=2`.
- After the blocked launch attempts: no `DeskBuddy` process was running, `C:\Program Files\DeskBuddy` did not exist, and no installation or Run value was created.
- The security policy was deliberately **not** disabled; no AV exclusion was added. The supported fix is a publicly trusted Authenticode certificate supplied by the project owner (see [SIGNING.md](SIGNING.md)), or running from source.
- **Therefore installed lifecycle checks were NOT run on the reference laptop** (SAC blocks the unsigned installer/EXE, and the shell is not elevated). They run instead on the clean, disposable GitHub-hosted Windows runner, which does not enforce SAC; see below.

### Startup registry round-trip (real HKCU, v1.0.1 EXE)

```powershell
python scripts\verify_startup.py "D:\hamzza07x\Deskbuddy\dist\DeskBuddy\DeskBuddy.exe"
# value_name: DeskBuddy
# before: None
# enabled command: "D:\hamzza07x\Deskbuddy\dist\DeskBuddy\DeskBuddy.exe" --startup
# is_enabled: True
# registry read-back: '"D:\\hamzza07x\\Deskbuddy\\dist\\DeskBuddy\\DeskBuddy.exe" --startup' type 1
# after cleanup: None
```

## CI/CD and installed-lifecycle verification (v1.0.1)

### Main-branch verification run

GitHub Actions run [53115152239](https://github.com/hamzza07x/DeskBuddy-Private-Local-First-AI-Desktop-Companion-for-Windows-11/actions/runs/53115152239) on clean pushed commit `6875a271fe363a1df3787f4cb676f9bffccdef184ac0a7677ad4ce491f4f87f8` (1 Jan 2027) completed **success**:

- `Offline test suite (Windows, Python 3.12)` — success: `215 passed, 4 skipped`.
- `Build, validate and package release artifacts` — success: Python 3.12.10, PyInstaller 6.22.3, Inno Setup 6.7.1 (installed by Chocolatey on the runner), **45** artifact validation checks passed, `expected_signing: "unsigned"`, all three executables `NotSigned`; `build-info.json` records git commit `6875a27`, `dirty: false`, build UTC `2027-01-01T08:51:34Z`.
- `Installed-app lifecycle test on clean Windows runner` — success: `ALL INSTALLED LIFECYCLE CHECKS PASSED` on Windows Server 2025 (NT 10.0.26100), runneradmin. The attached `lifecycle-verification.txt` records silent per-machine install, upgrade from published v1.0.0 (download hash verified as `3E2F0B4E...`), removal of the legacy per-user copy/shortcuts/registration, preservation of `%LOCALAPPDATA%\DeskBuddy` markers, Start Menu/Uninstall and Desktop shortcuts, Installed Apps metadata (`InstallLocation`, `DisplayIcon`, `UninstallString`, `EstimatedSize`, `InstallDate`, `URLInfoAbout`), startup Run value, packaged EXE smoke run (exit 0; log, database and `config.json` created; monitoring disabled; startup reconciled), single-instance hand-off between two packaged processes, uninstall cleanup with data preserved, reinstall without optional tasks reusing the data folder, preserved startup preference handling, and final uninstall preserving data.
- `Publish verified GitHub release for tag` — skipped on `main` (expected; runs only for `v*` tags).

CI verification build artifacts from that run (downloaded from GitHub Actions artifacts; these are neither the local build nor the published tag assets):

| File | Bytes | SHA-256 |
| --- | ---: | --- |
| `DeskBuddy-Setup-1.0.1.exe` | 48,806,772 | `255742a91b33c59fd4bb33b3b73ef5cc9b5b9480426131510e60795892eba1cb` |
| `DeskBuddy-1.0.1-windows-x64-portable.zip` | 69,506,639 | `816db70ac01dd797c7faef5a447f3076d0d54499b13acd9c490996b5616ffc4e` |

Portable inner `DeskBuddy.exe`: 9,026,652 bytes, SHA-256 `232d2171b249e36674cffbe803764a828ea7b691f4870cd2e0a994e24082abd7` (950 ZIP entries). CI build hashes differ from the local build because the clean runner used Inno Setup 6.7.1 (local: 6.7.3) and fresh build artifacts; the published tag build is rebuilt separately and recorded below.

An earlier main run ([53114332470](https://github.com/hamzza07x/DeskBuddy-Private-Local-First-AI-Desktop-Companion-for-Windows-11/actions/runs/53114332470)) failed in the lifecycle verifier *after* uninstall because `Set-StrictMode -Version Latest` throws when the removed HKCU Run value is read as a missing property. The installer itself passed install/upgrade/smoke/single-instance checks in that run. The verifier now uses a null-safe `Get-DeskBuddyRunValue` helper (covered by `tests/test_packaging.py`) and run `53115152239` passed end to end.

### Published v1.0.1 release (tag build)

Tag workflow run [53117119127](https://github.com/hamzza07x/DeskBuddy-Private-Local-First-AI-Desktop-Companion-for-Windows-11/actions/runs/53117119127) on tag `v1.0.1` (commit `ee415ab3717f0d7662eb222bb0cd816083a5ef8e5a7bdafe09e1e044ccf9a4ae`) completed **success**:

- `Offline test suite (Windows, Python 3.12)` — success (`215 passed, 4 skipped`).
- `Build, validate and package release artifacts` — success: build UTC `2027-01-01T09:10:34Z`, Python 3.12.10, PyInstaller 6.22.3, Inno Setup 6.7.1, **45** artifact validation checks passed, `expected_signing: "unsigned"`, `git.describe: "v1.0.1"`, `git.dirty: false`.
- `Installed-app lifecycle test on clean Windows runner` — success: `ALL INSTALLED LIFECYCLE CHECKS PASSED`, including the per-user v1.0.0 → per-machine v1.0.1 upgrade path.
- `Publish verified GitHub release for tag` — success: created the non-draft, non-prerelease [v1.0.1 release](https://github.com/hamzza07x/DeskBuddy-Private-Local-First-AI-Desktop-Companion-for-Windows-11/releases/tag/v1.0.1) with all six assets and appended the CI lifecycle summary to `RELEASE_NOTES.md`.

All six published assets were downloaded from the release on the reference laptop and re-hashed; `SHA256SUMS.txt` matched both packages exactly:

| Asset | Bytes | SHA-256 |
| --- | ---: | --- |
| `DeskBuddy-Setup-1.0.1.exe` | 48,807,755 | `3eecc1ffd6feb7c2f81256bb7202595f3735e3946ff2cf462c034fc3950a3483` |
| `DeskBuddy-1.0.1-windows-x64-portable.zip` | 69,505,685 | `522199bba375012377c63470879c7fdff792ff76b71343c8ba09b9d512cf994d` |
| `build-info.json` | 7,480 | `7b11db73e5655bbd6ed84d3f49aef5d92502cb98a9fea61d3e76ee5f491a3a6b` |
| `lifecycle-verification.txt` | 12,401 | `935d5fd3d9d75db4b1169a51dd5ed0fb20c7cf87bb1e94c9d26c5a72db46c9cb` |
| `RELEASE_NOTES.md` | 5,040 | `174132c004bdb94c5a8a8d7336bd48810bb14a9a902b1764c964dfac0fc1e79b` |
| `SHA256SUMS.txt` | 199 | `14c698c8d881ea4eebbfa4e3601afa43fc97913a5c3e44eb5fc3764138787be6` |

Published portable inner `DeskBuddy.exe`: 9,026,652 bytes, SHA-256 `42ad3cc6227fcf8de5a981dd6f6046d1b0e0e6d475f475843503e7b0af860482` (same hash in `build-info.json` and the ZIP payload). App EXE, portable inner EXE and installer are all `NotSigned` (`expected_signing: "unsigned"`); the lifecycle log ends with `ALL INSTALLED LIFECYCLE CHECKS PASSED` and the appended upgrade-path line. These published hashes differ from both the local build and the main-branch CI verification build because each build ran separately on a different runner/installer state; always verify against the release's `SHA256SUMS.txt` and `build-info.json`.

## Manual / script checks

- **UI screenshots:** `python scripts\ui_screenshots.py` seeds a temporary data folder with synthetic activity, opens all five dashboard pages with the native Windows Qt platform, and writes `docs/screenshots/{overview,activity,insights,reports,settings,mascot}.png`. No real screen content is involved. Regenerated 1 January 2027 for v1.0.1 and visually reviewed: the dashboard shows DeskBuddy 1.0.1, Insights renders facts as clean label/value pairs, Reports highlights the selected report, and Settings shows the model catalog.
- **CLI:** `python run_deskbuddy.py --version` prints `DeskBuddy 1.0.1` (exit 0); `python run_deskbuddy.py --help` lists all flags including `--smoke-test [SECONDS]` and exits 0. The frozen windowed EXE now attaches to a parent console when present (or silently drops informational output when none exists) instead of crashing on `sys.stdout is None`; covered by `tests/test_core.py`.
- **Launch assets:** `python scripts\make_launch_carousel.py --out <folder>` renders **three** sparse 1080 × 1350 slides (slide 1–2 text on brand background, slide 3 embeds the regenerated v1.0.1 `docs/screenshots/insights.png`). The three PNGs (`DeskBuddy-Carousel-1.png`, `-2.png`, `-3.png`, 213,971 / 172,395 / 381,668 bytes) and the short `linkedin.txt` post + 3-slide alt text (1,496 bytes) are on `C:\Users\hamzz\OneDrive\Desktop`; all three slides and the text were visually inspected.
- **Assets:** `assets/` are rendered by `python scripts\make_assets.py` (offscreen Qt for the mascot, Pillow for text).
- **Single instance:** lock/mutex behaviour is unit-tested, and real two-process hand-off of the packaged installed EXE is exercised by the installed lifecycle verifier in CI.
- **Signing pipeline:** `scripts\sign_windows.ps1` is implemented (SignTool SHA-256 + RFC 3161 timestamping + `verify /pa /all` + `Get-AuthenticodeSignature`, PFX/thumbprint from environment variables, secret-safe cleanup) and covered by static tests, but has **not** been executed with a real certificate because no publicly trusted certificate is available.

## What is not covered by the recorded runs

- **Code signing and Smart App Control/SmartScreen acceptance.** No publicly trusted code-signing certificate exists in the environment; v1.0.1 is explicitly unsigned (`NotSigned`). The signing pipeline is implemented but unverified against a real certificate/TSA. Even with a certificate, Smart App Control acceptance and SmartScreen reputation are controlled by Microsoft and cannot be guaranteed.
- **Installed-app lifecycle on the reference laptop.** Blocked by SAC and missing elevation, as described above. It is verified on the clean GitHub-hosted Windows runner instead; that runner does not enforce SAC, so it proves install/upgrade/uninstall/runtime behaviour, not SAC trust.
- **Live SMTP delivery to an external provider.** The email service is tested end-to-end against a scripted SMTP double (TLS, auth, preview, approval, duplicate guard, retries, auto-send), but no real Gmail/Outlook/other account was used because that requires the user's credentials and outbound SMTP access.
- **Real user-desktop capture over several hours / multi-monitor topologies.** Capture gating, lock-screen skip, exclusions, dedupe and retention are covered with injected desktop/window doubles and synthetic images; the live UI screenshot script opens a real Qt window on the native Windows platform.

## Historical v1.0.0 record (27 December 2026)

- Offline suite: `182 passed, 4 skipped in 25.51s` (186 collected); clean clone and GitHub Actions run [52061267358](https://github.com/hamzza07x/DeskBuddy-Private-Local-First-AI-Desktop-Companion-for-Windows-11/actions/runs/52061267358) passed on commit `1fe572b`.
- Live AI suite: 4 passed in 239.41 s; live 4B end-to-end: 2 passed, 2 deselected in 133.58 s (details in the baseline section above and [BENCHMARKS.md](BENCHMARKS.md)).
- Packaging: PyInstaller onedir EXE `A9AE57119292895A4F581E1AEB578EB525A947E1C91CBEBAE83AE94BC6832540` (9,585,963 bytes); installer `DeskBuddy-Setup-1.0.0.exe` 46,824,459 bytes SHA-256 `3E2F0B4EB676ADD55C52253640AB1D5A80FC02B09D0B9574FD4EC20E7E281E09`; portable ZIP 65,876,375 bytes SHA-256 `8058F49BD571E5EE84BECFCE5117BF90577821CD7BA49D99DF7DAC0DAA2E92B2`. Published as [v1.0.0](https://github.com/hamzza07x/DeskBuddy-Private-Local-First-AI-Desktop-Companion-for-Windows-11/releases/tag/v1.0.0).
- Both unsigned v1.0.0 binaries were blocked on the reference laptop by Smart App Control; the v1.0.0 installer was a per-user install (`PrivilegesRequired=lowest`, `%LOCALAPPDATA%\Programs\DeskBuddy`) without the v1.0.1 Installed Apps metadata, migration handling, diagnostics and CI lifecycle verification.
