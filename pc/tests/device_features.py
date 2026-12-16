"""Device test (needs the phone with the new app): quality, torch, zoom, orientation, fill, backgrounds.

Run with the tray app stopped:  pc\.venv\Scripts\python pc\tests\device_features.py <out_dir>
Saves processed frames as PNGs in out_dir and prints what the phone reported.
"""
import logging
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PIL import Image  # noqa: E402

from phonebridge.bridge import Bridge  # noqa: E402
from phonebridge.config import Config  # noqa: E402

out = Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
ADB = str(Path.home() / "platform-tools" / "adb.exe")


def phone(*keys):
    return {k: b.phone.get(k) for k in keys}


def snap(name, wait=2.5):
    time.sleep(wait)
    f = b.processor.latest
    if f is None:
        print(f"[{name}] NO FRAME"); return
    Image.fromarray(f).save(out / f"{name}.png")
    print(f"[{name}] saved {f.shape[1]}x{f.shape[0]} mean={f.mean():.0f}")


def torch_on_in_dumpsys():
    s = subprocess.run([ADB, "shell", "dumpsys", "media.camera"], capture_output=True, text=True).stdout
    return "android.flash.mode" in s and "TORCH" in s


cfg = Config()
cfg.set(bg_mode="none", rotation="auto", framing="fill", mirror=False)
b = Bridge(cfg)
for _ in range(30):
    if b.connected: break
    time.sleep(1)
b.set_mic(False); b.set_cam(True)
time.sleep(4)
b.set_quality("1080p"); time.sleep(5)
print("state:", phone("quality", "width", "height", "facing", "sensorRotation", "orientation", "torchAvailable", "maxZoom", "exposureMin", "exposureMax"))
print("rotation used:", b.rotation())
snap("1_fill_1080p")
cfg.set(framing="fit"); snap("2_fit")
cfg.set(framing="fill")
b.set_zoom(2.0); time.sleep(1.5); print("zoom:", phone("zoom")); snap("3_zoom2")
b.set_zoom(1.0)
b.set_exposure(int(b.phone.get("exposureMax") or 0)); time.sleep(1.5); print("exposure:", phone("exposure")); snap("4_bright")
b.set_exposure(0)
if b.phone.get("torchAvailable"):
    b.set_torch(True); time.sleep(2); print("torch on:", phone("torch"))
    b.set_torch(False); time.sleep(1); print("torch off:", phone("torch"))
cfg.set(bg_mode="blur"); snap("5_blur", 4)
cfg.set(bg_mode="color", bg_color="#2e5e4e"); snap("6_colour", 3)
cfg.set(bg_mode="none")
b.set_quality("720p"); time.sleep(5); print("720p:", phone("quality", "width", "height")); snap("7_720p")
b.set_quality("1080p"); time.sleep(4)
b.set_cam(False); time.sleep(2); print("cam off:", phone("cam", "torch"))
b.stop()
