# Testing & Verification

This page records how DeskBuddy is tested, the exact commands, and what was actually observed on the reference laptop. Numeric benchmark results live in [BENCHMARKS.md](BENCHMARKS.md).

- **OS:** Windows 11 (64-bit), Windows PowerShell 5.1
- **Python:** 3.12.10 (global interpreter; no virtualenv used for the recorded runs)
- **Key packages:** `PySide6-Essentials 6.12.1`, `pydantic 2.14.4`, `pytest 9.2.0`, `pytest-qt 4.5.0`, `PyInstaller 6.22.3`, `keyring 25.7.0`, `APScheduler 3.11.4`, `mss 10.2.0`, `Pillow`, `numpy`, `psutil`, `requests`, `Jinja2`
- **Local AI:** Ollama `0.40.26`, models `qwen3-vl:2b-instruct` (1.9 GB) and `qwen3-vl:4b-instruct` (3.3 GB), CPU inference
- **Packaging:** PyInstaller 6.22.3, Inno Setup 6.7.3
- **Recorded runs:** 26–27 December 2026, from the moved project root `D:\hamzza07x\Deskbuddy` (the same files were tested at the original path earlier; counts below are from the final tree after the CLI fix)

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

### Offline suite (recorded 27 Dec 2026)

```powershell
python -m pytest -q
# 182 passed, 4 skipped in 25.51s
```

The 4 skipped tests are `tests/test_live_ai.py`, which is gated by `DESKBUDDY_LIVE_AI=1`. Collection is 186 tests total (182 offline + 4 live).

### Clean-clone and CI verification (recorded 27 Dec 2026)

```powershell
git clone --depth 1 https://github.com/hamzza07x/DeskBuddy-Private-Local-First-AI-Desktop-Companion-for-Windows-11.git repo-verify
cd repo-verify
python -m pytest -q
# 182 passed, 4 skipped in 22.89s  (commit 1fe572b)
```

