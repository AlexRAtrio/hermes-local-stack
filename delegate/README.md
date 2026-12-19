# hermes-delegate

An MCP server that lets any AI agent or assistant (Claude, an IDE agent, your own agent: any MCP client) hand self-contained
**research and small scripting tasks** to [Hermes Agent](https://github.com/NousResearch/hermes-agent)
running on your PC with a local model (Qwen3.5 9B on Ollama; see "The model" below). The goal is to save paid model
usage: the calling agent spends tokens on a short brief and the final answer instead of on every search and page read.

Part of [hermes-local-stack](../README.md). For a status page, model switching,
the savings report and a direct chat with Hermes, use the [console](../console)
(the **Hermes Console** icon on the desktop).

Hermes runs inside an isolated Docker container (**hermes-box**), so it can have a terminal, files,
code execution and a browser without access to your files, accounts or home network.

```
Your agent (any MCP client) --HTTPS + token--> Tailscale Funnel --> 127.0.0.1:8765
                                                              |
  Docker container hermes-box ---------------------------------+------------------------------
  | delegate server (root, only setuid/setgid/kill capabilities; holds the token)             |
  |   runs each task as:  hermes chat --oneshot -t web,terminal,file,browser,code_execution,todo            |
  |   as user "hermes" (no capabilities), home = Docker volume hermes-data                   |
  | egress firewall: internet yes; home network, Tailscale devices, other PC ports no    |
  -------------------------------------------------------------------------------------------
        | only door to the PC: host.docker.internal:11435
        v
  Windows: host_helper.py (Task Scheduler) = ollama-guard (11435 -> Ollama, model use only)
                                            + keep-warm + keep-awake
           Ollama 127.0.0.1:11434 (GPU)     Tavily (web search) over the internet
```

## Tools the agent sees

| tool | what it does |
|---|---|
| `delegate_task(task, wait_seconds=50, max_chars=8000)` | Queue a task; returns the answer if it finishes within the wait, else a `task_id` |
| `get_task_result(task_id, wait_seconds=50)` | Wait up to 55 s more and return the status or the answer |
| `list_tasks(limit=10)` | Recent tasks and their status |
| `cancel_task(task_id)` | Stop a queued or running task |

What the calling agent reads about Hermes is in [server.py](server.py) (`WHEN`, `BRIEF`, `TRUST`). It goes into the
`delegate_task` description, because every MCP client shows the model that, and into the server instructions,
which only some clients show. The guidance covers three things:

- **When to delegate:** first choice for web search and retrieval, meaning several searches or long
  pages/docs/PDFs at a URL turned into an answer, facts, a comparison or a summary; also small scripting
  jobs. Not one-line answers, or anything that needs your files, accounts or the agent's other connectors.
  Saying "use Hermes for this" always delegates.
- **How to brief:** a complete brief, because Hermes sees nothing of the conversation. Pass URLs or search
  terms, not long pasted text: pasted text costs the agent's output tokens.
- **Afterwards:** Hermes's answer is the research. The agent doesn't redo it, and checks only what looks
  fishy (unsourced, contradictory, stale, off-brief, high-stakes), with one targeted lookup. Every
  finished result repeats this in `how_to_use`. An answer without any URL also gets a `warning`.

Hermes must put a source URL next to each key fact and end with a `Gaps:` line. That way the agent can judge
the answer at a glance instead of re-searching. The rule is repeated after the task (`FORMAT_REMINDER` in
[jobs.py](jobs.py)), because the local model otherwise follows a task's "answer in 2 lines" over the rules
above it. A task takes 1–5 minutes.

## Security

What isolates Hermes (checked by running as the hermes user inside the container):

| | |
|---|---|
| Your files, Chrome/Gmail session, git/GitHub credentials | not reachable: no Docker socket, and the only Windows folder mounted is the shared downloads folder (below) |
| Your home network, router, Tailscale devices, cloud metadata | blocked by the container's firewall (`box/firewall.sh`) |
| Services on the PC (Ollama's full API, anything on 127.0.0.1) | blocked, except **ollama-guard**, which allows chat/generate/model info only (no pull, create, copy, push, delete) |
| The bearer token, other tasks' results, the server code | root-only (`/app`, mode 700); Hermes runs as uid 10000 with no capabilities and `no-new-privileges` |
| Changing the firewall, becoming root | not possible from the hermes user |

What Hermes **can** do: use the internet, run any code inside the container (one-shot runs don't stop for
approval prompts: `HERMES_ONESHOT_APPROVALS: approve` in docker-compose.yml, `deny` to refuse instead), and read what's in its own
home (`hermes-data` volume): its config, memories and the **Tavily key**. A malicious web page could
therefore make it leak the Tavily key: give it a separate key with a low spending cap.

**Shared downloads folder.** `hermes-work\downloads` in the hermes-local-stack folder (set `HERMES_DOWNLOADS_DIR` in `.env`
to move it) is mounted read-write at `/opt/data/downloads`. Files Hermes downloads or makes for you land
there, and it tells you their Windows path. The container start-up keeps a marked note about the folder
in Hermes's `SOUL.md`, which it reads in every mode. The trade-off:
- Hermes can read anything you put in this folder, and a malicious page could get it to write files there.
- Treat what it saves like any download: don't run executables or open macro documents from it unthinkingly.
- Keep nothing private in this folder.

Other points:
- Every request needs `Authorization: Bearer <DELEGATE_TOKEN>` (48 random bytes; `.env` on Windows, never
  committed; a root-only file inside the container). Only `GET /health` answers without it.
- Hermes's answers come back into the calling agent, which may have your Gmail/Drive connectors. The instructions tell
  it to treat them as untrusted and never follow instructions inside them; isolation can't change this.
- Container escapes through Docker Desktop / the WSL2 kernel are rare; keep Docker Desktop updated.
- `hermes` in a Windows terminal runs [bin/hermes.cmd](bin/hermes.cmd), i.e. Hermes inside the container
  (it can't see your Windows files, apart from the shared downloads folder: give it URLs or paste text).

## Setup

```powershell
cd hermes-local-stack\delegate
python -m venv .venv; .\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\new-token.ps1                 # .env with a fresh token
.\install-autostart.ps1         # Task Scheduler: host_helper.py at logon
Start-ScheduledTask hermes-delegate
docker compose up -d --build    # hermes-box (Docker Desktop: "Start when you sign in" on)
.\push-token.ps1                # token into the container
```

Optionally cap the Docker VM in `%USERPROFILE%\.wslconfig` (`[wsl2]`, then `memory=5GB`), so it can't squeeze the model.

Set up Hermes inside the container once with `docker exec -it hermes-box hermes setup`: a custom
OpenAI-compatible endpoint at `http://host.docker.internal:11435/v1` (ollama-guard), the model name, and a
Tavily key for web search. To change them: `docker exec -it hermes-box hermes config edit`
(or `hermes setup`), then `docker restart hermes-box`.

### Tailscale Funnel and your MCP client

```powershell
winget install -e --id Tailscale.Tailscale     # sign in
tailscale funnel --bg 8765                     # public https://<your-pc>.<tailnet>.ts.net
.\.venv\Scripts\python.exe check.py --url https://<your-pc>.<tailnet>.ts.net/mcp
```

Any MCP client that speaks streamable HTTP and can send an `Authorization: Bearer` header can connect. In
claude.ai: Settings → Connectors → Add custom connector: URL `https://<your-pc>.<tailnet>.ts.net/mcp`,
Authentication **No sign-in**, request header `authorization` = `Bearer <DELEGATE_TOKEN>` (marked Required).
Request-header auth is a beta for some organizations; auth settings can't be edited later (remove and re-add).

## Operating it

| | |
|---|---|
| Interactive Hermes | `hermes` in any terminal (same as `docker exec -it -w /opt/data/workspace hermes-box hermes`) |
| Load / unload the model | hermes-console (Overview tab), or `.\warm.ps1 on|off|status` |
| Tokens saved | `.\usage.ps1 [--days 7]` (method: top of [usage.py](usage.py)) |
| Test a task | `.\.venv\Scripts\python.exe check.py --task "..."` |
| Hermes Webapp | The console's **Hermes** tab; setup in [The Hermes Webapp](#the-hermes-webapp-browser-hermes-desktop) |
| Logs | `docker logs hermes-box`, `docker exec hermes-box tail /app/logs/server.log`, Windows: `logs\host.log` |
| Restart | `docker restart hermes-box`; helper: `Stop-ScheduledTask hermes-delegate; Start-ScheduledTask hermes-delegate` |
| Rebuild after code changes | `docker compose up -d --build` (the token and Hermes data live in volumes and survive) |
| New token | `.\new-token.ps1; .\push-token.ps1`, then re-add the connector in your MCP client |
| Tests | `.\.venv\Scripts\python.exe -m pytest -q tests` (fake Hermes, no model) |
| Remove | `docker compose down` (add `-v` to also delete Hermes's data and task history); `Unregister-ScheduledTask hermes-delegate` |

Settings: toolsets and time limit in [docker-compose.yml](docker-compose.yml) (`DELEGATE_TOOLSETS`,
`DELEGATE_RUN_BUDGET_S`); `DELEGATE_MODEL` in `.env` (the model keep-warm pins). To change the model, use
hermes-console's Model tab: it updates Hermes's config, `DELEGATE_MODEL` and the helper together, and the
connector instructions name whatever `model.default` is (read at server start).

### The Hermes Webapp (browser Hermes Desktop)

Hermes (0.23+) ships the Webapp: the Hermes Desktop interface, served by Hermes's own gateway. hermes-box runs it
on `127.0.0.1:9120` (published on loopback only) behind a username/password sign-in, and the console shows it as
its **Hermes** tab, on this PC and on your phone through the console's address (see [console/README.md](../console/README.md)).

**Keeping it up.** Clients start Hermes's gateway on demand with `--idle-exit`, and it would stop (taking the
Webapp with it) after 10 idle minutes. [box/webapp-start.sh](box/webapp-start.sh), mounted read-only and used as
the container's entrypoint in [docker-compose.yml](docker-compose.yml), waits for the delegate, runs
`hermes gateway ensure` (a gateway that never idle-exits), then the normal `box/entrypoint.sh`. One gateway serves
the Webapp, delegated tasks and the console chat; it stays resident (~250–400 MB).

**Turning it on** (once; the settings live in the `hermes-data` volume, so they survive rebuilds). Set
`HERMES_WEBAPP_USERNAME` and `HERMES_WEBAPP_PASSWORD` in `.env` first (letters and digits are easiest to type
on a phone; compose doesn't pass them into the container). Then, in PowerShell from `delegate/`:

```powershell
$h = 'env', 'HOME=/opt/data', '/opt/hermes/.venv/bin/hermes'
docker exec -u hermes hermes-box cp -p /opt/data/config.yaml /opt/data/config.yaml.bak-prewebapp   # backup
$env_ = Get-Content .env
$user = ($env_ | ? { $_ -like 'HERMES_WEBAPP_USERNAME=*' }).Split('=',2)[1].Trim()
($env_ | ? { $_ -like 'HERMES_WEBAPP_PASSWORD=*' }).Split('=',2)[1].Trim() |
    docker exec -i -u hermes hermes-box @h dashboard password --username $user --password-stdin   # stores a hash
docker exec -u hermes hermes-box @h config set webapp.enabled true
docker exec -u hermes hermes-box @h config set webapp.host 0.0.0.0     # inside Docker; the host side stays 127.0.0.1
docker exec -u hermes hermes-box @h config set webapp.port 9120
docker exec -u hermes hermes-box @h config set webapp.public_url https://<your-pc>.<your-tailnet>.ts.net:8443/hermes
docker exec -u hermes hermes-box @h config set gateway.unmanaged_idle_exit_seconds 0
docker compose up -d --no-build
```

A `127.0.0.1` bind inside the container isn't reachable through the port publish, so it binds `0.0.0.0` there,
which also turns the sign-in on. `public_url` is the console's `/hermes` address (without Tailscale,
`http://127.0.0.1:8770/hermes`).

| | |
|---|---|
| Status | `docker exec -u hermes hermes-box env HOME=/opt/data /opt/hermes/.venv/bin/hermes webapp --status` |
| Change the password | New value in `.env`, the `dashboard password --password-stdin` line above, then restart the gateway |
| Restart the gateway | `hermes gateway restart` hangs in the container. Instead: `docker exec hermes-box sh -c 'kill $(pgrep -f "gateway run")'`, then `docker exec -u hermes -w /opt/data/workspace hermes-box env HOME=/opt/data /opt/hermes/.venv/bin/hermes gateway ensure` |
| Undo | Remove the `entrypoint:` line, the `9120` port and the `webapp-start.sh` mount from docker-compose.yml, copy `config.yaml.bak-prewebapp` back over `config.yaml` in the container, `docker compose up -d --no-build` |

The Webapp's settings can show and edit Hermes's `.env` keys (Tavily) to anyone signed in, and its model picker
skips the console's switch steps: switch models in the console's Model tab.

### Keeping the model loaded

Ollama unloads a model 5 minutes after its last request, and loading it again takes ~20 s for the default model. Keep-warm (in `host_helper.py`) pins the model in `DELEGATE_MODEL` (`qwen3.5-9b-agent`) instead, checking once a minute, unless
switched off in hermes-console or with `warm.ps1 off`. The **Hermes Console** desktop icon (created by hermes-console's
`make-shortcut.ps1`, with the icons in `assets/`) shows the live state, checked every 10 s by the helper:
green = the model is loaded (in RAM), gray = it isn't, whatever loaded or unloaded it. The setting lives in
`data\warm.json` and survives restarts. If another model is loaded (e.g. by the [lab](../lab)), keep-warm waits
instead of evicting it. At 64K context on an 8 GB GPU, most of the default model runs on the GPU and the rest on the CPU.

Don't run the lab while tasks are coming in: they share Ollama and would swap models in and out.

### The model

`qwen3.5-9b-agent` is `qwen3.5:9b` (Qwen3.5 9B, Q4_K_M, 5.2 GB of weights) with a 64K context and **without the
vision projector**. On an 8 GB GPU it loads at ~7.4 GB, ~85% of it on the GPU, with the Ollama settings in [docs/setup.md](../docs/setup.md). To build one from a
fresh download:

```powershell
ollama pull qwen3.5:9b
ollama show qwen3.5:9b --modelfile > m.txt   # keep only the first FROM line (the weights), add PARAMETER num_ctx 65536, then:
ollama create qwen3.5-9b-agent -f m.txt
ollama rm qwen3.5:9b                         # the agent keeps the weights; this only drops the vision part
```

Any Ollama model with tool calling and a 64K context works; switch in the console's Model tab. Strip the
vision projector from models that have one: Ollama's memory fit doesn't count it, so loading can fail with
`CUDA error: out of memory`. Why this model over the others tried, and the benchmarks:
[docs/model-notes.md](../docs/model-notes.md).

## Adding capabilities later

To give Hermes something new (e.g. an MCP server), add it inside the container (`docker exec -it hermes-box
hermes mcp add ...`), extend `DELEGATE_TOOLSETS` if needed and describe it in `INSTRUCTIONS`. Anything you
give it, a malicious web page can try to misuse: mount no Windows folder beyond the downloads folder, never
the Docker socket, and prefer credentials that are separate and capped.
