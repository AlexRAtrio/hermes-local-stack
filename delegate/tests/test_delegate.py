"""Tests with a fake Hermes: no model, no network."""
import asyncio
import json
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from jobs import JobRunner  # noqa: E402

FAKE_HERMES = r'''
import json, sys, time
prompt = open(sys.argv[1], encoding="utf-8").read()
if "FAIL" in prompt:
    print(json.dumps({"type": "result", "exit_code": 1, "text": "something broke"})); sys.exit(1)
print(json.dumps({"type": "system", "subtype": "init"}))
print(json.dumps({"type": "tool_use", "name": "web_search", "input": {"query": "ollama version"}}))
print(json.dumps({"type": "tool_result", "name": "web_search", "output": "x" * 1200}))
time.sleep(float("SLOW" in prompt) * 30)
print(json.dumps({"type": "result", "session_id": "s1", "exit_code": 0, "text": "Answer: 42",
                  "tokens": {"input": 9000, "output": 300, "total": 9300}}))
'''


@pytest.fixture
def runner(tmp_path, monkeypatch):
    fake = tmp_path / "fake_hermes.py"
    fake.write_text(FAKE_HERMES, encoding="utf-8")
    r = JobRunner(tmp_path, "unused", "unused", command=lambda prompt, extra, backend: [sys.executable, str(fake), str(prompt)])
    monkeypatch.setattr(r, "_ollama_up", lambda: True)
    return r


def wait_for(job, timeout=20):
    end = time.time() + timeout
    while job.status in ("queued", "running") and time.time() < end:
        time.sleep(0.1)
    return job


def test_job_runs_and_records_tools(runner):
    job = wait_for(runner.submit("find the answer"))
    assert job.status == "done"
    assert job.result == "Answer: 42"
    assert job.tools_used == ["web_search(ollama version)"]
    assert job.research_chars == 1200 and job.hermes_tokens["input"] == 9000
    runner.count_claude_chars(job, 500)
    assert json.loads((runner.dir / f"{job.id}.json").read_text(encoding="utf-8"))["claude_chars"] == 500
    assert "TASK:\nfind the answer" in (runner.dir / f"{job.id}.prompt.txt").read_text(encoding="utf-8")


def test_prompt_ends_with_the_format_rule_and_unsourced_answers_are_flagged(runner, monkeypatch):
    job = wait_for(runner.submit("find the answer in 2 lines"))
    prompt = (runner.dir / f"{job.id}.prompt.txt").read_text(encoding="utf-8")
    assert prompt.rstrip().endswith('"Gaps:" line (what you couldn\'t find or confirm, or "none").')
    monkeypatch.setenv("DELEGATE_TOKEN", "x" * 40)
    import server
    view = server._view(job, 8000)                        # "Answer: 42" has no URL
    assert "how_to_use" in view and "No source URLs" in view["warning"]
    job.result = "42 [1]\nSources:\n1. https://example.com\nGaps: none"
    assert "warning" not in server._view(job, 8000)


def test_failure_is_reported(runner):
    job = wait_for(runner.submit("please FAIL"))
    assert job.status == "failed" and job.error == "something broke"


def test_queue_order_and_cancel(runner):
    slow = runner.submit("SLOW task")
    second = runner.submit("next task")
    time.sleep(1)
    assert slow.status == "running" and runner.queue_position(second.id) == 1
    runner.cancel(slow.id)
    assert wait_for(second).status == "done"
    assert slow.status == "cancelled"


def test_restart_marks_unfinished_jobs_failed(runner, tmp_path):
    job = runner.submit("SLOW task")
    time.sleep(1)
    data = json.loads((runner.dir / f"{job.id}.json").read_text(encoding="utf-8"))
    assert data["status"] == "running"
    runner.cancel(job.id)
    # Simulate a restart: a fresh runner finds a job file still marked "running".
    fresh_dir = tmp_path / "copy"
    (fresh_dir / "jobs").mkdir(parents=True)
    data["status"] = "running"
    (fresh_dir / "jobs" / f"{job.id}.json").write_text(json.dumps(data), encoding="utf-8")
    restarted = JobRunner(fresh_dir, "unused", "unused")
    assert restarted.get(job.id).status == "failed"
    assert "restarted" in restarted.get(job.id).error


