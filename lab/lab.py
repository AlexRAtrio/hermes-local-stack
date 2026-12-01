"""Shared helpers for chat.py, ask.py and compare.py."""
from __future__ import annotations

import json
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

import openai
import yaml

ROOT = Path(__file__).resolve().parent
LOG_DIR = ROOT / "logs"
RUNS_DIR = ROOT / "runs"


class LabError(Exception):
    """An error whose message is meant to be shown to the user as-is."""


# ---------------------------------------------------------------- config

def load_config(path: Path = ROOT / "config.yaml") -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def get_model(cfg: dict, alias: str) -> dict:
    """Look up a model by alias (or by its full Ollama name)."""
    models = cfg["models"]
    for a, m in models.items():
        if alias in (a, m["name"]):
            return {"alias": a, **m}
    raise LabError(f"unknown model '{alias}'. Aliases in config.yaml: {', '.join(models)}")


def resolve_system(cfg: dict, value: str | None) -> str:
    """Preset name -> preset text; anything else is used as literal text."""
    if value is None:
        value = cfg.get("default_system") or ""
    return cfg.get("system_presets", {}).get(value, value)


# ---------------------------------------------------------------- client

def make_client(cfg: dict) -> openai.OpenAI:
    # max_retries=0 so "Ollama isn't running" fails immediately instead of after backoff.
    return openai.OpenAI(base_url=cfg["base_url"], api_key=cfg.get("api_key", "ollama"), max_retries=0)


def _with_tag(name: str) -> str:
    return name if ":" in name.rsplit("/", 1)[-1] else name + ":latest"


def _not_running(client) -> LabError:
    return LabError(
        f"can't reach Ollama at {client.base_url}. "
        "Start the Ollama app (or run `ollama serve`) and try again."
    )


def _not_pulled(name: str) -> LabError:
    return LabError(f"model '{name}' isn't pulled. Run:\n  ollama pull {name}")


def check_ready(client, model: dict) -> None:
    """Raise LabError if Ollama is down or the model isn't pulled."""
    try:
        available = {_with_tag(m.id) for m in client.models.list()}
    except openai.APIConnectionError:
        raise _not_running(client) from None
    if _with_tag(model["name"]) not in available:
        raise _not_pulled(model["name"])


def unload(cfg: dict, model: dict) -> None:
    """Ask Ollama to drop a model from memory now (native API, best effort)."""
    root = cfg["base_url"].rstrip("/").removesuffix("/v1")
    body = json.dumps({"model": model["name"], "keep_alive": 0}).encode()
    req = urllib.request.Request(f"{root}/api/generate", data=body, headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=30).close()
    except OSError:
        pass


# ---------------------------------------------------------------- streaming

class ThinkFilter:
    """Splits a token stream into visible text and <think>...</think> content.

    Handles tags that are split across chunks.
    """
    OPEN, CLOSE = "<think>", "</think>"

    def __init__(self):
        self.buf = ""
        self.in_think = False
        self.thinking: list[str] = []

    def feed(self, text: str) -> str:
        self.buf += text
        out = []
        while True:
            tag = self.CLOSE if self.in_think else self.OPEN
            i = self.buf.find(tag)
            if i >= 0:
                part, self.buf = self.buf[:i], self.buf[i + len(tag):]
                (self.thinking if self.in_think else out).append(part)
                self.in_think = not self.in_think
                continue
            keep = _partial_tag_len(self.buf, tag)
            part, self.buf = self.buf[:len(self.buf) - keep], self.buf[len(self.buf) - keep:]
            (self.thinking if self.in_think else out).append(part)
            return "".join(out)

    def flush(self) -> str:
        part, self.buf = self.buf, ""
        if self.in_think:
            self.thinking.append(part)
            return ""
        return part

    @property
    def thought(self) -> str:
        return "".join(self.thinking).strip()


def _partial_tag_len(s: str, tag: str) -> int:
    """Length of the longest suffix of s that could be the start of tag."""
    for n in range(min(len(s), len(tag) - 1), 0, -1):
        if s.endswith(tag[:n]):
            return n
    return 0


def stream_chat(client, model: dict, messages: list[dict], hide_think: bool = True, on_text=None) -> dict:
    """Stream one completion. Calls on_text(str) with displayable text as it arrives.

    Returns the answer (think blocks removed), the thinking, and timing stats.
    """
    kwargs = dict(
        model=model["name"],
        messages=messages,
        stream=True,
        stream_options={"include_usage": True},
        **model.get("params", {}),
    )
    if model.get("extra_body"):
        kwargs["extra_body"] = model["extra_body"]

    emit = on_text or (lambda _t: None)
    filt = ThinkFilter()
    answer, reasoning = [], []
    usage, ttft, chunks = None, None, 0
    shown_any = False          # used to trim leading whitespace from the visible answer
    in_reasoning_display = False

    t0 = time.perf_counter()
    try:
        for chunk in client.chat.completions.create(**kwargs):
            if getattr(chunk, "usage", None):
                usage = chunk.usage
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta
            # Some Ollama models return thinking in a separate field instead of <think> tags.
            r = getattr(delta, "reasoning", None) or getattr(delta, "reasoning_content", None)
            text = delta.content or ""
            if not (r or text):
                continue
            chunks += 1
            if ttft is None:
                ttft = time.perf_counter() - t0

            if r:
                reasoning.append(r)
                if not hide_think:
                    if not in_reasoning_display:
                        emit("<think>")
                        in_reasoning_display = True
                    emit(r)
            if text:
                if in_reasoning_display:
                    emit("</think>\n\n")
                    in_reasoning_display = False
                visible = filt.feed(text)
                answer.append(visible)
                if hide_think:
                    if not shown_any:
                        visible = visible.lstrip()
                        shown_any = bool(visible)
                    if visible:
                        emit(visible)
                else:
                    emit(text)
        tail = filt.flush()
        answer.append(tail)
        if hide_think and tail:
            emit(tail if shown_any else tail.lstrip())
        if in_reasoning_display:
            emit("</think>")
    except openai.NotFoundError:
        raise _not_pulled(model["name"]) from None
    except openai.APIConnectionError:
        raise _not_running(client) from None
    total = time.perf_counter() - t0

    estimated = usage is None or not getattr(usage, "completion_tokens", None)
    tokens = chunks if estimated else usage.completion_tokens
    gen_time = total - (ttft or 0)
    return {
        "alias": model["alias"],
        "model": model["name"],
        "answer": "".join(answer).strip(),
        "thinking": ("".join(reasoning) + filt.thought).strip(),
        "ttft_s": round(ttft or total, 3),
        "total_s": round(total, 3),
        "prompt_tokens": None if usage is None else getattr(usage, "prompt_tokens", None),
        "completion_tokens": tokens,
        "tokens_estimated": estimated,
        "tokens_per_s": round(tokens / gen_time, 1) if gen_time > 0 else 0.0,
    }


def format_stats(r: dict) -> str:
    approx = "~" if r["tokens_estimated"] else ""
    return (f"{approx}{r['completion_tokens']} tok | {approx}{r['tokens_per_s']} tok/s | "
            f"first token {r['ttft_s']:.2f}s | total {r['total_s']:.2f}s")


# ---------------------------------------------------------------- files / console

def timestamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def new_log_path(tool: str) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]
    return LOG_DIR / f"{stamp}_{tool}.json"


def save_json(path: Path, data: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def setup_console() -> None:
    """UTF-8 everywhere, so model output and piped text survive the Windows console."""
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
