> Status: implemented on 2026-12-02 (see README). Differences from this plan: the Windows helper is
> host_helper.py; the token lives in a root-only file (push-token.ps1), not an environment variable.

# Plan: run Hermes in an isolated Docker container

Goal: Hermes (and the delegate server that feeds it remote tasks) runs where it can't see your
files, your Chrome/Gmail session, your git/GitHub credentials or other devices on your network, so
it can safely get a terminal, file tools, code execution and its own browser.

## Target layout

```
Windows (your user)                               Docker container "hermes-box" (Linux, WSL2 VM)
-----------------------------------------         ------------------------------------------------
Ollama + GPU (unchanged)          <-- proxy --    Hermes Agent (official nousresearch/hermes-agent image)
ollama-guard: tiny proxy on :11435                  user "hermes": terminal, files, code, headless Chromium
  allows chat/generate/show/ps only,                 only sees /opt/data (a Docker volume, not a Windows folder)
  blocks delete/pull/create/push                   delegate server (user "delegate", owns the token)
laptop helper (Task Scheduler):                      published on 127.0.0.1:8765 only
  keep-awake + keep-warm (as today)                firewall inside: internet yes; home network, Tailscale
desktop icon (unchanged)                              devices and other host ports no
Tailscale Funnel -> 127.0.0.1:8765 (unchanged)
```

What changes for you: the claude.ai connector, the Funnel address and the desktop icon stay the same.
For interactive use you run a "Hermes (sandbox)" shortcut instead of `hermes` in PowerShell.

## Steps

1. **Install Docker Desktop** (you: needs admin, then a reboot)
   `winget install -e --id Docker.DockerDesktop`, WSL2 backend, "Start when you sign in" on.
   Cap the Linux VM's memory in `%USERPROFILE%\.wslconfig` (`memory=4GB`): the laptop has 31 GB
   and Qwen takes ~22 GB while loaded, so an uncapped VM would push Windows into swapping.
2. **ollama-guard** (Windows, Python, ~60 lines): listens on the Docker-facing address, forwards only
   `/v1/*`, `/api/chat`, `/api/generate`, `/api/show`, `/api/ps`, `/api/tags`, `/api/version` to Ollama.
   Without it, code running in the container could delete or replace your models through Ollama's API.
   Ollama itself stays on 127.0.0.1.
3. **Image** `hermes-box`: `FROM nousresearch/hermes-agent:<pinned version>` plus the delegate server in
   its own venv, run as a separate user, so Hermes's code can't read the bearer token. The image's
   default `${USERPROFILE}/.hermes` mount is not used.
4. **Container hardening** (compose file in this repo):
   - Data in a named Docker volume `hermes-data`; no Windows folders mounted, no Docker socket.
   - `no-new-privileges`, memory/CPU limits, port published as `127.0.0.1:8765` only.
   - Outbound firewall set at start (then Hermes runs without the rights to change it): block
     10/8, 172.16/12, 192.168/16, 100.64/10 (Tailscale), 169.254/16; allow only the guard port on the host.
   - `restart: unless-stopped`, so it comes back after reboots.
5. **Move Hermes's config into the volume**: config.yaml (model URL -> `http://host.docker.internal:11435/v1`)
   and the Tavily key. Memories and skills start fresh; old sessions stay on Windows.
6. **Toolsets**: interactive use gets terminal, file, code, web and browser. Remote (delegated) tasks get
   the same, so Claude can delegate "write and run a script that..." too. Update `INSTRUCTIONS` accordingly.
   Recommended: give Hermes a separate Tavily key with a spending cap, since code in the
   container can read it.
7. **Windows side cleanup**: the scheduled task keeps only keep-awake + keep-warm (no Hermes jobs);
   remove `hermes` from PATH or leave it unused; add the "Hermes (sandbox)" desktop shortcut
   (`docker exec -it hermes-box hermes`).
8. **Verify**: from inside the container, check that `C:\`, 192.168.x.x, a Tailscale device IP and
   Ollama's `/api/delete` are all unreachable while web search, Chromium and Ollama chat work;
   run `check.py --task` locally and once from claude.ai; `usage.py` still reports.

## What stays risky afterwards

- Hermes's answers still flow into Claude, which has your Gmail/Drive connectors (prompt injection
  through the answer). Isolation doesn't change this; Claude's own safeguards do the work.
- Anything Hermes can reach inside the container (the Tavily key, its own memory) can leak to a
  malicious page.
- Container escapes through Docker Desktop / the WSL2 kernel: rare, kept low by updating Docker Desktop.
- The container still has full internet access (needed for research).

## Effort

Steps 2-8: one session of work for me. Step 1: ~15 min for you plus a reboot. Image download ~3-4 GB.
