"""Blind A/B test of two models, in the browser: lag, speed and answer quality, judged by you.

    .\\.venv\\Scripts\\python.exe ab.py          # opens http://127.0.0.1:8780
    .\\.venv\\Scripts\\python.exe ab.py --report # tally of everything rated so far

Each round randomly decides which of the two models (config.yaml, `ab.models`) is A and which is B, and
runs them one after the other on the same prompt, each loaded on its own (everything else unloaded first),
the way Hermes loads its model on demand. Use the laptop normally while a side runs, to feel the lag.

  chat    the prompt goes straight to the model (one answer, ~1 min a side)
  hermes  the prompt goes to Hermes as a delegated research task, with Hermes switched to that model
          (several minutes a side; Hermes stays on whichever model ran last)

You rate both sides (lag, speed, quality, 1-5) and pick a winner; only then does the page show which model
was which, with the measured numbers: load time, time to first token, tokens/s, CPU and free RAM while it
ran, and the longest freeze of the page itself. Ratings go to runs/ab.jsonl.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import random
import secrets
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from lab import ROOT, RUNS_DIR, load_config

RESULTS = RUNS_DIR / "ab.jsonl"
PAGE = ROOT / "ab.html"
PERSONAL = ROOT.parent
DEFAULTS = {
    "port": 8780,
    "ollama": "http://127.0.0.1:11434",
    "delegate_dir": str(PERSONAL / "hermes-delegate"),
    "console_dir": str(PERSONAL / "hermes-console"),
}


# ---------------------------------------------------------------- system load (Windows, no extra packages)

class _FileTime(ctypes.Structure):
    _fields_ = [("lo", ctypes.c_uint32), ("hi", ctypes.c_uint32)]

    def value(self) -> int:
        return (self.hi << 32) | self.lo


class _MemStatus(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_uint32), ("dwMemoryLoad", ctypes.c_uint32),
                ("ullTotalPhys", ctypes.c_uint64), ("ullAvailPhys", ctypes.c_uint64),
                ("ullTotalPageFile", ctypes.c_uint64), ("ullAvailPageFile", ctypes.c_uint64),
                ("ullTotalVirtual", ctypes.c_uint64), ("ullAvailVirtual", ctypes.c_uint64),
                ("ullAvailExtendedVirtual", ctypes.c_uint64)]


def _cpu_times() -> tuple[int, int]:
    idle, kernel, user = _FileTime(), _FileTime(), _FileTime()
    ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user))
    return idle.value(), kernel.value() + user.value()   # kernel time includes idle time


def free_ram_gb() -> float:
    m = _MemStatus()
    m.dwLength = ctypes.sizeof(m)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.ullAvailPhys / 2**30


class LoadSampler:
    """CPU % and free RAM once a second, in a background thread, between start() and stop()."""

    def __init__(self):
        self.cpu, self.ram = [], []
        self._stop = threading.Event()

    def start(self) -> "LoadSampler":
        threading.Thread(target=self._run, daemon=True).start()
        return self

    def _run(self):
        idle0, total0 = _cpu_times()
        while not self._stop.wait(1.0):
            idle1, total1 = _cpu_times()
            busy = 1 - (idle1 - idle0) / max(total1 - total0, 1)
            self.cpu.append(round(100 * busy))
            self.ram.append(round(free_ram_gb(), 1))
            idle0, total0 = idle1, total1

    def stop(self) -> dict:
        self._stop.set()
        cpu = self.cpu or [0]
        return {"cpu_avg": round(sum(cpu) / len(cpu)), "cpu_max": max(cpu),
                "free_ram_min_gb": min(self.ram) if self.ram else None}


# ---------------------------------------------------------------- Ollama

def _post(url: str, body: dict, timeout: float):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    return urllib.request.urlopen(req, timeout=timeout)


def unload_all(ollama: str) -> None:
    """Empty Ollama's memory, so each side loads on its own like Hermes's on-demand model does."""
    with urllib.request.urlopen(f"{ollama}/api/ps", timeout=10) as r:
        loaded = [m["name"] for m in json.load(r).get("models", [])]
    for name in loaded:
        _post(f"{ollama}/api/generate", {"model": name, "keep_alive": 0}, 60).close()
    for _ in range(60):   # unloading is asynchronous: wait until the memory is really free
        with urllib.request.urlopen(f"{ollama}/api/ps", timeout=10) as r:
            if not json.load(r).get("models"):
                return
        time.sleep(0.5)


def processor_split(ollama: str) -> str:
    """'27%/73% CPU/GPU'-style split of the loaded model, as `ollama ps` shows it."""
    with urllib.request.urlopen(f"{ollama}/api/ps", timeout=10) as r:
        models = json.load(r).get("models", [])
    if not models:
        return ""
    m = models[0]
    size, vram = m.get("size") or 1, m.get("size_vram") or 0
    gpu = round(100 * vram / size)
    return f"{100 - gpu}% CPU / {gpu}% GPU"


def run_chat(ollama: str, model: str, prompt: str, side: dict) -> dict:
    """Stream one answer from Ollama into side['text']; return the timings."""
    t0 = time.perf_counter()
    first = first_answer = None
    stats: dict = {}
    body = {"model": model, "messages": [{"role": "user", "content": prompt}], "stream": True}
    with _post(f"{ollama}/api/chat", body, 1800) as r:
        for line in r:
            if not line.strip():
                continue
            chunk = json.loads(line)
            msg = chunk.get("message") or {}
            if (msg.get("thinking") or msg.get("content")) and first is None:
                first = time.perf_counter() - t0
                side["status"] = "answering"
            if msg.get("thinking"):
                side["thinking_chars"] += len(msg["thinking"])
            if msg.get("content"):
                if first_answer is None:
                    first_answer = time.perf_counter() - t0
                side["text"] += msg["content"]
            if chunk.get("done"):
                stats = chunk
    load_s = stats.get("load_duration", 0) / 1e9
    eval_s = stats.get("eval_duration", 0) / 1e9
    return {
        "total_s": round(time.perf_counter() - t0, 1),
        "load_s": round(load_s, 1),
        "first_token_after_load_s": round(first - load_s, 1) if first is not None else None,
        "first_answer_token_s": round(first_answer, 1) if first_answer is not None else None,
        "tokens": stats.get("eval_count"),
        "tok_per_s": round(stats.get("eval_count", 0) / eval_s, 1) if eval_s else None,
        "processor": processor_split(ollama),
    }


# ---------------------------------------------------------------- Hermes

def wait_for_delegate(cfg: dict, side: dict, timeout: float = 180) -> None:
    """The switch restarts hermes-box; wait until its MCP server answers HTTP (any status) again."""
    side["progress"].append("waiting for Hermes to restart...")
    url = f"http://127.0.0.1:{cfg.get('delegate_port', 8765)}/mcp"
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            # an unauthenticated POST gets a quick 4xx once the server is up (a GET could open a long stream)
            req = urllib.request.Request(url, data=b"{}", headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=5).close()
            return
        except urllib.error.HTTPError:   # 401/400: the server is up
            return
        except OSError:                  # refused or dropped while it starts
            time.sleep(2)
    raise RuntimeError("Hermes didn't come back within 3 minutes after the model switch")


def run_hermes(cfg: dict, model: str, prompt: str, side: dict) -> dict:
    """Switch Hermes to `model` (as the console's Model tab does), then delegate `prompt` and wait."""
    side["progress"].append("switching Hermes to this model (restarts hermes-box)...")
    code = f"import backend; print(backend.switch_model({model + ':latest'!r}))"
    sw = subprocess.run([sys.executable, "-c", code], cwd=cfg["console_dir"], capture_output=True, text=True, timeout=300)
    if sw.returncode:
        raise RuntimeError("switching Hermes's model failed: " + (sw.stderr or sw.stdout)[-500:])
    wait_for_delegate(cfg, side)
    py = str(Path(cfg["delegate_dir"]) / ".venv" / "Scripts" / "python.exe")
    t0 = time.perf_counter()
    proc = subprocess.Popen([py, "check.py", "--task", prompt], cwd=cfg["delegate_dir"], stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
    lines = []
    for line in proc.stdout:
        lines.append(line)
        if "running" in line or "queued" in line:   # "50s running ['web_search(...)', ...]"
            side["progress"].append(line.strip()[:200])
    proc.wait()
    out = "".join(lines)
    start = out.find("\n{")
    if start < 0:
        raise RuntimeError("no result from Hermes:\n" + out[-800:])
    result = json.loads(out[start:out.rfind("}") + 1])
    side["text"] = result.get("result") or result.get("error") or json.dumps(result)
    return {"total_s": round(time.perf_counter() - t0, 1), "hermes_elapsed_s": result.get("elapsed_s"),
            "status": result.get("status"), "tool_calls": len(result.get("tools_used") or []),
            "processor": processor_split(cfg["ollama"])}


# ---------------------------------------------------------------- rounds

ROUNDS: dict[str, dict] = {}
BUSY = threading.Lock()


def new_round(cfg: dict, prompt: str, mode: str) -> dict:
    models = list(cfg["models"])
    random.shuffle(models)
    rnd = {"id": secrets.token_hex(4), "mode": mode, "prompt": prompt, "started": datetime.now().isoformat(timespec="seconds"),
           "models": {"A": models[0], "B": models[1]}, "sides": {}}
    ROUNDS[rnd["id"]] = rnd
    return rnd


def run_side(cfg: dict, rnd: dict, label: str) -> None:
    side = {"status": "unloading", "text": "", "thinking_chars": 0, "progress": [], "metrics": None, "error": None}
    rnd["sides"][label] = side
    model = rnd["models"][label]
    try:
        with BUSY:
            unload_all(cfg["ollama"])
            side["status"] = "loading" if rnd["mode"] == "chat" else "working"
            sampler = LoadSampler().start()
            try:
                if rnd["mode"] == "chat":
                    metrics = run_chat(cfg["ollama"], model, rnd["prompt"], side)
                else:
                    metrics = run_hermes(cfg, model, rnd["prompt"], side)
            finally:
                load = sampler.stop()
            side["metrics"] = {**metrics, **load}
            side["status"] = "done"
    except Exception as e:  # shown on the page
        side["error"] = f"{type(e).__name__}: {e}"
        side["status"] = "error"


def public(rnd: dict) -> dict:
    """What the page may see: no model names and no numbers until the round is rated."""
    rated = "rating" in rnd
    sides = {}
    for label, s in rnd["sides"].items():
        sides[label] = {k: v for k, v in s.items() if rated or k != "metrics"}
    out = {"id": rnd["id"], "mode": rnd["mode"], "prompt": rnd["prompt"], "sides": sides, "rated": rated}
    if rated:
        out["models"] = rnd["models"]
        out["rating"] = rnd["rating"]
    return out


def save_rating(rnd: dict, rating: dict) -> None:
    rnd["rating"] = rating
    record = {"time": datetime.now().isoformat(timespec="seconds"), "mode": rnd["mode"], "prompt": rnd["prompt"],
              "models": rnd["models"], "rating": rating,
              "metrics": {k: s.get("metrics") for k, s in rnd["sides"].items()},
              "errors": {k: s.get("error") for k, s in rnd["sides"].items() if s.get("error")}}
    RESULTS.parent.mkdir(exist_ok=True)
    with open(RESULTS, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def tally(models: list[str]) -> dict:
    """Per model: rounds, wins, mean ratings and mean measurements, from runs/ab.jsonl."""
    per = {m: {"rounds": 0, "wins": 0, "ties": 0, "ratings": {}, "metrics": {}} for m in models}
    if not RESULTS.exists():
        return per
    for line in RESULTS.read_text(encoding="utf-8").splitlines():
        rec = json.loads(line)
        winner = rec["rating"].get("winner")
        for label, model in rec["models"].items():
            if model not in per:
                continue
            p = per[model]
            p["rounds"] += 1
            p["wins"] += winner == label
            p["ties"] += winner == "tie"
            for k, v in (rec["rating"].get(label) or {}).items():
                if isinstance(v, (int, float)):
                    p["ratings"].setdefault(k, []).append(v)
            for k, v in (rec["metrics"].get(label) or {}).items():
                if isinstance(v, (int, float)):
                    p["metrics"].setdefault(k, []).append(v)
    for p in per.values():
        for group in ("ratings", "metrics"):
            p[group] = {k: round(sum(v) / len(v), 1) for k, v in p[group].items()}
    return per


# ---------------------------------------------------------------- web server

def make_handler(cfg: dict):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def _json(self, data, code=200):
            body = json.dumps(data).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _body(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(n) or b"{}")

        def do_GET(self):
            if self.path == "/":
                body = PAGE.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif self.path.startswith("/api/round/"):
                rnd = ROUNDS.get(self.path.rsplit("/", 1)[-1])
                self._json(public(rnd) if rnd else {"error": "unknown round"}, 200 if rnd else 404)
            elif self.path == "/api/results":
                self._json(tally(cfg["models"]))
            else:
                self._json({"error": "not found"}, 404)

        def do_POST(self):
            data = self._body()
            if self.path == "/api/round":
                prompt, mode = (data.get("prompt") or "").strip(), data.get("mode", "chat")
                if not prompt or mode not in ("chat", "hermes"):
                    return self._json({"error": "a prompt and a mode (chat or hermes) are needed"}, 400)
                return self._json(public(new_round(cfg, prompt, mode)))
            rnd = ROUNDS.get(data.get("round", ""))
            if not rnd:
                return self._json({"error": "unknown round"}, 404)
            if self.path == "/api/run":
                label = data.get("side")
                if label not in ("A", "B") or label in rnd["sides"]:
                    return self._json({"error": "that side already ran"}, 400)
                if BUSY.locked():
                    return self._json({"error": "the other side is still running"}, 409)
                threading.Thread(target=run_side, args=(cfg, rnd, label), daemon=True).start()
                return self._json(public(rnd))
            if self.path == "/api/rate":
                if "rating" in rnd:
                    return self._json({"error": "already rated"}, 400)
                rating = data.get("rating") or {}
                for label in ("A", "B"):
                    if isinstance(rating.get(label), dict):
                        rating[label]["ui_freeze_max_ms"] = (data.get("freeze") or {}).get(label)
                save_rating(rnd, rating)
                return self._json(public(rnd))
            self._json({"error": "not found"}, 404)

    return Handler


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--report", action="store_true", help="print the tally of rated rounds and exit")
    p.add_argument("--no-browser", action="store_true")
    args = p.parse_args()
    cfg = {**DEFAULTS, **(load_config().get("ab") or {})}
    if len(cfg.get("models") or []) != 2:
        sys.exit("config.yaml needs ab.models: a list of the two Ollama model names to compare")
    if args.report:
        print(json.dumps(tally(cfg["models"]), indent=2))
        return
    url = f"http://127.0.0.1:{cfg['port']}"
    server = ThreadingHTTPServer(("127.0.0.1", cfg["port"]), make_handler(cfg))
    print(f"A/B test on {url} (Ctrl+C to stop). Results: {RESULTS}")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
