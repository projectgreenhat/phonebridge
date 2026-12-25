# PhoneBridge architecture

```
 Phone (Android 10)                          USB (adb forward)            PC (Windows 10)
 ┌──────────────────────────────┐                                         ┌───────────────────────────────┐
 │ MainActivity: [Mic] [Camera]  │                                         │ Tray: [Mic] [Camera] [Flip]   │
 │ BridgeService (foreground)    │  tcp:27183 control  ◄────────────────► │ ControlClient                 │
 │  ├ MicStreamer  AudioRecord   │  tcp:27184 audio    ────────────────►  │ AudioSink → "CABLE Input"     │
 │  └ CamStreamer  Camera2→H.264 │  tcp:27185 video    ────────────────►  │ VideoSink → PyAV → virtual cam│
 └──────────────────────────────┘                                         │ AdbWatchdog (re-forwards)     │
                                                                          └───────────────────────────────┘
```

## Principles
- Phone is the server, bound to 127.0.0.1 only. PC connects through `adb forward tcp:N tcp:N`.
- The phone's `BridgeService` owns the state (micOn, camOn, facing). Both UIs send requests and display the state the phone reports.
- Mic and camera are independent pipelines. Camera hardware is opened only while camOn.
- The PC reconnects forever: forwards re-created every 2 s if missing; sockets retried with backoff. The user never presses Connect.

## Security: token
Any app on the phone can reach 127.0.0.1 ports, so every connection must prove it comes from the PC.
- The PC generates a random 32-hex-char token once (stored in `pc/data/config.json`, gitignored) and starts the service with
  `adb shell am start-foreground-service -n dev.phonebridge/.BridgeService --es token <token>`. Only adb (shell) and the app see it; the app keeps it in private prefs.
- Control: the `hello` command carries `"token"`. Audio/video: the PC first sends `PBTK`, u16 length, token bytes. A wrong or missing token closes the socket (the PC then re-sends the start command with its token).

## Wire protocol (version 1)
All integers big-endian.

### Control — tcp:27183
Newline-delimited JSON, both directions. Unknown commands/fields are ignored (so additions stay compatible; `v` stays 1).
- PC → phone:
  - `{"cmd":"hello","v":1,"token":"<hex>"}`, `{"cmd":"ping"}`
  - `{"cmd":"set", ...}` with one or more of:
    `"mic":bool`, `"cam":bool`, `"facing":"front"|"back"`,
    `"quality":"720p"|"1080p"` (restarts the camera if on),
    `"torch":bool` (back camera only; ignored + error if unavailable),
    `"zoom":float` (1.0 … maxZoom, sensor crop via SCALER_CROP_REGION, no restart),
    `"exposure":int` (AE compensation steps, exposureMin … exposureMax, no restart),
    `"micMode":"voice"|"raw"` (voice = VOICE_COMMUNICATION source: echo cancellation + noise suppression; raw = MIC source, no processing),
    `"micDevice":"auto"|"bottom"|"back"` (which built-in mic: AudioRecord.setPreferredDevice to the built-in input whose address matches; auto = let Android choose)
    — micMode/micDevice re-create the AudioRecord without closing the audio socket (no new header).
- Phone → PC: `{"type":"state","v":1, ...}` sent on connect and on every change, with
  `mic, cam: bool`, `facing`, `width, height, fps: int` (encoded stream size, sensor-native landscape),
  `sensorRotation: int`, `orientation: 0|90|180|270` (how the phone is held, see below),
  `quality: "720p"|"1080p"`, `torch: bool`, `torchAvailable: bool` (current facing has a flash),
  `zoom: float`, `maxZoom: float`, `exposure, exposureMin, exposureMax: int`,
  `micMode: "voice"|"raw"`, `micDevice: "auto"|"bottom"|"back"`, `micDevices: [str]` (addresses of built-in mics found, e.g. ["bottom","back"]),
  `perms: {"mic":bool,"cam":bool}`, optional `error: str`.
  Also `{"type":"pong"}`, `{"type":"error","msg":str}`.
- Phone persists `facing`, `quality`, `zoom`, `exposure`, `micMode`, `micDevice` in private prefs. `torch` is never persisted and turns off whenever the camera closes or facing changes.

