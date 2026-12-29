# Run a script inside the logged-in console session.
#
# The SYSTEM tasks live in session 0 and cannot see session 1: EnumWindows finds
# nothing, `Get-Process ... MainWindowTitle` is empty and `tasklist /v` prints
# N/A, so a screenshot or a window list taken from a task is blind. This borrows
# the console session's own token (WTSQueryUserToken, which SYSTEM holds
# SeTcbPrivilege for) and starts the script there.
#
#   powershell -File session1.ps1 -Script C:\AX-Runtime\pc1-agent\windows-capture.ps1

param(
    [Parameter(Mandatory = $true)][string]$Script,
    [int]$WaitSec = 90
)

$ErrorActionPreference = 'Stop'
if (-not (Test-Path $Script)) { Write-Host "RESULT=NO_SCRIPT $Script"; exit 4 }

Add-Type -Namespace AxS1 -Name Api -MemberDefinition @'
[StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
public struct STARTUPINFO {
  public int cb; public string lpReserved; public string lpDesktop; public string lpTitle;
  public int dwX, dwY, dwXSize, dwYSize, dwXCountChars, dwYCountChars, dwFillAttribute, dwFlags;
  public short wShowWindow, cbReserved2; public IntPtr lpReserved2, hStdInput, hStdOutput, hStdError;
}
[StructLayout(LayoutKind.Sequential)]
public struct PROCESS_INFORMATION { public IntPtr hProcess, hThread; public int dwProcessId, dwThreadId; }
[DllImport("kernel32.dll")] public static extern uint WTSGetActiveConsoleSessionId();
[DllImport("wtsapi32.dll", SetLastError = true)]
public static extern bool WTSQueryUserToken(uint sessionId, out System.IntPtr phToken);
[DllImport("advapi32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
public static extern bool CreateProcessAsUser(System.IntPtr hToken, string lpApplicationName,
  string lpCommandLine, System.IntPtr lpProcessAttributes, System.IntPtr lpThreadAttributes,
  bool bInheritHandles, uint dwCreationFlags, System.IntPtr lpEnvironment, string lpCurrentDirectory,
  ref STARTUPINFO lpStartupInfo, out PROCESS_INFORMATION lpProcessInformation);
'@

$sid = [AxS1.Api]::WTSGetActiveConsoleSessionId()
Write-Host "CONSOLE_SESSION=$sid"
if ($sid -eq 0xFFFFFFFF -or $sid -eq 0) { Write-Host 'RESULT=NO_CONSOLE_SESSION'; exit 2 }

$token = [IntPtr]::Zero
if (-not [AxS1.Api]::WTSQueryUserToken($sid, [ref]$token)) {
    Write-Host ('RESULT=NO_USER_TOKEN {0}' -f ([ComponentModel.Win32Exception]::new(
        [Runtime.InteropServices.Marshal]::GetLastWin32Error()).Message))
    exit 3
}

$si = [AxS1.Api+STARTUPINFO]::new()
$si.cb = [Runtime.InteropServices.Marshal]::SizeOf($si)
$si.lpDesktop = 'winsta0\default'
$pi = [AxS1.Api+PROCESS_INFORMATION]::new()

# The executable is named in full, twice. With a null lpApplicationName the
# lookup happens against the child's environment and the call fails with
# "The system cannot find the path specified" (measured 2026-12-29).
$exe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$cmdline = '"' + $exe + '" -NoProfile -ExecutionPolicy Bypass -File "' + $Script + '"'
Write-Host "EXE=$exe EXISTS=$(Test-Path $exe) CWD=$(Split-Path $Script) CWD_EXISTS=$(Test-Path (Split-Path $Script))"
$ok = [AxS1.Api]::CreateProcessAsUser($token, $exe, $cmdline, [IntPtr]::Zero, [IntPtr]::Zero,
    $false, 0x08000000, [IntPtr]::Zero, (Split-Path $Script), [ref]$si, [ref]$pi)
if (-not $ok) {
    Write-Host ('RESULT=SPAWN_FAILED {0}' -f ([ComponentModel.Win32Exception]::new(
        [Runtime.InteropServices.Marshal]::GetLastWin32Error()).Message))
    exit 5
}
Write-Host "SPAWNED pid=$($pi.dwProcessId) session=$sid"

try {
    $p = [Diagnostics.Process]::GetProcessById($pi.dwProcessId)
    if (-not $p.WaitForExit($WaitSec * 1000)) { Write-Host "NOTE=still running after ${WaitSec}s" }
    else { Write-Host "CHILD_EXIT=$($p.ExitCode)" }
} catch { Write-Host "CHILD_GONE $($_.Exception.Message)" }
Write-Host 'RESULT=OK'
