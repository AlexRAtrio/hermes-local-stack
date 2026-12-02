"""How many Claude tokens delegating to Hermes saved, from the numbers recorded for each task.

    .venv\\Scripts\\python.exe usage.py            # every task
    .venv\\Scripts\\python.exe usage.py --days 7   # last 7 days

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


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--days", type=float, help="only tasks from the last N days")
    args = ap.parse_args()
    since = time.time() - args.days * 86400 if args.days else 0

    jobs = []
    for f in JOBS.glob("*.json"):
        try:
            j = json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if j.get("created", 0) >= since:
            jobs.append(j)
    jobs.sort(key=lambda j: j["created"])
    counted = [j for j in jobs if j.get("status") == "done" and "claude_chars" in j]

    print(f"{'task':<11}{'date':<12}{'tools':>6}{'Claude used':>13}{'research':>10}{'Hermes in':>11}  task")
    for j in counted:
        print(f"{j['id']:<11}{datetime.fromtimestamp(j['created']):%Y-%m-%d}  {len(j.get('tools_used', [])):>5}"
              f"{tok(j['claude_chars']):>13,}{tok(j.get('research_chars', 0)):>10,}"
              f"{j.get('hermes_tokens', {}).get('input', 0):>11,}  {j['task'][:50]!r}")
    if not counted:
        print("(no finished tasks with token data yet; tasks before this feature aren't counted)")
        return

    used = sum(tok(j["claude_chars"]) for j in counted)
    low = sum(tok(j.get("research_chars", 0)) for j in counted)
    high = sum(j.get("hermes_tokens", {}).get("input", 0) for j in counted)
    skipped = len(jobs) - len(counted)
    print(f"\n{len(counted)} tasks counted" + (f" ({skipped} failed, unfinished or from before token tracking)" if skipped else ""))
    print(f"Claude actually used:          {used:>9,} tokens")
    print(f"Doing it directly, estimated:  {low:>9,} to {high:,} tokens")
    if high > used:
        print(f"Saved, estimated:              {max(low - used, 0):>9,} to {high - used:,} tokens")


if __name__ == "__main__":
    main()
