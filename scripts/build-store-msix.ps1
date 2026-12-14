<#
.SYNOPSIS
  Packs an installed (or freshly built) Smara folder into an unsigned .msix for the Microsoft Store.

.DESCRIPTION
  The Store signs the package itself when it is published, so no code-signing certificate is needed. Windows will NOT install this
  unsigned file on a PC; to try it locally, sign a copy with a throw-away test certificate (see docs/DESKTOP_STORE_LISTING.md).
  Nothing is uploaded and no account is touched. The identity values come from the owner's Partner Center account
  (Product identity page) and are passed in; there are no defaults on purpose.

.EXAMPLE
  .\scripts\build-store-msix.ps1 -IdentityName "<Package/Identity/Name>" -Publisher "CN=<Package/Identity/Publisher>" `
      -PublisherDisplayName "<Publisher display name>" -Version 0.2.37 -SourceDir "$env:LOCALAPPDATA\Smara Desktop"   # the folder of an install made before 0.2.44; a newer install is in ...\Smara
#>
param(
  [Parameter(Mandatory)] [string] $IdentityName,
  [Parameter(Mandatory)] [string] $Publisher,
  [Parameter(Mandatory)] [string] $PublisherDisplayName,
  [Parameter(Mandatory)] [string] $Version,
  [Parameter(Mandatory)] [string] $SourceDir,
  [string] $Output = ""
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
if ($Version -notmatch '^\d+\.\d+\.\d+$') { throw "Version must look like 0.2.37" }
if (-not (Test-Path (Join-Path $SourceDir "smara-desktop.exe"))) { throw "SourceDir must hold smara-desktop.exe and its resources folder" }
$kit = Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\bin" -Directory | Where-Object Name -match '^10\.' | Sort-Object Name -Descending |
  ForEach-Object { Join-Path $_.FullName "x64\makeappx.exe" } | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $kit) { throw "makeappx.exe not found: install the Windows SDK (Windows 10/11 SDK, 'MSIX Packaging Tools' component)" }

$stage = Join-Path ([IO.Path]::GetTempPath()) ("smara-msix-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
New-Item -ItemType Directory $stage, "$stage\Assets" | Out-Null
try {
  # The program files only: not the uninstaller (the Store removes the app) and nothing from the owner's data folders.
  Get-ChildItem $SourceDir -Force | Where-Object { $_.Name -notin @("uninstall.exe") } | Copy-Item -Destination $stage -Recurse -Force
  # python-docx ships an unzipped copy of its template whose file is literally named [Content_Types].xml. MSIX reserves that name
  # and makeappx refuses the whole package (0x8007007b). Only default.docx (the zipped copy) is used at run time, so drop the folder.
  Get-ChildItem $stage -Recurse -Force -Directory -Filter "default-docx-template" | Remove-Item -Recurse -Force
  $reserved = Get-ChildItem $stage -Recurse -Force -File | Where-Object { $_.Name -eq "[Content_Types].xml" }
  if ($reserved) { throw "Reserved file name [Content_Types].xml inside the package: " + $reserved[0].FullName }

  Add-Type -AssemblyName System.Drawing
  $icon = [Drawing.Image]::FromFile((Join-Path $root "apps\desktop\src-tauri\icons\icon.png"))
  function Save-Logo([string] $name, [int] $w, [int] $h) {
    $bmp = New-Object Drawing.Bitmap $w, $h
    $g = [Drawing.Graphics]::FromImage($bmp); $g.InterpolationMode = "HighQualityBicubic"; $g.Clear([Drawing.Color]::Transparent)
    $side = [Math]::Min($w, $h); $g.DrawImage($icon, [int](($w - $side) / 2), [int](($h - $side) / 2), $side, $side); $g.Dispose()
    $bmp.Save("$stage\Assets\$name", [Drawing.Imaging.ImageFormat]::Png); $bmp.Dispose()
  }
  Save-Logo "StoreLogo.png" 50 50; Save-Logo "Square44x44Logo.png" 44 44; Save-Logo "Square150x150Logo.png" 150 150; Save-Logo "Wide310x150Logo.png" 310 150
  $icon.Dispose()

  $manifest = Get-Content (Join-Path $root "apps\desktop\store\AppxManifest.xml.template") -Raw
  $manifest = $manifest.Replace("@IDENTITY_NAME@", $IdentityName).Replace("@PUBLISHER@", $Publisher).Replace("@PUBLISHER_DISPLAY_NAME@", $PublisherDisplayName).Replace("@VERSION@", "$Version.0")
  [IO.File]::WriteAllText("$stage\AppxManifest.xml", $manifest, (New-Object Text.UTF8Encoding $false))

  if (-not $Output) { $Output = Join-Path $root "build\Smara-Desktop-$Version-store.msix" }
  New-Item -ItemType Directory (Split-Path $Output) -Force | Out-Null
  & $kit pack /o /d $stage /p $Output
  if ($LASTEXITCODE -ne 0) { throw "makeappx failed" }
  Write-Host "Wrote $Output (unsigned: the Store signs it on publish)"
} finally { Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue }
