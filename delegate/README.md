# hermes-delegate

An MCP server that lets Claude (on your phone, another computer, claude.ai) hand
self-contained **web-research tasks** to [Hermes Agent](../hermes-agent/NOTES.md) running
on this laptop with a local model (Qwen 3.6 35B-A3B on Ollama). The goal is to save Claude
usage: Claude spends tokens on a short brief and the final answer instead of on every
search and page read.

```
Claude (any device) ──HTTPS + secret token──▶ Tailscale Funnel ──▶ 127.0.0.1:8765 (this server)
                                                                     │  one task at a time
                                                                     ▼
                                                 hermes chat --oneshot -t web  ──▶  Ollama (qwen3.6-agent)
                                                                     │
                                                                     └──▶ Tavily (search + page reading)
```

## Tools Claude sees

| tool | what it does |
|---|---|
| `delegate_task(task, wait_seconds=50, max_chars=8000)` | Queue a task; returns the answer if it finishes within the wait, else a `task_id` |
| `get_task_result(task_id, wait_seconds=50)` | Wait up to 55 s more and return the status or the answer |
| `list_tasks(limit=10)` | Recent tasks and their status |
| `cancel_task(task_id)` | Stop a queued or running task |

The server's instructions (in [server.py](server.py), `INSTRUCTIONS`) tell Claude **when** to delegate:
web research that would take it many searches or long page reads (comparisons, prices, facts from
several sources, summarizing a long page, current versions or news). Not quick questions, careful
judgment, writing, coding, or anything that needs your files, accounts or Claude's other connectors.
Saying "use Hermes for this" in your message always delegates. Edit that text to tune the trade-off.

Typical task: 1–5 minutes. Claude waits about 50 s per call, so expect it to check back once or twice,
or to give you a task ID to ask about later ("check Hermes task 3f2a...").

## Security

- **Hermes runs with the `web` toolset only** (`web_search`, `web_extract`). Hermes's file and browser
  tools can reach anything your Windows user can, so they're off: a malicious web page can't make it
  read or send your files. Each run also skips Hermes's memory and persona files (`--ignore-rules`).
- Every request needs `Authorization: Bearer <DELEGATE_TOKEN>` (48 random bytes, in `.env`, never
  committed). Only `GET /health` answers without it, and it reveals nothing.
- The server listens on 127.0.0.1 only; Tailscale Funnel is the one way in from outside.
- Anyone with the token can spend your Tavily quota and laptop time, nothing more. If it leaks:
  run `new-token.ps1`, restart the task, update the connector in claude.ai.
- Results are written by a local model and can be wrong; the instructions tell Claude to say the answer
  came from Hermes and to spot-check what matters.

## Setup (already done on this laptop, except the Tailscale + claude.ai steps)

```powershell
cd C:\src\hermes-delegate
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\new-token.ps1                      # writes .env with a fresh token
.\install-autostart.ps1              # Task Scheduler: start at logon, restart on crash
Start-ScheduledTask hermes-delegate
```

Ollama already starts at logon (its own startup shortcut). While the server runs on AC power it
asks Windows not to sleep (no setting is changed; it stops when unplugged or when the server stops).
**Closing the lid can still sleep the laptop** depending on Windows' lid setting.

### Expose it with Tailscale Funnel (free, fixed address)

1. Install Tailscale and sign in (free personal plan):
   ```powershell
   winget install -e --id Tailscale.Tailscale
   ```
2. Turn on Funnel for this machine and point it at the server:
   ```powershell
   tailscale funnel --bg 8765
   ```
   The first time it prints a link to enable HTTPS and Funnel in the Tailscale admin page.
   It then shows the public address, `https://<laptop>.<tailnet>.ts.net`. Funnel is remembered
   across reboots.
3. Check from outside: `.\.venv\Scripts\python.exe check.py --url https://<laptop>.<tailnet>.ts.net/mcp`

### Add it to Claude

claude.ai → Settings → Connectors → Add custom connector:
- MCP server URL: `https://<laptop>.<tailnet>.ts.net/mcp`
- Authentication: **No sign-in**
- Request headers (may be under **Advanced**): header `authorization`, value
  `Bearer <DELEGATE_TOKEN from .env>` typed exactly like that (Claude adds no prefix), marked Required.

Request-header auth is a **beta available to some organizations only**. If the dialog has no
Request headers section, this server needs an OAuth sign-in instead (not built yet). Authentication
settings can't be edited after adding a connector: to change the token, remove and re-add it.

## Operating it

| | |
|---|---|
| Logs | `logs\server.log` (tasks, timings, tools used), `logs\console.log` |
| Task data | `data\jobs\<id>.json` (prompt, status, result) |
| Restart | `Stop-ScheduledTask hermes-delegate; Start-ScheduledTask hermes-delegate` |
| Test locally | `.\.venv\Scripts\python.exe check.py --task "..."` |
| Remove autostart | `Unregister-ScheduledTask hermes-delegate -Confirm:$false` |
| Tests | `.\.venv\Scripts\python.exe -m pytest -q tests` (fake Hermes, no model) |
| Tokens saved | `.\.venv\Scripts\python.exe usage.py [--days 7]` (how the estimate works: top of [usage.py](usage.py)) |

Settings in `.env`: `DELEGATE_PORT` (8765), `HERMES_HOME`, `DELEGATE_RUN_BUDGET_S` (900, hard time limit per task),
`DELEGATE_MODEL` (qwen3.6-agent, the model kept loaded).

### Keeping the model loaded

By default Ollama unloads a model 5 minutes after its last request, so a cold task first spends
~20 s loading ~18–22 GB into RAM/VRAM. The server pins `qwen3.6-agent` instead (keep_alive forever),
checking once a minute, so tasks start immediately. Switch it by hand:

```powershell
.\warm.ps1 off      # unload now and stop pinning (frees the RAM); tasks still work, loading on demand
.\warm.ps1 on       # pin again (loaded within a minute)
.\warm.ps1 status   # setting + what Ollama has loaded
```

Or click the **Hermes model** desktop shortcut (created by `make-shortcut.ps1`): it unloads the model
if it's loaded, otherwise loads it, and its icon is green while loaded, gray when not.

The setting is kept in `data\warm.json` and survives restarts. If another model is loaded
(e.g. you're using the local-llm lab), keep-warm waits instead of evicting it; Qwen comes back once
that model unloads. With 64K context the model runs about 82% on CPU (system RAM) and 18% on the
GPU, which is why it shows up as RAM use rather than only VRAM.

Don't run the local-llm lab or an interactive Hermes session while tasks are coming in: they share
Ollama, which would swap models in and out of memory and make everything slow.

## Adding capabilities later

To let Hermes reach something new (e.g. your work drive), connect it in Hermes as an MCP server
(`hermes mcp add ...`), add its toolset name to the `-t` list in `jobs.py`, and describe it in
`INSTRUCTIONS` so Claude knows when to use it. Consider what a malicious web page could make it do
with that access before enabling it for remote tasks.
