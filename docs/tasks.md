# Task ledger

| id | goal | owner | model | files | done when | status |
|---|---|---|---|---|---|---|
| T0 | Toolchain: JDK17, Android SDK 34, Gradle 8.10.2 in .toolchain | supervisor | opus | .toolchain/, scripts/ | `scripts\build-android.ps1` builds | done 2026-12-17 |
| T1 | Android app: service + mic streamer + control server + UI | supervisor | opus | android/** | APK builds; mic audio reaches PC | done 2026-12-17 |
| T2 | Android camera streamer (Camera2 → H.264) | supervisor | opus | android/** | PC receives decodable frames | done 2026-12-17 |
| T3 | PC: adb watchdog, control, audio sink to CABLE Input, tray | supervisor | opus | pc/** | voice heard on CABLE Output | done 2026-12-17 |
| T4 | PC: video sink → virtual camera (OBS virtual cam) | supervisor | opus | pc/** | camera visible in Chrome/Meet | done 2026-12-17 |
| T5 | Install on phone, autostart on PC, end-to-end test | supervisor | opus | scripts/** | mic-only + mic+cam both work 1h+ | done 2026-12-17 (autostart via setup.ps1); 1h soak pending |

## Decisions log
- 2026-12-16 Phone is server on 127.0.0.1 + `adb forward` (USB only, works with Wi-Fi off).
- 2026-12-16 Android 10 rules out scrcpy camera/mic (needs 11/12+); custom app chosen.
- 2026-12-16 Virtual camera via OBS Studio virtual camera + pyvirtualcam. Unity Capture rejected: unsigned, unmaintained DLL injected into every camera app.
- 2026-12-16 Phone-side sockets require a PC token (any phone app can reach 127.0.0.1). PC starts the service over adb with the token.
- 2026-12-16 Third-party "orchestrator/memory/token" skills reviewed; not installed (unverified, adds context weight). Using built-in subagents + file memory.
- 2026-12-16 First build done by the supervisor directly: protocol and both sides are tightly coupled; subagents used for later, well-specified tasks.
- 2026-12-17 Verified on device: mic → CABLE Output (peak 0.18), camera 30 fps → OBS Virtual Camera (frame grabbed), camera released on switch-off (dumpsys media.camera DISCONNECT).
- 2026-12-17 Bugs fixed in first run: PC read timeout (pings now on own thread), jitter buffer double-counting, decoder now waits for SPS/PPS + keyframe.

- 2026-12-17 Virtual camera now stays open all the time (black while phone cam off). Verified with tests/device_vcam_toggle.py: a viewer kept one connection through on→off→on (brightness 138 → 0 → 138).
- 2026-12-17 Reconnect sync: on reconnect, "on" at the phone is kept (phone resets to off on PC drop, so its "off" means reset). Config reader tolerates a UTF-8 BOM.
- 2026-12-17 T6 Camo-style features (done): portrait→landscape fill (phone reports orientation, PC rotates upright + crops 16:9), 1080p/8 Mbps default (720p/4 Mbps option, AVC High), torch, sensor zoom, exposure, backgrounds (MediaPipe selfie segmenter, local, hash pinned; scripts/fetch-model.ps1), Tk control window (tray left-click / second launch). Verified on device with tests/device_features.py: all controls reported back, frames checked by eye (upright fill, fit, zoom 2x, bright, blur, colour, 720p); background effect opens no sockets.
- 2026-12-17 T7 Public release prep: setup.ps1 one-step installer (winget for Python/adb/OBS; VB-CABLE from vb-audio.com with Authenticode check), release signing (key outside repo), README/DEVELOPING docs, personal data moved to CLAUDE.local.md.

- 2026-12-17 T8 Mic level: phone mic choice (setPreferredDevice by address) + noise reduction on/off (VOICE_COMMUNICATION vs MIC), PC boost 0-30 dB with soft limiter, level meter. Measured with tests/device_mic_compare.py (speech-like noise from PC speakers): voice mode ~-29.5 dBFS on any mic (phone fuses both), raw bottom -31.9, raw back -43.0 (the faint mic). Windows mic volume was 100%. +10 dB boost -> -21 dBFS, peaks -3.5: made +10 dB the default. Background panel moved under the preview so the window fits a 1366x768-class work area. AudioSink never falls back to WDM-KS.

- 2026-12-25 T9 Missing tray icon (reported once; needed a PC restart). Nothing was logged; likely cause: pystray ignores a failed Shell_NotifyIcon add at login. Added icon self-repair, crash logging, desktop shortcut (`--show`), stuck-copy takeover, Restart/Quit in the window. Tested on the real app: not running (0.9 s), hidden (0.6 s), frozen + 3 clicks (3.2 s, one copy left), restart.

## Next
- 1-hour soak test (mic-only, then mic + camera).
- Mic level meter in the window.
