"""System-tray UI: Microphone / Camera switches and camera view options."""
import ctypes
import logging
import os
import threading

import pystray
from PIL import Image, ImageDraw
from pystray._util import win32

from .bridge import Bridge
from .config import DATA_DIR

log = logging.getLogger(__name__)

GREY, GREEN, BLUE, RED = (140, 140, 140), (46, 160, 67), (40, 110, 230), (210, 60, 60)


def _icon(mic: bool, cam: bool, connected: bool) -> Image.Image:
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    colour = (BLUE if cam else GREEN if mic else (90, 90, 90)) if connected else GREY
    d.ellipse((4, 4, 60, 60), fill=colour)
    # microphone glyph
    d.rounded_rectangle((25, 13, 39, 37), radius=7, fill="white")
    d.arc((19, 22, 45, 45), start=0, end=180, fill="white", width=3)
    d.line((32, 45, 32, 52), fill="white", width=3)
    if not connected:
        d.line((14, 50, 50, 14), fill=RED, width=5)
    return img


class _Icon(pystray.Icon):
    """pystray adds the icon once and ignores failure, which happens when Windows is busy (e.g. right after login)
    and left the app running with no icon. ensure() checks that the icon exists and adds it again if not."""

    def _message(self, code, flags, **kwargs):
        self.last_ok = bool(win32.Shell_NotifyIcon(code, win32.NOTIFYICONDATAW(
            cbSize=ctypes.sizeof(win32.NOTIFYICONDATAW), hWnd=self._hwnd, hID=id(self) & 0xFFFFFFFF, uFlags=flags,
            **kwargs)))
        return self.last_ok

    def ensure(self) -> bool:
        """True if the icon was already there."""
        if not self.visible or self._message(win32.NIM_MODIFY, win32.NIF_TIP, szTip=self.title):
            return True
        self._show()
        return False


class Tray:
    def __init__(self, bridge: Bridge, on_open=None, on_quit=None):
        self.b = bridge
        self._stopped = threading.Event()
        self._on_open = on_open or (lambda: None)   # must be thread-safe (pystray calls from its own thread)
        self._on_quit = on_quit or (lambda: None)
        self.icon = _Icon("PhoneBridge", _icon(False, False, False), "PhoneBridge", menu=self._menu())
        bridge.listeners.append(self.refresh)

    def _menu(self):
        b, cfg = self.b, self.b.cfg
        on = lambda k: lambda _i: bool(b.phone.get(k)) if b.connected else b.want[k]
        def setter(**kw):
            return lambda: (cfg.set(**kw), self.refresh())
        rot = lambda label, val: pystray.MenuItem(label, setter(rotation=val),
                                                  checked=lambda _i, v=val: cfg["rotation"] == v, radio=True)
        frm = lambda label, val: pystray.MenuItem(label, setter(framing=val),
                                                  checked=lambda _i, v=val: cfg["framing"] == v, radio=True)
        return pystray.Menu(
            pystray.MenuItem("Open window", lambda: self._on_open(), default=True),
            pystray.MenuItem(lambda _i: b.status, None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Microphone", lambda: b.set_mic(not b.want["mic"]), checked=on("mic")),
            pystray.MenuItem("Camera", lambda: b.set_cam(not b.want["cam"]), checked=on("cam")),
            pystray.MenuItem(lambda _i: f"Switch to {'back' if b.phone.get('facing') == 'front' else 'front'} camera",
                             lambda: b.flip(), enabled=lambda _i: b.connected),
            pystray.MenuItem("Rotation", pystray.Menu(
                rot("Auto", "auto"), rot("0°", 0), rot("90°", 90), rot("180°", 180), rot("270°", 270))),
            pystray.MenuItem("Framing", pystray.Menu(frm("Fill", "fill"), frm("Fit", "fit"))),
            pystray.MenuItem("Mirror", lambda: (cfg.set(mirror=not cfg["mirror"]), self.refresh()),
                             checked=lambda _i: cfg["mirror"]),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Open log folder", lambda: os.startfile(DATA_DIR)),
            pystray.MenuItem("Quit", self._quit),
        )

    def refresh(self):
        b = self.b
        mic, cam = bool(b.phone.get("mic")), bool(b.phone.get("cam"))
        self.icon.icon = _icon(mic, cam, b.connected)
        parts = [b.status]
        if b.connected:
            parts.append(f"Mic {'on' if mic else 'off'} · Camera {'on' if cam else 'off'}")
        self.icon.title = "PhoneBridge — " + " · ".join(parts)
        self.icon.update_menu()

    def _quit(self):
        self._on_quit()

    def run(self):
        """Non-blocking: the Tk mainloop owns the main thread."""
        self.icon.run_detached()
        threading.Thread(target=self._watch, name="tray-watch", daemon=True).start()

    def _watch(self):
        while not self._stopped.wait(5):
            try:
                if not self.icon.ensure():
                    log.warning("tray icon was missing; added again: %s", "ok" if self.icon.last_ok else "failed, will retry")
            except Exception:
                log.exception("tray icon check failed")

    def stop(self):
        self._stopped.set()
        self.icon.stop()
