"""Entry point: `python -m phonebridge` (tray) or `python -m phonebridge --headless` (console, for testing)."""
import argparse
import logging
import logging.handlers
import socket
import sys
import threading
import time

from .bridge import Bridge
from .config import DATA_DIR, Config

SINGLE_INSTANCE_PORT = 27190


def _listen(guard: socket.socket, callbacks: list):
    while True:
        try:
            c, _ = guard.accept()
        except OSError:
            return
        try:
            c.settimeout(2)
            if c.recv(64).startswith(b"show"):
                for cb in list(callbacks):
                    cb()
        except OSError:
            pass
        finally:
            c.close()


def main() -> int:
    ap = argparse.ArgumentParser(prog="phonebridge")
    ap.add_argument("--headless", action="store_true", help="no tray icon; log to console")
    ap.add_argument("--mic", choices=["on", "off"]); ap.add_argument("--cam", choices=["on", "off"])
    args = ap.parse_args()

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    handlers = [logging.handlers.RotatingFileHandler(DATA_DIR / "phonebridge.log", maxBytes=1_000_000, backupCount=2,
                                                     encoding="utf-8")]
    if args.headless or sys.stdout:
        handlers.append(logging.StreamHandler(sys.stdout))
    logging.basicConfig(level=logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    # One instance only: a second copy would fight over the ports and the virtual camera.
    guard = socket.socket()
    try:
        guard.bind(("127.0.0.1", SINGLE_INSTANCE_PORT))
        guard.listen(4)
    except OSError:
        # Ask the running instance to show its window, then leave.
        try:
            with socket.create_connection(("127.0.0.1", SINGLE_INSTANCE_PORT), timeout=2) as c:
                c.sendall(b"show\n")
        except OSError:
            logging.error("PhoneBridge is already running")
            return 1
        return 0
    show_requests: list = []  # callbacks run when another launch asks us to show the window
    threading.Thread(target=_listen, args=(guard, show_requests), name="single-instance", daemon=True).start()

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
    show_requests.append(win.request_show)
    tray.run()
    try:
        win.mainloop()
    except KeyboardInterrupt:
        on_quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
