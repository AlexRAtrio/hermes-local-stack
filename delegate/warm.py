"""Keep the Hermes model loaded in Ollama, with a manual on/off switch.

Ollama unloads a model 5 minutes after its last request, and every request Hermes makes resets
that timer to 5 minutes. A background thread therefore re-asks Ollama once a minute to keep the
model loaded indefinitely (keep_alive = -1), loading it if needed, so tasks start immediately.

Switch it with warm.ps1 (on / off / status). "off" also unloads the model.
If a different model is loaded (e.g. you're using the local-llm lab), the thread leaves Ollama
alone rather than evict it; Qwen comes back once that model unloads.
"""
from __future__ import annotations

import json
import logging
import threading
import time
import urllib.request
from pathlib import Path

log = logging.getLogger("delegate.warm")


def _post(url: str, body: dict, timeout: float) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def _get(url: str, timeout: float = 5) -> dict:
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def same_model(a: str, b: str) -> bool:
    tag = lambda n: n if ":" in n.rsplit("/", 1)[-1] else n + ":latest"
    return tag(a) == tag(b)


def decide(enabled: bool, model: str, loaded: list[str]) -> str:
    """What the keep-warm loop should do: 'pin' (load / keep loaded), 'wait' or 'skip'."""
    if not enabled:
        return "skip"
    others = [m for m in loaded if not same_model(m, model)]
    return "wait" if others else "pin"


class KeepWarm:
    def __init__(self, flag_file: Path, model: str, ollama_url: str = "http://127.0.0.1:11434", interval: float = 60):
        self.flag_file, self.model, self.url, self.interval = flag_file, model, ollama_url, interval
        self._last = None

    def enabled(self) -> bool:
        try:
            return bool(json.loads(self.flag_file.read_text(encoding="utf-8")).get("enabled", True))
        except (OSError, ValueError):
            return True   # default: on

    def tick(self) -> str:
        try:
            loaded = [m["name"] for m in _get(f"{self.url}/api/ps").get("models", [])]
        except OSError:
            return self._note("ollama-down")
        action = decide(self.enabled(), self.model, loaded)
        if action == "pin":
            try:
                _post(f"{self.url}/api/generate", {"model": self.model, "keep_alive": -1}, timeout=600)
            except OSError as e:
                return self._note(f"pin-failed: {e}")
        return self._note(action)

    def _note(self, state: str) -> str:
        if state != self._last:   # log changes only
            log.info("keep-warm %s: %s", self.model, state)
            self._last = state
        return state

    def start(self) -> None:
        def loop():
            while True:
                self.tick()
                time.sleep(self.interval)
        threading.Thread(target=loop, name="keep-warm", daemon=True).start()
