"""hermes-console: a local web page to see and control the Hermes setup, and to chat with Hermes directly.

    pythonw console.py --open     start it if it isn't running, then open it in the browser (Start menu shortcut)
    python  console.py            run in the foreground (logs to the terminal)

Listens on 127.0.0.1 only. Every /api request must carry the page's per-run key and a localhost Host header,
so other websites open in your browser can't drive it (no CSRF, no DNS rebinding).
"""
from __future__ import annotations

import argparse
import base64
import binascii
import hmac
import json
import logging
import mimetypes
import os
import re
import secrets
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
(ROOT / "data").mkdir(exist_ok=True)
if sys.stdout is None or sys.stderr is None:   # pythonw: no console
    sys.stdout = sys.stderr = open(ROOT / "data" / "console.log", "a", encoding="utf-8", buffering=1)

import backend  # noqa: E402
import webapp_proxy  # noqa: E402

PORT = int(os.environ.get("HERMES_CONSOLE_PORT", "8770"))
KEY = secrets.token_urlsafe(24)
ALLOWED_HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
# From your other devices: Tailscale Serve (tailnet only, never Funnel) proxies
# https://<laptop>.<tailnet>.ts.net:8443 to 127.0.0.1:8770. See README "From another computer or your phone".
REMOTE_PORT = int(os.environ.get("HERMES_CONSOLE_REMOTE_PORT", "8443"))


