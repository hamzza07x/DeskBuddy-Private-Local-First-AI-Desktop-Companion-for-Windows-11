# Code signing pipeline and required certificate

## Why signing is needed

Windows Smart App Control (SAC) and Application Control block unsigned or untrusted binaries on enforced PCs; Windows Defender SmartScreen also warns on files without reputation. DeskBuddy v1.0.0 was blocked on the reference laptop by SAC (CodeIntegrity events 3077/3118). Application Control blocks fix requires a publicly trusted code-signing certificate — see [SECURITY.md](SECURITY.md) and Microsoft's official guidance:

- [Sign your app for Smart App Control compliance](https://learn.microsoft.com/en-us/windows/apps/develop/smart-app-control/code-signing-for-smart-app-control)
- [Code signing options for Windows app developers](https://learn.microsoft.com/en-us/windows/apps/package-and-deploy/code-signing-options)
- [Current status of Windows app distribution features (SmartScreen reputation)](https://learn.microsoft.com/en-us/windows/apps/package-and-deploy/distribution-feature-status)

**Important limits, stated plainly:**

- A self-signed certificate, a test certificate, or an untrusted internal CA does **not** satisfy public trust and will not fix SAC/Smart App Control enforcement.
- Signing with a trusted certificate is necessary for Smart App Control consideration, but Microsoft also applies reputation/cloud intelligence; no certificate type guarantees immediate SAC acceptance.
- Since 2024 Microsoft no longer grants instant SmartScreen bypass for EV certificates. Reputation builds over time from the file hash and the signing certificate/publisher identity. A new release can still show a SmartScreen prompt until reputation accumulates; consistent signing identity helps carry reputation forward.

## What is implemented in this repository

`scripts/sign_windows.ps1` performs real Authenticode signing and verification with Microsoft SignTool:

1. Discovers `signtool.exe` via `SIGNTOOL_PATH`, `PATH`, or the Windows Kits install (`Windows Kits\10\bin\<version>\x64\signtool.exe`).
2. Loads a certificate in one of two ways:
   - **PFX file** via `-PfxPath`/`DESKBUDDY_SIGNING_PFX_PATH`, or a base64-encoded PFX in `DESKBUDDY_SIGNING_PFX_BASE64` (for CI secrets; decoded to a temporary file and removed in `finally`), with password from `DESKBUDDY_SIGNING_PFX_PASSWORD`; or
   - an already-installed certificate thumbprint via `-Thumbprint`/`DESKBUDDY_SIGNING_CERT_THUMBPRINT` (for hardware token/HSM-backed certificates or a certificate installed in `Cert:\CurrentUser\My`).
3. Validates that the certificate has a private key and the Code Signing EKU (`1.3.6.1.5.5.7.3.3`). It does not create or trust self-signed certificates.
4. Signs every requested file with **SHA-256** file digest, **SHA-256** RFC 3161 timestamp digest, and a timestamp URL (`DESKBUDDY_TIMESTAMP_URL` or default `http://timestamp.digicert.com`; e.g. `http://timestamp.globalsign.com/tsa/r6advanced1`, `http://ts.ssl.com`, `http://timestamp.sectigo.com`).
5. Verifies each file with `signtool.exe verify /pa /all /v` and PowerShell `Get-AuthenticodeSignature`; any non-`Valid` result fails the build.
6. Removes any temporary imported certificate/store entry and temporary PFX file on exit. Passwords are never printed.

`scripts/build_release.py` applies signing in the correct order:

1. PyInstaller builds `dist\DeskBuddy\DeskBuddy.exe`.
2. If signing is configured, `DeskBuddy.exe` (and any other `.exe` in the app folder) is signed and verified **before** packaging.
3. The portable ZIP is created containing that signed app folder.
4. Inno Setup compiles `DeskBuddy-Setup-<version>.exe` bundling the signed app files.
5. The installer is signed and verified.
6. `scripts/validate_artifacts.py` verifies package contents, metadata, hashes and signature status. It refuses a signed expectation if any package is not `Valid`; when unsigned it records `UNSIGNED` explicitly in `build-info.json` and release notes.
7. `SHA256SUMS.txt` is calculated **after** signing.

`.github/workflows/tests.yml` passes signing variables from repository secrets only to the build step environment and never echoes them. If the configured certificate is unavailable or `signtool.exe` is missing, the build fails rather than silently publishing unsigned files as signed.

## Required owner action (external blocker)

At the time of the v1.0.1 and v1.0.2 releases, no publicly trusted code-signing certificate was available on the build laptop or in GitHub repository secrets. **The v1.0.1 and v1.0.2 artifacts built by this pipeline are unsigned unless you supply a certificate and rebuild.** No certificate was invented, purchased or faked.

The owner must obtain a certificate from a publicly trusted certificate authority or trusted signing service. Options (prices are public list prices as researched in December 2026 and can change; check providers):

| Option | Approximate cost | Notes / requirements |
| --- | --- | --- |
| **OV code signing certificate** from a publicly trusted CA (DigiCert, Sectigo, GlobalSign, SSL.com, etc.) | Roughly **US$200–500/year** plus token/HSM fees | Requires organisation/identity validation by the CA. Since June 2023 CA/Browser Forum rules require the private key in FIPS 140-2 Level 2 hardware/HSM or equivalent cloud service. If the CA only issues a hardware USB token, run the local build with the token installed (`DESKBUDDY_SIGNING_CERT_THUMBPRINT`) or use the CA's cloud signing service. A PFX works in CI only if the CA's cloud/HSM product allows exporting/importing it under its terms. |
| **EV code signing certificate** | Roughly **US$300–700+/year** plus token/HSM | Stricter identity validation, hardware token/HSM or cloud HSM. No longer grants instant SmartScreen bypass (since 2024). |
| **Microsoft Azure Artifact Signing** (formerly Trusted Signing) | Basic plan **US$9.99/month** for up to 5,000 signatures; Premium US$99.99/month | Requires an Azure subscription, organisation identity validation (eligibility requirements apply) and a certificate profile. Signing is done through Microsoft's service/action (not a PFX). Using it requires adding its signing step/credentials to the workflow; the included script covers PFX/installed-certificate SignTool paths. |
| **SignPath Foundation** (for eligible open-source projects) | Free if accepted | Requires an application and approval; not guaranteed. |

Exact owner steps for the included PFX/thumbprint pipeline:

1. Complete the CA's identity/organisation validation and obtain the code-signing certificate (with Code Signing EKU and a private key you can use for Authenticode).
2. **Local signed build** (recommended if the key is on a hardware token):
   - Install the certificate/token into `Cert:\CurrentUser\My` and note its thumbprint, or place the PFX outside the repo and set `DESKBUDDY_SIGNING_PFX_PATH` and `DESKBUDDY_SIGNING_PFX_PASSWORD`.
   - Set `DESKBUDDY_SIGNING_CERT_THUMBPRINT` (recommended for tokens) or PFX variables, plus `SIGNTOOL_PATH` if `signtool.exe` is not on PATH/Windows Kits.
   - Run `python scripts/build_release.py`.
3. **Signed CI release**:
   - Add repository secrets in GitHub → Settings → Secrets and variables → Actions:
     - `DESKBUDDY_SIGNING_PFX_BASE64`: base64 of the PFX file, e.g. `[Convert]::ToBase64String([IO.File]::ReadAllBytes('C:\secure\codesign.pfx'))` — only if your CA allows PFX/exportable keys. For hardware-token keys, use a self-hosted Windows runner with the token/certificate installed and set `DESKBUDDY_SIGNING_CERT_THUMBPRINT`; hosted `windows-latest` cannot access a USB token.
     - `DESKBUDDY_SIGNING_PFX_PASSWORD`: PFX password.
   - Optional repository variable `DESKBUDDY_TIMESTAMP_URL` to override the timestamp server (default `http://timestamp.digicert.com`).
   - `signtool.exe` must be available to the build (from the Windows SDK; set `SIGNTOOL_PATH` if it is not found automatically). The default hosted Windows runner normally includes the Windows SDK; a self-hosted runner can also use `DESKBUDDY_SIGNING_CERT_THUMBPRINT` with a token/HSM-installed certificate.
   - Never commit `.pfx`, `.p12`, `.pem` private keys, passwords or base64 blobs to Git. Add them only as GitHub encrypted secrets or local environment variables. Restrict build/release permissions to trusted maintainers.
4. Push/retag a release tag (or run the workflow) and confirm `build-info.json` shows `signing.expected = "signed"` and `signature_status = "Valid"` with a non-empty `timestamp_subject` and signer thumbprint in `app_exe.version_info`, `portable_inner_exe.version_info` and `artifacts.installer.version_info`; `RELEASE_NOTES.md` should then say `SIGNED` and not `UNSIGNED`.
5. After signing, Smart App Control enforcement should be retested on an SAC-enabled Windows 11 PC (this remains an external verification step). Signing does not guarantee immediate SmartScreen warning removal; publish consistently and let reputation accumulate.

## Verifying a signed release yourself

```powershell
Get-AuthenticodeSignature .\DeskBuddy-Setup-1.0.2.exe | Format-List Status,StatusMessage,SignerCertificate,TimeStamperCertificate
Get-FileHash .\DeskBuddy-Setup-1.0.2.exe -Algorithm SHA256
Get-Content .\SHA256SUMS.txt
```

For a signed build, Status must be `Valid`, the timestamp certificate should be present (so the signature remains valid after the certificate expires), and the SHA-256 must match. Inside the portable ZIP, `DeskBuddy\DeskBuddy.exe` should also have Status `Valid`. If Status is `NotSigned`, the build is unsigned and may be blocked by Smart App Control; see [INSTALL.md](INSTALL.md).

## Secrets and key hygiene

- No keys, certificates or signing secrets are committed. `.gitignore` ignores PFX/P12/PEM/KEY files and temporary build output; keep real certificates outside the repository.
- The CI build step gets signing variables through `env:` from `secrets.*`, and the helper does not echo them. GitHub masks registered secrets in logs; avoid printing environment variables in custom debugging steps.
- For an organisation, restrict who can push tags/create releases, enable branch protection, and prefer short-lived workload identity federation / cloud signing over long-lived PFX exports where the CA supports it.
