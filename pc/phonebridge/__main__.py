"""Entry point: `python -m phonebridge` (tray) or `python -m phonebridge --headless` (console, for testing)."""
import argparse
import ctypes
import logging
import logging.handlers
import os
import subprocess
import sys
import threading
import time

from . import single_instance
from .bridge import Bridge
from .config import DATA_DIR, Config

log = logging.getLogger("phonebridge")


def _log_crashes():
    """pythonw has no console: without this, an error in any thread would vanish without a trace."""
    sys.excepthook = lambda t, e, tb: log.critical("crashed", exc_info=(t, e, tb))
    threading.excepthook = lambda a: log.error("thread %s crashed", a.thread.name if a.thread else "?",
                                               exc_info=(a.exc_type, a.exc_value, a.exc_traceback))


def _alert(text: str):
    ctypes.windll.user32.MessageBoxW(None, text, "PhoneBridge", 0x10 | 0x10000)  # error icon, foreground


def main() -> int:
    ap = argparse.ArgumentParser(prog="phonebridge")
    ap.add_argument("--headless", action="store_true", help="no tray icon; log to console")
    ap.add_argument("--mic", choices=["on", "off"]); ap.add_argument("--cam", choices=["on", "off"])
    ap.add_argument("--show", action="store_true", help="open the window at start (used by the desktop shortcut)")
    args = ap.parse_args()

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    handlers = [logging.handlers.RotatingFileHandler(DATA_DIR / "phonebridge.log", maxBytes=1_000_000, backupCount=2,
                                                     encoding="utf-8")]
    if args.headless or sys.stdout:
        handlers.append(logging.StreamHandler(sys.stdout))
    logging.basicConfig(level=logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    _log_crashes()

    # One instance only: a second copy would fight over the ports and the virtual camera.
    guard = single_instance.try_bind()
    if guard is None:
        if args.headless:
            log.error("PhoneBridge is already running")
            return 1
        if single_instance.ask_to_show():
            return 0
        guard, shown = single_instance.take_over()
        if shown:
            return 0
        if guard is None:
            log.error("could not replace the running copy")
            _alert("PhoneBridge is already running but isn't responding, and it couldn't be restarted.\n\n"
                   "End 'pythonw.exe' in Task Manager, then open PhoneBridge again.")
            return 1
        args.show = True  # the user launched it to get the window
    listener = single_instance.Listener(guard)

    cfg = Config()
    if args.mic:
        cfg.set(mic=args.mic == "on")
    if args.cam:
        cfg.set(cam=args.cam == "on")
    bridge = Bridge(cfg)
    if args.headless:
        try:
            while True:
                time.sleep(5)
                logging.info("status=%s mic=%s cam=%s audio_level=%.3f video_frames=%d", bridge.status,
                             bridge.phone.get("mic"), bridge.phone.get("cam"), bridge.audio.level, bridge.video.frames)
        except KeyboardInterrupt:
            bridge.stop()
        return 0
    import tkinter as tk
    from .tray import Tray
    from .window import Window
    root = tk.Tk()
    win = Window(bridge, root)
    tray = Tray(bridge, on_open=win.request_show, on_quit=win.request_quit)

    def on_quit():
        bridge.stop()
        tray.stop()
    win.on_quit = on_quit
    listener.set_window(win)
    tray.run()
    if args.show:
        win.request_show()
    try:
        win.mainloop()
    except KeyboardInterrupt:
        on_quit()
    time.sleep(0.5)  # let the virtual camera and sound device close
    guard.close()
    if win.restart:
        log.info("restarting")
        subprocess.Popen([sys.executable, "-m", "phonebridge", "--show"], cwd=DATA_DIR.parent)
    logging.shutdown()
    os._exit(0)  # a library thread that won't stop must not leave an invisible copy running


if __name__ == "__main__":
    sys.exit(main())
