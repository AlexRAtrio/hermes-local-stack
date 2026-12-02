"""How many Claude tokens delegating to Hermes saved, from the numbers recorded for each task.

    .venv\\Scripts\\python.exe usage.py            # every task
    .venv\\Scripts\\python.exe usage.py --days 7   # last 7 days
    .venv\\Scripts\\python.exe usage.py --json      # summary + recent tasks as JSON (hermes-console)

For each finished task:
  Claude used   task text Claude wrote + every reply the tools sent back (measured, ~4 chars per token)
  research      search results and page text Hermes read. A lower bound for what Claude would have read
                doing it itself: each tool output is cut at 5000 chars in Hermes's event stream.
  Hermes in     Hermes's own input-token count, summed over all its steps. An upper bound: each step
                re-reads Hermes's system prompt and the whole conversation so far.
So doing the task directly would likely have cost Claude between "research" and "Hermes in".
Not counted: the ~1K tokens of tool descriptions Claude loads per conversation with the connector on.
"""
from __future__ import annotations

import argparse
import json
import time
from datetime import datetime
from pathlib import Path

JOBS = Path(__file__).resolve().parent / "data" / "jobs"
CHARS_PER_TOKEN = 4


def tok(chars: int) -> int:
    return round(chars / CHARS_PER_TOKEN)


def load(since: float = 0) -> list[dict]:
    jobs = []
    for f in JOBS.glob("*.json"):
        try:
            j = json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if j.get("created", 0) >= since:
            jobs.append(j)
    return sorted(jobs, key=lambda j: j["created"])


def counted(jobs: list[dict]) -> list[dict]:
    return [j for j in jobs if j.get("status") == "done" and "claude_chars" in j]


def summary(jobs: list[dict]) -> dict:
    done = counted(jobs)
    used = sum(tok(j["claude_chars"]) for j in done)
    low = sum(tok(j.get("research_chars", 0)) for j in done)
    high = sum(j.get("hermes_tokens", {}).get("input", 0) for j in done)
    return {"tasks": len(jobs), "counted": len(done), "claude_used": used, "direct_low": low, "direct_high": high,
            "saved_low": max(low - used, 0), "saved_high": max(high - used, 0)}


def as_json(jobs: list[dict], recent: int = 30) -> str:
    """Summary plus the most recent tasks (any status), for hermes-console."""
    rows = []
    for j in reversed(jobs[-recent:]):
        end = j.get("finished") or time.time()
        rows.append({"id": j["id"], "created": j["created"], "status": j.get("status"), "task": j["task"][:300],
                     "elapsed_s": round(end - (j.get("started") or j["created"]), 1),
                     "tools": len(j.get("tools_used", [])), "error": (j.get("error") or "")[:300],
                     "claude_used": tok(j["claude_chars"]) if "claude_chars" in j else None,
                     "research": tok(j.get("research_chars", 0)),
                     "hermes_in": j.get("hermes_tokens", {}).get("input")})
    return json.dumps({"summary": summary(jobs), "recent": rows})


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--days", type=float, help="only tasks from the last N days")
    ap.add_argument("--json", action="store_true", help="machine-readable output (used by hermes-console)")
    args = ap.parse_args()
    jobs = load(time.time() - args.days * 86400 if args.days else 0)
    if args.json:
        print(as_json(jobs))
        return
    done = counted(jobs)

    print(f"{'task':<11}{'date':<12}{'tools':>6}{'Claude used':>13}{'research':>10}{'Hermes in':>11}  task")
    for j in done:
        print(f"{j['id']:<11}{datetime.fromtimestamp(j['created']):%Y-%m-%d}  {len(j.get('tools_used', [])):>5}"
              f"{tok(j['claude_chars']):>13,}{tok(j.get('research_chars', 0)):>10,}"
              f"{j.get('hermes_tokens', {}).get('input', 0):>11,}  {j['task'][:50]!r}")
    if not done:
        print("(no finished tasks with token data yet; tasks before this feature aren't counted)")
        return

    s = summary(jobs)
    skipped = s["tasks"] - s["counted"]
    print(f"\n{s['counted']} tasks counted" + (f" ({skipped} failed, unfinished or from before token tracking)" if skipped else ""))
    print(f"Claude actually used:          {s['claude_used']:>9,} tokens")
    print(f"Doing it directly, estimated:  {s['direct_low']:>9,} to {s['direct_high']:,} tokens")
    if s["direct_high"] > s["claude_used"]:
        print(f"Saved, estimated:              {s['saved_low']:>9,} to {s['saved_high']:,} tokens")


if __name__ == "__main__":
    main()
