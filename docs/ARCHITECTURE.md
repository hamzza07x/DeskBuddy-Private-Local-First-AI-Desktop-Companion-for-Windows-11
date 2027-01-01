# DeskBuddy Architecture

DeskBuddy is a single-process Windows desktop application. A PySide6 GUI thread owns all widgets, while background services (capture scheduler, single AI worker, report scheduler, maintenance timer) run on Python threads and communicate with the UI through a thread-safe event bus bridged into Qt signals. SQLite (WAL mode) is the single source of truth.

```
┌──────────────────────────── Qt main thread ────────────────────────────┐
│ MainWindow (sidebar + 5 pages + toast)   MascotWindow (Pip)   TrayIcon │
│ DeskBuddyController ── _EventBridge (queued Qt signal) ── UI refresh   │
└───────────────▲────────────────────────────────────────────▲───────────┘
                │ EventBus (in-process pub/sub)               │ QTimer polls
┌───────────────┴────────────────────────────────────────────┴───────────┐
│                       DeskBuddyApplication (core)                      │
│  ConfigManager · PrivacyControls · RetentionManager · EventBus · DB     │
│  APScheduler: capture job, maintenance job, report job                  │
│  CaptureWorker thread ──► ScreenshotAnalyzer worker thread              │
│  ResourceMonitor (psutil, cached samples) · ModelManager · EmailService │
└─────────────────────────────────────────────────────────────────────────┘
```

## Modules

| Area | Files | Responsibility |
| --- | --- | --- |
| Entry | `run_deskbuddy.py`, `app/main.py` | CLI flags, data-root resolution, logging, single-instance lock, activation server, Qt bootstrap, shutdown. |
| Core | `app/core/` | `paths.py` (layout, path containment), `configuration.py` (Pydantic settings), `event_bus.py`, `credentials.py` (keyring/Memory stores), `startup_manager.py` (HKCU Run), `single_instance.py` (named mutex + QLocalServer), `logging_config.py` (rotating logs with redaction), `application.py` (composition root). |
| Capture | `app/capture/` | `screenshot_engine.py` (mss capture, save, pHash dedupe, DB row), `capture_scheduler.py` (APScheduler), `windows.py` (foreground window, idle/lock/secure desktop checks), `deduplication.py` (64-bit pHash, Hamming distance), `image_processing.py` (resize/encode/EXIF strip). |
| AI | `app/ai/` | `ollama_client.py` (loopback HTTP client), `model_manager.py` (hardware detection, status, install/pull, benchmarks), `response_validator.py` (Pydantic schema + JSON extraction), `screenshot_analyzer.py` (single worker queue, retries, persistence, sensitive handling), `resource_monitor.py` (RAM/CPU pressure), `analysis_prompts.py`. |
| Privacy | `app/privacy/` | `exclusion_manager.py` (fnmatch patterns), `privacy_controls.py` (pre-capture checks, data deletion, summaries), `sensitive_content.py` (Luhn/secret/OTP scan + scrub), `retention_manager.py` (verified file deletion). |
| Activity | `app/activity/` | `activity_classifier.py` (canonical categories, confidence policy, enrichment), `session_manager.py` (credit durations, segment/session grouping), `activity_aggregator.py` (distribution, timeline data). |
| Reports | `app/reports/` | `daily_analyzer.py` (deterministic sections A–H), `charts.py` (inline SVG charts), `report_generator.py` (Jinja2 HTML/TXT, snapshot + DB row), `templates/report.html.j2`, `templates/report.txt.j2`. |
| Email | `app/email/email_service.py` | SMTP (STARTTLS/SSL), connection test, test email, preview, approval, send, retry/backoff, auto-send eligibility, duplicate-send guard. |
| Database | `app/database/` | `migrations.py` (schema v2, indexes/triggers), `database.py` (parameterized queries, transactions, summaries, email/report records, metrics, errors), `models.py` (insert/analysis DTOs). |
| Mascot | `app/mascot/` | `states.py` (7 states + metadata), `renderer.py` (QPainter Pip, status pill, state expressions), `window.py` (frameless, translucent, always-on-top, non-activating, draggable, context menu). |
| UI | `app/ui/` | `theme.py` (palette + QSS), `widgets.py` (cards, pills, toggles, chart widgets, toast, banner), `main_window.py`, `controller.py`, `tray.py`, `dialogs.py` (onboarding, confirms, report preview, password prompt), `views/overview.py`, `views/activity.py`, `views/insights.py`, `views/reports.py`, `views/settings.py`, `async_utils.py` (TaskRunner). |
| Utils | `app/utils/` | `time_utils.py`, `text_similarity.py` (tokenization + Jaccard/overlap for session grouping). |

