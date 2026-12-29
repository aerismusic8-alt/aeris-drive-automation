# Runs inside the console session: list what is open, then photograph the screen.
#
# Written for the "what is PC1 actually showing?" question. It cannot run from a
# SYSTEM task (session 0 cannot see session 1 windows) — session1.ps1 starts it.

$root = 'C:\AX-Runtime\pc1-agent'
$out = Join-Path $root 'windows.txt'
$png = Join-Path $root 'screen.png'
$ErrorActionPreference = 'Continue'

$lines = @("NOW=$((Get-Date).ToUniversalTime().ToString('o'))",
           "USER=$env:USERNAME  SESSION=$([Diagnostics.Process]::GetCurrentProcess().SessionId)")

$lines += '--- windows (title per process) ---'
$n = 0
Get-Process | Where-Object { $_.MainWindowTitle } | Sort-Object ProcessName | ForEach-Object {
    $lines += ('{0,-26} pid={1,-6} "{2}"' -f $_.ProcessName, $_.Id, $_.MainWindowTitle)
    $n++
}
$lines += "windows=$n"

$lines += '--- top consumers ---'
Get-Process | Sort-Object WorkingSet64 -Descending | Select-Object -First 12 | ForEach-Object {
    $lines += ('mem {0,-24} pid={1,-6} {2,7:N0}MB' -f $_.ProcessName, $_.Id, ($_.WorkingSet64 / 1MB))
}

$lines | Set-Content -Path $out -Encoding UTF8

try {
    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing
    $box = [System.Windows.Forms.SystemInformation]::VirtualScreen
    $bmp = New-Object System.Drawing.Bitmap($box.Width, $box.Height)
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.CopyFromScreen($box.Left, $box.Top, 0, 0, $bmp.Size)
    $bmp.Save($png, [System.Drawing.Imaging.ImageFormat]::Png)
    $g.Dispose(); $bmp.Dispose()
    Add-Content -Path $out -Value ("screenshot={0}x{1} bytes={2}" -f $box.Width, $box.Height, (Get-Item $png).Length)
} catch {
    Add-Content -Path $out -Value ("screenshot=FAILED {0}" -f $_.Exception.Message)
}
