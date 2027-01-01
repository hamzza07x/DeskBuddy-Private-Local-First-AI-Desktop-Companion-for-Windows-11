# Troubleshooting

This guide covers the problems most likely to appear on a Windows 11 laptop like the reference machine (i5-1334U, 16 GB RAM, Iris Xe). Logs are in `<data-root>\logs\deskbuddy.log` (rotating). From source `<data-root>` is the project folder; for installed builds it is `%LOCALAPPDATA%\DeskBuddy`.

---

## Nothing is captured

1. **Onboarding not finished?** Nothing is captured until you complete the onboarding dialog. Open the dashboard → Overview; if prompted, finish setup. The mascot pill shows **Setup needed**.
2. **Monitoring paused?** The mascot pill would show **Paused**. Use Pip's right-click menu → **Resume Monitoring**, the tray menu, or Settings → Monitoring. Check `"monitoring_enabled": true` in `config.json`.
3. **Outside schedule?** If a schedule is enabled, capture only happens on the selected days between start and end time. The mascot pill shows **Outside schedule**.
4. **Screen locked / secure desktop / idle?** The mascot shows **Screen locked** and the capture job skips while Windows is locked. When the check itself fails, DeskBuddy fails closed (skips) and logs why.
5. **Active window excluded?** Password managers, banking sites, messaging apps, email clients and title patterns such as "password", "incognito", "2FA" are skipped *before* capture. The dashboard explains skipped-private captures. Review your rules in Settings → Privacy & Data if a legitimate app is being skipped.
6. **Low disk space?** Below `min_free_disk_mb` (default 500 MB) captures are skipped. Free some space on the drive holding the data folder.

## Ollama / model problems

The mascot pill turns to **Warning** ("AI not installed", "AI offline", "Model missing", "AI not ready") and Overview → Local AI shows details and hints.

| Symptom | Fix |
| --- | --- |
| **AI not installed** | Install Ollama for Windows from <https://ollama.com/download/windows>, then reopen DeskBuddy (or wait up to 2 minutes for the status refresh). `ollama.exe` is searched on PATH and in `%LOCALAPPDATA%\Programs\Ollama\`. |
| **AI offline** | The server is not answering on `http://127.0.0.1:11434`. Open the Ollama app or run `ollama serve` in a terminal. DeskBuddy can also start it when `auto_start_ollama` is enabled (default) and you use Settings → AI → Check again. Verify with `curl http://127.0.0.1:11434/api/version`. |
| **Model missing** | Install the explicit instruct tag: `ollama pull qwen3-vl:2b-instruct` (about 1.9 GB), or use Settings → AI → Download next to a catalog model (asks for approval first and shows progress). **Do not** pull bare `qwen3-vl:2b` / `qwen3-vl:4b` for this app: those are thinking variants with much longer responses. |
| **AI not ready / unsupported model** | Make sure the configured model is a vision-capable Qwen3-VL instruct tag. Check `ollama list` and `ollama show qwen3-vl:2b-instruct`. |
| **AI not ready / RAM** | If free RAM is below `min_free_ram_mb` or insufficient for loading the model, inference is deferred (not failed). Close memory-heavy apps or enable Low-resource mode. |
| **Analysis deferred repeatedly** | The worker defers under CPU/RAM pressure or while the model is loading. This resolves by itself; see `logs/deskbuddy.log` for deferral reasons and check Settings → AI → pause on high load. |
| **Server start fails** | Run `ollama serve` manually to see the error. On machines with restricted permissions or unusual proxy/firewall software, starting the server yourself is the reliable fallback. DeskBuddy only talks to loopback; proxy environment variables are not needed. |
| **GPU not used** | Expected. Ollama on this hardware drops the integrated Iris Xe GPU by default; DeskBuddy is CPU-first (`device: "cpu"` → `num_gpu: 0`) for predictable behaviour. |

Verify the model directly:

```powershell
Invoke-WebRequest -Uri http://127.0.0.1:11434/api/version -UseBasicParsing | Select-Object -ExpandProperty Content
ollama list
ollama ps
```

## Analyses are slow or the queue grows

