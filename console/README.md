# hermes-console

A small local web app to see and run the whole Hermes setup from one place, and to **chat with Hermes
directly**, without Claude in between. Part of [local-ai-stack](https://github.com/AlexRAtrio/local-ai-stack).

| tab | what it does |
|---|---|
| **Overview** | Live status: hermes-box container, Ollama and what's loaded (RAM / GPU share), keep-warm, Windows helper, the Claude connector (Tailscale Funnel). Load / unload the model. Last delegated tasks. |
| **Chat** | Talk to Hermes in the container with the same tools Claude's delegated tasks get (web, browser, terminal with Python/Node, files). Shows each reply as it happens, in order: the model's thinking, tool calls (with a "running…" marker and their output), narration and the answer. Keeps conversations (each resumes its Hermes session), Stop button. **Open in terminal** opens Hermes's own interactive session in Windows Terminal, continuing the selected chat. |
| **Model** | The Ollama models already downloaded, and a one-click switch of the model behind Hermes (see below). |
| **Savings** | Claude tokens saved by delegating, with the per-task table (from `usage.py --json` in hermes-delegate). |
| **Guide** | What you can do, what you can change and where, how the parts fit together. |
| **Logs** | Delegate server, Windows helper, container start-up. |

## Start it

**Hermes Console** on the desktop or in the Start menu (both created by `.\make-shortcut.ps1`, which also
removes the old "Hermes model" load/unload shortcut). It starts the server in the background if it isn't
running, then opens http://127.0.0.1:8770/. The desktop icon shows the model's state, updated every 10 s by
hermes-delegate's Windows helper: green H = loaded in RAM, gray H = not.
The server keeps running until you sign out; it uses next to nothing while idle.

```powershell
python console.py            # foreground, logs in the terminal (stop with Ctrl+C)
python console.py --open     # what the shortcut runs (with pythonw)
python -m pytest -q tests    # offline tests (pytest needed; the app itself uses only the standard library)
```

Needs Python 3.11+ on Windows, Docker Desktop with the hermes-box container, Ollama, and the
[hermes-delegate](https://github.com/AlexRAtrio/hermes-delegate) folder at `C:\src\hermes-delegate`
(override with the `HERMES_DELEGATE_DIR` environment variable). Port: `HERMES_CONSOLE_PORT` (default 8770).

## Switching the model

Only models already in Ollama are offered (`ollama pull <name>` first). A model must support tool calling
and a 64K context. Switching:

1. creates `<name>-hermes`, the same weights with `num_ctx 65536`, if the model is set up with less
   (no download, no extra disk);
2. sets `model.default` in Hermes's config inside the container (`hermes config set`), which delegated
   tasks, chat here and `hermes` in a terminal all use;
3. sets `DELEGATE_MODEL` in hermes-delegate's `.env` and restarts the Windows helper, so keep-warm and the
   desktop icon follow;
4. unloads the old model and restarts hermes-box, so the connector instructions Claude reads name the new
   model. If a delegated task is running it asks first, since the restart would cut it.

## How chat works

Each message runs `hermes chat --query-file - --oneshot --format stream-json --resume <session>` in the
container as the `hermes` user. Two details:

- **Thinking.** Hermes's stream-json output leaves reasoning out, and the agent runs in Hermes's gateway, which
  publishes reasoning only for sessions shown in its own UI. So the console starts chats with `--source tui`
  and runs Hermes through a ten-line wrapper (`REASONING_PATCH` in [backend.py](backend.py)) that forwards the
  gateway's `reasoning.delta` events. Hermes itself is unchanged; if an update renames what the wrapper hooks,
  chat still works, just without thinking.
- **No approval prompts in one-shot mode.** Nobody is there to answer them, so hermes-delegate's container sets
  `approvals.single_query_mode: approve`: commands Hermes rates as risky (`python3 -c ...`, `execute_code`)
  just run, inside the sandbox. Switch with `HERMES_ONESHOT_APPROVALS` in hermes-delegate's
  `docker-compose.yml` (`deny` = refuse them). **Open in terminal** still asks you.

## Security

- Listens on 127.0.0.1 only. Every `/api` call needs a random key that's embedded in the page each run and a
  localhost `Host` header, and cross-origin requests are refused: other websites open in your browser can't
  call it (CSRF) or reach it through DNS rebinding.
- It runs as you on Windows and drives Docker, so treat it like a terminal: anyone with access to your
  Windows session can use it. Chat runs Hermes in the container as the unprivileged `hermes` user, with the
  same isolation as delegated tasks (no Windows files, firewall to the home network and laptop).
- Chats are saved in `data/chats/` (gitignored). Hermes keeps its own session history in the container.
