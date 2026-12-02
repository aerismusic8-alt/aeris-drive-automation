$ErrorActionPreference='Continue'
$log='C:\AX-Runtime\relay-console.log'
$cmdfile='C:\AX-Runtime\relay-cmd.txt'
$done='C:\AX-Runtime\relay-console.done'
Remove-Item $log,$done,$cmdfile -ErrorAction SilentlyContinue
function W($m){ "$(Get-Date -Format o) $m" | Out-File -FilePath $log -Append -Encoding utf8 }
try {
  $sp = New-Object System.IO.Ports.SerialPort COM3,115200,None,8,One
  $sp.ReadTimeout=2000
  $sp.Open()
  W 'port open'
  $last=''
  $sw=[Diagnostics.Stopwatch]::StartNew()
  while ($sw.Elapsed.TotalSeconds -lt 1800) {
    if (Test-Path $cmdfile) {
      $c = (Get-Content $cmdfile -Raw -ErrorAction SilentlyContinue)
      if ($c) { $c = $c.Trim() }
      if ($c -and $c -ne $last) {
        $sp.WriteLine($c)
        W ('>> ' + $c)
        $last = $c
        Remove-Item $cmdfile -ErrorAction SilentlyContinue
      }
    }
    try { while ($sp.BytesToRead -gt 0) { $l=$sp.ReadLine(); W ('<< ' + $l.Trim()) } } catch {}
    Start-Sleep -Milliseconds 150
  }
  $sp.Close()
  W 'port closed'
  'OK' | Set-Content $done
} catch { W ('error: ' + $_.Exception.Message); 'FAIL' | Set-Content $done }