- CPU inference is substantial: on the reference i5-1334U, a schema-constrained 1280 px analysis measured **≈57–61 s with `qwen3-vl:2b-instruct`** (≈2.8 GB peak Ollama RAM) and **≈116 s with `qwen3-vl:4b-instruct`** (≈4.4 GB peak RAM). See [BENCHMARKS.md](BENCHMARKS.md) for the method and full numbers.
- At the default 60 s capture interval and 60 s minimum analysis interval, 2B roughly keeps pace on a quiet laptop and falls behind when other apps compete for CPU. 4B cannot keep up with 60 s and needs a longer interval and more free RAM.
- When inference is slower than capture, the queue stays bounded: captures beyond `max_pending_backlog` (default 60) are marked `skipped` with a reason instead of being analyzed later, and raw images still expire by retention (default 3 days). Some screenshots will therefore lack AI analysis — reports show only what was actually analyzed.
- To regain headroom: increase `capture.interval_seconds` (e.g., 120–180 s), raise `ai.inference_min_interval_seconds` to match (so captures are explicitly skipped rather than silently queued), enable **Low-resource mode** (960 px, 6 threads, 120 s interval), or close other CPU-heavy apps.
- Do not run 4B on battery in a hurry. Switch back to `qwen3-vl:2b-instruct` in Settings → AI. If analyses fail with timeout errors, raise `ai.request_timeout_seconds` (default 900 s).

## Mascot issues

- **Pip is not visible.** Look for the tray icon (overflow arrow in the taskbar). Tray menu → **Open Dashboard** or Settings → Companion → **Reset position**. Multi-monitor changes can move Pip; Reset position places it bottom-right of the primary screen.
- **Pip steals focus / covers the taskbar?** The window is created with `WindowDoesNotAcceptFocus` and native `WS_EX_NOACTIVATE`. If another always-on-top app overlaps, drag Pip elsewhere; position persists.
- **Right-click menu missing Pause/Resume?** Pause is enabled only while monitoring is on; Resume only while it is off.
- **Opacity/size changes not applied?** Click **Save changes** in Settings → Companion; the controller applies mascot settings on save and on the `settings_changed` event.

## Dashboard / UI

- **Clicking Set up monitoring / Open setup does nothing (v1.0.1).** The v1.0.1 onboarding dialog crashed with `AttributeError: 'GlassCard' object has no attribute 'addWidget'` before it could open. This is fixed in v1.0.2 (and on current `main`); update to v1.0.2 or run from source. While onboarding is incomplete nothing is captured.
- **Overview refresh errors after setup (v1.0.1).** Two refresh crashes were fixed in v1.0.2: a deleted `EmptyState` widget after the first refresh, and a timezone-aware scheduler time being subtracted from the local naive clock when monitoring became active. If you see either error in `logs\deskbuddy.log`, update to v1.0.2 or run current source.
- **UI feels slow on battery.** Enable Low-resource mode; it lowers mascot animation to 15 fps, uses smaller analysis images, fewer threads and a longer analysis interval.
- **Page shows old data.** Pages refresh when navigated to, on analysis/report events, and periodically (Overview every ~16 s while visible). Use the refresh button on the page or navigate away and back.
- **Settings validation error on Save.** The dialog explains which field is invalid. Common causes: non-loopback Ollama URL, bad HH:MM time, invalid email address, SMTP host containing `https://` or `/`, schedule day out of 0–6, port outside 1–65535.
- **App does not start / crashes at startup.** Check `logs\deskbuddy.log`. If `config.json` is corrupt it is backed up to `config.json.corrupt-<timestamp>` and defaults are used. If the data folder is on a disconnected drive, start with `--data-dir` pointing to a local writable folder.

## Reports

