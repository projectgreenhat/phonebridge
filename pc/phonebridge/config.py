"""Small JSON config in pc/data/ (gitignored): token, camera view options, last switch state."""
import json
import secrets
import threading
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
_PATH = DATA_DIR / "config.json"
_DEFAULTS = {"token": "", "rotation": "auto", "framing": "fill", "mirror": False, "mic": True, "cam": False,
             "bg_mode": "none", "bg_color": "#3b4252", "bg_image": "", "bg_blur": 25,
             "mic_gain_db": 10.0}


class Config:
    def __init__(self, path: Path = _PATH):
        self._path = path
        self._lock = threading.Lock()
        self._data = dict(_DEFAULTS)
        try:
            self._data.update(json.loads(path.read_text(encoding="utf-8-sig")))  # tolerate a BOM from editors
        except (OSError, ValueError):
            pass
        if len(self._data.get("token", "")) < 32:
            self._data["token"] = secrets.token_hex(16)
            self.save()

    def __getitem__(self, k):
        return self._data[k]

    def set(self, **kw):
        with self._lock:
            self._data.update(kw)
        self.save()

    def save(self):
        with self._lock:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, indent=2), encoding="utf-8")
            tmp.replace(self._path)
