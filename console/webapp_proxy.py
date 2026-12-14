"""Reverse proxy for the Hermes Webapp (the browser Desktop that hermes-box's gateway serves on 127.0.0.1:9120).

The console serves it under /hermes/ on its own origin, so the Hermes tab can show it in a frame and the phone
needs only the console's Tailscale address. The console's own guards (localhost Host, or the laptop owner's
Tailscale login) run first; the Webapp's own sign-in still applies behind them.

- X-Forwarded-Prefix: /hermes makes the Webapp build its links, cookies and redirects under /hermes.
- The Webapp forbids every frame (CSP frame-ancestors 'none'); here only its own origin may frame it ('self').
- WebSockets (the chat) are tunnelled as raw bytes after the upgrade. Their Origin must be one of the console's
  own; it is then rewritten to the upstream's, which the Webapp's DNS-rebinding guard expects.
"""
from __future__ import annotations

import http.client
import logging
import os
import re
import socket
import threading
import urllib.parse

UPSTREAM_HOST = os.environ.get("HERMES_WEBAPP_HOST", "127.0.0.1")
UPSTREAM_PORT = int(os.environ.get("HERMES_WEBAPP_PORT", "9120"))
PREFIX = "/hermes"
UPSTREAM = f"{UPSTREAM_HOST}:{UPSTREAM_PORT}"
log = logging.getLogger("console")

# Hop-by-hop headers (RFC 9110 7.6.1) and the ones rewritten here.
_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer",
        "transfer-encoding", "upgrade", "host", "x-forwarded-prefix", "x-forwarded-host", "x-forwarded-proto",
        "x-forwarded-for", "tailscale-user-login", "tailscale-user-name", "tailscale-user-profile-pic",
        "x-console-key"}
_RESP_DROP = {"connection", "keep-alive", "transfer-encoding", "x-frame-options", "content-length"}


def is_webapp_path(path: str) -> bool:
    return path == PREFIX or path.startswith(PREFIX + "/")


def upstream_path(path: str) -> str:
    rest = path[len(PREFIX):]
    return rest if rest.startswith("/") else "/" + rest


def frame_policy(csp: str) -> str:
    """The Webapp's CSP with frame-ancestors 'self' instead of 'none' (added when missing)."""
    if re.search(r"frame-ancestors[^;]*", csp):
        return re.sub(r"frame-ancestors[^;]*", "frame-ancestors 'self'", csp)
    return (csp.rstrip("; ") + "; " if csp.strip() else "") + "frame-ancestors 'self'"


def first_cookies(header: str) -> str:
    """The Cookie header with each name only once, the first one kept.

    Cookies ignore ports, so a browser that ever opened the Webapp directly (127.0.0.1:9120, or a separate
    Serve address for it) also holds same-named cookies with Path=/ for this host. It sends the /hermes ones first
    (longer path), but the Webapp keeps the LAST of duplicate names, so stale ones would win and every
    sign-in would bounce back to the sign-in page."""
    seen, out = set(), []
    for part in header.split(";"):
        name = part.split("=", 1)[0].strip()
        if name and name not in seen:
            seen.add(name)
            out.append(part.strip())
    return "; ".join(out)


def request_headers(handler, scheme: str) -> dict[str, str]:
    out = {k: v for k, v in handler.headers.items() if k.lower() not in _HOP}
    cookies = [v for k, v in handler.headers.items() if k.lower() == "cookie"]
    for k in [k for k in out if k.lower() == "cookie"]:
        del out[k]
    if cookies:
        out["Cookie"] = first_cookies("; ".join(cookies))
    out["Host"] = UPSTREAM
    out["X-Forwarded-Prefix"] = PREFIX
    out["X-Forwarded-Proto"] = scheme
    return out


def proxy_http(handler, scheme: str) -> None:
    """Forward one HTTP request and stream the response back (no buffering, so event streams work)."""
    length = int(handler.headers.get("Content-Length") or 0)
    body = handler.rfile.read(length) if length else None
    conn = http.client.HTTPConnection(UPSTREAM_HOST, UPSTREAM_PORT, timeout=300)
    try:
        conn.request(handler.command, upstream_path(handler.path), body=body,
                     headers=request_headers(handler, scheme))
        resp = conn.getresponse()
    except OSError:
        conn.close()
        handler.send_error(502, "Hermes Webapp unreachable (is hermes-box running?)")
        return
    try:
        handler.send_response(resp.status, resp.reason)
        for k, v in resp.getheaders():
            lk = k.lower()
            if lk in _RESP_DROP:
                continue
            if lk == "content-security-policy":
                v = frame_policy(v)
            handler.send_header(k, v)
        handler.send_header("Connection", "close")
        handler.end_headers()
        if handler.command != "HEAD":
            while chunk := resp.read1(65536):
                handler.wfile.write(chunk)
                handler.wfile.flush()
    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
        pass
    finally:
        conn.close()
        handler.close_connection = True


def proxy_websocket(handler, own_hosts: set[str]) -> None:
    """Tunnel a WebSocket upgrade to the Webapp. Only pages on the console's own origins may open one."""
    origin = handler.headers.get("Origin", "")
    if origin and urllib.parse.urlparse(origin).netloc not in own_hosts:
        log.warning("webapp websocket refused: origin %s", origin)
        handler.send_error(403, "cross-origin WebSocket refused")
        return
    try:
        up = socket.create_connection((UPSTREAM_HOST, UPSTREAM_PORT), timeout=10)
    except OSError:
        handler.send_error(502, "Hermes Webapp unreachable (is hermes-box running?)")
        return
    up.settimeout(None)
    headers = request_headers(handler, "http")
    headers["Connection"] = "Upgrade"
    headers["Upgrade"] = handler.headers.get("Upgrade", "websocket")
    if origin:
        headers["Origin"] = f"http://{UPSTREAM}"
    head = f"{handler.command} {upstream_path(handler.path)} HTTP/1.1\r\n"
    head += "".join(f"{k}: {v}\r\n" for k, v in headers.items()) + "\r\n"
    up.sendall(head.encode("latin-1"))
    log.info("webapp websocket %s opened (origin %s)", upstream_path(handler.path).split("?")[0], origin or "-")
    client = handler.connection
    client.settimeout(None)
    handler.wfile.flush()

    def pump(src: socket.socket, dst: socket.socket) -> None:
        try:
            while data := src.recv(65536):
                dst.sendall(data)
        except OSError:
            pass
        finally:
            for s in (src, dst):
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    t = threading.Thread(target=pump, args=(up, client), daemon=True)
    t.start()
    pump(client, up)
    t.join(timeout=5)
    up.close()
    handler.close_connection = True
