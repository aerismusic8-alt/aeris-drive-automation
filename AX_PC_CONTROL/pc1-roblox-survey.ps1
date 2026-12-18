# PC1 Roblox toolchain survey
#
# Read-only. Reports whether the Roblox publishing toolchain exists on PC1 so
# AX can choose a publish path without guessing. It never reads credentials,
# cookies or tokens; it only tests for presence.
#
# Writes C:\AX-Runtime\evidence\pc1-roblox-survey.json

$ErrorActionPreference = 'Stop'

if ($env:COMPUTERNAME -ne 'DESKTOP-RGK6JKB') { throw "EXPECTED_PC1:$env:COMPUTERNAME" }

$evidenceDir = 'C:\AX-Runtime\evidence'
New-Item -ItemType Directory -Path $evidenceDir -Force | Out-Null

function Test-PathSafe($p) {
  try { return [bool](Test-Path -LiteralPath $p) } catch { return $false }
}

# --- Roblox Studio ---------------------------------------------------------
# The runner may execute as SYSTEM, so LOCALAPPDATA points at systemprofile
# and would miss a Studio install in the real user's profile. Check every
# profile on the machine.
$profileRoots = @()
$usersRoot = 'C:\Users'
if (Test-PathSafe $usersRoot) {
  foreach ($dir in (Get-ChildItem -Path $usersRoot -Directory -ErrorAction SilentlyContinue)) {
    $local = Join-Path $dir.FullName 'AppData\Local'
    if (Test-PathSafe $local) { $profileRoots += $local }
  }
}
$profileRoots += $env:LOCALAPPDATA
$profileRoots = @($profileRoots | Select-Object -Unique)

$studioExes = @()
foreach ($local in $profileRoots) {
  $root = Join-Path $local 'Roblox\Versions'
  if (Test-PathSafe $root) {
    $studioExes += @(Get-ChildItem -Path $root -Recurse -Filter 'RobloxStudioBeta.exe' -ErrorAction SilentlyContinue |
      Select-Object -ExpandProperty FullName)
  }
}
$studioExes = @($studioExes | Select-Object -Unique)

$studioVersion = $null
if ($studioExes.Count -gt 0) {
  $studioVersion = (Get-Item -LiteralPath $studioExes[0]).VersionInfo.ProductVersion
}

# --- Roblox Player ---------------------------------------------------------
$playerExes = @()
foreach ($local in $profileRoots) {
  $root = Join-Path $local 'Roblox\Versions'
  if (Test-PathSafe $root) {
    $playerExes += @(Get-ChildItem -Path $root -Recurse -Filter 'RobloxPlayerBeta.exe' -ErrorAction SilentlyContinue |
      Select-Object -ExpandProperty FullName)
  }
}
$playerExes = @($playerExes | Select-Object -Unique)

# --- Roblox Studio presence in registry (install marker only) --------------
$studioRegistry = Test-PathSafe 'HKCU:\Software\Roblox\RobloxStudioBrowser'

# --- Does a signed-in Roblox session exist? (presence only, never contents) -
# Presence is all we report. The cookie itself is never read, copied or sent.
$sessionProfiles = @()
foreach ($local in $profileRoots) {
  $ls = Join-Path $local 'Roblox\LocalStorage'
  if (Test-PathSafe $ls) {
    $sessionProfiles += [ordered]@{
      profile      = $local
      localStorage = $true
      studioCookie = (Test-PathSafe (Join-Path $local 'Roblox\LocalStorage\RobloxStudioBrowser'))
      logs         = (Test-PathSafe (Join-Path $local 'Roblox\logs'))
    }
  }
}
$hasSessionMarker = ($sessionProfiles.Count -gt 0)

# --- Roblox Studio plugins -------------------------------------------------
$pluginProfiles = @()
foreach ($local in $profileRoots) {
  $pl = Join-Path $local 'Roblox\Plugins'
  if (Test-PathSafe $pl) { $pluginProfiles += $pl }
}
$hasPlugins = ($pluginProfiles.Count -gt 0)

# --- Rojo (the tool that turns this repo into a .rbxl) --------------------
$rojo = Get-Command rojo -ErrorAction SilentlyContinue
$rojoPath = if ($rojo) { $rojo.Source } else { $null }

# --- Supporting toolchain -------------------------------------------------
$tools = [ordered]@{}
foreach ($name in @('git','node','npm','python','pwsh','powershell')) {
  $cmd = Get-Command $name -ErrorAction SilentlyContinue
  $tools[$name] = if ($cmd) { $cmd.Source } else { $null }
}

