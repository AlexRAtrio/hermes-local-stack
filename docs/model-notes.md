# Model notes and benchmarks

These are measurements and observations from the machine this stack was built on: a Windows laptop with an
8 GB RTX 4070 Laptop GPU and 31 GB of RAM, in December 2026. Your numbers will differ. They are here to
explain the defaults and to save you some trial and error. Model names are Ollama tags at that time.

## Ollama settings

- **`OLLAMA_KV_CACHE_TYPE=q8_0`** and **`OLLAMA_FLASH_ATTENTION=1`** (user environment variables; restart
  Ollama after changing them). The 64K context's cache takes about half the memory, so more of the model fits
  on the GPU: the 9B went from 27% to 15% on the CPU and from ~23 to ~31 tok/s, reading the 7.6K-token
  prompt in 5.8 s instead of 10 s.
- **CPU thread caps** (`num_thread`, set with `ollama create <m> --from <m>` or the API's `parameters`):
  4 on `qwen3.5-9b-agent`, 6 on the 35B models, so Windows keeps free cores. The 9B lost nothing; a 35B
  model wrote ~21 tok/s instead of ~28. Rebuilding a model from a fresh download drops
  these; set them again.
- If a display is driven by the same GPU, anything on it waits while the model keeps the GPU busy. These
  settings shorten that, but can't remove it.

Strip the projector from any model with vision: Ollama's memory fit doesn't count it and its image buffers, so
loading can fail with `CUDA error: out of memory` even with `OLLAMA_GPU_OVERHEAD=2147483648` (2 GB headroom, also
set). The console's Model tab doesn't do this for you.

## Why Qwen3.5 9B is the default

Tested 4–13 Dec 2026; the numbers are in the benchmarks below.

- **Qwen 3.6 35B-A3B** (22 GB) is a stronger model, but it runs ~82% on the
  CPU and needs 22 GB of RAM (as did the 2-bit Qwen 4 below). With Chrome open only ~6–10 GB is free, so Windows
  swapped and the PC became nearly unusable. Reading a 7.6K-token prompt took ~29 s, and a long research task
  on Qwen 4 ran past the 15-minute budget (two context compactions alone took ~7.5 min).
- **Qwen 4 35B-A3B Uncensored** (AtomicChat, `qwen4u-agent`, 2-bit AD-IQ2_XXS, 23 GB; tested 12 Dec 2026) is
  worth picking in the console's Model tab when RAM is free. Same pattern: ~79% on the CPU, ~60 s
  to load, 13 s to read the 7.6K-token prompt, 19–26 tok/s; a short Hermes task took 90 s (4 tool calls).
  Ollama imports its two GGUF shards directly (two `FROM` lines) but refuses its optional LoRA adapter.
  **`qwen4u-vision`** is the same model plus the base release's vision projector
  (`mmproj-Qwen4-35B-A3B-F16.gguf`, 0.9 GB, from the same Hugging Face repo): three `FROM` lines (the two
  shards under their llama.cpp names, then the projector). `FROM qwen4u-agent` plus a projector line silently
  drops the projector. It loads (82/18 CPU/GPU); an image costs ~280 tokens at 640×400; it read shapes and text
  correctly. In the console chat, "find the price of the product in this image and total the order" took
  116 s (2 searches, 1 page read): right product, right quantity, sourced answer. The uncensoring was tested on
  text only by AtomicChat; the projector is unchanged from the original model.
- **Qwen3.5 9B** read the same prompt in ~7 s, writes ~23 tok/s, and finished a 5-part research task in 3 min
  (5 tool calls) with CPU at 26–72% and no swapping.
- **Qwen3.5 4B** (`qwen3.5-4b-agent`, tested 12 Dec 2026) runs fully on the GPU (5 GB), writes
  40–53 tok/s and reads the 7.6K-token prompt in 6–9 s. In Hermes: the research task in 2.5 min (8 tool
  calls) but with two wrong details (tool-call format, GGUF availability); a short lookup in 49 s, correct.
  No clear advantage over the 9B.
- **DR Tulu 2 4B** (Ai2's research model, Q6_K) ran fully on the GPU at ~53 tok/s and searched quickly, but
  can't do Hermes's context compaction: asked to summarise, it emitted a broken tool call and Hermes hung. It
  was trained for its own 2-tool harness, not a general agent.
- **Qwen 4 35B-A3B 2-bit, Hermes 4 14B, Devstral Small 2**: too big or too slow for this GPU.


## Benchmarks (lab/bench.py)

Results for qwen3.6 35B-A3B, 3 Dec 2026 (TTFT in seconds / generation in tokens/s):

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
short prompt / at 7.6K). `-Model` also takes a
`.gguf` path, for a model that isn't in Ollama.

| model | file | CPU/GPU | short | cold 7.6K | new chat | follow-up | generation | AA index v5 |
|---|---|---|---|---|---|---|---|---|
| Qwen 4 35B-A3B (Unsloth 2-bit) | UD-IQ2_XXS, 23 GB | 82/18 | 2.7 | **12.8** | 3.2 | 3.0 | 24–32 / 22 | 25 (full precision) |
| Qwen 4 35B-A3B Uncensored (AtomicChat) | AD-IQ2_XXS, 23 GB | 79/21 | 2.6 | 13.3 | 3.1 | 2.6 | 19–22 / 26 | 25 (base, full precision) |
| **Qwen3.5 9B** (`qwen3.5-9b-agent`, the default) | Q4_K_M, 5.2 GB (8.5 GB loaded) | 27/73 | 2.4 | **7.2** | 2.7 | 2.5 | 23 / 20 | not listed |
| Qwen3.5 4B | Q4_K_M, 2.6 GB (5 GB loaded) | 0/100 | 2.9 | 7.9 | 3.7 | 4.9 | **53 / 40** | not listed |
| DR Tulu 2 4B (Ai2 research agent) | Q6_K, 3.7 GB (6 GB loaded) | 0/100 | 2.2 | 4.6 | 2.5 | 2.3 | **53 / 51** | not listed |
| Qwen 3.6 35B-A3B | Q4_K_M, 22 GB | 82/18 | 2.5 | 29.2 | 4.2 | 2.5 | **44–50 / 38–46** | not yet scored |
| Hermes 4 14B | Q4_K_M, 9 GB (max 40K) | 62/38 | 2.6 | 14.6 | 3.4 | 3.9 | 6.5 / 4 | not listed |
| Devstral Small 2 (24B) | 15 GB | 79/21 | 3.0 | 24.8 | 3.4 | 3.8 | 4 / 3 | not yet scored |

Qwen 3.6 needs 22 GB of RAM: with a browser open the laptop swapped and became nearly unusable during Hermes
tasks, so the default is Qwen3.5 9B (a 5-part research task took 3 min, PC responsive). Qwen3.5 4B fits fully on the GPU and writes about twice as fast, but
isn't faster to answer: its 7.6K-token reads took 6–9 s and its TTFTs were a bit higher than 9B's (it thinks longer before answering).
In Hermes it finished the same research task in 2.5 min (8 tool calls), with two factual slips the 9B didn't make. DR Tulu 2 is the
fastest, but in Hermes it broke on context compaction (a malformed tool call, then a hang); see "Why this model" above. Hermes 4 14B and Devstral Small 2 spill to the CPU and write 7–12× slower. Qwen 4 on llama.cpp directly (the two Unsloth
files, automatic GPU fit) measured about the same: 31 tok/s, 13.5 s cold. Don't pass `-ot
per_layer_token_embd=CPU` here: it disables the automatic fit and halved the speed (14 tok/s).