- A clean clone of the public repository runs the full offline suite with no extra files. This check caught a real packaging bug in the first push: the unanchored `reports/` rule in `.gitignore` had excluded the `app/reports/` source package (6 files, including both Jinja templates) from Git. The rule is now anchored to the project root (`/reports/`, `/data/`, `/logs/`, `/runtime/`) and the package is tracked. The v1.0.0 tag was moved to the fixed commit.
- GitHub Actions [workflow run 52061267358](https://github.com/hamzza07x/DeskBuddy-Private-Local-First-AI-Desktop-Companion-for-Windows-11/actions/runs/52061267358) on `windows-latest` with Python 3.12 passed all steps: checkout, Python setup, dependency install and `python -m pytest -q`, on commit `1fe572b`. Earlier runs on `74b7dad` and `39f94d0` failed before running tests because `actions/checkout@v4` cannot check out GitHub's SHA-256 object-format repository; the workflow now uses `actions/checkout@v7` (v6.0.3 or later is required) and `actions/setup-python@v7`.

### Live suite (recorded 26 Dec 2026, Ollama 0.40.26, both Instruct models installed)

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

An earlier version of the benchmark used a plain prompt without schema-constrained JSON and a 260-token cap. Under that setup the 4B model's reply was cut off before the JSON closed and failed validation (`valid_json=false`), while the 2B reply passed only after fence repair. The benchmark now mirrors production (same prompts, `ANALYSIS_JSON_SCHEMA`, configured `num_predict`).

### Live 4B end-to-end run (recorded 26 Dec 2026)

```powershell
$env:DESKBUDDY_LIVE_AI = "1"
$env:DESKBUDDY_LIVE_MODEL = "qwen3-vl:4b-instruct"
python -m pytest tests/test_live_ai.py -q -s -k "status or process_one"
# 2 passed, 2 deselected in 133.58s (0:02:13)
```

- `LIVE_STATUS`: `effective_model=qwen3-vl:4b-instruct`, `free_ram_mb=6875.0`, `fits_ram=true`, `checked_at=2026-12-26T09:41:14`.
- `.LIVE_ANALYSIS`: `status=analyzed`, `analysis_attempts=1` (single attempt, one generation, no repair call), `inference_ms=132639.4`, `prompt_tokens=1640`, `eval_tokens=192`, application `Desktop IDE`, category `Programming`, classification `productive`, `confidence=0.95`. The 4B model returned an empty `timestamp` string; the stored timestamp was again `2026-12-26T09:00:00` (the real capture time), asserted by the test.
- Report rows: `reports/2026/12/2026-12-26.html` and `.txt`, coverage 1.0 min, observed 1.0 min, 1 analyzed capture. The 4B run took 132.6 s versus 57.4 s for 2B in the same pipeline.

## Test matrix

`tests/test_live_ai.py` is skipped unless `DESKBUDDY_LIVE_AI=1`; the other 182 tests always run offline (186 collected in total).

| Test file | Tests | Coverage |
| --- | --- | --- |
| `tests/test_configuration.py` | 14 | Hardware-profile defaults (interval, resolution, retention, CPU-first, concurrency 1, token budget/timeout), loopback-only AI URL, model-tag validation, low-resource overrides, capture/schedule/mascot bounds, privacy rule cleanup and default sensitive-app coverage, auto-send approval record and recipient-change revocation, bad email/host rejection, atomic config save, corrupt-file backup and fallback, invalid-value fallback. |
| `tests/test_database.py` | 18 | Schema v2 creation in WAL mode, idempotent migrations, refusal of newer schemas, settings mirror, screenshot insert/update/field guard, pending recovery and day counts, analysis round-trip, duplicate captures inheriting the original analysis, pHash queries, application tracking, session replace/decode, daily summary/recommendations, report upsert/listing, email record lifecycle, SQLite unique indexes blocking duplicate sent/in-flight mail, failed-email retry with new token, error redaction and metric aggregation, cascade delete. |
| `tests/test_core.py` | 20 | Runtime path layout and helpers, screenshot/report path confinement, data-root override, frozen `%LOCALAPPDATA%` + `_MEIPASS` resolution, memory credential store, scoped SMTP account key with hidden password, keyring store service name, event bus delivery/isolation, startup manager with fake `winreg` (enable/disable/sync/value name/error wrapping), real HKCU registry round-trip under a unique value name, launch-command building for source/frozen, single-instance names scoped to resolved data root, mutex exclusion and idempotent release, CLI `--help`/`--version` without starting Qt (including literal `%LOCALAPPDATA%` rendering). |
| `tests/test_capture_privacy.py` | 28 | Resize-only-downscale, JPEG/WebP encoding, inference JPEG preparation, pHash stability, blank-frame detection, duplicate detector choosing closest match, exclusion rules (sensitive apps, titles, self-exclusion, custom wildcards), capture consent/monitoring gate, schedule windows, excluded app skipped *before* grabbing, locked/secure desktop skip, fail-closed when the lock check raises, stored file + metadata, dedupe on/off, blank-frame skip, grab-failure handling, low-disk skip, secret detection (cards, markers, OTP), sensitive-result scrubbing, verified retention deletion, unanalyzed expiry, path-escape refusal, purge-all verification, monitoring state transitions, delete-today and delete-all captures. |
| `tests/test_ai.py` | 34 | JSON extraction (fenced/trailing commas/non-JSON), schema validation, confidence clamping, list/bool coercion, fallback application; Ollama client loopback enforcement, request payload/metrics parsing, schema→`json` fallback on HTTP 400, error mapping, unavailable server; model listing/finding, pull progress and cancellation; resource deferral on RAM/CPU; model status ready/missing/offline/non-vision, pull approval requirement, model catalog, synthetic benchmark image; `benchmark_model` uses production prompt, JSON schema, configured `num_predict`, CPU-only options and unloads afterwards; analyzer success persistence and request shape (768-token budget, 900 s timeout, capture-timestamp authority), JSON repair without resending the image, retries→failure, server deferral, expired file, sensitive scrub + immediate purge, low-confidence policy, low-resource budget, delete-after-analysis, bounded queue and dedupe, worker thread lifecycle, inference-interval skipping. |
| `tests/test_activity_reports.py` | 20 | Canonical 16 categories and alias mapping, related-category clusters, enrichment policies (low confidence → uncertain, idle/uncertain category → uncertain, description prefixing, capture timestamp wins over model timestamp), duration credit caps/final 60 s, cross-cluster relatedness, session segmentation/merging/splitting, low-confidence judgements ignored in session scoring, aggregator observed/unknown time and distributions, daily analyzer sections A–H with evidence, determinism, empty-day honesty, low-confidence recommendation, refresh-if-changed, report generator writing self-contained HTML + TXT, `date`/`datetime` inputs, empty-day and regeneration behaviour, wrapped failures, HTML escaping of model text. |
| `tests/test_email.py` | 26 | Configuration validation, password stored in credential store and absent from config, missing-password handling, STARTTLS and SSL flows, auth/network error mapping, explicit test email with no attachments, disabled-email refusal, preview generation without sending, re-preview token rotation, approval token/address checks, recipient-change invalidation, approved send delivering text + HTML + report attachment only (never screenshots), attachment-disabled send, duplicate-send prevention in service and DB, report-change invalidation, transient retry then success, bounded retries then failure/retry, single-step approve+send, auto-send eligibility/no-approval no-op/single send/disabled/failure reporting. |
| `tests/test_mascot.py` | 12 | Exactly seven states and metadata, state coercion, transparent and state-specific rendering, status badge, frameless/topmost/tool/non-focus flags + native `WS_EX_NOACTIVATE`/`WS_EX_TOOLWINDOW`, size/opacity clamping, base-state mapping, flash/revert/supersede/timer revert, persistent monitoring indicator, animation and low-resource 15 fps timer, position clamping, context-menu actions and signals. |
| `tests/test_ui.py` | 10 | Five-page navigation (Overview, Activity Timeline, Productivity Insights, Reports, Settings), Settings AI/email sections, toast + capture-failure notification, flashing all seven states, controller event → mascot/window updates, report generation + Reports selection + Insights facts rendering, pause/resume monitoring, empty-day report guard, `_compute_base_state` indicators, mascot position persistence. |
| `tests/test_live_ai.py` | 4 (live only) | Real `ModelManager.refresh_status` against loopback Ollama (`LIVE_STATUS`), real `ScreenshotAnalyzer.process_one` end-to-end on 2B (or `DESKBUDDY_LIVE_MODEL`) with report generation (`LIVE_ANALYSIS`), and real benchmark runs for `qwen3-vl:2b-instruct` and `qwen3-vl:4b-instruct` (`LIVE_BENCHMARK`). |

## Packaging verification

Recorded 27 Dec 2026 on the reference Windows 11 laptop, from `D:\hamzza07x\Deskbuddy`.

### PyInstaller build

```powershell
python -m pip install -r requirements-dev.txt
python -m PyInstaller --noconfirm --clean DeskBuddy.spec
```

- Result: exit code 0, build 100.8 s. `dist\DeskBuddy\DeskBuddy.exe` is **9,585,963 bytes**, SHA-256 `A9AE57119292895A4F581E1AEB578EB525A947E1C91CBEBAE83AE94BC6832540`; the whole `dist\DeskBuddy` folder (onedir + windowed) is **150 MB**.
- Version resource: ProductName `DeskBuddy`, ProductVersion `1.0.0`, FileVersion `1.0.0`, FileDescription `DeskBuddy - private local AI desktop companion`.
- Bundled content verified in `dist\DeskBuddy\_internal`: `app\reports\templates\report.html.j2` and `report.txt.j2`, `assets\{deskbuddy.ico,deskbuddy.png,tray.png}`, keyring metadata folders, and in `PYZ.pyz` 64 `app.*` modules plus `keyring.backends.Windows` and `win32ctypes.pywin32.win32cred` (with the other `pywin32`-free `win32ctypes` shims). The bundled `app.main` help string contains the escaped `%%LOCALAPPDATA%%` fix, so the rebuilt EXE carries the CLI fix too.
- `build\DeskBuddy\warn-DeskBuddy.txt` has 316 lines, all expected optional/platform-conditional imports (for example POSIX-only `pwd`, optional `pywintypes`).

### Inno Setup installer

```powershell
& 'C:\Users\hamzz\AppData\Local\Programs\Inno Setup 6\ISCC.exe' installer\DeskBuddy.iss
```

- Inno Setup 6.7.3, compile exit code 0 in 98.125 s.
- Output: `installer\output\DeskBuddy-Setup-1.0.0.exe`, **46,824,459 bytes**, SHA-256 `3E2F0B4EB676ADD55C52253640AB1D5A80FC02B09D0B9574FD4EC20E7E281E09`; VersionInfo ProductName `DeskBuddy`, ProductVersion/FileVersion `1.0.0.0`, FileDescription `DeskBuddy Setup`.
- Per-user install (`PrivilegesRequired=lowest`), default folder `%LOCALAPPDATA%\Programs\DeskBuddy`, optional desktop shortcut and optional startup task (both unchecked by default). The uninstaller removes the `DeskBuddy` Run value and asks whether to keep `%LOCALAPPDATA%\DeskBuddy` data.

### Startup registry round-trip (real HKCU)

```powershell
python scripts\verify_startup.py "D:\hamzza07x\Deskbuddy\dist\DeskBuddy\DeskBuddy.exe"
```

```text
value_name: DeskBuddy
before: None
enabled command: "D:\hamzza07x\Deskbuddy\dist\DeskBuddy\DeskBuddy.exe" --startup
is_enabled: True
registry read-back: '"D:\\hamzza07x\\Deskbuddy\\dist\\DeskBuddy\\DeskBuddy.exe" --startup' type 1
after cleanup: None
```

The script wrote the real value under `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`, read it back as `REG_SZ` (type 1), verified the command, and restored the previous `None`. The value was confirmed absent afterwards.

### Frozen EXE and installer launch on this laptop — blocked by Application Control

Both packaged binaries are **unsigned**. This laptop has Smart App Control / Application Control enforced, and the OS blocked both launches:

```powershell
Start-Process .\dist\DeskBuddy\DeskBuddy.exe -ArgumentList '--version'
# Start-Process : This command cannot be run due to the error:
# An Application Control policy has blocked this file.

Start-Process .\installer\output\DeskBuddy-Setup-1.0.0.exe `
  -ArgumentList '/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART','/DIR="C:\...\db-install"','/TASKS=""'
# Start-Process : This command cannot be run due to the error:
# An Application Control policy has blocked this file.
```

- CodeIntegrity Operational log confirms the blocks on 27 Dec 2026: event 3077 at 10:04:41 (EXE) and 10:05:08 (installer) report that the files did not meet the signing level / code-integrity policy. Policy state observed earlier: `HKLM\SYSTEM\CurrentControlSet\Control\CI\Policy\VerifiedAndReputablePolicyState=1`, `UsermodeCodeIntegrityPolicyEnforcementStatus=2`.
- After the blocked launch attempts: no `DeskBuddy` process was running, no install folder was created, `%LOCALAPPDATA%\Programs\DeskBuddy` did not exist, and no `HKCU\...\Run\DeskBuddy` value was written.
- The security policy was deliberately **not** disabled. Signing the EXE and installer with a trusted code-signing certificate, or running from source, is the supported path on such a machine.
- **Not runtime-verified on this laptop:** the frozen EXE's onboarding window, tray/Pip rendering from `_internal`, the installer wizard, silent install/uninstall, and two frozen instances. **Verified instead:** clean builds, payload/version/template/asset/keyring inspection, the real startup registry command produced for the frozen EXE path, and the complete automated suite run from source.

## Manual / script checks

- **UI screenshots:** `python scripts/ui_screenshots.py` seeds a temporary data folder with synthetic activity, opens all five dashboard pages with the native Windows Qt platform, and writes `docs/screenshots/{overview,activity,insights,reports,settings,mascot}.png`. No real screen content is involved. The assets in `assets/` are rendered by `python scripts/make_assets.py` (offscreen Qt for the mascot, Pillow for text). Regenerated 26 Dec 2026 after the final UI fixes and visually reviewed: Insights renders facts as clean label/value pairs, Reports highlights the selected report and shows its details, and Settings shows the updated model catalog.
- **Startup registry:** `python scripts/verify_startup.py [path\to\DeskBuddy.exe]` writes `HKCU\Software\Microsoft\Windows\CurrentVersion\Run\DeskBuddy` with the real command, reads it back, verifies it, and restores the previous state (see recording above).
- **CLI:** `python run_deskbuddy.py --version` prints `DeskBuddy 1.0.0` (exit 0); `python run_deskbuddy.py --help` lists all flags and exits 0. A literal `%LOCALAPPDATA%` in the `--data-dir` help text previously crashed `--help` with `ValueError: unsupported format character`; the percent signs are now escaped for argparse, covered by `test_cli_help_and_version_work_without_starting_qt`, and included in the rebuilt EXE.
- **Launch assets:** `python scripts/make_launch_carousel.py --out <folder>` renders four 1080 × 1350 slides from the real dashboard screenshots and the Pip asset. The slides, `linkedin.txt` (SEO/AEO post, 2,671 characters, first comment, alt text) and `github.txt` (repo title, About description, topics) are in `C:\Users\hamzz\OneDrive\Desktop\DeskBuddy-Launch`.
- **Single instance:** exercised at the lock level in `test_core.py` (real Win32 mutex in temp-scoped names) and covered by the `notify_existing_instance` code path; launching two frozen EXE copies could not be exercised on this machine because of the Application Control policy described above.
- **Automated CI:** `.github/workflows/tests.yml` runs the offline suite on `windows-latest` with Python 3.12 for pushes and pull requests. The run for commit `1fe572b` (27 Dec 2026) completed with conclusion `success`; see [Actions](https://github.com/hamzza07x/DeskBuddy-Private-Local-First-AI-Desktop-Companion-for-Windows-11/actions) for later runs.
- **GitHub release:** [`v1.0.0`](https://github.com/hamzza07x/DeskBuddy-Private-Local-First-AI-Desktop-Companion-for-Windows-11/releases/tag/v1.0.0) was published on 27 Dec 2026 with `DeskBuddy-Setup-1.0.0.exe` (46,824,459 bytes) and `DeskBuddy-1.0.0-windows-x64-portable.zip` (65,876,375 bytes). The SHA-256 digests computed by GitHub for the uploaded assets match the local hashes recorded in the packaging section above (`3E2F0B4E...E281E09` and `8058F49B...A2E92B2`). The tag points at fixed commit `1fe572b`.

## What is not covered by the recorded runs

- **Live SMTP delivery to an external provider.** The email service is tested end-to-end against a scripted SMTP double (TLS, auth, preview, approval, duplicate guard, retries, auto-send), but no real Gmail/Outlook/other account was used because that requires the user's credentials and outbound SMTP access.
- **Frozen EXE runtime, installer execution and uninstall** on the reference laptop: both binaries were blocked from launching by Smart App Control (see [Packaging verification](#packaging-verification)). The PyInstaller build, bundled files, version resources and registry startup command were verified structurally; the full application was verified from source.
- **Real user-desktop capture over several hours / multi-monitor topologies.** Capture gating, lock-screen skip, exclusions, dedupe and retention are covered with injected desktop/window doubles and synthetic images; the live UI screenshot script opens a real Qt window on the native Windows platform.
- **Code signing.** The EXE and installer are unsigned.