- **No automatic report at 22:00.** Automatic reports require `report.auto_generate` (default true), recorded activity for that day, and DeskBuddy running at `daily_report_time` (or it will generate on the next tick after you start it the same day). Use Reports → Generate or Pip → Generate Report manually. Days with zero recorded records are intentionally not reported as activity.
- **Charts missing.** Charts appear only when the data supports them. A day with no analyzed observations shows explanatory text instead of empty charts.
- **Report HTML looks broken when opened.** Reports are self-contained HTML with inline SVG; open the file from `reports\YYYY\MM\` in Edge/Chrome. If you edited the template, restore the bundled `app\reports\templates\report.html.j2`.
- **Durations look larger than expected.** Durations are estimates: each observation is credited up to 5 minutes until the next observation, and the final observation gets 60 s. This is stated in every report. Use a shorter capture interval for finer resolution (costs more disk and AI time).

## Email

| Symptom | Likely cause / fix |
| --- | --- |
| **Test connection fails with authentication error** | Use an app password. Gmail/Outlook with 2FA require an app-specific password; store it via Settings → Reports & Email → Save password (it goes to Windows Credential Manager, not config). |
| **Connection times out** | Wrong host/port or firewall/VPN blocking outbound SMTP. Typical: STARTTLS on 587, SSL on 465. `smtp.gmail.com`, `smtp.office365.com`, `smtp.mail.yahoo.com` etc. |
| **"Sender address rejected" / relay denied** | The `sender` must usually match the authenticated `username` or be an allowed alias for that SMTP account. |
| **Auto-send does nothing** | Auto-send requires: `email.enabled`, `email.auto_send_enabled`, a saved `auto_send_approved_at`, and `auto_send_recipient == recipient`. Confirm auto-send in the dialog (Settings → Reports & Email → enable auto-send → Save). Changing the recipient revokes approval by design. |
| **"Already sent" / duplicate blocked** | DeskBuddy prevents sending the same report date to the same recipient twice. Regenerate the report if needed; the delivered email is recorded in `email_reports`. |
| **Email sent without attachment** | Check `report.attach_html_to_email`. Plain text is always included; the HTML attachment is optional. Screenshots are never attached. |
| **Test email arrives but report email fails** | Confirm the report exists for that date (Reports page) and that the recipient matches the approved one. Transient errors are retried; permanent errors are shown in the toast and Reports page. |

## Windows startup

- Startup uses `HKCU\Software\Microsoft\Windows\CurrentVersion\Run\DeskBuddy = "<command>" --startup` (no admin rights). Toggle it in Settings → Companion/Monitoring. If it does not start after sign-in, open Registry Editor and check the value, or run `Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run' DeskBuddy` in PowerShell.
- Launched with `--startup`, DeskBuddy starts quietly in the tray; Pip still appears and the dashboard stays hidden. A second manual launch activates the existing instance instead of starting a duplicate.
- Moving the EXE/install folder invalidates the stored command: open DeskBuddy once and toggle startup off/on, or simply save Companion settings, which syncs the command path.

## Single instance

- A second launch prints "DeskBuddy is already running — asked the existing window to come to the front." and exits. If the dashboard does not appear, the first instance may be hung; end `DeskBuddy.exe` in Task Manager and relaunch. The named mutex is scoped per data root, so two instances with different `--data-dir` folders can run independently.
- If startup reports it cannot create the mutex/socket, another process may be blocking local IPC or the user profile is in a bad state; reboot and check logs.

## Install / upgrade / uninstall problems

