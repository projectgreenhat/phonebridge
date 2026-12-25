<#
PhoneBridge setup: installs everything needed on a Windows 10/11 PC and puts the app on your phone.

Run it either way:
  * Double-click setup.cmd in a downloaded copy of the repository, or
  * In PowerShell:  irm https://raw.githubusercontent.com/projectgreenhat/phonebridge/main/setup.ps1 | iex

It is safe to run again (to update, or to retry the phone step): finished steps are skipped.

What it installs, all from the official publishers:
  Python 3.12 (winget, python.org) - Android platform-tools / adb (winget, Google) - OBS Studio for its
  virtual camera (winget, OBS Project) - VB-CABLE virtual audio cable (vb-audio.com, Authenticode signature
  checked) - Python packages (PyPI, pinned versions) - MediaPipe selfie model (Google, SHA-256 checked).
Nothing is sent anywhere; PhoneBridge itself works only over the USB cable.
#>
[CmdletBinding()]
param(
    [switch]$NoStartup,   # don't start PhoneBridge when Windows starts
    [switch]$PhoneOnly    # only (re)install the phone app
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'   # Invoke-WebRequest is very slow with the progress bar
$Repo = 'projectgreenhat/phonebridge'
$InstallDir = Join-Path $env:LOCALAPPDATA 'PhoneBridge'

function Step($t) { Write-Host "`n==> $t" -ForegroundColor Cyan }
function Ok($t)   { Write-Host "    $t" -ForegroundColor Green }
function Note($t) { Write-Host "    $t" -ForegroundColor Yellow }
function Fail($t) { Write-Host "`n$t" -ForegroundColor Red; throw $t }

function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
}

function Winget-Install($id, $what) {
    $ErrorActionPreference = 'Continue'  # external tools write normal messages to stderr
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        Fail "winget is missing. Install 'App Installer' from the Microsoft Store, then run this setup again."
    }
    Write-Host "    Installing $what (winget $id)..."
    winget install --id $id -e --silent --accept-package-agreements --accept-source-agreements --disable-interactivity | Out-Null
    if ($LASTEXITCODE -ne 0 -and $LASTEXITCODE -ne -1978335189) {  # -1978335189 = already installed
        Fail "Installing $what failed (winget exit code $LASTEXITCODE)."
    }
    Refresh-Path
}

# ---------------------------------------------------------------------------------------------
# 1. Get the app files: this checkout if we run from one, otherwise the latest release.
# ---------------------------------------------------------------------------------------------
function Get-AppDir {
    if ($PSScriptRoot -and (Test-Path (Join-Path $PSScriptRoot 'pc\phonebridge\__main__.py'))) {
        Ok "Using this folder: $PSScriptRoot"
        return $PSScriptRoot
    }
    $rel = Invoke-RestMethod "https://api.github.com/repos/$Repo/releases/latest" -Headers @{ 'User-Agent' = 'phonebridge-setup' }
    $app = Join-Path $InstallDir 'app'
    $marker = Join-Path $app '.release'
    if ((Test-Path $marker) -and (Get-Content $marker -Raw).Trim() -eq $rel.tag_name) {
        Ok "PhoneBridge $($rel.tag_name) is already downloaded."
        return $app
    }
    Write-Host "    Downloading PhoneBridge $($rel.tag_name)..."
    $tmp = Join-Path $env:TEMP ("pb-" + [guid]::NewGuid())
    New-Item -ItemType Directory $tmp | Out-Null
    Invoke-WebRequest $rel.zipball_url -OutFile "$tmp\src.zip" -UseBasicParsing -Headers @{ 'User-Agent' = 'phonebridge-setup' }
    Expand-Archive "$tmp\src.zip" "$tmp\x"
    $src = (Get-ChildItem "$tmp\x" -Directory | Select-Object -First 1).FullName
    New-Item -ItemType Directory -Force $app | Out-Null
    # Update in place, keeping the user's settings (pc\data) and the Python environment (pc\.venv).
    robocopy $src $app /E /XD (Join-Path $src 'pc\data') /NFL /NDL /NJH /NJS /NP | Out-Null
    Set-Content $marker $rel.tag_name
    Remove-Item -Recurse -Force $tmp
    Ok "Installed to $app"
    return $app
}

