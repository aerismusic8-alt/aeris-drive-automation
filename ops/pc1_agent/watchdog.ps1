# Watchdog: nobody is at PC1 any more, so anything that dies has to bring itself
# back. Runs every five minutes from a scheduled task and does the minimum:
# restart the worker loop if its python is gone, restart the keep-awake helper if
# that is gone too, and leave one line in watchdog.log as evidence.

$root = 'C:\AX-Runtime\pc1-agent'
$log = Join-Path $root 'watchdog.log'
$worker = 'worker.py'
$ps = @{}

function Alive([string]$pattern) {
    return @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -like $pattern })
}

function Launch([string]$file) {
    Start-Process -FilePath 'powershell.exe' `
        -ArgumentList '-NoProfile', '-WindowStyle', 'Hidden', '-ExecutionPolicy', 'Bypass',
        '-File', "`"$file`"" -WindowStyle Hidden | Out-Null
}

$workers = Alive "*$worker*"
if ($workers.Count -eq 0) {
    Launch (Join-Path $root 'run-worker.ps1')
    $ps.worker = 'restarted'
} else {
    $ps.worker = "alive:$($workers.Count)"
}

$awake = Alive '*keepawake.ps1*'
if ($awake.Count -eq 0) {
    Launch (Join-Path $root 'keepawake.ps1')
    $ps.awake = 'restarted'
} else {
    $ps.awake = 'alive'
}

$line = "{0} worker={1} awake={2}" -f (Get-Date -Format 's'), $ps.worker, $ps.awake
Add-Content -Path $log -Value $line
# Keep the log small: it is read over the channel, and years of lines are noise.
if ((Get-Item $log -ErrorAction SilentlyContinue).Length -gt 200000) {
    Get-Content $log -Tail 500 | Set-Content $log
}