- **"An Application Control policy has blocked this file."** Windows Smart App Control (or another Application Control policy) is enforced and refuses unsigned/untrusted builds. The published v1.0.2 artifacts are unsigned unless the release notes say otherwise. DeskBuddy does **not** ask you to disable Smart App Control, Defender or any security policy. Options: use a signed build from the project (once the owner supplies a publicly trusted certificate), build and sign it yourself with your trusted certificate (`docs/SIGNING.md`), or run from source. A self-signed certificate does not satisfy Smart App Control.
- **SmartScreen says "Windows protected your PC".** Unsigned downloads have no reputation; after signing, a new certificate still needs time to build reputation. Verify the file's SHA-256 against `SHA256SUMS.txt` from the release and its signature with `Get-AuthenticodeSignature`. Only use "Run anyway" if you trust the source and the hash matches; otherwise do not run it.
- **Setup asks for administrator permission.** v1.0.2 is a standard per-machine install under `C:\Program Files\DeskBuddy`; elevation is needed only during Setup. DeskBuddy itself runs with `asInvoker` (no admin rights).
- **Upgrading from v1.0.0 leaves two copies / old shortcuts.** Close DeskBuddy and run the v1.0.2 installer as the same Windows user who installed v1.0.0. Setup removes the known legacy per-user folder `%LOCALAPPDATA%\Programs\DeskBuddy`, its shortcuts and per-user Installed Apps entry, then installs per-machine. A v1.0.0 copy placed in a custom folder must be uninstalled manually first; data in `%LOCALAPPDATA%\DeskBuddy` is never touched.
- **Uninstall kept my data — is that a bug?** No. Uninstall removes program files, shortcuts, Installed Apps registration and the startup value that points to the removed copy, but preserves `%LOCALAPPDATA%\DeskBuddy` by design. Delete that folder manually to erase data (and remove the `DeskBuddy` service entry from Windows Credential Manager for the SMTP password).
- **Startup didn't enable after setup.** The optional startup task is per-user for the account that ran Setup. Users can enable startup in Settings → Companion; DeskBuddy writes `HKCU\Software\Microsoft\Windows\CurrentVersion\Run\DeskBuddy = "<installed exe>" --startup` for the current user.
- **A packaged EXE prints nothing for `--version` or `--help`.** Windowed PyInstaller builds have no console attached when launched from Explorer; check the window/About or file properties instead. `--smoke-test` writes its result to `%LOCALAPPDATA%\DeskBuddy\logs\deskbuddy.log` and exits with code 0.

## Build / installer problems

- **PyInstaller build fails** with missing metadata for `jaraco.*` / `keyring`: install `requirements-dev.txt` (keyring + PyInstaller hooks) and rebuild with `python -m PyInstaller --noconfirm --clean DeskBuddy.spec`, or use `python scripts\build_release.py`.
- **EXE opens a console window:** you built with a modified spec (`console=True`). The provided spec sets `console=False`.
- **EXE starts but data appears in an unexpected place:** frozen builds use `%LOCALAPPDATA%\DeskBuddy` unless `--data-dir` or `DESKBUDDY_HOME` is set. From source, data lives in the project folder.
- **Version mismatch during build:** run `python scripts\check_version.py` (and `--tag v1.0.2` when tagging). `app/__init__.py`, `packaging/version_info.txt`, `packaging/DeskBuddy.manifest` and `installer/DeskBuddy.iss` must agree before building/publishing.
- **Inno Setup compile fails:** install Inno Setup 6 (`winget install -e --id JRSoftware.InnoSetup` or set `DESKBUDDY_ISCC_PATH`), and build the PyInstaller output first (`dist\DeskBuddy\`), because the installer script packages that folder. `scripts\build_release.py` locates ISCC automatically.
- **Inno Setup warning about `PrivilegesRequired=admin` and per-user `HKCU` areas:** expected for v1.0.2 — the optional startup task and cleanup intentionally manage the per-user `Run` value while the app installs per-machine.
- **Signing configured but build fails:** make sure `signtool.exe` (Windows SDK or `SIGNTOOL_PATH`) is available, the certificate has the Code Signing EKU and a private key, and the timestamp URL is reachable. See [SIGNING.md](SIGNING.md). The build never falls back to self-signed certificates or publishes unsigned files as signed.

## Tests

- Offline suite: `python -m pytest -q` (live tests skip unless `DESKBUDDY_LIVE_AI=1`).
- Live suite: start `ollama serve`, ensure `qwen3-vl:2b-instruct` (and optionally `qwen3-vl:4b-instruct`) is pulled, then set `$env:DESKBUDDY_LIVE_AI="1"` and run `python -m pytest tests/test_live_ai.py -q -s`. Missing models skip their benchmark case instead of failing.
- Qt tests need `QT_QPA_PLATFORM=offscreen` (set automatically by `tests/conftest.py`).

## Diagnostics checklist

When reporting a problem, collect:

```powershell
python --version
ollama --version
ollama list
Invoke-WebRequest http://127.0.0.1:11434/api/version -UseBasicParsing | Select-Object -ExpandProperty Content
Get-Content "$env:LOCALAPPDATA\DeskBuddy\logs\deskbuddy.log" -Tail 80   # or <project>\logs\deskbuddy.log from source
```

Do **not** share raw screenshots or your `config.json` publicly without checking it; config contains no password but includes your SMTP host, sender and recipient addresses if email is configured.
