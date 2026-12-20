"""blablador-guard: the only way Hermes's delegated runs reach Blablador, and the only holder of its key.

Runs inside the delegate server process (root, in hermes-box) on 127.0.0.1:11436. Hermes runs as an
unprivileged user and is started with  --provider custom --base-url http://127.0.0.1:11436/job/<id>/v1
and a dummy API key; chats (Webapp, console, terminal) use /chat/v1 instead, which is open only while
hermes-console's toggle is on Blablador. The guard:

  - forwards only POST /v1/chat/completions and GET /v1/models to Blablador (Helmholtz/FZ Juelich),
  - only for jobs the delegate is running right now (the <id> in the path) or chats while Blablador is
    selected, and only for allowlisted models,
  - replaces whatever Authorization Hermes sent with the real key, read from a root-only file,
  - streams responses through unbuffered,
  - waits and retries on 429 (Retry-After), up to about a minute per request,
  - watches every streamed answer: if a model sends no first token within BLABLADOR_FIRST_TOKEN_S, or
    answers 5xx, the same request goes to the next model of BLABLADOR_FALLBACKS (before anything reached
    Hermes, so Hermes never notices); a stream that stalls for BLABLADOR_STALL_S is cut (Hermes retries the
    call), and a model that stalls, times out or streams slower than BLABLADOR_MIN_TPS is skipped by every
    task for BLABLADOR_DEMOTE_S,
  - counts tokens per job (an optional cap, BLABLADOR_JOB_TOKENS, is off by default).

The key never appears in a response, a log line or a job file: error bodies from Blablador are scrubbed
before they are passed on, and nothing logs headers.
"""
from __future__ import annotations

import http.client
import json
import logging
import os
import re
import socket
import ssl
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

log = logging.getLogger("delegate.blablador")

HOP_BY_HOP = {"connection", "keep-alive", "transfer-encoding", "te", "trailer", "upgrade", "authorization",
              "proxy-authorization", "proxy-authenticate", "host", "content-length", "accept-encoding"}
MAX_BODY = 32 * 1024 * 1024
JOB_PATH = re.compile(r"^/(?:job/([0-9a-f]{6,32})|(chat))(/v1/.*)$")
CHAT = "chat"              # the id that stands for everything that isn't a delegated task


def normalise(text: str) -> str:
    """Tidy Blablador answers: narrow/no-break spaces and non-breaking hyphens to plain ones, 【…】 to text
    (a bare citation number like 【3】 becomes [3])."""
    text = text.replace("\u202f", " ").replace("\u00a0", " ").replace("\u2011", "-")
    def bracket(m: re.Match) -> str:
        inner = m.group(1).strip()
        num = re.match(r"^(\d+)(?:[†:].*)?$", inner)
        return f"[{num.group(1)}]" if num else inner
    return re.sub(r"【([^】]*)】", bracket, text)


@dataclass
class JobStats:
    requests: int = 0
    ok: int = 0                    # successful completions (the run produced model output)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    throttled: int = 0             # 429s that were still 429 after waiting
    last_error: str = ""           # unreachable | server_error | invalid_key | missing_key | throttled | token_cap
    errors: list[str] = field(default_factory=list)
    model: str = ""                # the model answering (or last to answer) this job
    switches: list[str] = field(default_factory=list)   # "alias-code -> alias-mistral-large: no first token in 20s"
    streaming: bool = False        # a model is streaming an answer right now
    waiting_since: float = 0.0     # monotonic time a request was sent and no token has come back yet
    last_token: float = 0.0        # monotonic time of the last streamed token
    tok_per_s: float = 0.0         # speed of the last (or current) stream, output tokens per second

    def live(self) -> dict:
        """What the model is doing right now, for get_task_result while the task runs."""
        now = time.monotonic()
        out = {"model": self.model, "calls": self.requests}
        if self.streaming:
            out["state"] = "streaming"
            out["last_token_s_ago"] = round(now - self.last_token, 1)
        elif self.waiting_since:
            out["state"] = "waiting for the first token"
            out["waiting_s"] = round(now - self.waiting_since, 1)
        else:
            out["state"] = "idle (Hermes is running a tool)"
        if self.tok_per_s:
            out["tok_per_s"] = round(self.tok_per_s, 1)
        if self.switches:
            out["switches"] = self.switches[-5:]
        return out

    def tokens(self) -> dict:
        return {"input": self.prompt_tokens, "output": self.completion_tokens,
                "total": self.prompt_tokens + self.completion_tokens, "requests": self.requests}


