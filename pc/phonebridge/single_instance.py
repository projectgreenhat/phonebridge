"""One running copy, and a launch that always ends with a working window.

A second launch sends "show". The running copy answers "hi" at once (the process is alive) and "ok" once the Tk
thread has really shown the window. If either is missing it is stuck, and the new launch replaces it.
"""
import ctypes
import logging
import os
import socket
import subprocess
import threading
import time

log = logging.getLogger(__name__)
PORT = 27190
READY_WAIT = 12   # the running copy may itself still be starting (slow right after login)
SHOW_WAIT = 4
HI_WAIT = 3
CLIENT_WAIT = READY_WAIT + SHOW_WAIT + 2


def try_bind(port: int = PORT) -> socket.socket | None:
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", port)); s.listen(4)
        return s
    except OSError:
        s.close()
        return None


class Listener:
    """Answers other launches. `window` is set once the UI exists."""

    def __init__(self, guard: socket.socket, ready_wait: float = READY_WAIT, show_wait: float = SHOW_WAIT):
        self._guard, self._ready_wait, self._show_wait = guard, ready_wait, show_wait
        self._window = None
        self._ready = threading.Event()
        threading.Thread(target=self._run, name="single-instance", daemon=True).start()

    def set_window(self, window):
        self._window = window
        self._ready.set()

    def _run(self):
        while True:
            try:
                c, _ = self._guard.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(c,), daemon=True).start()

    def _serve(self, c: socket.socket):
        with c:
            try:
                c.settimeout(2)
                if not c.recv(64).startswith(b"show"):
                    return
                c.sendall(b"hi\n")
                if self._ready.wait(self._ready_wait) and self._window.request_show().wait(self._show_wait):
                    c.sendall(b"ok\n")
            except OSError:
                pass


def ask_to_show(port: int = PORT, timeout: float = CLIENT_WAIT) -> bool:
    """True if the running copy confirmed that its window is on screen."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=2) as c:
            c.settimeout(min(HI_WAIT, timeout))
            c.sendall(b"show\n")
            got = c.recv(16)
            if not got.startswith(b"hi"):
                return False
            c.settimeout(timeout)
            return b"ok" in got or c.recv(16).startswith(b"ok")
    except OSError:
        return False


def take_over(port: int = PORT) -> tuple[socket.socket | None, bool]:
    """For a launch that got no answer. Returns (guard, shown): guard if we replaced the stuck copy, or shown=True
    if another launch did so meanwhile (someone clicking the shortcut repeatedly) and its window is up."""
    k = ctypes.WinDLL("kernel32")
    k.CreateMutexW.restype = ctypes.c_void_p
    k.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p)
    k.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_uint)
    k.ReleaseMutex.argtypes = k.CloseHandle.argtypes = (ctypes.c_void_p,)
    h = k.CreateMutexW(None, 0, f"Local\\PhoneBridge-takeover-{port}")
    waited = k.WaitForSingleObject(h, 0) != 0
    if waited:
        k.WaitForSingleObject(h, 60_000)
    try:
        if waited and ask_to_show(port):
            return None, True
        return try_bind(port) or replace_stuck(port), False
    finally:
        k.ReleaseMutex(h); k.CloseHandle(h)


def replace_stuck(port: int = PORT) -> socket.socket | None:
    """End the stuck copy and take its place. Only ever ends a process whose command line is PhoneBridge's."""
    script = (f"$p=(Get-NetTCPConnection -LocalPort {port} -State Listen -ErrorAction SilentlyContinue).OwningProcess | "
              "Select-Object -First 1; if($p){$c=Get-CimInstance Win32_Process -Filter \"ProcessId=$p\"; "
              f"if($p -ne {os.getpid()} -and $c.Name -like 'python*' -and $c.CommandLine -match '-m phonebridge')"
              "{Stop-Process -Id $p -Force; 'ended ' + $p}}")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True,
                           text=True, timeout=30, stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
        log.warning("running copy did not respond: %s", r.stdout.strip() or "could not identify it")
    except (OSError, subprocess.SubprocessError) as e:
        log.error("could not end the stuck copy: %s", e)
    for _ in range(20):
        s = try_bind(port)
        if s:
            return s
        time.sleep(0.25)
    return None
