# Builds the APK with the project-local toolchain (.toolchain/, see docs/DEVELOPING.md).
# -Release: signed release APK. The signing key is kept OUTSIDE the repo in %USERPROFILE%\.phonebridge-signing
# (created on first use; back it up: losing it means users must uninstall before updating).
param([switch]$Release)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$tc = Join-Path $root '.toolchain'
if (Test-Path (Join-Path $tc "jdk17")) { $env:JAVA_HOME = Join-Path $tc "jdk17" }
if (Test-Path (Join-Path $tc "android-sdk")) { $env:ANDROID_HOME = Join-Path $tc "android-sdk" }
$env:GRADLE_USER_HOME = Join-Path $tc 'gradle-home'
$android = Join-Path $root 'android'
"sdk.dir=$($env:ANDROID_HOME -replace '\\','\\\\')" | Set-Content (Join-Path $android 'local.properties') -Encoding ascii

Push-Location $android
try {
    if (-not (Test-Path 'gradlew.bat')) {
        & (Join-Path $tc 'gradle\bin\gradle.bat') wrapper --gradle-version 8.10.2 --no-daemon -q
    }
    if ($Release) {
        $sd = Join-Path $env:USERPROFILE '.phonebridge-signing'
        $ks = Join-Path $sd 'release.jks'; $pf = Join-Path $sd 'password.txt'
        if (-not (Test-Path $ks)) {
            New-Item -ItemType Directory -Force $sd | Out-Null
            $pw = -join ((48..57) + (65..90) + (97..122) | Get-Random -Count 32 | ForEach-Object { [char]$_ })
            Set-Content $pf $pw -NoNewline -Encoding ascii
            $ErrorActionPreference = 'Continue'  # keytool reports progress on stderr
            & (Join-Path $env:JAVA_HOME 'bin\keytool.exe') -genkeypair -keystore $ks -alias phonebridge -keyalg RSA -keysize 4096 `
                -validity 10000 -storepass $pw -keypass $pw -dname "CN=PhoneBridge" 2>&1 | Out-Null
            $ErrorActionPreference = 'Stop'
            if ($LASTEXITCODE -ne 0) { throw "keytool failed" }
            "Created signing key in $sd - back this folder up."
        }
        $env:PB_KEYSTORE = $ks; $env:PB_KEYSTORE_PASS = (Get-Content $pf -Raw)
        & .\gradlew.bat assembleRelease --no-daemon -q --console=plain
        if ($LASTEXITCODE -ne 0) { throw "gradle failed ($LASTEXITCODE)" }
        Remove-Item Env:PB_KEYSTORE, Env:PB_KEYSTORE_PASS
        $apk = Join-Path $android 'app\build\outputs\apk\release\app-release.apk'
    } else {
        & .\gradlew.bat assembleDebug --no-daemon -q --console=plain
        if ($LASTEXITCODE -ne 0) { throw "gradle failed ($LASTEXITCODE)" }
        $apk = Join-Path $android 'app\build\outputs\apk\debug\app-debug.apk'
    }
    "APK: $apk ({0:N1} MB)" -f ((Get-Item $apk).Length / 1MB)
} finally { Pop-Location }