$gitVersion = $null
try { $gitVersion = (& git --version 2>$null) } catch { }

# --- Interactive session --------------------------------------------------
$interactiveUser = (Get-CimInstance Win32_ComputerSystem).UserName

# --- Live desktop evidence (read-only) ------------------------------------
# The self-hosted runner can reach winremote on loopback. Use the stdlib client
# so this does not depend on pydantic/mcp, which Application Control blocks.
$live = [ordered]@{
  ok = $false
  error = ''
  systemInfo = ''
  screenshotBytes = 0
  screenshotB64 = ''
}
try {
  # The PC1 worker writes these into the shared evidence directory; this
  # runner only reads them, so it never needs the worker's protected config.
  $dir = 'C:\AX-Runtime\evidence'
  $metaPath = Join-Path $dir 'pc1-live.json'
  $pngPath = Join-Path $dir 'pc1-live.png'
  if (-not (Test-PathSafe $metaPath)) { throw "PC1_LIVE_META_MISSING:$metaPath" }
  $meta = Get-Content -LiteralPath $metaPath -Raw | ConvertFrom-Json
  $live.ok = [bool]$meta.ok
  $live.systemInfo = ($meta | ConvertTo-Json -Depth 5 -Compress)
  if (Test-PathSafe $pngPath) {
    $bytes = [IO.File]::ReadAllBytes($pngPath)
    $live.screenshotBytes = $bytes.Length
    $live.screenshotB64 = [Convert]::ToBase64String($bytes)
  } else { throw "PC1_LIVE_PNG_MISSING:$pngPath" }

} catch {
  $live.error = $_.Exception.Message
}

# --- Existing AX workspace on this machine --------------------------------
$axRoots = @('C:\AX-Bootstrap', 'C:\AX-Runtime', 'C:\AX', "$env:USERPROFILE\aeris-drive-automation")
$axPresent = @($axRoots | Where-Object { Test-PathSafe $_ })

$result = [ordered]@{
  schemaVersion = 1
  capturedAt    = (Get-Date).ToUniversalTime().ToString('o')
  hostname      = $env:COMPUTERNAME
  interactiveUser = $interactiveUser

  studio = [ordered]@{
    installed     = ($studioExes.Count -gt 0)
    exePaths      = $studioExes
    version       = $studioVersion
    registryMarker = $studioRegistry
    versionsRoot  = ($profileRoots | ForEach-Object { Join-Path $_ "Roblox\Versions" })
  }

  player = [ordered]@{
    installed = ($playerExes.Count -gt 0)
    exePaths  = $playerExes
  }

  session = [ordered]@{
    localStoragePresent = $hasSessionMarker
    profiles            = $sessionProfiles
    pluginsPresent      = $hasPlugins
    pluginPaths         = $pluginProfiles
  }

  rojo = [ordered]@{
    installed = [bool]$rojoPath
    path      = $rojoPath
  }

  tools = $tools
  gitVersion = $gitVersion
  axRootsPresent = $axPresent
  live = $live
}

$json = $result | ConvertTo-Json -Depth 6
$out = Join-Path $evidenceDir 'pc1-roblox-survey.json'
Set-Content -LiteralPath $out -Value $json -Encoding UTF8

# --- Human-readable summary ----------------------------------------------
Write-Host "SURVEY_FILE=$out"
Write-Host "HOSTNAME=$($result.hostname)"
Write-Host "INTERACTIVE_USER=$interactiveUser"
Write-Host "STUDIO_INSTALLED=$($result.studio.installed)"
Write-Host "STUDIO_VERSION=$studioVersion"
Write-Host "STUDIO_EXE_COUNT=$($studioExes.Count)"
Write-Host "PLAYER_INSTALLED=$($result.player.installed)"
Write-Host "SESSION_MARKER=$hasSessionMarker"
Write-Host "SESSION_PROFILES=$($sessionProfiles.Count)"
foreach ($sp in $sessionProfiles) {
  Write-Host ("SESSION_PROFILE={0} studioCookie={1}" -f $sp.profile, $sp.studioCookie)
}
Write-Host "ROJO_INSTALLED=$($result.rojo.installed)"
foreach ($k in $tools.Keys) {
  Write-Host ("TOOL_{0}={1}" -f $k.ToUpper(), $(if ($tools[$k]) { 'PRESENT' } else { 'MISSING' }))
}
Write-Host "AX_ROOTS=$($axPresent -join ',')"
Write-Host "SURVEY=COMPLETE"
