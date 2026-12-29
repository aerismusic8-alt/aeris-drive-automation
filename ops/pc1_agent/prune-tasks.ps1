# Remove the AX/AERIS task debris, safely.
#
# PC1 accumulated 31 disabled tasks over months (AERIS-PC1-BRAIN1-*, AERIS-AX-*,
# AEIS-PC1-SHARED-BRAIN-*, AX-Heartbeat, AX-LocalSupervisor, ...). They never run,
# but they make "what is this machine doing?" unanswerable at a glance, and the
# duplicate pairs hide which task is the live one (2026-12-29).
#
#   powershell -File prune-tasks.ps1            # dry run: print the plan
#   powershell -File prune-tasks.ps1 -Apply     # delete the disabled ones
#
# Only tasks in the Disabled state are touched. A task that is Ready or Running
# is a decision, not debris: a duplicate pair (AX-PC1-Watchdog vs
# -Watchdog-SYS) has to be judged against what install-system-tasks.ps1 creates,
# and this script will not guess.

param([switch]$Apply)

$ErrorActionPreference = 'Continue'
$candidates = Get-ScheduledTask | Where-Object {
    $_.TaskName -like 'AX-*' -or $_.TaskName -like 'AERIS-*'
}

$dead = @($candidates | Where-Object { $_.State -eq 'Disabled' })
Write-Host "AX/AERIS tasks: $($candidates.Count)  disabled: $($dead.Count)"
foreach ($t in $dead) {
    $action = (($t.Actions | ForEach-Object { $_.Execute }) -join ',')
    if ($Apply) {
        try {
            Unregister-ScheduledTask -TaskName $t.TaskName -TaskPath $t.TaskPath -Confirm:$false -ErrorAction Stop
            Write-Host ("  deleted  {0}  ({1})" -f $t.TaskName, $action)
        } catch {
            Write-Host ("  FAILED   {0} :: {1}" -f $t.TaskName, $_.Exception.Message)
        }
    } else {
        Write-Host ("  would delete  {0}  ({1})" -f $t.TaskName, $action)
    }
}

Write-Host '--- kept (Ready/Running) ---'
$candidates | Where-Object { $_.State -ne 'Disabled' } |
    Sort-Object TaskName |
    ForEach-Object { Write-Host ("  {0,-34} {1}" -f $_.TaskName, $_.State) }
if (-not $Apply) { Write-Host 'dry run — add -Apply to delete' }
