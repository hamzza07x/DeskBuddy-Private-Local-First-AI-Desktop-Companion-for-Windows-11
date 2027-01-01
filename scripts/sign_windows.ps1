<#
.SYNOPSIS
Sign one or more Windows executables with a publicly trusted Authenticode
certificate using Microsoft SignTool (SHA-256 file digest + RFC 3161 timestamp),
then verify each signature.

.DESCRIPTION
Certificate sources (in priority order):
  -Thumbprint / DESKBUDDY_SIGNING_CERT_THUMBPRINT : certificate already in
      Cert:\CurrentUser\My or Cert:\LocalMachine\My (e.g. hardware token/HSM).
  -PfxBase64 / DESKBUDDY_SIGNING_PFX_BASE64 (+ DESKBUDDY_SIGNING_PFX_PASSWORD) :
      base64 PFX, intended for CI secrets; decoded to a temporary file that is
      removed on exit.
  -PfxPath / DESKBUDDY_SIGNING_PFX_PATH (+ DESKBUDDY_SIGNING_PFX_PASSWORD) :
      PFX file outside the repository.

This script never creates a self-signed certificate, never alters Windows
security policy, and never prints passwords. SignTool verify /pa /all enforces
public trust; any invalid/untrusted signature makes the script fail.

.EXAMPLE
$env:DESKBUDDY_SIGNING_CERT_THUMBPRINT = '0123456789ABCDEF...'
./scripts/sign_windows.ps1 -Paths dist/DeskBuddy/DeskBuddy.exe
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true, Position = 0)]
    [string[]]$Paths,

    [string]$PfxPath = $env:DESKBUDDY_SIGNING_PFX_PATH,
    [string]$PfxBase64 = $env:DESKBUDDY_SIGNING_PFX_BASE64,
    [string]$PfxPassword = $env:DESKBUDDY_SIGNING_PFX_PASSWORD,
    [string]$Thumbprint = $env:DESKBUDDY_SIGNING_CERT_THUMBPRINT,
    [string]$TimestampUrl = $env:DESKBUDDY_TIMESTAMP_URL,
    [string]$SignToolPath = $env:SIGNTOOL_PATH
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

if ([string]::IsNullOrWhiteSpace($TimestampUrl)) {
    $TimestampUrl = 'http://timestamp.digicert.com'
}

function Find-SignTool {
    param([string]$ExplicitPath)

    if (-not [string]::IsNullOrWhiteSpace($ExplicitPath)) {
        if (-not (Test-Path -LiteralPath $ExplicitPath -PathType Leaf)) {
            throw "SIGNTOOL_PATH was set but does not exist: $ExplicitPath"
        }
        return (Resolve-Path -LiteralPath $ExplicitPath).Path
    }

    $command = Get-Command signtool.exe -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($null -ne $command -and (Test-Path -LiteralPath $command.Source)) {
        return $command.Source
    }

    $roots = @()
    if (${env:ProgramFiles(x86)}) { $roots += (Join-Path ${env:ProgramFiles(x86)} 'Windows Kits\10\bin') }
    if ($env:ProgramFiles) { $roots += (Join-Path $env:ProgramFiles 'Windows Kits\10\bin') }

    $candidates = @()
    foreach ($root in $roots) {
        if (Test-Path -LiteralPath $root) {
            $candidates += Get-ChildItem -LiteralPath $root -Filter 'signtool.exe' -Recurse -File -ErrorAction SilentlyContinue |
                Where-Object { $_.FullName -match '\\x64\\signtool\.exe$' }
        }
    }
    if ($candidates.Count -gt 0) {
        $sorted = $candidates | Sort-Object -Property @{
            Expression = {
                $versionDir = Split-Path (Split-Path $_.DirectoryName -Parent) -Leaf
                try { [version]$versionDir } catch { [version]'0.0' }
            }
            Descending = $true
        }
        return $sorted[0].FullName
    }
    throw 'signtool.exe was not found. Install the Windows SDK (Signing Tools) or set SIGNTOOL_PATH.'
}