class BlabladorGuard:
    def __init__(self, key_file: str | Path | None, upstream: str = "https://api.blablador.fz-juelich.de",
                 models: str = "alias-code,alias-fast,alias-large", port: int = 11436,
                 job_token_cap: int = 0, max_throttle_wait_s: float = 60, timeout_s: float = 900,
                 key: str = "", fallbacks: str = "alias-code,alias-mistral-large,alias-huge",
                 first_token_s: float = 20, stall_s: float = 60, min_tps: float = 5, demote_s: float = 600,
                 chat_allowed=lambda: False):
        self.key_file = Path(key_file) if key_file else None
        self._fallback_key = key            # Windows/no-container use: the key from the environment
        u = urlsplit(upstream)
        self.scheme, self.host = u.scheme or "https", u.hostname or ""
        self.port_upstream = u.port or (443 if self.scheme == "https" else 80)
        self.fallbacks = [m.strip() for m in fallbacks.split(",") if m.strip()]
        self.models = {m.strip() for m in models.split(",") if m.strip()} | set(self.fallbacks)
        self.first_token_s, self.stall_s, self.min_tps, self.demote_s = first_token_s, stall_s, min_tps, demote_s
        self._demoted: dict[str, tuple[float, str]] = {}   # model -> (until, why)
        self.port = port
        self.chat_allowed = chat_allowed
        self._chat = JobStats()
        self.job_token_cap = job_token_cap
        self.max_throttle_wait_s = max_throttle_wait_s
        self.timeout_s = timeout_s
        self._jobs: dict[str, JobStats] = {}
        self._lock = threading.Lock()
        self._health: tuple[float, str] = (0.0, "")
        self._server: ThreadingHTTPServer | None = None

    # ------------------------------------------------------------ key and health

    def key(self) -> str:
        if self.key_file:
            try:
                k = self.key_file.read_text(encoding="utf-8-sig").strip()
                if k:
                    return k
            except OSError:
                pass
        return self._fallback_key

    def scrub(self, text: str) -> str:
        k = self.key()
        return text.replace(k, "[redacted]") if k and len(k) >= 8 else text

    def health(self, max_age_s: float = 60) -> str:
        """ok | missing_key | invalid_key | unreachable (cached max_age_s; never contains the key)."""
        when, status = self._health
        if status and time.monotonic() - when < max_age_s:
            return status
        if not self.key():
            status = "missing_key"
        else:
            try:
                code, _, body = self._request("GET", "/v1/models", None, {}, timeout=10)
                body.read()
                body.close()
                status = "ok" if code < 400 else "invalid_key" if code in (401, 403) else "unreachable"
            except (OSError, http.client.HTTPException):
                status = "unreachable"
        self._health = (time.monotonic(), status)
        return status

    def forget_health(self) -> None:
        self._health = (0.0, "")

    # ------------------------------------------------------------ jobs

    def open_job(self, job_id: str) -> None:
        with self._lock:
            self._jobs[job_id] = JobStats()

    def close_job(self, job_id: str) -> JobStats:
        with self._lock:
            return self._jobs.pop(job_id, None) or JobStats()

    def stats(self, job_id: str) -> JobStats | None:
        return self._chat if job_id == CHAT else self._jobs.get(job_id)

    # ------------------------------------------------------------ model choice

    def demote(self, model: str, why: str) -> None:
        """Skip this model for demote_s seconds, for every task, when another model is available."""
        with self._lock:
            self._demoted[model] = (time.monotonic() + self.demote_s, why)
        log.warning("Blablador %s demoted for %ss: %s", model, self.demote_s, why)

    def demoted(self) -> dict[str, str]:
        now = time.monotonic()
        with self._lock:
            return {m: why for m, (until, why) in self._demoted.items() if until > now}

    def order(self, requested: str) -> list[str]:
        """Models to try for a request, best first: the requested one and then the other fallbacks in their
        order (a model outside the fallback list is tried alone), models demoted lately last."""
        if requested not in self.fallbacks:
            return [requested]
        chain = [requested] + [m for m in self.fallbacks if m != requested]
        slow = self.demoted()
        return [m for m in chain if m not in slow] + [m for m in chain if m in slow]

    def base_url(self, job_id: str) -> str:
        return f"http://127.0.0.1:{self.port}/job/{job_id}/v1"

    # ------------------------------------------------------------ upstream

    def _request(self, method: str, path: str, body: bytes | None, headers: dict, timeout: float):
        cls = http.client.HTTPSConnection if self.scheme == "https" else http.client.HTTPConnection
        kw = {"context": ssl.create_default_context()} if self.scheme == "https" else {}
        conn = cls(self.host, self.port_upstream, timeout=timeout, **kw)
        h = dict(headers)
        h["Authorization"] = f"Bearer {self.key()}"
        h["Host"] = self.host
        conn.request(method, path, body=body, headers=h)
        resp = conn.getresponse()
        return resp.status, resp.getheaders(), _Body(conn, resp)

    def check(self, method: str, path: str, body: bytes | None) -> tuple[str | None, str, str]:
        """(refusal or None, job_id, upstream path)."""
        m = JOB_PATH.match(urlsplit(path).path)
        if not m:
            return "only /job/<id>/v1/... and /chat/v1/... paths", "", ""
        job_id, sub = m.group(1) or CHAT, m.group(3).rstrip("/")
        if job_id == CHAT:
            if not self.chat_allowed():
                return "the Blablador backend isn't selected in hermes-console", job_id, ""
        elif job_id not in self._jobs:
            return "no delegated Blablador task is running with that id", job_id, ""
        if (method, sub) not in (("POST", "/v1/chat/completions"), ("GET", "/v1/models")):
            return f"{method} {sub} is not allowed", job_id, ""
        if method == "POST":
            try:
                model = json.loads(body or b"{}").get("model", "")
            except (ValueError, AttributeError):
                return "body is not JSON", job_id, ""
            if model not in self.models:
                return f"model {str(model)[:60]!r} is not allowed (allowed: {', '.join(sorted(self.models))})", job_id, ""
        return None, job_id, sub

    # ------------------------------------------------------------ server

    def serve(self) -> ThreadingHTTPServer:
        server = ThreadingHTTPServer(("127.0.0.1", self.port), make_handler(self))
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, name="blablador-guard", daemon=True).start()
        self._server = server
        log.info("blablador-guard on 127.0.0.1:%s -> %s://%s (models: %s)", self.port, self.scheme, self.host,
                 ", ".join(sorted(self.models)))
        return server

    def shutdown(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()


class _Body:
    def __init__(self, conn, resp):
        self.conn, self.resp = conn, resp

    def read1(self, n):
        return self.resp.read1(n)

    def timeout(self, seconds: float) -> None:
        if self.conn.sock is not None:
            self.conn.sock.settimeout(max(0.1, seconds))

    def read(self):
        return self.resp.read()

    def close(self):
        self.conn.close()


def _retry_after(headers: list[tuple[str, str]], default: float = 5) -> float:
    for k, v in headers:
        if k.lower() == "retry-after":
            try:
                return max(0.0, float(v))
            except ValueError:
                return default
    return default


def make_handler(guard: BlabladorGuard):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            pass

        def _reply(self, code: int, msg: str):
            body = json.dumps({"error": {"message": msg, "type": "blablador_guard"}}).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _proxy(self):
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY:
                return self._reply(413, "request too large")
            body = self.rfile.read(length) if length else None
            refusal, job_id, path = guard.check(self.command, self.path, body)
            if refusal:
                log.warning("refused %s %s: %s", self.command, urlsplit(self.path).path[:80], refusal)
                return self._reply(403, refusal)
            stats = guard.stats(job_id)
            if stats is None:
                return self._reply(403, "task finished")
            if not guard.key():
                stats.last_error = "missing_key"
                return self._reply(503, "no Blablador key is set up")
            if guard.job_token_cap and job_id != CHAT and stats.prompt_tokens + stats.completion_tokens >= guard.job_token_cap:
                stats.last_error = "token_cap"
                return self._reply(400, f"this task used its Blablador budget of {guard.job_token_cap} tokens: "
                                        "stop and answer with what you have")
            headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP_BY_HOP}
            headers["Accept-Encoding"] = "identity"
            stats.requests += 1
            if self.command != "POST":
                return self._forward_plain(stats, job_id, path, body, headers)
            req = json.loads(body)
            streaming = bool(req.get("stream"))
            if streaming:   # ask for a final usage chunk so tokens can be counted
                req.setdefault("stream_options", {})["include_usage"] = True
            order = guard.order(req.get("model", ""))
            for i, model in enumerate(order):
                last = i == len(order) - 1
                req["model"] = model
                stats.model = model
                outcome = self._try_model(stats, job_id, path, json.dumps(req).encode(), headers, streaming, last)
                if outcome is None:          # answered (or failed for good): done
                    return
                nxt = order[i + 1]
                stats.switches.append(f"{model} -> {nxt}: {outcome}")
                log.warning("job %s: %s, switching to %s", job_id, outcome, nxt)

        def _upstream(self, stats, job_id, path, body, headers, timeout):
            """Send the request, waiting out 429s. Returns (code, headers, resp) or None after replying."""
            deadline = time.monotonic() + guard.max_throttle_wait_s
            while True:
                try:
                    code, rheaders, resp = guard._request(self.command, path, body, headers, timeout)
                except socket.timeout:
                    raise
                except (OSError, http.client.HTTPException) as e:
                    stats.last_error = "unreachable"
                    stats.errors.append("unreachable")
                    log.warning("job %s: Blablador unreachable (%s)", job_id, type(e).__name__)
                    self._reply(502, "Blablador is unreachable")
                    return None
                if code != 429:
                    return code, rheaders, resp
                wait = _retry_after(rheaders)
                resp.read()
                resp.close()
                if time.monotonic() + wait > deadline:
                    stats.throttled += 1
                    stats.last_error = "throttled"
                    stats.errors.append("throttled")
                    log.warning("job %s: Blablador still throttling after %ss", job_id, guard.max_throttle_wait_s)
                    self._reply(429, "Blablador is rate-limiting this key; try later")
                    return None
                log.info("job %s: Blablador 429, waiting %.0fs", job_id, wait)
                time.sleep(wait)

        def _pass_error(self, stats, job_id, path, code, resp):
            text = guard.scrub(resp.read().decode("utf-8", "replace"))
            kind = "invalid_key" if code in (401, 403) else "server_error" if code >= 500 else f"http_{code}"
            stats.last_error = kind
            stats.errors.append(kind)
            if kind == "invalid_key":
                guard.forget_health()
            log.warning("job %s: Blablador %s on %s", job_id, code, path)
            data = text.encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _forward_plain(self, stats, job_id, path, body, headers):
            got = self._upstream(stats, job_id, path, body, headers, guard.timeout_s)
            if got is None:
                return
            code, rheaders, resp = got
            try:
                if code >= 400:
                    return self._pass_error(stats, job_id, path, code, resp)
                data = resp.read()
                self.send_response(code)
                for k, v in rheaders:
                    if k.lower() not in HOP_BY_HOP:
                        self.send_header(k, v)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            finally:
                resp.close()

        def _try_model(self, stats, job_id, path, body, headers, streaming, last):
            """One model's attempt at a chat completion. Returns None once a reply went to Hermes, or the
            reason to try the next model (only while nothing has been sent to Hermes yet)."""
            model = stats.model
            sent = time.monotonic()
            stats.waiting_since, stats.streaming = sent, False
            # Not the last model: give up on it after first_token_s. The last one gets the whole timeout.
            wait = guard.timeout_s if last else guard.first_token_s
            try:
                got = self._upstream(stats, job_id, path, body, headers, wait)
            except socket.timeout:
                guard.demote(model, f"no reply in {guard.first_token_s:.0f}s")
                stats.waiting_since = 0.0
                return f"no reply in {guard.first_token_s:.0f}s"
            if got is None:
                stats.waiting_since = 0.0
                return None
            code, rheaders, resp = got
            try:
                if code >= 500 and not last:
                    resp.read()
                    stats.errors.append("server_error")
                    guard.demote(model, f"HTTP {code}")
                    return f"HTTP {code}"
                if code >= 400:
                    self._pass_error(stats, job_id, path, code, resp)
                    return None
                if not streaming:
                    return self._send_whole(stats, code, rheaders, resp, sent, wait, last)
                return self._stream(stats, job_id, code, rheaders, resp, sent, wait, last)
            except socket.timeout:   # only reached before anything was sent to Hermes
                guard.demote(model, f"no first token in {guard.first_token_s:.0f}s")
                return f"no first token in {guard.first_token_s:.0f}s"
            except (OSError, http.client.HTTPException) as e:
                log.warning("job %s: stream broken (%s)", job_id, type(e).__name__)
                return None
            finally:
                stats.waiting_since, stats.streaming = 0.0, False
                resp.close()

        def _send_whole(self, stats, code, rheaders, resp, sent, wait, last):
            resp.timeout(max(0.1, sent + wait - time.monotonic()))
            data = resp.read()
            self.send_response(code)
            for k, v in rheaders:
                if k.lower() not in HOP_BY_HOP:
                    self.send_header(k, v)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            stats.ok += 1
            _count(stats, data, False)
            return None

        def _stream(self, stats, job_id, code, rheaders, resp, sent, wait, last):
            model = stats.model
            # Hold the stream back until the first real token (text, reasoning or a tool call): until then
            # nothing has reached Hermes, so a silent model can still be swapped for the next one.
            held = b""
            while not FIRST_TOKEN.search(held):
                left = sent + wait - time.monotonic()
                if left <= 0:
                    raise socket.timeout()
                resp.timeout(left)
                chunk = resp.read1(65536)
                if not chunk:
                    break
                held += chunk
            first = time.monotonic()
            stats.waiting_since, stats.streaming, stats.last_token = 0.0, True, first
            self.send_response(code)
            for k, v in rheaders:
                if k.lower() not in HOP_BY_HOP:
                    self.send_header(k, v)
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            tail, out_chars = b"", 0

            def write(chunk):
                nonlocal tail, out_chars
                self.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
                self.wfile.flush()
                tail = (tail + chunk)[-65536:]
                out_chars += _delta_chars(chunk)
                if out_chars and time.monotonic() - first > 1:
                    stats.tok_per_s = out_chars / 4 / (time.monotonic() - first)

            if held:
                write(held)
            resp.timeout(guard.stall_s)
            while True:   # stream unbuffered
                try:
                    chunk = resp.read1(65536)
                except socket.timeout:
                    # Already streaming to Hermes, so this request can't move: cut it (Hermes retries the
                    # call, and the retry goes to the next model).
                    guard.demote(model, f"stream stalled for {guard.stall_s:.0f}s")
                    stats.switches.append(f"{model}: stream stalled for {guard.stall_s:.0f}s, cut")
                    stats.errors.append("stalled")
                    log.warning("job %s: %s stalled for %ss, cutting the stream", job_id, model, guard.stall_s)
                    self.close_connection = True
                    return None
                if not chunk:
                    break
                stats.last_token = time.monotonic()
                write(chunk)
            self.wfile.write(b"0\r\n\r\n")
            stats.ok += 1
            _count(stats, tail, True)
            took = time.monotonic() - first
            if took > 10 and out_chars and out_chars / 4 / took < guard.min_tps:
                guard.demote(model, f"streamed {out_chars / 4 / took:.1f} tok/s")
            return None

        do_GET = do_POST = _proxy

        def do_DELETE(self):
            self._reply(403, "not allowed")

        do_PUT = do_PATCH = do_HEAD = do_DELETE

    return Handler


