# Security

This stack runs an agent that reads untrusted web pages and executes code on your PC, and it puts an
endpoint on the public internet. Here is what protects you and what doesn't.

## What is exposed

| what | where | who can reach it |
|---|---|---|
| hermes-delegate MCP server | `127.0.0.1:8765`, public through **Tailscale Funnel** | anyone on the internet who has the bearer token; `GET /health` answers without it |
| Hermes Console | `127.0.0.1:8770`, optionally **Tailscale Serve** on 8443 | you on this PC; your own devices on your tailnet (it checks Tailscale's user-login header and refuses Funnel traffic) |
| ollama-guard | `127.0.0.1:11435` | the hermes-box container (chat, generate and model info only) |
| Ollama | `127.0.0.1:11434` | this PC only |

**Never put the console on Funnel.** It can drive Docker and runs as you. `tailscale serve status` must
show port 8443 as "(tailnet only)".

## The token

`new-token.ps1` makes a 48-byte random token in `delegate/.env` (gitignored); `push-token.ps1` copies it
into a root-only file in the container, never into its environment. Never commit `.env`, paste the token
into chats or issues, or put it in screenshots. Rotate it with `.\new-token.ps1; .\push-token.ps1` and
re-add the connector in your MCP client. Cut access entirely with `tailscale funnel reset`.

## What isolates Hermes

- Runs as an unprivileged user (no capabilities, `no-new-privileges`) in the hermes-box container.
- Egress firewall (`delegate/box/firewall.sh`): internet yes; private ranges, Tailscale (100.64.0.0/10),
  link-local/cloud metadata and the host's other ports no.
- No Docker socket, and the only host folder mounted is the shared downloads folder.
- The token, task results and server code are root-only.

## What it doesn't protect against

- **Prompt injection into your agent.** Hermes's answers come from web pages and flow back into the agent that
  called it, which may have your mail or drive connectors. The MCP instructions and the skill tell it to ignore instructions
  in Hermes's text; isolation can't enforce that.
- **The Tavily key** lives in Hermes's home inside the container, so a malicious page could make Hermes leak
  it. Use a separate key with a low spending cap.
- **The shared downloads folder** is read-write for Hermes. Keep nothing private there and treat what it
  saves like any download.
- Container escapes through Docker Desktop or the WSL2 kernel: keep them updated.

## Reporting a problem

Please open a GitHub security advisory on this repo (Security → Report a vulnerability) rather than a public
issue.
