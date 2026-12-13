# local-ai-stack

Running open-weights models on my laptop (RTX 4070 Laptop 8 GB, 31 GB RAM, Windows 11) and putting them to
work: as a playground, as a research agent that Claude can delegate to, and from a small local console.
This repo is the index; the code lives in the repos below, all tagged with the topic
[`local-ai-stack`](https://github.com/AlexRAtrio?tab=repositories&q=topic%3Alocal-ai-stack).

| repo | what it is | folder on the laptop |
|---|---|---|
| [local-llm-lab](https://github.com/AlexRAtrio/local-llm-lab) | Playground for Ollama models: streaming chat, one-shot prompts, side-by-side comparisons, model aliases | `C:\src\local-llm` |
| [hermes-delegate](https://github.com/AlexRAtrio/hermes-delegate) | Hermes Agent in an isolated Docker container (hermes-box), plus the MCP connector that lets Claude hand it research and small code tasks; Windows helper (Ollama guard, keep-warm, desktop icon colour); token-savings report; cheat sheet | `C:\src\hermes-delegate` |
| [hermes-console](https://github.com/AlexRAtrio/hermes-console) | Local web app: status, load/unload and switch the model, token savings, guide, logs, and direct chat with Hermes | `C:\src\hermes-console` |

```
                      claude.ai / phone ──HTTPS──▶ Tailscale Funnel
                                                       │
  hermes-console (127.0.0.1:8770) ──docker exec──▶ hermes-box ◀──────┘  (hermes-delegate)
          │                                         │  Hermes Agent, isolated: internet yes,
          │                                         │  your files / home network no
          ▼                                         ▼
       Ollama 127.0.0.1:11434  ◀── ollama-guard (model use only) ◀─┘
          ▲
  local-llm-lab (chat.py, ask.py, compare.py)
```

## Day to day

| | |
|---|---|
| Everything in one place | **Hermes Console** desktop icon (green H = model loaded, gray = not) |
| The model | `qwen3.5-9b-agent`: Qwen3.5 9B (Q4_K_M, ~7.4 GB loaded, 85% on the GPU), 64K context, text-only. Also installed, to load from the console: Qwen 4 35B-A3B Uncensored (2-bit, 23 GB, mostly on the CPU, so the laptop lags while it runs), plain or with image input (`qwen4u-vision`). Why, and the comparison with DR Tulu 2, Qwen 4 (2-bit), Hermes 4 14B and Devstral Small 2: hermes-delegate and local-llm-lab READMEs |
| From the Mac or phone | Tailscale on, same account → `https://your-pc.your-tailnet.ts.net:8443` |
| Load / unload the model | Console → Overview |
| Hermes from Claude | Ask Claude to "use Hermes" for web research or a small code job |
| Hermes in a terminal | `hermes` |
| Try models | `cd C:\src\local-llm; .\.venv\Scripts\python.exe chat.py` (don't run while Hermes is busy: they share Ollama) |
| Cheat sheet | `C:\src\hermes-work\hermes-cheatsheet.pdf` (source: hermes-delegate `docs/cheatsheet.py`) |

## Setting it up again

```powershell
.\clone-all.ps1      # clones the three repos next to this one, into the folders above
```

Then follow each repo's README, in order: local-llm-lab (Ollama and models), hermes-delegate (Docker
container, Windows helper, Tailscale, claude.ai connector), hermes-console (`.\make-shortcut.ps1`).
Secrets (`.env`, tokens, the Tavily key) are never in git: they're created during setup.
