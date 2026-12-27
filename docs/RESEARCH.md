# Research Notes & Design Decisions

This document records the external references and engineering decisions behind DeskBuddy. All measurements quoted here are from DeskBuddy's own runs on the reference laptop (see [BENCHMARKS.md](BENCHMARKS.md) and [TESTING.md](TESTING.md)).

## 1. Local vision model choice

**Candidate:** Qwen3-VL Instruct via Ollama.

- Qwen3-VL is a vision-language model family with small instruction-tuned variants suitable for consumer laptops. On Ollama the library exposes both *thinking* and *instruct* tags; unqualified `qwen3-vl:2b` / `qwen3-vl:4b` are thinking variants while `qwen3-vl:2b-instruct` / `qwen3-vl:4b-instruct` are direct-answer instruction models (<https://ollama.com/library/qwen3-vl>).
- Thinking variants spend generated tokens on reasoning, which is slow on CPU and can wrap JSON in extra prose. DeskBuddy needs short, schema-valid JSON for every screenshot, so it uses **explicit `-instruct` tags** and sends `"think": false`.
- Sizes observed locally with `ollama list` / `/api/tags`: `qwen3-vl:2b-instruct` ≈ 1.9 GB (digest prefix `afc393e3572c`), `qwen3-vl:4b-instruct` ≈ 3.3 GB (digest prefix `84f7ed8042fa`). The 8B instruct variant (~6.2 GB) is not offered by default because it exceeds the comfortable RAM/CPU budget of a 16 GB laptop running other apps.

**Why 2B Instruct is the default:** it is the only installed model that comes close to a 60-second cadence on the reference CPU-only laptop. Measured with schema-constrained decoding, one 1280 px analysis took **≈61 s** with 2B (≈2.8 GB peak Ollama RAM) and **≈116 s** with 4B (≈4.4 GB peak RAM, ~1.9× slower wall time, ~2.85× slower per generated token). Both fit in 16 GB, but 4B cannot keep up with a 60 s capture interval and the benchmark did not show better accuracy on the synthetic screenshot (2B named the app "Visual Studio Code", 4B said "Desktop IDE"). 2B therefore remains the default and 4B is an optional larger model for users who raise the interval and accept slower analyses. When inference falls behind, the bounded queue/backlog policy skips older pending captures instead of growing without limit. Full method and numbers are in [BENCHMARKS.md](BENCHMARKS.md).

**CPU-first:** on the reference laptop (Intel i5-1334U, Iris Xe integrated GPU), Ollama's server log showed the integrated GPU being dropped (`dropping integrated GPU ... set OLLAMA_IGPU_ENABLE=1`), so inference falls back to CPU anyway. DeskBuddy defaults to `device: "cpu"` (`num_gpu: 0`), `num_thread: 8`, `num_ctx: 4096`, `temperature: 0`, and one concurrent request. This keeps behaviour predictable and prevents Ollama from trying to fit layers onto shared system memory through the iGPU. Users with a discrete GPU can set `device: "auto"` or `"gpu"` in Settings.

References:
- Ollama library — Qwen3-VL: <https://ollama.com/library/qwen3-vl>
- Ollama API (chat, tags, show, ps, pull, version): <https://docs.ollama.com/api>
- Ollama structured outputs: <https://docs.ollama.com/capabilities/structured-outputs>
- Ollama thinking capability: <https://docs.ollama.com/capabilities/thinking>

## 2. Local-only inference protocol

- Transport: plain HTTP to loopback (`http://127.0.0.1:11434` by default). `AISettings.ollama_base_url` and `OllamaClient.__init__` both reject non-loopback hosts, so a misconfiguration cannot send screenshots to a remote server.
- Images are sent as base64 strings in the `images` array of `/api/chat` messages, which is Ollama's documented vision input format.
- Structured output: the request includes a JSON schema in `format` derived from the Pydantic `AnalysisResult` model; if a server/model combination returns HTTP 400 for schema-constrained decoding, the client falls back to `format: "json"`. Even with schema output, the reply is parsed and validated locally; one repair attempt includes the validator errors in the prompt. This two-layer approach (constrained decoding + local validation/repair) is what makes downstream analysis safe to treat as structured data.
- `keep_alive: "15m"` keeps the model resident between captures without holding RAM forever. `keep_alive: 0` is used to unload after benchmarking.
- Timeouts: 300 s per request (configurable) accommodates cold model load on a busy laptop; requests are bounded so one stuck call cannot block the worker forever.

## 3. Screen capture and change detection

- **Capture library: `mss`** (<https://python-mss.readthedocs.io/>). It wraps platform capture APIs with low per-frame overhead (~ms), returns raw BGRA buffers that convert directly into Pillow images/numpy arrays, and supports per-monitor geometry. Alternatives considered: Pillow `ImageGrab` (simpler, but less explicit multi-monitor control and slower on repeated desktop grabs), Windows Graphics Capture / DXGI duplication (higher performance but requires native code and Windows-version-specific flags, overkill for one frame per minute). Measured capture timing is stored in `performance_metrics` (`capture_duration_ms`).
- **Resize/encode:** Pillow with LANCZOS, no upscaling, JPEG/WebP with metadata stripped, long side ≤ 1280 px (default) or ≤ 960 px (low-resource). Smaller images reduce disk, RAM, request payload and model prefill time — the dominant lever on CPU.
- **Near-duplicate detection: dHash.** A 64-bit difference hash (9×8 grayscale thumbnail, horizontal neighbour comparison) is computed with Pillow + numpy and compared by Hamming distance to originals captured in the last `dedupe_window_minutes`. Near-duplicates (default distance ≤ 4) are stored as lightweight `duplicate` rows that inherit the original's analysis, so a static screen does not trigger repeated inference while the observation cadence (and therefore duration estimates) stays accurate. Background: Neal Krawetz, "Kind of Like That" / perceptual hashing overview — <https://www.hackerfactor.com/blog/index.php?/archives/432-Looks-Like-It.html>.

## 4. Windows integration

- **Foreground window:** `GetForegroundWindow`, `GetWindowThreadProcessId`, `QueryFullProcessImageNameW` and `GetWindowTextW` via `ctypes` (`app/capture/windows.py`) yield process name, friendly app name and title. The title is tested against exclusion patterns *before* capturing pixels.
- **Lock / secure desktop:** `OpenInputDesktop` + `GetUserObjectInformationW` detect the Winlogon/secure desktop; failures or exceptions fail closed (skip capture). Background: Microsoft Docs, `OpenInputDesktop` and desktop security — <https://learn.microsoft.com/windows/win32/api/winuser/nf-winuser-openinputdesktop>.
- **Monitor selection:** `get_window_monitor_rect`/`select_monitor` map the foreground window's monitor rect (EnumDisplayMonitors + GetMonitorInfo) to the active `mss` monitor; "all_monitors" uses the virtual screen.
- **Startup:** per-user registry value under `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` (no admin rights). Background: <https://learn.microsoft.com/windows/win32/setupapi/run-and-runonce-registry-keys>.
- **Single instance:** Win32 named mutex (`CreateMutexW`, `GetLastError() == ERROR_ALREADY_EXISTS`) scoped to `Local\DeskBuddy-<hash of data root>`; second launches talk to the running instance over a Qt `QLocalServer`/`QLocalSocket` (`DeskBuddy-activate-<hash>`) and ask it to show the dashboard. Background: <https://learn.microsoft.com/windows/win32/api/syncapi/nf-syncapi-createmutexw>.
- **Non-focus-stealing mascot:** Qt flags `WindowDoesNotAcceptFocus | Tool | WindowStaysOnTopHint | FramelessWindowHint` plus native `WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW` and `ShowWindow(SW_SHOWNOACTIVATE)` prevent Pip from activating or taking keyboard focus or appearing as a taskbar app. Background: <https://learn.microsoft.com/windows/win32/winmsg/extended-window-styles>, <https://doc.qt.io/qt-6/qt.html#WindowType-enum>.
- **Credentials:** `keyring` with the `WinVaultKeyring` backend stores the SMTP password as a generic credential in Windows Credential Manager. Background: <https://pypi.org/project/keyring/>, <https://learn.microsoft.com/windows/win32/secauthn/credentials-management>.

## 5. UI stack

- **PySide6-Essentials** (`QtCore`, `QtGui`, `QtWidgets`, `QtNetwork` only) keeps the installer and EXE small; no WebEngine or Addons are required. Custom widgets are QPainter-based: the Pip mascot, status pill, bar lists, stacked classification bar, hourly chart, progress rings and the report's inline SVG charts are all vector-drawn or SVG text, so they stay crisp under Windows display scaling.
- **Dark "liquid glass" theme:** deep navy background gradient with translucent cards (`rgba` fills and subtle borders) and a mint/violet/gold/rose accent palette. It is implemented in one QSS sheet plus a small palette module (`app/ui/theme.py`) so every page shares the same visual language.
- **Threading:** background workers only publish to a thread-safe `EventBus`; the controller republishes onto a Qt signal so widgets are touched only on the GUI thread. UI-initiated jobs (report generation, model status/pull, SMTP tests) use a `TaskRunner` with done/error callbacks delivered as Qt signals. This avoids frozen windows and cross-thread widget access.
- **Reports:** Jinja2 templates with autoescaping (`autoescape=True` explicitly for `.html.j2` templates) plus inline SVG generated by `app/reports/charts.py`; the TXT template mirrors the same analysis dict. Self-contained HTML means a report opens offline in any browser with no server or CDN.
- **Mascot design:** Pip is an original creature (a rounded pastel orb with two leaves, cheeks and small feet) drawn procedurally. Each of the seven states changes eyes, mouth, accessories and animation: Idle (gentle blink/bob), Working (laptop), Thinking (thought bubble), Happy (closed-eye smile + sparkles), Sleeping (closed eyes, moon, floating Zs), Warning (amber body, worried face, alert badge), Reporting (glasses + clipboard/pencil). Metadata and state coercion live in `app/mascot/states.py`; the assets in `assets/` are rendered from the same painter code by `scripts/make_assets.py`.

## 6. Activity analysis and reporting decisions

- **Deterministic analyzer, no LLM in report writing.** The local vision model already introduces uncertainty; using a small LLM to write summaries would add latency, memory pressure and hallucination risk. Instead `DailyAnalyzer` builds sections A–H from stored counts, sessions and model outputs with fixed rules and evidence links.
- **Duration estimation with a cap.** Periodic screenshots do not measure activity continuously. DeskBuddy credits each observation with the time until the next one, capped at 300 s (5 minutes), and gives the final observation 60 s. The aggregated estimate can therefore over- or under-count, so every display says "est." and reports include coverage and uncovered time. A 300 s cap limits the damage of a single observation followed by a long gap.
- **No productivity score.** Classification labels (`productive`, `neutral`, `distracting`, `uncertain`) come from the local model and are constrained by a confidence policy: confidence below 0.55 is forced to `uncertain`, and `Idle or Uncertain` is always `uncertain`. Reports describe distributions and examples instead of collapsing them into an invented score or praise.
- **Session grouping.** Consecutive observations are linked when close in time (gap to credited end ≤ 300 s) and related (same app, shared meaningful keywords via token overlap, same canonical category, or related-category cluster with shared keywords). Related segments merge across gaps up to 900 s. This avoids splitting one task across an editor, a terminal and documentation pages while still separating unrelated activity that only shares a broad category.
- **16 canonical categories with colour mapping** shared between UI and charts (`Programming`, `Computer Science Learning`, `University Work`, `Writing`, `Data Analysis`, `Research`, `Study`, `Communication`, `Entertainment`, `Social Media`, `Music`, `Video`, `Gaming`, `Shopping`, `System`, `Idle or Uncertain`, with aliases mapped by keyword rules).
- **Privacy in reports.** Sensitive-flagged observations are excluded/withheld, reports never embed screenshot files, and the HTML is escaped. Email bodies are generated from the same report files.

## 7. Email and duplicate-send prevention

- SMTP submission follows the modern submission model: STARTTLS on port 587 or implicit TLS on 465 with `smtplib.SMTP` / `SMTP_SSL` and a timeout. Background: RFC 6409 (Message Submission for Mail) — <https://www.rfc-editor.org/rfc/rfc6409>.
- Passwords use app passwords/tokens stored in Windows Credential Manager; DeskBuddy never asks for or stores your main account password in config.
- Duplicate-send prevention is enforced with SQLite partial unique indexes:
  - `idx_email_sent_unique ON email_reports(report_date, recipient) WHERE status = 'sent'`
  - `idx_email_inflight_unique ON email_reports(report_date, recipient) WHERE status IN ('approved', 'sending')`
  This makes a second delivered message for the same report date and recipient impossible even if the UI is clicked twice or two code paths race. The service also refuses to reset an `approved`/`sending` record, and automatic sending re-validates `enabled`, `auto_send_approved_at` and `auto_send_recipient == recipient`.
- Preview-before-send: the exact MIME message is built first (subject, text body, optional HTML part/attachment) and shown in a dialog; `send_report` requires explicit approval of that preview. Auto-send is a separate opt-in confirmed in a dialog and revoked automatically when the recipient changes.

## 8. Packaging decisions

- **PyInstaller onedir, windowed** (`DeskBuddy.spec`): faster startup and easier inspection than onefile, no console window, version resource + icon. Read-only resources (Jinja templates, icons) are bundled; writable data goes to `%LOCALAPPDATA%\DeskBuddy` unless overridden. `keyring` backend metadata and `win32ctypes` hidden imports are included explicitly, with common heavy libraries excluded to keep size down.
- **Inno Setup** script packages `dist\DeskBuddy` into a per-user installer with Start-menu shortcut, optional startup task and uninstaller. Per-user install into `%LOCALAPPDATA%\Programs\DeskBuddy` avoids UAC prompts and matches the per-user data location. Background: <https://jrsoftware.org/ishelp/>.
