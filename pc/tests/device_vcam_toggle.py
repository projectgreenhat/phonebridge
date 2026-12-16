"""Device test (needs the phone): a viewer stays on the virtual camera while the phone camera goes on/off/on.

Run with the tray app stopped:  pc\.venv\Scripts\python pc\tests\device_vcam_toggle.py
"""
import logging
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from phonebridge.bridge import Bridge  # noqa: E402
from phonebridge.config import Config  # noqa: E402

VIEWER = r"""
import av, time, sys
c = av.open('video=OBS Virtual Camera', format='dshow', options={'video_size': '1280x720'})
t0 = time.monotonic(); last = -1
for f in c.decode(video=0):
    t = int(time.monotonic() - t0)
    if t != last:
        last = t
        print(t, round(float(f.to_ndarray(format='gray').mean()), 1), flush=True)
    if t >= 34: break
"""

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
b = Bridge(Config())
b.set_cam(True)
time.sleep(6)
viewer = subprocess.Popen([sys.executable, "-c", VIEWER], stdout=subprocess.PIPE, text=True)
for label, on, secs in (("ON", True, 10), ("OFF", False, 10), ("ON again", True, 12)):
    print(f"== camera {label} ==", flush=True)
    b.set_cam(on)
    time.sleep(secs)
out, _ = viewer.communicate(timeout=30)
print("viewer (second, mean brightness):\n" + out)
print("viewer exit code", viewer.returncode)
b.stop()
