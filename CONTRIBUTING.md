# Contributing

Issues and pull requests are welcome, especially Linux/macOS support, other GPUs and models.

- Run the three test suites (see the README) before opening a PR; CI runs them on Windows and Linux.
- Never commit `.env`, tokens, API keys, your tailnet hostname or personal paths. Use placeholders such as
  `<your-pc>.<your-tailnet>.ts.net`.
- Keep the security model intact: nothing new reachable from the container, and the console stays off
  Tailscale Funnel.
- If you change what calling agents read about Hermes (`WHEN`, `BRIEF`, `TRUST` in `delegate/server.py`), update
  `skills/hermes-delegate/SKILL.md` to match, and the other way round.
- Report measurements (tokens/s, RAM/VRAM from `ollama ps`, `bench.py` results) rather than impressions.
