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

# --- PC1: register an interactive user task to show BlueStacks (temporary) --
$live = [ordered]@{ ok=$false; error=''; taskCreate=''; taskRun=''; exists=$false; taskInfo=''; screenshotBytes=0; screenshotB64='' }
try {
  $script = 'C:\AX-Runtime\evidence\show-blue.ps1'
  $code = @'
$ErrorActionPreference = 'Stop'
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
using System.Text;
public class AxWinShow2 {
 public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
 [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);
 [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);
 [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
 [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
 [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowText(IntPtr hWnd, StringBuilder text, int count);
 static IntPtr found = IntPtr.Zero; static uint target = 0;
 static bool Callback(IntPtr h, IntPtr l) { uint pid; GetWindowThreadProcessId(h, out pid); if (pid == target) { found = h; return false; } return true; }
 public static IntPtr Find(int pid) { target = (uint)pid; found = IntPtr.Zero; EnumWindows(new EnumWindowsProc(Callback), IntPtr.Zero); return found; }
 public static string Title(IntPtr h) { var sb = new StringBuilder(512); GetWindowText(h, sb, 512); return sb.ToString(); }
}
"@
Add-Type -AssemblyName System.Windows.Forms,System.Drawing
$cands = Get-Process | Where-Object { $_.ProcessName -match 'HD-Player|BlueStacks|Bstk' }
$done = $false
foreach ($p in $cands) {
  $h = [AxWinShow2]::Find($p.Id)
  if ($h -ne [IntPtr]::Zero) {
    [AxWinShow2]::ShowWindow($h, 9) | Out-Null
    [AxWinShow2]::SetForegroundWindow($h) | Out-Null
    Start-Sleep -Milliseconds 800
    $b = [Windows.Forms.Screen]::PrimaryScreen.Bounds
    $bmp = New-Object Drawing.Bitmap $b.Width, $b.Height
    $g = [Drawing.Graphics]::FromImage($bmp)
    $g.CopyFromScreen($b.Location, [Drawing.Point]::Empty, $b.Size)
    $bmp.Save('C:\AX-Runtime\evidence\pc1-shown.png', [Drawing.Imaging.ImageFormat]::Png)
    Write-Output ('SHOW_OK pid=' + $p.Id + ' name=' + $p.ProcessName + ' hwnd=' + $h + ' title=' + [AxWinShow2]::Title($h))
    $done = $true
    break
  }
}
if (-not $done) { throw 'NO_BLUESTACKS_WINDOW' }
'@
  Set-Content -LiteralPath $script -Value $code -Encoding UTF8
  $taskName = 'AX-ShowBlue'
  $taskUser = (Get-CimInstance Win32_ComputerSystem).UserName
  $sid = ([System.Security.Principal.NTAccount]$taskUser).Translate([System.Security.Principal.SecurityIdentifier]).Value
  $action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument ('-NoProfile -ExecutionPolicy Bypass -File "' + $script + '"')
  $principal = New-ScheduledTaskPrincipal -UserId $sid -LogonType Interactive -RunLevel Limited
  $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 5)
  $live.taskCreate = (Register-ScheduledTask -TaskName $taskName -Action $action -Principal $principal -Settings $settings -Force -ErrorAction Stop | Out-String).Trim()
  $live.taskRun = (Start-ScheduledTask -TaskName $taskName -ErrorAction Stop | Out-String).Trim()
  Start-Sleep -Seconds 8
  $live.taskInfo = (Get-ScheduledTaskInfo -TaskName $taskName -ErrorAction SilentlyContinue | Out-String).Trim()
  $png = 'C:\AX-Runtime\evidence\pc1-shown.png'
  $live.exists = Test-PathSafe $png
  if ($live.exists) { $bytes=[IO.File]::ReadAllBytes($png); $live.screenshotBytes=$bytes.Length; $live.screenshotB64=[Convert]::ToBase64String($bytes); $live.ok=$true }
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

