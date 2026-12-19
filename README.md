# hermes-local-stack

[![tests](https://github.com/AlexRAtrio/hermes-local-stack/actions/workflows/tests.yml/badge.svg)](https://github.com/AlexRAtrio/hermes-local-stack/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

A local research agent for your AI assistant, and the setup to run it on your own PC.

The repo has two halves:

- **A self-hosted Hermes setup:** [Hermes Agent](https://github.com/NousResearch/hermes-agent) with a local
  open-weights model in [Ollama](https://ollama.com), inside a locked-down Docker container, plus a web
  console to watch it, chat with it, switch models and stop everything with one button.
- **An MCP server that turns it into a tool for other agents:** any MCP client (Claude, an IDE agent, your
  own agent) gets `delegate_task`. It writes a short brief; Hermes does the searching, page reading and small
  scripting jobs and returns a sourced answer. The calling agent spends tokens on the brief and the answer
  instead of on every search and page it would have read.

**Who it's for:** you lean on a paid AI assistant for research, you have a Windows PC with an NVIDIA GPU
(8 GB of VRAM is enough), and you'd like that legwork to cost fewer tokens, or to run on hardware you control.

**What to expect:** a delegated task takes 1–5 minutes with the default model (Qwen3.5 9B). The answers are
good for gathering and summarising sources, weaker than a frontier model at judgement, which is why they go
back to the calling agent to check. It's a personal project used daily, not a product, and it is
**Windows-first** (PowerShell scripts, Task Scheduler, a desktop icon). See [Things to improve](#things-to-improve).

| folder | what it is |
|---|---|
| [`delegate/`](delegate) | **hermes-delegate**: the MCP server your agent connects to (`delegate_task`, `get_task_result`, `list_tasks`, `cancel_task`), Hermes in the isolated **hermes-box** container with an egress firewall, and a Windows helper (ollama-guard, keep-warm, keep-awake, and a desktop icon that shows whether the model is loaded). Token-savings report and a printable cheat sheet. |
| [`console/`](console) | **Hermes Console**: a local web app (127.0.0.1:8770) for status, loading and switching the model, token savings, logs, and the **Hermes** tab: the Hermes Webapp (browser Hermes Desktop) with live thinking and tool calls, every Hermes session, skills and routines; plus a classic chat with images for vision models. Reachable from your phone over Tailscale Serve, tailnet only. |
| [`lab/`](lab) | A playground for trying models in Ollama: streaming chat, one-shot prompts, side-by-side comparisons, a benchmark (`bench.py`) and a blind A/B test. The model comparisons behind the default choice are in [docs/model-notes.md](docs/model-notes.md). |
| [`skills/hermes-delegate/`](skills/hermes-delegate) | A Claude skill that teaches Claude when to delegate to Hermes, how to brief it, and how to use its answer. Other agents get the same guidance from the MCP server's instructions. |

<p align="center"><img src="docs/img/architecture.svg" alt="Architecture: your agent reaches the delegate MCP server in the hermes-box sandbox through Tailscale Funnel; Hermes Agent there uses the internet and reaches Ollama only through ollama-guard; the Hermes Console is reachable from your devices through Tailscale Serve; lab/ talks to Ollama directly." width="900"></p>

## What you need

- Windows 11 with an NVIDIA GPU (8 GB VRAM is enough for the default model) and 16 GB+ RAM.
- [Ollama](https://ollama.com), [Docker Desktop](https://www.docker.com/products/docker-desktop/),
  Python 3.11+, and [Tailscale](https://tailscale.com) if your agent or your phone should reach it.
- A [Tavily](https://tavily.com) API key for Hermes's web search (use a separate key with a low cap).
- For the delegation part, an MCP client that can add a remote server with a bearer header (for example
  claude.ai custom connectors, Claude Code, or your own agent).

## Quick start

The full walk-through is in [docs/setup.md](docs/setup.md). In short:

```powershell
git clone https://github.com/AlexRAtrio/hermes-local-stack
cd hermes-local-stack
# 1. Model: Qwen3.5 9B with a 64K context, text-only (see lab/ and delegate/ READMEs)
# 2. delegate\: venv, .\new-token.ps1, .\install-autostart.ps1, docker compose up -d --build, .\push-token.ps1
# 3. docker exec -it hermes-box hermes setup   (endpoint http://host.docker.internal:11435/v1 + Tavily key)
# 4. tailscale funnel --bg 8765, then add the MCP server in your client
# 5. console\: .\make-shortcut.ps1
```

Then ask your agent to "use Hermes" for a research question. With Claude, also install the
[skill](skills/hermes-delegate) so it does that on its own when it fits.

## Security in one paragraph

Hermes reads untrusted web pages and runs code, so it lives in a container that can reach the internet but
not your files (except one shared downloads folder), your home network, your Tailscale devices or other
ports on your PC. It reaches Ollama only through ollama-guard, which allows chat and model info, not pulling
or deleting models. The MCP endpoint is public through Tailscale Funnel and protected by a 48-byte bearer
token; the console is never put on Funnel. Read [SECURITY.md](SECURITY.md) before you expose anything.

## Tests

```powershell
cd lab;      python -m pytest -q tests    # 10 tests
cd delegate; python -m pytest -q tests    # 9 tests (fake Hermes, no model)
cd console;  python -m pytest -q tests    # 13 tests
```

CI runs them on Windows and Linux.

## Variants

Everything on `main` runs on your own machine. An experimental variant on the
[`blablador`](https://github.com/AlexRAtrio/hermes-local-stack/tree/blablador) branch sends delegated tasks
first to [Helmholtz Blablador](https://helmholtz-blablador.fz-juelich.de), the large language model service
of the Jülich Supercomputing Centre (JSC) at Forschungszentrum Jülich, built and run by the AI@JSC team
(Simulation and Data Lab Applied Machine Learning), and falls back to the local model. Blablador is free for
academic and research use, not for commercial use without FZJ's permission; you need your own key, its
models keep their own licences, and its [terms](https://sdlaml.pages.jsc.fz-juelich.de/ai/legal) apply. This
project only calls its public API and is not affiliated with or endorsed by FZJ. If it helps with published
work, acknowledge it as its [acknowledgements page](https://sdlaml.pages.jsc.fz-juelich.de/ai/guides/blablador_acknowledgements)
asks. The variant is not maintained alongside `main`.

Model choices and the benchmarks behind the defaults are in [docs/model-notes.md](docs/model-notes.md).

## Things to improve

Obvious next steps, and good first contributions:

- **macOS and Linux.** The Python and Docker parts are portable; the Windows-only parts are the PowerShell
  scripts (`new-token`, `push-token`, `warm`, `usage`, `make-shortcut`, `install-autostart`), Task Scheduler
  autostart, the tray/desktop icon and Windows Terminal for "Open in terminal". Equivalents would be shell
  scripts, launchd/systemd, and on Apple Silicon Ollama on Metal (Docker can't use the GPU there, but Ollama
  runs on the host anyway).
- **Other GPUs.** Only NVIDIA has been tried. AMD (ROCm/Vulkan) and Intel should work through Ollama but the
  docs and memory guidance assume CUDA.
- **No Tailscale requirement.** Funnel is one way to give a remote agent an HTTPS URL; a Cloudflare Tunnel or
  a reverse proxy would do, and agents on the same machine need no tunnel at all (`http://127.0.0.1:8765/mcp`).
- **One-command setup.** Setup is a dozen manual steps (docs/setup.md); a single script, or a compose file
  that includes the host helper, would make it much easier to try.
- **OAuth instead of a static bearer token**, for MCP clients that prefer it, and token rotation without
  re-adding the connector.
- **Model choice by hardware.** Pick a default model from the detected VRAM and RAM instead of documenting it.
- **Search providers.** Web search goes through Tavily; a self-hosted option (SearXNG) would remove the last
  paid key.
- **Savings for other clients.** The savings report estimates tokens for any agent, but the share-of-usage
  comparison only reads Claude Code logs and claude.ai exports.

## License

[MIT](LICENSE). Hermes Agent, Ollama and the models have their own licenses.
Contributions welcome: see [CONTRIBUTING.md](CONTRIBUTING.md) and the [code of conduct](CODE_OF_CONDUCT.md).
