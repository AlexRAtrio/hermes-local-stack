"""Windows-side helper for hermes-delegate (Hermes itself runs in the hermes-box container).

One process, started at logon by Task Scheduler (install-autostart.ps1):
  - ollama-guard: filtered proxy that is the container's only way to reach Ollama
  - keep-warm:    keeps the Hermes model loaded in Ollama (switch in hermes-console or with warm.ps1)
  - keep-awake:   stops Windows sleeping while plugged in
  - icon sync:    the "Hermes Console" desktop icon is green while the model is loaded, gray when not
"""
from __future__ import annotations

import ctypes
import logging
import os
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
(ROOT / "logs").mkdir(exist_ok=True)
if sys.stdout is None or sys.stderr is None:   # started by pythonw: no console
    sys.stdout = sys.stderr = open(ROOT / "logs" / "console.log", "a", encoding="utf-8", buffering=1)

from desktop_icon import IconSync  # noqa: E402
from ollama_guard import serve   # noqa: E402
from warm import KeepWarm         # noqa: E402

log = logging.getLogger("delegate")


def load_env(path: Path) -> None:
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.strip().partition("=")
            if sep and not key.startswith("#"):
                os.environ.setdefault(key.strip(), value.strip().strip('"'))


def keep_awake_while_plugged_in() -> None:
    """Stop Windows from sleeping while on AC power. No system setting is changed:
    the request ends when this process stops or the laptop goes on battery."""
    if sys.platform != "win32":
        return
    ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001

    class PowerStatus(ctypes.Structure):
        _fields_ = [("ACLineStatus", ctypes.c_byte), ("BatteryFlag", ctypes.c_byte),
                    ("BatteryLifePercent", ctypes.c_byte), ("SystemStatusFlag", ctypes.c_byte),
                    ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]

    def loop():
        status, holding = PowerStatus(), None
        while True:
            ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status))
            on_ac = status.ACLineStatus == 1
            if on_ac != holding:
                flags = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on_ac else 0)
                ctypes.windll.kernel32.SetThreadExecutionState(flags)
                log.info("keep-awake %s", "on (plugged in)" if on_ac else "off (on battery)")
                holding = on_ac
            time.sleep(60)

    threading.Thread(target=loop, name="keep-awake", daemon=True).start()


if __name__ == "__main__":
    load_env(ROOT / ".env")
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.FileHandler(ROOT / "logs" / "host.log", encoding="utf-8"), logging.StreamHandler()])
    keep_awake_while_plugged_in()
    model = os.environ.get("DELEGATE_MODEL", "qwen3.5-9b-agent")
    KeepWarm(ROOT / "data" / "warm.json", model).start()
    IconSync(ROOT / "assets", model).start()
    serve(int(os.environ.get("GUARD_PORT", "11435"))).serve_forever()
