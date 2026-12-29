# Install the admin channel on PC1. Run this once, in an elevated PowerShell.
#
# After it finishes, AR controls this machine from the repository: it writes a
# job to the `ax-pc1-admin` branch and the task AX-PC1-Admin runs it as SYSTEM
# within two minutes. Nobody needs to be at the machine.
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File install-admin-task.ps1
#
# What it does, in order: fetch admin-once.ps1 into C:\AX-Runtime\pc1-agent,
# register the task, start it once, and print admin.log so the result is visible
# here. Safe to run twice: /F replaces the task, and the config is only created
# when missing.

$ErrorActionPreference = 'Stop'
$root = 'C:\AX-Runtime\pc1-agent'
$log = Join-Path $root 'admin.log'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$raw = 'https://raw.githubusercontent.com/aerismusic8-alt/aeris-drive-automation/main/ops/pc1_agent'

New-Item -ItemType Directory -Force -Path $root | Out-Null
function Say([string]$line) { Write-Host $line }

Invoke-WebRequest -UseBasicParsing -TimeoutSec 60 -OutFile (Join-Path $root 'admin-once.ps1') -Uri "$raw/admin-once.ps1"
Say 'admin-once.ps1 downloaded'

if (-not (Test-Path (Join-Path $root 'config.json'))) {
    Write-Host 'RESULT=NO_WORKER_CONFIG  (C:\AX-Runtime\pc1-agent\config.json is missing — the worker token lives there)'
    exit 4
}

$action = "powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$root\admin-once.ps1`""
# Do not swallow this: the person running it gets one shot and will not be at the
# machine to read admin.log later.
$created = schtasks.exe /Create /TN 'AX-PC1-Admin' /TR $action /SC MINUTE /MO 2 /RU SYSTEM /RL HIGHEST /F 2>&1
Say ("CREATE: " + ($created -join ' | '))
if ($LASTEXITCODE -ne 0) {
    Write-Host 'RESULT=CREATE_FAILED — not elevated? (schtasks /Create needs an administrator)'
    exit 5
}

$started = schtasks.exe /Run /TN 'AX-PC1-Admin' 2>&1
Say ("RUN: " + ($started -join ' | '))
Start-Sleep -Seconds 45

Write-Host '--- schtasks ---'
schtasks.exe /Query /TN 'AX-PC1-Admin' /FO LIST | Select-String 'TaskName|Status|Run As User|Last Run Time|Last Result'
Write-Host '--- admin.log ---'
if (Test-Path $log) { Get-Content $log -Tail 25 } else { Write-Host 'no admin.log' }
Write-Host '--- who am I when the task runs ---'
Write-Host 'RESULT=INSTALLED_SEE_LOG_ABOVE'