## Threading model

- **Qt main thread:** all widgets, pages, dialogs and the controller. Background work never touches widgets directly. `TaskRunner` executes UI-initiated jobs (report generation, model status/pull, connection tests, deletions) on a `QThreadPool`/worker thread and delivers results through Qt signals.
- **CaptureWorker:** managed by `DeskBuddyApplication`; invoked by the APScheduler capture job. It performs the pre-capture checks, grabs the screen, dedupes, stores the row and submits the screenshot id to the AI queue. Events (`capture`, `capture_skipped_private`, etc.) are published on the bus.
- **ScreenshotAnalyzer worker:** one daemon thread with a bounded queue (`max_queue_size`, effective limit halved in low-resource mode). It consumes pending screenshots one at a time, checks model status and resource pressure, runs inference with retries, and persists results atomically. Pending rows are re-polled so a restart never loses queued work.
- **APScheduler:** capture interval job (parameterized by `capture.interval_seconds`), maintenance job (retention cleanup, resource sampling) and daily report job (checks `report.daily_report_time`, `auto_generate`, and auto-email eligibility).
- **EventBus → UI:** `DeskBuddyController` subscribes to the bus and republishes onto a Qt `Signal` owned by a QObject living in the main thread, so slot handling is queued and thread-safe.

## Capture flow

1. Scheduler fires → `DeskBuddyApplication._capture_job` asks `PrivacyControls`/`monitoring_state()` whether capture is allowed: onboarding complete, monitoring enabled, schedule window (if enabled), desktop not locked / not on secure desktop (fails closed when the check errors).
2. Foreground window metadata (app name, process name, window title) is read via Win32. Title/exe rules from `PrivacySettings` reject excluded windows **before** any pixels are read; a `capture_skipped_private` event is emitted.
3. `ScreenshotEngine` captures the active monitor (or all monitors), resizes to `max_dimension` without upscaling, encodes JPEG/WebP, computes a 64-bit difference hash (dHash via Pillow + numpy), checks disk space, and compares against recent captures (`dedupe_window_minutes`, Hamming ≤ `dedupe_hamming_threshold`). Near-duplicates store a row with `status='duplicate'`, `file_path=NULL`, `duplicate_of=<id>` and inherit the original's analysis during session building.
4. New images are written to `data/screenshots/YYYY/MM/DD/screenshot_HHMMSS_<suffix>.jpg` and inserted into `screenshots` with `status='pending'`, then enqueued for analysis.

## AI inference flow

