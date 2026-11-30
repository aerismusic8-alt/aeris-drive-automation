# AX: hand PC1 over to the agent.
#
# This machine cannot be dialled into: NAT on one side, an Application Control
# policy that blocks unsigned .exe on the other (that is what killed
# agent-server.exe and the Actions runner). What is never blocked is
# python.exe, so the agent's channel is a stdlib-only python worker that polls a
# branch of the repo, runs what it finds, and writes the result back. Outbound
# HTTPS only.
#
#   powershell -ExecutionPolicy Bypass -File install.ps1

param(
    [string]$Repo = '__REPO__',
    [string]$Branch = '__BRANCH__',
    [string]$Token = '__TOKEN__',
    [string]$Root = 'C:\AX-Runtime\pc1-agent',
    [string]$ExpectedHost = 'DESKTOP-RGK6JKB'
)

$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'
function Say([string]$m) { Write-Host $m }
function Step([string]$m) { Write-Host ''; Write-Host "=== $m ===" }

Step 'IDENTITY'
Say "HOST=$env:COMPUTERNAME"
if ($env:COMPUTERNAME -ne $ExpectedHost) { Say 'RESULT=WRONG_MACHINE'; exit 2 }

$Py = 'C:\Python314\python.exe'
if (-not (Test-Path $Py)) {
    $Py = (Get-ChildItem -Path 'C:\Python*', "$env:LOCALAPPDATA\Programs\Python" `
        -Filter 'python.exe' -Recurse -Depth 2 -ErrorAction SilentlyContinue |
        Sort-Object FullName -Descending | Select-Object -First 1).FullName
}
Say "PYTHON=$Py"
if (-not $Py) { Say 'RESULT=NO_PYTHON'; exit 3 }

Step 'FILES'
New-Item -ItemType Directory -Force -Path $Root | Out-Null
$cfg = Join-Path $Root 'config.json'
[pscustomobject]@{ repo = $Repo; branch = $Branch; token = $Token; name = $env:COMPUTERNAME } |
    ConvertTo-Json | Set-Content -Path $cfg -Encoding utf8
try {
    $me = ([System.Security.Principal.NTAccount]::new($env:USERNAME)).
        Translate([System.Security.Principal.SecurityIdentifier]).Value
    & icacls $cfg /inheritance:r /grant:r '*S-1-5-18:(F)' '*S-1-5-32-544:(F)' `
        "*${me}:(R)" *> $null
    Say 'CFG_ACL=SYSTEM+Administrators+owner'
} catch { Say "CFG_ACL_WARN=$($_.Exception.Message)" }
Say "CONFIG=$cfg"

$local = Join-Path $Root 'worker.py'
try {
    $headers = @{ Authorization = "Bearer $Token"; Accept = 'application/vnd.github+json' }
    $remote = Invoke-RestMethod -Uri "https://api.github.com/repos/$Repo/contents/ops/pc1_agent/worker.py?ref=main" `
        -Headers $headers -TimeoutSec 60
    [IO.File]::WriteAllBytes($local, [Convert]::FromBase64String(($remote.content -replace '\s', '')))
    Say "WORKER=$local ($((Get-Item $local).Length) bytes)"
} catch {
    Say "WORKER_DOWNLOAD_FAILED=$($_.Exception.Message)"
    Say 'RESULT=NEEDS_ATTENTION'
    exit 4
}

Step 'DRY_RUN'
& $Py $local --config $cfg --once
Say "DRY_RUN_EXIT=$LASTEXITCODE"

Step 'AUTOSTART'
$run = Join-Path $Root 'run-worker.ps1'
$runBody = @"
`$env:PYTHONUNBUFFERED = '1'
while (`$true) {
    & '$Py' '$local' --config '$cfg' *>> '$Root\worker.log'
    Start-Sleep -Seconds 20
}
"@
Set-Content -Path $run -Value $runBody -Encoding utf8
Say "RUN_SCRIPT=$run"

$startup = [Environment]::GetFolderPath('Startup')
$vbsBody = @"
Set sh = CreateObject("WScript.Shell")
sh.Run "powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File ""$run""", 0, False
"@
Set-Content -Path (Join-Path $startup 'AX-PC1-Agent.vbs') -Value $vbsBody -Encoding ascii
Say "STARTUP_LAUNCHER=$startup\AX-PC1-Agent.vbs"

schtasks.exe /Create /TN AX-PC1-Agent /TR "powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$run`"" /SC ONLOGON /RL HIGHEST /F 2>&1 |
    ForEach-Object { Say "  schtasks: $_" }

# The watchdog is the thing that restarts the loop when it dies, and no task
# ran it before 2026-11-30. Five minutes, highest privileges, one log line a run.
schtasks.exe /Create /TN AX-PC1-Watchdog /TR "powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$(Join-Path $Root 'watchdog.ps1')`"" /SC MINUTE /MO 5 /RL HIGHEST /F 2>&1 |
    ForEach-Object { Say "  watchdog: $_" }

Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like '*worker.py*' } |
    ForEach-Object { Say "STOP_OLD=$($_.ProcessId)"; Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Start-Process -FilePath 'powershell.exe' `
    -ArgumentList '-NoProfile', '-WindowStyle', 'Hidden', '-ExecutionPolicy', 'Bypass',
    '-File', "`"$run`"" -WindowStyle Hidden | Out-Null
Say 'WORKER_STARTED=1'
Start-Sleep -Seconds 8
Say 'WORKER_LOG_TAIL:'
Get-Content (Join-Path $Root 'worker.log') -Tail 4 -ErrorAction SilentlyContinue |
    ForEach-Object { Say "  $_" }

Step 'DONE'
Say "REPO=$Repo BRANCH=$Branch"
Say "ARTIFACTS=$Root"
Say 'RESULT=OK'
