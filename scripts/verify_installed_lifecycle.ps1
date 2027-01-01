<#
.SYNOPSIS
End-to-end installed-app lifecycle verification for DeskBuddy on a clean Windows
test machine (Windows Sandbox / VM or the GitHub Actions Windows runner).

.DESCRIPTION
Runs destructive install/uninstall tests against the real Inno Setup installer:
  - optional upgrade from the published v1.0.0 installer (removes old per-user
    install, installs Program Files copy, preserves %LOCALAPPDATA%\DeskBuddy)
  - silent install with desktop shortcut + startup task
  - file/version/manifest/signature checks
  - Start Menu, optional desktop shortcut, Installed Apps registry checks
  - packaged EXE smoke run via --smoke-test (default %LOCALAPPDATA%\DeskBuddy data root)
  - single-instance hand-off between two packaged EXE processes
  - uninstall removes binaries/shortcuts/registration/startup but preserves data
  - reinstall without optional tasks and data preservation check
  - final uninstall

Requires an elevated PowerShell session. This script is destructive: it removes
any existing DeskBuddy test installation and test data folder on the machine.
Outside GitHub Actions it refuses to run unless -Force is passed. Only run it in
a disposable Windows Sandbox/VM or a dedicated CI runner.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$InstallerPath,

    [string]$ReleaseDir = '',

    [string]$LegacyInstallerPath = $env:DESKBUDDY_LEGACY_INSTALLER_PATH,

    [switch]$Force,

    [string]$ReportPath = ''
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$rootDir = Split-Path -Parent $PSScriptRoot
if ([string]::IsNullOrWhiteSpace($ReleaseDir)) {
    $ReleaseDir = Join-Path $rootDir 'release\v1.0.1'
}
$ReleaseDir = (Resolve-Path -LiteralPath $ReleaseDir).Path
$InstallerPath = (Resolve-Path -LiteralPath $InstallerPath).Path
if ([string]::IsNullOrWhiteSpace($ReportPath)) {
    $ReportPath = Join-Path $ReleaseDir 'lifecycle-verification.txt'
}

$isCi = ($env:GITHUB_ACTIONS -eq 'true')
if (-not $isCi -and -not $Force) {
    throw 'This lifecycle script is destructive. Run it in Windows Sandbox/VM or CI, or pass -Force explicitly.'
}
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Installed lifecycle verification needs an elevated (administrator) PowerShell session.'
}

$buildInfoPath = Join-Path $ReleaseDir 'build-info.json'
if (-not (Test-Path -LiteralPath $buildInfoPath)) {
    throw "build-info.json was not found in $ReleaseDir"
}
$buildInfo = Get-Content -LiteralPath $buildInfoPath -Raw | ConvertFrom-Json
$version = [string]$buildInfo.version
$expectedSigning = [string]$buildInfo.expected_signing