FIRST_TOKEN = re.compile(rb'"(?:content|reasoning_content|reasoning)"\s*:\s*"[^"]|"tool_calls"\s*:\s*\[\s*\{|\[DONE\]')
_DELTA = re.compile(rb'"(?:content|reasoning_content|reasoning|arguments)"\s*:\s*"((?:[^"\\]|\\.)*)"')


def _delta_chars(chunk: bytes) -> int:
    """Roughly how many characters of model output a piece of an SSE stream holds."""
    return sum(len(m.group(1)) for m in _DELTA.finditer(chunk))


def _count(stats: JobStats, data: bytes, streaming: bool) -> None:
    usage = None
    try:
        if streaming:
            for line in data.decode("utf-8", "replace").splitlines():
                line = line.strip()
                if line.startswith("data:") and '"usage"' in line:
                    try:
                        usage = json.loads(line[5:].strip()).get("usage") or usage
                    except ValueError:
                        continue
        else:
            usage = json.loads(data).get("usage")
    except (ValueError, AttributeError):
        usage = None
    if usage:
        stats.prompt_tokens += int(usage.get("prompt_tokens") or 0)
        stats.completion_tokens += int(usage.get("completion_tokens") or 0)
    else:   # no usage reported: a rough count from the text size
        stats.completion_tokens += len(data) // 4


def from_env(env=os.environ, chat_allowed=lambda: False) -> BlabladorGuard:
    return BlabladorGuard(
        chat_allowed=chat_allowed,
        key_file=env.get("BLABLADOR_KEY_FILE") or None,
        upstream=env.get("BLABLADOR_URL", "https://api.blablador.fz-juelich.de"),
        models=env.get("BLABLADOR_MODELS", "alias-code,alias-fast,alias-large"),
        port=int(env.get("BLABLADOR_GUARD_PORT", "11436")),
        job_token_cap=int(env.get("BLABLADOR_JOB_TOKENS", "0")),
        fallbacks=env.get("BLABLADOR_FALLBACKS", "alias-code,alias-mistral-large,alias-huge"),
        first_token_s=float(env.get("BLABLADOR_FIRST_TOKEN_S", "20")),
        stall_s=float(env.get("BLABLADOR_STALL_S", "60")),
        min_tps=float(env.get("BLABLADOR_MIN_TPS", "5")),
        demote_s=float(env.get("BLABLADOR_DEMOTE_S", "600")),
        key=env.pop("BLABLADOR_API_KEY", "") if hasattr(env, "pop") else "")
