# Starts the PhoneBridge tray app (no console window). Pass -Headless to watch logs in this console instead.
param([switch]$Headless)
$pc = Join-Path (Split-Path $PSScriptRoot -Parent) 'pc'
if ($Headless) {
    & (Join-Path $pc '.venv\Scripts\python.exe') -m phonebridge --headless
} else {
    Start-Process (Join-Path $pc '.venv\Scripts\pythonw.exe') -ArgumentList '-m', 'phonebridge' -WorkingDirectory $pc
}
