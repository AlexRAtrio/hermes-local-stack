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

    def command(self, resume):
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
