$ErrorActionPreference = 'Continue'
# Flash SmartRelayThermo and immediately print what the sensor says.
# One run on PC1 is enough: compile, upload, then hold COM3 and echo every line
# the board sends for 25 s, so the temperature and the detected sensor model are
# both in the log.
$env:USERPROFILE = 'C:\Users\User'
$env:HOME = 'C:\Users\User'
$env:HOMEDRIVE = 'C:'
$env:HOMEPATH = '\Users\User'
$env:APPDATA = 'C:\Users\User\AppData\Roaming'
$env:LOCALAPPDATA = 'C:\Users\User\AppData\Local'

$log = 'C:\AX-Runtime\relay-run.log'
$done = 'C:\AX-Runtime\relay-run.done'
$cli = 'C:\Program Files\Arduino IDE\resources\app\lib\backend\resources\arduino-cli.exe'
$cfg = 'C:\Users\User\.arduinoIDE\arduino-cli.yaml'
$sk = 'C:\Users\User\Documents\Arduino\SmartRelayThermo'

Remove-Item $log, $done -ErrorAction SilentlyContinue
function W($m) { "$(Get-Date -Format o) $m" | Out-File -FilePath $log -Append -Encoding utf8 }

W 'compile start'
& $cli compile --fqbn esp32:esp32:esp32 --config-file $cfg --build-path C:\AX-Runtime\build-thermo $sk *>&1 |
    Out-File -FilePath $log -Append -Encoding utf8
W ("compile rc=" + $LASTEXITCODE)
if ($LASTEXITCODE -ne 0) { 'FAIL-compile' | Set-Content $done; exit 1 }

W 'upload start'
& $cli upload -p COM3 --fqbn esp32:esp32:esp32 --config-file $cfg --input-dir C:\AX-Runtime\build-thermo $sk *>&1 |
    Out-File -FilePath $log -Append -Encoding utf8
W ("upload rc=" + $LASTEXITCODE)

try {
    $sp = New-Object System.IO.Ports.SerialPort COM3, 115200, None, 8, One
    $sp.ReadTimeout = 3000
    $sp.Open()
    W 'serial open'
    $sw = [Diagnostics.Stopwatch]::StartNew()
    while ($sw.Elapsed.TotalSeconds -lt 25) {
        try { $l = $sp.ReadLine(); W ('SER ' + $l.Trim()) } catch { }
    }
    $sp.Close()
    W 'serial closed'
    'OK' | Set-Content $done
} catch {
    W ('serial error: ' + $_.Exception.Message)
    'FAIL-serial' | Set-Content $done
}