- `ModelManager.refresh_status` finds `ollama(.exe)`, checks `/api/version`, `/api/tags`, optionally `/api/show` (vision capability), and `/api/ps` (loaded models). It reports structured hints for missing installation, stopped server, missing model or insufficient RAM. If `auto_start_ollama` is true (or the user requests it), it can start `ollama serve` detached. A server process started by DeskBuddy is tracked under a lock and stopped on clean application shutdown (`taskkill /PID <pid> /T /F` on Windows when it started successfully, otherwise terminate/wait); an Ollama server that was already running belongs to the user and is never stopped by DeskBuddy.
- `pull_model(model, approved=True)` refuses to download without explicit approval; it streams `/api/pull` progress events. Model choices are validated tags (`qwen3-vl:2b-instruct`, `qwen3-vl:4b-instruct`, ...).
- `OllamaClient.chat` POSTs to `/api/chat` with base64 image(s), `stream: false`, `think: false`, `keep_alive`, and a JSON schema in `format`; if the server rejects the schema with HTTP 400 it falls back to `format: "json"`. Options: `temperature 0`, `num_ctx 4096` (configurable), `num_predict 768` (configurable; enough for the 4B model to close its JSON on CPU), `num_thread` from settings, and `num_gpu: 0` for CPU mode. The default per-request timeout is 900 s. Non-loopback base URLs are rejected at construction.
- `ScreenshotAnalyzer._infer_with_retries` prepares the image (`prepare_for_inference`, max 1280 px for standard / 960 px in low-resource mode, quality 84), calls chat, extracts JSON, validates with Pydantic, and on `ValidationError`/malformed JSON issues one repair prompt including the validation errors. Network/availability failures raise a deferral path: the row returns to `pending` with a reason, retried later instead of failing permanently. Hard failures after retries mark the row `failed` and log to `error_logs`.
- Confidence policy: `< 0.55` is forced to `uncertain`; `Idle or Uncertain` category is forced to `uncertain`; low-confidence descriptions retained in reports are prefixed `Uncertain:`. Keyword/alias mapper canonicalizes categories (e.g., "studying"/"study"/"exam" → `University Work`).
- Sensitive scan (`guard_sensitive_content`): Luhn-valid card numbers, secret markers and OTP-like patterns in descriptions/observations trigger scrubbing. When flagged, `_handle_sensitive` deletes the raw file, stores a scrubbed analysis with `sensitive_content_detected=1`, and marks the screenshot `sensitive`.
- After persistence, the affected day's sessions are rebuilt (`_rebuild_day`) and events (`analysis_complete`, `day_updated`) update the UI. `retention.purge_screenshot_file` deletes the raw file immediately when `delete_after_analysis` is enabled.

## Session and duration model

