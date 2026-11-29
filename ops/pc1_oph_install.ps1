# AX: make OpenHands run on PC1 (DESKTOP-RGK6JKB), and open the channel the agent
# uses to run work there.
#
#   powershell -ExecutionPolicy Bypass -File pc1_oph_install.ps1
#
# Idempotent: run it as often as you like, the result is the same.
#   1. IDENTITY   refuse to touch a machine that is not PC1
#   2. PYTHON     prefer Python 3.12/3.13 (the SDK's wheels are built for them),
#                 fall back to any 3.12+, install 3.12 via winget only if needed
#   3. OPENHANDS  pip install openhands-agent-server + openhands-sdk + openhands-tools
#   4. KEY        a random SESSION_API_KEY, in a file only SYSTEM/Admins/owner read
#   5. RUNNER     scheduled task AX-OpenHands starts the agent server at logon
#   6. VERIFY     GET /health until it answers 200, then report
#   7. GH-RUNNER  start the GitHub Actions runner service, so repo rails run here
#   8. TAILSCALE  (only if installed) publish on the tailnet, never the internet
#
# The pip package's console script is `agent-server` (NOT `openhands-agent-server`),
# so the launcher is resolved by search and, failing that, by `python -m`.

param(
    [string]$Root = 'C:\AX-Runtime\oph',
    [int]$Port = 8001,
    [string]$ExpectedHost = 'DESKTOP-RGK6JKB'
)

$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'
$actions = New-Object System.Collections.ArrayList

function Say([string]$m) { Write-Host $m }
function Step([string]$m) { Write-Host ''; Write-Host "=== $m ===" }