def test_keep_warm_decisions(tmp_path):
    from warm import KeepWarm, decide

    assert decide(True, "qwen3.6-agent", []) == "pin"                         # nothing loaded: load it
    assert decide(True, "qwen3.6-agent", ["qwen3.6-agent:latest"]) == "pin"   # loaded: keep it pinned
    assert decide(True, "qwen3.6-agent", ["devstral-small-2:latest"]) == "wait"  # lab in use: don't evict
    assert decide(False, "qwen3.6-agent", []) == "skip"                       # switched off
    flag = tmp_path / "warm.json"
    kw = KeepWarm(flag, "qwen3.6-agent")
    assert kw.enabled()                       # default on when no flag file
    flag.write_text('{"enabled": false}')
    assert not kw.enabled()


def test_ollama_guard_allows_only_model_use():
    from ollama_guard import allowed

    assert allowed("POST", "/v1/chat/completions") and allowed("POST", "/api/chat")
    assert allowed("GET", "/api/version") and allowed("GET", "/v1/models/qwen3.6-agent")
    for method, path in [("DELETE", "/api/delete"), ("POST", "/api/pull"), ("POST", "/api/create"),
                         ("POST", "/api/push"), ("POST", "/api/copy"), ("GET", "/api/chat"),
                         ("POST", "/api/chat/../delete")]:
        assert not allowed(method, path), (method, path)


def test_bearer_auth_blocks_missing_and_wrong_tokens(monkeypatch):
    monkeypatch.setenv("DELEGATE_TOKEN", "x" * 40)
    import server

    calls = []

    async def inner(scope, receive, send):
        calls.append(scope["path"])

    auth = server.BearerAuth(inner, "x" * 40)

    async def request(path, method="POST", token=None):
        sent = []
        headers = [(b"authorization", f"Bearer {token}".encode())] if token else []
        scope = {"type": "http", "path": path, "method": method, "headers": headers}

        async def send(msg):
            sent.append(msg)
        await auth(scope, None, send)
        return sent[0]["status"] if sent else 200

    assert asyncio.run(request("/mcp")) == 401
    assert asyncio.run(request("/mcp", token="wrong")) == 401
    assert asyncio.run(request("/health", method="GET")) == 200
    assert asyncio.run(request("/mcp", token="x" * 40)) == 200
    assert calls == ["/mcp"]


def test_usage_replays_steps_with_cached_rereads(tmp_path):
    import sqlite3
    import usage
    msgs = [("user", "b" * 4000),                       # brief + task: already in Claude's conversation
            ("assistant", "q" * 400),                   # call 1 reads nothing new
            ("tool", "p" * 40000),                      # page: 10,000 tokens
            ("assistant", "q" * 400),                   # call 2: new = 100 (call) + 10,000 (page)
            ("tool", "p" * 20000),                      # 5,000
            ("assistant", "a" * 400)]                   # call 3: new 5,100, re-read 10,100
    r = usage.replay(msgs, output_tokens=500, final_answer="a" * 400)
    assert r == {"new": 15_200 + 400, "reread": 10_100}  # written = 500 output - 100 final answer
    db = sqlite3.connect(tmp_path / "state.db")
    db.execute("CREATE TABLE messages (session_id, role, content, tool_calls)")
    db.executemany("INSERT INTO messages VALUES ('s1', ?, ?, NULL)", msgs)
    db.commit()
    job = {"id": "j", "status": "done", "claude_chars": 2000, "hermes_session": "s1",
           "hermes_tokens": {"output": 500}, "result": "a" * 400, "research_chars": 999}
    e = usage.estimate(job, usage.open_db(tmp_path / "state.db"))
    assert e == {"used": 500, "low": 15_600 + 1_010, "high": 15_600 + 10_100, "replayed": True}
    assert usage.estimate({**job, "hermes_session": "gone"}, None)["low"] == 250     # fallback: recorded text
