param([string]$Engine = "$PSScriptRoot\..\native\dist\smara-native.exe", [string]$Dir = "$PSScriptRoot\..\build\disc-check")
# Does the engine still run commands while a disc drive is present? Uses a tiny image of our own, always unmounted at the end.
New-Item -ItemType Directory -Force "$Dir\src", "$Dir\home", "$Dir\work" | Out-Null
Set-Content "$Dir\src\setup.txt" 'hello'
$iso = "$Dir\tiny.iso"
if (-not (Test-Path $iso)) {
  $fs = New-Object -ComObject IMAPI2FS.MsftFileSystemImage
  $fs.FileSystemsToCreate = 3; $fs.VolumeName = 'TINY'; $fs.Root.AddTree("$Dir\src", $false)
  $s = $fs.CreateResultImage().ImageStream
  Add-Type -TypeDefinition @'
using System; using System.IO; using System.Runtime.InteropServices.ComTypes;
public static class IsoOut { public static void Save(object o, string p) { var s=(IStream)o; var b=new byte[65536]; var n=System.Runtime.InteropServices.Marshal.AllocHGlobal(4);
 using (var f=File.Create(p)) { while (true) { s.Read(b,b.Length,n); int r=System.Runtime.InteropServices.Marshal.ReadInt32(n); if (r==0) break; f.Write(b,0,r); } } } }
'@
  [IsoOut]::Save($s, $iso)
}
$env:CODEX_HOME = "$Dir\home"
function Test-Engine($label) {
  $t = [Diagnostics.Stopwatch]::StartNew()
  $out = & $Engine -c 'windows.sandbox="mxc"' -c 'features.prefer_mxc=false' -c 'permissions.t.extends=":workspace"' -c "permissions.t.filesystem={'$($Dir -replace '\\','/')/src'='deny'}" sandbox --permission-profile t -C "$Dir\work" -- powershell.exe -NoProfile -Command 'Write-Output RAN' | Out-String
  $ran = $out -match 'RAN'; if (-not $ran) { $script:failed = $true }
  "{0}: exit {1}, {2:n1}s, ran={3}" -f $label, $LASTEXITCODE, $t.Elapsed.TotalSeconds, $ran
}
$ErrorActionPreference = 'Continue'
Test-Engine 'no disc'
$m = Mount-DiskImage -ImagePath $iso -PassThru
try { Start-Sleep 2; "disc drive: $((Get-Volume -DiskImage $m).DriveLetter):"; Test-Engine 'disc in drive' } finally { Dismount-DiskImage -ImagePath $iso | Out-Null; 'unmounted' }
if ($script:failed) { 'FAILED: a command did not run'; exit 1 }
'PASSED'; exit 0
