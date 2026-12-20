"""Offline tests: no Docker, Ollama or model needed.  python -m pytest -q tests"""
import json
import sys
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import backend  # noqa: E402
import console  # noqa: E402

CONFIG = """\
# comment
model:
  # Default model to use
  # Both "default" and "model" work as the key name here.
  default: "qwen3.6-agent"

  # Inference provider selection:
  provider: custom
other:
  default: nope
"""


def test_config_model():
    assert backend.config_model(CONFIG) == "qwen3.6-agent"
    assert backend.config_model("model:\n  default: devstral-small-2-hermes  # set by console\n") == "devstral-small-2-hermes"
    assert backend.config_model("other: 1\n") == ""


def test_variant_name_and_same_model():
    assert backend.variant_name("devstral-small-2:latest") == "devstral-small-2-hermes"
    assert backend.variant_name("qwen3.6:35b-a3b") == "qwen3.6-35b-a3b-hermes"
    assert backend.variant_name("hf.co/gabriellarson/Hermes-4-14B-GGUF:Q4_K_M") == "hermes-4-14b-gguf-q4_k_m-hermes"
    assert backend.same_model("qwen3.6-agent", "qwen3.6-agent:latest")
    assert not backend.same_model("qwen3.6-agent", "qwen3.6:35b-a3b")


def test_set_env_value_keeps_other_lines(tmp_path, monkeypatch):
    monkeypatch.setattr(backend, "DELEGATE_DIR", tmp_path)
    (tmp_path / ".env").write_text("DELEGATE_TOKEN=secret\n# note\nDELEGATE_MODEL=old\n", encoding="utf-8")
    backend.set_env_value("DELEGATE_MODEL", "new")
    assert (tmp_path / ".env").read_text(encoding="utf-8") == "DELEGATE_TOKEN=secret\n# note\nDELEGATE_MODEL=new\n"
    backend.set_env_value("OTHER", "x")
    assert backend.read_env() == {"DELEGATE_TOKEN": "secret", "DELEGATE_MODEL": "new", "OTHER": "x"}


def test_chat_store_rejects_bad_ids(tmp_path):
    store = backend.ChatStore(tmp_path)
    for bad in ("../x", "ABCDEFGHIJ", "", "1234"):
        try:
            store.get(bad)
            raise AssertionError(bad)
        except backend.Error:
            pass


FAKE_HERMES = r"""
import json, sys
msg = sys.stdin.read()
print("PID 4242", flush=True)
print("Session: local-abc")
for ev in [{"type": "tool_use", "name": "terminal", "input": {"command": "python3 -c 'print(1+1)'"}},
           {"type": "tool_result", "output": "2"},
           {"type": "reasoning", "text": "The user "}, {"type": "reasoning", "text": "wants an echo."},
           {"type": "text", "text": "You said: "}, {"type": "text", "text": msg}]:
    print(json.dumps(ev), flush=True)
resumed = sys.argv[1] if len(sys.argv) > 1 else ""
print(json.dumps({"type": "result", "session_id": "local-abc", "exit_code": 0, "text": "You said: " + msg,
                  "tokens": {"input": 10, "output": 3, "total": 13}, "resumed": resumed}))
"""


class FakeRunner(backend.ChatRunner):
    def __init__(self, store, script):
        super().__init__(store)
        self.script, self.resumes = script, []

    def command(self, resume, image=""):
        self.resumes.append(resume)
        return [sys.executable, str(self.script)] + ([resume] if resume else [])


def test_chat_turns_stream_and_resume(tmp_path):
    script = tmp_path / "fake.py"
    script.write_text(FAKE_HERMES, encoding="utf-8")
    store = backend.ChatStore(tmp_path / "chats")
    runner = FakeRunner(store, script)
    events = list(runner.turn(None, "hello"))
    assert [e["type"] for e in events] == ["chat", "tool", "tool_result", "reasoning", "reasoning", "text", "text", "done"]
    assert events[-1]["text"] == "You said: hello" and not events[-1]["error"]
    chat_id = events[0]["id"]
    chat = store.get(chat_id)
    assert chat["hermes_session"] == "local-abc"
    parts = chat["messages"][1]["parts"]
    assert [p["kind"] for p in parts] == ["tool", "reasoning", "text"]   # in order, deltas merged
    assert parts[0]["output"] == "2" and parts[0]["done"]
    assert parts[1]["text"] == "The user wants an echo." and parts[2]["text"] == "You said: hello"
    list(runner.turn(chat_id, "again"))
    assert runner.resumes == ["", "local-abc"]
    assert len(store.get(chat_id)["messages"]) == 4


