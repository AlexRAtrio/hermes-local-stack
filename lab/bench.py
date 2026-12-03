"""Latency benchmark: one model behind different OpenAI-compatible servers (Ollama, llama.cpp).

    python bench.py ollama                 # a server from config.yaml's `bench_servers`
    python bench.py llamacpp --model x     # override the model name sent
    python bench.py --report               # compare everything recorded in runs/bench.jsonl

Scenarios, run in this order against one server, with the model already loaded:

  short      tiny prompt; mostly measures generation speed
  cold       ~7K-token agent-style system prompt nobody has seen before (a fresh nonce at the start)
  new_chat   same system prompt, different question: what a new Hermes chat looks like
  follow_up  the new_chat conversation plus its reply and one more question

Time to first token (TTFT) includes reading the prompt; on `cold` that's the whole prompt, on the
others it's whatever the server couldn't reuse from its cache. Thinking tokens count as output.
"""
from __future__ import annotations

import argparse
import json
import secrets
import statistics
import sys
import time
import urllib.request
from datetime import datetime

from lab import RUNS_DIR, LabError, load_config

RESULTS = RUNS_DIR / "bench.jsonl"
SCENARIOS = ("short", "cold", "new_chat", "follow_up")


def agent_system_prompt(nonce: str, tools: int = 40) -> str:
    """~7K tokens shaped like an agent's instructions plus tool schemas (stable after the nonce)."""
    head = (f"Session {nonce}.\nYou are a research and coding agent running in an isolated container. "
            "Use tools when they help; prefer primary sources; cite URLs; keep answers short.\n\n# Tools\n")
    body = []
    for i in range(tools):
        body.append(json.dumps({
            "type": "function",
            "function": {
                "name": f"tool_{i:02d}_{['search', 'read', 'write', 'run', 'browse', 'list'][i % 6]}",
                "description": (f"Tool number {i}. Performs operation {i} on the workspace and returns a JSON "
                                "object with `ok`, `result` and `error`. Use it only when the task needs it; "
                                "do not call it repeatedly with the same arguments. Large outputs are truncated."),
                "parameters": {"type": "object", "properties": {
                    "path": {"type": "string", "description": "Workspace-relative path or URL to act on."},
                    "query": {"type": "string", "description": "Free-text query, command or content."},
                    "limit": {"type": "integer", "description": "Maximum number of items or bytes to return."},
                    "timeout": {"type": "integer", "description": "Seconds before giving up (default 60)."},
                }, "required": ["path"]},
            },
        }))
    return head + "\n".join(body)


def stream(url: str, model: str, messages: list, max_tokens: int, timeout: float = 900) -> dict:
    """One streamed chat completion; returns timing, token counts and the reply text."""
    body = {"model": model, "messages": messages, "max_tokens": max_tokens, "stream": True,
            "stream_options": {"include_usage": True}, "temperature": 0.6, "top_p": 0.95, "top_k": 20}
    req = urllib.request.Request(url.rstrip("/") + "/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer x"})
    t0 = time.perf_counter()
    ttft, chunks, text, usage, timings = None, 0, [], {}, {}
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        for raw in resp:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:") or line == "data: [DONE]":
                continue
            ev = json.loads(line[5:])
            usage = ev.get("usage") or usage
            timings = ev.get("timings") or timings
            for choice in ev.get("choices") or []:
                d = choice.get("delta") or {}
                piece = d.get("content") or d.get("reasoning_content") or d.get("reasoning") or ""
                if piece:
                    ttft = ttft if ttft is not None else time.perf_counter() - t0
                    chunks += 1
                    if d.get("content"):
                        text.append(d["content"])
    total = time.perf_counter() - t0
    out_tokens = usage.get("completion_tokens") or chunks
    gen_time = total - (ttft or total)
    return {
        "ttft": round(ttft or total, 2), "total": round(total, 2),
        "prompt_tokens": usage.get("prompt_tokens"),
        # llama.cpp reports how many prompt tokens it actually had to process (the rest came from cache)
        "prompt_processed": timings.get("prompt_n"),
        "out_tokens": out_tokens,
        "gen_tps": round((out_tokens - 1) / gen_time, 1) if gen_time > 0 and out_tokens > 1 else None,
        "reply": "".join(text),
    }