$Root = $Root.TrimEnd('\')
$LogDir = Join-Path $Root 'logs'
$KeyFile = Join-Path $Root 'session.key'
$StartScript = Join-Path $Root 'run-oph.ps1'
$InstallLog = Join-Path $LogDir 'pip.log'
New-Item -ItemType Directory -Force -Path $Root, $LogDir | Out-Null

# --- 1. identity -----------------------------------------------------------
Step 'IDENTITY'
$here = $env:COMPUTERNAME
Say "HOST=$here"
if ($here -ne $ExpectedHost) {
    Say "IDENTITY_MISMATCH=this is not $ExpectedHost - stopping"
    Say 'RESULT=WRONG_MACHINE'
    exit 2
}
Say "USER=$env:USERNAME"
Say "ROOT=$Root"

# --- 2. python -------------------------------------------------------------
Step 'PYTHON'

function Get-PythonExe {
    # Prefer a 3.12/3.13 build: the SDK ships wheels for those, and a brand-new
    # interpreter is where a dependency with no wheel turns into a source build.
    $preferred = @(
        'C:\Python312\python.exe', 'C:\Python313\python.exe',
        "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe"
    )
    foreach ($p in $preferred) { if (Test-Path $p) { return $p } }
    $py = Get-Command 'py' -ErrorAction SilentlyContinue
    if ($py) {
        foreach ($v in @('-3.12', '-3.13')) {
            $out = & $py.Source $v -c "import sys;print(sys.executable)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $out) { return $out.Trim() }
        }
    }
    $c = Get-Command 'python' -ErrorAction SilentlyContinue
    if ($c -and $c.Source -notmatch 'WindowsApps') { return $c.Source }
    $found = @(Get-ChildItem -Path 'C:\Python*', 'C:\Program Files\Python*',
        "$env:LOCALAPPDATA\Programs\Python" -Filter 'python.exe' -Recurse -Depth 2 `
        -ErrorAction SilentlyContinue | Sort-Object FullName -Descending)
    if ($found.Count -gt 0) { return $found[0].FullName }
    return $null
}

function Install-Python312 {
    Say 'PYTHON_INSTALL=winget Python.Python.3.12'
    winget install --id Python.Python.3.12 -e --silent `
        --accept-package-agreements --accept-source-agreements 2>&1 |
        ForEach-Object { Say $_ }
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' +
                [Environment]::GetEnvironmentVariable('Path', 'User')
}

function Get-PythonVersion([string]$exe) {
    return (& $exe -c "import sys;print('%d.%d' % sys.version_info[:2])" 2>&1 | Select-Object -First 1)
}

$py = Get-PythonExe
if (-not $py) { Install-Python312; $py = Get-PythonExe }
if (-not $py) {
    Say 'PYTHON_MISSING=install Python 3.12 by hand, then run this again'
    Say 'RESULT=NO_PYTHON'
    exit 3
}

$ver = Get-PythonVersion $py
Say "PYTHON=$py"
Say "PYTHON_VERSION=$ver"
$major, $minor = ($ver -split '\.')
if ([int]$major -lt 3 -or ([int]$major -eq 3 -and [int]$minor -lt 12)) {
    Say "PYTHON_TOO_OLD=$ver - the SDK needs 3.12 or newer"
    Install-Python312
    $py = Get-PythonExe
    $ver = Get-PythonVersion $py
    Say "PYTHON_RETRY=$py ($ver)"
}

# --- 3. openhands ----------------------------------------------------------
Step 'OPENHANDS'

function Get-AgentServerLauncher([string]$pyExe) {
    # 1) the console script, wherever pip put it
    $c = Get-Command 'agent-server' -ErrorAction SilentlyContinue
    if ($c) { return @{ kind = 'exe'; path = $c.Source } }
    $roots = @("$env:APPDATA\Python", "$env:LOCALAPPDATA\Programs\Python",
        'C:\Python*', 'C:\Program Files\Python*')
    foreach ($r in $roots) {
        $hits = @(Get-ChildItem -Path $r -Filter 'agent-server.exe' -Recurse -Depth 3 `
            -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending)
        if ($hits.Count -gt 0) { return @{ kind = 'exe'; path = $hits[0].FullName } }
    }
    # 2) the module, which is what the console script calls anyway
    & $pyExe -c "import openhands.agent_server" *> $null
    if ($LASTEXITCODE -eq 0) { return @{ kind = 'module'; path = $pyExe } }
    return $null
}

function Install-OpenHands([string]$pyExe) {
    $pipArgs = @('-m', 'pip', 'install', '--user', '--upgrade',
        'openhands-agent-server', 'openhands-sdk', 'openhands-tools')
    Say ('PIP=' + ($pipArgs -join ' '))
    & $pyExe @pipArgs *> $InstallLog
    Say "PIP_EXIT=$LASTEXITCODE LOG=$InstallLog"
    return Get-AgentServerLauncher $pyExe
}

$oph = Install-OpenHands $py
if (-not $oph) {
    Say 'FIRST_TRY_FAILED=no agent-server and no importable module'
    Get-Content $InstallLog -Tail 20 -ErrorAction SilentlyContinue |
        ForEach-Object { Say "  pip: $_" }
    # A bleeding-edge interpreter with no wheels is the usual cause: retry on 3.12.
    if ($ver -notin @('3.12', '3.13')) {
        Say 'RETRY=installing Python 3.12 and trying again'
        Install-Python312
        $py = Get-PythonExe
        $ver = Get-PythonVersion $py
        Say "PYTHON_RETRY=$py ($ver)"
        $oph = Install-OpenHands $py
    }
}
if (-not $oph) {
    Say 'RESULT=NO_SERVER_SCRIPT'
    exit 4
}

if ($oph.kind -eq 'exe') {
    Say "OPH_EXE=$($oph.path)"
    $launch = "& '$($oph.path)'"
} else {
    Say "OPH_MODULE=$py"
    $launch = "& '$py' -m openhands.agent_server"
}
Say ('OPH_VERSION=' + ((& $py -c "import importlib.metadata as m;print(m.version('openhands-agent-server'))" 2>&1) |
    Select-Object -First 1))

# --- 4. session key --------------------------------------------------------
Step 'KEY'
if (Test-Path $KeyFile) {
    Say 'KEY=reused'
} else {
    $bytes = New-Object 'System.Byte[]' 32
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    $rng.GetBytes($bytes)
    $key = ($bytes | ForEach-Object { $_.ToString('x2') }) -join ''
    Set-Content -Path $KeyFile -Value $key -NoNewline -Encoding ascii
    Say 'KEY=created'
}
# The key is a bearer credential: only SYSTEM, Administrators and the owner read it.
# SIDs, not names, because a Thai Windows localises the group names.
try {
    $meSid = ([System.Security.Principal.NTAccount]::new($env:USERNAME)).
        Translate([System.Security.Principal.SecurityIdentifier]).Value
    & icacls $KeyFile /inheritance:r /grant:r '*S-1-5-18:(F)' '*S-1-5-32-544:(F)' `
        "*${meSid}:(R)" *> $null
    Say "KEY_ACL=SYSTEM+Administrators+owner($meSid)"
} catch {
    Say "KEY_ACL_FAILED=$($_.Exception.Message)"
    [void]$actions.Add('KEY_ACL_FAILED')
}

# --- 5. start script + scheduled task -------------------------------------
Step 'RUNNER_TASK'
$startBody = @"
`$ErrorActionPreference = 'Continue'
`$env:SESSION_API_KEY = (Get-Content -Raw '$KeyFile').Trim()
`$env:OPENHANDS_SUPPRESS_BANNER = '1'
`$env:PYTHONUNBUFFERED = '1'
`$log = Join-Path '$LogDir' 'server.log'
while (`$true) {
    $launch --host 127.0.0.1 --port $Port *>> `$log
    Start-Sleep -Seconds 15   # a crash loop must not spin the CPU of an i5-2400
}
"@
Set-Content -Path $StartScript -Value $startBody -Encoding utf8
Say "START_SCRIPT=$StartScript"

$taskName = 'AX-OpenHands'
$action = New-ScheduledTaskAction -Execute 'powershell.exe' `
    -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$StartScript`""
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -RestartCount 999 `
    -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger `
    -Settings $settings -Description 'OpenHands agent server on PC1' -Force *> $null
Say "TASK=$taskName"

Get-Process -Name 'agent-server', 'openhands-agent-server' -ErrorAction SilentlyContinue |
    ForEach-Object { Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue }
Start-ScheduledTask -TaskName $taskName
Say 'TASK_STARTED=1'

# --- 6. verify -------------------------------------------------------------
Step 'VERIFY_HEALTH'
$code = 0
for ($i = 0; $i -lt 30; $i++) {
    Start-Sleep -Seconds 2
    try {
        $r = Invoke-WebRequest -Uri "http://127.0.0.1:$Port/health" -UseBasicParsing -TimeoutSec 5
        $code = [int]$r.StatusCode
        if ($code -eq 200) { break }
    } catch {
        $code = 0
    }
}
Say "SERVER_HTTP=$code PORT=$Port"
if ($code -ne 200) {
    Say 'SERVER_LOG_TAIL:'
    $srvLog = Join-Path $LogDir 'server.log'
    if (Test-Path $srvLog) { Get-Content $srvLog -Tail 25 | ForEach-Object { Say "  $_" } }
    [void]$actions.Add('SERVER_NOT_UP')
} else {
    [void]$actions.Add('SERVER_UP')
}

# --- 7. GitHub Actions runner ---------------------------------------------
Step 'GH_RUNNER'
$services = @(Get-CimInstance Win32_Service -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -like 'actions.runner.*' })
if ($services.Count -eq 0) {
    Say 'RUNNER_SERVICE=missing'
    [void]$actions.Add('RUNNER_SERVICE_MISSING')
} else {
    foreach ($svc in $services) {
        Say "RUNNER_SERVICE=$($svc.Name) STATE=$($svc.State)"
        if ($svc.State -ne 'Running') {
            try {
                if ($svc.StartMode -eq 'Disabled') { Set-Service -Name $svc.Name -StartupType Manual }
                Start-Service -Name $svc.Name -ErrorAction Stop
                Say "RUNNER_STARTED=$($svc.Name)"
                [void]$actions.Add('RUNNER_STARTED')
            } catch {
                Say "RUNNER_START_FAILED=$($svc.Name) ERROR=$($_.Exception.Message)"
                [void]$actions.Add('RUNNER_START_FAILED')
            }
        }
    }
    $listener = @(Get-Process -Name 'Runner.Listener' -ErrorAction SilentlyContinue)
    Say "RUNNER_LISTENER=$($listener.Count)"
}

# --- 8. tailnet (optional) -------------------------------------------------
Step 'TAILSCALE'
$ts = (Get-Command tailscale -ErrorAction SilentlyContinue).Source
if (-not $ts) {
    Say 'TAILSCALE=not installed (skipped; the server stays on 127.0.0.1)'
} else {
    & $ts serve --bg --https=8443 "http://127.0.0.1:$Port" 2>&1 | ForEach-Object { Say $_ }
    Say "TAILNET_URL=https://$($env:COMPUTERNAME.ToLower()).tail8740ad.ts.net:8443"
}

# --- evidence --------------------------------------------------------------
Step 'EVIDENCE'
$evidence = Join-Path $Root 'install-result.json'
[pscustomobject]@{
    at = (Get-Date).ToString('s')
    host = $here
    python = $ver
    launcher = $oph
    port = $Port
    server_http = $code
    task = $taskName
    actions = $actions
} | ConvertTo-Json -Depth 4 | Set-Content -Path $evidence -Encoding utf8
Say "EVIDENCE=$evidence"

Say ''
Say "PYTHON=$ver"
Say "OPH_KIND=$($oph.kind)"
Say "SERVER_HTTP=$code"
Say "TASK=$taskName"
if ($code -eq 200) { Say 'RESULT=OK' } else { Say 'RESULT=NEEDS_ATTENTION' }
Say "LOG=$LogDir"