if (Test-Path -LiteralPath $ReportPath) { Remove-Item -LiteralPath $ReportPath -Force }
function Write-Log {
    param([string]$Message)
    $line = '[{0:HH:mm:ss}] {1}' -f (Get-Date), $Message
    Write-Host $line
    Add-Content -LiteralPath $ReportPath -Value $line -Encoding UTF8
}
function Assert-True {
    param([bool]$Condition, [string]$Message)
    if (-not $Condition) { throw "ASSERTION FAILED: $Message" }
    Write-Log "PASS: $Message"
}
function Wait-Until {
    param([scriptblock]$Condition, [int]$TimeoutSeconds, [string]$Description)
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        if (& $Condition) { return }
        Start-Sleep -Milliseconds 500
    }
    throw "Timed out after $TimeoutSeconds s waiting for: $Description"
}
function Get-ShortcutInfo {
    param([string]$ShortcutPath)
    $shell = New-Object -ComObject WScript.Shell
    return $shell.CreateShortcut($ShortcutPath)
}
function Get-FileSignatureInfo {
    param([string]$Path)
    $sig = Get-AuthenticodeSignature -LiteralPath $Path
    return [pscustomobject]@{
        Status = [string]$sig.Status
        Subject = if ($sig.SignerCertificate) { [string]$sig.SignerCertificate.Subject } else { '' }
        Thumbprint = if ($sig.SignerCertificate) { ([string]$sig.SignerCertificate.Thumbprint).ToUpperInvariant() } else { '' }
        HasTimestamp = ($null -ne $sig.TimeStamperCertificate)
    }
}
function Assert-SignatureMatchesBuild {
    param([string]$FilePath, [string]$Label)
    $sig = Get-FileSignatureInfo -Path $FilePath
    if ($expectedSigning -eq 'signed') {
        Assert-True ($sig.Status -eq 'Valid') "$Label signature is Valid (was $($sig.Status))"
        Assert-True $sig.HasTimestamp "$Label signature is timestamped"
        $expectedThumb = ([string]$buildInfo.signing.signer_thumbprint).ToUpperInvariant()
        if (-not [string]::IsNullOrWhiteSpace($expectedThumb)) {
            Assert-True ($sig.Thumbprint -eq $expectedThumb) "$Label signer thumbprint matches build-info.json"
        }
    }
    else {
        Assert-True ($sig.Status -eq 'NotSigned') "$Label is explicitly unsigned/NotSigned as reported in build-info.json"
    }
}

$programFiles = [Environment]::GetFolderPath('ProgramFiles')
$installDir = Join-Path $programFiles 'DeskBuddy'
$installExe = Join-Path $installDir 'DeskBuddy.exe'
$uninstaller = Join-Path $installDir 'unins000.exe'
$startMenuDir = Join-Path $env:ProgramData 'Microsoft\Windows\Start Menu\Programs\DeskBuddy'
$startMenuLnk = Join-Path $startMenuDir 'DeskBuddy.lnk'
$startMenuUninstallLnk = Join-Path $startMenuDir 'Uninstall DeskBuddy.lnk'
$commonDesktop = [Environment]::GetFolderPath('CommonDesktopDirectory')
$desktopLnk = Join-Path $commonDesktop 'DeskBuddy.lnk'
$userPrograms = [Environment]::GetFolderPath('Programs')
$legacyStartMenuDir = Join-Path $userPrograms 'DeskBuddy'
$legacyUserDesktop = Join-Path ([Environment]::GetFolderPath('Desktop')) 'DeskBuddy.lnk'
$legacyInstallDir = Join-Path $env:LOCALAPPDATA 'Programs\DeskBuddy'
$legacyExe = Join-Path $legacyInstallDir 'DeskBuddy.exe'
$legacyUninstaller = Join-Path $legacyInstallDir 'unins000.exe'
$dataDir = Join-Path $env:LOCALAPPDATA 'DeskBuddy'
$logPath = Join-Path $dataDir 'logs\deskbuddy.log'
$dbPath = Join-Path $dataDir 'data\deskbuddy.db'
$configPath = Join-Path $dataDir 'data\config.json'
$uninstallKey = 'HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{B6F3C0F2-2C7E-4E0B-9C1D-5A4E7F8A9B10}_is1'
$legacyKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{B6F3C0F2-2C7E-4E0B-9C1D-5A4E7F8A9B10}_is1'
$runKeyPath = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
$startupFolderLnk = Join-Path ([Environment]::GetFolderPath('Startup')) 'DeskBuddy.lnk'

Write-Log "DeskBuddy installed lifecycle verification"
Write-Log "OS: $([Environment]::OSVersion.VersionString) | PowerShell: $($PSVersionTable.PSVersion) | User: $env:USERNAME | CI: $isCi"
Write-Log "ReleaseDir: $ReleaseDir | Version: $version | Expected signing: $expectedSigning"
Write-Log "Installer: $InstallerPath"

