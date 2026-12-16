# Developing PhoneBridge

Read [ARCHITECTURE.md](ARCHITECTURE.md) first: it holds the wire protocol both sides implement.

## Layout
```
android/    Kotlin phone app (no third-party dependencies)
pc/         Python 3.12 PC app: phonebridge/ (package), tests/, requirements.txt
scripts/    build-android.ps1, run-pc.ps1, fetch-model.ps1
setup.ps1   end-user installer (also works from a checkout)
docs/       ARCHITECTURE.md, DEVELOPING.md, tasks.md (task ledger + decisions)
```

## PC app
```powershell
py -3.12 -m venv pc\.venv
pc\.venv\Scripts\python -m pip install -r pc\requirements.txt
scripts\fetch-model.ps1            # background-effects model, SHA-256 checked
scripts\run-pc.ps1 -Headless       # console + logs; without -Headless it starts the tray app
pc\.venv\Scripts\python -m pytest pc\tests -q
```
Or just run `setup.ps1` from the checkout: it does all of the above and uses the checkout in place.

Device tests (need a phone with the app, and the tray app stopped):
`pc\tests\device_features.py <out_dir>` (exercises every control and saves processed frames) and
`pc\tests\device_vcam_toggle.py` (a viewer stays on the virtual camera through camera off/on).

## Phone app
`scripts\build-android.ps1` builds with a project-local toolchain in `.toolchain\` (gitignored):
`jdk17\` (Temurin 17), `android-sdk\` (platforms;android-34, build-tools;34.0.0), `gradle\` (8.10.2).
Download them from the official sites and check their published checksums. If you already have Android Studio,
point `.toolchain\jdk17` and `.toolchain\android-sdk` at its JDK and SDK (directory junctions work).

```powershell
scripts\build-android.ps1            # debug APK: android\app\build\outputs\apk\debug\app-debug.apk
scripts\build-android.ps1 -Release   # signed release APK (see below)
adb install -r android\app\build\outputs\apk\debug\app-debug.apk
adb logcat -s PhoneBridge
```
Debug and release builds are signed with different keys: switching a phone between them needs an uninstall first.

## Releasing
1. Bump `versionCode` / `versionName` in `android/app/build.gradle.kts`.
2. `scripts\build-android.ps1 -Release`. The signing key is created on first use in `%USERPROFILE%\.phonebridge-signing\`,
   **outside the repository**. Back that folder up: without it, users can't update in place.
3. Create the GitHub release with two assets, which `setup.ps1` downloads and checks:
   ```powershell
   Copy-Item android\app\build\outputs\apk\release\app-release.apk $env:TEMP\PhoneBridge.apk
   "$((Get-FileHash $env:TEMP\PhoneBridge.apk).Hash.ToLower())  PhoneBridge.apk" | Set-Content $env:TEMP\SHA256SUMS.txt -Encoding ascii
   gh release create vX.Y.Z $env:TEMP\PhoneBridge.apk $env:TEMP\SHA256SUMS.txt --title "PhoneBridge X.Y.Z" --notes "..."
   ```

## Privacy rules for contributors
Never commit `pc/data/` (contains the connection key, logs and test frames), signing keys, APKs, device serial numbers,
personal paths or IP addresses. `.gitignore` covers the usual ones; check `git status` before committing.
To keep your email out of public commits, use your GitHub noreply address:
`git config user.email "<id>+<username>@users.noreply.github.com"`.

## Claude Code
`CLAUDE.md` and `.claude/` set the project up for Claude Code: a `project-orchestrator` skill and three model-tiered
subagents (android-builder, pc-builder, qa-checker). Third-party skills it can use are listed in `.claude/skills/SOURCES.md`.
Put machine-specific notes in `CLAUDE.local.md` (gitignored).
