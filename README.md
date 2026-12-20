# hermes-local-stack

[![tests](https://github.com/AlexRAtrio/hermes-local-stack/actions/workflows/tests.yml/badge.svg)](https://github.com/AlexRAtrio/hermes-local-stack/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

> **This is the `anthropic` branch**, an experimental variant: one switch in the console runs everything on the
> local model, Helmholtz Blablador or the Anthropic API. For the local-only setup, use
> [`main`](https://github.com/AlexRAtrio/hermes-local-stack/tree/main).

Run an open-weights model on your own Windows PC and put it to work for Claude. Claude (claude.ai on the
web, phone or desktop) hands web research and small scripting jobs to
[Hermes Agent](https://github.com/NousResearch/hermes-agent), which runs on your machine in an isolated
Docker container with a local model in [Ollama](https://ollama.com), with
[Blablador](https://helmholtz-blablador.fz-juelich.de)'s free research models, or with Claude through the
Anthropic API: one switch in the console picks which, for everything. Claude spends tokens on a short brief
and the final answer instead of on every search and page read.

Built and used daily on a laptop with an 8 GB RTX 4070 and 31 GB RAM. It is **Windows-first** (PowerShell
scripts, Task Scheduler, a desktop icon); the Python and Docker parts are portable, and Linux/macOS help is
welcome.

| folder | what it is |
|---|---|
| [`delegate/`](delegate) | **hermes-delegate**: the MCP server Claude connects to (`delegate_task`, `get_task_result`, `list_tasks`, `cancel_task`), Hermes in the isolated **hermes-box** container with an egress firewall, two remote backends besides the local model (blablador-guard and anthropic-guard, inside the container, hold the keys; the Anthropic one also enforces spending limits), and a Windows helper (ollama-guard, keep-warm, keep-awake, and a desktop icon that shows whether the model is loaded). Token-savings report and a printable cheat sheet. |
| [`console/`](console) | **Hermes Console**: a local web app (127.0.0.1:8770) with the **Local / Blablador / Anthropic** switch, for status, loading and switching the model, token savings, logs, and the **Hermes** tab: the Hermes Webapp (browser Hermes Desktop) with live thinking and tool calls, every Hermes session, skills and routines; plus a classic chat with images for vision models. Reachable from your phone over Tailscale Serve, tailnet only. |
| [`lab/`](lab) | A playground for trying models in Ollama: streaming chat, one-shot prompts, side-by-side comparisons, a benchmark (`bench.py`) and a blind A/B test. The model comparisons behind the default choice are in its README. |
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
git clone https://github.com/AlexRAtrio/hermes-local-stack; cd hermes-local-stack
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
or deleting models. The Blablador and Anthropic keys are held by guards inside the
container that Hermes can use but not read. With either of those selected, briefs, chats and the pages Hermes
reads go to FZ Jülich or Anthropic, so switch to Local for private work. The MCP endpoint is public through Tailscale Funnel and protected by a 48-byte bearer
token; the console is never put on Funnel. Read [SECURITY.md](SECURITY.md) before you expose anything.

## Tests

```powershell
cd lab;      python -m pytest -q tests    # 10 tests
cd delegate; python -m pytest -q tests    # 43 tests (fake Hermes, Blablador and Anthropic; no model, no network)
cd console;  python -m pytest -q tests    # 15 tests
```

CI runs them on Windows and Linux.

## History

This repo merges four repos that started as one person's setup in December 2026 (local-llm-lab,
hermes-delegate, hermes-console and an index repo), with their history kept. Dates, model names and
measurements in the READMEs are from that laptop.

## License

[MIT](LICENSE). Hermes Agent, Ollama and the models have their own licenses.

Blablador backend: [Helmholtz Blablador](https://helmholtz-blablador.fz-juelich.de), the large language model
service of the Jülich Supercomputing Centre (JSC) at Forschungszentrum Jülich, free for academic use; not
affiliated. Its models keep their own licences, Blablador's terms apply (no commercial use without FZJ's
permission), and you need your own key. Credits, links and how to acknowledge it:
[delegate README](delegate/README.md#blablador-backend).
Contributions welcome: see [CONTRIBUTING.md](CONTRIBUTING.md) and the [code of conduct](CODE_OF_CONDUCT.md).
