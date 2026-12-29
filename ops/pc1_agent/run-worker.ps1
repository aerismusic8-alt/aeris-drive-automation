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

# Install the watchdog task on every start. The installer never created it, so
# when the worker died nothing brought it back: on 2026-11-30 the machine was on
# and the channel was dead for 18 hours, with no way to tell from outside.
schtasks.exe /Create /TN AX-PC1-Watchdog /TR "powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$root\watchdog.ps1`"" /SC MINUTE /MO 5 /RL HIGHEST /F | Out-Null

# The worker on disk is a download, not a checkout, so a fix in the repo could
# never reach this machine. Pull it at every start, but only if it parses.
try {
    # Through the API, not raw.githubusercontent: raw caches for about five
    # minutes, so a worker restarted right after a push ran the code it had
    # before the push (measured 2026-12-29).
    $new = "$root\worker.py.new"
    # Authenticated: the unauthenticated contents call allows 60 requests an
    # hour per IP, which a polling machine exhausts (2026-12-29).
    $hdr = @{ Accept = 'application/vnd.github.raw' }
    try { $hdr['Authorization'] = 'Bearer ' + (Get-Content "$root\config.json" -Raw | ConvertFrom-Json).token } catch { }
    Invoke-WebRequest -UseBasicParsing -TimeoutSec 30 -OutFile $new -Headers $hdr `
        -Uri 'https://api.github.com/repos/aerismusic8-alt/aeris-drive-automation/contents/ops/pc1_agent/worker.py?ref=main'
    & $py -c "import ast,sys;ast.parse(open(sys.argv[1],encoding='utf-8').read())" $new 2>$null
    if ($LASTEXITCODE -eq 0) { Move-Item -Force $new "$root\worker.py" }
} catch { }

$env:PYTHONUNBUFFERED = '1'
while ($true) {
    & $py "$root\worker.py" --config "$root\config.json" *>> "$root\worker.log"
    Start-Sleep -Seconds 20
}
