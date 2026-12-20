"""Anthropic backend and backend switch tests with a fake Anthropic API and a fake Hermes: no key, no network."""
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

import backends  # noqa: E402
from anthropic_guard import AnthropicGuard, cost_usd  # noqa: E402
from jobs import JobRunner  # noqa: E402

KEY = "sk-ant-TESTKEY-0123456789abcdef"
MODEL = "claude-sonnet-5-5"
USAGE = {"input_tokens": 1000, "cache_creation_input_tokens": 2000, "cache_read_input_tokens": 10000}
COST = (1000 * 2 + 2000 * 2.5 + 10000 * 0.1 + 500 * 10) / 1e6      # with 500 output tokens: $0.013

FAKE_HERMES = r'''
import json, sys, urllib.request, urllib.error
prompt = open(sys.argv[1], encoding="utf-8").read()
args = sys.argv[2:]
base, model = args[args.index("--base-url") + 1], args[args.index("--model") + 1]
req = urllib.request.Request(base + "/v1/messages", method="POST",
    data=json.dumps({"model": model, "stream": True, "max_tokens": 64000,
                     "messages": [{"role": "user", "content": prompt}]}).encode(),
    headers={"Content-Type": "application/json", "x-api-key": "dummy", "anthropic-version": "2023-06-01"})
try:
    with urllib.request.urlopen(req, timeout=30) as r:
        r.read()
    print(json.dumps({"type": "result", "session_id": "a", "exit_code": 0, "text": "from Claude https://example.org"}))
except urllib.error.HTTPError as e:
    print(json.dumps({"type": "result", "exit_code": 1, "text": "API error: " + e.read().decode()}))
    sys.exit(1)
'''


