[CmdletBinding()]
param([Parameter(Mandatory)][string]$InstallerPath)

$ErrorActionPreference = 'Stop'
$smaraRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$smaraVersion = (Get-Content -LiteralPath (Join-Path $smaraRoot 'release\VERSION') -Raw).Trim()
$smaraInstaller = (Resolve-Path -LiteralPath $InstallerPath).Path
$smaraBundleRoot = Join-Path $smaraRoot 'apps\desktop\src-tauri\target\release\bundle\nsis'
if (-not $smaraInstaller.StartsWith($smaraBundleRoot + '\', [StringComparison]::OrdinalIgnoreCase) -or
    [IO.Path]::GetFileName($smaraInstaller) -ne "Smara_${smaraVersion}_x64-setup.exe") {
    throw 'Select the exact locally built installer for release/VERSION.'
}
$smaraCliSource = Join-Path $smaraRoot 'build\native-cli-candidate'
$smaraDesktopSource = Join-Path $smaraRoot 'apps\desktop\src-tauri\target\release\smara-desktop.exe'
. (Join-Path $PSScriptRoot 'smara-install-validation.ps1')
$smaraDesktopExpectedHash = Get-SmaraNsisPayloadHash -Path $smaraDesktopSource
if ((Get-Item -LiteralPath $smaraDesktopSource).VersionInfo.FileVersion -ne $smaraVersion) {
    throw 'Desktop binary version does not match release/VERSION.'
}
$smaraPayloadFiles = @('smara-native.exe', 'codex-command-runner.exe', 'codex-windows-sandbox-setup.exe', 'LICENSE', 'NOTICE', 'UPSTREAM.json')
foreach ($smaraPayloadFile in $smaraPayloadFiles) {
    $smaraExpected = (Get-FileHash -LiteralPath (Join-Path $smaraRoot "native\dist\$smaraPayloadFile")).Hash
    foreach ($smaraPayloadRoot in @((Join-Path $smaraCliSource 'native'), (Join-Path $smaraRoot 'apps\desktop\src-tauri\resources\native'))) {
        if ((Get-FileHash -LiteralPath (Join-Path $smaraPayloadRoot $smaraPayloadFile)).Hash -ne $smaraExpected) {
            throw "Stale or missing package payload: $smaraPayloadFile"
        }
    }
}
# An install made before the rename (0.2.43 and older) keeps its folder, named 'Smara Desktop'; a new install is in 'Smara'.
$smaraDesktopTarget = Join-Path $env:LOCALAPPDATA 'Smara'
if (Test-Path -LiteralPath (Join-Path $env:LOCALAPPDATA 'Smara Desktop\smara-desktop.exe')) { $smaraDesktopTarget = Join-Path $env:LOCALAPPDATA 'Smara Desktop' }
$smaraCliTarget = Join-Path $env:LOCALAPPDATA "Programs\Smara CLI\$smaraVersion"
if (Get-Process -Name 'smara' -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq (Join-Path $smaraCliTarget 'smara.exe') }) {
    throw 'Close the installed CLI before upgrading; active work is not terminated.'
}
if (Get-Process -Name 'smara-desktop' -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq (Join-Path $smaraDesktopTarget 'smara-desktop.exe') }) {
    throw 'Close the installed Desktop before upgrading; active work is not terminated.'
}
# Preserve even old versions that accidentally stored user skills in INSTDIR.
# The NSIS uninstall step must not be the only copy of those files.
$smaraBackup = Join-Path $env:LOCALAPPDATA ('Smara-backups\desktop-pre-' + $smaraVersion + '-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
if (Test-Path -LiteralPath $smaraDesktopTarget) {
    if ((Get-Item -LiteralPath $smaraDesktopTarget).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw 'Review Desktop install-directory links before backup or replacement.'
    }
    if (Get-ChildItem -LiteralPath $smaraDesktopTarget -Recurse -Force | Where-Object { $_.Attributes -band [IO.FileAttributes]::ReparsePoint }) {
        throw 'Review install-directory links before backup; do not copy outside data.'
    }
    New-Item -ItemType Directory -Path (Split-Path $smaraBackup) -Force | Out-Null
    Copy-Item -LiteralPath $smaraDesktopTarget -Destination $smaraBackup -Recurse -Force
}
$smaraCliBackup = Join-Path $env:LOCALAPPDATA ('Smara-backups\cli-pre-' + $smaraVersion + '-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
if (Test-Path -LiteralPath $smaraCliTarget) {
    if ((Get-Item -LiteralPath $smaraCliTarget).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw 'Review CLI install-directory links before backup.'
    }
    if (Get-ChildItem -LiteralPath $smaraCliTarget -Recurse -Force | Where-Object { $_.Attributes -band [IO.FileAttributes]::ReparsePoint }) {
        throw 'Review CLI directory links before backup; do not copy outside data.'
    }
    New-Item -ItemType Directory -Path (Split-Path $smaraCliBackup) -Force | Out-Null
    Copy-Item -LiteralPath $smaraCliTarget -Destination $smaraCliBackup -Recurse -Force
}
$smaraStateHashes = @{}
foreach ($smaraStateFile in @('desktop.json', 'desktop-ui.json', 'credentials.json', 'native-settings.json')) {
    $smaraStatePath = Join-Path $env:APPDATA "Smara\$smaraStateFile"
    if (Test-Path -LiteralPath $smaraStatePath) {
        $smaraStateHashes[$smaraStatePath] = (Get-FileHash -LiteralPath $smaraStatePath).Hash
    }
}
$smaraInstallProcess = Start-Process -FilePath $smaraInstaller -ArgumentList @('/S', "/D=$smaraDesktopTarget") -WindowStyle Hidden -PassThru
if (-not $smaraInstallProcess.WaitForExit(60000)) {
    throw 'Installer outcome is unknown after 60 seconds; inspect it before retrying.'
}
if ($smaraInstallProcess.ExitCode -ne 0) { throw "Installer failed: $($smaraInstallProcess.ExitCode)" }
if ((Get-FileHash -LiteralPath (Join-Path $smaraDesktopTarget 'smara-desktop.exe')).Hash -ne $smaraDesktopExpectedHash) {
    throw 'Installed Desktop does not match the tested release binary.'
}
foreach ($smaraPayloadFile in $smaraPayloadFiles) {
    if ((Get-FileHash -LiteralPath (Join-Path $smaraDesktopTarget "resources\native\$smaraPayloadFile")).Hash -ne
        (Get-FileHash -LiteralPath (Join-Path $smaraRoot "native\dist\$smaraPayloadFile")).Hash) {
        throw "Installed Desktop payload mismatch: $smaraPayloadFile"
    }
}
if ((Get-FileHash -LiteralPath (Join-Path $smaraDesktopTarget 'resources\smara-desktop.exe')).Hash -ne
    (Get-FileHash -LiteralPath (Join-Path $smaraRoot 'apps\desktop\src-tauri\resources\smara-desktop.exe')).Hash) {
    throw 'Installed executor does not match the tested frozen executor.'
}
$smaraOldSkills = Join-Path $smaraBackup '.smara'
if (Test-Path -LiteralPath $smaraOldSkills) {
    $smaraRestoredSkills = Join-Path $smaraDesktopTarget '.smara'
    New-Item -ItemType Directory -Path $smaraRestoredSkills -Force | Out-Null
    Get-ChildItem -LiteralPath $smaraOldSkills -Force | ForEach-Object {
        Copy-Item -LiteralPath $_.FullName -Destination $smaraRestoredSkills -Recurse -Force
    }
    Get-ChildItem -LiteralPath $smaraOldSkills -Recurse -File -Force | ForEach-Object {
        $smaraRelativeSkill = $_.FullName.Substring($smaraOldSkills.Length + 1)
        if ((Get-FileHash -LiteralPath $_.FullName).Hash -ne (Get-FileHash -LiteralPath (Join-Path $smaraRestoredSkills $smaraRelativeSkill)).Hash) {
            throw 'An existing install-directory skill was not restored intact.'
        }
    }
}
foreach ($smaraStatePath in $smaraStateHashes.Keys) {
    if ((Get-FileHash -LiteralPath $smaraStatePath).Hash -ne $smaraStateHashes[$smaraStatePath]) {
        throw 'Existing state changed during installation; review before launching.'
    }
}
New-Item -ItemType Directory -Path (Join-Path $smaraCliTarget 'native') -Force | Out-Null
Copy-Item -LiteralPath (Join-Path $smaraCliSource 'smara.exe') -Destination $smaraCliTarget -Force
foreach ($smaraPayloadFile in $smaraPayloadFiles) {
    Copy-Item -LiteralPath (Join-Path $smaraCliSource "native\$smaraPayloadFile") -Destination (Join-Path $smaraCliTarget 'native') -Force
}
$smaraUserPath = [Environment]::GetEnvironmentVariable('Path', 'User')
$smaraOtherPathEntries = @($smaraUserPath -split ';' | Where-Object {
    $_ -and -not $_.TrimEnd('\').Equals($smaraCliTarget.TrimEnd('\'), [StringComparison]::OrdinalIgnoreCase)
})
# A pre-existing entry can sit behind an older CLI. Put this tested candidate
# first without removing unrelated entries or old recoverable installations.
[Environment]::SetEnvironmentVariable('Path', (@($smaraCliTarget) + $smaraOtherPathEntries) -join ';', 'User')
# NSIS writes the redirected Desktop shortcut, but an older source launcher
# may remain on the unredirected Desktop. Preserve and migrate only an existing
# Smara shortcut known to point at this app or its old cmd launcher.
$smaraShortcutPaths = @(
    (Join-Path ([Environment]::GetFolderPath('Desktop')) 'Smara.lnk'),
    (Join-Path $env:USERPROFILE 'Desktop\Smara.lnk'),
    (Join-Path ([Environment]::GetFolderPath('Desktop')) 'Smara Desktop.lnk'),
    (Join-Path $env:USERPROFILE 'Desktop\Smara Desktop.lnk')
) | Select-Object -Unique
$smaraShortcutShell = New-Object -ComObject WScript.Shell
foreach ($smaraShortcutPath in $smaraShortcutPaths) {
    if (-not (Test-Path -LiteralPath $smaraShortcutPath -PathType Leaf)) { continue }
    $smaraShortcut = $smaraShortcutShell.CreateShortcut($smaraShortcutPath)
    $smaraInstalledExe = Join-Path $smaraDesktopTarget 'smara-desktop.exe'
    $smaraOldCmd = Join-Path $env:SystemRoot 'System32\cmd.exe'
    if ($smaraShortcut.TargetPath -eq $smaraInstalledExe -and -not $smaraShortcut.Arguments) { continue }
    if ($smaraShortcut.TargetPath -ne $smaraInstalledExe -and
        -not ($smaraShortcut.TargetPath -eq $smaraOldCmd -and $smaraShortcut.Arguments -match '(?i)smara')) {
        Write-Warning 'A customized Smara shortcut was left unchanged; review it separately.'
        continue
    }
    New-Item -ItemType Directory -Path $smaraBackup -Force | Out-Null
    Copy-Item -LiteralPath $smaraShortcutPath -Destination (Join-Path $smaraBackup ('shortcut-' + [Guid]::NewGuid().ToString('N') + '.lnk'))
    $smaraShortcut.TargetPath = $smaraInstalledExe
    $smaraShortcut.Arguments = ''
    $smaraShortcut.WorkingDirectory = $smaraDesktopTarget
    $smaraShortcut.IconLocation = $smaraInstalledExe + ',0'
    $smaraShortcut.Save()
    Write-Host 'Migrated an existing Smara shortcut to the verified installed app.'
}
Write-Host "Installed Desktop $smaraVersion at $smaraDesktopTarget"
Write-Host "Installed CLI at $smaraCliTarget. Open a new terminal for its updated PATH."
Write-Host "Previous Desktop, including its install-directory skills, is preserved at $smaraBackup"
if (Test-Path -LiteralPath $smaraCliBackup) { Write-Host "Previous same-version CLI is preserved at $smaraCliBackup" }
Write-Host 'Existing Desktop preferences and protected credentials are unchanged.'