function Reset-TestEnvironment {
    Write-Log 'Resetting test environment (uninstall leftover app, remove test data/registration/shortcuts)'
    if (Test-Path -LiteralPath $uninstaller) {
        Start-Process -FilePath $uninstaller -ArgumentList '/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART' | Out-Null
        try {
            Wait-Until -TimeoutSeconds 90 -Description 'leftover uninstall to finish' -Condition {
                (-not (Test-Path -LiteralPath $installExe)) -and (-not (Test-Path -LiteralPath $uninstallKey))
            }
        }
        catch { }
    }
    if (Test-Path -LiteralPath $legacyUninstaller) {
        Start-Process -FilePath $legacyUninstaller -ArgumentList '/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART' | Out-Null
        try {
            Wait-Until -TimeoutSeconds 60 -Description 'leftover legacy uninstall to finish' -Condition {
                (-not (Test-Path -LiteralPath $legacyExe)) -and (-not (Test-Path -LiteralPath $legacyKey))
            }
        }
        catch { }
    }
    foreach ($path in @($installDir, $legacyInstallDir, $startMenuDir, $dataDir)) {
        if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path -Recurse -Force -ErrorAction SilentlyContinue }
    }
    foreach ($path in @($desktopLnk, $startupFolderLnk, $legacyUserDesktop)) {
        if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue }
    }
    foreach ($key in @($uninstallKey, $legacyKey)) {
        if (Test-Path -LiteralPath $key) { Remove-Item -LiteralPath $key -Recurse -Force -ErrorAction SilentlyContinue }
    }
    if (Test-Path -LiteralPath $runKeyPath) {
        Remove-ItemProperty -LiteralPath $runKeyPath -Name 'DeskBuddy' -ErrorAction SilentlyContinue
    }
    Start-Sleep -Seconds 1
}

function Invoke-Setup {
    param([string]$SetupPath, [string]$Tasks, [int]$TimeoutSeconds = 240)
    $arguments = @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART')
    if (-not [string]::IsNullOrWhiteSpace($Tasks)) { $arguments += "/TASKS=$Tasks" }
    Write-Log "Running setup silently: $SetupPath (tasks='$Tasks')"
    $proc = Start-Process -FilePath $SetupPath -ArgumentList $arguments -PassThru
    if (-not $proc.WaitForExit($TimeoutSeconds * 1000)) {
        try { $proc.Kill() } catch { }
        throw "Setup did not finish within $TimeoutSeconds s: $SetupPath"
    }
    $proc.Refresh()
    Write-Log "Setup exit code: $($proc.ExitCode)"
    Assert-True ($proc.ExitCode -eq 0) "Setup exited with code 0 ($SetupPath)"
}

function Wait-ForInstalledApp {
    param([string]$ExpectedVersion)
    Wait-Until -TimeoutSeconds 90 -Description 'installed DeskBuddy.exe and Installed Apps registration' -Condition {
        (Test-Path -LiteralPath $installExe) -and (Test-Path -LiteralPath $uninstallKey)
    }
    $vi = (Get-Item -LiteralPath $installExe).VersionInfo
    Assert-True (([string]$vi.ProductVersion).StartsWith($ExpectedVersion)) "installed EXE ProductVersion $($vi.ProductVersion) matches $ExpectedVersion"
    Assert-True (([string]$vi.FileVersion).StartsWith($ExpectedVersion)) "installed EXE FileVersion $($vi.FileVersion) matches $ExpectedVersion"
    Assert-True ([string]$vi.ProductName -eq 'DeskBuddy') 'installed EXE ProductName is DeskBuddy'
    Assert-True ([string]$vi.CompanyName -eq 'DeskBuddy') 'installed EXE CompanyName is DeskBuddy'
}

