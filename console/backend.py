"""What hermes-console does, without the web part: talks to Docker (hermes-box), Ollama and the
hermes-delegate folder on this laptop. Standard library only.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

DELEGATE_DIR = Path(os.environ.get("HERMES_DELEGATE_DIR", str(Path(__file__).resolve().parent.parent / "delegate")))
CONTAINER = os.environ.get("HERMES_CONTAINER", "hermes-box")
OLLAMA = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
GUARD = "http://127.0.0.1:11435"
MIN_CTX = 65536           # Hermes refuses to start with less context than this
CHAT_TOOLSETS = "web,terminal,file,browser,code_execution,todo"
WORKDIR = "/opt/data/workspace"
IMAGE_DIR = WORKDIR + "/.console-images"   # images attached in the console chat, readable by Hermes
IMAGE_TYPES = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class Error(Exception):
    """A failure worth showing to the user as is."""


# ------------------------------------------------------------------ plumbing

def run(args: list[str], timeout: float = 30, input: str | None = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=timeout, input=input, creationflags=NO_WINDOW)
    except FileNotFoundError:
        raise Error(f"{args[0]} not found. Is it installed and on PATH?")
    except subprocess.TimeoutExpired:
        raise Error(f"{' '.join(args[:3])} ... took longer than {timeout:.0f}s")


def dexec(*cmd: str, user: str | None = None, timeout: float = 30, input: str | None = None) -> str:
    """Run a command inside the container; return stdout or raise Error with stderr."""
    args = ["docker", "exec", *(["-i"] if input is not None else []), *(["-u", user] if user else []),
            CONTAINER, *cmd]
    p = run(args, timeout=timeout, input=input)
    if p.returncode != 0:
        err = "\n".join(l for l in (p.stderr or p.stdout).splitlines() if "install out of sync" not in l)
        raise Error(err.strip()[-600:] or f"exit code {p.returncode}")
    return p.stdout


def ollama(path: str, body: dict | None = None, timeout: float = 10, base: str = OLLAMA) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        raise Error(f"Ollama {path}: {e.code} {e.read().decode('utf-8', 'replace')[:300]}")
    except OSError as e:
        raise Error(f"Ollama isn't answering at {base} ({e})")
    lines = [l for l in raw.splitlines() if l.strip()]
    return json.loads(lines[-1]) if lines else {}


def read_env() -> dict[str, str]:
    out = {}
    path = DELEGATE_DIR / ".env"
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            key, sep, value = line.strip().partition("=")
            if sep and not key.startswith("#"):
                out[key.strip()] = value.strip().strip('"')
    return out


def set_env_value(key: str, value: str) -> None:
    """Set KEY=value in hermes-delegate's .env, keeping every other line (and the token) as it is."""
    path = DELEGATE_DIR / ".env"
    lines = path.read_text(encoding="utf-8-sig").splitlines() if path.exists() else []
    for i, line in enumerate(lines):
        if line.strip().startswith(f"{key}="):
            lines[i] = f"{key}={value}"
            break
    else:
        lines.append(f"{key}={value}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def delegate_model() -> str:
    """The model the Windows helper keeps warm and whose state the desktop icon shows."""
    return read_env().get("DELEGATE_MODEL", "qwen3.5-9b-agent")


def config_model(config_text: str) -> str:
    """model.default from Hermes's config.yaml (same parsing as hermes-delegate's server.py)."""
    block = re.search(r"^model:[^\n]*\n((?:[ \t]+[^\n]*\n|[ \t]*\n)*)", config_text, re.M)
    m = block and re.search(r"^[ \t]+(?:default|model):[ \t]*[\"']?([^\"'\n#]+?)[\"']?[ \t]*(?:#.*)?$",
                            block.group(1), re.M)
    return m.group(1).strip() if m else ""


def hermes_model() -> str:
    return config_model(dexec("cat", "/opt/data/config.yaml"))


def same_model(a: str, b: str) -> bool:
    norm = lambda n: n if ":" in n else n + ":latest"
    return norm(a) == norm(b)


# ------------------------------------------------------------------ the backend toggle (delegate/backends.py)

BACKEND_NAMES = {"local": "Local", "blablador": "Blablador", "anthropic": "Anthropic"}


def backend_tool(*args: str) -> dict:
    """Run backends.py in hermes-box (as root: the selection is out of Hermes's reach); returns its status."""
    out = dexec("/app/.venv/bin/python", "/app/backends.py", *args, user="root", timeout=90)
    try:
        return json.loads(out.strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise Error("unexpected answer from backends.py: " + out[-300:])


def backend_status() -> dict:
    """{"backend", "keys", "models", "anthropic": {"usd", "month_limit", "job_limit", "last_error", ...}}"""
    return backend_tool("status")


def set_backend(name: str) -> dict:
    """Select where everything runs: new delegated tasks, and every chat from its next message."""
    if name not in BACKEND_NAMES:
        raise Error("pick local, blablador or anthropic")
    out = backend_tool("set", name)
    message = f"{BACKEND_NAMES[name]} is on ({out['models'].get(name) or '?'}): new tasks and the next message of any chat use it."
    if name == "local":
        message += " The model loads on demand (about 20 s) unless it's loaded."
    else:     # give the laptop its memory back
        try:
            _write_warm(False)
            if ollama("/api/ps").get("models"):
                unload_model()
                message += " The local model was unloaded."
        except Error:
            pass      # Ollama isn't running: nothing loaded
    return out | {"message": message}


# ------------------------------------------------------------------ status

def warm_enabled() -> bool:
    try:
        return bool(json.loads((DELEGATE_DIR / "data" / "warm.json").read_text(encoding="utf-8-sig"))["enabled"])
    except (OSError, ValueError, KeyError):
        return True   # warm.py's default


def status() -> dict:
    out: dict = {"delegate_model": delegate_model(), "keep_warm": warm_enabled()}
    p = run(["docker", "inspect", "-f", "{{.State.Status}}|{{.State.StartedAt}}", CONTAINER], timeout=10)
    if p.returncode == 0:
        state, started = p.stdout.strip().split("|", 1)
        out["container"] = {"state": state, "started": started[:19].replace("T", " ") + " UTC"}
    else:
        out["container"] = {"state": "missing" if "No such" in p.stderr else "docker not running"}
    try:
        out["ollama"] = {"version": ollama("/api/version", timeout=3).get("version"), "loaded": [
            {"name": m["name"], "gb": round(m["size"] / 2**30, 1),
             "gpu_pct": round(100 * m.get("size_vram", 0) / m["size"]) if m.get("size") else 0,
             "until": m.get("expires_at", "")[:19].replace("T", " ")}
            for m in ollama("/api/ps", timeout=3).get("models", [])]}
    except Error as e:
        out["ollama"] = {"error": str(e)}
    out["model_loaded"] = any(same_model(m["name"], out["delegate_model"]) for m in out["ollama"].get("loaded", []))
    try:
        ollama("/api/version", timeout=3, base=GUARD)
        out["helper"] = True
    except Error:
        out["helper"] = False
    if out["container"]["state"] == "running":
        try:
            out["backend"] = backend_status()
            out["hermes_model"] = out["backend"]["models"]["local"]
        except Error as e:
            out["hermes_model_error"] = str(e)
    out["funnel"] = funnel()
    return out


def funnel() -> dict:
    try:
        p = run(["tailscale", "funnel", "status"], timeout=6)
    except Error as e:
        return {"on": False, "detail": str(e)}
    urls = re.findall(r"(https://\S+)\s+\(Funnel on\)", p.stdout)
    return {"on": bool(urls), "url": (urls[0] + "/mcp") if urls else "",
            "detail": "" if urls else (p.stdout or p.stderr).strip()[:200]}


# ------------------------------------------------------------------ model in memory

def _write_warm(enabled: bool) -> None:
    path = DELEGATE_DIR / "data" / "warm.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"enabled": enabled}), encoding="utf-8")


def load_model() -> str:
    """Keep the model loaded from now on (keep-warm on), and load it now."""
    _write_warm(True)
    model = delegate_model()
    threading.Thread(target=lambda: _quiet(ollama, "/api/generate", {"model": model, "keep_alive": -1}, 600),
                     daemon=True).start()
    return f"Loading {model} (about 20 s); it stays loaded until you unload it."


def unload_model() -> str:
    _write_warm(False)
    model = delegate_model()
    ollama("/api/generate", {"model": model, "keep_alive": 0}, timeout=30)
    return f"{model} unloaded. Tasks still work: they load it on demand and it unloads 5 minutes later."


# ------------------------------------------------------------------ stop everything

DELEGATE_URL = os.environ.get("DELEGATE_URL", "http://127.0.0.1:8765/mcp")
HERMES_BIN = "/opt/hermes/.venv/bin/hermes"


def delegate_tool(name: str, arguments: dict, timeout: float = 15) -> list:
    """Call one of the delegate's MCP tools (its server is stateless, so one POST is enough) with the bearer
    token from the delegate's .env. Returns the tool's content items, each JSON-decoded when it can be."""
    token = read_env().get("DELEGATE_TOKEN", "")
    if not token:
        raise Error("DELEGATE_TOKEN isn't set in the delegate's .env")
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
    req = urllib.request.Request(DELEGATE_URL, data=json.dumps(body).encode(), headers={
        "Content-Type": "application/json", "Accept": "application/json, text/event-stream",
        "Authorization": "Bearer " + token, "MCP-Protocol-Version": "2025-06-18"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            out = json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise Error(f"the delegate answered HTTP {e.code}")
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise Error(f"the delegate isn't answering ({e})")
    if "error" in out:
        raise Error(str(out["error"].get("message", out["error"]))[:300])
    items = []
    for c in (out.get("result") or {}).get("content") or []:
        try:
            items.append(json.loads(c.get("text", "")))
        except ValueError:
            items.append(c.get("text", ""))
    return items


def cancel_delegate_tasks() -> list[str]:
    """Cancel every queued and running delegated task, queued first so none starts meanwhile."""
    tasks = [t for t in delegate_tool("list_tasks", {"limit": 200}) if isinstance(t, dict)]
    live = sorted((t for t in tasks if t.get("status") in ("queued", "running")),
                  key=lambda t: t.get("status") != "queued")
    for t in live:
        delegate_tool("cancel_task", {"task_id": t["task_id"]})
    return [t["task_id"] for t in live]


def kill_hermes_processes() -> int:
    """Kill every process of the hermes user in hermes-box: the gateway (where every agent loop runs: delegated
    tasks, console chats, Webapp sessions, cron runs, and their Blablador and Ollama calls), `hermes chat`
    clients and terminal sessions, and the commands and browsers the agents started. The delegate server runs
    as root and stays up. Returns how many processes were killed."""
    killed = 0
    for _ in range(3):   # a dying gateway can still spawn a child; go again until none is left
        pids = _hermes_pids()
        if not pids:
            return killed
        killed += len(pids)
        run(["docker", "exec", "-u", "root", CONTAINER, "pkill", "-KILL", "-u", "hermes"], timeout=15)
        time.sleep(1)
    if _hermes_pids():
        raise Error("some Hermes processes are still running in hermes-box after three tries")
    return killed


def _hermes_pids() -> list[str]:
    p = run(["docker", "exec", "-u", "root", CONTAINER, "pgrep", "-u", "hermes"], timeout=15)
    if p.returncode > 1:   # 1 = none found
        raise Error("pgrep failed in hermes-box: " + (p.stderr or p.stdout).strip()[-300:])
    return p.stdout.split()


def start_gateway() -> None:
    """Start Hermes's gateway again (empty: no agent running), so the Hermes tab and new tasks work."""
    p = run(["docker", "exec", "-d", "-u", "hermes", "-w", WORKDIR, "-e", "HOME=/opt/data", CONTAINER,
             HERMES_BIN, "gateway", "ensure"], timeout=20)
    if p.returncode != 0:
        raise Error("couldn't start the gateway again: " + (p.stderr or p.stdout).strip()[-300:])


def unload_all_models() -> list[str]:
    """Turn keep-warm off and unload every model Ollama has in memory."""
    _write_warm(False)
    names = [m.get("name") or m.get("model") for m in ollama("/api/ps").get("models", [])]
    for name in names:
        ollama("/api/generate", {"model": name, "keep_alive": 0}, timeout=30)
    return names


def stop_everything(chat_runner=None) -> list[str]:
    """The console's kill switch. Each step runs even if an earlier one failed; returns one line per step."""
    steps = []

    def step(fn, ok):
        try:
            steps.append(ok(fn()))
        except Error as e:
            steps.append(f"FAILED: {e}")

    step(cancel_delegate_tasks,
         lambda ids: f"Cancelled {len(ids)} delegated task(s)" + (f": {', '.join(ids)}" if ids else ""))
    if chat_runner is not None:
        step(chat_runner.stop, lambda s: "Stopped the console chat" if s else "No console chat was running")
    if status_container_running():
        step(kill_hermes_processes,
             lambda n: f"Killed {n} Hermes process(es) in hermes-box (agent loops, Blablador and Ollama calls, "
                       "commands, browsers, terminal sessions)")
        step(start_gateway, lambda _: "Started Hermes's gateway again, idle")
    else:
        steps.append("hermes-box isn't running: nothing to kill there")
    step(unload_all_models,
         lambda names: ("Unloaded " + ", ".join(names) if names else "No model was loaded") + "; keep-warm is off")
    return steps


def status_container_running() -> bool:
    p = run(["docker", "inspect", "-f", "{{.State.Status}}", CONTAINER], timeout=10)
    return p.returncode == 0 and p.stdout.strip() == "running"


def _quiet(fn, *args):
    try:
        fn(*args)
    except Error:
        pass


# ------------------------------------------------------------------ models and switching

def models() -> list[dict]:
    current = ""
    try:
        current = backend_status()["models"]["local"]
    except Error:
        pass
    out = []
    for m in ollama("/api/tags").get("models", []):
        name = m["name"]
        try:
            show = ollama("/api/show", {"model": name})
        except Error:
            show = {}
        info = show.get("model_info") or {}
        max_ctx = next((v for k, v in info.items() if k.endswith(".context_length")), 0)
        num_ctx = re.search(r"num_ctx\s+(\d+)", show.get("parameters") or "")
        caps = show.get("capabilities") or []
        out.append({"name": name, "gb": round(m["size"] / 2**30, 1),
                    "params": (m.get("details") or {}).get("parameter_size", ""),
                    "quant": (m.get("details") or {}).get("quantization_level", ""),
                    "family": (m.get("details") or {}).get("family", ""),
                    "max_ctx": max_ctx, "num_ctx": int(num_ctx.group(1)) if num_ctx else 0,
                    "tools": "tools" in caps, "thinking": "thinking" in caps, "vision": "vision" in caps,
                    "current": bool(current) and same_model(name, current)})
    return out


def variant_name(name: str) -> str:
    base, _, tag = name.rpartition("/")[2].partition(":")
    base = re.sub(r"[^a-z0-9._-]+", "-", base.lower()).strip("-")
    tag = re.sub(r"[^a-z0-9._-]+", "-", tag.lower()).strip("-")
    return f"{base}-{tag}-hermes" if tag and tag != "latest" else f"{base}-hermes"


def running_task() -> bool:
    out = dexec("sh", "-c", "grep -l '\"status\": \"running\"' /app/data/jobs/*.json 2>/dev/null || true")
    return bool(out.strip())


def switch_model(name: str, force: bool = False) -> list[str]:
    """Change the Ollama model behind the Local backend, for Hermes and the Windows helper."""
    steps: list[str] = []
    info = next((m for m in models() if m["name"] == name), None)
    if info is None:
        raise Error(f"{name} isn't downloaded in Ollama (ollama pull it first)")
    if not info["tools"]:
        raise Error(f"{name} doesn't support tool calling, which Hermes needs for everything it does")
    if info["max_ctx"] and info["max_ctx"] < MIN_CTX:
        raise Error(f"{name} handles at most {info['max_ctx']:,} tokens of context; Hermes needs {MIN_CTX:,}")
    if not force and running_task():
        raise Error("A delegated task is running; switching restarts the container and would cut it. "
                    "Wait for it to finish or switch anyway.")
    target = name.removesuffix(":latest")
    if info["num_ctx"] < MIN_CTX:
        target = variant_name(name)
        ollama("/api/create", {"model": target, "from": name, "parameters": {"num_ctx": MIN_CTX},
                               "stream": False}, timeout=120)
        steps.append(f"Created {target}: {name} with a {MIN_CTX // 1024}K context (no extra download or disk).")
    old = delegate_model()
    # "native": images go to the model itself (attachments, browser screenshots). A text-only model stays on
    # "auto", which never sends it an image.
    mode = "native" if info["vision"] else "auto"
    selected = backend_tool("local-model", target, mode)["backend"]
    steps.append(f"The Local backend uses {target}."
                 + ("" if selected == "local" else f" {BACKEND_NAMES[selected]} stays selected for now."))
    steps.append(f"Images: {mode} ("
                 + ("the model sees attached images itself)." if info["vision"] else "the model can't see images).")
                 )
    set_env_value("DELEGATE_MODEL", target)
    steps.append("hermes-delegate .env: DELEGATE_MODEL updated (keep-warm and the desktop icon follow it).")
    if not same_model(old, target):
        _quiet(ollama, "/api/generate", {"model": old, "keep_alive": 0}, 30)
        steps.append(f"Unloaded {old}.")
    restart_helper()
    steps.append("Restarted the Windows helper.")
    p = run(["docker", "restart", CONTAINER], timeout=90)
    if p.returncode != 0:
        raise Error("docker restart failed: " + p.stderr.strip()[-300:])
    steps.append("Restarted hermes-box.")
    if warm_enabled():
        steps.append("Keep-warm is on: the new model loads within a minute.")
    return steps


def restart_helper() -> None:
    ps = "Stop-ScheduledTask hermes-delegate; Start-Sleep 2; Start-ScheduledTask hermes-delegate"
    p = run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], timeout=60)
    if p.returncode != 0:
        raise Error("Couldn't restart the helper task: " + p.stderr.strip()[-300:])


# ------------------------------------------------------------------ savings, tasks, logs

def usage(days: float | None = None) -> dict:
    args = ["/app/.venv/bin/python", "/app/usage.py", "--json"] + (["--days", str(days)] if days else [])
    out = json.loads(dexec(*args, timeout=30))
    s = out["summary"]
    since = time.time() - days * 86400 if days else 0
    weight = s.get("cached_weight", CACHED_WEIGHT)
    cc, ai = claude_code_usage(since, weight), claude_ai_usage(since, weight)
    total = cc["weighted"] + ai["weighted"]
    out["claude"] = {"code": cc, "ai": ai, "weighted": total,
                     "since": min([t for t in (cc["since"], _day_ts(ai.get("first_in_range"))) if t] or [None]),
                     "pct_low": round(100 * s["saved_low"] / total, 2) if total else None,
                     "pct_high": round(100 * s["saved_high"] / total, 2) if total else None}
    return out


def _day_ts(day: str | None) -> float | None:
    from datetime import datetime
    return datetime.strptime(day, "%Y-%m-%d").timestamp() if day else None


# ------------------------------------------------------------------ claude.ai usage, from a data export
# claude.ai → Settings → Privacy → Export data emails a zip with conversations.json: every message's text,
# thinking, tool calls and tool results, but no token counts. They're estimated like Hermes's tasks in
# usage.py: what's new is read once, and at every model call the conversation so far is re-read from
# cache (a tenth). Only daily totals are kept (data/claude_ai_usage.json), never the conversations.
CLAUDE_AI_FILE = Path(__file__).resolve().parent / "data" / "claude_ai_usage.json"
CLAUDE_AI_SYSTEM = 10_000   # assumed: claude.ai's instructions + tool definitions, read at every model call


def _ai_text(value) -> str:
    """All the text in an export content value (strings, blocks, nested lists, tool inputs)."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(_ai_text(v) for v in value)
    if isinstance(value, dict):
        if "input" in value and value.get("type") == "tool_use":
            return json.dumps(value["input"], ensure_ascii=False)
        return "".join(_ai_text(value.get(k)) for k in ("text", "thinking", "content", "extracted_content"))
    return ""


def _ai_tok(text: str) -> int:
    return round(len(text) / 4)


def _ai_day(stamp: str | None) -> str | None:
    return stamp[:10] if isinstance(stamp, str) and len(stamp) >= 10 else None


def claude_ai_conversation(messages: list[dict]) -> dict:
    """{day: [new, reread, output, calls]} for one exported conversation."""
    days: dict[str, list[int]] = {}
    seen = pending = 0
    day = None

    def call():
        nonlocal seen, pending
        d = days.setdefault(day or "unknown", [0, 0, 0, 0])
        d[0] += pending + (CLAUDE_AI_SYSTEM if seen == 0 else 0)
        d[1] += seen
        seen += pending + (CLAUDE_AI_SYSTEM if seen == 0 else 0)
        pending = 0
        d[3] += 1

    for m in sorted(messages, key=lambda m: m.get("created_at") or ""):
        day = _ai_day(m.get("created_at")) or day
        blocks = m.get("content") or [{"type": "text", "text": m.get("text", "")}]
        if m.get("sender") == "human":
            pending += _ai_tok(_ai_text(blocks) + _ai_text(m.get("attachments")))
            continue
        call()
        for b in blocks:
            n = _ai_tok(_ai_text(b))
            if isinstance(b, dict) and b.get("type") == "tool_result":
                pending += n
                call()          # the model reads the tool's result in another call
            else:
                days[day or "unknown"][2] += n
                pending += n    # what it wrote is re-read at the next call
    return days


def import_claude_ai(path: Path) -> dict:
    """Read a claude.ai export (the zip, or conversations.json) and keep only daily token estimates."""
    import zipfile
    try:
        if zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as z:
                names = [n for n in z.namelist() if n.rsplit("/", 1)[-1] == "conversations.json"]
                if not names:
                    raise Error("no conversations.json in that zip: is it the claude.ai data export?")
                conversations = json.loads(z.read(names[0]).decode("utf-8"))
        else:
            conversations = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError, zipfile.BadZipFile) as e:
        raise Error(f"couldn't read the export: {e}") from None
    if not isinstance(conversations, list):
        raise Error("unexpected format: conversations.json should be a list of conversations")
    days: dict[str, list[int]] = {}
    for c in conversations:
        for d, v in claude_ai_conversation((c or {}).get("chat_messages") or []).items():
            t = days.setdefault(d, [0, 0, 0, 0])
            for i in range(4):
                t[i] += v[i]
    dated = sorted(d for d in days if d != "unknown")
    data = {"imported_at": time.time(), "conversations": len(conversations), "first": dated[0] if dated else None,
            "last": dated[-1] if dated else None, "system_tokens": CLAUDE_AI_SYSTEM, "days": days}
    CLAUDE_AI_FILE.parent.mkdir(exist_ok=True)
    CLAUDE_AI_FILE.write_text(json.dumps(data), encoding="utf-8")
    return claude_ai_usage() | {"message": f"Imported {len(conversations)} claude.ai conversations"
                                           + (f" ({dated[0]} to {dated[-1]})" if dated else "") + "."}


def claude_ai_usage(since: float = 0, cached_weight: float | None = None) -> dict:
    cached_weight = CACHED_WEIGHT if cached_weight is None else cached_weight
    try:
        data = json.loads(CLAUDE_AI_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"imported": False, "weighted": 0}
    from datetime import datetime
    first_day = datetime.fromtimestamp(since).strftime("%Y-%m-%d") if since else ""
    in_range = sorted(d for d in data["days"] if d != "unknown" and d >= first_day)
    rows = [data["days"][d] for d in in_range]
    new, reread, out, calls = (sum(r[i] for r in rows) for i in range(4))
    return {"imported": True, "conversations": data["conversations"], "first": data["first"], "last": data["last"],
            "first_in_range": in_range[0] if in_range else None,
            "imported_at": data["imported_at"], "calls": calls, "new": new, "reread": reread, "output": out,
            "weighted": round(new + out + reread * cached_weight)}


# Claude Code writes every exchange, with its token counts, to ~/.claude/projects/*/*.jsonl. claude.ai
# chats aren't stored on this laptop, so the "share of your usage" covers Claude Code only.
CLAUDE_PROJECTS = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"
CACHED_WEIGHT = 0.1     # cache re-reads count a tenth, as in usage.py (Anthropic's prompt-cache pricing)
_transcripts: dict[Path, tuple[tuple, dict]] = {}   # path -> ((mtime, size), {message key: (time, counts)})


def _read_transcript(path: Path) -> dict:
    """{(message id, request id): (unix time, input, cache write, cache read, output)} for one transcript."""
    from datetime import datetime
    out = {}
    with path.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            if '"usage"' not in line:
                continue
            try:
                ev = json.loads(line)
                msg = ev.get("message") or {}
                u = msg["usage"]
                when = datetime.fromisoformat(ev["timestamp"].replace("Z", "+00:00")).timestamp()
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
            out[(msg.get("id"), ev.get("requestId"))] = (
                when, u.get("input_tokens") or 0, u.get("cache_creation_input_tokens") or 0,
                u.get("cache_read_input_tokens") or 0, u.get("output_tokens") or 0)
    return out


def claude_code_usage(since: float = 0, cached_weight: float = CACHED_WEIGHT) -> dict:
    """Claude Code tokens since a unix time, deduplicated (a resumed session repeats earlier messages)."""
    messages = {}
    for path in CLAUDE_PROJECTS.glob("**/*.jsonl"):
        try:
            st = path.stat()
            stamp = (st.st_mtime, st.st_size)
            cached = _transcripts.get(path)
            if not cached or cached[0] != stamp:
                cached = (stamp, _read_transcript(path))
                _transcripts[path] = cached
        except OSError:
            continue
        messages.update(cached[1])
    rows = [m for m in messages.values() if m[0] >= since]
    inp, write, read, out = (sum(m[i] for m in rows) for i in range(1, 5))
    return {"messages": len(rows), "since": min((m[0] for m in rows), default=None),
            "input": inp, "cache_write": write, "cache_read": read, "output": out,
            "weighted": round(inp + write + out + read * cached_weight)}


def logs(which: str, lines: int = 200) -> str:
    lines = max(10, min(int(lines), 2000))
    if which == "host":
        path = DELEGATE_DIR / "logs" / "host.log"
        if not path.exists():
            return "(no host.log yet)"
        return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
    if which == "server":
        return dexec("tail", "-n", str(lines), "/app/logs/server.log")
    if which == "container":
        p = run(["docker", "logs", "--tail", str(lines), CONTAINER], timeout=20)
        return (p.stdout + p.stderr).strip()
    raise Error("unknown log")


def settings() -> dict:
    """The knobs that live in files, for the 'What you can change' page."""
    compose = (DELEGATE_DIR / "docker-compose.yml").read_text(encoding="utf-8", errors="replace")
    grab = lambda key: (re.search(rf"{key}:\s*\"?([^\"\n]+)", compose) or [None, ""])[1].strip()
    return {"toolsets": grab("DELEGATE_TOOLSETS"), "run_budget_s": grab("DELEGATE_RUN_BUDGET_S"),
            "mem_limit": grab("mem_limit"), "cpus": grab("cpus"), "delegate_dir": str(DELEGATE_DIR)}


# ------------------------------------------------------------------ direct chat with Hermes

def open_terminal(hermes_session: str = "") -> str:
    """Open a terminal window on this laptop with Hermes's own interactive session (same as typing
    `hermes`), resuming a console chat's Hermes session when one is given."""
    shim = DELEGATE_DIR / "bin" / "hermes.cmd"
    if not shim.exists():
        raise Error(f"{shim} not found")
    if hermes_session and not re.fullmatch(r"[A-Za-z0-9_.-]{1,200}", hermes_session):
        raise Error("bad session id")
    args = [str(shim), *(["chat", "--resume", hermes_session] if hermes_session else [])]
    wt = shutil.which("wt.exe")
    if wt:
        subprocess.Popen([wt, "-w", "new", "--title", "Hermes", "cmd", "/k", *args])
    else:
        subprocess.Popen(["cmd", "/k", *args], creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
    return "Opened a terminal with Hermes" + (" (continuing this chat)." if hermes_session else ".")


class ChatStore:
    """Conversations started from the console, saved as JSON in data/chats (on Windows)."""

    def __init__(self, folder: Path):
        self.dir = folder
        self.dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def _path(self, chat_id: str) -> Path:
        if not re.fullmatch(r"[a-z0-9]{10}", chat_id or ""):
            raise Error("bad chat id")
        return self.dir / f"{chat_id}.json"

    def list(self) -> list[dict]:
        chats = []
        for f in self.dir.glob("*.json"):
            try:
                c = json.loads(f.read_text(encoding="utf-8"))
            except ValueError:
                continue
            chats.append({k: c.get(k) for k in ("id", "title", "created", "updated")})
        return sorted(chats, key=lambda c: c.get("updated") or 0, reverse=True)

    def get(self, chat_id: str) -> dict:
        path = self._path(chat_id)
        if not path.exists():
            raise Error("no such chat")
        return json.loads(path.read_text(encoding="utf-8"))

    def new(self, first_message: str) -> dict:
        chat_id = os.urandom(5).hex()
        title = " ".join(first_message.split())[:60]
        chat = {"id": chat_id, "title": title, "created": time.time(), "updated": time.time(),
                "hermes_session": "", "messages": []}
        self.save(chat)
        return chat

    def save(self, chat: dict) -> None:
        with self._lock:
            path = self._path(chat["id"])
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(chat, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(path)

    def delete(self, chat_id: str) -> None:
        self._path(chat_id).unlink(missing_ok=True)


# Hermes's stream-json output leaves the model's reasoning out. The agent runs in Hermes's gateway, which
# publishes reasoning only for sessions shown in its own UI ("tui" source, display.show_reasoning, default on),
# and the stream-json viewer drops those events. So the console starts the session as "tui" and runs Hermes
# with this small wrapper that forwards them as {"type": "reasoning", "text": ...}. Hermes itself is unchanged.
REASONING_PATCH = """
import os, site, sys
sys.argv[0] = 'hermes'
site.addsitedir(os.environ['HERMES_SITE'])
from hermes_cli import gateway_chat_view
_dispatch = gateway_chat_view.GatewayChatView._dispatch_event
def dispatch(self, kind, admission, payload):
    if kind == 'reasoning.delta' and self.emitter is not None:
        text = (payload or {}).get('text') or ''
        if text:
            self.emitter._emit({'type': 'reasoning', 'text': str(text)})
        return
    return _dispatch(self, kind, admission, payload)
gateway_chat_view.GatewayChatView._dispatch_event = dispatch
# An image attached in the console (HERMES_CONSOLE_IMAGE, a path in the container): `hermes chat` refuses
# --image in gateway mode, so stage it on the session the way Hermes's own clients do (image.attach_bytes)
# and send it with the message as an attachment. The gateway then routes it (native for a vision model).
import base64, mimetypes
_submit = gateway_chat_view.GatewayChatView.submit
async def submit(self, text):
    img = os.environ.pop('HERMES_CONSOLE_IMAGE', '')
    if not img:
        return await _submit(self, text)
    mime = mimetypes.guess_type(img)[0] or 'image/jpeg'
    with open(img, 'rb') as f:
        url = 'data:%s;base64,%s' % (mime, base64.b64encode(f.read()).decode())
    staged = await self.client.rpc('image.attach_bytes', session_id=self.session_id, content_base64=url)
    rpc = self.client.rpc
    async def rpc_with_image(method, **kw):
        if method == 'prompt.submit':
            kw['attachments'] = [{'path': staged['path'], 'mime': staged['mime']}]
        return await rpc(method, **kw)
    self.client.rpc = rpc_with_image
    try:
        return await _submit(self, text)
    finally:
        self.client.rpc = rpc
gateway_chat_view.GatewayChatView.submit = submit
from hermes_cli.main import main
sys.exit(main())
"""


class ChatRunner:
    """One Hermes turn at a time, run in the container as the hermes user with the same tools Claude's
    delegated tasks get. Events are yielded as dicts for the web page."""

    def __init__(self, store: ChatStore):
        self.store = store
        self._busy = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._pid = ""
        self._stopped = False

    def command(self, resume: str, image: str = "") -> list[str]:
        # Runs Hermes the way its own launcher does, plus REASONING_PATCH (thinking events). PID comes first
        # so Stop can kill the process inside the container.
        inner = ('echo "PID $$"; SITE=$(echo /opt/hermes/.venv/lib/python3*/site-packages); '
                 'export PYTHONPATH="/opt/hermes:$SITE" HERMES_SITE="$SITE"; '
                 'exec /opt/hermes/.venv/bin/python -P -c "$0" chat --query-file - --oneshot '
                 f'--format stream-json --source tui -t {CHAT_TOOLSETS}' + (' --resume "$1"' if resume else '')
                 )
        return ["docker", "exec", "-i", "-u", "hermes", "-w", WORKDIR, "-e", "HOME=/opt/data",
                *(["-e", f"HERMES_CONSOLE_IMAGE={image}"] if image else []), CONTAINER,
                "sh", "-c", inner, REASONING_PATCH, *([resume] if resume else [])]

    def vision_model(self) -> str:
        """The model Hermes uses, if it can see images; raises Error otherwise."""
        chosen = backend_status()
        current = chosen["models"][chosen["backend"]]
        if chosen["backend"] == "anthropic":
            return current
        if chosen["backend"] == "blablador":
            raise Error("Images don't work on Blablador here. Switch to Anthropic, or to Local with a vision model, "
                        "then send the image again.")
        if "vision" not in (ollama("/api/show", {"model": current}).get("capabilities") or []):
            raise Error(f"{current} can't see images. Load a vision model (qwen4u-vision) in the Model tab, "
                        "then send the image again.")
        return current

    def upload(self, data: bytes, ext: str) -> str:
        """Copy an attached image into the container, where Hermes reads it; returns its path there."""
        path = f"{IMAGE_DIR}/{time.strftime('%Y%m%d-%H%M%S')}-{os.urandom(3).hex()}.{ext}"
        p = subprocess.run(["docker", "exec", "-i", "-u", "hermes", CONTAINER, "sh", "-c",
                            'mkdir -p "$(dirname "$0")" && cat > "$0"', path],
                           input=data, capture_output=True, timeout=60, creationflags=NO_WINDOW)
        if p.returncode != 0:
            raise Error("couldn't copy the image into hermes-box: " + p.stderr.decode(errors="replace")[-300:])
        return path

    def turn(self, chat_id: str | None, message: str, image: dict | None = None):
        """image: {"data": bytes, "type": "image/jpeg", "thumb": small data: URL shown in the chat}."""
        if not self._busy.acquire(blocking=False):
            raise Error("Hermes is still answering another message; wait or press Stop.")
        try:
            path = ""
            if image:
                self.vision_model()
                path = self.upload(image["data"], IMAGE_TYPES[image["type"]])
                message = message or "What's in this image?"
            chat = self.store.get(chat_id) if chat_id else self.store.new(message)
            yield {"type": "chat", "id": chat["id"], "title": chat["title"]}
            chat["messages"].append({"role": "user", "text": message, "at": time.time(),
                                     **({"thumb": image.get("thumb", "")} if image else {})})
            reply = {"role": "hermes", "text": "", "parts": [], "at": time.time()}
            chat["messages"].append(reply)
            self.store.save(chat)
            yield from self._run(chat, reply, message, path)
        finally:
            self._proc, self._pid, self._stopped = None, "", False
            self._busy.release()

    def _run(self, chat: dict, reply: dict, message: str, image: str = ""):
        self._stopped = False
        self._proc = subprocess.Popen(
            self.command(chat.get("hermes_session", ""), *([image] if image else [])), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
        self._proc.stdin.write(message)
        self._proc.stdin.close()
        started = time.time()
        for line in self._proc.stdout:
            line = line.rstrip("\n")
            if line.startswith("PID ") and not self._pid:
                self._pid = line[4:].strip()
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            kind = ev.get("type")
            if kind in ("text", "reasoning"):
                piece = ev.get("text", "")
                if kind == "text":
                    reply["text"] += piece
                parts = reply["parts"]
                if parts and parts[-1]["kind"] == kind:
                    parts[-1]["text"] += piece
                else:
                    parts.append({"kind": kind, "text": piece})
                yield {"type": kind, "text": piece}
            elif kind == "tool_use":
                args = ev.get("input") or {}
                detail = (args.get("query") or args.get("command") or args.get("code")
                          or ", ".join(args.get("urls") or []) or args.get("path") or args.get("url") or "")
                tool = {"kind": "tool", "name": ev.get("name", "?"), "detail": str(detail)[:2000], "output": "",
                        "done": False}
                reply["parts"].append(tool)
                yield {"type": "tool", "name": tool["name"], "detail": tool["detail"]}
            elif kind == "tool_result":
                out = str(ev.get("output") or "")
                tool = next((p for p in reversed(reply["parts"]) if p["kind"] == "tool" and not p["done"]), None)
                if tool:
                    tool.update(output=out[:3000], done=True, seconds=round(ev.get("duration_ms", 0) / 1000, 1))
                yield {"type": "tool_result", "output": out[:3000], "seconds": round(ev.get("duration_ms", 0) / 1000, 1)}
            elif kind == "result":
                if ev.get("session_id"):
                    chat["hermes_session"] = ev["session_id"]
                if ev.get("text"):
                    # Streamed deltas lose their newline-only chunks in Hermes's gateway; the result holds the
                    # final answer intact, so it replaces the streamed text after the last step.
                    parts = reply["parts"]
                    if parts and parts[-1]["kind"] == "text":
                        parts[-1]["text"] = ev["text"]
                    else:
                        parts.append({"kind": "text", "text": ev["text"]})
                    reply["text"] = ev["text"]
                reply["tokens"] = ev.get("tokens") or {}
                if ev.get("exit_code", 0) != 0 or ev.get("error"):
                    reply["error"] = ev.get("error") or f"exit code {ev.get('exit_code')}"
        err = self._proc.stderr.read()
        self._proc.wait()
        if self._stopped:
            reply["error"] = "stopped"
        elif not reply["text"].strip() and not reply.get("error"):
            reply["error"] = "\n".join(l for l in err.splitlines() if "out of sync" not in l).strip()[-500:] \
                or "Hermes ended without an answer"
        reply["seconds"] = round(time.time() - started, 1)
        chat["updated"] = time.time()
        self.store.save(chat)
        yield {"type": "done", "text": reply["text"], "error": reply.get("error", ""),
               "tokens": reply.get("tokens", {}), "seconds": reply["seconds"]}

    def stop(self) -> bool:
        if self._proc is None:
            return False
        self._stopped = True
        if self._pid.isdigit():
            # Killing `docker exec` on Windows doesn't stop the process inside the container.
            _quiet(dexec, "kill", "-TERM", self._pid)
        self._proc.kill()
        return True
