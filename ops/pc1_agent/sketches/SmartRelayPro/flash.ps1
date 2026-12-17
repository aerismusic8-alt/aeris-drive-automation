$ErrorActionPreference = 'Continue'
# Flash SmartRelayPro and prove it booted, in one run on PC1.
#
#   powershell -NoProfile -File C:\Users\User\Documents\Arduino\SmartRelayPro\flash.ps1
#
# Compile does not need the board; the upload does, on COM3 (CP210x). The log is
# left at C:\AX-Runtime\relaypro-flash.log so the result survives the job reply.
$env:USERPROFILE = 'C:\Users\User'
$env:HOME = 'C:\Users\User'
$env:HOMEDRIVE = 'C:'
$env:HOMEPATH = '\Users\User'
$env:APPDATA = 'C:\Users\User\AppData\Roaming'
$env:LOCALAPPDATA = 'C:\Users\User\AppData\Local'

$log = 'C:\AX-Runtime\relaypro-flash.log'
$cli = 'C:\Program Files\Arduino IDE\resources\app\lib\backend\resources\arduino-cli.exe'
$cfg = 'C:\Users\User\.arduinoIDE\arduino-cli.yaml'
$sk = 'C:\Users\User\Documents\Arduino\SmartRelayPro'
$build = 'C:\AX-Runtime\build-relay'

New-Item -ItemType Directory -Force -Path C:\AX-Runtime | Out-Null
Remove-Item $log -ErrorAction SilentlyContinue
function W($m) { "$(Get-Date -Format o) $m" | Out-File -FilePath $log -Append -Encoding utf8 }

$ports = [System.IO.Ports.SerialPort]::getportnames()
W ("ports: " + ($ports -join ","))
if ($ports -notcontains 'COM3') { W 'FAIL-no-com3'; Get-Content $log; exit 1 }

W 'compile start'
& $cli compile --fqbn esp32:esp32:esp32 --config-file $cfg --build-path $build $sk *>&1 |
    Out-File -FilePath $log -Append -Encoding utf8
W ("compile rc=" + $LASTEXITCODE)
if ($LASTEXITCODE -ne 0) { W 'FAIL-compile'; Get-Content $log; exit 1 }

W 'upload start'
& $cli upload -p COM3 --fqbn esp32:esp32:esp32 --config-file $cfg --input-dir $build $sk *>&1 |
    Out-File -FilePath $log -Append -Encoding utf8
W ("upload rc=" + $LASTEXITCODE)

# Hold the port briefly and print what the board says, so "upload rc=0" is not
# the only evidence: the boot banner proves the new firmware is what is running.
try {
    $sp = New-Object System.IO.Ports.SerialPort COM3, 115200, None, 8, One
    $sp.ReadTimeout = 3000
    $sp.Open()
    $sw = [Diagnostics.Stopwatch]::StartNew()
    while ($sw.Elapsed.TotalSeconds -lt 20) {
        try { $l = $sp.ReadLine(); W ('SER ' + $l.Trim()) } catch { }
    }
    $sp.Close()
} catch { W ('serial error: ' + $_.Exception.Message) }

Get-Content $log
