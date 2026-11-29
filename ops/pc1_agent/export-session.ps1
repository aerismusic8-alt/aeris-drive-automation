# Run the session exporter as the signed-in user, quietly, from a task.
#
# It cannot run as SYSTEM: Chrome's cookies are app-bound to the user profile, so
# a SYSTEM Chrome cannot read them, and %LOCALAPPDATA% then points at the service
# profile. The task is registered with /IT (interactive), which needs no password.

$root = 'C:\AX-Runtime\pc1-agent'
$py = 'C:\Python314\python.exe'
$log = Join-Path $root 'session-export.log'

& $py (Join-Path $root 'tiktok_session.py') --restart-chrome *>> $log
$code = $LASTEXITCODE

# 2 = nobody signed in to TikTok yet: the normal state until K does it once, so it
# must not grow the log every half hour.
if ($code -eq 2) { return }
if ((Get-Item $log -ErrorAction SilentlyContinue).Length -gt 100000) {
    Get-Content $log -Tail 300 | Set-Content $log
}
