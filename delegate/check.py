"""Talk to the running server like claude.ai does: list tools, optionally run a task.

    .venv\\Scripts\\python.exe check.py                       # local, list tools
    .venv\\Scripts\\python.exe check.py --task "..."          # run a task and poll until done
    .venv\\Scripts\\python.exe check.py --task "..." --backend local   # auto (default) | blablador | local
    .venv\\Scripts\\python.exe check.py --url https://<name>.ts.net/mcp
"""
import argparse
import asyncio
import json
import os
import sys
import time

from mcp import ClientSession
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")   # answers contain characters like → that a Windows console's cp1252 can't print

for _line in (Path(__file__).resolve().parent / ".env").read_text(encoding="utf-8").splitlines():
    _key, _sep, _value = _line.strip().partition("=")
    if _sep and not _key.startswith("#"):
        os.environ.setdefault(_key.strip(), _value.strip().strip('"'))


def payload(result):
    structured = getattr(result, "structured_content", None) or getattr(result, "structuredContent", None)
    if structured:
        return structured.get("result", structured) if isinstance(structured, dict) and len(structured) == 1 else structured
    return json.loads(result.content[0].text) if result.content else {}


async def main(url: str, task: str | None, backend: str) -> None:
    client = create_mcp_http_client(headers={"Authorization": f"Bearer {os.environ['DELEGATE_TOKEN']}"})
    async with client, streamable_http_client(url, http_client=client) as streams:
        read, write, *_ = streams
        async with ClientSession(read, write) as session:
            info = await session.initialize()
            print("server:", info.server_info.name, "| instructions:", len(info.instructions or ""), "chars")
            tools = (await session.list_tools()).tools
            print("tools:", ", ".join(t.name for t in tools))
            if not task:
                return
            t0 = time.time()
            out = payload(await session.call_tool("delegate_task", {"task": task, "backend": backend}))
            while out.get("status") in ("queued", "running"):
                print(f"  {time.time() - t0:5.0f}s {out['status']} {out.get('progress', '')}")
                out = payload(await session.call_tool("get_task_result", {"task_id": out["task_id"]}))
            print(json.dumps(out, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--url", default=f"http://127.0.0.1:{os.environ.get('DELEGATE_PORT', '8765')}/mcp")
    p.add_argument("--task")
    p.add_argument("--backend", default="auto", choices=["auto", "blablador", "local"])
    args = p.parse_args()
    asyncio.run(main(args.url, args.task, args.backend))
