# PhoneBridge

**Use your Android phone as a webcam and microphone for your Windows PC, over the USB cable.**
Microphone and camera switch on and off independently, so mic-only use never turns the camera on (no heat, no battery drain).

![PhoneBridge window](docs/images/window.png)

- **USB only.** No Wi-Fi, no internet, no account, no cloud. Works with Wi-Fi switched off.
- **Mic and camera are separate.** Use the phone as a microphone all day; switch the camera on only for video calls.
- **Works in any call app.** Meet, Zoom, Teams, Discord, OBS, browser apps: the phone shows up as a normal camera and microphone.
- **Portrait phone, landscape picture.** Hold the phone upright and the picture still fills a landscape call, turned the right way up.
- **Good picture.** 1080p at 8 Mbps (720p option), zoom on the phone's sensor, brightness, flash on/off.
- **Backgrounds.** Blur, a solid colour or your own picture. This runs on your PC with Google's MediaPipe; nothing is uploaded.
- **Small window or tray icon.** Live preview and every control, or just right-click the tray icon.
- **Open source, no third-party code on the phone.** The phone app uses only Android itself.

## Install (Windows 10/11 + Android 8 or newer)

Tested on Windows 10 with an Android 10 Xiaomi phone. Other Android versions should work but haven't been tested yet: reports welcome.

### 1. On the phone: turn on USB debugging
1. **Settings â†’ About phone â†’** tap **Build number** 7 times (this unlocks *Developer options*).
2. **Settings â†’ (System â†’) Developer options â†’** turn on **USB debugging**.
   On Xiaomi/Redmi/POCO also turn on **Install via USB** (optional; without it, setup copies the app to your phone for you to tap).
3. Connect the phone to the PC with a USB cable. When the phone asks **Allow USB debugging?**, tick **Always allow** and tap **Allow**.

### 2. On the PC: run the setup
Open **PowerShell** (Start menu â†’ type `PowerShell`) and paste:

```powershell
irm https://raw.githubusercontent.com/projectgreenhat/phonebridge/main/setup.ps1 | iex
```

Prefer not to pipe a script from the internet? Download this repository (**Code â†’ Download ZIP**), unzip it, and double-click **`setup.cmd`**. It's the same script, so read it first if you like: [`setup.ps1`](setup.ps1).

Setup takes a few minutes. It installs what's missing, skips what you already have, and can be run again at any time (to update, or to retry a step):

| What | Why | From |
|---|---|---|
| Python 3.12 | runs the PC app | python.org, via winget |
| Android platform-tools (adb) | talks to the phone over USB | Google, via winget |
| OBS Studio | provides the "OBS Virtual Camera" device (you never need to open OBS) | OBS Project, via winget |
| VB-CABLE | provides the virtual microphone | vb-audio.com (installer signature is checked) |
| PhoneBridge PC app + Python packages | | this repository, PyPI (pinned versions) |
| Background model (`selfie_segmenter.tflite`) | background blur/colour/image | Google (SHA-256 checked) |
| PhoneBridge phone app | | this repository's [Releases](../../releases) (SHA-256 checked) |

Windows asks once for permission to install the VB-CABLE driver: click **Yes**. If "CABLE Output" doesn't show up as a microphone afterwards, restart the PC once.

### 3. On the phone: open PhoneBridge once
Open the **PhoneBridge** app and allow **Microphone** and **Camera**. Tap **Allow running in background** (recommended, especially on Xiaomi).
You don't need to open it again: the PC starts it over USB.

### 4. In your call app
| Setting | Choose |
|---|---|
| Camera | **OBS Virtual Camera** |
| Microphone | **CABLE Output (VB-Audio Virtual Cable)** |

## Using it
PhoneBridge starts with Windows and sits in the system tray (bottom-right, maybe under **^**).

