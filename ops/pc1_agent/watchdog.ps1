# Watchdog: nobody is at PC1 any more, so anything that dies has to bring itself
# back. Runs every five minutes from a scheduled task and does the minimum:
# restart the worker loop if it is gone, restart the keep-awake helper if that is
# gone too, and leave one line in watchdog.log as evidence.
#
# Liveness is read from the exclusive locks the two helpers hold, not from
# Win32_Process: the task runs in its own session, where another session's
# CommandLine reads back empty, so a process scan reported "dead" every cycle.

$root = 'C:\AX-Runtime\pc1-agent'
$log = Join-Path $root 'watchdog.log'

function Held([string]$path) {
    try {
        $fh = [IO.File]::Open($path, [IO.FileMode]::OpenOrCreate,
            [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
        $fh.Close()
        return $false
    } catch {
        return $true
    }
}

function Launch([string]$file) {
    Start-Process -FilePath 'powershell.exe' `
        -ArgumentList '-NoProfile', '-WindowStyle', 'Hidden', '-ExecutionPolicy', 'Bypass',
        '-File', "$file" -WindowStyle Hidden | Out-Null
}

$state = @{}

if (Held "$root\worker.lock") {
    $state.worker = 'alive'
} else {
    Launch "$root\run-worker.ps1"
    $state.worker = 'restarted'
}

if (Held "$root\keepawake.lock") {
    $state.awake = 'alive'
} else {
    Launch "$root\keepawake.ps1"
    $state.awake = 'restarted'
}

Add-Content -Path $log -Value ("{0} worker={1} awake={2}" -f (Get-Date -Format 's'), $state.worker, $state.awake)
# Keep the log small: it is read over the channel, and years of lines are noise.
if ((Get-Item $log -ErrorAction SilentlyContinue).Length -gt 200000) {
    Get-Content $log -Tail 500 | Set-Content $log
}
