"""Core loop: keep the phone reachable, mirror its state, run the audio/video sinks."""
import json
import logging
import socket
import threading
import time

from . import CONTROL_PORT
from .adb import Adb
from .config import Config
from . import video_fx
from .streams import AudioSink, FrameProcessor, VideoSink, VirtualCam

log = logging.getLogger(__name__)


class Bridge:
    def __init__(self, cfg: Config, adb: Adb | None = None):
        self.cfg = cfg
        self.adb = adb or Adb()
        self.status = "Starting…"
        self.connected = False
        self.phone: dict = {}            # last state message from the phone
        self.want = {"mic": cfg["mic"], "cam": cfg["cam"]}  # what the user asked for
        self.listeners: list = []
        self._sock: socket.socket | None = None
        self._send_lock = threading.Lock()
        self._stop = threading.Event()
        self.audio = AudioSink(lambda: self.cfg["token"], gain_db_fn=lambda: self.cfg["mic_gain_db"])
        self.vcam = VirtualCam()  # open for the app's whole life: Meet etc. never lose the camera
        self.processor = FrameProcessor(self.vcam, self._view)
        self.video = VideoSink(lambda: self.cfg["token"], self.processor)
        threading.Thread(target=self._run, name="bridge", daemon=True).start()

    # ---- user actions (tray) ------------------------------------------------------------

    def set_mic(self, on: bool):
        self.want["mic"] = on; self.cfg.set(mic=on); self._send({"cmd": "set", "mic": on}); self._changed()

    def set_cam(self, on: bool):
        self.want["cam"] = on; self.cfg.set(cam=on); self._send({"cmd": "set", "cam": on}); self._changed()

    def set_mic_mode(self, mode: str):
        self._send({"cmd": "set", "micMode": mode})

    def set_mic_device(self, device: str):
        self._send({"cmd": "set", "micDevice": device})

    def flip(self):
        self._send({"cmd": "set", "facing": "back" if self.phone.get("facing") == "front" else "front"})

    def set_facing(self, facing: str):
        self._send({"cmd": "set", "facing": facing})

    def set_quality(self, q: str):
        self._send({"cmd": "set", "quality": q})

    def set_torch(self, on: bool):
        self._send({"cmd": "set", "torch": bool(on)})

    def set_zoom(self, z: float):
        self._send({"cmd": "set", "zoom": float(z)})

    def set_exposure(self, steps: int):
        self._send({"cmd": "set", "exposure": int(steps)})

    def rotation(self) -> int:
        """Clockwise degrees to apply: the user's fixed value, or the upright rotation from the phone's state."""
        r = self.cfg["rotation"]
        if r in (0, 90, 180, 270):
            return r
        p = self.phone
        return video_fx.upright_rotation(p.get("sensorRotation", 0), p.get("orientation", 0), p.get("facing", "back"))

    def _view(self):
        c = self.cfg
        return (self.rotation(), c["framing"], bool(c["mirror"]),
                (c["bg_mode"], c["bg_color"], c["bg_image"], c["bg_blur"]))

    def stop(self):
        self._stop.set()
        self.audio.stop(); self.video.stop(); self.processor.stop(); self.vcam.stop()
        self._close()

    # ---- internals ------------------------------------------------------------------------

    def _changed(self):
        for fn in list(self.listeners):
            try:
                fn()
            except Exception:
                log.exception("listener failed")

    def _set_status(self, text: str, connected: bool = False):
        if text != self.status or connected != self.connected:
            self.status, self.connected = text, connected
            log.info("status: %s", text)
            if not connected:
                self.phone = {}
                self.audio.set_enabled(False); self.video.set_enabled(False)
            self._changed()

    def _send(self, msg: dict):
        with self._send_lock:
            s = self._sock
            if s:
                try:
                    s.sendall((json.dumps(msg) + "\n").encode())
                except OSError as e:
                    log.info("control: send %s failed: %r", msg.get("cmd"), e)
                    self._close()

    def _close(self):
        s, self._sock = self._sock, None
        if s:
            try:
                s.close()
            except OSError:
                pass

    def _run(self):
        while not self._stop.is_set():
            try:
                self._cycle()
            except Exception:
                log.exception("bridge cycle failed")
            self._close()
            self._stop.wait(1.5)

    def _cycle(self):
        serial = self.adb.device()
        if not serial:
            self._set_status(self.adb.device_problem() or "No phone: plug in the USB cable (USB debugging on)")
            return
        if not self.adb.is_installed(serial):
            self._set_status("PhoneBridge app is not installed on the phone")
            return
        self.adb.ensure_forwards(serial)
        token = self.cfg["token"]
        try:
            s = socket.create_connection(("127.0.0.1", CONTROL_PORT), timeout=3)
        except OSError as e:
            self._set_status(f"Cannot reach adb forward: {e}")
            return
        s.settimeout(10)  # pongs arrive every 2 s; 10 s of silence means the link is dead
        self._sock = s
        self._send({"cmd": "hello", "v": 1, "token": token})
        f = s.makefile("r", encoding="utf-8", newline="\n")
        try:
            first = f.readline()
        except OSError:
            first = ""
        if not first or '"auth"' in first:
            # Service not running (adb closes the forward at once) or it has an old token: (re)start it.
            self._set_status("Starting PhoneBridge on the phone…")
            self.adb.start_service(serial, token)
            time.sleep(1.5)
            return
        self._set_status("Connected", connected=True)
        self._on_message(json.loads(first), first_state=True)
        alive = threading.Event(); alive.set()

        def pinger():
            # Independent of reads, so a quiet phone never trips the read timeout.
            while alive.is_set() and self._sock is s:
                self._send({"cmd": "ping"})
                # Camo Studio's adb can wipe forwards while we're connected; repair proactively.
                self.adb.ensure_forwards(serial)
                time.sleep(2)

        threading.Thread(target=pinger, name="pinger", daemon=True).start()
        reason = "stopped"
        while not self._stop.is_set():
            try:
                line = f.readline()
            except OSError as e:  # includes timeout: after one, the file object is unusable anyway
                reason = f"read error {e!r}"
                break
            if not line:
                reason = "phone closed the connection"
                break
            try:
                self._on_message(json.loads(line))
            except ValueError:
                pass
            except Exception:
                log.exception("control: message handling failed")
        alive.clear()
        log.info("control: link lost (%s)", reason)
        self._set_status("Reconnecting…")

    def _on_message(self, msg: dict, first_state: bool = False):
        t = msg.get("type")
        if t == "error":
            log.warning("phone error: %s", msg.get("msg"))
            return
        if t != "state":
            return
        self.phone = msg
        if first_state:
            # The phone switches everything off when the PC drops, so "off" there just means "reset":
            # restore the user's wish. "On" there means the user switched it on at the phone meanwhile: keep it.
            for k in ("mic", "cam"):
                if msg.get(k) and not self.want[k]:
                    self.want[k] = True; self.cfg.set(**{k: True})
                elif not msg.get(k) and self.want[k]:
                    self._send({"cmd": "set", k: True})
        else:
            # Changes made on the phone itself become the new wish.
            for k in ("mic", "cam"):
                if self.want[k] != msg.get(k) and "error" not in msg:
                    self.want[k] = bool(msg.get(k)); self.cfg.set(**{k: self.want[k]})
        self.audio.set_enabled(bool(msg.get("mic")))
        self.video.set_enabled(bool(msg.get("cam")))
        self._changed()