- **Observations:** analyzed screenshots plus duplicates (which inherit the original's analysis fields). Sensitive/failed/pending rows are not observations.
- **Credit:** each observation is credited with the time until the next observation, capped at `CREDIT_CAP_SECONDS = 300`; the last observation of the day gets `INITIAL_CREDIT_SECONDS = 60`. Credit is computed over the whole day in order (so the last observation of a session is credited up to the next day's first observation, capped), then assigned to the session containing that observation.
- **Coverage:** first observation timestamp → last credited end. `unknown_seconds = coverage - observed_seconds`.
- **Segments:** consecutive observations join if the gap to the previous observation's credited end is ≤ 300 s **and** they are related. Sessions merge related segments when the gap from the previous segment's credited end is ≤ 900 s.
- **Relatedness:** same application, shared meaningful keywords (token similarity with stop-word filtering), same canonical category, or related-category cluster plus shared keywords.
- **Outputs:** `activity_sessions` rows (date, start/end, estimated duration, dominant app/category/classification, observation count, titles/observations JSON, evidence summary) feed the dashboard timeline, insights and reports.

## Daily analyzer and reports

- `DailyAnalyzer.analyze_day(day)` builds a deterministic `analysis` dict from stored observations/sessions (no LLM call): `report_date`, `generated_at`, `generated_by`, `executive_summary`, `counts`, `quality`, `sections` A–H, `recommendations`, `limitations`, `coverage`. Sections: A Executive Summary (facts), B Activity Timeline & Session Evidence, C Category & Application Breakdown, D Productivity Classification Analysis (examples), E Focus & Work Pattern Analysis, F Learning & Skill Development, G Distractions/Interruptions/Context Switches, H Recommendations & Next Steps (with limitation bullets).
- Every duration is labelled as an estimate; speculation is framed as such. Recommendations cite evidence strings. No productivity score exists anywhere.
- `ReportGenerator.generate(day)` asks the analyzer to refresh if stale, persists `daily_summaries` (including the analysis JSON snapshot) and a `reports` row with relative paths, then renders `report.html.j2` (Jinja2 `autoescape=True`) and `report.txt.j2` to `reports/YYYY/MM/YYYY-MM-DD.html` / `.txt`. Charts (`charts.py`) emit inline SVG only for data that exists (category bars, classification donut/bars, hourly activity columns); SVG is generated and escaped server-side and marked `|safe` in the template.
- Report files never contain screenshots, base64 images or raw model output. Deleting raw captures keeps the text analyses and reports (the user chose to delete images).

## Email pipeline

1. **Settings:** SMTP host/port/security, username, sender, recipient, timeout. Password is stored/retrieved via `CredentialStore` (keyring service `DeskBuddy`, account derived from username/host). The password is never serialized into `config.json` or the database.
2. **Test connection / test email:** performed on a worker thread; results are stored in settings (`last_test_status`) and displayed.
3. **Preview:** `preview_email(report_date)` builds the exact message (subject, plain text + optional HTML, optional HTML attachment, never screenshots) and returns it for review without sending.
4. **Approval + send:** `send_report(report_date, approved=True)` requires an approved preview and records attempts/status. `create_or_reset_email_record` refuses to reset an existing `approved`/`sending` record. Partial unique indexes enforce at most one `sent` row per `(report_date, recipient)` and at most one in-flight (`approved`/`sending`) row, and `DuplicateEmailError` is raised on conflict — duplicate-send prevention is enforced by the database.
5. **Retries:** transient SMTP errors (`SMTPException`, connection errors) are retried with backoff inside the service; permanent failures (authentication, invalid recipient) are recorded with error text and surfaced in the UI. Delivery status and attempt counts are stored in `email_reports`.
6. **Auto-send:** `EmailSettings.auto_send_enabled` is only honoured when `auto_send_approved_at` is set and `auto_send_recipient == recipient`. Assigning a new `recipient` revokes approval fields. The Settings UI asks for a separate confirmation dialog before persisting auto-send. The scheduled report job calls `send_approved_auto_email(report_date)` only for the latest completed report date when all eligibility conditions pass; failures are reported via `email_status` events.

## Database schema (v2, 11 tables)

`settings` (legacy key/value), `screenshots`, `screenshot_analyses` (1:1), `applications`, `activity_sessions`, `daily_summaries`, `recommendations`, `reports`, `email_reports`, `error_logs`, `performance_metrics`. WAL journal mode, foreign keys, indexes on capture time/status/phash, session date, analysis categories, email date/recipient plus partial unique indexes for duplicate prevention, reports by date, errors and metrics. Migrations are idempotent and versioned in `schema_migrations`.

## Runtime paths

- Source checkout: data root = project root → `data/deskbuddy.db`, `data/config.json`, `data/screenshots/`, `data/cache/`, `reports/`, `logs/`.
- Frozen/installed build: `%LOCALAPPDATA%\DeskBuddy\` (same layout). Bundled read-only resources (templates, icons) come from `sys._MEIPASS` (`_internal` in the onedir build).
- Override: `--data-dir PATH` or `DESKBUDDY_HOME`. `RuntimePaths.screenshot_path`/`resolve_report_path` reject path traversal outside the data root.
- First run persists validated defaults to `data/config.json` (`monitoring_enabled: false`). Frozen windowed builds tolerate missing `sys.stdout`/`sys.stderr` for CLI flags; `--smoke-test` starts minimized, initializes the runtime, skips AI/model checks and requests a clean exit after ~3 s for automated packaged-app checks.
- Installation layout: per-machine `C:\Program Files\DeskBuddy` with `_internal` resources (read-only), bundled README/docs, Inno Setup uninstaller, Start Menu shortcuts under the common Programs folder, Installed Apps registration in HKLM (with `InstallLocation`, `URLInfoAbout`, `HelpLink`, `InstallDate`), and optional Public desktop shortcut / per-user `HKCU\...\Run` value. The executable embeds `packaging/DeskBuddy.manifest` (`asInvoker`, `uiAccess=false`, `PerMonitorV2`, `longPathAware`, Windows 10/11 compatibility, Common Controls 6).

## Single instance and startup

- `SingleInstanceLock` creates a `Local\DeskBuddy-<hash>` Win32 named mutex scoped to the resolved data root. A second launch calls `notify_existing_instance`, which connects to the `QLocalServer` named `DeskBuddy-activate-<hash>` and sends `activate`; the running controller opens its dashboard. Stale sockets are removed on start.
- `StartupManager` reads/writes `HKCU\Software\Microsoft\Windows\CurrentVersion\Run\DeskBuddy` = `"<exe>" --startup` (or `"<pythonw>" "<run_deskbuddy.py>" --startup` from source). Enabling/disabling in Settings syncs the registry; no admin rights are required. On startup the application reconciles the installer-created entry: if the registry value exactly matches the current frozen EXE command, `startup_enabled` is persisted/reflected as `true`.

## UI and mascot

- Dark liquid-glass theme (`theme.py`): deep navy gradients, translucent cards with soft borders, mint/violet/gold/rose accents, Segoe UI variable sizes, QSS styled widgets. Charts are custom QPainter widgets; no WebEngine.
- Pages: Overview (live monitoring card, model status, today at a glance, category split, recent sessions, quick actions), Activity Timeline (day picker, chronological session cards, filters), Productivity Insights (evidence-based views from the daily analysis with explicit estimation notes), Reports (list, HTML preview in a styled text viewer or open in browser, generate/regenerate, email preview/send), Settings (monitoring, AI, privacy & data, goals, reports & email, companion). Settings uses a left section nav and explicit "Save changes".
- `MascotWindow` ("Pip"): flags `FramelessWindowHint | WindowStaysOnTopHint | Tool | WindowDoesNotAcceptFocus`, attributes `WA_TranslucentBackground`, `WA_ShowWithoutActivating`, `WA_NoSystemBackground`; native `WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW` via `SetWindowLongW` and `ShowWindow(SW_SHOWNOACTIVATE)` to avoid focus theft. Seven states (Idle, Working, Thinking, Happy, Sleeping, Warning, Reporting) with distinct expressions/props drawn by `paint_mascot`; a status pill below always shows monitoring state. Drag with left mouse, double-click opens dashboard, right-click menu: Open Dashboard, Pause Monitoring, Resume Monitoring, Today's Activity, Generate Report, Settings, Exit. Position/size/opacity persist in config. The animation timer runs at 33 ms (15 fps in low-resource mode) and stops when hidden.
- Tray icon mirrors the mascot menu, tooltip state and notifications.

## Security boundaries and known limits

- Loopback-only AI enforced in both settings validation and `OllamaClient`; no code path uploads screenshots anywhere else. SMTP is the only outbound network feature and only sends report text.
- HTML reports autoescape all dynamic text; SVG charts are constructed from numeric data with escaped labels. Email HTML uses the generated report content; attachment is added as UTF-8 HTML text (not bytes without charset).
- Secrets: SMTP password only in Windows Credential Manager. Logs redact password-like values; config contains no secrets. `.gitignore` excludes data/reports/logs/db.
- No encryption at rest for SQLite/config; relies on per-user NTFS ACLs. Code signing is implemented in the release pipeline (SHA-256 + RFC 3161 timestamp, verified with `signtool verify /pa /all`) but requires an owner-supplied publicly trusted certificate; without one the artifacts are explicitly unsigned and can be blocked by Smart App Control. No driver-level capture prevention. Sensitive-content detection is best-effort (patterns, not OCR/DLP).
- The app never captures on the lock screen/secure desktop (fails closed), never injects input or logs keystrokes, and never hides that monitoring is active.
