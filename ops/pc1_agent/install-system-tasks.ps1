# Create the three tasks that make PC1 run without anybody at the keyboard.
#
# Why this exists: the channel used to depend on `AX-PC1-Worker-SYS` and
# `AX-PC1-Awake-SYS`, but no script ever created them — they were made by hand
# once through the job channel, and `promote-system.ps1` only *runs* them. After
# a reboot nothing started the loop, so the machine was on, the internet was up
# and the channel was dead (2026-11-30).
#
#   powershell -ExecutionPolicy Bypass -File install-system-tasks.ps1
#
# Run it from an elevated prompt: a SYSTEM task needs administrator rights.

param(
    [string]$Root = 'C:\AX-Runtime\pc1-agent',
    [string]$Python = 'C:\Python314\python.exe'
)

$ErrorActionPreference = 'Continue'
function Say([string]$m) { Write-Host $m }

$isAdmin = ([Security.Principal.WindowsPrincipal] `
    [Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
Say "ADMIN=$isAdmin"
Say "ROOT=$Root"

if (-not (Test-Path $Python)) {
    $Python = (Get-Command python.exe -ErrorAction SilentlyContinue).Source
}
if (-not $Python) { Say 'RESULT=NO_PYTHON'; exit 3 }
Say "PYTHON=$Python"
if (-not (Test-Path "$Root\worker.py")) { Say 'RESULT=NO_WORKER'; exit 4 }

# schtasks mangles nested quotes in /TR, so every task points at a .cmd wrapper
# instead. That also makes the command visible and runnable by hand.
function Make([string]$name, [string]$script, [string]$schedule, [string]$extra,
              [switch]$NoSystem) {
    $cmd = Join-Path $Root ("start-" + [IO.Path]::GetFileNameWithoutExtension($script) + ".cmd")
    Set-Content -Path $cmd -Encoding ascii -Value @(
        '@echo off',
        ('powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "{0}"' -f (Join-Path $Root $script))
    )
    $args = @('/Create', '/TN', $name, '/TR', "`"$cmd`"", '/SC', $schedule, '/RL', 'HIGHEST', '/F')
    if ($extra) { $args += $extra }
    if ($isAdmin -and -not $NoSystem) { $args += @('/RU', 'SYSTEM') }
    & schtasks.exe @args 2>&1 | ForEach-Object { Say "  $name : $_" }
}

# 1. the loop at boot, as SYSTEM: no logon, no desktop session needed
Make 'AX-PC1-Worker-SYS' 'run-worker.ps1' 'ONSTART' $null
# 2. never let the machine sleep through the work
Make 'AX-PC1-Awake-SYS' 'keepawake.ps1' 'ONSTART' $null
# 3. bring the loop back within five minutes whenever it dies
Make 'AX-PC1-Watchdog' 'watchdog.ps1' 'MINUTE' @('/MO', '5')
# 4. a logon net for an interactive session (harmless: the lock allows one loop)
Make 'AX-PC1-Agent' 'run-worker.ps1' 'ONLOGON' $null -NoSystem
# 5. the admin channel: what NETWORK SERVICE cannot do (end a SYSTEM task, kill a
# hung worker, reboot). One job per tick on branch ax-pc1-admin, no lock.
if (-not (Test-Path "$Root\admin-once.ps1")) {
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -UseBasicParsing -TimeoutSec 30 -OutFile "$Root\admin-once.ps1" `
            -Headers @{ Accept = 'application/vnd.github.raw' } -Uri `
            'https://api.github.com/repos/aerismusic8-alt/aeris-drive-automation/contents/ops/pc1_agent/admin-once.ps1?ref=main'
    } catch { Say ("  admin-once.ps1 : DOWNLOAD_FAILED {0}" -f $_.Exception.Message) }
}
if (Test-Path "$Root\admin-once.ps1") {
    Make 'AX-PC1-Admin' 'admin-once.ps1' 'MINUTE' @('/MO', '2')
} else {
    Say '  AX-PC1-Admin : skipped (admin-once.ps1 missing)'
}

Say '=== START NOW ==='
& schtasks.exe /Run /TN 'AX-PC1-Worker-SYS' 2>&1 | ForEach-Object { Say "  $_" }
& schtasks.exe /Run /TN 'AX-PC1-Watchdog' 2>&1 | ForEach-Object { Say "  $_" }

Say '=== TASKS ==='
& schtasks.exe /Query /TN 'AX-PC1-Worker-SYS' /FO LIST 2>&1 | ForEach-Object { Say "  $_" }
& schtasks.exe /Query /TN 'AX-PC1-Watchdog' /FO LIST 2>&1 | ForEach-Object { Say "  $_" }
Say 'RESULT=OK'
