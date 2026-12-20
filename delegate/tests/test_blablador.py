"""Blablador backend tests with a fake Blablador server and a fake Hermes: no model, no network."""
import json
import logging
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from blablador_guard import BlabladorGuard, normalise  # noqa: E402
from jobs import JobRunner  # noqa: E402

KEY = "blablador-TESTKEY-0123456789abcdef"

LOCAL_HERMES = r'''
import json, sys, time
prompt = open(sys.argv[1], encoding="utf-8").read()
time.sleep(float("SLOWL" in prompt) * 2)
print(json.dumps({"type": "result", "session_id": "local", "exit_code": 0, "text": "local answer https://example.com",
                  "tokens": {"input": 10, "output": 5, "total": 15}}))
'''

# Talks to the guard like Hermes's OpenAI client: streamed chat completion, then one JSON result line.
BLABLADOR_HERMES = r'''
import json, sys, urllib.request, urllib.error
prompt = open(sys.argv[1], encoding="utf-8").read()
args = sys.argv[2:]
base, model = args[args.index("--base-url") + 1], args[args.index("--model") + 1]
req = urllib.request.Request(base + "/chat/completions", method="POST",
    data=json.dumps({"model": model, "stream": True, "messages": [{"role": "user", "content": prompt}]}).encode(),
    headers={"Content-Type": "application/json", "Authorization": "Bearer " + args[args.index("--api-key") + 1]})
try:
    with urllib.request.urlopen(req, timeout=30) as r:
        text = ""
        for line in r.read().decode().splitlines():
            if line.startswith("data:") and "[DONE]" not in line:
                for c in json.loads(line[5:]).get("choices") or []:
                    text += c.get("delta", {}).get("content") or ""
    print(json.dumps({"type": "tool_use", "name": "web_search", "input": {"query": "q"}}))
    print(json.dumps({"type": "result", "session_id": "bb", "exit_code": 0, "text": text}))
except urllib.error.HTTPError as e:
    print(json.dumps({"type": "result", "exit_code": 1, "text": "API error: " + e.read().decode()}))
    sys.exit(1)
'''


