"""Keeps the "Hermes Console" desktop shortcut's colour in step with Ollama (the shortcut itself, which
opens the console, is created by hermes-console's make-shortcut.ps1 with the icons in assets/): green while the model is
loaded (in RAM/VRAM), gray when it isn't, whatever loaded or unloaded it (the icon, keep-warm, a
delegated task, Ollama's 5-minute unload). Runs as a thread in host_helper.py.
"""
from __future__ import annotations

import ctypes
import json
import logging
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

from warm import same_model

log = logging.getLogger("delegate.icon")
SHORTCUT_NAME = "Hermes Console.lnk"


def desktop_dir() -> Path:
    buf = ctypes.create_unicode_buffer(260)
    ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, buf)   # CSIDL_DESKTOPDIRECTORY
    return Path(buf.value)


def model_loaded(model: str, ollama_url: str) -> bool | None:
    try:
        with urllib.request.urlopen(f"{ollama_url}/api/ps", timeout=5) as r:
            names = [m["name"] for m in json.loads(r.read() or b"{}").get("models", [])]
    except OSError:
        return None   # Ollama not running: leave the icon alone
    return any(same_model(n, model) for n in names)


def set_icon(lnk: Path, ico: Path) -> bool:
    # WScript.Shell is the simplest way to rewrite a .lnk without extra Python packages.
    script = (f"$s = (New-Object -ComObject WScript.Shell).CreateShortcut('{lnk}'); "
              f"$s.IconLocation = '{ico},0'; $s.Save()")
    done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                          capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if done.returncode != 0:
        log.warning("couldn't update %s: %s", lnk, done.stderr.decode(errors="replace").strip()[-200:])
        return False
    # Tell Explorer the item changed so the desktop redraws the icon now.
    ctypes.windll.shell32.SHChangeNotify(0x00002000, 0x0005, ctypes.c_wchar_p(str(lnk)), None)  # UPDATEITEM, PATHW
    return True


class IconSync:
    def __init__(self, assets: Path, model: str, ollama_url: str = "http://127.0.0.1:11434", interval: float = 10):
        self.assets, self.model, self.url, self.interval = assets, model, ollama_url, interval
        self._shown: bool | None = None

    def tick(self) -> None:
        loaded = model_loaded(self.model, self.url)
        lnk = desktop_dir() / SHORTCUT_NAME
        if loaded is None or not lnk.exists():
            return
        if loaded == self._shown:
            return
        ico = self.assets / ("model-on.ico" if loaded else "model-off.ico")
        if set_icon(lnk, ico):
            log.info("desktop icon: %s", "loaded (green)" if loaded else "not loaded (gray)")
            self._shown = loaded

    def start(self) -> None:
        if sys.platform != "win32":
            return

        def loop():
            while True:
                try:
                    self.tick()
                except Exception:   # never let the icon kill the helper
                    log.exception("icon sync failed")
                time.sleep(self.interval)
        threading.Thread(target=loop, name="icon-sync", daemon=True).start()
