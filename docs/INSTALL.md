# Installing and running DeskBuddy 1.0.2

DeskBuddy is a native Windows 11 x64 desktop application. Ordinary users do **not** need Python, a console, or any source code.

## 1. Download

Get the release files from the [v1.0.2 GitHub release](https://github.com/hamzza07x/DeskBuddy-Private-Local-First-AI-Desktop-Companion-for-Windows-11/releases/tag/v1.0.2):

| File | Purpose |
| --- | --- |
| `DeskBuddy-Setup-1.0.2.exe` | Recommended. Standard per-machine installer with Start Menu, Installed Apps and optional desktop/startup integration. |
| `DeskBuddy-1.0.2-windows-x64-portable.zip` | No-install copy. Extract the whole `DeskBuddy` folder and run `DeskBuddy.exe`. |
| `SHA256SUMS.txt` | SHA-256 hashes of the two packages above. Verify before running, especially if the build is unsigned. |
| `build-info.json` / `RELEASE_NOTES.md` | Build, version, signature-verification and validation details for that release. |

Verify the download in PowerShell (adjust the path to your Downloads folder):

```powershell
Get-FileHash .\DeskBuddy-Setup-1.0.2.exe -Algorithm SHA256
Get-Content .\SHA256SUMS.txt
Get-AuthenticodeSignature .\DeskBuddy-Setup-1.0.2.exe | Format-List Status,StatusMessage,SignerCertificate
```

If `Status` is `NotSigned`, the build is unsigned (see [Security and signing](#security-and-signing) below). Only run it if you downloaded it from the official repository and the SHA-256 matches. Never disable Smart App Control, Microsoft Defender or another security control to install DeskBuddy.

## 2. Install (recommended)

1. Double-click `DeskBuddy-Setup-1.0.2.exe`. Windows asks for administrator permission (UAC) because DeskBuddy installs for all users under `C:\Program Files\DeskBuddy`.
2. Accept or change the folder. The default `C:\Program Files\DeskBuddy` is recommended.
3. On the Additional Tasks page choose:
   - **Create a desktop shortcut** (optional, unchecked by default; it is created on the Public desktop because this is a per-machine install).
   - **Start DeskBuddy quietly when I sign in** (optional, unchecked by default; monitoring still stays off until you enable it in the app). This writes a per-user `HKCU\...\Run` value for the Windows account that ran Setup and points to the installed EXE. Users who enable startup later in Settings get the same value for their own account.
4. Finish the wizard. Leave **Launch DeskBuddy** checked to open it immediately (Setup de-elevates the launch so DeskBuddy does not run as administrator).

Silent install for managed deployment (administrator PowerShell):

```powershell
Start-Process .\DeskBuddy-Setup-1.0.2.exe -Wait -ArgumentList '/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART'
```

The installer writes per-machine files and registration (the Inno Setup compiler prints an informational warning about per-user `HKCU` usage because of the optional per-user startup task and cleanup; this is expected). It never writes your personal data under Program Files. Silent installs accept optional Inno Setup switches, e.g. `/TASKS=desktopicon,autostart` or `/DIR="D:\Apps\DeskBuddy"`; with no `/TASKS` switch no optional task is selected.

### Upgrading from 1.0.0

DeskBuddy 1.0.0 installed per-user under `%LOCALAPPDATA%\Programs\DeskBuddy`. Running the 1.0.2 installer as the same Windows user:

- removes the old per-user program files, shortcuts and per-user Installed Apps entry;
- installs the standard per-machine copy in `C:\Program Files\DeskBuddy` and adds the new Start Menu/Installed Apps registration;
- preserves `%LOCALAPPDATA%\DeskBuddy` (settings, database, reports, logs, remaining raw screenshots) and Ollama models in `%USERPROFILE%\.ollama`.

If the old copy is still running, close DeskBuddy first. Setup does not run any executable taken from a user-writable registry key during migration.

Upgrading from v1.0.1 works the same way: close DeskBuddy, run the v1.0.2 installer, and `%LOCALAPPDATA%\DeskBuddy` is preserved. v1.0.2 fixes the onboarding dialog crash and Overview refresh errors present in v1.0.1.

### Existing / custom folders

Setup defaults to the standard `Program Files\DeskBuddy` location so the application behaves like a normal machine-wide Windows app and future upgrades find it. If a previous custom v1.0.0 installation exists elsewhere (not the known `%LOCALAPPDATA%\Programs\DeskBuddy` folder, which the upgrader migrates automatically), uninstall that copy first; your data folder is still preserved. If the target folder contains unrelated files, move them before installing.

### Insufficient permissions or interrupted setup

Installation needs administrator approval. If UAC is cancelled or the account is not allowed to write `Program Files`, Setup stops and rolls back without touching your data. Setup writes a log in `%TEMP%` (search for `Setup Log *.txt`) — never post a log without checking it for personal paths.

## 3. First launch

1. Start **DeskBuddy** from the Start Menu, Windows Search, desktop shortcut or taskbar (pin it from the Start Menu/taskbar normally).
2. Read the onboarding dialog. **Nothing is captured before you finish onboarding and explicitly enable monitoring.** First run has monitoring disabled.
3. The dashboard opens on Overview. Pip, the always-on-top desk companion, appears with a status pill; the tray icon lets you reopen the dashboard or exit.
4. Choose **Enable monitoring** only when you are ready. Raw screenshots are kept locally for 3 days by default and excluded apps/titles (password managers, banking, private messaging, email clients, incognito/2FA pages) are skipped before capture.
5. Optional: open **Settings → AI & Model** to check local AI status, and **Settings → Companion** to enable/disable startup. Startup uses `HKCU\Software\Microsoft\Windows\CurrentVersion\Run\DeskBuddy = "<installed exe>" --startup`.

Where your data lives:

| Data | Location |
| --- | --- |
| Program files (read-only, per-machine) | `C:\Program Files\DeskBuddy` |
| Settings, SQLite database, logs, reports, raw screenshots | `%LOCALAPPDATA%\DeskBuddy` |
| SMTP password (if configured) | Windows Credential Manager, service `DeskBuddy` |
| Ollama models and Ollama runtime | `%USERPROFILE%\.ollama` and `%LOCALAPPDATA%\Programs\Ollama` (managed by Ollama) |

Override the data folder with `--data-dir PATH` or `DESKBUDDY_HOME` if needed.

## 4. Ollama and local AI model setup

DeskBuddy works without Ollama for capture, activity grouping and reports (analysis rows are marked AI unavailable). Vision analysis requires the separate free [Ollama for Windows](https://ollama.com/download/windows) app. It is not bundled.

1. Install Ollama for Windows and start it once. Verify in PowerShell:

   ```powershell
   Invoke-WebRequest http://127.0.0.1:11434/api/version -UseBasicParsing | Select-Object -ExpandProperty Content
   ```

2. In DeskBuddy open **Settings → AI & Model** and click **Refresh status**. DeskBuddy accepts only loopback Ollama URLs (`127.0.0.1`, `localhost`, `::1`). If Ollama is installed but not running and `auto_start_ollama` is enabled, DeskBuddy can start `ollama serve` on loopback; a server started this way is stopped again when DeskBuddy exits. A server you started yourself is left alone.
3. Download the recommended model either from DeskBuddy (it asks for approval first and shows progress) or manually:

   ```powershell
   ollama pull qwen3-vl:2b-instruct
   ```

   This downloads about 1.9 GB. On the reference i5-1334U CPU-only laptop one analysis takes about 57–61 s and peaks around 2.8 GB RAM. `qwen3-vl:4b-instruct` is optional (~3.3 GB, about 116–133 s, ~4.4 GB RAM); 8B is offered only for machines with enough RAM. **Use the explicit `-instruct` tags** — bare `qwen3-vl:2b` / `4b` are thinking variants and behave differently.
4. Nothing is downloaded silently; models are stored by Ollama in your user profile. No screenshots or prompts leave this PC: requests go only to loopback Ollama; no telemetry is sent.

More detail: [Configuration](CONFIGURATION.md), [Troubleshooting](TROUBLESHOOTING.md), [Benchmarks](BENCHMARKS.md).

## 5. Portable ZIP

Extract the **entire** `DeskBuddy` folder (do not move only the EXE; `_internal` is required), then run `DeskBuddy.exe`. The portable build behaves like the installed app and still stores user data in `%LOCALAPPDATA%\DeskBuddy` unless `--data-dir` or `DESKBUDDY_HOME` is set. It creates no shortcuts or Installed Apps entry; create shortcuts manually if desired. Run `DeskBuddy.exe --version` (or check file properties) to see the version.

## 6. Uninstall

Use **Settings → Apps → Installed apps → DeskBuddy → Uninstall**, or Start Menu → DeskBuddy → **Uninstall DeskBuddy**.

- Removed: program files (`C:\Program Files\DeskBuddy`), Start Menu shortcuts, desktop shortcut (if created), Installed Apps registration, uninstaller, and the per-user startup entry when it points at the uninstalling copy (startup values pointing at any other copy are left untouched).
- **Never removed automatically:** `%LOCALAPPDATA%\DeskBuddy` (settings, database, reports, logs, remaining screenshots), Ollama models (`%USERPROFILE%\.ollama`), Ollama itself. This prevents accidental loss of personal data.
- To erase your DeskBuddy data after uninstalling: delete `%LOCALAPPDATA%\DeskBuddy` manually. SMTP passwords stay in Windows Credential Manager until removed there (service `DeskBuddy`). To remove downloaded models, use `ollama rm qwen3-vl:2b-instruct` (and any other models you pulled) or uninstall Ollama.
- Reinstalling later reuses the preserved data folder.

Silent uninstall (administrator PowerShell):

```powershell
Start-Process 'C:\Program Files\DeskBuddy\unins000.exe' -Wait -ArgumentList '/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART'
```

The same data-preservation rule applies.

## 7. Security and signing

- **Unsigned v1.0.2 release:** the v1.0.2 artifacts are **unsigned** (`build-info.json` records `"expected_signing": "unsigned"` and `NotSigned` for the app EXE, portable inner EXE and installer) because no publicly trusted code-signing certificate was available. On a PC with Smart App Control (SAC) or Application Control enforced, Windows can block them with `An Application Control policy has blocked this file`; SmartScreen may also warn on downloaded files. If the build you downloaded is unsigned, the only supported options are to use a signed build from the project or run from source; do **not** weaken Windows security. See [SIGNING.md](SIGNING.md) for the owner-supplied publicly trusted certificate requirement, costs, pipeline and remaining external action.
- **Signed builds:** the build pipeline signs the app EXE before packaging and the installer after compilation using SHA-256 file digests and RFC 3161 timestamping, then verifies with `signtool verify /pa /all`. Signing improves trust and SmartScreen reputation, but a new certificate/release can still show reputation prompts until reputation accumulates; signing does not guarantee immediate SmartScreen/SAC acceptance.
- **Defender / antivirus:** DeskBuddy does not disable Defender, alter security policies, add exclusions, install services/drivers, download hidden code, or request admin rights at runtime. If a legitimate build is falsely flagged, submit it to Microsoft as developer and verify hashes/signature instead of adding broad exclusions.

Full privacy/security model: [SECURITY.md](SECURITY.md). Release/build/signing pipeline: [SIGNING.md](SIGNING.md), [Troubleshooting](TROUBLESHOOTING.md).