def test_command_forwards_reasoning():
    cmd = backend.ChatRunner(None).command("local-abc")
    assert "--source tui" in cmd[cmd.index("-c") + 1] and cmd[-2] == backend.REASONING_PATCH and cmd[-1] == "local-abc"
    compile(backend.REASONING_PATCH, "patch", "exec")


def test_http_guards():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), console.Handler)
    port = httpd.server_address[1]
    console.ALLOWED_HOSTS.update({f"127.0.0.1:{port}"})
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"

    def call(path, headers=None, body=None):
        req = urllib.request.Request(base + path, headers=headers or {},
                                     data=json.dumps(body).encode() if body is not None else None)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    try:
        code, page = call("/")
        assert code == 200 and console.KEY.encode() in page
        assert call("/api/chats")[0] == 403                                    # no key
        assert call("/api/chats", {"X-Console-Key": "wrong"})[0] == 403
        assert call("/", {"Host": f"evil.example:{port}"})[0] == 421           # DNS rebinding
        assert call("/api/chats/delete", {"X-Console-Key": console.KEY, "Origin": "https://evil.example"}, {})[0] == 403
        assert call("/static/../console.py")[0] == 404
        assert call("/api/chats", {"X-Console-Key": console.KEY})[0] == 200

        # Through Tailscale Serve: only the owner's login, never a Funnel (public) request
        console.REMOTE_HOSTS, console.OWNER = {"laptop.tail1.ts.net:8443"}, "me@example.com"
        remote = {"Host": "laptop.tail1.ts.net:8443", "X-Console-Key": console.KEY}
        assert call("/api/chats", {**remote, "Tailscale-User-Login": "me@example.com"})[0] == 200
        assert call("/api/chats", remote)[0] == 403
        assert call("/api/chats", {**remote, "Tailscale-User-Login": "someone@else.com"})[0] == 403
        assert call("/api/chats", {**remote, "Tailscale-User-Login": "me@example.com", "Tailscale-Funnel-Request": "?1"})[0] == 403
        assert call("/api/terminal", {**remote, "Tailscale-User-Login": "me@example.com",
                                      "Origin": "https://laptop.tail1.ts.net:8443"}, {})[0] == 400   # laptop only
    finally:
        httpd.shutdown()


def test_claude_code_usage_dedupes_and_filters(tmp_path, monkeypatch):
    proj = tmp_path / "projects" / "p"
    proj.mkdir(parents=True)
    def line(mid, ts, **u):
        return json.dumps({"timestamp": ts, "requestId": "r" + mid, "message": {"id": mid, "usage": u}})
    a = line("m1", "2026-01-01T10:00:00Z", input_tokens=10, cache_creation_input_tokens=100,
             cache_read_input_tokens=1000, output_tokens=5)
    b = line("m2", "2026-06-01T10:00:00.000Z", input_tokens=1, cache_read_input_tokens=50, output_tokens=2)
    (proj / "s1.jsonl").write_text(a + "\nnot json\n" + b + "\n", encoding="utf-8")
    (proj / "s2.jsonl").write_text(a + "\n", encoding="utf-8")        # a resumed session repeats m1
    monkeypatch.setattr(backend, "CLAUDE_PROJECTS", tmp_path / "projects")
    everything = backend.claude_code_usage()
    assert everything["messages"] == 2 and everything["weighted"] == 10 + 100 + 5 + 100 + 1 + 2 + 5
    from datetime import datetime, timezone
    recent = backend.claude_code_usage(datetime(2026, 3, 1, tzinfo=timezone.utc).timestamp())
    assert recent["messages"] == 1 and recent["weighted"] == 1 + 2 + 5


