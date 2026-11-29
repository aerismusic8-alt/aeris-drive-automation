# The worker loop, exactly one per machine.
#
# It used to be spawned by the installer, by the logon task and by the watchdog,
# and each copy started its own python worker -- three processes racing for the
# same job. The exclusive lock on worker.lock makes the second copy exit instead.

$root = 'C:\AX-Runtime\pc1-agent'
try {
    $lock = [IO.File]::Open("$root\worker.lock", [IO.FileMode]::OpenOrCreate,
        [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
} catch {
    exit 0
}

$py = 'C:\Python314\python.exe'
if (-not (Test-Path $py)) {
    $py = (Get-Command python.exe -ErrorAction SilentlyContinue).Source
}
if (-not $py) { exit 3 }

$env:PYTHONUNBUFFERED = '1'
while ($true) {
    & $py "$root\worker.py" --config "$root\config.json" *>> "$root\worker.log"
    Start-Sleep -Seconds 20
}
