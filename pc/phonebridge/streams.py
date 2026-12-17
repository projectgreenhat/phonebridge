"""Audio and video stream receivers. Each runs only while its switch is on and reconnects on drop."""
import logging
import socket
import struct
import threading
import time

import numpy as np

from . import AUDIO_PORT, VIDEO_PORT, video_fx

log = logging.getLogger(__name__)


def open_stream(port: int, token: str, timeout: float = 3.0) -> socket.socket:
    s = socket.create_connection(("127.0.0.1", port), timeout=timeout)
    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    tok = token.encode()
    s.sendall(b"PBTK" + struct.pack(">H", len(tok)) + tok)
    return s


def recv_exact(s: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = s.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("stream closed")
        buf += chunk
    return bytes(buf)


class _Worker:
    """Thread that runs `_session()` repeatedly while enabled, with a short backoff."""
    name = "worker"

    def __init__(self, token_fn):
        self._token_fn = token_fn
        self._enabled = threading.Event()
        self._stop = threading.Event()
        self._sock: socket.socket | None = None
        self.active = False  # True while data is flowing
        threading.Thread(target=self._loop, name=self.name, daemon=True).start()

    def set_enabled(self, on: bool):
        if on:
            self._enabled.set()
        else:
            self._enabled.clear()
            self._close()

    def stop(self):
        self._stop.set(); self._enabled.set(); self._close()

    def _close(self):
        s, self._sock = self._sock, None
        if s:
            try:
                s.close()
            except OSError:
                pass

    def _loop(self):
        while not self._stop.is_set():
            self._enabled.wait()
            if self._stop.is_set():
                return
            try:
                self._session()
            except (OSError, ConnectionError, ValueError) as e:
                if self._enabled.is_set():
                    log.info("%s: %s", self.name, e)
            except Exception:
                log.exception("%s crashed", self.name)
            finally:
                self.active = False
                self._close()
                self._on_end()
            time.sleep(0.5)

    def _session(self):  # pragma: no cover - overridden
        raise NotImplementedError

    def _on_end(self):
        pass


def apply_gain(pcm: np.ndarray, gain_db: float) -> np.ndarray:
    """Boost int16 PCM by gain_db (clamped 0..30) with a soft limiter; returns int16. 0 dB returns the input."""
    gain_db = min(30.0, max(0.0, float(gain_db)))
    if gain_db == 0.0 or pcm.size == 0:
        return pcm
    x = pcm.astype(np.float32) * (10.0 ** (gain_db / 20.0) / 32768.0)
    a = np.abs(x)
    over = a > 0.8
    if over.any():  # linear below 0.8, smooth compression toward 1.0 above
        x = np.where(over, np.sign(x) * (0.8 + 0.2 * np.tanh((a - 0.8) / 0.2)), x)
    return np.clip(np.rint(x * 32768.0), -32766, 32766).astype("<i2")


class AudioSink(_Worker):
    """Phone PCM -> jitter buffer -> 'CABLE Input' (so apps hear it on 'CABLE Output')."""
    name = "audio"
    MAX_BUFFER_MS = 120  # cap latency: drop oldest audio beyond this
    TARGET_MS = 40       # start playing once this much is buffered

    def __init__(self, token_fn, device_hint: str = "CABLE Input", gain_db_fn=None):
        self._hint = device_hint
        self._gain_db_fn = gain_db_fn or (lambda: 0.0)
        self.level = 0.0  # recent peak, 0..1, for the tray
        super().__init__(token_fn)

    def _find_device(self, sd):
        apis = sd.query_hostapis()
        best = None
        for i, d in enumerate(sd.query_devices()):
            if d["max_output_channels"] > 0 and self._hint.lower() in d["name"].lower():
                api = apis[d["hostapi"]]["name"]
                if "WASAPI" in api:
                    return i, True
                if "WDM-KS" in api:
                    continue  # WDM-KS opens fail intermittently ("usbTerminalGUID"); never use it
                best = best if best is not None else i
        if best is None:
            raise OSError(f"output device '{self._hint}' not found (is VB-CABLE installed?)")
        return best, False

    def _session(self):
        import sounddevice as sd
        s = self._sock = open_stream(AUDIO_PORT, self._token_fn())
        magic, rate, ch, bits = struct.unpack(">4sIHH", recv_exact(s, 12))
        if magic != b"PBAU" or bits != 16:
            raise ValueError(f"bad audio header {magic!r} {bits}")
        s.settimeout(5)
        dev, wasapi = self._find_device(sd)
        bytes_per_ms = rate * ch * 2 // 1000
        frame = ch * 2
        buf = bytearray()  # jitter buffer: phone appends at the end, sound card takes from the front
        lock = threading.Lock()
        primed = False
        pending = bytearray()  # bytes of an incomplete trailing frame

        def callback(outdata, frames, _time, _status):
            nonlocal primed
            need = len(outdata)
            with lock:
                if not primed and len(buf) >= self.TARGET_MS * bytes_per_ms:
                    primed = True
                take = min(need, len(buf)) if primed else 0
                chunk = bytes(buf[:take]); del buf[:take]
                if primed and take < need:
                    primed = False  # underrun: rebuffer a little before playing again
            outdata[:] = chunk + b"\x00" * (need - len(chunk))

        extra = sd.WasapiSettings(auto_convert=True) if wasapi else None
        with sd.RawOutputStream(samplerate=rate, channels=ch, dtype="int16", device=dev,
                                latency="low", blocksize=rate // 100, callback=callback, extra_settings=extra):
            log.info("audio: playing to device %s (%d Hz)", dev, rate)
            self.active = True
            while self._enabled.is_set():
                data = s.recv(4096)
                if not data:
                    raise ConnectionError("audio stream closed by phone")
                pending += data
                whole = len(pending) // frame * frame  # only whole sample frames enter the buffer
                if not whole:
                    continue
                data = bytes(pending[:whole]); del pending[:whole]
                pcm = np.frombuffer(data, dtype="<i2")
                try:
                    gain = float(self._gain_db_fn())
                except Exception:
                    gain = 0.0
                if gain > 0.0:
                    pcm = apply_gain(pcm, gain)
                    data = pcm.tobytes()
                self.level = max(self.level * 0.9, float(np.abs(pcm.astype(np.int32)).max()) / 32768.0)
                with lock:
                    buf.extend(data)
                    excess = len(buf) - self.MAX_BUFFER_MS * bytes_per_ms
                    if excess > 0:  # clock drift / hiccup: drop oldest audio to keep latency low
                        del buf[: excess - excess % frame]

    def _on_end(self):
        self.level = 0.0


class VirtualCam:
    """Keeps 'OBS Virtual Camera' open for the app's whole life, so video-call apps never lose the device.

    Live frames are shown as they arrive; with no live frame for IDLE_AFTER seconds it shows black,
    re-sent once a second (consumers keep the last frame, so that is enough and costs ~nothing).
    """
    W, H, FPS = 1280, 720, 30
    IDLE_AFTER = 0.5

    def __init__(self):
        self._cond = threading.Condition()
        self._frame: np.ndarray | None = None
        self._last_live = 0.0
        self._stop = threading.Event()
        self.open = False
        threading.Thread(target=self._run, name="virtualcam", daemon=True).start()

    def push(self, img: np.ndarray):
        with self._cond:
            self._frame = img
            self._last_live = time.monotonic()
            self._cond.notify()

    def stop(self):
        self._stop.set()
        with self._cond:
            self._cond.notify()

    def _run(self):
        import pyvirtualcam
        black = np.zeros((self.H, self.W, 3), dtype=np.uint8)
        while not self._stop.is_set():
            try:
                with pyvirtualcam.Camera(self.W, self.H, self.FPS, backend="obs",
                                         fmt=pyvirtualcam.PixelFormat.RGB) as cam:
                    self.open = True
                    log.info("virtual camera '%s' open (stays open)", cam.device)
                    cam.send(black)
                    showing_black = True
                    while not self._stop.is_set():
                        with self._cond:
                            self._cond.wait(timeout=1.0)
                            img, self._frame = self._frame, None
                            idle = time.monotonic() - self._last_live > self.IDLE_AFTER
                        if img is not None:
                            cam.send(img); showing_black = False
                        elif idle:
                            cam.send(black)
                            if not showing_black:
                                log.info("virtual camera: phone camera off, showing black")
                                showing_black = True
            except Exception as e:
                # e.g. OBS itself is using its virtual camera; retry quietly.
                self.open = False
                log.warning("virtual camera unavailable (%s); retrying in 5 s", e)
                self._stop.wait(5)
        self.open = False


class FrameProcessor:
    """Latest-frame-wins worker: compose (rotate/frame/mirror) + background -> VirtualCam and `latest` (for the preview)."""

    def __init__(self, vcam: "VirtualCam | None", view_fn, background: "video_fx.Background | None" = None):
        # view_fn() -> (rot, framing, mirror, (bg_mode, bg_color, bg_image, bg_blur))
        self._vcam = vcam
        self._view_fn = view_fn
        self.bg = background or video_fx.Background()
        self.latest: np.ndarray | None = None  # processed frame, for the window preview
        self.processed = 0
        self._cond = threading.Condition()
        self._pending: np.ndarray | None = None
        self._stop = threading.Event()
        threading.Thread(target=self._run, name="frameproc", daemon=True).start()

    def submit(self, rgb: np.ndarray):
        with self._cond:
            self._pending = rgb  # replaces (drops) any older unprocessed frame
            self._cond.notify()

    def clear(self):
        self.latest = None

    def stop(self):
        self._stop.set()
        with self._cond:
            self._cond.notify()

    def process(self, rgb: np.ndarray) -> np.ndarray:
        rot, framing, mirror, bg = self._view_fn()
        out = video_fx.compose(rgb, rot, framing, mirror)
        self.bg.configure(*bg)
        return self.bg.apply(out)

    def _run(self):
        while not self._stop.is_set():
            with self._cond:
                while self._pending is None and not self._stop.is_set():
                    self._cond.wait(timeout=1.0)
                rgb, self._pending = self._pending, None
            if rgb is None:
                continue
            try:
                out = self.process(rgb)
            except Exception:
                log.exception("frame processing failed")
                continue
            self.latest = out
            self.processed += 1
            if self._vcam:
                self._vcam.push(out)


class VideoSink(_Worker):
    """Phone H.264 -> decode every packet -> FrameProcessor."""
    name = "video"

    def __init__(self, token_fn, processor: FrameProcessor):
        self._proc = processor
        self.frames = 0
        super().__init__(token_fn)

    def _on_end(self):
        self._proc.clear()

    def _session(self):
        import av
        s = self._sock = open_stream(VIDEO_PORT, self._token_fn())
        magic, w, h, fps = struct.unpack(">4sIII", recv_exact(s, 16))
        if magic != b"PBVI":
            raise ValueError(f"bad video header {magic!r}")
        s.settimeout(5)
        log.info("video: %dx%d @ %d", w, h, fps)
        codec = av.CodecContext.create("h264", "r")
        self.active = True
        config = b""
        synced = False
        bad = 0
        while self._enabled.is_set():
            _pts, flags, size = struct.unpack(">QII", recv_exact(s, 16))
            data = recv_exact(s, size)
            if flags & 2:  # SPS/PPS: keep it and feed it in front of the next keyframe
                config = data
                continue
            if flags & 1:
                data = config + data
                synced = True
            elif not synced:
                continue  # joined mid-GOP: wait for a keyframe
            try:
                frames = codec.decode(av.Packet(data))
                bad = 0
            except av.FFmpegError as e:
                bad += 1
                if bad == 1 or bad % 100 == 0:
                    log.info("video: decode error (%d): %s", bad, e)
                synced = False
                continue
            for frame in frames:
                self._proc.submit(frame.to_ndarray(format="rgb24"))
                self.frames += 1