EXPORT = [{"uuid": "c1", "chat_messages": [
    {"sender": "human", "created_at": "2026-11-30T10:00:00Z", "text": "h" * 400,
     "content": [{"type": "text", "text": "h" * 400}], "attachments": [{"extracted_content": "f" * 4000}]},
    {"sender": "assistant", "created_at": "2026-11-30T10:00:05Z", "content": [
        {"type": "thinking", "thinking": "t" * 400},
        {"type": "tool_use", "name": "web_search", "input": {"query": "x"}},
        {"type": "tool_result", "content": [{"type": "text", "text": "r" * 8000}]},
        {"type": "text", "text": "a" * 800}]},
    {"sender": "human", "created_at": "2026-12-01T09:00:00Z", "text": "h" * 400},  # no content: falls back to text
    {"sender": "assistant", "created_at": "2026-12-01T09:00:03Z", "content": [{"type": "text", "text": "a" * 400}]}]}]


def test_claude_ai_export_estimate(tmp_path, monkeypatch):
    import zipfile
    S = backend.CLAUDE_AI_SYSTEM
    days = backend.claude_ai_conversation(EXPORT[0]["chat_messages"])
    tool_input = backend._ai_tok(json.dumps({"query": "x"}))
    # 30 Nov: call 1 reads system + 1100 (message + file) new; call 2 (after the tool result) reads
    # 100 thinking + tool call + 2000 result new and re-reads system + 1100.
    assert days["2026-11-30"] == [S + 1100 + 100 + tool_input + 2000, S + 1100, 100 + tool_input + 200, 2]
    seen = S + 1100 + 100 + tool_input + 2000      # the 200-token answer is first read at the next call
    assert days["2026-12-01"] == [200 + 100, seen, 100, 1]

    monkeypatch.setattr(backend, "CLAUDE_AI_FILE", tmp_path / "data" / "claude_ai_usage.json")
    export = tmp_path / "data-2026-12-03.zip"
    with zipfile.ZipFile(export, "w") as z:
        z.writestr("conversations.json", json.dumps(EXPORT))
        z.writestr("users.json", "[]")
    r = backend.import_claude_ai(export)
    assert r["conversations"] == 1 and r["first"] == "2026-11-30" and r["last"] == "2026-12-01"
    assert "conversations" not in backend.CLAUDE_AI_FILE.read_text(encoding="utf-8").split('"days"')[1]
    assert "hhhh" not in backend.CLAUDE_AI_FILE.read_text(encoding="utf-8")      # no message text kept
    from datetime import datetime
    dec = backend.claude_ai_usage(datetime(2026, 12, 1).timestamp())
    assert dec["calls"] == 1 and dec["weighted"] == round(300 + 100 + seen * 0.1)
    bad = tmp_path / "x.zip"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("other.json", "[]")
    try:
        backend.import_claude_ai(bad)
        raise AssertionError("should refuse")
    except backend.Error as e:
        assert "conversations.json" in str(e)


def test_image_attachments(tmp_path):
    import base64
    png = base64.b64encode(b"\x89PNG fake").decode()
    img = console.parse_image({"type": "image/png", "data": png, "thumb": "javascript:alert(1)"})
    assert img["data"] == b"\x89PNG fake" and img["thumb"] == ""          # unsafe thumbnail dropped
    assert console.parse_image(None) is None
    for bad in ({"type": "image/svg+xml", "data": png}, {"type": "image/png", "data": "!!not base64"}):
        try:
            console.parse_image(bad)
            raise AssertionError(bad)
        except ValueError:
            pass

    class NoVision(backend.ChatRunner):
        def vision_model(self):
            raise backend.Error("qwen3.5-9b-agent can't see images")
    runner = NoVision(backend.ChatStore(tmp_path / "chats"))
    try:
        next(runner.turn(None, "what's this?", img))
        raise AssertionError("should refuse")
    except backend.Error as e:
        assert "can't see images" in str(e)
    assert runner.store.list() == []                                       # nothing saved

    cmd = backend.ChatRunner(None).command("", "/opt/data/workspace/.console-images/x.jpg")
    assert "HERMES_CONSOLE_IMAGE=/opt/data/workspace/.console-images/x.jpg" in cmd and "--image" not in cmd[cmd.index("-c") + 1]
    compile(backend.REASONING_PATCH, "patch", "exec")


