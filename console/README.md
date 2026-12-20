# console: Hermes Console

A small local web app to see and run the whole Hermes setup from one place, and to **chat with Hermes
directly**, without Claude in between. Part of [hermes-local-stack](../README.md).

At the top of every tab, **Local / Blablador / Anthropic** selects where Hermes runs, for everything: delegated
tasks, the Hermes tab, the chat and `hermes` in a terminal. New tasks and the next message of any chat use it. Next to
it is what Anthropic has cost this month. Leaving Local also unloads the local model and turns keep-warm off. A backend
without a key is greyed out. Details: [delegate README](../delegate/README.md#where-hermes-runs).

| tab | what it does |
|---|---|
| **Overview** | Live status: hermes-box container, Ollama and what's loaded (RAM / GPU share), keep-warm, Windows helper, the Claude connector (Tailscale Funnel). Load the model, or **Stop everything and unload** (kill switch, below). Last delegated tasks. |
| **Hermes** | The Hermes Webapp (the browser version of Hermes Desktop that hermes-box's gateway serves), inside the console. Chat with live thinking and tool calls, every Hermes session (console chats and Claude's delegated tasks included, resumable), skills, routines (cron), Hermes's config and logs. Sign in with `HERMES_WEBAPP_USERNAME` / `HERMES_WEBAPP_PASSWORD` from `delegate/.env`. See [The Hermes tab](#the-hermes-tab). |
| **Chat (classic)** | Hidden from the tab bar; open it at `#chat` (its button appears then). Talk to Hermes in the container with the same tools Claude's delegated tasks get (web, browser, terminal with Python/Node, files). Shows each reply as it happens, in order: the model's thinking, tool calls (with a "running…" marker and their output), narration and the answer. Keeps conversations (each resumes its Hermes session), Stop button. **📎 Image**: attach, paste or drop an image to ask about it (on Anthropic, or on Local with a vision model such as `qwen4u-vision`). Hermes can then search the web or use the terminal about it. **Open in terminal** opens Hermes's own interactive session in Windows Terminal, continuing the selected chat. |
| **Model** | The Ollama models already downloaded, and a one-click switch of the model behind **Local** (see below). |
| **Savings** | Claude tokens saved by delegating, with the per-task table (from `usage.py --json` in hermes-delegate, which replays each task's steps from Hermes's session), and that saving as a share of your Claude usage over the same period. Claude Code is read from its local logs in `~/.claude/projects`. claude.ai is estimated from a data export you import on that tab (claude.ai → Settings → Privacy → Export data). The export has no token counts, so they're estimated from message lengths. Only daily totals are kept, in `data/claude_ai_usage.json`. |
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
[delegate](../delegate) folder next to this one
(override with the `HERMES_DELEGATE_DIR` environment variable). Port: `HERMES_CONSOLE_PORT` (default 8770).

## Switching the local model

Only models already in Ollama are offered (`ollama pull <name>` first). A model must support tool calling
and a 64K context. Switching:

1. creates `<name>-hermes`, the same weights with `num_ctx 65536`, if the model is set up with less
   (no download, no extra disk);
2. makes it the model of the Local backend (`backends.py local-model` in the container), used at once if Local is
   selected and otherwise when you switch back to it;
3. sets `DELEGATE_MODEL` in hermes-delegate's `.env` and restarts the Windows helper, so keep-warm and the
   desktop icon follow;
4. unloads the old model and restarts hermes-box. If a delegated task is running it asks first, since the restart would cut it.

## Stop everything (kill switch)

**Stop everything and unload** on the Overview tab (it asks to confirm) stops all Hermes work, then frees the
GPU. In order, each step running even if an earlier one failed:

1. cancels every queued, then every running, delegated task (through the delegate's own `cancel_task`, with
   the bearer token from `delegate/.env`);
2. stops the console chat, if one is answering;
3. kills every process of the `hermes` user in hermes-box (`pkill -KILL -u hermes`, repeated until none is
   left). That is the gateway, where every agent loop runs (delegated tasks, console and Webapp chats, cron
   runs) together with their in-flight model calls, plus `hermes chat` clients, open `hermes`
   terminal sessions, and the commands and headless browsers the agents started. The delegate server runs as
   root and stays up, so the Claude connector keeps working;
4. starts the gateway again, idle (`hermes gateway ensure`), so the Hermes tab and new tasks work;
5. turns keep-warm off and unloads every model Ollama has loaded, not only Hermes's.

Scheduled cron jobs stay scheduled (a run that was going is killed). The page lists what each step did.
Cancelling a task or pressing Stop in the chat alone only stops the `hermes chat` client: the agent loop in the
gateway keeps going until it finishes, which is why this button kills the gateway. **Open in terminal** is
unchanged.

## From another computer or your phone

Through **Tailscale Serve**, which is private to your Tailscale account (unlike Funnel, which Claude's connector
uses and which is public): `https://<your-pc>.<your-tailnet>.ts.net:8443`. Set up on the laptop once:

```powershell
tailscale serve --bg --https=8443 http://127.0.0.1:8770    # tailnet only; survives reboots
tailscale serve status                                     # 8443 must say "(tailnet only)", never "Funnel on"
tailscale serve --https=8443 off                           # turn remote access off
```

The console starts at logon (Startup folder entry made by `make-shortcut.ps1`), so it's there even if nobody
clicks the icon. Requests that arrive through Tailscale are accepted only when Tailscale says they come from the
laptop owner's account (its `Tailscale-User-Login` header, which it strips from client requests), and never when
they're Funnel (public) traffic. **Open in terminal** only works on the laptop itself.

On another device: install Tailscale, sign in with the **same account** as the laptop, open the address above.

- **Mac:** install Tailscale from the Mac App Store (or tailscale.com/download), open it from the menu bar,
  Log in, allow the VPN configuration when macOS asks. Then open the address in any browser. Optional: Safari →
  File → Add to Dock, for an app-like window.
- **Android:** install Tailscale from Google Play, Sign in, accept the VPN request, and leave it connected. Open
  the address in Chrome, then ⋮ → Add to Home screen (or Install app) for a Hermes icon.

The laptop must be on, signed in and not asleep (keep-awake holds it awake while plugged in). If the page doesn't
load: is Tailscale connected on both devices, with the same account (`tailscale status` on the laptop lists them)?

## The Hermes tab

hermes-box's gateway serves the Hermes Webapp on `127.0.0.1:9120` (set up in [delegate/README.md](../delegate/README.md), "The Hermes Webapp").
The console shows it under `/hermes/` on its own address ([webapp_proxy.py](webapp_proxy.py)), so the laptop and
the phone use the same console address and nothing else is exposed:

- **Why a proxy, not a plain frame:** the Webapp refuses to be framed by any page (`frame-ancestors 'none'`,
  in Hermes's code, no setting). The console passes `/hermes/*` through to it with `X-Forwarded-Prefix: /hermes`
  (Hermes then builds its links, cookies and redirects under `/hermes`) and only changes that rule to
  `frame-ancestors 'self'`. WebSockets (the chat) are tunnelled after the upgrade; their `Origin` must be one of
  the console's own addresses.
- **Security:** `/hermes` passes the console's usual guards first (localhost `Host`, or the laptop owner's
  Tailscale login, never Funnel), then the Webapp's own sign-in. Tailscale identity headers aren't forwarded.
- **Duplicate cookies:** cookies ignore ports, so a browser that once opened the Webapp directly
  (`127.0.0.1:9120`, or a separate Serve address for it) also sends same-named cookies with `Path=/`. Hermes keeps the
  last of duplicate names, which bounced every sign-in back to the sign-in page. The proxy keeps only the first
  of each name (the `/hermes` one).
- Requests through Tailscale are logged with the login and the device's browser (`data/console.log`).
- **Use the Model tab to switch models**, not the Webapp's model picker: that one only sets Hermes's
  `model.default`, skipping `image_input_mode`, the delegate's model, the unload and the restarts.
- Images in the Webapp go to Hermes's vision setting, which fails with a text-only model. For images (and
  **Open in terminal**) use the classic chat at `#chat`.
