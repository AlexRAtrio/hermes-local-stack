# hermes-local-stack

[![tests](https://github.com/AlexRAtrio/hermes-local-stack/actions/workflows/tests.yml/badge.svg)](https://github.com/AlexRAtrio/hermes-local-stack/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Let Claude hand its web research to an agent running on your own PC.

Claude (claude.ai on the web, phone or desktop, or Claude Code) gets an MCP connector with one main tool,
`delegate_task`. It writes a short brief; [Hermes Agent](https://github.com/NousResearch/hermes-agent) does
the searching, page reading and small scripting jobs with a local open-weights model in
[Ollama](https://ollama.com), inside a locked-down Docker container; Claude gets back a sourced answer.
Claude spends tokens on the brief and the answer instead of on every search and page it would have read.

**Who it's for:** you use Claude a lot, you have a Windows PC with an NVIDIA GPU (8 GB of VRAM is enough),
and you'd like research-heavy work to cost fewer Claude tokens, or to run on hardware you control.

**What to expect:** a delegated task takes 1–5 minutes with the default model (Qwen3.5 9B). The answers are
good for gathering and summarising sources, weaker than Claude itself at judgement, which is why Claude
gets them back to check. It's a personal project that's used daily, not a product: it is **Windows-first**
(PowerShell scripts, Task Scheduler, a desktop icon). The Python and Docker parts are portable, and
Linux/macOS help is welcome.

| folder | what it is |
|---|---|
| [`delegate/`](delegate) | **hermes-delegate**: the MCP server Claude connects to (`delegate_task`, `get_task_result`, `list_tasks`, `cancel_task`), Hermes in the isolated **hermes-box** container with an egress firewall, and a Windows helper (ollama-guard, keep-warm, keep-awake, and a desktop icon that shows whether the model is loaded). Token-savings report and a printable cheat sheet. |
| [`console/`](console) | **Hermes Console**: a local web app (127.0.0.1:8770) for status, loading and switching the model, token savings, logs, and the **Hermes** tab: the Hermes Webapp (browser Hermes Desktop) with live thinking and tool calls, every Hermes session, skills and routines; plus a classic chat with images for vision models. Reachable from your phone over Tailscale Serve, tailnet only. |
| [`lab/`](lab) | A playground for trying models in Ollama: streaming chat, one-shot prompts, side-by-side comparisons, a benchmark (`bench.py`) and a blind A/B test. The model comparisons behind the default choice are in [docs/model-notes.md](docs/model-notes.md). |
| [`skills/hermes-delegate/`](skills/hermes-delegate) | A Claude skill that teaches Claude when to delegate to Hermes, how to brief it, and how to use its answer. |

<p align="center"><img src="docs/img/architecture.svg" alt="Architecture: Claude reaches the delegate MCP server in the hermes-box sandbox through Tailscale Funnel; Hermes Agent there uses the internet and reaches Ollama only through ollama-guard; the Hermes Console is reachable from your devices through Tailscale Serve; lab/ talks to Ollama directly." width="900"></p>

## What you need

- Windows 11 with an NVIDIA GPU (8 GB VRAM is enough for the default model) and 16 GB+ RAM.
- [Ollama](https://ollama.com), [Docker Desktop](https://www.docker.com/products/docker-desktop/),
  Python 3.11+, and [Tailscale](https://tailscale.com) if Claude or your phone should reach it.
- A [Tavily](https://tavily.com) API key for Hermes's web search (use a separate key with a low cap).
- A Claude plan that supports custom connectors, for the delegation part.

## Quick start

The full walk-through is in [docs/setup.md](docs/setup.md). In short:

```powershell
git clone https://github.com/AlexRAtrio/hermes-local-stack
cd hermes-local-stack
# 1. Model: Qwen3.5 9B with a 64K context, text-only (see lab/ and delegate/ READMEs)
# 2. delegate\: venv, .\new-token.ps1, .\install-autostart.ps1, docker compose up -d --build, .\push-token.ps1
# 3. docker exec -it hermes-box hermes setup   (endpoint http://host.docker.internal:11435/v1 + Tavily key)
# 4. tailscale funnel --bg 8765, then add the custom connector in claude.ai
# 5. console\: .\make-shortcut.ps1
```

Then ask Claude to "use Hermes" for a research question, or install the [skill](skills/hermes-delegate) so
it does that on its own when it fits.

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
to a hosted research model service first and falls back to the local model. It is not maintained alongside
`main`.

Model choices and the benchmarks behind the defaults are in [docs/model-notes.md](docs/model-notes.md).

## License

[MIT](LICENSE). Hermes Agent, Ollama and the models have their own licenses.
Contributions welcome: see [CONTRIBUTING.md](CONTRIBUTING.md) and the [code of conduct](CODE_OF_CONDUCT.md).