function Wait-ForUninstall {
    param([int]$TimeoutSeconds = 120)
    Wait-Until -TimeoutSeconds $TimeoutSeconds -Description 'uninstall to remove files, shortcuts and registration' -Condition {
        (-not (Test-Path -LiteralPath $installExe)) -and
        (-not (Test-Path -LiteralPath $uninstallKey)) -and
        (-not (Test-Path -LiteralPath $startMenuDir)) -and
        (-not (Test-Path -LiteralPath $desktopLnk))
    }
    Wait-Until -TimeoutSeconds 20 -Description 'install folder cleanup' -Condition {
        -not (Test-Path -LiteralPath $installDir)
    }
    $runValue = $null
    if (Test-Path -LiteralPath $runKeyPath) {
        $runValue = (Get-ItemProperty -LiteralPath $runKeyPath -Name 'DeskBuddy' -ErrorAction SilentlyContinue).DeskBuddy
    }
    Assert-True ($null -eq $runValue) 'startup Run value removed on uninstall'
}

function Invoke-SmokeRun {
    param([string]$Label)
    Write-Log "Starting installed EXE smoke run ($Label): $installExe --smoke-test --minimized"
    $proc = Start-Process -FilePath $installExe -WorkingDirectory $installDir -ArgumentList '--smoke-test','--minimized' -PassThru
    if (-not $proc.WaitForExit(60000)) {
        try { $proc.Kill() } catch { }
        throw "Installed smoke run ($Label) did not exit within 60 s"
    }
    $proc.Refresh()
    Assert-True ($proc.ExitCode -eq 0) "installed EXE smoke run ($Label) exited cleanly (exit $($proc.ExitCode))"
    Start-Sleep -Milliseconds 400
    Assert-True (Test-Path -LiteralPath $logPath) "log file exists at $logPath"
    Assert-True (Test-Path -LiteralPath $dbPath) "database exists under %LOCALAPPDATA%\DeskBuddy"
    $logText = Get-Content -LiteralPath $logPath -Raw
    Assert-True ($logText -match "DeskBuddy $([regex]::Escape($version)) started") "log records DeskBuddy $version started"
    Assert-True ($logText -match 'Smoke-test complete \(exit code 0\)') 'log records clean smoke-test shutdown'
    $leftover = Get-Process -Name 'DeskBuddy' -ErrorAction SilentlyContinue
    Assert-True ($null -eq $leftover) "no DeskBuddy process remains after smoke run ($Label)"
}