class FakeAnthropic(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    seen: list = []

    def log_message(self, *a):
        pass

    def _json(self, code, obj):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._json(200 if self.headers.get("x-api-key") == KEY else 401, {"data": []})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeAnthropic.seen.append((self.path, dict(self.headers), body))
        prompt = json.dumps(body["messages"])
        if "BADKEY" in prompt:
            return self._json(401, {"error": {"message": "bad key " + self.headers.get("x-api-key", "")}})
        if "NOCREDIT" in prompt:
            return self._json(400, {"error": {"message": "Your credit balance is too low to access the Anthropic API."}})
        if self.path.endswith("count_tokens"):
            return self._json(200, {"input_tokens": 5})
        if not body.get("stream"):
            return self._json(200, {"content": [], "usage": {**USAGE, "output_tokens": 500}})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()

        def send(ev):
            chunk = f"event: {ev['type']}\ndata: {json.dumps(ev)}\n\n".encode()
            for part in (chunk[:20], chunk[20:]):     # events arrive split anywhere
                self.wfile.write(b"%x\r\n%s\r\n" % (len(part), part))
                self.wfile.flush()
        send({"type": "message_start", "message": {"usage": {**USAGE, "output_tokens": 1}}})
        send({"type": "content_block_delta", "delta": {"type": "text_delta", "text": "x" * 3000}})
        if "CUT" in prompt:
            self.close_connection = True
            return
        send({"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 500}})
        send({"type": "message_stop"})
        self.wfile.write(b"0\r\n\r\n")


@pytest.fixture
def guard(tmp_path):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeAnthropic)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    FakeAnthropic.seen = []
    (tmp_path / "anthropic_key").write_text(KEY + "\r\n", encoding="utf-8")
    g = AnthropicGuard(tmp_path / "anthropic_key", tmp_path / "spend.json", port=0, chat_allowed=lambda: g.chat_on,
                       upstream=f"http://127.0.0.1:{srv.server_address[1]}")
    g.chat_on = True
    g.serve()
    yield g
    g.shutdown()
    srv.shutdown()
    srv.server_close()


@pytest.fixture
def runner(tmp_path, guard):
    fake = tmp_path / "fake.py"
    fake.write_text(FAKE_HERMES, encoding="utf-8")
    return JobRunner(tmp_path, "unused", "unused", guards={"anthropic": guard}, selected=lambda: "anthropic",
                     remote_models={"anthropic": MODEL},
                     command=lambda prompt, extra, backend: [sys.executable, str(fake), str(prompt), *extra])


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


def call(guard, where="chat", text="hi", path="/v1/messages", **body):
    body = {"model": MODEL, "max_tokens": 1000, "messages": [{"role": "user", "content": text}], **body}
    req = urllib.request.Request(f"http://127.0.0.1:{guard.port}/{where}/anthropic{path}", method="POST",
                                 data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer dummy",
                                          "anthropic-beta": "some-beta"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def test_cost():
    assert cost_usd(MODEL, {**USAGE, "output_tokens": 500}) == pytest.approx(COST)
    hour = {"cache_creation_input_tokens": 1_000_000, "cache_creation": {"ephemeral_1h_input_tokens": 1_000_000}}
    assert cost_usd(MODEL, hour) == pytest.approx(4)


def test_task_runs_and_is_charged(runner, guard):
    job = wait_for(runner.submit("find the price"))
    assert (job.status, job.backend, job.model) == ("done", "anthropic", MODEL), job.error
    assert job.backend_tokens == {"input": 13000, "cached": 10000, "output": 500, "total": 13500, "requests": 1,
                                  "usd": round(COST, 4)}
    assert guard.month() == pytest.approx(COST)
    path, headers, _ = FakeAnthropic.seen[-1]
    assert path == "/v1/messages" and headers["x-api-key"] == KEY and "Authorization" not in headers
    assert guard.stats(job.id) is None and call(guard, f"job/{job.id}")[0] == 403    # closed with the task


def test_task_limit(guard):
    guard.job_usd = 0.02
    guard.open_job("abcdef1234")
    assert call(guard, "job/abcdef1234", max_tokens=64000)[0] == 200
    assert FakeAnthropic.seen[-1][2]["max_tokens"] == 2000             # $0.02 buys no more output than that
    status, text = call(guard, "job/abcdef1234", stream=True)
    assert status == 400 and "limit of $0.02" in text                  # $0.007 left is under 1,024 output tokens
    assert len(FakeAnthropic.seen) == 1
    assert guard.close_job("abcdef1234").last_error == "job_limit"


def test_chat_turns_have_their_own_limit(guard):
    guard.job_usd = 0.02
    assert call(guard, text="first")[0] == 200
    tool = [{"role": "user", "content": "first"}, {"role": "assistant", "content": "using a tool"},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t", "content": "x"}]}]
    assert call(guard, messages=tool)[0] == 400                        # same turn: the limit counts on
    turn2 = [*tool, {"role": "assistant", "content": "done"}, {"role": "user", "content": "and now?"}]
    assert call(guard, messages=turn2)[0] == 200                       # the user's next message starts afresh


def test_month_limit_survives_a_restart(guard, tmp_path):
    guard.month_usd = 0.02
    assert call(guard, text="one")[0] == 200
    status, text = call(guard, text="two")
    assert status == 400 and "this month" in text
    again = AnthropicGuard(guard.key_file, guard.spend_file)
    assert again.month() == pytest.approx(COST)
    saved = json.loads(guard.spend_file.read_text(encoding="utf-8"))
    assert saved["last_error"]["kind"] == "month_limit"
    guard.spend_file.write_text("{damaged", encoding="utf-8")          # never reads as "nothing spent"
    assert call(guard, text="three")[0] == 403 and len(FakeAnthropic.seen) == 1


def test_cut_stream_is_still_charged(guard):
    with pytest.raises(Exception):
        call(guard, text="CUT", stream=True)
    for _ in range(50):
        if guard.month():
            break
        time.sleep(0.05)
    assert guard.month() == pytest.approx((2000 + 5000 + 1000 + 1000 * 10) / 1e6)     # 3000 characters = 1000 tokens


def test_refusals(guard):
    assert call(guard, model="claude-fable-5-2")[0] == 403
    assert call(guard, path="/v1/messages/batches")[0] == 403
    assert call(guard, "job/abcdef1234")[0] == 403
    assert call(guard, path="/v1/messages/count_tokens")[0] == 200 and guard.month() == 0
    guard.chat_on = False
    status, text = call(guard)
    assert status == 403 and "isn't selected" in text
    assert len(FakeAnthropic.seen) == 1


def test_errors_never_leak_the_key(runner, guard, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    job = wait_for(runner.submit("BADKEY"))
    assert job.status == "failed" and "invalid_key" in job.error and "no automatic fallback" in job.error
    broke = wait_for(runner.submit("NOCREDIT"))
    assert "no_credit" in broke.error
    assert json.loads(guard.spend_file.read_text(encoding="utf-8"))["last_error"]["kind"] == "no_credit"
    assert call(guard)[0] == 200                                       # works again: the warning goes away
    assert "last_error" not in json.loads(guard.spend_file.read_text(encoding="utf-8"))
    files = saved_files(tmp_path / "jobs", broke)
    assert KEY not in files + caplog.text + json.dumps(job.__dict__)


def test_health(guard):
    assert guard.health() == "ok"
    guard.key_file.write_text("wrong", encoding="utf-8")
    guard.forget_health()
    assert guard.health() == "invalid_key"
    guard.key_file.unlink()
    guard.forget_health()
    assert guard.health() == "missing_key"


# ---------------------------------------------------------------- the switch

@pytest.fixture
def switch(tmp_path, monkeypatch):
    """backends.py with a config.yaml stand-in, starting on the local model."""
    cfg = {"model": {"default": "qwen-local", "provider": "custom", "base_url": "http://ollama/v1",
                     "ollama_num_ctx": 65536}, "image": "native"}

    def edit(model, image="auto"):
        before = dict(cfg)
        if model is not None:
            cfg.update(model=model, image=image)
        return before
    monkeypatch.setattr(backends, "DATA_DIR", tmp_path)
    monkeypatch.setattr(backends, "edit_config", edit)
    monkeypatch.delenv("DELEGATE_DEFAULT_BACKEND", raising=False)
    for b in ("blablador", "anthropic"):
        (tmp_path / b).write_text("key", encoding="utf-8")
        monkeypatch.setenv(f"{b.upper()}_KEY_FILE", str(tmp_path / b))
    return cfg


def test_switch_there_and_back(switch):
    local = dict(switch)
    assert backends.current() == "local"
    backends.sync("anthropic")
    assert (switch["model"]["default"], switch["model"]["provider"]) == (MODEL, "anthropic-guard")
    assert switch["model"]["base_url"] == "http://127.0.0.1:11437/chat/anthropic" and switch["image"] == "native"
    backends.sync("blablador")
    assert switch["model"]["provider"] == "blablador-guard" and backends.current() == "blablador"
    assert backends.local_model() == "qwen-local"
    backends.sync("local")
    assert switch == local                                             # exactly as it was


def test_local_model_can_change_while_another_backend_is_on(switch):
    backends.sync("anthropic")
    backends.set_local_model("gemma-hermes", "auto")
    assert switch["model"]["default"] == MODEL                         # not touched
    backends.sync("local")
    assert switch["model"]["default"] == "gemma-hermes" and switch["model"]["ollama_num_ctx"] == 65536


def test_switch_needs_a_key_and_a_known_name(switch, tmp_path):
    (tmp_path / "anthropic").unlink()
    with pytest.raises(backends.Error, match="ANTHROPIC_API_KEY"):
        backends.sync("anthropic")
    with pytest.raises(backends.Error):
        backends.sync("auto")
    assert backends.current() == "local" and switch["model"]["default"] == "qwen-local"


def test_first_start_takes_the_old_default(switch, monkeypatch):
    for old, new in (("auto", "blablador"), ("blablador", "blablador"), ("local", "local"), ("x", "local")):
        monkeypatch.setenv("DELEGATE_DEFAULT_BACKEND", old)
        assert backends.current() == new


def test_task_stays_on_the_backend_it_was_queued_on(tmp_path):
    chosen = ["local"]
    r = JobRunner(tmp_path, "hermes", "home", selected=lambda: chosen[0], local_model="qwen-local",
                  command=lambda *a: [sys.executable, "-c", "import time; time.sleep(30)"])
    r._ollama_up = lambda: True
    first, second = r.submit("a"), r.submit("b")
    chosen[0] = "anthropic"
    third = r.submit("c")
    assert (first.backend, second.backend, third.backend) == ("local", "local", "anthropic")
    assert third.status == "failed" and "missing_key" in third.error    # no guard here, and no fallback
    assert r._local_args(second)[r._local_args(second).index("--model") + 1] == "qwen-local"
    r.cancel(second.id)
    r.cancel(first.id)


def test_claude_cannot_choose_the_backend():
    import asyncio
    import server
    tool = next(t for t in asyncio.run(server.mcp.list_tools()) if t.name == "delegate_task")
    schema = getattr(tool, "input_schema", None) or tool.inputSchema
    assert set(schema["properties"]) == {"task", "wait_seconds", "max_chars"}
    assert "can't choose it" in tool.description and "can't choose it" in server.INSTRUCTIONS
