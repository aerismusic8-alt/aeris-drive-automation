# Keeps PC1 awake while nobody is at the keyboard.
#
# The machine is unattended now: K is on a phone, so there is no input to wake a
# sleeping box, and sleep takes the worker, the agent server and any running
# encode with it. SetThreadExecutionState needs no admin rights, unlike
# `powercfg /change`.

$lockPath = 'C:\AX-Runtime\pc1-agent\keepawake.lock'
try {
    $lock = [IO.File]::Open($lockPath, [IO.FileMode]::OpenOrCreate,
        [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
} catch {
    exit 0
}

$sig = '[DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint esFlags);'
$util = Add-Type -MemberDefinition $sig -Name PowerUtil -Namespace AX -PassThru
# ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED
$flags = 0x80000000 -bor 0x00000001 -bor 0x00000002

while ($true) {
    [void]$util::SetThreadExecutionState($flags)
    Start-Sleep -Seconds 50
}
