# Run by Smara Desktop's setup and uninstaller (see nsis-hooks.nsh). The folder and task name arrive in the
# environment, so a path is never pasted into code. Only a task and processes that run from this install folder are
# touched. Exit code 3 means a helper or worker could not be stopped; setup then ends before it changes any file.
param([ValidateSet('Stop', 'Resume')][string]$Mode)

$dir = $env:SMARA_INSTDIR            # the install folder, ending in a backslash
$taskName = $env:SMARA_TASK
if (-not $dir -or -not $taskName) { exit 0 }

function Get-SmaraTask {
    $task = Get-ScheduledTask -TaskName $taskName -TaskPath '\' -ErrorAction SilentlyContinue
    if ($task -and ([string]$task.Actions[0].Execute).Trim([char]34).StartsWith($dir, [StringComparison]::OrdinalIgnoreCase)) { $task }
}

function Suspend-SmaraTask {
    $task = Get-SmaraTask
    if ($task) {
        $task | Disable-ScheduledTask -ErrorAction SilentlyContinue | Out-Null
        $task | Stop-ScheduledTask -ErrorAction SilentlyContinue
    }
}

# The helper (--browser-bridge), the background worker (--native-goals) and everything they started.
function Get-SmaraHelperIds {
    $all = @(Get-CimInstance Win32_Process)
    $ids = @($all | Where-Object {
        ($_.CommandLine -like '*--browser-bridge*' -or $_.CommandLine -like '*--native-goals*') -and
        $_.ExecutablePath -and $_.ExecutablePath.StartsWith($dir, [StringComparison]::OrdinalIgnoreCase)
    } | ForEach-Object { $_.ProcessId })
    for ($i = 0; $i -lt $ids.Count; $i++) {
        $ids += @($all | Where-Object { $_.ParentProcessId -eq $ids[$i] -and $ids -notcontains $_.ProcessId } | ForEach-Object { $_.ProcessId })
    }
    $ids
}

if ($Mode -eq 'Resume') {
    $task = Get-SmaraTask
    if ($task) { $task | Enable-ScheduledTask | Out-Null }
    exit 0
}

# Pause the task first, so it cannot start the helper again while files are being replaced.
Suspend-SmaraTask
for ($pass = 0; $pass -lt 10; $pass++) {
    $running = @(Get-SmaraHelperIds)
    if ($running.Count -eq 0) { break }
    $running | ForEach-Object { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Milliseconds 500
}
Suspend-SmaraTask                    # a helper that was just starting turns the task back on, so pause it once more
if (@(Get-SmaraHelperIds).Count) { exit 3 }
exit 0
