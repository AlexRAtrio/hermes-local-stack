"""How many Claude tokens delegating to Hermes saved, from the numbers recorded for each task.

    .venv\\Scripts\\python.exe usage.py            # every task
    .venv\\Scripts\\python.exe usage.py --days 7   # last 7 days
    .venv\\Scripts\\python.exe usage.py --json      # summary + recent tasks as JSON (hermes-console)

Run it in the container (hermes-console does), where it can read Hermes's session database.

For each finished task:
  Claude used   measured: the task text Claude wrote + every reply the tools sent back (~4 chars per token).
  Direct        estimated: Claude doing the same steps itself. Replayed from Hermes's session, step by step:
                  new       each search result / page Hermes read, read once (full text, not cut), plus what
                            Hermes wrote along the way (queries, reasoning) as Claude's output
                  re-reads  at every later step the model reads everything so far again. Claude caches it,
                            and cached re-reads cost about 1/10 (low end); uncached they cost in full (high end).
                low = new + re-reads / 10,  high = new + re-reads
  Saved         direct - Claude used.
Not counted: the ~1K tokens of connector tool descriptions Claude loads per conversation, and Claude's own
conversation, which it would also re-read at each extra step (so the estimate leans low).
Totals are also split by backend (local = the laptop's model, blablador, anthropic; tasks from before the
Blablador backend count as local), with the tokens (and, for Anthropic, the dollars) the guards counted.
Tasks whose Hermes session is gone fall back to the page text recorded in the task (cut at 5000 chars
per page), counted once.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import time
from datetime import datetime
from pathlib import Path

JOBS = Path(__file__).resolve().parent / "data" / "jobs"
HERMES_DB = Path(os.environ.get("HERMES_HOME", "/opt/data")) / "state.db"
CHARS_PER_TOKEN = 4
CACHED = 0.1        # a cached re-read costs about a tenth of a fresh one (Anthropic's prompt-cache pricing)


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


def open_db(path: Path = HERMES_DB) -> sqlite3.Connection | None:
    if not path.exists():
        return None
    try:
        return sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
    except sqlite3.Error:
        return None


def replay(messages: list[tuple[str, str]], output_tokens: int, final_answer: str) -> dict:
    """Tokens Claude would spend doing these steps itself. messages: (role, text) in order; each assistant
    message is one model call, which reads everything before it."""
    new = reread = pending = seen = 0
    for i, (role, text) in enumerate(messages):
        if i == 0 and role == "user":
            continue            # Hermes's brief + task: the request is already in Claude's conversation
        if role == "assistant":
            new += pending
            reread += seen
            seen += pending
            pending = 0
        pending += tok(len(text or ""))
    # Hermes's output (queries, reasoning, answer) stands in for what Claude would write, minus the final
    # answer: Claude writes its reply to the user either way.
    written = max(output_tokens - tok(len(final_answer)), 0)
    return {"new": new + written, "reread": reread}


def session_messages(db: sqlite3.Connection, session: str) -> list[tuple[str, str]]:
    rows = db.execute("SELECT role, coalesce(content, '') || coalesce(tool_calls, '') FROM messages "
                      "WHERE session_id = ? ORDER BY rowid", (session,)).fetchall()
    return [(r, t) for r, t in rows]


def estimate(job: dict, db: sqlite3.Connection | None) -> dict:
    """{'used', 'low', 'high', 'replayed'} for one finished task."""
    used = tok(job["claude_chars"])
    msgs = []
    if db is not None and job.get("hermes_session"):
        try:
            msgs = session_messages(db, job["hermes_session"])
        except sqlite3.Error:
            msgs = []
    if msgs:
        r = replay(msgs, job.get("hermes_tokens", {}).get("output", 0), job.get("result", ""))
        low, high = r["new"] + round(r["reread"] * CACHED), r["new"] + r["reread"]
    else:
        low = high = tok(job.get("research_chars", 0))
    return {"used": used, "low": low, "high": high, "replayed": bool(msgs)}


def counted(jobs: list[dict]) -> list[dict]:
    return [j for j in jobs if j.get("status") == "done" and "claude_chars" in j]


def estimate_all(jobs: list[dict]) -> dict[str, dict]:
    db = open_db()
    try:
        return {j["id"]: estimate(j, db) for j in counted(jobs)}
    finally:
        if db is not None:
            db.close()


def summary(jobs: list[dict], estimates: dict[str, dict], split: bool = True) -> dict:
    done = counted(jobs)
    used = sum(estimates[j["id"]]["used"] for j in done)
    low = sum(estimates[j["id"]]["low"] for j in done)
    high = sum(estimates[j["id"]]["high"] for j in done)
    return {"tasks": len(jobs), "counted": len(done), "claude_used": used, "direct_low": low, "direct_high": high,
            "saved_low": max(low - used, 0), "saved_high": max(high - used, 0),
            "replayed": sum(estimates[j["id"]]["replayed"] for j in done), "cached_weight": CACHED,
            **({"by_backend": by_backend(jobs, estimates)} if split else {})}


def by_backend(jobs: list[dict], estimates: dict[str, dict]) -> dict:
    out = {}
    for b in sorted({j.get("backend", "local") for j in jobs}):
        mine = [j for j in jobs if j.get("backend", "local") == b]
        s = summary(mine, estimates, split=False)
        out[b] = {k: s[k] for k in ("tasks", "counted", "claude_used", "saved_low", "saved_high")}
        out[b]["fallbacks"] = sum(1 for j in mine if j.get("fallback"))
        if b != "local":
            out[b][f"{b}_tokens"] = sum((j.get("backend_tokens") or {}).get("total", 0) for j in mine)
        if b == "anthropic":
            out[b]["usd"] = round(sum((j.get("backend_tokens") or {}).get("usd", 0) for j in mine), 4)
    return out


def as_json(jobs: list[dict], recent: int = 30) -> str:
    """Summary plus the most recent tasks (any status), for hermes-console."""
    est = estimate_all(jobs)
    rows = []
    for j in reversed(jobs[-recent:]):
        end = j.get("finished") or time.time()
        e = est.get(j["id"])
        rows.append({"id": j["id"], "created": j["created"], "status": j.get("status"), "task": j["task"][:300],
                     "elapsed_s": round(end - (j.get("started") or j["created"]), 1),
                     "tools": len(j.get("tools_used", [])), "error": (j.get("error") or "")[:300],
                     "backend": j.get("backend", "local"), "model": j.get("model", ""), "fallback": j.get("fallback", ""),
                     "claude_used": e["used"] if e else None,
                     "direct_low": e["low"] if e else None, "direct_high": e["high"] if e else None})
    return json.dumps({"summary": summary(jobs, est), "recent": rows})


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
    if not done:
        print("(no finished tasks with token data yet; tasks before this feature aren't counted)")
        return
    est = estimate_all(jobs)
    print(f"{'task':<11}{'date':<12}{'backend':<10}{'tools':>6}{'Claude used':>13}{'direct, est.':>18}  task")
    for j in done:
        e = est[j["id"]]
        rng = f"{e['low']:,}-{e['high']:,}" if e["replayed"] else f"~{e['low']:,}"
        print(f"{j['id']:<11}{datetime.fromtimestamp(j['created']):%Y-%m-%d}  {j.get('backend', 'local'):<10}"
              f"{len(j.get('tools_used', [])):>5}"
              f"{e['used']:>13,}{rng:>18}  {j['task'][:50]!r}")

    s = summary(jobs, est)
    skipped = s["tasks"] - s["counted"]
    print(f"\n{s['counted']} tasks counted" + (f" ({skipped} failed, unfinished or from before token tracking)" if skipped else ""))
    print(f"Claude actually used:          {s['claude_used']:>9,} tokens")
    print(f"Doing it directly, estimated:  {s['direct_low']:>9,} to {s['direct_high']:,} tokens")
    print(f"Saved, estimated:              {s['saved_low']:>9,} to {s['saved_high']:,} tokens")
    for b, v in s["by_backend"].items():
        extra = f", {v[f'{b}_tokens']:,} {b.capitalize()} tokens" if f"{b}_tokens" in v else ""
        extra += f", ${v['usd']:.2f}" if "usd" in v else ""
        fb = f", {v['fallbacks']} fell back from Blablador" if v["fallbacks"] else ""
        print(f"  {b:<10} {v['counted']} counted of {v['tasks']}, saved {v['saved_low']:,} to {v['saved_high']:,}{extra}{fb}")
    if s["replayed"] < s["counted"]:
        print(f"({s['counted'] - s['replayed']} tasks without a Hermes session counted roughly, from recorded page text)")


if __name__ == "__main__":
    main()