def run(server: str, url: str, model: str, max_tokens: int, short_reps: int) -> list[dict]:
    nonce = secrets.token_hex(6)
    system = agent_system_prompt(nonce)
    rows = []

    def record(scenario: str, messages: list, n: int = max_tokens) -> dict:
        r = stream(url, model, messages, n)
        row = {"at": datetime.now().isoformat(timespec="seconds"), "server": server, "model": model,
               "scenario": scenario, **{k: v for k, v in r.items() if k != "reply"}}
        rows.append(row)
        cached = (f", processed {r['prompt_processed']}" if r["prompt_processed"] is not None else "")
        print(f"  {scenario:<10} TTFT {r['ttft']:>6.1f} s   total {r['total']:>6.1f} s   "
              f"prompt {r['prompt_tokens']}{cached}   out {r['out_tokens']}   {r['gen_tps']} tok/s", flush=True)
        return r

    for _ in range(short_reps):
        record("short", [{"role": "user", "content": f"({secrets.token_hex(3)}) In two sentences: why is the sky blue?"}])
    record("cold", [{"role": "system", "content": system},
                    {"role": "user", "content": "What's the capital of Australia? One line."}])
    q1 = [{"role": "system", "content": system},
          {"role": "user", "content": "Name three rivers in Switzerland. One line."}]
    r = record("new_chat", q1)
    record("follow_up", q1 + [{"role": "assistant", "content": r["reply"] or "OK."},
                              {"role": "user", "content": "Which of them is the longest? One line."}])
    return rows


def report() -> None:
    if not RESULTS.exists():
        raise LabError(f"no results yet ({RESULTS})")
    rows = [json.loads(line) for line in RESULTS.read_text(encoding="utf-8").splitlines() if line.strip()]
    by = {}
    for r in rows:
        by.setdefault((r["server"], r["scenario"]), []).append(r)
    servers = list(dict.fromkeys(r["server"] for r in rows))
    print(f"{'scenario':<10}" + "".join(f"{s:>28}" for s in servers))
    print(f"{'':<10}" + "".join(f"{'TTFT s / gen tok/s (n)':>28}" for _ in servers))
    for sc in SCENARIOS:
        cells = []
        for s in servers:
            rs = by.get((s, sc), [])
            if not rs:
                cells.append(f"{'-':>28}")
                continue
            ttft = statistics.median(r["ttft"] for r in rs)
            tps = [r["gen_tps"] for r in rs if r["gen_tps"]]
            cells.append(f"{f'{ttft:.1f} / {statistics.median(tps) if tps else 0:.1f} ({len(rs)})':>28}")
        print(f"{sc:<10}" + "".join(cells))


def main() -> None:
    cfg = load_config()
    servers = cfg.get("bench_servers", {})
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("server", nargs="?", help=f"one of: {', '.join(servers)}")
    p.add_argument("--model", help="model name to send (default: the server's entry in config.yaml)")
    p.add_argument("--label", help="name to record the run under (default: the server name)")
    p.add_argument("--max-tokens", type=int, default=200)
    p.add_argument("--short-reps", type=int, default=3)
    p.add_argument("--report", action="store_true", help="print the comparison of all recorded runs")
    a = p.parse_args()
    try:
        if a.report:
            return report()
        if a.server not in servers:
            raise LabError(f"pick a server: {', '.join(servers)} (bench_servers in config.yaml)")
        srv = servers[a.server]
        label = a.label or a.server
        print(f"{label}: {srv['url']}  model {a.model or srv['model']}")
        rows = run(label, srv["url"], a.model or srv["model"], a.max_tokens, a.short_reps)
        RUNS_DIR.mkdir(exist_ok=True)
        with RESULTS.open("a", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")
        print(f"saved to {RESULTS}")
    except LabError as e:
        sys.exit(f"error: {e}")
    except OSError as e:
        sys.exit(f"error: can't reach the server ({e})")


if __name__ == "__main__":
    main()
