<#
Removes PhoneBridge: stops it, deletes its shortcuts and its downloaded copy, and (if the phone is connected)
the phone app. Python, adb, OBS Studio and VB-CABLE stay installed because other programs may use them;
remove them from Windows Settings > Apps if you don't need them.
#>
$ErrorActionPreference = 'Continue'
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" | Where-Object { $_.CommandLine -match '-m phonebridge' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -ErrorAction SilentlyContinue }
foreach ($d in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'), [Environment]::GetFolderPath('Startup'))) {
    Remove-Item (Join-Path $d 'PhoneBridge.lnk') -ErrorAction SilentlyContinue
}
$dir = Join-Path $env:LOCALAPPDATA 'PhoneBridge'
if (Test-Path $dir) { Remove-Item -Recurse -Force $dir; "Removed $dir" }
$adb = @((Join-Path $env:USERPROFILE 'platform-tools\adb.exe'), (Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Links\adb.exe')) |
    Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $adb) { $adb = (Get-Command adb -ErrorAction SilentlyContinue).Source }
if ($adb -and (& $adb get-state 2>$null) -eq 'device') {
    & $adb shell am stopservice -n dev.phonebridge/.BridgeService 2>$null | Out-Null
    & $adb uninstall dev.phonebridge
} else { "Phone not connected: uninstall the PhoneBridge app on the phone yourself if you want." }
"PhoneBridge removed."
