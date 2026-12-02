"""hermes-delegate: an MCP server that lets Claude hand tasks to the local Hermes Agent.

Run:  .venv\\Scripts\\python.exe server.py
Config comes from .env (see .env.example). Every request except GET /health needs
the header  Authorization: Bearer <DELEGATE_TOKEN>.
"""
from __future__ import annotations

import asyncio
import ctypes
import hmac
import json
import logging
import os
import sys
import threading
import time
from pathlib import Path

import uvicorn
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings

from jobs import Job, JobRunner
from warm import KeepWarm

ROOT = Path(__file__).resolve().parent
(ROOT / "logs").mkdir(exist_ok=True)
if sys.stdout is None or sys.stderr is None:   # started by pythonw (autostart): no console to write to
    sys.stdout = sys.stderr = open(ROOT / "logs" / "console.log", "a", encoding="utf-8", buffering=1)


def load_env(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and not key.startswith("#"):
            os.environ.setdefault(key.strip(), value.strip().strip('"'))


load_env(ROOT / ".env")
TOKEN = os.environ.get("DELEGATE_TOKEN", "")
PORT = int(os.environ.get("DELEGATE_PORT", "8765"))
HERMES_HOME = os.environ.get("HERMES_HOME", r"C:\src\hermes-agent")
HERMES_BIN = os.environ.get("HERMES_BIN", str(Path(HERMES_HOME) / "bin" / "hermes.exe"))
RUN_BUDGET = int(os.environ.get("DELEGATE_RUN_BUDGET_S", "900"))
MODEL = os.environ.get("DELEGATE_MODEL", "qwen3.6-agent")   # Hermes's model.default; kept loaded by warm.py
MAX_WAIT = 55   # seconds one tool call may block; longer waits risk the client's tool timeout

(ROOT / "logs").mkdir(exist_ok=True)
logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    handlers=[logging.FileHandler(ROOT / "logs" / "server.log", encoding="utf-8"), logging.StreamHandler()])
log = logging.getLogger("delegate")

INSTRUCTIONS = """\
Hermes is a slower, cheaper research agent running on the user's laptop (a local ~35B model, Qwen 3.6)
with web search and page reading only: no files, no terminal, no access to the user's accounts or connectors.
The user set this up to save Claude usage. Delegate when the task is self-contained web research that would
otherwise cost you many searches or long page reads: comparing products/options, collecting facts or prices
from several sources, summarizing long articles or docs at a URL, checking current versions or news.
Don't delegate: quick questions you can answer directly, tasks needing careful judgment, writing quality,
coding, or anything that needs the user's files, accounts or your other connectors. If the user explicitly asks
to use Hermes, delegate. A task usually takes 1-5 minutes. Write the task as a complete brief (goal, scope,
what to return); Hermes sees nothing of the conversation. Its answers can contain mistakes: spot-check
anything important before relying on it, and tell the user the answer came from Hermes."""

mcp = MCPServer(name="hermes-delegate", instructions=INSTRUCTIONS)
runner = JobRunner(ROOT / "data", HERMES_BIN, HERMES_HOME, run_budget_s=RUN_BUDGET)


def _view(job: Job, max_chars: int) -> dict:
    out = {"task_id": job.id, "status": job.status, "elapsed_s": job.elapsed()}
    if job.status == "queued":
        out["queue_position"] = runner.queue_position(job.id)
    if job.status in ("queued", "running"):
        out["next_step"] = "Not finished yet. Call get_task_result with this task_id to keep waiting."
        out["progress"] = job.tools_used[-3:]
    if job.result:
        text = job.result
        if len(text) > max_chars:
            text = text[:max_chars] + f"\n[truncated: {len(job.result)} chars total; call get_task_result with a larger max_chars]"
        out["result"] = text
        out["tools_used"] = job.tools_used
    if job.error:
        out["error"] = job.error
    return out


def _counted(job: Job, out: dict, extra_chars: int = 0) -> dict:
    """Record how much text this exchange cost Claude (for usage.py), then return the reply."""
    runner.count_claude_chars(job, len(json.dumps(out, ensure_ascii=False)) + extra_chars)
    return out


async def _wait(job: Job, wait_seconds: int) -> None:
    deadline = time.monotonic() + max(0, min(wait_seconds, MAX_WAIT))
    while job.status in ("queued", "running") and time.monotonic() < deadline:
        await asyncio.sleep(1)


@mcp.tool(description=(
    "Hand a self-contained web-research task to Hermes, the user's local research agent (see server instructions "
    "for when to use it). Returns the result if it finishes within wait_seconds, otherwise a task_id to pass to "
    "get_task_result."))
async def delegate_task(task: str, wait_seconds: int = 50, max_chars: int = 8000) -> dict:
    if not task.strip():
        return {"error": "task is empty"}
    job = runner.submit(task.strip())
    await _wait(job, wait_seconds)
    return _counted(job, _view(job, max_chars), extra_chars=len(task))


@mcp.tool(description="Wait up to wait_seconds (max 55) for a delegated task and return its status or result.")
async def get_task_result(task_id: str, wait_seconds: int = 50, max_chars: int = 8000) -> dict:
    job = runner.get(task_id)
    if job is None:
        return {"error": f"no task with id {task_id}"}
    await _wait(job, wait_seconds)
    return _counted(job, _view(job, max_chars))


@mcp.tool(description="List the most recent delegated tasks with their status (no results).")
async def list_tasks(limit: int = 10) -> list[dict]:
    return [{"task_id": j.id, "status": j.status, "elapsed_s": j.elapsed(), "task": j.task[:100]}
            for j in runner.recent(max(1, min(limit, 50)))]


@mcp.tool(description="Cancel a queued or running delegated task.")
async def cancel_task(task_id: str) -> dict:
    job = runner.cancel(task_id)
    return {"error": f"no task with id {task_id}"} if job is None else {"task_id": job.id, "status": job.status}


# ---------------------------------------------------------------- auth

class BearerAuth:
    """Rejects every HTTP request without the right bearer token (GET /health excepted)."""

    def __init__(self, app, token: str):
        self.app, self.expected = app, f"Bearer {token}".encode()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        if scope["path"] == "/health" and scope["method"] == "GET":
            return await self._reply(send, 200, {"ok": True})
        given = dict(scope.get("headers") or []).get(b"authorization", b"")
        if not hmac.compare_digest(given, self.expected):
            return await self._reply(send, 401, {"error": "unauthorized"})
        return await self.app(scope, receive, send)

    @staticmethod
    async def _reply(send, status: int, body: dict):
        data = json.dumps(body).encode()
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(data)).encode())]})
        await send({"type": "http.response.body", "body": data})


# ---------------------------------------------------------------- keep awake

def keep_awake_while_plugged_in() -> None:
    """Stop Windows from sleeping while this server runs on AC power. No system setting is changed:
    the request ends when the server stops or the laptop goes on battery."""
    if sys.platform != "win32":
        return
    ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001

    class PowerStatus(ctypes.Structure):
        _fields_ = [("ACLineStatus", ctypes.c_byte), ("BatteryFlag", ctypes.c_byte),
                    ("BatteryLifePercent", ctypes.c_byte), ("SystemStatusFlag", ctypes.c_byte),
                    ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]

    def loop():
        status, holding = PowerStatus(), None
        while True:
            ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status))
            on_ac = status.ACLineStatus == 1
            if on_ac != holding:
                flags = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on_ac else 0)
                ctypes.windll.kernel32.SetThreadExecutionState(flags)
                log.info("keep-awake %s", "on (plugged in)" if on_ac else "off (on battery)")
                holding = on_ac
            time.sleep(60)

    threading.Thread(target=loop, name="keep-awake", daemon=True).start()


def build_app():
    app = mcp.streamable_http_app(
        stateless_http=True, json_response=True,
        # Host checks guard unauthenticated local servers against DNS rebinding; every request here needs
        # the bearer token, and the public Host header is the tunnel's name, so the check is off.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))
    return BearerAuth(app, TOKEN)


if __name__ == "__main__":
    if len(TOKEN) < 32:
        sys.exit("DELEGATE_TOKEN in .env is missing or shorter than 32 characters. Run new-token.ps1.")
    keep_awake_while_plugged_in()
    KeepWarm(ROOT / "data" / "warm.json", MODEL).start()
    log.info("hermes-delegate on http://127.0.0.1:%s/mcp (hermes: %s)", PORT, HERMES_BIN)
    uvicorn.run(build_app(), host="127.0.0.1", port=PORT, log_level="warning")
