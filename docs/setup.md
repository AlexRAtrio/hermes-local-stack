# Setup, end to end (Windows)

About an hour, most of it downloads. Each step links to the README with the details. Run PowerShell
commands from the folder named in the step. If `.ps1` scripts are blocked, run
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once.

## 1. Ollama and the model

Install [Ollama](https://ollama.com). These user environment variables keep a 64K context mostly on an
8 GB GPU and leave the PC usable (restart Ollama after setting them):

| variable | value | why |
|---|---|---|
| `OLLAMA_KV_CACHE_TYPE` | `q8_0` | halves the context cache, so more of the model fits on the GPU |
| `OLLAMA_FLASH_ATTENTION` | `1` | needed for the q8_0 cache |
| `OLLAMA_GPU_OVERHEAD` | `2147483648` | 2 GB headroom against CUDA out-of-memory |

Build the default model, Qwen3.5 9B with a 64K context and without its vision projector (~6 GB download):

```powershell
ollama pull qwen3.5:9b
ollama show qwen3.5:9b --modelfile > m.txt   # keep only the first FROM line, add: PARAMETER num_ctx 65536
ollama create qwen3.5-9b-agent -f m.txt
ollama rm qwen3.5:9b
```

Why this model and how it compared with others: [delegate README, "The model"](../delegate/README.md) and
the [lab README](../lab/README.md). Optional: try models in `lab\` first.

## 2. The container and the Windows helper

Install Docker Desktop ("Start when you sign in" on). Optionally cap its VM in
`%USERPROFILE%\.wslconfig` (`[wsl2]` then `memory=5GB`) so it can't squeeze the model.

```powershell
cd delegate
python -m venv .venv; .\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\new-token.ps1                 # delegate\.env with a fresh token (see .env.example)
.\install-autostart.ps1         # Task Scheduler: ollama-guard, keep-warm, keep-awake at logon
Start-ScheduledTask hermes-delegate
docker compose up -d --build    # builds and starts hermes-box
.\push-token.ps1                # token into the container
```

## 3. Hermes inside the container

```powershell
docker exec -it hermes-box hermes setup
```

Choose a custom OpenAI-compatible endpoint `http://host.docker.internal:11435/v1` (ollama-guard), model
`qwen3.5-9b-agent`, and add your Tavily key for web search. Check with `hermes status`.
Put `delegate\bin` on your PATH if you want `hermes` in any terminal to open Hermes in the container.

## 4. Connect your agent (Tailscale Funnel)

```powershell
winget install -e --id Tailscale.Tailscale     # then sign in
tailscale funnel --bg 8765                     # public https://<your-pc>.<your-tailnet>.ts.net
cd delegate; .\.venv\Scripts\python.exe check.py --url https://<your-pc>.<your-tailnet>.ts.net/mcp
```

Any MCP client that speaks streamable HTTP and can send a bearer header can connect: the URL is
`https://<your-pc>.<your-tailnet>.ts.net/mcp` and the header is `Authorization: Bearer <DELEGATE_TOKEN>`.
For example, in claude.ai: Settings → Connectors → Add custom connector: URL `https://<your-pc>.<your-tailnet>.ts.net/mcp`,
Authentication **No sign-in**, request header `authorization` = `Bearer <DELEGATE_TOKEN from delegate\.env>`.
Auth settings can't be edited later: to change the token, remove and re-add the connector.

For Claude, also add the skill: zip [`skills/hermes-delegate`](../skills/hermes-delegate) and upload it in claude.ai's
skills settings, or copy the folder to `~/.claude/skills/` for Claude Code.

## 5. The console

```powershell
cd console
.\make-shortcut.ps1     # "Hermes Console" on the desktop and in the Start menu, starts at logon
```

From your phone or another computer, over your tailnet only (never Funnel):

```powershell
tailscale serve --bg --https=8443 http://127.0.0.1:8770
tailscale serve status   # 8443 must say "(tailnet only)"
```

Open `https://<your-pc>.<your-tailnet>.ts.net:8443` on a device signed in to the same Tailscale account.
Details: [console README](../console/README.md).

The console's **Hermes** tab shows the Hermes Webapp (browser Hermes Desktop). Turn it on once as described in
[delegate/README.md](../delegate/README.md), "The Hermes Webapp" (a sign-in in `delegate/.env`, a few
`hermes config set` lines).

## 6. Check it works

```powershell
cd delegate; .\.venv\Scripts\python.exe check.py --task "What is the latest Ollama release? Cite the URL."
ollama ps    # the model and its CPU/GPU split
```

Then in your agent: "Use Hermes to compare the three cheapest ... and cite sources."

## Troubleshooting

| symptom | what to check |
|---|---|
| `.ps1` scripts won't run | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`, once |
| A task fails with "Ollama isn't running" | Start Ollama, then `Start-ScheduledTask hermes-delegate` (ollama-guard on 11435 must be up: `curl http://127.0.0.1:11435/api/version`) |
| `CUDA error: out of memory` when the model loads | Use a text-only build (step 1), keep `OLLAMA_GPU_OVERHEAD`, or pick a smaller model |
| The PC crawls while a task runs | The model spills into system RAM: check `ollama ps`, close heavy apps or pick a smaller model ([model notes](model-notes.md)) |
| Your agent says the connector failed | `check.py --url https://<your-pc>.<your-tailnet>.ts.net/mcp` from step 4; `tailscale funnel status`; the header must be `Bearer <token>` with the current token |
| Tasks run but answers have no sources | Hermes has no web search: re-run `hermes setup` in the container and add the Tavily key |

Logs: `docker logs hermes-box`, `delegate\logs\host.log`, and the console's Logs tab.