class FakeBlablador(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    seen_auth: list = []
    models_seen: list = []
    running = 0
    max_running = 0
    lock = threading.Lock()

    def log_message(self, *a):
        pass

    def _json(self, code, obj, extra=()):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        auth = self.headers.get("Authorization", "")
        if auth != f"Bearer {KEY}":
            return self._json(401, {"error": "invalid token " + auth})
        self._json(200, {"data": [{"id": "alias-code"}, {"id": "alias-fast"}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        auth = self.headers.get("Authorization", "")
        FakeBlablador.seen_auth.append(auth)
        prompt = body["messages"][0]["content"]
        if "BADKEY" in prompt or auth != f"Bearer {KEY}":
            return self._json(401, {"error": f"invalid token {auth}"})   # echoes the key: must be scrubbed
        if "DOWN" in prompt:
            return self._json(503, {"error": "service unavailable"})
        if "THROTTLE" in prompt:
            return self._json(429, {"error": "slow down"}, [("Retry-After", "1")])
        with FakeBlablador.lock:
            FakeBlablador.running += 1
            FakeBlablador.max_running = max(FakeBlablador.max_running, FakeBlablador.running)
        try:
            if "SLOWB" in prompt:
                time.sleep(2)
            FakeBlablador.models_seen.append(body["model"])
            if "FAIL5" in prompt and body["model"] == "alias-code":
                return self._json(502, {"error": "bad gateway"})
            assert body.get("stream_options", {}).get("include_usage") is True
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()

            def send(ev):
                chunk = f"data: {json.dumps(ev)}\n\n".encode()
                self.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
                self.wfile.flush()
            if body["model"] == "alias-code" and ("SILENT" in prompt or "STALL" in prompt):
                send({"choices": [{"delta": {"role": "assistant", "content": ""}}]})   # no token yet
                if "STALL" in prompt:
                    send({"choices": [{"delta": {"content": "Price: "}}]})
                time.sleep(3)
                return
            parts = ["Price: 42 EUR, non‑stop ", "【1】 https://example.org", "\nGaps: none"]
            events = [{"choices": [{"delta": {"content": p}}]} for p in parts]
            events.append({"choices": [], "usage": {"prompt_tokens": 1000, "completion_tokens": 50}})
            for ev in events:
                chunk = f"data: {json.dumps(ev)}\n\n".encode()
                self.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
            done = b"data: [DONE]\n\n"
            self.wfile.write(b"%x\r\n%s\r\n0\r\n\r\n" % (len(done), done))
        finally:
            with FakeBlablador.lock:
                FakeBlablador.running -= 1


@pytest.fixture
def upstream():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeBlablador)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    FakeBlablador.seen_auth, FakeBlablador.running, FakeBlablador.max_running = [], 0, 0
    FakeBlablador.models_seen = []
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


@pytest.fixture
def guard(upstream, tmp_path):
    key_file = tmp_path / "blablador_key"
    key_file.write_text(KEY + "\n", encoding="utf-8")
    g = BlabladorGuard(key_file, upstream=upstream, port=0, max_throttle_wait_s=2.5)
    srv = g.serve()
    g.port = srv.server_address[1]
    yield g
    g.shutdown()


@pytest.fixture
def runner(tmp_path, guard, monkeypatch):
    local, bb = tmp_path / "local_hermes.py", tmp_path / "bb_hermes.py"
    local.write_text(LOCAL_HERMES, encoding="utf-8")
    bb.write_text(BLABLADOR_HERMES, encoding="utf-8")

    def command(prompt, extra, backend):
        return [sys.executable, str(bb if backend == "blablador" else local), str(prompt), *extra]
    chosen = ["blablador"]
    r = JobRunner(tmp_path, "unused", "unused", command=command, guards={"blablador": guard},
                  selected=lambda: chosen[0], local_model=lambda: "qwen-local",
                  remote_models={"blablador": "alias-code"}, concurrency={"blablador": 2})
    r.chosen = chosen       # what the console's toggle says
    monkeypatch.setattr(r, "_ollama_up", lambda: True)
    return r


def saved_files(folder, job, timeout=10):
    """All of the folder's text, once the runner has finished saving `job` (its status changes a moment earlier)."""
    end = time.time() + timeout
    while True:
        try:
            if json.loads((folder / f"{job.id}.json").read_text(encoding="utf-8"))["status"] == job.status:
                return "".join(f.read_text(encoding="utf-8") for f in folder.glob("*"))
        except (OSError, ValueError):
            pass
        assert time.time() < end, "the job was never saved"
        time.sleep(0.05)


def wait_for(job, timeout=30):
    end = time.time() + timeout
    while job.status in ("queued", "running") and time.time() < end:
        time.sleep(0.05)
    return job


def call(url, method="GET", body=None):
    req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body else None,
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer dummy"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def test_normalise():
    assert normalise("42 EUR net, non‑stop") == "42 EUR net, non-stop"
    assert normalise("see 【3】 and 【4†L10-L12】 or 【source: FZJ】") == "see [3] and [4] or source: FZJ"


def test_runs_on_blablador_with_the_real_key_and_normalised_answer(runner, guard):
    job = wait_for(runner.submit("find the price"))
    assert job.status == "done", job.error
    assert (job.backend, job.model, job.fallback) == ("blablador", "alias-code", "")
    assert job.result == "Price: 42 EUR, non-stop [1] https://example.org\nGaps: none"
    assert job.backend_tokens == {"input": 1000, "output": 50, "total": 1050, "requests": 1}
    assert FakeBlablador.seen_auth == [f"Bearer {KEY}"]          # dummy key replaced by the real one
    assert guard.stats(job.id) is None                           # closed: the job's path stops working


def test_local_backend_skips_blablador(runner):
    runner.chosen[0] = "local"
    job = wait_for(runner.submit("find the price"))
    assert (job.status, job.backend, job.model, job.result) == ("done", "local", "qwen-local",
                                                                "local answer https://example.com")
    assert FakeBlablador.seen_auth == []
    runner.chosen[0] = "openai"
    with pytest.raises(ValueError):
        runner.submit("x")


@pytest.mark.parametrize("word,reason", [("DOWN", "server_error"), ("THROTTLE", "throttled")])
def test_a_failing_backend_fails_the_task(runner, word, reason):
    job = wait_for(runner.submit(f"find the price {word}"))
    assert (job.status, job.backend, job.result) == ("failed", "blablador", "")
    assert reason in job.error and "no automatic fallback" in job.error


def test_unreachable_and_missing_key_fail(runner, guard, tmp_path):
    guard.port_upstream, guard._health = 1, (0.0, "")            # nothing listens there
    job = wait_for(runner.submit("find the price"))
    assert job.status == "failed" and "unreachable" in job.error
    guard.key_file.write_text("", encoding="utf-8")
    job = runner.submit("find the price")
    assert job.status == "failed" and "missing_key" in job.error


def test_invalid_key_never_leaks(runner, guard, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    job = wait_for(runner.submit("find the price BADKEY"))
    assert job.status == "failed" and "invalid_key" in job.error
    files = saved_files(tmp_path / "jobs", job)
    assert KEY not in files and KEY not in caplog.text and KEY not in json.dumps(job.__dict__)


def test_chat_path_is_open_only_while_blablador_is_selected(guard):
    url = f"http://127.0.0.1:{guard.port}/chat/v1/chat/completions"
    body = {"model": "alias-code", "stream": True, "messages": [{"role": "user", "content": "hi"}]}
    assert call(url, "POST", body)[0] == 403
    guard.chat_allowed = lambda: True
    guard.job_token_cap = 500                                     # a cap is per task, not for chats
    assert call(url, "POST", body)[0] == 200 and call(url, "POST", body)[0] == 200


def test_guard_refusals(guard):
    base = f"http://127.0.0.1:{guard.port}"
    assert call(f"{base}/job/abcdef1234/v1/models")[0] == 403          # no such running task
    guard.open_job("abcdef1234")
    try:
        status, body = call(f"{base}/job/abcdef1234/v1/chat/completions", "POST",
                            {"model": "gpt-4o", "messages": [{"role": "user", "content": "hi"}]})
        assert status == 403 and "not allowed" in body
        assert call(f"{base}/job/abcdef1234/v1/completions", "POST", {"model": "alias-code"})[0] == 403
        assert call(f"{base}/v1/models")[0] == 403                    # no job id
        status, body = call(f"{base}/job/abcdef1234/v1/models")
        assert status == 200 and "alias-code" in body and KEY not in body
    finally:
        guard.close_job("abcdef1234")


def test_health(guard, tmp_path):
    assert guard.health() == "ok"
    guard.key_file.write_text("wrong-key-123456", encoding="utf-8")
    guard.forget_health()
    assert guard.health() == "invalid_key"
    guard.key_file.unlink()
    guard.forget_health()
    assert guard.health() == "missing_key"
    guard.key_file.write_text(KEY, encoding="utf-8")
    guard.port_upstream = 1
    guard.forget_health()
    assert guard.health() == "unreachable"


def test_token_cap_stops_a_runaway_task(runner, guard):
    guard.job_token_cap = 500        # the first call uses 1050
    guard.open_job("feedc0ffee")
    try:
        body = {"model": "alias-code", "stream": True, "messages": [{"role": "user", "content": "hi"}]}
        url = f"http://127.0.0.1:{guard.port}/job/feedc0ffee/v1/chat/completions"
        assert call(url, "POST", body)[0] == 200
        status, text = call(url, "POST", body)
        assert status == 400 and "budget" in text
    finally:
        guard.close_job("feedc0ffee")


def test_two_queues_run_side_by_side(runner):
    a = runner.submit("SLOWB one")
    b = runner.submit("SLOWB two")
    runner.chosen[0] = "local"
    c = runner.submit("SLOWL local")
    t0 = time.time()
    for j in (a, b, c):
        assert wait_for(j).status == "done", j.error
    assert FakeBlablador.max_running == 2                  # both Blablador tasks at once
    assert time.time() - t0 < 5.5                          # not 2 + 2 + 2 s one after another
    assert (a.backend, b.backend, c.backend) == ("blablador", "blablador", "local")


def test_server_view_shows_backend(runner, monkeypatch):
    monkeypatch.setenv("DELEGATE_TOKEN", "x" * 40)
    import server
    job = wait_for(runner.submit("find the price DOWN"))
    view = server._view(job, 8000)
    assert view["backend"] == "blablador" and view["model"].startswith("alias-code") and "server_error" in view["error"]


def test_usage_splits_by_backend():
    import usage
    jobs = [{"id": "a", "created": 1, "status": "done", "claude_chars": 400, "task": "t", "research_chars": 4000,
             "backend": "blablador", "backend_tokens": {"total": 900}},
            {"id": "b", "created": 2, "status": "done", "claude_chars": 400, "task": "t", "research_chars": 8000,
             "backend": "local", "fallback": "throttled"},
            {"id": "c", "created": 3, "status": "done", "claude_chars": 400, "task": "old", "research_chars": 800}]
    out = json.loads(usage.as_json(jobs))
    by = out["summary"]["by_backend"]
    assert by["blablador"] == {"tasks": 1, "counted": 1, "claude_used": 100, "saved_low": 900, "saved_high": 900,
                               "fallbacks": 0, "blablador_tokens": 900}
    assert by["local"]["tasks"] == 2 and by["local"]["fallbacks"] == 1      # tasks from before count as local
    assert [r["backend"] for r in out["recent"]] == ["local", "local", "blablador"]


def test_silent_model_is_swapped_before_hermes_sees_anything(runner, guard):
    guard.first_token_s = 1
    job = wait_for(runner.submit("find the price SILENT"))
    assert job.status == "done", job.error
    assert "Price: 42 EUR" in job.result
    assert FakeBlablador.models_seen == ["alias-code", "alias-mistral-large"]
    assert job.model_switches == ["alias-code -> alias-mistral-large: no first token in 1s"]
    assert job.model == "alias-code -> alias-mistral-large"
    assert "alias-code" in guard.demoted()
    # the next task skips the demoted model straight away
    FakeBlablador.models_seen = []
    assert wait_for(runner.submit("find the price")).status == "done"
    assert FakeBlablador.models_seen == ["alias-mistral-large"]


def test_server_error_moves_to_the_next_model(runner, guard):
    job = wait_for(runner.submit("find the price FAIL5"))
    assert job.status == "done", job.error
    assert FakeBlablador.models_seen == ["alias-code", "alias-mistral-large"]
    assert job.model_switches == ["alias-code -> alias-mistral-large: HTTP 502"]


def test_stalled_stream_is_cut_and_the_retry_goes_elsewhere(guard):
    guard.stall_s = 1
    guard.open_job("5ca1ed0000")
    try:
        url = f"http://127.0.0.1:{guard.port}/job/5ca1ed0000/v1/chat/completions"
        body = {"model": "alias-code", "stream": True, "messages": [{"role": "user", "content": "STALL"}]}
        req = urllib.request.Request(url, method="POST", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with pytest.raises(Exception):   # the cut stream ends without its last chunk
            with urllib.request.urlopen(req, timeout=10) as r:
                r.read()
        stats = guard.stats("5ca1ed0000")
        assert "alias-code" in guard.demoted() and "stalled" in stats.switches[-1]
        body["messages"][0]["content"] = "retry"   # Hermes's retry of the same call
        status, text = call(url, "POST", body)
        assert status == 200 and "Gaps: none" in text and stats.model == "alias-mistral-large"
    finally:
        guard.close_job("5ca1ed0000")


def test_live_status_while_waiting(guard):
    guard.first_token_s = 2
    guard.open_job("11fe000000")
    try:
        url = f"http://127.0.0.1:{guard.port}/job/11fe000000/v1/chat/completions"
        body = {"model": "alias-code", "stream": True, "messages": [{"role": "user", "content": "SILENT"}]}
        t = threading.Thread(target=call, args=(url, "POST", body))
        t.start()
        time.sleep(1)
        live = guard.stats("11fe000000").live()
        assert live["state"] == "waiting for the first token" and live["model"] == "alias-code"
        t.join()
        live = guard.stats("11fe000000").live()
        assert live["model"] == "alias-mistral-large" and live["switches"] and live["state"].startswith("idle")
    finally:
        guard.close_job("11fe000000")


def test_no_token_cap_by_default(guard):
    assert guard.job_token_cap == 0
