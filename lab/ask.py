r"""One-shot prompt; prints only the answer, so it can be piped.

    python ask.py "explain git rebase in one paragraph"
    Get-Content .\error.txt | python ask.py -m hermes "what causes this?"
"""
import argparse
import sys
from datetime import datetime

import lab


def main() -> None:
    lab.setup_console()
    cfg = lab.load_config()
    p = argparse.ArgumentParser(description="One-shot prompt to a local Ollama model.")
    p.add_argument("prompt", nargs="*", help="prompt text; piped stdin is appended after it")
    p.add_argument("--model", "-m", default=cfg["default_model"], help=f"one of: {', '.join(cfg['models'])}")
    p.add_argument("--system", "-s", help=f"preset ({', '.join(cfg['system_presets'])}) or literal text")
    p.add_argument("--think", action="store_true", help="also print <think> blocks (hidden by default)")
    p.add_argument("--stats", action="store_true", help="print timing stats to stderr")
    args = p.parse_args()

    prompt = " ".join(args.prompt)
    if not sys.stdin.isatty():
        piped = sys.stdin.read()
        prompt = f"{prompt}\n\n{piped}" if prompt and piped.strip() else (prompt or piped)
    if not prompt.strip():
        p.error("no prompt: pass it as arguments or pipe it on stdin")

    system = lab.resolve_system(cfg, args.system)
    messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
    try:
        client = lab.make_client(cfg)
        model = lab.get_model(cfg, args.model)
        lab.check_ready(client, model)
        r = lab.stream_chat(client, model, messages, hide_think=not args.think,
                            on_text=lambda t: print(t, end="", flush=True))
    except lab.LabError as e:
        sys.exit(f"error: {e}")
    except KeyboardInterrupt:
        sys.exit(130)
    print(flush=True)
    if args.stats:
        print(lab.format_stats(r), file=sys.stderr)

    lab.save_json(lab.new_log_path("ask"), {
        "tool": "ask",
        "started": datetime.now().isoformat(timespec="seconds"),
        "model": r["model"],
        "system": system,
        "messages": messages[-1:] + [{"role": "assistant", "content": r["answer"], "thinking": r["thinking"]}],
        "stats": {k: v for k, v in r.items() if k not in ("answer", "thinking")},
    })


if __name__ == "__main__":
    main()