def test_webapp_proxy(monkeypatch):
    """/hermes/ is proxied to the Webapp behind the console's own Host/Tailscale guards, framable only by itself."""
    import webapp_proxy
    assert webapp_proxy.is_webapp_path("/hermes") and webapp_proxy.is_webapp_path("/hermes/api/ws")
    assert not webapp_proxy.is_webapp_path("/hermesx") and not webapp_proxy.is_webapp_path("/api/hermes")
    assert webapp_proxy.upstream_path("/hermes") == "/" and webapp_proxy.upstream_path("/hermes/a?b=1") == "/a?b=1"
    assert webapp_proxy.frame_policy("default-src 'none'; frame-ancestors 'none'") == "default-src 'none'; frame-ancestors 'self'"
    assert webapp_proxy.frame_policy("") == "frame-ancestors 'self'"
    assert webapp_proxy.first_cookies("a=new; b=1; a=stale") == "a=new; b=1"   # stale Path=/ duplicates lose

    # A fake Webapp upstream that echoes what it was sent.
    from http.server import BaseHTTPRequestHandler

    class Upstream(BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps({"path": self.path, "host": self.headers["Host"],
                               "prefix": self.headers["X-Forwarded-Prefix"],
                               "login": self.headers.get("Tailscale-User-Login")}).encode()
            self.send_response(200)
            self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    up = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    threading.Thread(target=up.serve_forever, daemon=True).start()
    monkeypatch.setattr(webapp_proxy, "UPSTREAM_PORT", up.server_address[1])
    monkeypatch.setattr(webapp_proxy, "UPSTREAM", f"127.0.0.1:{up.server_address[1]}")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), console.Handler)
    port = httpd.server_address[1]
    console.ALLOWED_HOSTS.update({f"127.0.0.1:{port}"})
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        def get(path, headers=None):
            req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=headers or {})
            try:
                with urllib.request.urlopen(req, timeout=5) as r:
                    return r.status, dict(r.headers), r.read()
            except urllib.error.HTTPError as e:
                return e.code, dict(e.headers), e.read()

        code, headers, body = get("/hermes/api/status?x=1")
        sent = json.loads(body)
        assert code == 200 and sent["path"] == "/api/status?x=1" and sent["prefix"] == "/hermes"
        assert sent["host"] == webapp_proxy.UPSTREAM
        assert headers["Content-Security-Policy"].endswith("frame-ancestors 'self'") and "X-Frame-Options" not in headers
        assert get("/hermes/", {"Host": f"evil.example:{port}"})[0] == 421          # same Host guard as the rest
        console.REMOTE_HOSTS, console.OWNER = {"laptop.tail1.ts.net:8443"}, "me@example.com"
        remote = {"Host": "laptop.tail1.ts.net:8443"}
        assert get("/hermes/", remote)[0] == 403                                     # not the owner's login
        code, _, body = get("/hermes/", {**remote, "Tailscale-User-Login": "me@example.com"})
        assert code == 200 and json.loads(body)["login"] is None                     # identity not passed on
    finally:
        httpd.shutdown()
        up.shutdown()


def test_server_queues_a_burst_of_connections():
    """150 connections wait while the server is busy (the Webapp's first load on a phone)."""
    import socket
    httpd = console.Server(("127.0.0.1", 0), console.Handler)      # never accepts: all of them have to queue
    socks = []
    try:
        for _ in range(150):
            socks.append(socket.create_connection(httpd.server_address, timeout=2))
    finally:
        for s in socks:
            s.close()
        httpd.server_close()


