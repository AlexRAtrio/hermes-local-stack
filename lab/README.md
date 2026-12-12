# local-llm-lab

Part of [local-ai-stack](https://github.com/AlexRAtrio/local-ai-stack), next to
[hermes-delegate](https://github.com/AlexRAtrio/hermes-delegate) and
[hermes-console](https://github.com/AlexRAtrio/hermes-console), which share this laptop's Ollama.

A small playground for local models served by [Ollama](https://ollama.com), using the
`openai` Python client against Ollama's OpenAI-compatible endpoint
(`http://localhost:11434/v1`).

| script | what it does |
|---|---|
| `chat.py` | interactive streaming chat with slash commands and tokens/sec after each reply |
| `ask.py` | one-shot prompt from args or stdin; prints only the answer (pipe-friendly) |
| `compare.py` | same prompt to each model in turn; writes answers plus timing to `runs/<timestamp>.md` |
| `ab.py` | blind A/B test of two models in the browser: you rate lag, speed and quality, then see which was which |

Model aliases, sampling defaults and system-prompt presets live in [`config.yaml`](config.yaml).
Every conversation is saved as JSON in `logs/` (gitignored).

> **Model weights are not in this repo.** Ollama keeps them in its own storage
> (`%USERPROFILE%\.ollama\models` by default, or wherever `OLLAMA_MODELS` points).
> This repo only holds code and config.

## Setup (PowerShell)

Requires Python 3.11+ and Ollama running on `http://localhost:11434`.

```powershell
ollama pull qwen3.5:9b            # the default, then make the text-only qwen3.5-9b-agent from it
```

Only text-only `-agent` builds are kept: each with a 64K context and without the vision projector, which
crashes GPU loading here. How to make one, and then drop the vision original: hermes-delegate README, "The model".

```powershell

cd local-llm-lab
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

If `Activate.ps1` is blocked by the execution policy, either run
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once, or skip activation and call
`.\.venv\Scripts\python.exe chat.py` directly.

## Usage

### chat

```powershell
python chat.py                                  # qwen9 (Qwen3.5 9B), "neutral" system prompt
python chat.py --no-think                       # hide <think> blocks (still logged)
python chat.py --system coder
python chat.py --system "Answer only in Catalan."
```

Inside the chat:

```
/model qwen          switch model, keep history       (/model alone lists them)
/system concise      preset name or literal text      (/system alone shows it)
/reset               clear history, start a new log file
/save [path]         write the JSON now (it's also saved after every reply)
/quit
```

After each reply you get a line like
`[412 tok | 38.5 tok/s | first token 0.61s | total 11.31s]`.
tok/s is generation speed (completion tokens divided by time after the first token).
If Ollama doesn't report token usage the numbers are prefixed with `~` and count
streamed chunks instead.

### ask

```powershell
python ask.py "what does git reflog do? one paragraph"
python ask.py -s concise "capital of Australia?"
Get-Content .\traceback.txt | python ask.py "explain this error"
git diff | python ask.py -s coder "review this diff" > review.md
python ask.py --stats "hello"        # timing goes to stderr, answer to stdout
```

`ask.py` hides `<think>` blocks by default; add `--think` to see them.

### compare

```powershell
python compare.py "write a python function that merges overlapping intervals"
Get-Content .\prompt.txt | python compare.py -s coder
python compare.py --models qwen9 qwen4u "..."     # aliases from config.yaml
```

Models run one after another (they don't fit in memory together) and each one is
unloaded when it's done. The report path is printed at the end. The first-token time
includes loading the model into memory.

### ab: blind A/B test

```powershell
python ab.py            # opens http://127.0.0.1:8780
python ab.py --report   # tally of all rated rounds
```

Compares the two models in `config.yaml` → `ab.models`. Each round randomly makes one of them A and the
other B, then runs them one after the other on your prompt, each loaded on its own (Ollama is emptied
first). Use the laptop as usual while a side runs, to judge the lag. Two modes:

- **Chat**: the prompt goes straight to the model (~1 min a side).
- **Hermes task**: Hermes is switched to that model and does your prompt as a delegated research task
  (minutes a side). Hermes stays on whichever model ran last: switch it back in hermes-console's Model tab.

You rate both sides 1–5 on lag, speed and quality and pick a winner. Only then does the page show which
model was which, with the measurements: load time, time to first token, tokens/s, CPU/GPU split, CPU load
and lowest free RAM while it ran, and the page's own longest freeze (a direct measure of lag). Every rated
round goes to `runs/ab.jsonl`; the Results tab and `--report` add them up.

### bench: Ollama vs llama.cpp

`bench.py` sends the same requests to any OpenAI-compatible server and records time to first token
(TTFT) and generation speed in `runs/bench.jsonl`. Four scenarios: a short prompt, a cold ~7.6K-token
agent-style prompt (instructions plus tool schemas, like Hermes's), a new chat with the same
instructions, and a follow-up.

`llamacpp.ps1` runs llama.cpp's `llama-server` on the model file Ollama already has, using the
`llama-server.exe` that ships inside Ollama. Nothing is downloaded. Only one of the two servers can
have the model loaded at a time, so unload it from Ollama first (hermes-console → Overview → Unload).

```powershell
.\llamacpp.ps1 -Extra '-ub','2048'        # terminal 1: llama.cpp on port 8090 (Ctrl+C to stop)
python bench.py llamacpp --label "llama.cpp -ub 2048"
# stop it, load the model in Ollama again, then:
python bench.py ollama
python bench.py --report
```

Results for qwen3.6 35B-A3B on this laptop, 3 Dec 2026 (TTFT in seconds / generation in tokens/s):

| scenario | Ollama | llama.cpp, Ollama-like flags | llama.cpp `-ub 2048` |
|---|---|---|---|
| short | 3.3 / 41 | 2.7 / 44 | 3.5 / 36 |
| cold 7.6K prompt | 28.4 / 43 | 39.2 / 42 * | **23.1** / 44 |
| new chat, same instructions | 4.2 / 32 | 3.8 / 38 | 2.4 / 36 |
| follow-up | 2.5 / 31 | 2.7 / 43 | 2.7 / 40 |

\* first long request after loading, while the weights were still being read from disk.

Both servers run the same llama.cpp engine, so they're within noise of each other, with one
exception. A bigger batch (`-ub 2048`; Ollama uses 512) reads long prompts about 20% faster.
Both servers reuse the cached instructions when a new chat starts, so a new chat costs seconds,
not a full re-read.

Models compared on Ollama, 4–12 Dec 2026, all at 64K context (TTFT in seconds; generation in tokens/s, at a
short prompt / at 7.6K). Qwen3.5 9B, Qwen3.5 4B and Qwen 4 Uncensored are kept; the others (Qwen 3.6 included) were removed afterwards. `-Model` also takes a
`.gguf` path, for a model that isn't in Ollama.

| model | file | CPU/GPU | short | cold 7.6K | new chat | follow-up | generation | AA index v5 |
|---|---|---|---|---|---|---|---|---|
| Qwen 4 35B-A3B (Unsloth 2-bit) | UD-IQ2_XXS, 23 GB | 82/18 | 2.7 | **12.8** | 3.2 | 3.0 | 24–32 / 22 | 25 (full precision) |
| Qwen 4 35B-A3B Uncensored (AtomicChat, `qwen4u-agent`, kept; `qwen4u-vision` = same + image input) | AD-IQ2_XXS, 23 GB | 79/21 | 2.6 | 13.3 | 3.1 | 2.6 | 19–22 / 26 | 25 (base, full precision) |
| **Qwen3.5 9B** (`qwen3.5-9b-agent`, kept; Hermes's model) | Q4_K_M, 5.2 GB (8.5 GB loaded) | 27/73 | 2.4 | **7.2** | 2.7 | 2.5 | 23 / 20 | not listed |
| Qwen3.5 4B (`qwen3.5-4b-agent`, kept) | Q4_K_M, 2.6 GB (5 GB loaded) | 0/100 | 2.9 | 7.9 | 3.7 | 4.9 | **53 / 40** | not listed |
| DR Tulu 2 4B (Ai2 research agent) | Q6_K, 3.7 GB (6 GB loaded) | 0/100 | 2.2 | 4.6 | 2.5 | 2.3 | **53 / 51** | not listed |
| Qwen 3.6 35B-A3B (removed) | Q4_K_M, 22 GB | 82/18 | 2.5 | 29.2 | 4.2 | 2.5 | **44–50 / 38–46** | not yet scored |
| Hermes 4 14B | Q4_K_M, 9 GB (max 40K) | 62/38 | 2.6 | 14.6 | 3.4 | 3.9 | 6.5 / 4 | not listed |
| Devstral Small 2 (24B) | 15 GB | 79/21 | 3.0 | 24.8 | 3.4 | 3.8 | 4 / 3 | not yet scored |

Qwen 3.6 needs 22 GB of RAM: with a browser open the laptop swapped and became nearly unusable during Hermes
tasks, so Hermes now uses Qwen3.5 9B (a 5-part research task took 3 min, PC responsive). Qwen3.5 4B fits fully on the GPU and writes about twice as fast, but
isn't faster to answer: its 7.6K-token reads took 6–9 s and its TTFTs were a bit higher than 9B's (it thinks longer before answering).
In Hermes it finished the same research task in 2.5 min (8 tool calls), with two factual slips the 9B didn't make. DR Tulu 2 is the
fastest, but in Hermes it broke on context compaction (a malformed tool call, then a hang); see the
hermes-delegate README. Hermes 4 14B and Devstral Small 2 spill to the CPU and write 7–12× slower. Qwen 4 on llama.cpp directly (the two Unsloth
files, automatic GPU fit) measured about the same: 31 tok/s, 13.5 s cold. Don't pass `-ot
per_layer_token_embd=CPU` here: it disables the automatic fit and halved the speed (14 tok/s).

### tests

```powershell
pytest
```

The tests use a fake client; they never call a model.

## Errors

If Ollama isn't running you get `can't reach Ollama at http://localhost:11434/v1 ...`.
If a model isn't pulled you get the exact command, e.g.
`ollama pull qwen3.5:9b`.

## Notes

- **`top_k`** is sent through `extra_body` as requested in `config.yaml`. Ollama's
  OpenAI-compatible endpoint documents only a subset of sampling options, so it may
  ignore `top_k`. If that matters, bake it into a custom model with a Modelfile
  (`PARAMETER top_k 20`) and point the alias at that.
- To add a model: `ollama pull <name>`, then add an alias under `models:` in `config.yaml`.
