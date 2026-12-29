# Bring PC1's channels back after a boot that did not restore them.
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File rescue.ps1
#
# Run it in an elevated PowerShell. It never hangs: every schtasks/schtasks-like
# call goes through a bounded wrapper, because a wedged Task Scheduler made this
# exact repair hang on 2026-12-29 and cost the machine a day.
#
# Order matters. The GitHub runner is restored first, so the channel AR already
# has (a job queue) comes back even if the scheduled tasks are still broken.

param([string]$Root = 'C:\AX-Runtime\pc1-agent')

$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'
function Say([string]$m) { Write-Host $m }
function Step([string]$m) { Write-Host ''; Write-Host "=== $m ===" }

# Bounded command: output goes to a file, so a grandchild that inherited the
# handle cannot block the read the way it blocks a pipe.
function Run-Limited([string]$cmdline, [int]$sec = 60) {
    $tmp = [IO.Path]::GetTempFileName()
    $p = Start-Process -FilePath 'cmd.exe' -WindowStyle Hidden -PassThru `
        -ArgumentList ('/c ' + $cmdline + ' > "' + $tmp + '" 2>&1')
    $done = $p.WaitForExit($sec * 1000)
    if (-not $done) { try { Stop-Process -Id $p.Id -Force } catch { } }
    $out = Get-Content $tmp -Raw -ErrorAction SilentlyContinue
    Remove-Item $tmp -Force -ErrorAction SilentlyContinue
    if (-not $done) { return @{ rc = 124; out = "TIMEOUT after ${sec}s :: $out" } }
    return @{ rc = $p.ExitCode; out = ("$out").Trim() }
}

Step 'IDENTITY'
$isAdmin = ([Security.Principal.WindowsPrincipal] `
    [Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
Say "ADMIN=$isAdmin"
Say "HOST=$env:COMPUTERNAME"
Say "BOOT=$((Get-CimInstance Win32_OperatingSystem).LastBootUpTime.ToUniversalTime().ToString('o'))"
Say "NOW=$((Get-Date).ToUniversalTime().ToString('o'))"
if (-not $isAdmin) { Say 'RESULT=NOT_ELEVATED'; exit 6 }

# --- 1. the runner, so AR can see the machine again ------------------------
Step 'RUNNER'
$svc = @(Get-Service -Name 'actions.runner.aerismusic8-alt*' -ErrorAction SilentlyContinue)
if ($svc.Count -eq 0) {
    Say 'RUNNER_SERVICE=not installed'
    $runCmd = 'C:\actions-runner-aeris\run.cmd'
    if (Test-Path $runCmd) {
        Start-Process -FilePath 'cmd.exe' -WindowStyle Hidden -ArgumentList ('/c "' + $runCmd + '"')
        Say 'RUNNER_FOREGROUND=started run.cmd (dies at logoff)'
    }
} else {
    foreach ($s in $svc) {
        Say "SERVICE=$($s.Name) STATUS=$($s.Status) START=$($s.StartType)"
        if ($s.Status -ne 'Running') {
            try { Start-Service -Name $s.Name -ErrorAction Stop; Say "STARTED=$($s.Name)" }
            catch { Say "START_FAILED=$($s.Name) $($_.Exception.Message)" }
        }
        Say "AFTER=$((Get-Service -Name $s.Name).Status)"
    }
}

# --- 2. the scheduled tasks ------------------------------------------------
Step 'TASKS_BEFORE'
$q = Run-Limited 'schtasks /Query /FO CSV /NH' 90
Say "QUERY_RC=$($q.rc)"
$names = @('AX-PC1-Worker-SYS', 'AX-PC1-Watchdog', 'AX-PC1-Awake-SYS', 'AX-PC1-Admin')
foreach ($n in $names) {
    $hit = ($q.out -split "`r?`n" | Where-Object { $_ -like "*$n*" })
    Say ("{0}={1}" -f $n, $(if ($hit) { 'present' } else { 'MISSING' }))
}

$needInstall = ($q.rc -ne 0) -or -not ($q.out -match 'AX-PC1-Worker-SYS')
if ($needInstall -and $q.rc -ne 124) {
    Step 'INSTALL_TASKS'
    $py = 'C:\Python314\python.exe'
    if (-not (Test-Path $py)) { $py = (Get-Command python.exe -ErrorAction SilentlyContinue).Source }
    $script = Join-Path $Root 'install-system-tasks.ps1'
    if (-not (Test-Path $script)) {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        try {
            Invoke-WebRequest -UseBasicParsing -TimeoutSec 60 -OutFile $script `
                -Headers @{ Accept = 'application/vnd.github.raw' } -Uri `
                'https://api.github.com/repos/aerismusic8-alt/aeris-drive-automation/contents/ops/pc1_agent/install-system-tasks.ps1?ref=main'
        } catch { Say "INSTALLER_DOWNLOAD_FAILED=$($_.Exception.Message)" }
    }
    if (Test-Path $script) {
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $script *>&1 | ForEach-Object { Say "  $_" }
    }
} elseif ($q.rc -eq 124) {
    Say 'QUERY_TIMEOUT=task scheduler still wedged — reboot is the only remaining move'
}

# --- 3. the code on disk, then start what we have --------------------------
Step 'START'
$worker = Join-Path $Root 'worker.py'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
try {
    Invoke-WebRequest -UseBasicParsing -TimeoutSec 60 -OutFile "$worker.new" `
        -Headers @{ Accept = 'application/vnd.github.raw' } -Uri `
        'https://api.github.com/repos/aerismusic8-alt/aeris-drive-automation/contents/ops/pc1_agent/worker.py?ref=main'
    $py = 'C:\Python314\python.exe'
    if (-not (Test-Path $py)) { $py = (Get-Command python.exe -ErrorAction SilentlyContinue).Source }
    & $py -c "import ast,sys;ast.parse(open(sys.argv[1],encoding='utf-8').read())" "$worker.new" 2>$null
    if ($LASTEXITCODE -eq 0) { Move-Item -Force "$worker.new" $worker; Say 'WORKER_PY=updated' }
    else { Say 'WORKER_PY=kept (download did not parse)' }
} catch { Say "WORKER_PY=download failed: $($_.Exception.Message)" }

foreach ($n in @('AX-PC1-Worker-SYS', 'AX-PC1-Admin')) {
    $r = Run-Limited ('schtasks /Run /TN ' + $n) 45
    Say ("RUN {0} rc={1} {2}" -f $n, $r.rc, ($r.out -split "`r?`n" | Select-Object -First 2) -join ' / ')
}
Start-Sleep -Seconds 20

# --- 4. evidence -----------------------------------------------------------
Step 'EVIDENCE'
foreach ($f in @('worker.log', 'admin.log', 'watchdog.log')) {
    $p = Join-Path $Root $f
    Say "--- $f ---"
    if (Test-Path $p) { Get-Content $p -Tail 8 | ForEach-Object { Say "  $_" } } else { Say '  (missing)' }
}
$py2 = @(Get-Process python -ErrorAction SilentlyContinue)
Say ("PYTHON_PROCS=" + ($py2 | ForEach-Object { "$($_.Id)@$($_.StartTime.ToString('HH:mm'))" }) -join ',')
Say 'RESULT=DONE_SEE_ABOVE'
