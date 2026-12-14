"""blablador-guard: the only way Hermes's delegated runs reach Blablador, and the only holder of its key.

Runs inside the delegate server process (root, in hermes-box) on 127.0.0.1:11436. Hermes runs as an
unprivileged user and is started with  --provider custom --base-url http://127.0.0.1:11436/job/<id>/v1
and a dummy API key. The guard:

  - forwards only POST /v1/chat/completions and GET /v1/models to Blablador (Helmholtz/FZ Juelich),
  - only for jobs the delegate is running right now (the <id> in the path), and only for allowlisted models,
  - replaces whatever Authorization Hermes sent with the real key, read from a root-only file,
  - streams responses through unbuffered,
  - waits and retries on 429 (Retry-After), up to about a minute per request,
  - counts tokens per job, and stops a job that goes past its token cap.

The key never appears in a response, a log line or a job file: error bodies from Blablador are scrubbed
before they are passed on, and nothing logs headers.
"""
from __future__ import annotations

import http.client
import json
import logging
import os
import re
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
JOB_PATH = re.compile(r"^/job/([0-9a-f]{6,32})(/v1/.*)$")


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

    def tokens(self) -> dict:
        return {"input": self.prompt_tokens, "output": self.completion_tokens,
                "total": self.prompt_tokens + self.completion_tokens, "requests": self.requests}


class BlabladorGuard:
    def __init__(self, key_file: str | Path | None, upstream: str = "https://api.blablador.fz-juelich.de",
                 models: str = "alias-code,alias-fast,alias-large", port: int = 11436,
                 job_token_cap: int = 250_000, max_throttle_wait_s: float = 60, timeout_s: float = 900,
                 key: str = ""):
        self.key_file = Path(key_file) if key_file else None
        self._fallback_key = key            # Windows/no-container use: the key from the environment
        u = urlsplit(upstream)
        self.scheme, self.host = u.scheme or "https", u.hostname or ""
        self.port_upstream = u.port or (443 if self.scheme == "https" else 80)
        self.models = {m.strip() for m in models.split(",") if m.strip()}
        self.port = port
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
        return self._jobs.get(job_id)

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
            return "only /job/<id>/v1/... paths", "", ""
        job_id, sub = m.group(1), m.group(2).rstrip("/")
        if job_id not in self._jobs:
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
            if stats.prompt_tokens + stats.completion_tokens >= guard.job_token_cap:
                stats.last_error = "token_cap"
                return self._reply(400, f"this task used its Blablador budget of {guard.job_token_cap} tokens: "
                                        "stop and answer with what you have")
            streaming = False
            if self.command == "POST":
                req = json.loads(body)
                if req.get("stream"):   # ask for a final usage chunk so tokens can be counted
                    streaming = True
                    req.setdefault("stream_options", {})["include_usage"] = True
                    body = json.dumps(req).encode()
            headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP_BY_HOP}
            headers["Accept-Encoding"] = "identity"
            stats.requests += 1
            deadline = time.monotonic() + guard.max_throttle_wait_s
            while True:
                try:
                    code, rheaders, resp = guard._request(self.command, path, body, headers, guard.timeout_s)
                except (OSError, http.client.HTTPException) as e:
                    stats.last_error = "unreachable"
                    stats.errors.append("unreachable")
                    log.warning("job %s: Blablador unreachable (%s)", job_id, type(e).__name__)
                    return self._reply(502, "Blablador is unreachable")
                if code != 429:
                    break
                wait = _retry_after(rheaders)
                resp.read()
                resp.close()
                if time.monotonic() + wait > deadline:
                    stats.throttled += 1
                    stats.last_error = "throttled"
                    stats.errors.append("throttled")
                    log.warning("job %s: Blablador still throttling after %ss", job_id, guard.max_throttle_wait_s)
                    return self._reply(429, "Blablador is rate-limiting this key; try later")
                log.info("job %s: Blablador 429, waiting %.0fs", job_id, wait)
                time.sleep(wait)
            try:
                if code >= 400:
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
                    return
                self.send_response(code)
                for k, v in rheaders:
                    if k.lower() not in HOP_BY_HOP:
                        self.send_header(k, v)
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                tail = b""
                while True:   # stream unbuffered; keep a tail to find the usage numbers
                    chunk = resp.read1(65536)
                    if not chunk:
                        break
                    tail = (tail + chunk)[-65536:] if streaming else tail + chunk
                    self.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
                    self.wfile.flush()
                self.wfile.write(b"0\r\n\r\n")
                if self.command == "POST":
                    stats.ok += 1
                    _count(stats, tail, streaming)
            except (OSError, http.client.HTTPException) as e:
                log.warning("job %s: stream broken (%s)", job_id, type(e).__name__)
            finally:
                resp.close()

        do_GET = do_POST = _proxy

        def do_DELETE(self):
            self._reply(403, "not allowed")

        do_PUT = do_PATCH = do_HEAD = do_DELETE

    return Handler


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


def from_env(env=os.environ) -> BlabladorGuard:
    return BlabladorGuard(
        key_file=env.get("BLABLADOR_KEY_FILE") or None,
        upstream=env.get("BLABLADOR_URL", "https://api.blablador.fz-juelich.de"),
        models=env.get("BLABLADOR_MODELS", "alias-code,alias-fast,alias-large"),
        port=int(env.get("BLABLADOR_GUARD_PORT", "11436")),
        job_token_cap=int(env.get("BLABLADOR_JOB_TOKENS", "250000")),
        key=env.pop("BLABLADOR_API_KEY", "") if hasattr(env, "pop") else "")
