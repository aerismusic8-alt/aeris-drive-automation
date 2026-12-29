# One admin job per tick.
#
# The worker (run-worker.ps1) is NETWORK SERVICE: it can read, download and write
# files, and nothing else. It cannot end a SYSTEM task, kill a hung process or
# reboot. That is why the hung worker of 2026-12-18 needed a person at the
# machine, and why nobody could free PC1 for ten days.
#
# This runs as SYSTEM (task AX-PC1-Admin, every two minutes) and speaks the same
# protocol the worker already uses, on its own branch so the two never collide:
#
#   job.json     {"id": "...", "cmd": "...", "state": "pending"}   <- written by AR
#   result.json  {"id": "...", "rc": 0, "out": "...", "err": ""}   <- written here
#
# One job per tick, no lock: the scheduler serialises the runs, so a hung job
# cannot block the next one the way it blocked the worker loop.

$ErrorActionPreference = 'Continue'
$root = 'C:\AX-Runtime\pc1-agent'
$log = Join-Path $root 'admin.log'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

function Say([string]$line) {
    Add-Content -Path $log -Value ("{0} {1}" -f (Get-Date -Format 's'), $line)
}

$py = 'C:\Python314\python.exe'
if (-not (Test-Path $py)) { $py = (Get-Command python.exe -ErrorAction SilentlyContinue).Source }
if (-not $py) { Say 'NO_PYTHON'; exit 3 }

# config-admin.json inherits the token the worker already trusts, so no new
# credential has to be placed on the machine. Only the branch and name change.
$cfg = Join-Path $root 'config-admin.json'
if (-not (Test-Path $cfg)) {
    $src = Get-Content (Join-Path $root 'config.json') -Raw | ConvertFrom-Json
    [ordered]@{ repo = $src.repo; branch = 'ax-pc1-admin'; token = $src.token; name = 'PC1-ADMIN' } |
        ConvertTo-Json | Set-Content -Path $cfg -Encoding UTF8
    Say 'CONFIG=CREATED'
}

# Refresh worker.py on every tick, so a fix in the repo reaches this machine
# without anyone logging in. A file that does not parse is not installed.
$new = Join-Path $root 'worker.py.new'
try {
    Invoke-WebRequest -UseBasicParsing -TimeoutSec 30 -OutFile $new -Uri `
        'https://raw.githubusercontent.com/aerismusic8-alt/aeris-drive-automation/main/ops/pc1_agent/worker.py'
    & $py -c "import ast,sys;ast.parse(open(sys.argv[1],encoding='utf-8').read())" $new 2>$null
    if ($LASTEXITCODE -eq 0) {
        Move-Item -Force $new (Join-Path $root 'worker.py')
    } else {
        Say 'WORKER_UPDATE=REJECTED (does not parse)'
    }
} catch {
    Say ("WORKER_UPDATE=FAILED {0}" -f $_.Exception.Message)
}

Say 'RUN'
& $py (Join-Path $root 'worker.py') --config $cfg --once *>> $log
Say ("RC={0}" -f $LASTEXITCODE)

# Keep the log small: it is read over the channel.
if ((Get-Item $log -ErrorAction SilentlyContinue).Length -gt 300000) {
    Get-Content $log -Tail 500 | Set-Content $log
}
