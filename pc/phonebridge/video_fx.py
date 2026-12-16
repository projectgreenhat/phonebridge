"""Pure image processing for the PC video pipeline: upright rotation, framing, mirror, background effects."""
import hashlib
import logging
import threading
import time
from pathlib import Path

import cv2
import numpy as np

log = logging.getLogger(__name__)

MODEL_PATH = Path(__file__).resolve().parent.parent / "models" / "selfie_segmenter.tflite"
MODEL_SHA256 = "191AC9529AE506EE0BEEFA6B2C945A172DAB9D07D1E802A290A4E4038226658B"
FACE_CENTRE = 0.42  # vertical crop centre (fraction from the top) for portrait sources


def upright_rotation(sensor_rotation: int, orientation: int, facing: str) -> int:
    """Clockwise degrees that make the sensor-native frame upright (Camera2 JPEG_ORIENTATION rule)."""
    s, o = int(sensor_rotation or 0), int(orientation or 0)
    if facing == "front":
        return (s - o + 360) % 360
    return (s + o) % 360


def _rotate(rgb: np.ndarray, rot: int) -> np.ndarray:
    rot = int(rot) % 360
    if rot == 90:
        return cv2.rotate(rgb, cv2.ROTATE_90_CLOCKWISE)
    if rot == 180:
        return cv2.rotate(rgb, cv2.ROTATE_180)
    if rot == 270:
        return cv2.rotate(rgb, cv2.ROTATE_90_COUNTERCLOCKWISE)
    return rgb


def _resize(img: np.ndarray, w: int, h: int) -> np.ndarray:
    if img.shape[1] == w and img.shape[0] == h:
        return img
    down = w * h < img.shape[0] * img.shape[1]
    return cv2.resize(img, (w, h), interpolation=cv2.INTER_AREA if down else cv2.INTER_CUBIC)


def fill_crop(img: np.ndarray, aspect_w: int = 16, aspect_h: int = 9) -> np.ndarray:
    """Crop (a view, no resize) to the target aspect ratio."""
    h, w = img.shape[:2]
    if w * aspect_h == h * aspect_w:
        return img
    if h * aspect_w > w * aspect_h:  # taller than target: crop rows around the face line
        ch = max(1, round(w * aspect_h / aspect_w))
        top = int(round(h * FACE_CENTRE - ch / 2))
        top = min(max(top, 0), h - ch)
        return img[top:top + ch]
    cw = max(1, round(h * aspect_w / aspect_h))
    left = (w - cw) // 2
    return img[:, left:left + cw]


def compose(rgb: np.ndarray, rot: int, framing: str = "fill", mirror: bool = False,
            out_w: int = 1280, out_h: int = 720) -> np.ndarray:
    img = _rotate(rgb, rot)
    if framing == "fit":
        h, w = img.shape[:2]
        scale = min(out_w / w, out_h / h)
        tw, th = max(1, min(out_w, round(w * scale))), max(1, min(out_h, round(h * scale)))
        small = _resize(img, tw, th)
        if tw == out_w and th == out_h:
            out = small
        else:
            out = np.zeros((out_h, out_w, 3), dtype=np.uint8)
            y, x = (out_h - th) // 2, (out_w - tw) // 2
            out[y:y + th, x:x + tw] = small
    else:
        out = _resize(fill_crop(img, out_w, out_h), out_w, out_h)
    if mirror:
        out = out[:, ::-1]
    return np.ascontiguousarray(out, dtype=np.uint8)


def _hex_to_rgb(s: str) -> tuple[int, int, int]:
    s = (s or "").lstrip("#")
    try:
        return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    except ValueError:
        return 59, 66, 82


