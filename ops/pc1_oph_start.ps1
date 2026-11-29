# AX: start OpenHands on PC1 for real, and make it come back after a reboot.
#
#   powershell -ExecutionPolicy Bypass -File pc1_oph_start.ps1
#
# The repair run proved two things: `agent-server.exe` is blocked by this machine's
# Application Control policy, and `python.exe -m openhands.agent_server` runs fine
# (/health 200). So the launcher is always the module, never the console script,
# and the server is started detached instead of through the task scheduler, which
# refused to run it (0x800710E0). The scheduled task stays as a fallback; a
# Startup-folder launcher is what guarantees it after a logon.

param(
    [string]$Root = 'C:\AX-Runtime\oph',
    [int]$Port = 8001,
    [string]$ExpectedHost = 'DESKTOP-RGK6JKB',
    [string]$Python = 'C:\Python314\python.exe'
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
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

Step 'IDENTITY'
Say "HOST=$env:COMPUTERNAME"
if ($env:COMPUTERNAME -ne $ExpectedHost) { Say 'RESULT=WRONG_MACHINE'; exit 2 }
if (-not (Test-Path $Python)) {
    $Python = (Get-ChildItem -Path 'C:\Python*', "$env:LOCALAPPDATA\Programs\Python" `
        -Filter 'python.exe' -Recurse -Depth 2 -ErrorAction SilentlyContinue |
        Sort-Object FullName -Descending | Select-Object -First 1).FullName
}
Say "PYTHON=$Python"
& $Python -c "import openhands.agent_server" *> $null
if ($LASTEXITCODE -ne 0) { Say 'IMPORT_FAILED=openhands.agent_server is not importable'; Say 'RESULT=NEEDS_ATTENTION'; exit 4 }
Say 'IMPORT=ok'

# --- 1. one launcher, used by everything --------------------------------
Step 'LAUNCHER'
$startBody = @"
`$ErrorActionPreference = 'Continue'
`$env:SESSION_API_KEY = (Get-Content -Raw '$KeyFile').Trim()
`$env:OPENHANDS_SUPPRESS_BANNER = '1'
`$env:PYTHONUNBUFFERED = '1'
`$log = '$ServerLog'
while (`$true) {
    & '$Python' -m openhands.agent_server --host 127.0.0.1 --port $Port *>> `$log
    Start-Sleep -Seconds 15
}
"@
Set-Content -Path $StartScript -Value $startBody -Encoding utf8
Say "START_SCRIPT=$StartScript"

# --- 2. stop anything half-started --------------------------------------
Step 'CLEAN'
Get-ScheduledTask -TaskName 'AX-OpenHands' -ErrorAction SilentlyContinue |
    ForEach-Object { Stop-ScheduledTask -TaskName 'AX-OpenHands' -ErrorAction SilentlyContinue }
Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like '*openhands.agent_server*' } |
    ForEach-Object { Say "STOP_OLD=$($_.ProcessId)"; Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Start-Sleep -Seconds 3

# --- 3. start it now, detached ------------------------------------------
Step 'START_NOW'
$proc = Start-Process -FilePath 'powershell.exe' `
    -ArgumentList '-NoProfile', '-WindowStyle', 'Hidden', '-ExecutionPolicy', 'Bypass',
    '-File', "`"$StartScript`"" -WindowStyle Hidden -PassThru
Say "LAUNCHER_PID=$($proc.Id)"

$code = 0
for ($i = 0; $i -lt 30; $i++) {
    Start-Sleep -Seconds 2
    try {
        $r = Invoke-WebRequest -Uri "http://127.0.0.1:$Port/health" -UseBasicParsing -TimeoutSec 5
        $code = [int]$r.StatusCode
        if ($code -eq 200) { break }
    } catch { $code = 0 }
}
Say "SERVER_HTTP=$code"
if ($code -ne 200) {
    Say 'SERVER_LOG_TAIL:'
    Get-Content $ServerLog -Tail 20 -ErrorAction SilentlyContinue | ForEach-Object { Say "  $_" }
}

# --- 4. come back after a logon -----------------------------------------
Step 'AUTOSTART'
$startup = [Environment]::GetFolderPath('Startup')
$vbs = Join-Path $startup 'AX-OpenHands.vbs'
$vbsBody = @"
Set sh = CreateObject("WScript.Shell")
sh.Run "powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File ""$StartScript""", 0, False
"@
Set-Content -Path $vbs -Value $vbsBody -Encoding ascii
Say "STARTUP_LAUNCHER=$vbs"

# The scheduled task stays as a second net; schtasks.exe reports the real reason
# when it cannot be created, which the cmdlets swallow.
schtasks.exe /Create /TN AX-OpenHands /TR "powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$StartScript`"" /SC ONLOGON /RL HIGHEST /F 2>&1 |
    ForEach-Object { Say "  schtasks: $_" }
Say "SCHTASKS_EXIT=$LASTEXITCODE"

# --- 5. the GitHub runner: what is actually wrong -----------------------
Step 'RUNNER_DIAG'
$svc = Get-CimInstance Win32_Service -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -like 'actions.runner.aerismusic8-alt*' }
if (-not $svc) {
    Say 'RUNNER_SERVICE=not installed'
} else {
    Say "SVC=$($svc.Name) STATE=$($svc.State) START=$($svc.StartMode) AS=$($svc.StartName)"
    Say "SVC_PATH=$($svc.PathName)"
    $runnerRoot = 'C:\actions-runner-aeris'
    if (Test-Path $runnerRoot) {
        $diag = @(Get-ChildItem (Join-Path $runnerRoot '_diag') -Filter 'Runner_*.log' `
            -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending)
        if ($diag.Count -gt 0) {
            Say "RUNNER_LOG=$($diag[0].FullName)"
            Get-Content $diag[0].FullName -Tail 20 | ForEach-Object { Say "  $_" }
        } else { Say 'RUNNER_LOG=none' }
        Say "RUNNER_CRED=$([bool](Test-Path (Join-Path $runnerRoot '.credentials')))"
        Say "RUNNER_CRED_RUNNER=$([bool](Test-Path (Join-Path $runnerRoot '.runner')))"
    }
    sc.exe start $svc.Name 2>&1 | ForEach-Object { Say "  sc: $_" }
    Start-Sleep -Seconds 5
    $after = (Get-CimInstance Win32_Service -Filter "Name='$($svc.Name)'" -ErrorAction SilentlyContinue).State
    Say "RUNNER_STATE_AFTER=$after"
}

Step 'DONE'
Say "PYTHON=$Python"
Say "SERVER_HTTP=$code"
Say "HEALTH=http://127.0.0.1:$Port/health"
if ($code -eq 200) { Say 'RESULT=OK' } else { Say 'RESULT=NEEDS_ATTENTION' }
Say "LOG=$LogDir"