function Assert-CodeSigningCertificate {
    param([System.Security.Cryptography.X509Certificates.X509Certificate2]$Certificate)

    if ($null -eq $Certificate) { throw 'No signing certificate was loaded.' }
    if (-not $Certificate.HasPrivateKey) {
        throw "The selected certificate has no private key: $($Certificate.Subject)"
    }
    $codeSigningOid = '1.3.6.1.5.5.7.3.3'
    $hasEku = $false
    foreach ($usage in $Certificate.EnhancedKeyUsageList) {
        if ($usage.ObjectId -eq $codeSigningOid) { $hasEku = $true; break }
    }
    if (-not $hasEku) {
        throw "The selected certificate does not have the Code Signing EKU ($codeSigningOid): $($Certificate.Subject)"
    }
    $now = Get-Date
    if ($now -lt $Certificate.NotBefore -or $now -gt $Certificate.NotAfter) {
        throw "The selected certificate is not valid now (NotBefore=$($Certificate.NotBefore), NotAfter=$($Certificate.NotAfter))."
    }
}

function Get-StoreCertificate {
    param([string]$Thumb)

    $normalized = ($Thumb -replace '[^0-9A-Fa-f]', '').ToUpperInvariant()
    if ($normalized.Length -ne 40) {
        throw 'The signing certificate thumbprint must be a 40-character SHA-1 certificate thumbprint.'
    }
    foreach ($location in @('CurrentUser', 'LocalMachine')) {
        $path = "Cert:\$location\My\$normalized"
        if (Test-Path -LiteralPath $path) {
            $cert = Get-Item -LiteralPath $path
            return [pscustomobject]@{
                Certificate = $cert
                Location = $location
            }
        }
    }
    throw "No certificate with thumbprint $normalized was found in Cert:\CurrentUser\My or Cert:\LocalMachine\My."
}

$resolvedPaths = @()
foreach ($item in $Paths) {
    if (-not (Test-Path -LiteralPath $item -PathType Leaf)) {
        throw "File to sign does not exist: $item"
    }
    $resolvedPaths += (Resolve-Path -LiteralPath $item).Path
}
if ($resolvedPaths.Count -eq 0) { throw 'No files were supplied to sign.' }

$signtool = Find-SignTool -ExplicitPath $SignToolPath
Write-Host "SignTool: $signtool"
Write-Host "Digest: SHA-256 | Timestamp digest: SHA-256 | Timestamp URL: $TimestampUrl"

$tempPfx = $null
$importedCert = $null
$storeCert = $null
$storeCertLocation = 'CurrentUser'
$store = $null

