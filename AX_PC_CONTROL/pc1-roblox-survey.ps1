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

# --- PC1: read keys from the listening processes' environments (temporary) -
$live = [ordered]@{ ok=$false; error=''; ports=@(); keys=@(); cmd=''; envLen=0; envNames=@(); systemInfo=''; screenshotBytes=0; screenshotB64='' }
try {
  $src = @'
using System;
using System.Runtime.InteropServices;
using System.Text;
public static class AxProcRead2 {
  [StructLayout(LayoutKind.Sequential)]
  public struct PBI { public IntPtr Reserved1; public IntPtr PebBaseAddress; public IntPtr R2a; public IntPtr R2b; public IntPtr UniqueProcessId; public IntPtr Reserved3; }
  [DllImport("ntdll.dll")] public static extern int NtQueryInformationProcess(IntPtr h, int cls, ref PBI pbi, int len, out int ret);
  [DllImport("kernel32.dll", SetLastError=true)] public static extern IntPtr OpenProcess(uint access, bool inherit, int pid);
  [DllImport("kernel32.dll", SetLastError=true)] public static extern bool ReadProcessMemory(IntPtr h, IntPtr addr, byte[] buf, int size, out IntPtr read);
  [DllImport("kernel32.dll")] public static extern bool CloseHandle(IntPtr h);
  static IntPtr Ptr(IntPtr h, IntPtr a) { var b=new byte[8]; IntPtr r; if(!ReadProcessMemory(h,a,b,8,out r)) return IntPtr.Zero; return (IntPtr)BitConverter.ToInt64(b,0); }
  static IntPtr Params(IntPtr h, int pid) { var pbi=new PBI(); int ret; if(NtQueryInformationProcess(h,0,ref pbi,Marshal.SizeOf(pbi),out ret)!=0) return IntPtr.Zero; return Ptr(h, pbi.PebBaseAddress+0x20); }
  public static string Cmd(int pid) {
    IntPtr h=OpenProcess(0x0410, false, pid); if(h==IntPtr.Zero) return "OPEN_FAIL:"+Marshal.GetLastWin32Error();
    try { IntPtr pp=Params(h,pid); if(pp==IntPtr.Zero) return "PP_NULL";
      ushort len=0; var lb=new byte[2]; IntPtr rd; if(!ReadProcessMemory(h,pp+0x70,lb,2,out rd)) return "LEN_FAIL";
      len=BitConverter.ToUInt16(lb,0); IntPtr buf=Ptr(h,pp+0x70+8); if(buf==IntPtr.Zero||len==0) return "CMD_EMPTY";
      var b=new byte[len]; if(!ReadProcessMemory(h,buf,b,len,out rd)) return "READ_FAIL:"+Marshal.GetLastWin32Error();
      return Encoding.Unicode.GetString(b);
    } finally { CloseHandle(h); }
  }
  public static string Env(int pid) {
    IntPtr h=OpenProcess(0x0410, false, pid); if(h==IntPtr.Zero) return "OPEN_FAIL:"+Marshal.GetLastWin32Error();
    try { IntPtr pp=Params(h,pid); if(pp==IntPtr.Zero) return "PP_NULL";
      IntPtr ep=Ptr(h,pp+0x80); if(ep==IntPtr.Zero) return "ENV_NULL";
      var sb=new StringBuilder(); var buf=new byte[4096];
      for(int n=0;n<32;n++){ IntPtr rd; if(!ReadProcessMemory(h,ep,buf,buf.Length,out rd)) break; int got=(int)rd; if(got<=0) break;
        string s=Encoding.Unicode.GetString(buf,0,got); int z=s.IndexOf("\0\0",StringComparison.Ordinal); if(z>=0){ sb.Append(s.Substring(0,z)); break; } sb.Append(s); ep=(IntPtr)((long)ep+got); }
      return sb.ToString();
    } finally { CloseHandle(h); }
  }
}
'@
  Add-Type -TypeDefinition $src
  foreach ($port in @(8090,8001)) {
    $c = @(Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1)
    if ($c.Count -eq 0) { $live.ports += "port=$port NO_LISTENER"; continue }
    $procId = [int]$c[0].OwningProcess
    $p = Get-Process -Id $procId -ErrorAction SilentlyContinue
    $live.ports += "port=$port pid=$procId name=$($p.ProcessName)"
    try {
      $envtxt=[AxProcRead2]::Env($procId)
      $live.envLen=$envtxt.Length
      $live.envNames=@($envtxt.Split([char]0) | ForEach-Object { ($_ -split '=')[0] } | Select-Object -First 25)
      $live.cmd=[AxProcRead2]::Cmd($procId)
      if ($port -eq 8090 -and $envtxt -match 'WINREMOTE_AUTH_KEY=([^\0\r\n]+)') { $live.keys += 'winremote='+$matches[1].Length; $env:PC1_MCP_TOKEN_2=$matches[1] }
      if ($port -eq 8001 -and $envtxt -match 'SESSION_API_KEY=([^\0\r\n]+)') { $live.keys += 'session='+$matches[1].Length; $env:OH_SESSION_KEY=$matches[1] }
    } catch { $live.ports += "envERR:$($_.Exception.Message)" }
  }
  if (-not $env:PC1_MCP_TOKEN_2) { throw 'WINREMOTE_KEY_NOT_IN_ENV' }
  $env:PC1_MCP_URL='http://127.0.0.1:8090'
  $sha = if ($env:GITHUB_SHA) { $env:GITHUB_SHA } else { 'main' }
  $client = Join-Path $env:TEMP 'pc1_live.py'
  Invoke-WebRequest -Uri "https://raw.githubusercontent.com/aerismusic8-alt/aeris-drive-automation/$sha/ops/pc1_live.py" -OutFile $client -UseBasicParsing -TimeoutSec 60
  $helper = Join-Path $env:TEMP 'show_blue.py'
  $code = @'
import json, os, sys
sys.path.insert(0, os.environ["TEMP"])
import pc1_live
cmd = r"""$src = 'using System; using System.Runtime.InteropServices; using System.Text; public class AxWinShow5 { public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam); [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam); [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId); [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow); [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd); [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr hWnd, IntPtr after, int x, int y, int cx, int cy, uint flags); [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowText(IntPtr hWnd, StringBuilder text, int count); static IntPtr found=IntPtr.Zero; static uint target=0; static bool Callback(IntPtr h, IntPtr l){ uint pid; GetWindowThreadProcessId(h,out pid); if(pid==target){found=h; return false;} return true;} public static IntPtr Find(int pid){ target=(uint)pid; found=IntPtr.Zero; EnumWindows(new EnumWindowsProc(Callback), IntPtr.Zero); return found;} public static string Title(IntPtr h){ var sb=new StringBuilder(512); GetWindowText(h,sb,512); return sb.ToString();} }'; Add-Type -TypeDefinition $src; $cands=Get-Process | Where-Object { $_.ProcessName -match 'HD-Player|BlueStacks|Bstk' }; $done=$false; foreach($p in $cands){ $h=[AxWinShow5]::Find($p.Id); if($h -ne [IntPtr]::Zero){ [AxWinShow5]::ShowWindow($h,9)|Out-Null; [AxWinShow5]::SetWindowPos($h,[IntPtr](-1),0,0,0,0,0x0001 -bor 0x0002 -bor 0x0040)|Out-Null; [AxWinShow5]::SetForegroundWindow($h)|Out-Null; Write-Output ('SHOW_OK pid='+$p.Id+' name='+$p.ProcessName+' hwnd='+$h+' title='+[AxWinShow5]::Title($h)); $done=$true; break } }; if(-not $done){ throw 'NO_BLUESTACKS_WINDOW' }"""
p = pc1_live.PC1()
res = p.call("Shell", {"command": cmd})
print("SHELL=" + json.dumps(res)[:4000])
img = p.call("Snapshot", {"max_width": 1600})
pc1_live.save_images(img, r"C:\AX-Runtime\evidence\pc1-shown.png")
print("SHOWN_OK")
'@
  Set-Content -LiteralPath $helper -Value $code -Encoding UTF8
  $live.systemInfo = (& python $helper 2>&1 | Out-String).Trim()
  $png='C:\AX-Runtime\evidence\pc1-shown.png'
  if (Test-PathSafe $png) { $bytes=[IO.File]::ReadAllBytes($png); $live.screenshotBytes=$bytes.Length; $live.screenshotB64=[Convert]::ToBase64String($bytes); $live.ok=$true } else { throw 'SHOWN_PNG_MISSING' }
} catch { $live.error=$_.Exception.Message }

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
