"""Device test (needs the phone, tray app stopped): compare phone mic settings by level.

Plays a speech-like test sound (noise bursts in a syllable rhythm) on the PC's default speakers and records
'CABLE Output' for each micMode x micDevice combination. With --voice, prompts you to talk instead.

  pc\\.venv\\Scripts\\python pc\\tests\\device_mic_compare.py [--voice]
"""
import argparse
import logging
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from phonebridge.bridge import Bridge  # noqa: E402
from phonebridge.config import Config  # noqa: E402

RATE = 48000
ap = argparse.ArgumentParser(); ap.add_argument("--voice", action="store_true"); ap.add_argument("--secs", type=float, default=4)
ap.add_argument("--gain", type=float, default=0.0); ap.add_argument("--only", nargs=2, metavar=("MODE", "DEVICE"))
args = ap.parse_args()
logging.basicConfig(level=logging.WARNING)


def stimulus(secs):
    rng = np.random.default_rng(1)
    n = int(secs * RATE)
    noise = rng.standard_normal(n).astype(np.float32)
    # crude speech band (300-3400 Hz) via FFT mask, then 4 Hz syllable envelope
    f = np.fft.rfft(noise); fr = np.fft.rfftfreq(n, 1 / RATE); f[(fr < 300) | (fr > 3400)] = 0
    band = np.fft.irfft(f, n).astype(np.float32)
    t = np.arange(n) / RATE
    env = np.clip(np.sin(2 * np.pi * 4 * t), 0, None) ** 2 * (0.6 + 0.4 * np.sin(2 * np.pi * 0.7 * t))
    x = band * env
    return (0.5 * x / np.abs(x).max()).astype(np.float32)


cfg = Config(); old_gain = cfg["mic_gain_db"]; cfg.set(mic_gain_db=args.gain)
b = Bridge(cfg)
for _ in range(30):
    if b.connected: break
    time.sleep(1)
b.set_cam(False); b.set_mic(True); time.sleep(3)
# Import sounddevice only now: PortAudio must be initialised by the app's audio thread first
# (initialising it on this thread first makes the app's WASAPI output fail to start).
import sounddevice as sd  # noqa: E402
cable = next(i for i, d in enumerate(sd.query_devices())
             if d["name"].startswith("CABLE Output") and d["max_input_channels"] > 0
             and sd.query_hostapis(d["hostapi"])["name"] == "Windows WASAPI")
print("phone mics:", b.phone.get("micDevices"))
stim = stimulus(args.secs)
rows = []
combos = [tuple(args.only)] if args.only else [(m, d) for m in ("voice", "raw") for d in ["auto"] + list(b.phone.get("micDevices") or [])]
for mode, dev in combos:
    if True:
        b.set_mic_mode(mode); b.set_mic_device(dev); time.sleep(2.5)
        if args.voice:
            input(f"\n[{mode}/{dev}] press Enter, then count 1-10 at normal call volume...")
            rec = sd.rec(int(args.secs * RATE), samplerate=RATE, channels=1, device=cable, dtype="float32"); sd.wait()
        else:
            # separate streams: the speakers and the cable may use different Windows audio APIs
            import threading
            spk = sd.query_devices(kind="output")["index"]
            def play():
                with sd.OutputStream(samplerate=RATE, channels=1, device=spk, dtype="float32") as o:
                    o.write(stim.reshape(-1, 1))
            th = threading.Thread(target=play); th.start()
            with sd.InputStream(samplerate=RATE, channels=1, device=cable, dtype="float32",
                                extra_settings=sd.WasapiSettings(auto_convert=True)) as i:
                rec, _ = i.read(len(stim))
            th.join()
        x = rec[:, 0]
        rms = float(np.sqrt(np.mean(x ** 2))); peak = float(np.abs(x).max())
        # loudness of the loudest 20 % of 50 ms windows ~ "speech level"
        w = x[: len(x) // 2400 * 2400].reshape(-1, 2400); wr = np.sqrt((w ** 2).mean(1)); act = float(np.sort(wr)[-max(1, len(wr) // 5):].mean())
        rows.append((mode, dev, act, peak))
        print(f"{mode:6} {dev:7} active-level {20*np.log10(act+1e-9):6.1f} dBFS  peak {20*np.log10(peak+1e-9):6.1f} dBFS")
best = max(rows, key=lambda r: r[2])
print(f"\nloudest: micMode={best[0]} micDevice={best[1]}")
b.set_mic_mode("voice"); b.set_mic_device("auto")
cfg.set(mic_gain_db=old_gain)
b.stop()
