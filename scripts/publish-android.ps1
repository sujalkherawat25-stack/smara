<#
Publish a built Smara for Android to Smara's server: the download page (/smara/android) and the app's update notice offer it.

  powershell -File scripts\publish-android.ps1 -Notes "What changed, one line"

Needs: a release build signed with Smara's release key, never Android's public debug key (anyone has that one and could
make an "update" that installs over the app), (apps\mobile: gradlew :app:assembleRelease, with the key's properties
file in ~/smara-secrets/android) and SSH access to the server. A build signed with any other key, or a debuggable one, is
refused: phones that installed this key's app could not update to it. Uploads the APK first and latest.json last, so nobody
is offered a file that is still uploading.
#>
param(
    [Parameter(Mandatory = $true)][string]$Notes,
    [string]$Server = 'ubuntu@140.245.251.13',
    [string]$Key = (Join-Path $HOME 'Downloads\ssh-key-2026-05-29.key'),
    [string]$Sdk = (Join-Path $HOME 'android-tools\sdk')
)
$ErrorActionPreference = 'Stop'
# The release key's certificate (public). Every published APK must carry it.
$ReleaseCert = '1a30a72df5aa8c0ef61551e6894f2c34c257a3f7eb174e5fb9a0e3b7d85f34d6'
$root = Split-Path $PSScriptRoot -Parent
$apk = Join-Path $root 'apps\mobile\app\build\outputs\apk\release\app-release.apk'
if (-not (Test-Path $apk)) { throw 'Build the release first: apps\mobile, gradlew :app:assembleRelease' }
$tools = Get-ChildItem (Join-Path $Sdk 'build-tools') -Directory | Sort-Object { [version]$_.Name } | Select-Object -Last 1
if (-not $env:JAVA_HOME) { $env:JAVA_HOME = Join-Path $HOME 'android-tools\jdk' }

$certs = & (Join-Path $tools.FullName 'apksigner.bat') verify --print-certs $apk
if ($LASTEXITCODE -ne 0) { throw 'The APK signature does not verify: nothing was published.' }
if (-not ($certs -match "certificate SHA-256 digest: $ReleaseCert")) { throw 'The APK is not signed with the release key: nothing was published.' }
$manifestXml = & (Join-Path $tools.FullName 'aapt2.exe') dump xmltree $apk --file AndroidManifest.xml
if ($manifestXml -match 'debuggable\(0x0101000f\)=true') { throw 'The APK is a debuggable build: nothing was published.' }
$badging = & (Join-Path $tools.FullName 'aapt2.exe') dump badging $apk
$package = ($badging | Select-String "^package: name='com\.syntarus\.smara' versionCode='(\d+)' versionName='(\d+\.\d+\.\d+)'").Matches
if (-not $package) { throw 'Could not read the version from the APK.' }
$code = [int]$package[0].Groups[1].Value
$version = $package[0].Groups[2].Value
$live = try { Invoke-RestMethod 'https://ai.syntarus.com/smara/android/latest' } catch { $null }
if ($live -and $live.code -ge $code) { throw "The server already offers $($live.version) (code $($live.code)). Raise versionCode first." }

$name = "Smara-$version.apk"
$sha = (Get-FileHash $apk -Algorithm SHA256).Hash.ToLower()
$manifest = [ordered]@{ version = $version; code = $code; file = $name; sha256 = $sha; notes = $Notes;
                        pub_date = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ') }
$stage = Join-Path ([IO.Path]::GetTempPath()) "smara-android-$version"
New-Item -ItemType Directory -Force $stage | Out-Null
Copy-Item $apk (Join-Path $stage $name) -Force
[IO.File]::WriteAllText((Join-Path $stage 'latest.json'), ($manifest | ConvertTo-Json), [Text.UTF8Encoding]::new($false))

$remote = "android-release-$version"            # in the SSH user's home folder
ssh -i $Key $Server "mkdir -p $remote"
scp -i $Key (Join-Path $stage $name) (Join-Path $stage 'latest.json') "${Server}:$remote/"
ssh -i $Key $Server ("docker exec smara_app mkdir -p /app/data/desktop-releases/android && " +
    "docker cp $remote/$name smara_app:/app/data/desktop-releases/android/ && " +
    "docker cp $remote/latest.json smara_app:/app/data/desktop-releases/android/latest.json && rm -rf $remote")
if ($LASTEXITCODE -ne 0) { throw 'Copying into the server failed.' }
Remove-Item $stage -Recurse -Force
$check = Invoke-RestMethod 'https://ai.syntarus.com/smara/android/latest'
if ($check.sha256 -ne $sha) { throw "The server offers something else: $($check.version) $($check.sha256)" }
Write-Host "Published Smara for Android $version (code $code). Page: https://ai.syntarus.com/smara/android  SHA-256 $sha"