function Assert-InstalledRegistration {
    param([bool]$ExpectDesktop, [bool]$ExpectStartupBeforeLaunch)
    Write-Log 'Checking installed files, resources, shortcuts and Installed Apps registration'
    foreach ($relative in @(
        'DeskBuddy.exe',
        '_internal\app\reports\templates\report.html.j2',
        '_internal\app\reports\templates\report.txt.j2',
        '_internal\assets\deskbuddy.ico',
        '_internal\assets\deskbuddy.png',
        '_internal\assets\tray.png',
        'docs\INSTALL.md',
        'docs\SECURITY.md',
        'docs\SIGNING.md',
        'README.md'
    )) {
        $full = Join-Path $installDir $relative
        Assert-True (Test-Path -LiteralPath $full) "installed file present: $relative"
    }
    $pe = [IO.File]::ReadAllBytes($installExe)
    $peText = [Text.Encoding]::ASCII.GetString($pe)
    Assert-True ($peText.Contains('level="asInvoker"')) 'installed EXE manifest requests asInvoker'
    Assert-True ($peText.Contains('PerMonitorV2')) 'installed EXE manifest has PerMonitorV2 DPI awareness'
    Assert-True ($peText.Contains('longPathAware')) 'installed EXE manifest is longPathAware'
    Assert-SignatureMatchesBuild -FilePath $installExe -Label 'installed DeskBuddy.exe'

    Assert-True (Test-Path -LiteralPath $startMenuLnk) "Start Menu shortcut exists: $startMenuLnk"
    $shortcut = Get-ShortcutInfo -ShortcutPath $startMenuLnk
    Assert-True ([IO.Path]::GetFullPath($shortcut.TargetPath).ToLowerInvariant() -eq [IO.Path]::GetFullPath($installExe).ToLowerInvariant()) 'Start Menu shortcut targets installed DeskBuddy.exe'
    Assert-True ([IO.Path]::GetFullPath($shortcut.WorkingDirectory).ToLowerInvariant() -eq [IO.Path]::GetFullPath($installDir).ToLowerInvariant()) 'Start Menu shortcut working directory is install folder'
    Assert-True ($shortcut.IconLocation -like "$installExe*") 'Start Menu shortcut uses DeskBuddy icon from installed EXE'
    Assert-True (Test-Path -LiteralPath $startMenuUninstallLnk) 'Start Menu Uninstall shortcut exists'
    Assert-True (-not (Test-Path -LiteralPath $startupFolderLnk)) 'no duplicate Startup-folder shortcut exists'

    if ($ExpectDesktop) {
        Assert-True (Test-Path -LiteralPath $desktopLnk) "desktop shortcut exists: $desktopLnk"
        $desk = Get-ShortcutInfo -ShortcutPath $desktopLnk
        Assert-True ([IO.Path]::GetFullPath($desk.TargetPath).ToLowerInvariant() -eq [IO.Path]::GetFullPath($installExe).ToLowerInvariant()) 'desktop shortcut targets installed DeskBuddy.exe'
        Assert-True ([IO.Path]::GetFullPath($desk.WorkingDirectory).ToLowerInvariant() -eq [IO.Path]::GetFullPath($installDir).ToLowerInvariant()) 'desktop shortcut working directory is install folder'
    }
    else {
        Assert-True (-not (Test-Path -LiteralPath $desktopLnk)) 'desktop shortcut absent because task was not selected'
    }

    $reg = Get-ItemProperty -LiteralPath $uninstallKey
    Assert-True ([string]$reg.DisplayName -eq 'DeskBuddy') "Installed Apps DisplayName is DeskBuddy ($($reg.DisplayName))"
    Assert-True ([string]$reg.DisplayVersion -eq $version) "Installed Apps DisplayVersion is $version ($($reg.DisplayVersion))"
    Assert-True ([string]$reg.Publisher -eq 'DeskBuddy') "Installed Apps Publisher is DeskBuddy ($($reg.Publisher))"
    Assert-True (([string]$reg.InstallLocation).TrimEnd('\').ToLowerInvariant() -eq [IO.Path]::GetFullPath($installDir).TrimEnd('\').ToLowerInvariant()) "Installed Apps InstallLocation is $installDir"
    Assert-True ([string]$reg.DisplayIcon -like "*DeskBuddy.exe*") 'Installed Apps DisplayIcon points to DeskBuddy.exe'
    Assert-True ([string]$reg.UninstallString -like "*unins000.exe*") 'Installed Apps UninstallString points to unins000.exe'
    Assert-True ([int64]$reg.EstimatedSize -gt 0) "Installed Apps EstimatedSize present ($($reg.EstimatedSize) KB)"
    Assert-True ([string]$reg.InstallDate -match '^\d{8}$') "Installed Apps InstallDate metadata present ($($reg.InstallDate))"
    Assert-True ([string]$reg.URLInfoAbout -like '*github.com*') 'Installed Apps URLInfoAbout metadata present'

    $runValue = $null
    if (Test-Path -LiteralPath $runKeyPath) {
        $runValue = (Get-ItemProperty -LiteralPath $runKeyPath -Name 'DeskBuddy' -ErrorAction SilentlyContinue).DeskBuddy
    }
    if ($ExpectStartupBeforeLaunch) {
        Assert-True ($runValue -eq ('"' + $installExe + '" --startup')) "startup Run value points to installed EXE ($runValue)"
    }
    else {
        Assert-True ($null -eq $runValue) "startup Run value absent before launch ($runValue)"
    }
}

try {
    Write-Log "Report: $ReportPath"
    Assert-True (Test-Path -LiteralPath $InstallerPath) "installer exists: $InstallerPath"
    Assert-SignatureMatchesBuild -FilePath $InstallerPath -Label 'DeskBuddy installer'
    $setupVi = (Get-Item -LiteralPath $InstallerPath).VersionInfo
    Assert-True (([string]$setupVi.ProductVersion).StartsWith($version)) "installer ProductVersion $($setupVi.ProductVersion) matches $version"
    Assert-True (([string]$setupVi.FileVersion).StartsWith($version)) "installer FileVersion $($setupVi.FileVersion) matches $version"
    Assert-True (([string]$setupVi.ProductName).Trim() -eq 'DeskBuddy') 'installer ProductName is DeskBuddy'

    Reset-TestEnvironment
    Assert-True (-not (Test-Path -LiteralPath $installDir)) 'clean start: no machine install folder'
    Assert-True (-not (Test-Path -LiteralPath $uninstallKey)) 'clean start: no machine Installed Apps key'
    Assert-True (-not (Test-Path -LiteralPath $dataDir)) 'clean start: no user data folder'

    $didLegacyUpgrade = $false
    if (-not [string]::IsNullOrWhiteSpace($LegacyInstallerPath)) {
        if (-not (Test-Path -LiteralPath $LegacyInstallerPath)) {
            throw "LegacyInstallerPath was supplied but does not exist: $LegacyInstallerPath"
        }
        $LegacyInstallerPath = (Resolve-Path -LiteralPath $LegacyInstallerPath).Path
        Write-Log "Upgrade-from-1.0.0 test using $LegacyInstallerPath"
        Invoke-Setup -SetupPath $LegacyInstallerPath -Tasks ''
        Wait-Until -TimeoutSeconds 90 -Description 'legacy per-user 1.0.0 installation' -Condition {
            (Test-Path -LiteralPath $legacyExe) -and (Test-Path -LiteralPath $legacyKey)
        }
        $legacyVi = (Get-Item -LiteralPath $legacyExe).VersionInfo
        Assert-True (([string]$legacyVi.ProductVersion).StartsWith('1.0.0')) "legacy installer placed v1.0.0 in per-user folder ($($legacyVi.ProductVersion))"
        Assert-True (Test-Path -LiteralPath $legacyStartMenuDir) 'legacy per-user Start Menu group exists before upgrade'

        $markerDir = Join-Path $dataDir 'reports'
        New-Item -ItemType Directory -Path $markerDir -Force | Out-Null
        $markerToken = 'legacy-upgrade-' + [Guid]::NewGuid().ToString('N')
        Set-Content -LiteralPath (Join-Path $markerDir 'upgrade-marker.txt') -Value $markerToken -Encoding ASCII
        $legacyConfigDir = Join-Path $dataDir 'data'
        New-Item -ItemType Directory -Path $legacyConfigDir -Force | Out-Null
        Set-Content -LiteralPath (Join-Path $legacyConfigDir 'preserve-marker.txt') -Value $markerToken -Encoding ASCII
        Write-Log "Created data preservation markers under $dataDir"

        Invoke-Setup -SetupPath $InstallerPath -Tasks 'desktopicon,autostart'
        Wait-ForInstalledApp -ExpectedVersion $version
        Wait-Until -TimeoutSeconds 30 -Description 'legacy per-user files/registration removal' -Condition {
            (-not (Test-Path -LiteralPath $legacyInstallDir)) -and
            (-not (Test-Path -LiteralPath $legacyKey)) -and
            (-not (Test-Path -LiteralPath $legacyStartMenuDir))
        }
        Assert-True (-not (Test-Path -LiteralPath $legacyUserDesktop)) 'legacy per-user desktop shortcut removed'
        Assert-True ((Get-Content -LiteralPath (Join-Path $dataDir 'reports\upgrade-marker.txt') -Raw).Trim() -eq $markerToken) 'upgrade preserved settings/report data marker in %LOCALAPPDATA%\DeskBuddy'
        Assert-True ((Get-Content -LiteralPath (Join-Path $dataDir 'data\preserve-marker.txt') -Raw).Trim() -eq $markerToken) 'upgrade preserved data-file marker in %LOCALAPPDATA%\DeskBuddy'
        $didLegacyUpgrade = $true
        Write-Log 'Upgrade from per-user v1.0.0 to per-machine v1.0.1 completed'
    }
    else {
        Invoke-Setup -SetupPath $InstallerPath -Tasks 'desktopicon,autostart'
        Wait-ForInstalledApp -ExpectedVersion $version
    }

    Assert-InstalledRegistration -ExpectDesktop $true -ExpectStartupBeforeLaunch $true

    # First smoke run uses the default data root and lets the app reconcile the installer-created startup entry.
    Invoke-SmokeRun -Label 'first launch, default data root'
    Assert-True (Test-Path -LiteralPath $configPath) 'config.json created under %LOCALAPPDATA%\DeskBuddy\data'
    $config = Get-Content -LiteralPath $configPath -Raw | ConvertFrom-Json
    Assert-True ($config.startup_enabled -eq $true) 'app reconciled installer-created startup entry into settings (startup_enabled=true)'
    Assert-True ($config.monitoring_enabled -eq $false) 'first launch keeps monitoring disabled (explicit opt-in)'
    if ($didLegacyUpgrade) {
        Assert-True ((Get-Content -LiteralPath (Join-Path $dataDir 'reports\upgrade-marker.txt') -Raw).Trim().Length -gt 0) 'first launch after upgrade still sees preserved report marker'
    }

    # Single-instance hand-off using two real packaged EXE processes.
    Write-Log 'Single-instance test: starting two packaged processes against the same data root'
    $logBefore = (Get-Content -LiteralPath $logPath -Raw)
    $startedPattern = "DeskBuddy $([regex]::Escape($version)) started"
    # Give the primary smoke instance 30 s so the second launch always reaches the
    # single-instance check while the first is still alive, even on a slow runner.
    $first = Start-Process -FilePath $installExe -WorkingDirectory $installDir -ArgumentList '--smoke-test','30','--minimized' -PassThru
    # Wait until the first instance has acquired its lock and logged startup before
    # launching the second, so the hand-off is not racy on a slow runner.
    Wait-Until -TimeoutSeconds 30 -Description 'first packaged instance to finish startup' -Condition {
        $current = Get-Content -LiteralPath $logPath -Raw
        ($current.Length -gt $logBefore.Length) -and
        ((($current.Substring($logBefore.Length)) -match $startedPattern))
    }
    $second = Start-Process -FilePath $installExe -WorkingDirectory $installDir -ArgumentList '--smoke-test','--minimized' -PassThru
    if (-not $second.WaitForExit(30000)) {
        try { $second.Kill() } catch { }
        try { $first.Kill() } catch { }
        throw 'second instance did not exit within 30 s'
    }
    $second.Refresh()
    if (-not $first.WaitForExit(45000)) {
        try { $first.Kill() } catch { }
        throw 'first instance did not exit within 45 s'
    }
    $first.Refresh()
    Assert-True ($second.ExitCode -eq 0) "second instance exited cleanly (exit $($second.ExitCode))"
    Assert-True ($first.ExitCode -eq 0) "first instance exited cleanly after smoke timer (exit $($first.ExitCode))"
    Start-Sleep -Milliseconds 400
    $logAfter = (Get-Content -LiteralPath $logPath -Raw)
    $segment = $logAfter.Substring($logBefore.Length)
    Assert-True ($segment -match 'activation request delivered=(True|False)') 'single-instance second launch logged hand-off to the running instance'
    $startedCount = ([regex]::Matches($segment, "DeskBuddy $([regex]::Escape($version)) started")).Count
    Assert-True ($startedCount -eq 1) "exactly one packaged instance started for the shared data root (started=$startedCount)"
    Assert-True ($null -eq (Get-Process -Name 'DeskBuddy' -ErrorAction SilentlyContinue)) 'no DeskBuddy processes remain after single-instance test'

    # Uninstall: remove binaries, shortcuts, registration and startup; preserve data.
    $uninstallMarker = Join-Path $dataDir 'reports\uninstall-preserve.txt'
    $uninstallToken = 'preserve-after-uninstall-' + [Guid]::NewGuid().ToString('N')
    Set-Content -LiteralPath $uninstallMarker -Value $uninstallToken -Encoding ASCII
    Write-Log 'Running uninstaller silently'
    $unins = Start-Process -FilePath $uninstaller -ArgumentList '/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART' -PassThru
    try { [void]$unins.WaitForExit(30000) } catch { }
    Wait-ForUninstall -TimeoutSeconds 120
    Assert-True (-not (Test-Path -LiteralPath $startMenuLnk)) 'Start Menu shortcut removed by uninstall'
    Assert-True (-not (Test-Path -LiteralPath $desktopLnk)) 'desktop shortcut removed by uninstall'
    Assert-True (-not (Test-Path -LiteralPath $uninstallKey)) 'Installed Apps entry removed by uninstall'
    Assert-True (Test-Path -LiteralPath $dataDir) 'uninstall preserved %LOCALAPPDATA%\DeskBuddy (data folder exists)'
    Assert-True ((Get-Content -LiteralPath $uninstallMarker -Raw).Trim() -eq $uninstallToken) 'uninstall preserved reports marker file'
    Assert-True (Test-Path -LiteralPath $logPath) 'uninstall preserved logs'
    Assert-True (Test-Path -LiteralPath $dbPath) 'uninstall preserved SQLite database'
    Assert-True ($null -eq (Get-Process -Name 'DeskBuddy' -ErrorAction SilentlyContinue)) 'no DeskBuddy process remains after uninstall'

    # Reinstall without desktop/startup tasks: Start Menu and Installed Apps must work, data stays.
    Write-Log 'Reinstall without optional tasks and verify data reuse'
    Invoke-Setup -SetupPath $InstallerPath -Tasks ''
    Wait-ForInstalledApp -ExpectedVersion $version
    Assert-InstalledRegistration -ExpectDesktop $false -ExpectStartupBeforeLaunch $false
    Invoke-SmokeRun -Label 'reinstall, preserved data root'
    Assert-True ((Get-Content -LiteralPath $uninstallMarker -Raw).Trim() -eq $uninstallToken) 'reinstalled app reused preserved data folder'
    if ($didLegacyUpgrade) {
        Assert-True ((Get-Content -LiteralPath (Join-Path $dataDir 'reports\upgrade-marker.txt') -Raw).Trim().Length -gt 0) 'original upgrade marker still present after reinstall'
    }
    # Preserved settings had startup_enabled=true, so the reinstall run may legitimately re-register startup.
    $runAfterReinstall = $null
    if (Test-Path -LiteralPath $runKeyPath) {
        $runAfterReinstall = (Get-ItemProperty -LiteralPath $runKeyPath -Name 'DeskBuddy' -ErrorAction SilentlyContinue).DeskBuddy
    }
    Assert-True (($runAfterReinstall -eq ('"' + $installExe + '" --startup')) -or ($null -eq $runAfterReinstall)) "preserved startup preference handled consistently after reinstall ($runAfterReinstall)"
    Write-Log 'Running final uninstall after reinstall'
    Start-Process -FilePath $uninstaller -ArgumentList '/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART' | Out-Null
    Wait-ForUninstall -TimeoutSeconds 120
    Assert-True (Test-Path -LiteralPath $dataDir) 'final uninstall still preserved %LOCALAPPDATA%\DeskBuddy'
    Assert-True ((Get-Content -LiteralPath $uninstallMarker -Raw).Trim() -eq $uninstallToken) 'final uninstall preserved data marker'

    Write-Log 'ALL INSTALLED LIFECYCLE CHECKS PASSED'
    if ($didLegacyUpgrade) { Write-Log 'Included upgrade path: per-user v1.0.0 -> per-machine v1.0.1' }
    exit 0
}
catch {
    Write-Log ("FAILED: " + $_.Exception.Message)
    Write-Log ("At: " + $_.InvocationInfo.PositionMessage)
    exit 1
}