try {
    if (-not [string]::IsNullOrWhiteSpace($Thumbprint)) {
        $found = Get-StoreCertificate -Thumb $Thumbprint
        $storeCert = $found.Certificate
        $storeCertLocation = $found.Location
        $thumb = $storeCert.Thumbprint.ToUpperInvariant()
    }
    elseif (-not [string]::IsNullOrWhiteSpace($PfxBase64) -or -not [string]::IsNullOrWhiteSpace($PfxPath)) {
        if (-not [string]::IsNullOrWhiteSpace($PfxBase64)) {
            $clean = ($PfxBase64 -replace '\s', '')
            try {
                $bytes = [Convert]::FromBase64String($clean)
            }
            catch {
                throw 'DESKBUDDY_SIGNING_PFX_BASE64 is not valid base64.'
            }
            $tempPfx = Join-Path ([IO.Path]::GetTempPath()) ("deskbuddy-sign-" + [Guid]::NewGuid().ToString('N') + '.pfx')
            [IO.File]::WriteAllBytes($tempPfx, $bytes)
            $pfxSource = $tempPfx
        }
        else {
            if (-not (Test-Path -LiteralPath $PfxPath -PathType Leaf)) {
                throw "DESKBUDDY_SIGNING_PFX_PATH does not exist: $PfxPath"
            }
            $pfxSource = (Resolve-Path -LiteralPath $PfxPath).Path
        }

        $flags = [System.Security.Cryptography.X509Certificates.X509KeyStorageFlags]::UserKeySet -bor `
                 [System.Security.Cryptography.X509Certificates.X509KeyStorageFlags]::PersistKeySet
        $password = if ($null -eq $PfxPassword) { '' } else { $PfxPassword }
        try {
            $importedCert = New-Object -TypeName System.Security.Cryptography.X509Certificates.X509Certificate2 -ArgumentList @($pfxSource, $password, $flags)
        }
        catch {
            throw 'Could not open the PFX with the supplied password. Check DESKBUDDY_SIGNING_PFX_PASSWORD/PFX and that the file is a valid PKCS#12 with a private key.'
        }
        Assert-CodeSigningCertificate -Certificate $importedCert

        $store = New-Object System.Security.Cryptography.X509Certificates.X509Store('My', 'CurrentUser')
        $store.Open([System.Security.Cryptography.X509Certificates.OpenFlags]::ReadWrite)
        $store.Add($importedCert)
        $store.Close()
        $store = $null
        $found = Get-StoreCertificate -Thumb $importedCert.Thumbprint
        $storeCert = $found.Certificate
        $storeCertLocation = $found.Location
        $thumb = $storeCert.Thumbprint.ToUpperInvariant()
    }
    else {
        throw 'No signing certificate was configured. Set DESKBUDDY_SIGNING_CERT_THUMBPRINT, DESKBUDDY_SIGNING_PFX_BASE64 (+ DESKBUDDY_SIGNING_PFX_PASSWORD), or DESKBUDDY_SIGNING_PFX_PATH (+ password).'
    }

    Assert-CodeSigningCertificate -Certificate $storeCert

    $storeArgs = @()
    if ($storeCertLocation -eq 'LocalMachine') {
        # SignTool searches CurrentUser\My unless /sm is passed for LocalMachine.
        $storeArgs = @('/sm')
    }

    foreach ($file in $resolvedPaths) {
        Write-Host "Signing: $file"
        & $signtool sign @storeArgs /fd SHA256 /td SHA256 /tr $TimestampUrl /sha1 $thumb /v $file
        if ($LASTEXITCODE -ne 0) {
            throw "signtool sign failed for $file (exit $LASTEXITCODE)."
        }

        & $signtool verify /pa /all /v $file
        if ($LASTEXITCODE -ne 0) {
            throw "signtool verify /pa /all failed for $file (exit $LASTEXITCODE). The certificate chain may not be publicly trusted."
        }

        $signature = Get-AuthenticodeSignature -LiteralPath $file
        if ($signature.Status -ne [System.Management.Automation.SignatureStatus]::Valid) {
            throw "Get-AuthenticodeSignature returned $($signature.Status) for ${file}: $($signature.StatusMessage)"
        }
        if ($null -eq $signature.SignerCertificate -or $signature.SignerCertificate.Thumbprint.ToUpperInvariant() -ne $thumb) {
            throw "Signature verification for $file did not report the expected signing certificate."
        }
        if ($null -eq $signature.TimeStamperCertificate) {
            throw "Signature for $file has no timestamp countersignature."
        }
        Write-Host ("VERIFIED: {0} | Status=Valid | Signer={1} | Thumbprint={2} | Timestamped=True" -f $file, $signature.SignerCertificate.Subject, $thumb)
    }
}
finally {
    if ($null -ne $store) {
        try { $store.Close() } catch { }
    }
    if ($null -ne $importedCert) {
        # Remove the temporary certificate we added to the user's personal store.
        try {
            $cleanupStore = New-Object System.Security.Cryptography.X509Certificates.X509Store('My', 'CurrentUser')
            $cleanupStore.Open([System.Security.Cryptography.X509Certificates.OpenFlags]::ReadWrite)
            $cleanupStore.Remove($importedCert)
            $cleanupStore.Close()
        }
        catch { }
        # Best-effort removal of the persisted private-key container created by PersistKeySet.
        try {
            $container = $importedCert.PrivateKey.CspKeyContainerInfo.KeyContainerName
            if (-not [string]::IsNullOrWhiteSpace($container)) {
                & certutil.exe -user -delkey $container *> $null
            }
        }
        catch { }
        try { $importedCert.Reset() } catch { }
    }
    if ($null -ne $storeCert) {
        try { $storeCert.Reset() } catch { }
    }
    if ($null -ne $tempPfx -and (Test-Path -LiteralPath $tempPfx)) {
        Remove-Item -LiteralPath $tempPfx -Force -ErrorAction SilentlyContinue
    }
}
