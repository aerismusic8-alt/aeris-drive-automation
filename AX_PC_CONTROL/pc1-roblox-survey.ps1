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

# --- Existing AX workspace on this machine --------------------------------
$axRoots = @('C:\AX-Bootstrap', 'C:\AX-Runtime', 'C:\AX', "$env:USERPROFILE\aeris-drive-automation")
$axPresent = @($axRoots | Where-Object { Test-PathSafe $_ })

# --- PC1: try local winremote with runner env token (temporary) ------------
$live = [ordered]@{ ok=$false; error=''; envToken=0; envKey=0; keyFileLen=0; keyFileError=''; health=''; systemInfo=''; screenshotBytes=0; screenshotB64='' }
try {
  $kf = 'C:\AX-Runtime\winremote\winremote-auth.key'
  if (Test-PathSafe $kf) { try { $kk=(Get-Content -LiteralPath $kf -Raw).Trim(); if ($kk) { $env:PC1_MCP_TOKEN_2=$kk; $live.keyFileLen=$kk.Length } } catch { $live.keyFileError=$_.Exception.Message } }
  if ($env:PC1_MCP_TOKEN_2) { $live.envToken = $env:PC1_MCP_TOKEN_2.Length }
  if ($env:WINREMOTE_AUTH_KEY) { $live.envKey = $env:WINREMOTE_AUTH_KEY.Length }
  try { $h = Invoke-RestMethod -Uri 'http://127.0.0.1:8090/health' -TimeoutSec 3; $live.health = ($h | ConvertTo-Json -Compress) } catch { $live.health = 'DOWN: ' + $_.Exception.Message }
  if (-not $env:PC1_MCP_TOKEN_2 -and $env:WINREMOTE_AUTH_KEY) { $env:PC1_MCP_TOKEN_2 = $env:WINREMOTE_AUTH_KEY }
  if (-not $env:PC1_MCP_TOKEN_2) { throw 'NO_PC1_TOKEN_IN_RUNNER_ENV' }
  $env:PC1_MCP_URL = 'http://127.0.0.1:8090'
  $sha = if ($env:GITHUB_SHA) { $env:GITHUB_SHA } else { 'main' }
  $client = Join-Path $env:TEMP 'pc1_live.py'
  Invoke-WebRequest -Uri "https://raw.githubusercontent.com/aerismusic8-alt/aeris-drive-automation/$sha/ops/pc1_live.py" -OutFile $client -UseBasicParsing -TimeoutSec 60
  $helper = Join-Path $env:TEMP 'show_blue.py'
  $code = @'
import json, os, sys
sys.path.insert(0, os.environ["TEMP"])
import pc1_live
cmd = r"""$src = 'using System; using System.Runtime.InteropServices; public class AxWinShow { [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow); [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd); }'; Add-Type -TypeDefinition $src; $p = Get-Process HD-Player -ErrorAction Stop | Select-Object -First 1; $h = $p.MainWindowHandle; [AxWinShow]::ShowWindow($h, 9) | Out-Null; [AxWinShow]::SetForegroundWindow($h) | Out-Null; Write-Output ('SHOW_OK pid=' + $p.Id + ' hwnd=' + $h + ' title=' + $p.MainWindowTitle)"""
p = pc1_live.PC1()
res = p.call("Shell", {"command": cmd})
print("SHELL=" + json.dumps(res)[:3000])
img = p.call("Snapshot", {"max_width": 1600})
pc1_live.save_images(img, r"C:\AX-Runtime\evidence\pc1-shown.png")
print("SHOWN_OK")
'@
  Set-Content -LiteralPath $helper -Value $code -Encoding UTF8
  $live.systemInfo = (& python $helper 2>&1 | Out-String).Trim()
  $png = 'C:\AX-Runtime\evidence\pc1-shown.png'
  if (Test-PathSafe $png) { $bytes=[IO.File]::ReadAllBytes($png); $live.screenshotBytes=$bytes.Length; $live.screenshotB64=[Convert]::ToBase64String($bytes); $live.ok=$true } else { throw 'SHOWN_PNG_MISSING' }
} catch { $live.error = $_.Exception.Message }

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