- If hermes-box is down, the tab says so and links to the classic chat.

## How chat works (classic chat)

Each message runs `hermes chat --query-file - --oneshot --format stream-json --resume <session>` in the
container as the `hermes` user. Two details:

- **Thinking.** Hermes's stream-json output leaves reasoning out, and the agent runs in Hermes's gateway, which
  publishes reasoning only for sessions shown in its own UI. So the console starts chats with `--source tui`
  and runs Hermes through a ten-line wrapper (`REASONING_PATCH` in [backend.py](backend.py)) that forwards the
  gateway's `reasoning.delta` events. Hermes itself is unchanged; if an update renames what the wrapper hooks,
  chat still works, just without thinking.
- **Images.** `hermes chat` refuses `--image` in gateway mode. The page shrinks the image to at most 1280 px
  (JPEG). The console copies it into the container (`/opt/data/workspace/.console-images`), and the same wrapper
  stages it on the session with the gateway's `image.attach_bytes` and sends it with the message as an
  attachment, which is how Hermes's own apps do it. If the current model can't see images, the console says so
  instead of sending. Switching models in the Model tab also sets `agent.image_input_mode`: `native` for a
  vision model (the model sees attachments and browser screenshots itself), `auto` otherwise (a text-only
  model is never sent an image).
- **No approval prompts in one-shot mode.** Nobody is there to answer them, so hermes-delegate's container sets
  `approvals.single_query_mode: approve`: commands Hermes rates as risky (`python3 -c ...`, `execute_code`)
  just run, inside the sandbox. Switch with `HERMES_ONESHOT_APPROVALS` in hermes-delegate's
  `docker-compose.yml` (`deny` = refuse them). **Open in terminal** still asks you.

## Security

- The Hermes tab (`/hermes/`) is a pass-through to the Webapp: see [The Hermes tab](#the-hermes-tab).
- Listens on 127.0.0.1 only. Every `/api` call needs a random key that's embedded in the page each run and a
  localhost `Host` header, and cross-origin requests are refused: other websites open in your browser can't
  call it (CSRF) or reach it through DNS rebinding.
- It runs as you on Windows and drives Docker, so treat it like a terminal: anyone with access to your
  Windows session can use it. Chat runs Hermes in the container as the unprivileged `hermes` user, with the
  same isolation as delegated tasks (no Windows files except the shared downloads folder
  `hermes-work\downloads` in the repo folder, firewall to the home network and laptop).
- Chats are saved in `data/chats/` (gitignored). Hermes keeps its own session history in the container.
