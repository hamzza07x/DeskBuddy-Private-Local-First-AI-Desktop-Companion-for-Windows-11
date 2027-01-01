# Configuration

DeskBuddy stores settings in `config.json` inside its **data root**:

| Mode | Data root |
| --- | --- |
| From source (`python run_deskbuddy.py`) | Project folder (`<project>\`) → `data\`, `reports\`, `logs\` |
| Frozen/installed (`DeskBuddy.exe`) | `%LOCALAPPDATA%\DeskBuddy\` |
| Override | `--data-dir PATH` or environment variable `DESKBUDDY_HOME` |

`config.json` lives at `<data-root>\data\config.json` in every mode. It is created with validated defaults on first run (including `monitoring_enabled: false`), then written atomically (temp file + fsync + replace) and validated with Pydantic on load and save. A corrupt file is renamed to `config.json.corrupt-<timestamp>` and defaults are used.

Most users should change settings in the dashboard (**Settings → sections → Save changes**). Editing the JSON directly is supported as long as values satisfy the validation rules below; restart DeskBuddy to apply external edits.

> **Secrets are never stored in `config.json`.** The SMTP password lives only in Windows Credential Manager (see [Credentials](#credentials)).

## Top-level settings

| Key | Type | Default | Notes |
| --- | --- | --- | --- |
| `schema_version` | int | `1` | Reserved for config migrations. |
| `onboarding_complete` | bool | `false` | Set to `true` after finishing the onboarding dialog. Nothing is captured until true **and** monitoring is enabled. |
| `monitoring_enabled` | bool | `false` | Master switch for capture + local analysis. Pause/resume flips this value. |
| `startup_enabled` | bool | `false` | Mirrors the Windows startup registry entry managed by Settings. |
| `created_at` | ISO datetime | now | First creation time. |
| `last_auto_report_date` | string | `""` | Guard so the automatic daily report runs once per day. |

## `capture`

| Key | Type | Default | Range / values | Meaning |
| --- | --- | --- | --- | --- |
| `interval_seconds` | int | `60` | 15–3600 | Seconds between screenshots while monitoring is active. |
| `max_dimension` | int | `1280` | 640–3840 | Longest side of the stored image; smaller screens are not upscaled. |
| `image_format` | string | `"jpeg"` | `jpeg`, `webp` | Stored screenshot format. |
| `jpeg_quality` | int | `80` | 40–95 | Encoder quality (applies to both JPEG and WebP saves). |
| `retention_days` | int | `3` | 1–365 | Raw screenshots older than this are deleted by the retention job (metadata rows are kept with `file_deleted=1`). |
| `delete_after_analysis` | bool | `false` | | Delete each raw screenshot file immediately after it has been analyzed. |
| `dedupe_enabled` | bool | `true` | | Skip storing a new image when it is near-identical to a recent capture. |
| `dedupe_hamming_threshold` | int | `4` | 0–20 | Maximum Hamming distance between 64-bit dHashes to count as the same screen. |
| `dedupe_window_minutes` | int | `15` | 1–1440 | How far back to look for a near-identical capture. |
| `capture_scope` | string | `"active_monitor"` | `active_monitor`, `all_monitors` | Capture only the monitor with the active window or the whole virtual desktop. |
| `min_free_disk_mb` | int | `500` | 100–100000 | Captures are skipped (and a warning surfaced) when free disk space on the data drive falls below this. |

## `schedule`

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `enabled` | bool | `false` | When true, capture only on allowed days between start and end time. |
| `days` | list[int] | `[0,1,2,3,4,5,6]` | Weekday numbers, Monday = 0 … Sunday = 6. |
| `start_time` | `HH:MM` | `"09:00"` | 24-hour local time, inclusive. |
| `end_time` | `HH:MM` | `"22:00"` | 24-hour local time; overnight windows (end earlier than start) span midnight. |

Outside the schedule the mascot shows **Outside schedule** and nothing is captured or analyzed.

## `ai`

| Key | Type | Default | Range / values | Meaning |
| --- | --- | --- | --- | --- |
| `enabled` | bool | `true` | | When false, screenshots are captured but not analyzed; mascot shows "Capturing". |
| `ollama_base_url` | URL | `"http://127.0.0.1:11434"` | loopback only | Must be `http`/`https` with host `127.0.0.1`, `localhost` or `::1`. Any other host is rejected to guarantee screenshots never leave the PC. |
| `model` | string | `"qwen3-vl:2b-instruct"` | valid Ollama tag | Primary vision model. Use explicit `-instruct` tags (unqualified `:2b`/`:4b` are thinking variants). |
| `lightweight_model` | string | `"qwen3-vl:2b-instruct"` | valid tag | Model used automatically while Low-resource mode is on. |
| `upgrade_model` | string | `"qwen3-vl:4b-instruct"` | valid tag | Higher-quality optional model suggested in the UI. On the reference CPU laptop one 4B analysis takes several minutes; it is not a real-time option. |
| `device` | string | `"cpu"` | `cpu`, `auto`, `gpu` | Passed to `num_gpu` (`cpu` → `0`). CPU-first is the tested default for Iris Xe laptops. |
| `cpu_threads` | int | `8` | 1–64 | `num_thread` for standard mode. |
| `max_concurrent` | int | `1` | fixed `1` | Only one inference at a time; keeps RAM and latency predictable. |
| `max_queue_size` | int | `20` | 1–200 | Bounded analysis queue (halved in low-resource mode). |
| `max_pending_backlog` | int | `60` | 5–1000 | Extra pending screenshots beyond this are skipped with a reason instead of queued. |
| `inference_min_interval_seconds` | int | `60` | 0–3600 | Minimum spacing between analyzed screenshots; intermediate captures are kept locally but skipped for AI. |
| `low_resource_mode` | bool | `false` | | Uses `lightweight_model`, smaller images, longer analysis interval, fewer threads, 15 fps mascot. |
| `low_resource_max_dimension` | int | `960` | 480–1920 | Image size sent to the model in low-resource mode. |
| `low_resource_interval_seconds` | int | `120` | 30–3600 | Effective analysis interval in low-resource mode. |
| `low_resource_cpu_threads` | int | `6` | 1–64 | Thread count in low-resource mode. |
| `num_ctx` | int | `4096` | 2048–16384 | Context window passed to Ollama. |
| `num_predict` | int | `768` | 180–1200 | Max generated tokens per analysis. Sized so the optional 4B Instruct model can finish its JSON on CPU without truncation; 2B stops earlier at EOS. |
| `request_timeout_seconds` | int | `900` | 30–3600 | HTTP timeout for chat requests. CPU inference with 4B can take several minutes; see [BENCHMARKS.md](BENCHMARKS.md). |
| `keep_alive` | string | `"15m"` | e.g. `15m`, `1h`, `-1`, seconds | How long Ollama keeps the model loaded between analyses. |
| `min_free_ram_mb` | int | `1600` | 512–32768 | Inference is deferred when available RAM is below this (plus load headroom when the model is not loaded yet). |
| `pause_on_high_load` | bool | `true` | | Defer analysis under sustained CPU pressure. |
| `high_load_cpu_percent` | int | `85` | 40–100 | CPU threshold for deferral. |
| `retry_max` | int | `2` | 0–5 | Retries on top of the one JSON-repair retry for transient/model errors. |
| `auto_start_ollama` | bool | `true` | | Start `ollama serve` in the background if Ollama is installed but stopped (only for loopback URLs). |

Effective analysis interval: `max(inference_min_interval_seconds, low_resource_interval_seconds)` in low-resource mode, otherwise `inference_min_interval_seconds`.

## `privacy`

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `excluded_apps` | list[string] | built-in list (below) | Case-insensitive `fnmatch` patterns matched against the foreground process name, executable and app name. |
| `excluded_title_patterns` | list[string] | built-in list (below) | Case-insensitive patterns matched against the foreground window title. |

Default `excluded_apps`:

```
*keepass* *1password* *bitwarden* *lastpass* *dashlane* *nordpass* *enpass* *roboform* *keeper* *proton pass*
*bank* *hsbc* *barclays* *chase* *wells fargo* *citibank* *santander* *natwest* *monzo* *revolut* *paypal* *venmo* *wise* *coinbase* *binance*
signal.exe signal whatsapp.exe whatsapp telegram.exe telegram
outlook.exe olk.exe thunderbird.exe ms-outlook*
credentialui.exe logonui.exe consent.exe lockapp.exe
```

Default `excluded_title_patterns`:

```
*password* *sign in* *log in* *login* *online banking* *bank account* *incognito* *inprivate* *private browsing*
*gmail* *outlook* *proton mail* *authenticator* *2fa* *two-factor* *one-time* *verification code* *recovery code*
*credit card* *checkout* *payment details* *private message*
```

Rules are trimmed, de-duplicated case-insensitively, capped at 200 characters each. Excluded windows are skipped **before** capturing any pixels.

## `goals`

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `goals` | list[string] | `[]` | Up to 12 short statements. Displayed in Settings and referenced in the goals/focus context; the analyzer does not claim completion it cannot observe. |
| `focus_topics` | list[string] | `[]` | Up to 12 topics used for goal-alignment commentary when learning/work sessions mention them. |

## `report`

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `daily_report_time` | `HH:MM` | `"22:00"` | Local time when the automatic daily report job runs for the current day. |
| `auto_generate` | bool | `true` | Generate the daily HTML/TXT report automatically at `daily_report_time` (only if there is recorded activity). Manual generation is always available. |
| `attach_html_to_email` | bool | `true` | Attach the HTML report to emails (plain text is always the message body). No screenshots are ever attached. |

## `email`

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `enabled` | bool | `false` | Enables email features in the UI and service. |
| `smtp_host` | string | `""` | Hostname such as `smtp.gmail.com` (no scheme, spaces or slashes). |
| `smtp_port` | int | `587` | 1–65535 (587 STARTTLS / 465 SSL typical). |
| `security` | string | `"starttls"` | `starttls` or `ssl`. |
| `username` | string | `""` | SMTP username. |
| `sender` | string | `""` | From address (validated when non-empty). |
| `recipient` | string | `""` | Destination address (validated when non-empty). Changing it revokes auto-send approval. |
| `auto_send_enabled` | bool | `false` | Only honoured when approved (see below). |
| `auto_send_approved_at` | ISO datetime | `""` | Set only by confirming the explicit approval dialog in Settings. |
| `auto_send_recipient` | string | `""` | Snapshot of the approved recipient. Eligibility requires it to equal `recipient`. |
| `last_test_status` | string | `""` | Result text of the last connection/test email. |
| `smtp_timeout_seconds` | int | `30` | 5–120 second socket timeout. |

**Approval rules:** `auto_send_enabled` without `auto_send_approved_at` (or with an empty recipient) is normalized to disabled. When enabled with a recorded approval, `auto_send_recipient` is set to the approved recipient. Assigning a different `recipient` clears `auto_send_enabled`, `auto_send_approved_at` and `auto_send_recipient`. The scheduler's automatic email path re-checks all three fields and the DB duplicate guards.

## `mascot`

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `size_px` | int | `150` | 96–260 px creature size (window width has a 138 px minimum). |
| `opacity` | float | `1.0` | 0.45–1.0 window opacity. |
| `x`, `y` | int or null | `null` | Last dragged position; clamped to available screen bounds. `null` places Pip in the bottom-right corner. |
| `animations` | bool | `true` | Enables gentle idle animation; low-resource mode lowers the frame rate to 15 fps. |

## Credentials

- SMTP password: stored through `keyring` (Windows Credential Manager, `WinVaultKeyring`) under service name **`DeskBuddy`**. The key is derived from host/username/sender so different accounts stay separate; the password itself is never logged or written to disk by DeskBuddy. Use **Settings → Reports & Email → Save password / Clear password**.
- Tests and headless runs use an in-memory credential store; nothing is written to your real vault by the test-suite.

## Environment variables

| Variable | Effect |
| --- | --- |
| `DESKBUDDY_HOME` | Overrides the data root (same as `--data-dir`). Empty/unset uses the default described above. |
| `DESKBUDDY_LIVE_AI=1` | Enables `tests/test_live_ai.py` (real Ollama inference/benchmarks). |
| `DESKBUDDY_LIVE_MODEL` | Optional model override for the live functional test (default `qwen3-vl:2b-instruct`). |
| `QT_QPA_PLATFORM=offscreen` | Used by tests and asset scripts to run Qt without a visible desktop. |

Ollama's own environment variables (for example `OLLAMA_HOST`) are respected by the Ollama server; DeskBuddy always talks to the configured loopback URL.

## Files created at runtime

```
<data-root>/
  data/
    deskbuddy.db (+ -wal, -shm)
    config.json
    screenshots/YYYY/MM/DD/screenshot_HHMMSS_xxxx.jpg
    cache/
  reports/YYYY/MM/YYYY-MM-DD.html
  reports/YYYY/MM/YYYY-MM-DD.txt
  logs/deskbuddy.log (rotating)
```

For installed builds `<data-root>` is `%LOCALAPPDATA%\DeskBuddy`. The Windows startup entry is `HKCU\Software\Microsoft\Windows\CurrentVersion\Run\DeskBuddy` = `"<path to DeskBuddy.exe>" --startup` (or the pythonw command from a source checkout). If the v1.0.1 installer created that entry pointing at the installed EXE, the next launch reconciles it into settings (`startup_enabled: true`); the uninstaller removes the value only when it still points at the uninstalling copy, and never touches `<data-root>`.

## Deleting your data

- **Settings → Privacy & Data:** "Delete today's captures…" and "Delete all captures…" remove raw screenshot files and capture records; text analyses/aggregates and reports remain unless you also delete the files below. "Run retention cleanup now" applies `retention_days` immediately.
- **Full removal:** exit DeskBuddy, then delete the data root (`%LOCALAPPDATA%\DeskBuddy` for installed builds, or the project's `data/`, `reports/`, `logs/` folders from source), remove the `DeskBuddy` value under `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` if you enabled startup, and delete the `DeskBuddy` credentials from Windows Credential Manager.