- **Double-click PhoneBridge on the desktop** to open the window at any time. If the app isn't running it starts; if it's stuck it's replaced.
- **Left-click** the tray icon to open the window. **Right-click** for a quick menu.
- **Microphone** and **Camera** switch independently. They also work from the app on the phone.
- The tray icon is grey when the phone isn't connected, green with the mic on, and blue with the camera on.
- While the camera is off, call apps see a black picture (they keep the device, so switching on needs no refresh).

| Control | What it does |
|---|---|
| Mic | Auto, Main (bottom) or Top (back). Auto is best on most phones |
| Noise reduction | on: call-style echo cancellation + noise suppression (default); off: plain microphone |
| Boost | raises your voice level (default +10 dB); a limiter stops loud speech from distorting. Watch the Level bar: mostly green, rarely amber |
| Front / Back | switch phone cameras |
| Flash | turns the back camera's light on (handy in a dark room) |
| Quality | 1080p (sharper, default) or 720p (cooler phone) |
| Zoom, Brightness | done by the phone's camera, so zoom stays sharp |
| Framing: Fill / Fit | *Fill* crops to fill the landscape frame; *Fit* shows the whole image with bars |
| Rotation | *Auto* follows how you hold the phone; or fix it at 0/90/180/270 |
| Mirror | flips left-right |
| Background | None, Blur, Colour or Image (uses some PC processing while on) |

Changing quality or switching cameras restarts the phone camera: the call freezes for about a second, then continues.

## Privacy and security
- **Nothing leaves your PC and phone.** The phone app has no internet code and no analytics. Its servers listen only on the phone's own loopback address (127.0.0.1), which the PC reaches through the USB cable (`adb forward`).
- **Other phone apps can't listen in.** Every connection must present a random key that the PC generates and gives to the phone over USB.
- **The camera is only on while you switch it on**, and it's released the moment you switch it off or unplug the cable.
- **Background effects** run locally with Google's MediaPipe; the model file is checked against a pinned SHA-256 before use.
- Your settings and the key live in `pc\data\` on your PC.

## Troubleshooting
| Problem | Fix |
|---|---|
| No tray icon, or the app seems stuck | Double-click **PhoneBridge** on the desktop. The window also has **Restart** and **Quit** buttons. No PC restart needed. |
| Tray says "No phone" | Check the cable (some cables are charge-only), USB debugging is on, and you allowed the prompt on the phone. |
| "PhoneBridge app is not installed on the phone" | Run setup again with the phone connected. |
| Phone install blocked (Xiaomi) | Open **Files â†’ Downloads â†’ PhoneBridge.apk** on the phone and tap **Install**, or turn on **Install via USB** and run setup again. |
| No "CABLE Output" microphone | Restart the PC once after installing VB-CABLE. |
| Camera not listed in the call app | Close and reopen the call app (or refresh the browser tab) once after installing. |
| People say you're too quiet | Raise **Boost** in the window until the Level bar reaches about half way when you talk normally. |
| Camera stops after a while (Xiaomi) | In the phone app, tap **Allow running in background**; in MIUI, set PhoneBridge's battery saver to **No restrictions**. |
| Anything else | Tray menu â†’ **Open log folder**, and look at `phonebridge.log`. |

To uninstall, run `uninstall.ps1` (it leaves Python, adb, OBS and VB-CABLE installed, since other programs may use them).

## Building from source
See [docs/DEVELOPING.md](docs/DEVELOPING.md). How it works: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Credits and licenses
PhoneBridge is MIT-licensed ([LICENSE](LICENSE)). It uses, but doesn't include: [OBS Studio](https://obsproject.com) (GPL-2.0) for its virtual camera,
[VB-CABLE](https://vb-audio.com/Cable/) (donationware by VB-Audio), [MediaPipe](https://github.com/google-ai-edge/mediapipe) and its selfie segmentation model (Apache-2.0),
[PyAV](https://github.com/PyAV-Org/PyAV), [pyvirtualcam](https://github.com/letmaik/pyvirtualcam), [python-sounddevice](https://github.com/spatialaudio/python-sounddevice),
[pystray](https://github.com/moses-palmer/pystray), [OpenCV](https://opencv.org), NumPy and Pillow.
