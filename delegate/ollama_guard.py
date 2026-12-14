"""ollama-guard: the only door from the hermes-box container to Ollama.

Docker Desktop lets containers reach services listening on this laptop's 127.0.0.1 through
host.docker.internal. The container's firewall blocks all of them except this proxy's port, and
this proxy forwards only what Hermes needs to use a model (chat, generate, model info). Pulling,
creating, copying, pushing or deleting models is refused, so code running in the container can't
replace or remove your models.
"""
from __future__ import annotations

import http.client
import logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

log = logging.getLogger("delegate.guard")

ALLOWED = {
    "GET": {"/api/version", "/api/tags", "/api/ps", "/v1/models"},
    "POST": {"/api/chat", "/api/generate", "/api/show", "/api/embed", "/api/embeddings",
             "/v1/chat/completions", "/v1/completions", "/v1/embeddings"},
}
HOP_BY_HOP = {"connection", "keep-alive", "transfer-encoding", "te", "trailer", "upgrade",
              "proxy-authorization", "proxy-authenticate", "host", "content-length"}
MAX_BODY = 32 * 1024 * 1024


def allowed(method: str, path: str) -> bool:
    path = urlsplit(path).path.rstrip("/") or "/"
    if method == "GET" and path.startswith("/v1/models/"):
        return True
    return path in ALLOWED.get(method, set())


def make_handler(upstream_host: str, upstream_port: int):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):   # quiet; refusals are logged below
            pass

        def _refuse(self, code: int, msg: str):
            body = ('{"error": "%s"}' % msg).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _proxy(self):
            if not allowed(self.command, self.path):
                log.warning("refused %s %s", self.command, self.path)
                return self._refuse(403, "not allowed through ollama-guard")
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY:
                return self._refuse(413, "request too large")
            body = self.rfile.read(length) if length else None
            headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP_BY_HOP}
            conn = http.client.HTTPConnection(upstream_host, upstream_port, timeout=900)
            try:
                conn.request(self.command, self.path, body=body, headers=headers)
                resp = conn.getresponse()
                self.send_response(resp.status)
                for k, v in resp.getheaders():
                    if k.lower() not in HOP_BY_HOP:
                        self.send_header(k, v)
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                while True:   # stream (token-by-token responses must not be buffered)
                    chunk = resp.read1(65536)
                    if not chunk:
                        break
                    self.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
                    self.wfile.flush()
                self.wfile.write(b"0\r\n\r\n")
            except (ConnectionError, OSError) as e:
                log.warning("upstream error on %s %s: %s", self.command, self.path, e)
                try:
                    self._refuse(502, "ollama unreachable")
                except OSError:
                    pass
            finally:
                conn.close()

        do_GET = do_POST = _proxy

        def do_DELETE(self):
            self._proxy()

        do_PUT = do_HEAD = do_PATCH = do_DELETE

    return Handler


def serve(listen_port: int = 11435, upstream: str = "127.0.0.1:11434") -> ThreadingHTTPServer:
    host, port = upstream.rsplit(":", 1)
    server = ThreadingHTTPServer(("127.0.0.1", listen_port), make_handler(host, int(port)))
    server.daemon_threads = True
    log.info("ollama-guard on 127.0.0.1:%s -> %s", listen_port, upstream)
    return server
