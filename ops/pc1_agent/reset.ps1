# One-shot cleanup for the channel: leave exactly one worker loop running.
#
# Run detached (`Start-Process powershell -File reset.ps1`) so the job that
# starts it can still report its result before its own worker is killed.

param([int]$Delay = 10)

Start-Sleep -Seconds $Delay
$root = 'C:\AX-Runtime\pc1-agent'

Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like '*run-worker.ps1*' -or $_.CommandLine -like '*worker.py*' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Start-Sleep -Seconds 3
Remove-Item "$root\worker.lock" -ErrorAction SilentlyContinue

Start-Process -FilePath 'powershell.exe' `
    -ArgumentList '-NoProfile', '-WindowStyle', 'Hidden', '-ExecutionPolicy', 'Bypass',
    '-File', "$root\run-worker.ps1" -WindowStyle Hidden | Out-Null
Add-Content -Path "$root\watchdog.log" -Value ("{0} reset: one loop started" -f (Get-Date -Format 's'))
