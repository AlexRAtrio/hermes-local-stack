"""The one backend switch: local | blablador | anthropic, for everything Hermes does.

hermes-console's toggle runs this inside hermes-box, as root:

    python /app/backends.py status                   what is selected, which keys are there, Anthropic spend (JSON)
    python /app/backends.py set anthropic            select a backend
    python /app/backends.py local-model NAME [MODE]  the Ollama model the local backend uses (and its image mode)
    python /app/backends.py sync                     write the selection to Hermes's config again (at start-up)

The selection is kept in /app/data/backend.json, root-only, so Hermes can't change it: the delegate server reads it
for every new task, and the two guards let chats through only for the selected backend. `set` also points Hermes's
config.yaml at the backend (model.* plus two entries under providers:) in one write. Chats pick that up on their
next message (box/follow-backend), and a task that is already running finishes where it started.
"""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path

BACKENDS = ("local", "blablador", "anthropic")
DATA_DIR = Path(os.environ.get("DELEGATE_DATA", str(Path(__file__).resolve().parent / "data")))
BLABLADOR_MODEL = os.environ.get("BLABLADOR_MODEL", "alias-code")
ANTHROPIC_MODEL = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-5-5")
DUMMY_KEY = "set-by-the-guard"

# Hermes's names for the two guards. The context lengths are what Hermes plans for (it compresses a chat at about
# half): Sonnet takes 1M tokens, but re-sending that much on every call is what costs money.
PROVIDERS = {
    "blablador-guard": {
        "name": "Blablador", "api_mode": "chat_completions", "api_key": DUMMY_KEY,
        "base_url": f"http://127.0.0.1:{os.environ.get('BLABLADOR_GUARD_PORT', '11436')}/chat/v1",
        "models": {BLABLADOR_MODEL: {"context_length": int(os.environ.get("BLABLADOR_CONTEXT", "131072")),
                                     "supports_vision": False}}},
    "anthropic-guard": {
        "name": "Anthropic API", "api_mode": "anthropic_messages", "api_key": DUMMY_KEY,
        "base_url": f"http://127.0.0.1:{os.environ.get('ANTHROPIC_GUARD_PORT', '11437')}/chat/anthropic",
        "models": {ANTHROPIC_MODEL: {"context_length": int(os.environ.get("ANTHROPIC_CONTEXT", "200000")),
                                     "supports_vision": True}}},
}
REMOTE = {"blablador": ("blablador-guard", BLABLADOR_MODEL), "anthropic": ("anthropic-guard", ANTHROPIC_MODEL)}

# Runs as the hermes user in Hermes's own Python (config.yaml is its file): reads {"model", "image", "providers"}
# and writes them in one go, keeping the rest of the file. With "model": null it only reports what is there.
EDIT_CONFIG = """
import json, sys
from hermes_cli import config as c
want = json.load(sys.stdin)
path = c.get_config_path()
cfg = c.require_readable_config_before_write(path)
model = cfg.get("model")
model = dict(model) if isinstance(model, dict) else {"default": model or ""}
image = (cfg.get("agent") or {}).get("image_input_mode", "auto")
before = json.dumps(cfg, sort_keys=True, default=str)
if want["model"] is not None:
    if isinstance(cfg.get("model"), dict):      # in place, to keep the file's comments
        for key in set(cfg["model"]) - set(want["model"]):
            del cfg["model"][key]
        cfg["model"].update(want["model"])
    else:
        cfg["model"] = want["model"]
    cfg.setdefault("agent", {})["image_input_mode"] = want["image"]
    cfg.setdefault("providers", {}).update(want["providers"])
    plugins = cfg.setdefault("plugins", {})
    if want["plugin"] not in (plugins.get("enabled") or []):
        plugins["enabled"] = [*(plugins.get("enabled") or []), want["plugin"]]
    if json.dumps(cfg, sort_keys=True, default=str) != before:
        c._write_user_config(path, cfg)
print("CONFIG " + json.dumps({"model": model, "image": image}))
"""


class Error(Exception):
    pass


def state_file() -> Path:
    return DATA_DIR / "backend.json"


def read_state() -> dict:
    """{"backend", "local": {"model": {...}, "image": ...}}: "local" is Hermes's model block for Ollama, kept while
    another backend is selected."""
    try:
        state = json.loads(state_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    if state.get("backend") not in BACKENDS:
        # Before the first use of the toggle: what delegated tasks defaulted to (the old setting's "auto" meant
        # Blablador first).
        old = os.environ.get("DELEGATE_DEFAULT_BACKEND", "local").strip().lower()
        state["backend"] = {"auto": "blablador"}.get(old, old if old in BACKENDS else "local")
    return state


def write_state(state: dict) -> None:
    tmp = state_file().with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1), encoding="utf-8")
    tmp.replace(state_file())


