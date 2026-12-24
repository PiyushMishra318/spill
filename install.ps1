# Build first (cargo build --release), then run this to install Spill and start it at sign-in.
$here = $PSScriptRoot
$run = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
Stop-Process -Name spill, dual-ambient -ErrorAction Ignore -Confirm:$false
Start-Sleep 1
New-Item -ItemType Directory -Force "$here\dist" | Out-Null
Copy-Item "$here\target\release\spill.exe" "$here\dist\spill.exe" -Force
Remove-ItemProperty $run -Name dual-ambient -ErrorAction Ignore
Set-ItemProperty $run -Name Spill -Value "`"$here\dist\spill.exe`" --tray"
Start-Process "$here\dist\spill.exe" -ArgumentList '--tray'