class Background:
    """Replace/blur everything but the person. Failures log once and pass the frame through unchanged."""
    SEG_W, SEG_H = 320, 180

    def __init__(self, model_path: Path = MODEL_PATH):
        self.mode = "none"
        self.color = "#3b4252"
        self.image_path = ""
        self.blur = 25
        self._model_path = Path(model_path)
        self._seg = None
        self._failed = False
        self._mp = None
        self._ts = 0
        self._ema: np.ndarray | None = None
        self._img_cache: tuple[str, tuple[int, int], np.ndarray] | None = None
        self._img_failed: str | None = None
        self._lock = threading.Lock()

    def configure(self, mode: str = "none", color: str = "#3b4252", image: str = "", blur: int = 25):
        with self._lock:
            self.mode, self.color, self.image_path, self.blur = mode, color, image or "", int(blur)

    # -- model ---------------------------------------------------------------------------------

    def _ensure_segmenter(self) -> bool:
        if self._seg is not None:
            return True
        if self._failed:
            return False
        try:
            actual = hashlib.sha256(self._model_path.read_bytes()).hexdigest().upper()
            if actual != MODEL_SHA256:
                raise ValueError(f"model hash mismatch ({actual[:12]}...)")
            import mediapipe as mp
            from mediapipe.tasks.python import BaseOptions, vision
            opts = vision.ImageSegmenterOptions(
                base_options=BaseOptions(model_asset_path=str(self._model_path)),
                running_mode=vision.RunningMode.VIDEO, output_confidence_masks=True)
            self._seg = vision.ImageSegmenter.create_from_options(opts)
            self._mp = mp
            return True
        except Exception as e:
            self._failed = True
            log.error("background effect disabled: %s", e)
            return False

    def _person_mask(self, rgb: np.ndarray) -> np.ndarray | None:
        """Smoothed, feathered person mask (HxW float32 0..1) at the frame's size, or None."""
        if not self._ensure_segmenter():
            return None
        small = np.ascontiguousarray(cv2.resize(rgb, (self.SEG_W, self.SEG_H), interpolation=cv2.INTER_AREA))
        self._ts = max(self._ts + 1, int(time.monotonic() * 1000))
        res = self._seg.segment_for_video(
            self._mp.Image(image_format=self._mp.ImageFormat.SRGB, data=small), self._ts)
        m = np.asarray(res.confidence_masks[0].numpy_view(), dtype=np.float32).reshape(self.SEG_H, self.SEG_W)
        if self._ema is None or self._ema.shape != m.shape:
            self._ema = m.copy()
        else:
            self._ema = 0.5 * self._ema + 0.5 * m  # temporal smoothing against flicker
        # Feather and sharpen the soft confidence at low resolution (cheap): <0.3 background, >0.7 person.
        soft = cv2.GaussianBlur(self._ema, (0, 0), sigmaX=1.0)
        soft = np.clip((soft - 0.3) / 0.4, 0.0, 1.0)
        h, w = rgb.shape[:2]
        return cv2.resize(soft, (w, h), interpolation=cv2.INTER_LINEAR)

    # -- backgrounds ---------------------------------------------------------------------------

    def _background(self, rgb: np.ndarray, mode: str, color: str, image: str, blur: int) -> np.ndarray | None:
        h, w = rgb.shape[:2]
        if mode == "blur":
            k = max(1.0, float(blur))
            small = cv2.resize(rgb, (w // 4, h // 4), interpolation=cv2.INTER_AREA)
            small = cv2.GaussianBlur(small, (0, 0), sigmaX=max(0.5, k / 4))
            return cv2.resize(small, (w, h), interpolation=cv2.INTER_LINEAR)
        if mode == "color":
            bg = np.empty_like(rgb)
            bg[:] = _hex_to_rgb(color)
            return bg
        if mode == "image":
            return self._load_image(image, w, h)
        return None

    def _load_image(self, path: str, w: int, h: int) -> np.ndarray | None:
        if not path:
            return None
        c = self._img_cache
        if c and c[0] == path and c[1] == (w, h):
            return c[2]
        if self._img_failed == path:
            return None
        try:
            data = np.fromfile(path, dtype=np.uint8)  # works with non-ASCII paths
            bgr = cv2.imdecode(data, cv2.IMREAD_COLOR)
            if bgr is None:
                raise ValueError("cannot decode image")
            img = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            img = _resize(fill_crop(img, w, h), w, h)
            img = np.ascontiguousarray(img)
            self._img_cache = (path, (w, h), img)
            self._img_failed = None
            return img
        except Exception as e:
            self._img_failed = path
            log.error("background image %r unusable: %s", path, e)
            return None

    def apply(self, rgb: np.ndarray) -> np.ndarray:
        with self._lock:
            mode, color, image, blur = self.mode, self.color, self.image_path, self.blur
        if mode not in ("blur", "color", "image"):
            self._ema = None
            return rgb
        try:
            bg = self._background(rgb, mode, color, image, blur)
            if bg is None:
                return rgb
            m = self._person_mask(rgb)
            if m is None:
                return rgb
            out = cv2.blendLinear(rgb, bg, m, 1.0 - m)
            return np.ascontiguousarray(out)
        except Exception as e:
            if not getattr(self, "_logged_apply", False):
                self._logged_apply = True
                log.error("background effect failed: %s", e)
            return rgb