def tailscale_identity() -> tuple[set[str], str]:
    """({this laptop's Tailscale host:port}, the Tailscale login that owns it), or (set(), "") without Tailscale."""
    try:
        out = subprocess.run(["tailscale", "status", "--json"], capture_output=True, text=True, encoding="utf-8",
                             timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        status = json.loads(out)
        me = status["Self"]
        host = me["DNSName"].rstrip(".")
        owner = status["User"][str(me["UserID"])]["LoginName"]
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        return set(), ""
    return {f"{host}:{REMOTE_PORT}", host}, owner


REMOTE_HOSTS, OWNER = tailscale_identity()
STATIC = ROOT / "static"
log = logging.getLogger("console")

store = backend.ChatStore(ROOT / "data" / "chats")


def parse_image(raw) -> dict | None:
    """The image attached to a chat message: {"type", "data" (base64), "thumb" (small JPEG data: URL)}."""
    if not raw:
        return None
    if not isinstance(raw, dict) or raw.get("type") not in backend.IMAGE_TYPES:
        raise ValueError("attach a JPEG, PNG or WebP image")
    try:
        data = base64.b64decode(str(raw.get("data", "")), validate=True)
    except (ValueError, binascii.Error):
        raise ValueError("the image didn't arrive intact; attach it again") from None
    if not 0 < len(data) <= 12 << 20:
        raise ValueError("the image is empty or over 12 MB")
    thumb = str(raw.get("thumb", ""))
    if not re.fullmatch(r"data:image/jpeg;base64,[A-Za-z0-9+/=]{1,400000}", thumb):
        thumb = ""
    return {"type": raw["type"], "data": data, "thumb": thumb}
chat = backend.ChatRunner(store)


def api_get(path: str, q: dict):
    if path == "/api/status":
        return backend.status()
    if path == "/api/backend":
        return backend.backend_status()
    if path == "/api/models":
        return backend.models()
    if path == "/api/usage":
        days = q.get("days", [""])[0]
        return backend.usage(float(days) if days else None)
    if path == "/api/logs":
        return {"text": backend.logs(q.get("which", ["host"])[0], int(q.get("lines", ["200"])[0]))}
    if path == "/api/settings":
        return backend.settings()
    if path == "/api/chats":
        return store.list()
    if path.startswith("/api/chats/"):
        return store.get(path.rsplit("/", 1)[1])
    return None


def api_post(path: str, body: dict, remote: bool = False):
    if path == "/api/model/load":
        return {"message": backend.load_model()}
    if path == "/api/model/unload":
        return {"message": backend.unload_model()}
    if path == "/api/stop-everything":
        return {"steps": backend.stop_everything(chat)}
    if path == "/api/backend":
        return backend.set_backend(str(body.get("name", "")))
    if path == "/api/model/switch":
        return {"steps": backend.switch_model(str(body.get("name", "")), bool(body.get("force")))}
    if path == "/api/terminal":
        if remote:
            raise backend.Error("Open in terminal opens a window on the laptop itself, so it only works there.")
        chat_id = str(body.get("chat_id") or "")
        return {"message": backend.open_terminal(store.get(chat_id).get("hermes_session", "") if chat_id else "")}
    if path == "/api/chat/stop":
        return {"stopped": chat.stop()}
    if path == "/api/chats/delete":
        store.delete(str(body.get("id", "")))
        return {"ok": True}
    return None


class Handler(BaseHTTPRequestHandler):
    server_version = "hermes-console"

    def log_message(self, fmt, *args):
        log.info("%s %s", self.address_string(), fmt % args)

    # -------------------------------------------------------------- guards

    def _host_ok(self) -> bool:
        host = self.headers.get("Host", "")
        self.remote = host in REMOTE_HOSTS
        if host in ALLOWED_HOSTS:
            return True
        if not self.remote:
            self._send(421, {"error": "wrong host"})
            return False
        # Through Tailscale Serve: it connects from 127.0.0.1 and adds the signed-in user's login (it strips any
        # such header a client sends). Only the laptop owner's devices get in; Funnel (public) never does.
        if (self.client_address[0] != "127.0.0.1" or self.headers.get("Tailscale-Funnel-Request")
                or not OWNER or self.headers.get("Tailscale-User-Login", "") != OWNER):
            log.warning("refused remote request: login=%r funnel=%r", self.headers.get("Tailscale-User-Login"),
                        self.headers.get("Tailscale-Funnel-Request"))
            self._send(403, {"error": "only the laptop owner's Tailscale devices can use this console"})
            return False
        return True

    def _key_ok(self) -> bool:
        if not hmac.compare_digest(self.headers.get("X-Console-Key", ""), KEY):
            self._send(403, {"error": "missing or stale page key: reload the page"})
            return False
        origin = self.headers.get("Origin")
        if origin and urllib.parse.urlparse(origin).netloc not in ALLOWED_HOSTS | REMOTE_HOSTS:
            self._send(403, {"error": "cross-origin request refused"})
            return False
        return True

    # -------------------------------------------------------------- responses

    def _send(self, code: int, payload, ctype: str = "application/json") -> None:
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(data)

    def _webapp(self) -> bool:
        """/hermes/...: the Hermes Webapp, proxied (see webapp_proxy.py). True when this request was one."""
        if not webapp_proxy.is_webapp_path(urllib.parse.urlparse(self.path).path):
            return False
        if self._host_ok():
            if self.remote:   # which device: Tailscale Serve requests all come from 127.0.0.1
                log.info("webapp %s %s from %s (%s)", self.command, self.path.split("?")[0],
                         self.headers.get("Tailscale-User-Login", "?"), (self.headers.get("User-Agent") or "")[:60])
            if self.headers.get("Upgrade", "").lower() == "websocket":
                webapp_proxy.proxy_websocket(self, ALLOWED_HOSTS | REMOTE_HOSTS)
            else:
                webapp_proxy.proxy_http(self, "https" if self.remote else "http")
        return True

    def do_PUT(self):
        if not self._webapp():
            self._send(405, {"error": "method not allowed"})

    do_PATCH = do_DELETE = do_OPTIONS = do_HEAD = do_PUT

    def do_GET(self):
        if self._webapp() or not self._host_ok():
            return
        url = urllib.parse.urlparse(self.path)
        if url.path == "/ping":
            return self._send(200, {"app": "hermes-console"})
        if url.path in ("/", "/index.html"):
            html = (STATIC / "index.html").read_text(encoding="utf-8").replace("{{KEY}}", KEY)
            return self._send(200, html.encode(), "text/html; charset=utf-8")
        if url.path.startswith("/static/"):
            f = (STATIC / url.path[len("/static/"):]).resolve()
            if f.parent != STATIC.resolve() or not f.is_file():
                return self._send(404, {"error": "not found"})
            ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
            return self._send(200, f.read_bytes(), ctype + ("; charset=utf-8" if ctype.startswith("text") else ""))
        if url.path.startswith("/api/"):
            if not self._key_ok():
                return
            return self._api(lambda: api_get(url.path, urllib.parse.parse_qs(url.query)))
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if self._webapp() or not self._host_ok() or not self._key_ok():
            return
        if self.path == "/api/claude-ai/import":
            return self._import_claude_ai()
        limit = 16 << 20 if self.path == "/api/chat" else 200_000   # chat messages can carry an image
        length = min(int(self.headers.get("Content-Length") or 0), limit)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            return self._send(400, {"error": "bad JSON"})
        if self.path == "/api/chat":
            return self._chat(body)
        self._api(lambda: api_post(self.path, body, self.remote))

    def _import_claude_ai(self) -> None:
        """The claude.ai export file, sent as the raw request body. Kept only until it's been read."""
        import tempfile
        length = int(self.headers.get("Content-Length") or 0)
        if not 0 < length <= 4 << 30:
            return self._send(400, {"error": "send the export file (zip or conversations.json, up to 4 GB)"})
        fd, name = tempfile.mkstemp(suffix=".claude-export")
        try:
            with os.fdopen(fd, "wb") as f:
                left = length
                while left:
                    chunk = self.rfile.read(min(left, 1 << 20))
                    if not chunk:
                        return self._send(400, {"error": "upload cut short"})
                    f.write(chunk)
                    left -= len(chunk)
            self._api(lambda: backend.import_claude_ai(Path(name)))
        finally:
            os.unlink(name)

    def _api(self, fn) -> None:
        try:
            result = fn()
        except backend.Error as e:
            return self._send(400, {"error": str(e)})
        except Exception as e:   # show it rather than a blank page
            log.exception("api error")
            return self._send(500, {"error": f"{type(e).__name__}: {e}"})
        if result is None:
            return self._send(404, {"error": "not found"})
        self._send(200, result)

    def _chat(self, body: dict) -> None:
        message = str(body.get("message", "")).strip()
        try:
            image = parse_image(body.get("image"))
        except ValueError as e:
            return self._send(400, {"error": str(e)})
        if not message and not image:
            return self._send(400, {"error": "empty message"})
        try:
            events = chat.turn(body.get("chat_id") or None, message, image)
            first = next(events)
        except backend.Error as e:
            return self._send(409, {"error": str(e)})
        # Server-sent events over a POST, read by fetch() on the page.
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self._event(first)
            for ev in events:
                self._event(ev)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            # Page closed: let Hermes finish so the reply is still saved in the chat.
            for _ in events:
                pass
        except Exception as e:
            log.exception("chat error")
            try:
                self._event({"type": "done", "error": f"{type(e).__name__}: {e}", "text": ""})
            except OSError:
                pass
        self.close_connection = True

    def _event(self, ev: dict) -> None:
        self.wfile.write(b"data: " + json.dumps(ev, ensure_ascii=False).encode() + b"\n\n")
        self.wfile.flush()


class Server(ThreadingHTTPServer):
    """The Webapp loads ~150 files at once. Python's default queue of 5 waiting connections makes Windows refuse most
    of them, which Tailscale Serve turns into 502s (a phone then shows "Hermes failed to load")."""
    request_queue_size = 512
    daemon_threads = True


def running() -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/ping", timeout=2) as r:
            return b"hermes-console" in r.read()
    except OSError:
        return False


def open_page() -> None:
    """Start the server in the background if needed, then open the page."""
    if not running():
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        exe = str(pythonw if pythonw.exists() else sys.executable)
        subprocess.Popen([exe, str(ROOT / "console.py")], cwd=ROOT, creationflags=getattr(
            subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0), close_fds=True)
        for _ in range(50):
            if running():
                break
            time.sleep(0.2)
    webbrowser.open(f"http://127.0.0.1:{PORT}/")


def main() -> None:
    ap = argparse.ArgumentParser(description="hermes-console")
    ap.add_argument("--open", action="store_true", help="start in the background if needed and open the page")
    args = ap.parse_args()
    if args.open:
        return open_page()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        handlers=[logging.FileHandler(ROOT / "data" / "console.log", encoding="utf-8"),
                                  logging.StreamHandler()])
    httpd = Server(("127.0.0.1", PORT), Handler)
    log.info("hermes-console on http://127.0.0.1:%d/ (hermes-delegate: %s)", PORT, backend.DELEGATE_DIR)
    if OWNER:
        log.info("remote via Tailscale Serve: https://%s/ for %s's devices", max(REMOTE_HOSTS, key=len), OWNER)
    httpd.serve_forever()


if __name__ == "__main__":
    main()
