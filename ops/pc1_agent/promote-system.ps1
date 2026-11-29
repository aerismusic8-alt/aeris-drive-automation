# Hand the channel from the interactive session to SYSTEM.
#
# A logon task only fires when somebody signs in, and nobody is at this machine
# any more: after a reboot or an update the worker would wait at the sign-in
# screen forever. The SYSTEM tasks (AX-PC1-*-SYS) run at boot with no logon, so
# they become the primary and this one-shot hands over to them.
#
# Detached on purpose: it kills the very worker that launched it.

param([int]$Delay = 8)

Start-Sleep -Seconds $Delay
$root = 'C:\AX-Runtime\pc1-agent'

Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
    Where-Object { ($_.Name -eq 'python.exe' -and $_.CommandLine -like '*worker.py*') -or
                   ($_.CommandLine -like '*run-worker.ps1*') } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Start-Sleep -Seconds 3
Remove-Item "$root\worker.lock" -ErrorAction SilentlyContinue

schtasks /Run /TN AX-PC1-Worker-SYS | Out-Null
schtasks /Run /TN AX-PC1-Awake-SYS | Out-Null
Add-Content -Path "$root\watchdog.log" -Value ("{0} promote: SYSTEM owns the channel" -f (Get-Date -Format 's'))
