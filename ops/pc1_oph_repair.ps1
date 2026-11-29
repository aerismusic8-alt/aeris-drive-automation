# AX: find out why the OpenHands agent server did not come up on PC1, fix it, and
# report the real error instead of a bare SERVER_HTTP=0.
#
#   powershell -ExecutionPolicy Bypass -File pc1_oph_repair.ps1
#
# Runs the server in the FOREGROUND for a few seconds so its own error text is on
# screen, retries on Python 3.12 when the installed interpreter cannot run it,
# then re-registers the scheduled task and checks /health. Also prints why the
# GitHub runner service refuses to start.

param(
    [string]$Root = 'C:\AX-Runtime\oph',
    [int]$Port = 8001,
    [string]$ExpectedHost = 'DESKTOP-RGK6JKB'
)

$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'

function Say([string]$m) { Write-Host $m }
function Step([string]$m) { Write-Host ''; Write-Host "=== $m ===" }

$Root = $Root.TrimEnd('\')
$LogDir = Join-Path $Root 'logs'
$KeyFile = Join-Path $Root 'session.key'
$StartScript = Join-Path $Root 'run-oph.ps1'
$ServerLog = Join-Path $LogDir 'server.log'
$DiagLog = Join-Path $LogDir 'diag.log'
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

Step 'IDENTITY'
Say "HOST=$env:COMPUTERNAME"
if ($env:COMPUTERNAME -ne $ExpectedHost) { Say 'RESULT=WRONG_MACHINE'; exit 2 }
Say "KEY_FILE_EXISTS=$(Test-Path $KeyFile)"
Say "TASK_EXISTS=$([bool](Get-ScheduledTask -TaskName 'AX-OpenHands' -ErrorAction SilentlyContinue))"

# --- 1. why did the task not produce a log? --------------------------------
Step 'TASK_HISTORY'
$task = Get-ScheduledTask -TaskName 'AX-OpenHands' -ErrorAction SilentlyContinue
if ($task) {
    Say "TASK_STATE=$($task.State)"
    $info = Get-ScheduledTaskInfo -TaskName 'AX-OpenHands' -ErrorAction SilentlyContinue
    Say "TASK_LASTRUN=$($info.LastRunTime) LASTRESULT=$($info.LastTaskResult)"
    Say "TASK_ACTION=$($task.Actions | ForEach-Object { "$($_.Execute) $($_.Arguments)" })"
}
Say "SERVER_LOG_EXISTS=$(Test-Path $ServerLog)"
if (Test-Path $ServerLog) { Say "SERVER_LOG_BYTES=$((Get-Item $ServerLog).Length)" }

# --- 2. can the interpreter run the server at all? -------------------------
Step 'FOREGROUND_PROBE'
$cands = @()
$exe = "$env:APPDATA\Python\Python314\Scripts\agent-server.exe"
$exeHit = @(Get-ChildItem -Path "$env:APPDATA\Python", "$env:LOCALAPPDATA\Programs\Python",
    'C:\Python*' -Filter 'agent-server.exe' -Recurse -Depth 3 -ErrorAction SilentlyContinue |
    Sort-Object LastWriteTime -Descending)
if ($exeHit.Count -gt 0) { $cands += @{ kind = 'exe'; path = $exeHit[0].FullName } }
$pyExe = (Get-ChildItem -Path 'C:\Python*', "$env:LOCALAPPDATA\Programs\Python" `
    -Filter 'python.exe' -Recurse -Depth 2 -ErrorAction SilentlyContinue |
    Sort-Object FullName -Descending | Select-Object -First 1).FullName
if ($pyExe) { $cands += @{ kind = 'module'; path = $pyExe } }
if ($cands.Count -eq 0) { Say 'NO_CANDIDATE_LAUNCHER'; Say 'RESULT=NEEDS_ATTENTION'; exit 4 }

$working = $null
foreach ($c in $cands) {
    $label = if ($c.kind -eq 'exe') { $c.path } else { "$($c.path) -m openhands.agent_server" }
    Say "TRY=$label"
    $out = if ($c.kind -eq 'exe') { & $c.path --help 2>&1 } else { & $c.path -m openhands.agent_server --help 2>&1 }
    $rc = $LASTEXITCODE
    Say "TRY_EXIT=$rc"
    if ($rc -eq 0) {
        Say "TRY_OK=$label"
        $working = $c
        break
    }
    ($out | Select-Object -First 15) | ForEach-Object { Say "  err: $_" }
}

# --- 3. retry on 3.12 when the installed interpreter cannot run it ---------
if (-not $working) {
    Step 'PYTHON_312_RETRY'
    Say 'PYTHON_INSTALL=winget Python.Python.3.12'
    winget install --id Python.Python.3.12 -e --silent `
        --accept-package-agreements --accept-source-agreements 2>&1 |
        ForEach-Object { Say $_ }
    $p312 = 'C:\Python312\python.exe'
    if (-not (Test-Path $p312)) {
        $p312 = (Get-ChildItem -Path "$env:LOCALAPPDATA\Programs\Python\Python312" `
            -Filter 'python.exe' -Recurse -Depth 1 -ErrorAction SilentlyContinue |
            Select-Object -First 1).FullName
    }
    Say "PYTHON312=$p312"
    if (-not $p312) { Say 'PYTHON312=missing'; Say 'RESULT=NEEDS_ATTENTION'; exit 5 }
    & $p312 -m pip install --user --upgrade openhands-agent-server openhands-sdk openhands-tools *> $DiagLog
    Say "PIP_EXIT=$LASTEXITCODE LOG=$DiagLog"
    $out = & $p312 -m openhands.agent_server --help 2>&1
    Say "TRY_EXIT=$LASTEXITCODE"
    if ($LASTEXITCODE -eq 0) {
        $working = @{ kind = 'module'; path = $p312 }
        Say "TRY_OK=$p312 -m openhands.agent_server"
    } else {
        ($out | Select-Object -First 20) | ForEach-Object { Say "  err: $_" }
        Say 'RESULT=NEEDS_ATTENTION'
        exit 5
    }
}

$launch = if ($working.kind -eq 'exe') { "& '$($working.path)'" } else { "& '$($working.path)' -m openhands.agent_server" }
Say "LAUNCH=$launch"

# --- 4. run it in the foreground and let it speak --------------------------
Step 'FOREGROUND_RUN'
if (Test-Path $ServerLog) { Remove-Item $ServerLog -Force }
$env:SESSION_API_KEY = (Get-Content -Raw $KeyFile).Trim()
$env:OPENHANDS_SUPPRESS_BANNER = '1'
$proc = if ($working.kind -eq 'exe') {
    Start-Process -FilePath $working.path -ArgumentList "--host", "127.0.0.1", "--port", "$Port" `
        -RedirectStandardOutput $ServerLog -RedirectStandardError "$ServerLog.err" -PassThru
} else {
    Start-Process -FilePath $working.path -ArgumentList "-m", "openhands.agent_server",
        "--host", "127.0.0.1", "--port", "$Port" `
        -RedirectStandardOutput $ServerLog -RedirectStandardError "$ServerLog.err" -PassThru
}
Say "PID=$($proc.Id)"

$code = 0
for ($i = 0; $i -lt 20; $i++) {
    Start-Sleep -Seconds 2
    if ($proc.HasExited) { Say "EXITED_EARLY=code $($proc.ExitCode)"; break }
    try {
        $r = Invoke-WebRequest -Uri "http://127.0.0.1:$Port/health" -UseBasicParsing -TimeoutSec 5
        $code = [int]$r.StatusCode
        if ($code -eq 200) { break }
    } catch { $code = 0 }
}
Say "FOREGROUND_HTTP=$code"
Say 'SERVER_OUT:'
Get-Content $ServerLog -Tail 25 -ErrorAction SilentlyContinue | ForEach-Object { Say "  $_" }
Say 'SERVER_ERR:'
Get-Content "$ServerLog.err" -Tail 25 -ErrorAction SilentlyContinue | ForEach-Object { Say "  $_" }

if ($code -ne 200) {
    if (-not $proc.HasExited) { Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue }
    Say 'RESULT=SERVER_WILL_NOT_START'
    Say 'The error text above is the whole answer - send it back.'
    exit 6
}

# It runs. Stop the foreground copy and hand it to the scheduled task.
Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 3

Step 'RUNNER_TASK'
$startBody = @"
`$ErrorActionPreference = 'Continue'
`$env:SESSION_API_KEY = (Get-Content -Raw '$KeyFile').Trim()
`$env:OPENHANDS_SUPPRESS_BANNER = '1'
`$env:PYTHONUNBUFFERED = '1'
`$log = '$ServerLog'
while (`$true) {
    $launch --host 127.0.0.1 --port $Port *>> `$log
    Start-Sleep -Seconds 15
}
"@
Set-Content -Path $StartScript -Value $startBody -Encoding utf8
$action = New-ScheduledTaskAction -Execute 'powershell.exe' `
    -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$StartScript`""
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -RestartCount 999 `
    -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask -TaskName 'AX-OpenHands' -Action $action -Trigger $trigger `
    -Settings $settings -Description 'OpenHands agent server on PC1' -Force *> $null
Start-ScheduledTask -TaskName 'AX-OpenHands'
Say 'TASK_RESTARTED=1'

$code2 = 0
for ($i = 0; $i -lt 20; $i++) {
    Start-Sleep -Seconds 2
    try {
        $r = Invoke-WebRequest -Uri "http://127.0.0.1:$Port/health" -UseBasicParsing -TimeoutSec 5
        $code2 = [int]$r.StatusCode
        if ($code2 -eq 200) { break }
    } catch { $code2 = 0 }
}
Say "TASK_HTTP=$code2"
$info = Get-ScheduledTaskInfo -TaskName 'AX-OpenHands' -ErrorAction SilentlyContinue
Say "TASK_LASTRESULT=$($info.LastTaskResult)"

# --- 5. why does the aeris runner service refuse to start? ----------------
Step 'RUNNER_DIAG'
$svc = Get-CimInstance Win32_Service -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -like 'actions.runner.aerismusic8-alt*' }
if (-not $svc) {
    Say 'RUNNER_SERVICE=aeris runner not installed'
} else {
    Say "SVC=$($svc.Name) STATE=$($svc.State) START=$($svc.StartMode) AS=$($svc.StartName)"
    Say "SVC_PATH=$($svc.PathName)"
    $dir = Split-Path ($svc.PathName -replace '^"([^"]+)".*', '$1') -Parent
    Say "RUNNER_DIR=$dir"
    $diagDir = Join-Path $dir '_diag'
    $logs = @(Get-ChildItem $diagDir -Filter 'Runner_*.log' -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending)
    if ($logs.Count -gt 0) {
        Say "RUNNER_LOG=$($logs[0].FullName)"
        Get-Content $logs[0].FullName -Tail 15 | ForEach-Object { Say "  $_" }
    } else {
        Say 'RUNNER_LOG=none'
    }
    $cmd = Join-Path $dir 'run.cmd'
    if (Test-Path $cmd) { Say "RUNNER_RUN_CMD=$cmd" }
}

Step 'DONE'
Say "PYTHON=$($working.kind):$($working.path)"
Say "SERVER_HTTP=$code2"
if ($code2 -eq 200) { Say 'RESULT=OK' } else { Say 'RESULT=NEEDS_ATTENTION' }
Say "LOG=$LogDir"