#### Orientation and upright rotation
The phone does **not** rotate video; frames are sensor-native landscape. While the camera is on, the phone runs an
`OrientationEventListener` and reports `orientation` = the listener angle rounded to the nearest 90 with ±30° hysteresis
(Android definition: 0 = natural portrait, 90 = left edge on top, 180 = upside down, 270 = right edge on top). Flat on a table
(ORIENTATION_UNKNOWN) keeps the last value. Default 0.
The PC computes the clockwise rotation that makes the image upright (Camera2 JPEG_ORIENTATION rule):
`back: rot = (sensorRotation + orientation) % 360`, `front: rot = (sensorRotation - orientation + 360) % 360`.
The user may override it with a fixed rotation in the PC app.

### Audio — tcp:27184
Header once: magic `PBAU` (4 bytes), sampleRate u32 (48000), channels u16 (1), bitsPerSample u16 (16).
Then raw PCM s16le frames, continuous. Stream exists only while mic is on; phone closes the socket when mic turns off.
Source: `MediaRecorder.AudioSource.VOICE_COMMUNICATION` (echo cancel + noise suppression).

### Video — tcp:27185
Header once: magic `PBVI`, width u32, height u32, fps u32.
Then packets: ptsMicros u64, flags u32 (bit0 = keyframe, bit1 = codec config), size u32, then `size` bytes of H.264 Annex-B.
Stream exists only while cam is on. `quality` 1080p: 1920×1080 @ 30 fps, 8 Mbps; 720p: 1280×720 @ 30 fps, 4 Mbps; keyframe every 1 s. A camera restart (quality/facing change) closes the socket; the PC reconnects and reads a new header.

## PC components (`pc/phonebridge/`)
- `adb.py` find adb, check device, ensure forwards, watchdog thread
- `control.py` control socket client, state callbacks
- `AudioSink` socket → gain (config `mic_gain_db`, 0…30 dB, soft limiter so boosted speech never hard-clips) → jitter buffer → `sounddevice` output to "CABLE Input"; exposes `level` (post-gain peak) for the window's meter
- `video_sink.py` socket → PyAV H.264 decode → `VirtualCam` (pyvirtualcam, OBS backend)
- `tray.py` pystray icon + menu; `__main__.py` wires it together

## PC video pipeline
`VideoSink` (decode every packet) → `FrameProcessor` thread, latest frame wins, so slow effects drop frames instead of adding delay →
1. rotate upright (auto rule above, or the user's fixed rotation);
2. framing: **fill** (default) crops the upright image to 16:9 and scales it to 1280×720, so a portrait phone still fills a landscape call (crop centre 42 % from the top, where faces are); **fit** letterboxes the whole image;
3. mirror (optional);
4. background (optional): none | blur | colour | image, using Google's MediaPipe selfie segmenter (`pc/models/selfie_segmenter.tflite`, sha256 pinned in code, runs on the CPU, no network) → `VirtualCam` + the window preview.

## PC window
Left-click the tray icon (or launch the app again) to open it. Tkinter, closes to tray. Live preview plus every control:
mic, camera, front/back, flash, quality, zoom, brightness, framing, rotation, mirror, background.

## Starting and recovering
`single_instance.py`: the running copy listens on 127.0.0.1:27190. A second launch sends `show`; the copy answers `hi` (alive)
and `ok` (window really shown, set by the Tk thread). If either is missing, the launch ends that process (only if its command
line is PhoneBridge's) and takes over; a named mutex keeps repeated clicks from replacing each other.
The tray re-checks its icon every 5 s and re-adds it: pystray ignores a failed add, which can happen while Windows is still
loading at login. Crashes in any thread go to `phonebridge.log` (pythonw has no console).

## Virtual camera
`pyvirtualcam` on Windows needs a DirectShow filter. We use **OBS Studio's virtual camera** (device "OBS Virtual Camera"): signed by the OBS Project and maintained. Unity Capture was rejected: unsigned DLL, unmaintained since 2023, loaded into every camera-using app. `VirtualCam` keeps the virtual camera open for the app's whole life and shows black (re-sent 1/s) while the phone camera is off, so call apps (Meet) never lose the device and need no refresh when the camera is switched on. The phone camera itself is still closed while off. DirectShow cameras show in Chrome, Edge, Zoom, Teams, Meet, OBS; not in UWP/Store apps (Windows 10 limitation).
