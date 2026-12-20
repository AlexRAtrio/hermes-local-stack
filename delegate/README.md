# hermes-delegate

An MCP server that lets Claude (on your phone, another computer, claude.ai) hand self-contained
**research and small scripting tasks** to [Hermes Agent](https://github.com/NousResearch/hermes-agent)
running on this laptop, on a local model (Qwen3.5 9B on Ollama; see "The model" below), on a free research model
service, Blablador, or on Claude through the Anthropic API (see "Where Hermes runs"). The goal is to save Claude
usage: Claude spends tokens on a short brief and the final answer instead of on every search and page read.

Part of [hermes-local-stack](../README.md). For a status page, model switching,
the savings report and a direct chat with Hermes, use the [console](../console)
(the **Hermes Console** icon on the desktop).

Hermes runs inside an isolated Docker container (**hermes-box**), so it can have a terminal, files,
code execution and a browser without access to your files, accounts or home network.

```
Claude (any device) --HTTPS + token--> Tailscale Funnel --> 127.0.0.1:8765
                                                              |
  Docker container hermes-box ---------------------------------+------------------------------
  | delegate server (root, only setuid/setgid/kill capabilities; holds the token)             |
  |   runs each task as:  hermes chat --oneshot -t web,terminal,file,browser,code_execution,todo            |
  |   as user "hermes" (no capabilities), home = Docker volume hermes-data                   |
  | blablador-guard 127.0.0.1:11436 (in the server process; holds the Blablador key)        |
  |   --> https://api.blablador.fz-juelich.de  (chat completions + model list only)          |
  | anthropic-guard 127.0.0.1:11437 (same; holds the Anthropic key and the spending limits) |
  |   --> https://api.anthropic.com  (messages + token counting only)                        |
  | egress firewall: internet yes; home network, Tailscale devices, other laptop ports no    |
  -------------------------------------------------------------------------------------------
        | only door to the laptop: host.docker.internal:11435
        v
  Windows: host_helper.py (Task Scheduler) = ollama-guard (11435 -> Ollama, model use only)
                                            + keep-warm + keep-awake
           Ollama 127.0.0.1:11434 (GPU)     Tavily (web search) over the internet
```

## Tools Claude sees

| tool | what it does |
|---|---|
| `delegate_task(task, wait_seconds=50, max_chars=8000)` | Queue a task on the selected backend; returns the answer if it finishes within the wait, else a `task_id`. Claude can't choose the backend |
| `get_task_result(task_id, wait_seconds=50)` | Wait up to 55 s more and return the status or the answer |
| `list_tasks(limit=10)` | Recent tasks, their status, backend and model |
| `cancel_task(task_id)` | Stop a queued or running task |

What Claude reads about Hermes is in [server.py](server.py) (`WHEN`, `BRIEF`, `TRUST`). It goes into the
`delegate_task` description, because every client shows Claude that, and into the server instructions,
which only some clients show. The guidance covers three things:

- **When to delegate:** first choice for web search and retrieval, meaning several searches or long
  pages/docs/PDFs at a URL turned into an answer, facts, a comparison or a summary; also small scripting
  jobs. Not one-line answers, or anything that needs your files, accounts or Claude's other connectors.
  Saying "use Hermes for this" always delegates.
- **How to brief:** a complete brief, because Hermes sees nothing of the conversation. Pass URLs or search
  terms, not long pasted text: pasted text costs Claude's output tokens.
- **Afterwards:** Hermes's answer is the research. Claude doesn't redo it, and checks only what looks
  fishy (unsourced, contradictory, stale, off-brief, high-stakes), with one targeted lookup. Every
  finished result repeats this in `how_to_use`. An answer without any URL also gets a `warning`.

Hermes must put a source URL next to each key fact and end with a `Gaps:` line. That way Claude can judge
the answer at a glance instead of re-searching. The rule is repeated after the task (`FORMAT_REMINDER` in
[jobs.py](jobs.py)), because the local model otherwise follows a task's "answer in 2 lines" over the rules
above it. A task takes 1–5 minutes.

## Security

What isolates Hermes (checked by running as the hermes user inside the container):

| | |
|---|---|
| Your files, Chrome/Gmail session, git/GitHub credentials | not reachable: no Docker socket, and the only Windows folder mounted is the shared downloads folder (below) |
| Your home network, router, Tailscale devices, cloud metadata | blocked by the container's firewall (`box/firewall.sh`) |
| Services on the laptop (Ollama's full API, anything on 127.0.0.1) | blocked, except **ollama-guard**, which allows chat/generate/model info only (no pull, create, copy, push, delete) |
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
- Hermes's answers come back into Claude, which may have your Gmail/Drive connectors. The instructions tell
  Claude to treat them as untrusted and never follow instructions inside them; isolation can't change this.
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

`%USERPROFILE%\.wslconfig` caps the Docker VM at 5 GB (`memory=5GB`), so it can't squeeze the model.

Set up Hermes inside the container once with `docker exec -it hermes-box hermes setup`: a custom
OpenAI-compatible endpoint at `http://host.docker.internal:11435/v1` (ollama-guard), the model name, and a
Tavily key for web search. To change them: `docker exec -it hermes-box hermes config edit`
(or `hermes setup`), then `docker restart hermes-box`.

### Tailscale Funnel and claude.ai

```powershell
winget install -e --id Tailscale.Tailscale     # sign in
tailscale funnel --bg 8765                     # public https://<laptop>.<tailnet>.ts.net
.\.venv\Scripts\python.exe check.py --url https://<laptop>.<tailnet>.ts.net/mcp
```

claude.ai → Settings → Connectors → Add custom connector: URL `https://<laptop>.<tailnet>.ts.net/mcp`,
Authentication **No sign-in**, request header `authorization` = `Bearer <DELEGATE_TOKEN>` (marked Required).
Request-header auth is a beta for some organizations; auth settings can't be edited later (remove and re-add).

## Operating it

| | |
|---|---|
| Interactive Hermes | `hermes` in any terminal (same as `docker exec -it -w /opt/data/workspace hermes-box hermes`) |
| Load / unload the model | hermes-console (Overview tab), or `.\warm.ps1 on|off|status` |
| Stop everything | hermes-console's **Stop everything and unload** (Overview): cancels all tasks, kills every Hermes process in hermes-box, unloads every model. See the console README |
| Tokens saved | `.\usage.ps1 [--days 7]` (method: top of [usage.py](usage.py)) |
| Test a task | `.\.venv\Scripts\python.exe check.py --task "..."` |
| Hermes Webapp | The console's **Hermes** tab; setup in [The Hermes Webapp](#the-hermes-webapp-browser-hermes-desktop) |
| Logs | `docker logs hermes-box`, `docker exec hermes-box tail /app/logs/server.log`, Windows: `logs\host.log` |
| Restart | `docker restart hermes-box`; helper: `Stop-ScheduledTask hermes-delegate; Start-ScheduledTask hermes-delegate` |
| Rebuild after code changes | `docker compose up -d --build` (the token and Hermes data live in volumes and survive) |
| New token | `.\new-token.ps1; .\push-token.ps1`, then re-add the claude.ai connector |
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
the Webapp, Claude's tasks and the console chat; it stays resident (~250–400 MB).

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

Ollama unloads a model 5 minutes after its last request, and loading it again takes ~20 s (~8.5 GB, mostly
into VRAM). Keep-warm (in `host_helper.py`) pins the model in `DELEGATE_MODEL` (`qwen3.5-9b-agent`) instead, checking once a minute, unless
switched off in hermes-console or with `warm.ps1 off`. The **Hermes Console** desktop icon (created by hermes-console's
`make-shortcut.ps1`, with the icons in `assets/`) shows the live state, checked every 10 s by the helper:
green = the model is loaded (in RAM), gray = it isn't, whatever loaded or unloaded it. The setting lives in
`data\warm.json` and survives restarts. If another model is loaded (e.g. the local-llm lab), keep-warm waits
instead of evicting it. At 64K context the model runs ~73% on the 8 GB GPU, 27% on the CPU.

Don't run the local-llm lab while tasks are coming in: they share Ollama and would swap models in and out.

### The model

`qwen3.5-9b-agent` is `qwen3.5:9b` (Qwen3.5 9B, Q4_K_M, 5.2 GB of weights) with a 64K context and **without the
vision projector**. Loaded it takes ~7.4 GB, ~85% of it on the 8 GB GPU (~8.5 GB and 73% before the
cache setting below). Only the text-only `-agent` models are kept (the plain vision ones were deleted). To build one from a
fresh download:

```powershell
ollama pull qwen3.5:9b
ollama show qwen3.5:9b --modelfile > m.txt   # keep only the first FROM line (the weights), add PARAMETER num_ctx 65536, then:
ollama create qwen3.5-9b-agent -f m.txt
ollama rm qwen3.5:9b                         # the agent keeps the weights; this only drops the vision part
```

Settings that keep the laptop usable while a model runs (13 Dec 2026):

- **`OLLAMA_KV_CACHE_TYPE=q8_0`** and **`OLLAMA_FLASH_ATTENTION=1`** (user environment variables; restart
  Ollama after changing them). The 64K context's cache takes about half the memory, so more of the model fits
  on the GPU: the 9B went from 27% to 15% on the CPU and from ~23 to ~31 tok/s, reading the 7.6K-token
  prompt in 5.8 s instead of 10 s. Qwen 4 Uncensored still loads and reads images (79/21 CPU/GPU).
- **CPU thread caps** (`num_thread`, set with `ollama create <m> --from <m>` or the API's `parameters`):
  4 on `qwen3.5-9b-agent`, 6 on `qwen4u-agent` and `qwen4u-vision`, so Windows keeps free cores. The 9B
  lost nothing; Qwen 4 writes ~21 tok/s instead of ~28. Rebuilding a model from a fresh download drops
  these; set them again.
- The display is part of the problem: the projector (HDMI) is driven by the RTX 4070, so anything on it
  waits while the model keeps that GPU busy. These settings shorten that, but can't remove it.

Strip the projector from any model with vision: Ollama's memory fit doesn't count it and its image buffers, so
loading can fail with `CUDA error: out of memory` even with `OLLAMA_GPU_OVERHEAD=2147483648` (2 GB headroom, also
set). The console's Model tab doesn't do this for you.

Why this model (tested 4–5 Dec 2026; numbers in the [lab README](../lab/README.md)):
- **Qwen 3.6 35B-A3B** (22 GB, removed 12 Dec 2026) is a stronger model, but it runs ~82% on the
  CPU and needs 22 GB of RAM (as did the 2-bit Qwen 4 below). With Chrome open only ~6–10 GB is free, so Windows
  swapped and the laptop became nearly unusable. Reading a 7.6K-token prompt took ~29 s, and a long research task
  on Qwen 4 ran past the 15-minute budget (two context compactions alone took ~7.5 min).
- **Qwen 4 35B-A3B Uncensored** (AtomicChat, `qwen4u-agent`, 2-bit AD-IQ2_XXS, 23 GB; tested 12 Dec 2026) is
  still installed, to pick in the console's Model tab when RAM is free. Same pattern: ~79% on the CPU, ~60 s
  to load, 13 s to read the 7.6K-token prompt, 19–26 tok/s; a short Hermes task took 90 s (4 tool calls).
  Ollama imports its two GGUF shards directly (two `FROM` lines) but refuses its optional LoRA adapter.
  **`qwen4u-vision`** is the same model plus the base release's vision projector
  (`mmproj-Qwen4-35B-A3B-F16.gguf`, 0.9 GB, from the same Hugging Face repo): three `FROM` lines (the two
  shards under their llama.cpp names, then the projector). `FROM qwen4u-agent` plus a projector line silently
  drops the projector. It loads (82/18 CPU/GPU); an image costs ~280 tokens at 640×400; it read shapes and text
  correctly. In the console chat, "find the price of the product in this image and total the order" took
  116 s (2 searches, 1 page read): right product, right quantity, sourced answer. The uncensoring was tested on
  text only by AtomicChat; the projector is unchanged from the original model.
- **Qwen3.5 9B** read the same prompt in ~7 s, writes ~23 tok/s, and finished a 5-part research task in 3 min
  (5 tool calls) with CPU at 26–72% and no swapping.
- **Qwen3.5 4B** (`qwen3.5-4b-agent`, tested 12 Dec 2026, removed 13 Dec) runs fully on the GPU (5 GB), writes
  40–53 tok/s and reads the 7.6K-token prompt in 6–9 s. In Hermes: the research task in 2.5 min (8 tool
  calls) but with two wrong details (tool-call format, GGUF availability); a short lookup in 49 s, correct.
  No clear advantage over the 9B, so it was removed.
- **DR Tulu 2 4B** (Ai2's research model, Q6_K) ran fully on the GPU at ~53 tok/s and searched quickly, but
  can't do Hermes's context compaction: asked to summarise, it emitted a broken tool call and Hermes hung. It
  was trained for its own 2-tool harness, not a general agent. Removed.
- **Qwen 4 35B-A3B 2-bit, Hermes 4 14B, Devstral Small 2**: tried earlier and removed (too big or too slow).

## Where Hermes runs

One switch, **Local / Blablador / Anthropic** at the top of the [console](../console), decides which model is
behind Hermes for everything: delegated tasks, the Hermes tab (Webapp), the console chat and `hermes` in a
terminal. Only you change it; Claude has no parameter for it and is told so.

- A switch applies to new tasks and to the next message of every chat, old ones included. A task keeps the backend
  it was queued on.
- **Nothing falls back.** If the selected backend can't take a task, the task fails with the reason
  (`missing_key`, `invalid_key`, `unreachable`, `server_error`, `throttled`, `no_credit`, `month_limit`,
  `job_limit`...) and you switch by hand.
- There is one queue per backend: local runs one task at a time (one GPU), the other two `*_CONCURRENCY` at once.
- Results, `get_task_result` and `list_tasks` show `backend` and `model`, and `cost_usd` for Anthropic.

How it works ([backends.py](backends.py)): the selection is in `/app/data/backend.json`, which Hermes can't reach.
Selecting a backend rewrites the `model` block of Hermes's `config.yaml` (and puts the local block back exactly when
you return to Local). Delegated tasks name their backend on the command line instead. Hermes normally freezes a
chat's model when the chat starts; the small plugin [box/follow-backend](box/follow-backend) makes chats read it
again at every message. So a model picked inside a chat with `/model` doesn't last: use the switch.

```powershell
docker exec -u root hermes-box /app/.venv/bin/python /app/backends.py status          # or: set local|blablador|anthropic
```

`DELEGATE_DEFAULT_BACKEND` (default `local`) only says where the switch starts the first time.

## Anthropic backend

Claude through the Messages API, by default `claude-sonnet-5-5` ($2 per million input tokens, $10 output, $0.10
cached input; Dec 2026). Claude Max includes $100 of API credit per billing cycle, claimed in claude.ai under
Settings > Billing; unused credit doesn't roll over.

**anthropic-guard** ([anthropic_guard.py](anthropic_guard.py)) runs next to blablador-guard on `127.0.0.1:11437` and
is the only holder of the key (`/app/data/anthropic_key`, root-only). It forwards `POST /v1/messages` and
`count_tokens`, only for `ANTHROPIC_MODEL`, and only for running Anthropic tasks or, while Anthropic is selected, for
chats. It works out what each call cost from the tokens the API reports and enforces two limits:

| setting | default | |
|---|---|---|
| `ANTHROPIC_JOB_USD` | `3` | per delegated task, and per chat turn (your message and everything Hermes does to answer it) |
| `ANTHROPIC_MONTH_USD` | `90` | per calendar month (UTC), kept in `/app/data/anthropic_spend.json` |
| `ANTHROPIC_MODEL` | `claude-sonnet-5-5` | a model without a known price is refused |
| `ANTHROPIC_CONCURRENCY` / `ANTHROPIC_MAX_TURNS` | `2` / `20` | tasks at once / tool-calling turns per task |

Before each call it lowers `max_tokens` to what the remaining budget can pay for, and refuses the call when too little
is left. These are estimates from list prices and the month isn't your billing cycle, so also set a **hard limit** in the
Claude Console: create the key in a workspace of its own and give that workspace a monthly spend limit.

**Key setup.** Put the key in `.env` as `ANTHROPIC_API_KEY=...` and run `.\push-token.ps1`. `/health` then reports
`anthropic`: `ok`, `missing_key`, `invalid_key` or `unreachable` (a free call).

**Measured on 20 Dec 2026** (Sonnet): a one-search research task took 9 s and $0.035; a first short chat message about
$0.02 and the next ones $0.001 to $0.002, since the prompt is cached for five minutes; a chat message with an image
$0.02. Picking up an old chat re-reads all of it once: $0.12 for a 46K-token one.

**Privacy.** While Anthropic is selected, briefs, chat messages and the pages Hermes reads are sent to Anthropic.

## Blablador backend

[Helmholtz Blablador](https://helmholtz-blablador.fz-juelich.de) is the large language model service of the
Jülich Supercomputing Centre (JSC) at Forschungszentrum Jülich, a member of the Helmholtz Association. It is
free for academic use and OpenAI-compatible (credits and terms below). Hermes can use it instead of the laptop's
model. Tasks are the same `hermes chat` run, plus `--provider custom --base-url
http://127.0.0.1:11436/job/<id>/v1 --model <BLABLADOR_MODEL>` and a dummy API key; chats go through
`/chat/v1`. It is much faster than the local 9B and keeps the GPU (and the laptop) free.

Blablador answers are tidied: narrow and no-break spaces (U+202F, U+00A0) become spaces, U+2011 becomes `-`,
and `【3】` becomes `[3]` (other `【…】` become plain text).

**blablador-guard** ([blablador_guard.py](blablador_guard.py)) runs inside the delegate server (root, in
hermes-box) on `127.0.0.1:11436`. It is the only holder of the key, read from `/app/data/blablador_key`
(mode 600, in the root-only `/app/data`): Hermes can reach the guard but can't read the key. It forwards
only `POST /v1/chat/completions` and `GET /v1/models`, only for the task ids it is running right now (and for
chats while Blablador is selected) and only for the models in `BLABLADOR_MODELS`. It adds the
real `Authorization` header, streams responses, waits and retries on 429 (`Retry-After`, up to ~60 s per
request) and counts tokens per task (no cap unless `BLABLADOR_JOB_TOKENS` is set). Blablador runs also get
`--max-turns 15` (`BLABLADOR_MAX_TURNS`) and the usual `DELEGATE_RUN_BUDGET_S`. Error bodies are scrubbed
of the key before they are passed on; nothing logs headers. `GET /health` reports `blablador`: `ok`,
`missing_key`, `invalid_key` or `unreachable` (checked at most once a minute).

**Stream watch and model switching.** alias-code can be slow at busy times (on 15 Dec 2026, calls of 90 to
300 s instead of 2 to 5 s, which ran a task into the 900 s limit). So the guard watches every answer:

- It holds a streamed answer back until the first real token (text, reasoning or a tool call). If none comes
  within `BLABLADOR_FIRST_TOKEN_S` (20 s; thinking tokens and tool calls count as tokens), or the model answers 5xx, the same call goes to the next model in
  `BLABLADOR_FALLBACKS` (`alias-code`, `alias-mistral-large`, `alias-huge`: the benchmark's order of fully
  correct models). Nothing has reached Hermes yet, so Hermes doesn't notice. The last model gets the full timeout.
- Once streaming, a stream with no data for `BLABLADOR_STALL_S` (60 s) is cut. Hermes retries the call, and
  the retry goes to the next model.
- A model that timed out, stalled or streamed slower than `BLABLADOR_MIN_TPS` (5 tokens/s over a stream
  longer than 10 s) is tried last by every task for `BLABLADOR_DEMOTE_S` (10 min).
- While a task runs, `get_task_result` shows a `blablador` block: the model, `state` (`waiting for the first
  token` with `waiting_s`, `streaming` with `last_token_s_ago`, or idle while Hermes runs a tool), `tok_per_s`
  and recent switches. Finished tasks keep `model_switches`, and `model` reads `alias-code -> alias-mistral-large`
  when the last call went elsewhere.

There's no token cap any more (the old 250K cap counted the whole context Hermes re-sends on every call, so a
task that read ~50K characters of pages hit it after 13 calls, and its HTTP 400 made Hermes quit with no answer).
Note that `cancel_task` and the time limit stop only the `hermes chat` client; the agent loop in Hermes's
gateway runs on until its next model call, which the guard refuses once the task is closed. The console's
kill switch kills the gateway too.

**Key setup.** Get a key at [token.blablador.fz-juelich.de](https://token.blablador.fz-juelich.de) (it starts
with `blablador-`), put it in `.env` as `BLABLADOR_API_KEY=...`, and run `.\push-token.ps1`: it copies the
key into the container's key file (and skips quietly if there is none) and restarts the container.

**Settings** (docker-compose.yml, overridable from `.env`):

| setting | default | |
|---|---|---|
| `BLABLADOR_MODEL` | `alias-code` | the model Blablador tasks use (named in Claude's instructions); `alias-code` serves `qwen4-35b` since 18 Dec 2026 |
| `BLABLADOR_MODELS` | `alias-code,alias-fast,alias-large` | what the guard lets through |
| `BLABLADOR_CONCURRENCY` | `2` | Blablador tasks at once |
| `BLABLADOR_MAX_TURNS` | `15` | Hermes tool-calling turns per Blablador task (local: 20) |
| `BLABLADOR_JOB_TOKENS` | `0` | optional per-task token cap (0 = none) |
| `BLABLADOR_FALLBACKS` | `alias-code,alias-mistral-large,alias-huge` | models tried in order when one is silent, stalls or fails (always allowed) |
| `BLABLADOR_FIRST_TOKEN_S` | `20` | seconds to wait for a model's first token before the next model takes the call |
| `BLABLADOR_STALL_S` | `60` | seconds without data before a running stream is cut |
| `BLABLADOR_MIN_TPS` | `5` | tokens/s under which a model counts as slow |
| `BLABLADOR_DEMOTE_S` | `600` | how long a slow or silent model is tried last |
| `BLABLADOR_KEY_FILE` | `/app/data/blablador_key` | written by push-token.ps1 |

**Privacy and terms.** A Blablador task sends the brief, and the pages Hermes reads, to Forschungszentrum
Jülich in Germany. Blablador is a research service, **not a commercial service** and has no SLA: academic use
is free, and commercial use needs permission from Forschungszentrum Jülich. Its docs say the default frontend
does not log conversations and that only operational counters are recorded. Claude's instructions tell it
to put nothing private or confidential in a brief unless you say it's fine or that the switch is on Local.

**Benchmark** (14 Dec 2026). Two web-research tasks, each run once per model through `hermes chat --oneshot -t
web --max-turns 30` straight against Blablador, one run at a time, 4-minute cap. Task A: current Ollama and
Docker Desktop versions with sources. Task B: Tavily, Brave Search API and Exa free tiers (requests, rate
limits, card) with sources. Times are wall clock, tools are search/extract calls, tokens are Hermes's in/out.

| model | A: time · tools · tokens | A correct | B: time · tools · tokens | B correct | sources |
|---|---|---|---|---|---|
| `alias-code` | 21 s · 2/4 · 74K/3.3K | yes | 20 s · 5/2 · 72K/2.5K | all 9 facts | official |
| `alias-mistral-large` | 35 s · 4/0 · 24K/0.5K | yes | 60 s · 5/2 · 61K/1.0K | all 9 facts | mostly official |
| `alias-huge` | 62 s · 2/3 · 57K/1.3K | yes | 103 s · 4/3 · 56K/2.6K | all 9 facts | official + some secondary |
| `alias-glm-5.3-flash` | 70–194 s · 2/6 · 98K/7.8K | yes | 70 s · 4/3 · 53K/2.8K | missed Tavily's rate limit | mostly official |
| `alias-fast` | 45 s · 5/5 · 207K/2.9K | Docker date off by a day | 27 s · 4/1 · 36K/1.6K | 2 Exa facts wrong | third-party; U+202F and 【】 |
| `alias-kimi-k31-pro` | timeout | – | timeout | – | ~30–45 s per model turn |
| `alias-deepseek-v41-flash-booster` | HTTP 400 | – | HTTP 400 | – | – |

No 429s and no malformed tool calls in any run. `alias-deepseek-v41-flash-booster` rejects the
`reasoning_effort` value Hermes sends ("must be low, high, xhigh, max, or an integer within [1, 100]"), so it
can't be used from Hermes as configured. `alias-kimi-k31-pro` was too slow to answer within 4 minutes. Earlier
the same day the local 9B took 205 s on a similar task.

**Why `alias-code` is the default:** it was the fastest model that got every fact right on both tasks, cited
official vendor pages, wrote honest `Gaps:` lines and produced clean text. `alias-mistral-large` is the
best alternative (fewest tokens), and `alias-huge` the most careful but 3–5× slower. To try another model,
add it to `BLABLADOR_MODELS` and set `BLABLADOR_MODEL`. Since 18 Dec 2026 `alias-code` maps to `qwen4-35b` on
Blablador's side (the benchmark above ran on the model it served before), so nothing in this repo changed but
the numbers may. Aliases change without notice, so re-check
`GET /v1/models` (Blablador's docs say not to hardcode experimental aliases).

**Usage.** `usage.py` and the console's Savings tab split tasks by backend (tasks from before count as
local) and show the tokens the guards counted, with the cost for Anthropic.

**Credits.** Blablador is built and run by the AI@JSC team (Simulation and Data Lab Applied Machine
Learning) at the Jülich Supercomputing Centre, Forschungszentrum Jülich. This project only calls its public
API; it is not affiliated with or endorsed by FZJ. If Blablador helps with published work, please acknowledge
it as its docs ask, for example: "The authors acknowledge the use of Helmholtz Blablador, the large language
model service of the Jülich Supercomputing Centre (JSC) at Forschungszentrum Jülich." The
[acknowledgements page](https://sdlaml.pages.jsc.fz-juelich.de/ai/guides/blablador_acknowledgements) has the
full and long forms, and asks you to name and cite the actual model rather than the alias.

- Web interface: [helmholtz-blablador.fz-juelich.de](https://helmholtz-blablador.fz-juelich.de)
- API access: [docs](https://sdlaml.pages.jsc.fz-juelich.de/ai/guides/blablador_api_access/)
- Models: [list](https://sdlaml.pages.jsc.fz-juelich.de/ai/guides/blablador_models/)
- Rate limits: [docs](https://sdlaml.pages.jsc.fz-juelich.de/ai/guides/blablador_rate_limits)
- Legal notice: [FZJ](https://sdlaml.pages.jsc.fz-juelich.de/ai/legal)

Each model keeps its own licence (some are non-commercial only), and Blablador's terms apply. Get your own key;
never share one.

## Adding capabilities later

To give Hermes something new (e.g. an MCP server), add it inside the container (`docker exec -it hermes-box
hermes mcp add ...`), extend `DELEGATE_TOOLSETS` if needed and describe it in `INSTRUCTIONS`. Anything you
give it, a malicious web page can try to misuse: mount no Windows folder beyond the downloads folder, never
the Docker socket, and prefer credentials that are separate and capped.