# ---------------------------------------------------------------------------------------------
# Prerequisites
# ---------------------------------------------------------------------------------------------
function Find-Python {
    $ErrorActionPreference = 'Continue'  # external tools write normal messages to stderr
    foreach ($c in @((Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'),
                     (Join-Path $env:ProgramFiles 'Python312\python.exe'))) {
        if (Test-Path $c) { return $c }
    }
    if (Get-Command py -ErrorAction SilentlyContinue) {
        $p = (& py -3.12 -c "import sys; print(sys.executable)" 2>$null)
        if ($LASTEXITCODE -eq 0 -and $p) { return $p.Trim() }
    }
    return $null
}

function Find-Adb {
    foreach ($c in @((Join-Path $env:USERPROFILE 'platform-tools\adb.exe'),
                     (Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Links\adb.exe'))) {
        if (Test-Path $c) { return $c }
    }
    $g = Get-Command adb -ErrorAction SilentlyContinue
    if ($g) { return $g.Source }
    $pkg = Get-ChildItem (Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Packages') -Filter adb.exe -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($pkg) { return $pkg.FullName }
    return $null
}

function Install-Prereqs {
    Step "Python 3.12"
    $py = Find-Python
    if (-not $py) { Winget-Install 'Python.Python.3.12' 'Python 3.12'; $py = Find-Python }
    if (-not $py) { Fail "Python 3.12 was installed but can't be found. Restart the PC and run setup again." }
    Ok $py

    Step "Android platform-tools (adb)"
    $adb = Find-Adb
    if (-not $adb) { Winget-Install 'Google.PlatformTools' 'Android platform-tools'; $adb = Find-Adb }
    if (-not $adb) { Fail "adb was installed but can't be found. Restart the PC and run setup again." }
    Ok $adb

    Step "OBS Studio (provides the 'OBS Virtual Camera' device)"
    if (Test-Path (Join-Path $env:ProgramFiles 'obs-studio\bin\64bit\obs64.exe')) { Ok "Already installed." }
    else { Winget-Install 'OBSProject.OBSStudio' 'OBS Studio'; Ok "Installed. You never need to open OBS itself." }

    Step "VB-CABLE (virtual microphone)"
    $cable = Get-CimInstance Win32_SoundDevice -ErrorAction SilentlyContinue | Where-Object { $_.Name -match 'VB-Audio Virtual Cable' }
    if ($cable) { Ok "Already installed." } else { Install-VbCable }
    return @{ Python = $py; Adb = $adb }
}

function Install-VbCable {
    $page = Invoke-WebRequest 'https://vb-audio.com/Cable/' -UseBasicParsing
    $url = $page.Links.href | Where-Object { $_ -match '^https://download\.vb-audio\.com/Download_CABLE/VBCABLE_Driver_Pack\d+\.zip$' } | Select-Object -First 1
    if (-not $url) { Fail "Couldn't find the VB-CABLE download. Install it by hand from https://vb-audio.com/Cable/ and run setup again." }
    $tmp = Join-Path $env:TEMP ("pb-vbc-" + [guid]::NewGuid())
    New-Item -ItemType Directory $tmp | Out-Null
    Invoke-WebRequest $url -OutFile "$tmp\pack.zip" -UseBasicParsing
    Expand-Archive "$tmp\pack.zip" "$tmp\x"
    $exe = Join-Path "$tmp\x" 'VBCABLE_Setup_x64.exe'
    $sig = Get-AuthenticodeSignature $exe
    if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -notmatch 'BUREL VINCENT') {
        Remove-Item -Recurse -Force $tmp
        Fail "The VB-CABLE installer's signature didn't check out ($($sig.Status)). Not installing it."
    }
    Note "Windows will ask for permission to install the VB-CABLE audio driver: click Yes."
    Start-Process $exe -ArgumentList '-i', '-h' -Verb RunAs -Wait
    Remove-Item -Recurse -Force $tmp
    Ok "Installed. If 'CABLE Output' doesn't appear as a microphone, restart the PC once."
}

# ---------------------------------------------------------------------------------------------
# PC app
# ---------------------------------------------------------------------------------------------
function Install-PcApp($app, $py) {
    $ErrorActionPreference = 'Continue'  # external tools write normal messages to stderr
    Step "PhoneBridge PC app (Python packages)"
    $pc = Join-Path $app 'pc'
    $venvPy = Join-Path $pc '.venv\Scripts\python.exe'
    if (-not (Test-Path $venvPy)) { & $py -m venv (Join-Path $pc '.venv'); if ($LASTEXITCODE) { Fail "Couldn't create the Python environment." } }
    & $venvPy -m pip install --disable-pip-version-check -q -r (Join-Path $pc 'requirements.txt')
    if ($LASTEXITCODE) { Fail "Installing Python packages failed (see the messages above)." }
    Ok "Packages installed."

    Step "Background-effects model (Google MediaPipe, SHA-256 checked)"
    & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $app 'scripts\fetch-model.ps1')
    if ($LASTEXITCODE) { Note "Model download failed: everything works except background effects. Run setup again later." }
}

function Install-Shortcuts($app) {
    Step "Shortcuts"
    $pc = Join-Path $app 'pc'
    $target = Join-Path $pc '.venv\Scripts\pythonw.exe'
    $sh = New-Object -ComObject WScript.Shell
    $startup = [Environment]::GetFolderPath('Startup')
    $places = @([Environment]::GetFolderPath('Programs'), [Environment]::GetFolderPath('Desktop'))
    if (-not $NoStartup) { $places += $startup }
    foreach ($dir in $places) {
        $l = $sh.CreateShortcut((Join-Path $dir 'PhoneBridge.lnk'))
        $l.TargetPath = $target; $l.WorkingDirectory = $pc
        $l.Arguments = if ($dir -eq $startup) { '-m phonebridge' } else { '-m phonebridge --show' }  # at login: tray only
        $l.IconLocation = Join-Path $pc 'phonebridge\icon.ico'
        $l.Description = 'Phone as USB webcam and microphone'
        $l.Save()
    }
    Ok "Desktop and Start menu: PhoneBridge$(if (-not $NoStartup) { ' (also starts with Windows)' })"
}

# ---------------------------------------------------------------------------------------------
# Phone app
# ---------------------------------------------------------------------------------------------
function Get-Apk($app) {
    $local = Join-Path $app 'android\app\build\outputs\apk\release\app-release.apk'
    if (Test-Path $local) { return $local }
    $rel = Invoke-RestMethod "https://api.github.com/repos/$Repo/releases/latest" -Headers @{ 'User-Agent' = 'phonebridge-setup' }
    $asset = $rel.assets | Where-Object name -eq 'PhoneBridge.apk'
    $sums = $rel.assets | Where-Object name -eq 'SHA256SUMS.txt'
    if (-not $asset) { Fail "The latest release has no PhoneBridge.apk." }
    $apk = Join-Path $InstallDir 'PhoneBridge.apk'
    New-Item -ItemType Directory -Force $InstallDir | Out-Null
    Invoke-WebRequest $asset.browser_download_url -OutFile $apk -UseBasicParsing
    if ($sums) {
        $sumFile = Join-Path $InstallDir 'SHA256SUMS.txt'   # GitHub serves it as binary: save it, then read it
        Invoke-WebRequest $sums.browser_download_url -OutFile $sumFile -UseBasicParsing
        $line = Get-Content $sumFile | Where-Object { $_ -match 'PhoneBridge\.apk' } | Select-Object -First 1
        Remove-Item $sumFile
        if (-not $line) { Remove-Item $apk; Fail "SHA256SUMS.txt has no entry for PhoneBridge.apk. Not installing it." }
        $want = $line.Split(' ')[0]
        if ((Get-FileHash $apk).Hash -ne $want.ToUpper()) { Remove-Item $apk; Fail "The downloaded APK's checksum doesn't match. Not installing it." }
    }
    return $apk
}

function Install-PhoneApp($app, $adb) {
    $ErrorActionPreference = 'Continue'  # external tools write normal messages to stderr
    Step "Phone app"
    $state = (& $adb get-state 2>$null)
    if ($state -ne 'device') {
        $list = (& $adb devices) -join "`n"
        if ($list -match 'unauthorized') {
            Note "Your phone is asking 'Allow USB debugging?'. Tick 'Always allow' and tap Allow, then run setup again."
        } else {
            Note "No phone found. On the phone:"
            Note "  1. Settings > About phone > tap 'Build number' 7 times (turns on Developer options)."
            Note "  2. Settings > (System >) Developer options > turn on 'USB debugging'."
            Note "  3. Connect the USB cable, allow the prompt on the phone, then run setup again."
        }
        return $false
    }
    $apk = Get-Apk $app
    Write-Host "    Installing the app on the phone (accept any prompt on the phone)..."
    $out = (& $adb install -r $apk 2>&1) -join "`n"
    if ($out -match 'Success') { Ok "Installed on the phone." }
    elseif ($out -match 'UPDATE_INCOMPATIBLE|signatures do not match') {
        Note "An older PhoneBridge with a different signature is on the phone. Uninstall it on the phone, then run setup again."
        return $false
    } elseif ($out -match 'USER_RESTRICTED') {
        & $adb push $apk /sdcard/Download/PhoneBridge.apk | Out-Null
        Note "This phone blocks installs over USB (common on Xiaomi/MIUI). The app was copied to the phone instead:"
        Note "  open Files > Downloads > PhoneBridge.apk and tap Install."
        Note "  (Or turn on 'Install via USB' in Developer options and run setup again.)"
    } else { Note "Install failed: $out"; return $false }
    Note "On the phone, open PhoneBridge once and allow Microphone and Camera."
    return $true
}

# ---------------------------------------------------------------------------------------------
Write-Host "PhoneBridge setup" -ForegroundColor White
if ([Environment]::OSVersion.Version.Major -lt 10 -or -not [Environment]::Is64BitOperatingSystem) { Fail "PhoneBridge needs 64-bit Windows 10 or 11." }

Step "PhoneBridge files"
$app = Get-AppDir
if ($PhoneOnly) {
    $adb = Find-Adb; if (-not $adb) { Fail "adb isn't installed yet: run setup without -PhoneOnly first." }
    Install-PhoneApp $app $adb | Out-Null
    return
}
$tools = Install-Prereqs
Install-PcApp $app $tools.Python
Install-Shortcuts $app
$phoneOk = Install-PhoneApp $app $tools.Adb

Step "Starting PhoneBridge"
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" | Where-Object { $_.CommandLine -match '-m phonebridge' } | ForEach-Object { Stop-Process -Id $_.ProcessId -ErrorAction SilentlyContinue }
Start-Process (Join-Path $app 'pc\.venv\Scripts\pythonw.exe') -ArgumentList '-m', 'phonebridge' -WorkingDirectory (Join-Path $app 'pc')
Ok "PhoneBridge is in the system tray (bottom-right, maybe under ^). Left-click it to open the window."

Write-Host "`nDone." -ForegroundColor Green
Write-Host "In Meet, Zoom, Teams etc. choose:  Camera = 'OBS Virtual Camera'   Microphone = 'CABLE Output (VB-Audio Virtual Cable)'"
if (-not $phoneOk) { Write-Host "The phone step isn't finished: follow the yellow notes above, then run setup again." -ForegroundColor Yellow }
