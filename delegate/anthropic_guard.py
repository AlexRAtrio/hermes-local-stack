"""anthropic-guard: the only way Hermes reaches the Anthropic API, the only holder of its key, and the spending limit.

Runs inside the delegate server process (root, in hermes-box) on 127.0.0.1:11437. Hermes speaks the native
Messages API to it, with a dummy key:

    http://127.0.0.1:11437/job/<id>/anthropic     a delegated task, while the delegate is running it
    http://127.0.0.1:11437/chat/anthropic         everything else (Webapp, console chat, terminal), only while
                                                  the console's toggle is on Anthropic

The guard:
  - forwards only POST /v1/messages and /v1/messages/count_tokens, for allowlisted models with a known price,
  - replaces whatever key Hermes sent with the real one, read from a root-only file,
  - works out what every call cost from the `usage` Anthropic returns, and adds it up per task or chat turn and
    per calendar month (UTC, kept in a file),
  - refuses new calls once a task or turn reached ANTHROPIC_JOB_USD, or the month ANTHROPIC_MONTH_USD, and caps
    max_tokens so one answer can't run far past what is left.

The numbers are an estimate from list prices: the Claude Console has the real bill, and the hard limit is the
one set there. The key never appears in a response, a log line or a file written here.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import logging
import os
import re
import ssl
import sys
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

log = logging.getLogger("delegate.anthropic")

# USD per million tokens: input, output, cache read, 5-minute cache write, 1-hour cache write
# (platform.claude.com/docs, Dec 2026). A model that isn't here is refused: its cost couldn't be counted.
PRICES = {
    "claude-sonnet-5-5": (2.00, 10.00, 0.10, 2.50, 4.00),
    "claude-opus-5-5": (4.00, 20.00, 0.20, 5.00, 8.00),
}
DROP_HEADERS = {"connection", "keep-alive", "transfer-encoding", "te", "trailer", "upgrade", "authorization",
                "proxy-authorization", "proxy-authenticate", "x-api-key", "host", "content-length",
                "accept-encoding"}
MAX_BODY = 32 * 1024 * 1024
PATH = re.compile(r"^/(?:job/([0-9a-f]{6,32})|(chat))/anthropic(/v1/.*)$")
ALLOWED = ("/v1/messages", "/v1/messages/count_tokens")
MIN_OUTPUT = 1024          # below this many affordable output tokens a call isn't worth sending
TURN_IDLE_S = 3600         # a chat turn's running total is forgotten after an hour without calls


def cost_usd(model: str, usage: dict) -> float:
    inp, out, read, write5, write60 = PRICES[model]
    written = usage.get("cache_creation_input_tokens") or 0
    hour = min(written, (usage.get("cache_creation") or {}).get("ephemeral_1h_input_tokens") or 0)
    return ((usage.get("input_tokens") or 0) * inp + (usage.get("output_tokens") or 0) * out
            + (usage.get("cache_read_input_tokens") or 0) * read
            + (written - hour) * write5 + hour * write60) / 1e6


@dataclass
class Spend:
    """One delegated task, or one chat turn."""
    usd: float = 0.0
    requests: int = 0
    ok: int = 0
    input_tokens: int = 0          # all input, cached or not
    cached_tokens: int = 0         # the part read from the cache
    output_tokens: int = 0
    last_error: str = ""           # job_limit | month_limit | no_credit | invalid_key | missing_key | unreachable | ...
    errors: list[str] = field(default_factory=list)
    touched: float = field(default_factory=time.monotonic)

    def tokens(self) -> dict:
        return {"input": self.input_tokens, "cached": self.cached_tokens, "output": self.output_tokens,
                "total": self.input_tokens + self.output_tokens, "requests": self.requests,
                "usd": round(self.usd, 4)}


class AnthropicGuard:
    def __init__(self, key_file: str | Path | None, spend_file: str | Path, models: str = "claude-sonnet-5-5",
                 upstream: str = "https://api.anthropic.com", port: int = 11437, job_usd: float = 3.0,
                 month_usd: float = 90.0, timeout_s: float = 600, chat_allowed=lambda: False):
        self.key_file = Path(key_file) if key_file else None
        self.spend_file = Path(spend_file)
        self.models = {m.strip() for m in models.split(",") if m.strip()}
        unpriced = self.models - set(PRICES)
        if unpriced:
            log.warning("no price known for %s: refused", ", ".join(sorted(unpriced)))
            self.models -= unpriced
        u = urlsplit(upstream)
        self.scheme, self.host = u.scheme or "https", u.hostname or ""
        self.port_upstream = u.port or (443 if self.scheme == "https" else 80)
        self.port, self.job_usd, self.month_usd, self.timeout_s = port, job_usd, month_usd, timeout_s
        self.chat_allowed = chat_allowed
        self._jobs: dict[str, Spend] = {}
        self._turns: dict[str, Spend] = {}
        self._lock = threading.Lock()
        self._health: tuple[float, str] = (0.0, "")
        self._server: ThreadingHTTPServer | None = None

    # ------------------------------------------------------------ key and health

    def key(self) -> str:
        try:
            return self.key_file.read_text(encoding="utf-8-sig").strip() if self.key_file else ""
        except OSError:
            return ""

    def scrub(self, text: str) -> str:
        k = self.key()
        return text.replace(k, "[redacted]") if len(k) >= 8 else text

    def health(self, max_age_s: float = 60) -> str:
        """ok | missing_key | invalid_key | unreachable. Asks for the model list, which costs nothing (so it
        can't tell whether there is credit left: that shows as last_error in the spend file)."""
        when, status = self._health
        if status and time.monotonic() - when < max_age_s:
            return status
        if not self.key():
            status = "missing_key"
        else:
            conn = None
            try:
                conn, resp = self.request("GET", "/v1/models", None, {"anthropic-version": "2023-06-01"}, 10)
                resp.read()
                status = "ok" if resp.status < 400 else "invalid_key" if resp.status in (401, 403) else "unreachable"
            except (OSError, http.client.HTTPException, ValueError):
                status = "unreachable"
            finally:
                if conn:
                    conn.close()
        self._health = (time.monotonic(), status)
        return status

    def forget_health(self) -> None:
        self._health = (0.0, "")

    # ------------------------------------------------------------ jobs and turns

    def base_url(self, job_id: str) -> str:
        return f"http://127.0.0.1:{self.port}/job/{job_id}/anthropic"

    def open_job(self, job_id: str) -> None:
        with self._lock:
            self._jobs[job_id] = Spend()

    def close_job(self, job_id: str) -> Spend:
        with self._lock:
            return self._jobs.pop(job_id, None) or Spend()

    def stats(self, job_id: str) -> Spend | None:
        return self._jobs.get(job_id)

    def turn(self, body: dict) -> Spend:
        """The running total of the chat turn a request belongs to. Requests carry no turn id, so a turn is
        recognised by its conversation's first message, the last message the user typed and how many there are."""
        typed = [t for t in (_typed(m) for m in body.get("messages") or [] if isinstance(m, dict)) if t]
        key = hashlib.sha256(json.dumps([typed[:1], typed[-1:], len(typed)]).encode()).hexdigest()
        now = time.monotonic()
        with self._lock:
            for k in [k for k, s in self._turns.items() if now - s.touched > TURN_IDLE_S]:
                del self._turns[k]
            spend = self._turns.setdefault(key, Spend())
            spend.touched = now
            return spend

    # ------------------------------------------------------------ money

    def _read_spend(self) -> dict:
        """Raises ValueError for a damaged file, so that stops spending instead of resetting the count."""
        try:
            data = json.loads(self.spend_file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {"months": {}}
        if not isinstance(data, dict) or not isinstance(data.get("months"), dict):
            raise ValueError("unexpected spend file")
        return data

    def month(self) -> float:
        """USD spent this calendar month (UTC)."""
        return float(self._read_spend()["months"].get(_month(), {}).get("usd", 0.0))

    def _update_spend(self, change) -> None:
        with self._lock:
            data = self._read_spend()
            change(data)
            tmp = self.spend_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
            tmp.replace(self.spend_file)

    def charge(self, spend: Spend, who: str, model: str, usage: dict) -> None:
        usd = cost_usd(model, usage)
        read = usage.get("cache_read_input_tokens") or 0
        tokens_in = (usage.get("input_tokens") or 0) + read + (usage.get("cache_creation_input_tokens") or 0)
        tokens_out = usage.get("output_tokens") or 0

        def add(data):
            m = data["months"].setdefault(_month(), {"usd": 0.0, "calls": 0, "input": 0, "cached": 0, "output": 0})
            m["usd"] = round(m["usd"] + usd, 6)
            for k, v in (("calls", 1), ("input", tokens_in), ("cached", read), ("output", tokens_out)):
                m[k] += v
            data.pop("last_error", None)      # it works (again)
        with self._lock:
            spend.usd += usd
            spend.input_tokens += tokens_in
            spend.cached_tokens += read
            spend.output_tokens += tokens_out
        log.info("%s: $%.4f (in %d, cached %d, out %d), $%.4f so far", who, usd, tokens_in, read, tokens_out, spend.usd)
        self._update_spend(add)

    def note_error(self, spend: Spend, kind: str) -> None:
        spend.last_error = kind
        spend.errors.append(kind)
        if kind in ("no_credit", "invalid_key", "month_limit"):   # shown in the console until a call works
            self._update_spend(lambda d: d.update(last_error={"kind": kind, "at": time.time()}))
        if kind == "invalid_key":
            self.forget_health()

    def budget(self, spend: Spend, what: str) -> tuple[float, str, str]:
        """(USD left, kind, message): kind and message are empty while the call may go out."""
        month_left, job_left = self.month_usd - self.month(), self.job_usd - spend.usd
        least = MIN_OUTPUT * max(PRICES[m][1] for m in self.models) / 1e6
        if month_left < least:
            return 0, "month_limit", (f"this month's Anthropic limit of ${self.month_usd:g} is used up. Pick another "
                                      "backend in hermes-console, or raise ANTHROPIC_MONTH_USD")
        if job_left < least:
            return 0, "job_limit", (f"this {what} reached its Anthropic limit of ${self.job_usd:g} "
                                    "(ANTHROPIC_JOB_USD): stop and answer with what you have")
        return min(month_left, job_left), "", ""

    # ------------------------------------------------------------ upstream

    def request(self, method: str, path: str, body: bytes | None, headers: dict, timeout: float):
        if self.scheme == "https":
            conn = http.client.HTTPSConnection(self.host, self.port_upstream, timeout=timeout,
                                               context=ssl.create_default_context())
        else:
            conn = http.client.HTTPConnection(self.host, self.port_upstream, timeout=timeout)
        try:
            conn.request(method, path, body=body, headers={**headers, "x-api-key": self.key(), "Host": self.host})
            return conn, conn.getresponse()
        except BaseException:
            conn.close()
            raise

    def serve(self) -> ThreadingHTTPServer:
        server = _Server(("127.0.0.1", self.port), make_handler(self))
        server.daemon_threads = True
        self.port = server.server_address[1]
        threading.Thread(target=server.serve_forever, name="anthropic-guard", daemon=True).start()
        self._server = server
        log.info("anthropic-guard on 127.0.0.1:%s -> %s (models: %s; limits: $%g per task or turn, $%g per month)",
                 self.port, self.host, ", ".join(sorted(self.models)), self.job_usd, self.month_usd)
        return server

    def shutdown(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()


def _month() -> str:
    return time.strftime("%Y-%m", time.gmtime())


def _typed(message: dict) -> str:
    """What the user typed in a message ("" for tool results and the model's own messages)."""
    if message.get("role") != "user":
        return ""
    content = message.get("content")
    if isinstance(content, str):
        return content
    blocks = [b for b in content or [] if isinstance(b, dict)]
    if any(b.get("type") == "tool_result" for b in blocks):
        return ""
    return "".join(str(b.get("text", "")) for b in blocks if b.get("type") == "text")


class _Usage:
    """Follows a streamed answer and keeps its usage. If the stream is cut before the final count, the output
    is estimated from the text seen, so a cut answer is still charged."""

    def __init__(self):
        self.usage: dict = {}
        self.final = False
        self._chars = 0
        self._rest = b""

    def feed(self, chunk: bytes) -> None:
        *lines, self._rest = (self._rest + chunk).split(b"\n")
        for line in lines:
            if not line.startswith(b"data:"):
                continue
            try:
                ev = json.loads(line[5:])
            except ValueError:
                continue
            kind = ev.get("type")
            if kind == "message_start":
                self._merge((ev.get("message") or {}).get("usage"))
            elif kind == "message_delta":
                self._merge(ev.get("usage"))
                self.final = True
            elif kind == "content_block_delta":
                d = ev.get("delta") or {}
                self._chars += sum(len(d.get(k) or "") for k in ("text", "thinking", "partial_json"))

    def _merge(self, usage) -> None:
        self.usage.update({k: v for k, v in (usage or {}).items() if v is not None})

    def result(self) -> dict:
        if self.usage and not self.final:
            self.usage["output_tokens"] = max(self.usage.get("output_tokens") or 0, self._chars // 3)
        return self.usage


class _Server(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], ConnectionError):     # Hermes hanging up is normal
            log.exception("anthropic-guard request failed")


def make_handler(guard: AnthropicGuard):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            pass

        def _send(self, code: int, data: bytes, headers=()):
            self.send_response(code)
            for k, v in headers:
                if k.lower() not in DROP_HEADERS and k.lower() != "content-type":
                    self.send_header(k, v)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _refuse(self, code: int, message: str, kind: str = "permission_error"):
            # 4xx other than 408/409/429: Anthropic's SDK doesn't retry these.
            self._send(code, json.dumps({"type": "error", "error": {"type": kind, "message": message}}).encode())

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY:
                self.close_connection = True
                return self._refuse(413, "request too large", "request_too_large")
            raw = self.rfile.read(length)
            m = PATH.match(urlsplit(self.path).path)
            if not m or m.group(3) not in ALLOWED:
                return self._refuse(403, "only /job/<id>/anthropic/v1/messages and /chat/anthropic/v1/messages")
            job_id, path = m.group(1), m.group(3)
            if job_id and guard.stats(job_id) is None:
                return self._refuse(403, "no delegated Anthropic task is running with that id")
            if not job_id and not guard.chat_allowed():
                return self._refuse(403, "the Anthropic backend isn't selected in hermes-console")
            try:
                body = json.loads(raw)
                model = body.get("model", "")
            except (ValueError, AttributeError):
                return self._refuse(400, "body is not a JSON object", "invalid_request_error")
            if not isinstance(model, str) or model not in guard.models:
                return self._refuse(403, f"model {str(model)[:60]!r} is not allowed "
                                         f"(allowed: {', '.join(sorted(guard.models))})")
            spend = guard.stats(job_id) if job_id else guard.turn(body)
            if spend is None:
                return self._refuse(403, "task finished")
            who = f"job {job_id}" if job_id else "chat"
            if not guard.key():
                guard.note_error(spend, "missing_key")
                return self._refuse(401, "no Anthropic key is set up (ANTHROPIC_API_KEY in .env, then "
                                         "push-token.ps1)", "authentication_error")
            headers = {k: v for k, v in self.headers.items() if k.lower() not in DROP_HEADERS}
            headers["Accept-Encoding"] = "identity"
            counting = path.endswith("count_tokens")     # free
            if not counting:
                try:
                    left, kind, message = guard.budget(spend, "task" if job_id else "chat turn")
                except (OSError, ValueError):
                    log.exception("can't read %s", guard.spend_file)
                    return self._refuse(403, "the Anthropic spend file can't be read, so nothing more is spent")
                if kind:
                    log.warning("%s: refused, %s", who, kind)
                    guard.note_error(spend, kind)
                    return self._refuse(400, message, "invalid_request_error")
                afford = int(left * 1e6 / PRICES[model][1])
                if isinstance(body.get("max_tokens"), int) and body["max_tokens"] > afford:
                    body["max_tokens"] = afford
                    raw = json.dumps(body).encode()
                spend.requests += 1
            self._forward(spend, who, path, raw, headers, model, bool(body.get("stream")), counting)

        def _forward(self, spend, who, path, raw, headers, model, streaming, counting):
            conn = None
            try:
                try:
                    conn, resp = guard.request("POST", path, raw, headers, guard.timeout_s)
                    data = resp.read() if resp.status >= 400 or not streaming else b""
                except (OSError, http.client.HTTPException) as e:
                    guard.note_error(spend, "unreachable")
                    log.warning("%s: Anthropic unreachable (%s)", who, type(e).__name__)
                    return self._refuse(502, "the Anthropic API is unreachable", "api_error")
                if resp.status >= 400:
                    return self._error(spend, who, resp, data)
                if streaming:
                    return self._stream(spend, who, resp, model)
                if not counting:
                    guard.charge(spend, who, model, json.loads(data).get("usage") or {})
                    spend.ok += 1
                self._send(resp.status, data, resp.getheaders())
            finally:
                if conn:
                    conn.close()

        def _error(self, spend, who, resp, data):
            text = guard.scrub(data.decode("utf-8", "replace"))
            kind = ("no_credit" if "credit balance is too low" in text else
                    "invalid_key" if resp.status in (401, 403) else
                    "throttled" if resp.status == 429 else
                    "server_error" if resp.status >= 500 else f"http_{resp.status}")
            log.warning("%s: Anthropic %s (%s)", who, resp.status, kind)
            guard.note_error(spend, kind)
            self._send(resp.status, text.encode(), resp.getheaders())

        def _stream(self, spend, who, resp, model):
            usage = _Usage()
            try:
                self.send_response(resp.status)
                for k, v in resp.getheaders():
                    if k.lower() not in DROP_HEADERS:
                        self.send_header(k, v)
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                while chunk := resp.read1(65536):
                    usage.feed(chunk)
                    self.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
                    self.wfile.flush()
                self.wfile.write(b"0\r\n\r\n")
                spend.ok += 1
            except (OSError, http.client.HTTPException) as e:   # either side went away
                log.warning("%s: stream cut (%s)", who, type(e).__name__)
                spend.errors.append("stream_cut")
                self.close_connection = True
            finally:
                if usage.result():
                    guard.charge(spend, who, model, usage.result())

        def do_GET(self):
            self._refuse(403, "not allowed")

        do_PUT = do_PATCH = do_HEAD = do_DELETE = do_GET

    return Handler


def from_env(data_dir: Path, chat_allowed, env=os.environ) -> AnthropicGuard:
    return AnthropicGuard(
        key_file=env.get("ANTHROPIC_KEY_FILE") or None,
        spend_file=data_dir / "anthropic_spend.json",
        models=env.get("ANTHROPIC_MODEL", "claude-sonnet-5-5"),
        upstream=env.get("ANTHROPIC_URL", "https://api.anthropic.com"),
        port=int(env.get("ANTHROPIC_GUARD_PORT", "11437")),
        job_usd=float(env.get("ANTHROPIC_JOB_USD", "3")),
        month_usd=float(env.get("ANTHROPIC_MONTH_USD", "90")),
        chat_allowed=chat_allowed)
