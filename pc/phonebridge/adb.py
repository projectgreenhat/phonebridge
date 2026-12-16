"""Thin wrapper around adb: find the phone, keep port forwards alive, start the phone service."""
import logging
import os
import shutil
import subprocess
from pathlib import Path

from . import AUDIO_PORT, CONTROL_PORT, PACKAGE, VIDEO_PORT

log = logging.getLogger(__name__)
PORTS = (CONTROL_PORT, AUDIO_PORT, VIDEO_PORT)
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def find_adb() -> str:
    winget_link = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links" / "adb.exe"
    for cand in (os.environ.get("PHONEBRIDGE_ADB"), str(Path.home() / "platform-tools" / "adb.exe"), shutil.which("adb"),
                 str(winget_link)):
        if cand and Path(cand).exists():
            return cand
    raise FileNotFoundError("adb not found: run setup.ps1 again, or install Android platform-tools")


class Adb:
    def __init__(self, path: str | None = None):
        self.path = path or find_adb()

    def run(self, *args: str, timeout: float = 10) -> tuple[int, str]:
        try:
            p = subprocess.run([self.path, *args], capture_output=True, text=True, timeout=timeout,
                               creationflags=_NO_WINDOW)
            return p.returncode, (p.stdout + p.stderr).strip()
        except subprocess.TimeoutExpired:
            return -1, "timeout"

    def device(self) -> str | None:
        """Serial of the first authorised device, or None."""
        rc, out = self.run("devices")
        if rc != 0:
            return None
        for line in out.splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 2 and parts[1] == "device":
                return parts[0]
        return None

    def device_problem(self) -> str | None:
        """Human hint when a phone is attached but not usable (unauthorized/offline)."""
        _, out = self.run("devices")
        for line in out.splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 2 and parts[1] in ("unauthorized", "offline"):
                return f"Phone is {parts[1]}: accept the USB debugging prompt on the phone"
        return None

    def ensure_forwards(self, serial: str) -> bool:
        """(Re)create our forwards. Other tools (Camo Studio's old adb) restart the server and wipe them."""
        _, out = self.run("-s", serial, "forward", "--list")
        have = {line.split()[1] for line in out.splitlines() if line.startswith(serial)}
        ok = True
        for p in PORTS:
            if f"tcp:{p}" not in have:
                rc, msg = self.run("-s", serial, "forward", f"tcp:{p}", f"tcp:{p}")
                if rc != 0:
                    log.warning("forward tcp:%s failed: %s", p, msg)
                    ok = False
                else:
                    log.info("forward tcp:%s created", p)
        return ok

    def is_installed(self, serial: str) -> bool:
        _, out = self.run("-s", serial, "shell", "pm", "list", "packages", PACKAGE)
        return f"package:{PACKAGE}" in out

    def start_service(self, serial: str, token: str) -> str:
        _, out = self.run("-s", serial, "shell", "am", "start-foreground-service",
                          "-n", f"{PACKAGE}/.BridgeService", "--es", "token", token)
        log.info("start service: %s", out.replace(token, "<token>"))
        return out