def current() -> str:
    return read_state()["backend"]


def local_model() -> str:
    """The Ollama model of the local backend ("" before the first sync)."""
    return str(((read_state().get("local") or {}).get("model") or {}).get("default") or "")


def key_present(backend: str) -> bool:
    if backend == "local":
        return True
    path = os.environ.get(f"{backend.upper()}_KEY_FILE")
    try:
        return bool(path and Path(path).read_text(encoding="utf-8-sig").strip())
    except OSError:
        return False


def edit_config(model: dict | None, image: str = "auto") -> dict:
    """Run EDIT_CONFIG; returns {"model", "image"} as they were before."""
    home = os.environ.get("HERMES_HOME", "/opt/data")
    python = Path(os.environ.get("HERMES_BIN", "/opt/hermes/.venv/bin/hermes")).with_name("python")
    p = subprocess.run([*shlex.split(os.environ.get("HERMES_RUN_AS", "")), str(python), "-c", EDIT_CONFIG],
                       input=json.dumps({"model": model, "image": image, "providers": PROVIDERS,
                                         "plugin": "follow-backend"}),
                       capture_output=True, text=True, encoding="utf-8", timeout=60,
                       env={"PATH": os.environ.get("PATH", ""), "HOME": home, "HERMES_HOME": home,
                            "PYTHONPATH": "/opt/hermes"})
    line = next((l for l in p.stdout.splitlines() if l.startswith("CONFIG ")), "")
    if p.returncode or not line:
        raise Error("couldn't update Hermes's config: " + (p.stderr or p.stdout).strip()[-400:])
    return json.loads(line[7:])


def model_block(state: dict) -> tuple[dict, str]:
    """(Hermes's model: block, agent.image_input_mode) for the selected backend."""
    if state["backend"] == "local":
        return state["local"]["model"], state["local"].get("image", "auto")
    # On top of the local block rather than instead of it: removing a key from config.yaml would take the comments
    # after it along.
    provider, model = REMOTE[state["backend"]]
    entry = PROVIDERS[provider]
    block = {**state["local"]["model"], "default": model, "provider": provider, "base_url": entry["base_url"]}
    if "ollama_num_ctx" in block:      # Hermes caps every model's context at this, Ollama or not
        block["ollama_num_ctx"] = entry["models"][model]["context_length"]
    return block, "native" if state["backend"] == "anthropic" else "auto"


def sync(backend: str | None = None) -> dict:
    """Select `backend` (None = keep the selection) and make Hermes's config match it."""
    state = read_state()
    if backend is not None:
        if backend not in BACKENDS:
            raise Error(f"backend must be one of {', '.join(BACKENDS)}")
        if not key_present(backend):
            raise Error(f"no {backend.capitalize()} key in hermes-box: put {backend.upper()}_API_KEY in the "
                        "delegate's .env and run push-token.ps1")
        state["backend"] = backend
    now = edit_config(None)
    if now["model"].get("provider") not in PROVIDERS:      # the config has the local model: remember it
        state["local"] = now
    if not state.get("local"):
        raise Error("Hermes's local model settings are lost: set model.* in Hermes's config.yaml again")
    edit_config(*model_block(state))
    write_state(state)
    return state


def set_local_model(name: str, image: str = "auto") -> dict:
    state = sync()
    state["local"] = {"model": {**state["local"]["model"], "default": name}, "image": image}
    if state["backend"] == "local":
        edit_config(*model_block(state))
    write_state(state)
    return state


def status() -> dict:
    try:
        spend = json.loads((DATA_DIR / "anthropic_spend.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        spend = {}
    now = time.strftime("%Y-%m", time.gmtime())
    month = (spend.get("months") or {}).get(now) or {}
    return {"backend": current(), "keys": {b: key_present(b) for b in BACKENDS},
            "models": {"local": local_model(), "blablador": BLABLADOR_MODEL, "anthropic": ANTHROPIC_MODEL},
            "anthropic": {"month": now, "usd": month.get("usd", 0.0), "calls": month.get("calls", 0),
                          "last_error": spend.get("last_error"),
                          "month_limit": float(os.environ.get("ANTHROPIC_MONTH_USD", "90")),
                          "job_limit": float(os.environ.get("ANTHROPIC_JOB_USD", "3"))}}


def main(argv: list[str]) -> int:
    try:
        if argv[:1] == ["set"] and len(argv) == 2:
            sync(argv[1])
        elif argv[:1] == ["local-model"] and len(argv) in (2, 3):
            set_local_model(*argv[1:])
        elif argv == ["sync"]:
            sync()
        elif argv != ["status"]:
            print(__doc__, file=sys.stderr)
            return 2
    except (Error, OSError, subprocess.SubprocessError) as e:
        print(e, file=sys.stderr)
        return 1
    print(json.dumps(status()))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
