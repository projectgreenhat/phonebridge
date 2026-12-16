# PhoneBridge — phone as USB mic + webcam, each switchable on its own

Phone app: Android 8+ (developed and tested on Android 10 / API 29, MIUI). PC app: Windows 10/11.
Mic-only use must never open the camera (heat, battery). Machine-specific notes: `CLAUDE.local.md` (gitignored).

## How work is run
Use the `project-orchestrator` skill for any multi-step task. The main session supervises; subagents in
`.claude/agents/` do the work at the cheapest capable model. Task ledger + decisions: `docs/tasks.md`. Build/test/release how-to: `docs/DEVELOPING.md`.
Architecture and protocol: `docs/ARCHITECTURE.md` (read before touching either side).

## Hard rules
- USB only. Phone sockets bind **127.0.0.1** and are reached through `adb forward`. No Wi-Fi, no internet, no telemetry, no analytics, no third-party SDKs on the phone.
- Camera opens only while the Camera switch is on; release it immediately when switched off.
- The wire protocol in `docs/ARCHITECTURE.md` is shared truth: change it there first, then both sides.
- Downloads only from official sources, checksum-verified (`.toolchain/` holds JDK, SDK, Gradle; gitignored).
- Never kill or reconfigure other programs the user runs without asking.
- Never commit secrets or personal data: tokens, logs, `pc/data/`, signing keys, device serials, user paths, IPs.

## Layout
- `setup.ps1` / `setup.cmd` one-step installer for users · `uninstall.ps1`
- `android/` Kotlin app (Gradle). Build: `scripts\build-android.ps1` → `android/app/build/outputs/apk/debug/app-debug.apk`
- `pc/` Python 3.12 tray app (`pc/phonebridge/`), venv at `pc/.venv`. Run: `scripts\run-pc.ps1`
- `scripts/` build, install, run helpers, `fetch-model.ps1` (background model, sha256-checked) · `docs/` architecture, tasks
- Android CLI: `.toolchain\android-sdk\cmdline-tools\latest\bin\android.exe` — always pass `--no-metrics`.
- adb: found by `pc/phonebridge/adb.py` (`%USERPROFILE%\platform-tools`, PATH, or winget's link).

## Known environment facts
- Other tools that bundle an old adb (e.g. 1.0.40) can restart the adb server and wipe forwards; the PC app re-creates them every 2 s.
- Xiaomi/MIUI blocks `adb install` unless "Install via USB" is enabled; fallback is `adb push` to /sdcard/Download and tap to install.
- Audio goes to VB-CABLE "CABLE Input"; call apps pick the "CABLE Output" microphone. Video goes to "OBS Virtual Camera".