def test_stop_everything_runs_every_step_in_order(monkeypatch):
    calls = []

    def tool(name, args, timeout=15):
        calls.append((name, args))
        if name == "list_tasks":
            return [{"task_id": "r1", "status": "running"}, {"task_id": "d1", "status": "done"},
                    {"task_id": "q1", "status": "queued"}]
        return [{}]

    class Runner:
        def stop(self):
            calls.append(("chat_stop",))
            return True

    pids = [["11", "12", "13"], []]
    monkeypatch.setattr(backend, "delegate_tool", tool)
    monkeypatch.setattr(backend, "status_container_running", lambda: True)
    monkeypatch.setattr(backend, "_hermes_pids", lambda: pids.pop(0))
    class Done:
        returncode, stdout, stderr = 0, "", ""

    def fake_run(args, timeout=30, input=None):
        calls.append(("run", " ".join(args)))
        return Done()
    monkeypatch.setattr(backend, "run", fake_run)
    monkeypatch.setattr(backend.time, "sleep", lambda s: None)
    monkeypatch.setattr(backend, "_write_warm", lambda on: calls.append(("warm", on)))

    def fake_ollama(path, body=None, timeout=10, base=backend.OLLAMA):
        calls.append(("ollama", path, (body or {}).get("model")))
        return {"models": [{"name": "qwen3.5-9b-agent:latest"}]} if path == "/api/ps" else {}
    monkeypatch.setattr(backend, "ollama", fake_ollama)

    steps = backend.stop_everything(Runner())
    # queued tasks are cancelled before running ones, finished ones are left alone
    assert [c[1]["task_id"] for c in calls if c[0] == "cancel_task"] == ["q1", "r1"]
    runs = [c[1] for c in calls if c[0] == "run"]
    assert runs[0].endswith("pkill -KILL -u hermes") and runs[1].endswith("gateway ensure")
    assert ("ollama", "/api/generate", "qwen3.5-9b-agent:latest") in calls and ("warm", False) in calls
    assert steps[0].startswith("Cancelled 2") and "Stopped the console chat" in steps[1]
    assert steps[2].startswith("Killed 3") and "gateway" in steps[3] and "Unloaded qwen3.5-9b-agent" in steps[4]
    assert not any(s.startswith("FAILED") for s in steps)


def test_stop_everything_keeps_going_after_a_failure(monkeypatch):
    def broken(*a, **k):
        raise backend.Error("the delegate isn't answering")
    monkeypatch.setattr(backend, "delegate_tool", broken)
    monkeypatch.setattr(backend, "status_container_running", lambda: False)
    monkeypatch.setattr(backend, "_write_warm", lambda on: None)
    monkeypatch.setattr(backend, "ollama", lambda path, body=None, timeout=10, base=None: {"models": []})
    steps = backend.stop_everything()
    assert steps[0] == "FAILED: the delegate isn't answering"
    assert "isn't running" in steps[1] and steps[2].startswith("No model was loaded")


def test_backend_toggle(monkeypatch):
    calls = []
    state = {"backend": "local", "keys": {}, "models": {"local": "qwen", "blablador": "alias-code", "anthropic": "sonnet"}}

    def fake_dexec(*cmd, user=None, timeout=30, input=None):
        assert user == "root" and cmd[1] == "/app/backends.py"
        if cmd[2] == "set":
            state["backend"] = cmd[3]
        return "a warning line\n" + json.dumps(state)
    monkeypatch.setattr(backend, "dexec", fake_dexec)
    monkeypatch.setattr(backend, "_write_warm", lambda on: calls.append(("warm", on)))
    monkeypatch.setattr(backend, "unload_model", lambda: calls.append("unload"))
    monkeypatch.setattr(backend, "ollama", lambda path, *a, **k: {"models": [{"name": "qwen"}]})
    out = console.api_post("/api/backend", {"name": "anthropic"})
    assert out["backend"] == "anthropic" and "sonnet" in out["message"] and calls == [("warm", False), "unload"]
    assert console.api_get("/api/backend", {})["backend"] == "anthropic"
    assert backend.ChatRunner(None).vision_model() == "sonnet"
    calls.clear()
    assert "on demand" in backend.set_backend("local")["message"] and calls == []
    backend.set_backend("blablador")
    for bad in (lambda: backend.set_backend("auto"), lambda: backend.ChatRunner(None).vision_model()):
        try:
            bad()
            raise AssertionError("should refuse")
        except backend.Error:
            pass
