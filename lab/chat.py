"""Interactive streaming chat with a local Ollama model.

    python chat.py [--model devstral|hermes] [--system coder|neutral|concise|"literal text"] [--no-think]
"""
import argparse
import sys
from datetime import datetime
from pathlib import Path

import lab

HELP = """commands:
  /model [alias]          show or switch the model (history is kept)
  /system [preset|text]   show or set the system prompt (history is kept)
  /reset                  clear the history and start a new log file
  /save [path]            write the conversation JSON now (it's also saved after every reply)
  /quit                   exit (Ctrl+C at the prompt works too)"""


def new_session(model: dict, system: str) -> dict:
    return {
        "path": lab.new_log_path("chat"),
        "started": datetime.now().isoformat(timespec="seconds"),
        "model": model,
        "system": system,
        "messages": [],  # user/assistant turns; assistant turns also carry model, thinking, stats
    }


def log_data(s: dict) -> dict:
    return {
        "tool": "chat",
        "started": s["started"],
        "model": s["model"]["name"],
        "system": s["system"],
        "messages": s["messages"],
    }


def api_messages(s: dict) -> list[dict]:
    msgs = [{"role": "system", "content": s["system"]}] if s["system"] else []
    return msgs + [{"role": m["role"], "content": m["content"]} for m in s["messages"]]


def handle_command(line: str, s: dict, cfg: dict, client) -> bool:
    """Run a slash command. Returns False when the chat should end."""
    cmd, _, arg = line.partition(" ")
    arg = arg.strip()
    if cmd in ("/quit", "/exit", "/q"):
        return False
    if cmd == "/model":
        if not arg:
            print(f"current: {s['model']['alias']} ({s['model']['name']}); available: {', '.join(cfg['models'])}")
        else:
            model = lab.get_model(cfg, arg)
            lab.check_ready(client, model)
            s["model"] = model
            print(f"switched to {model['alias']} ({model['name']})")
    elif cmd == "/system":
        if not arg:
            print(f"system: {s['system'] or '(none)'}")
        else:
            s["system"] = lab.resolve_system(cfg, arg)
            print(f"system set: {s['system']}")
    elif cmd == "/reset":
        s.update(new_session(s["model"], s["system"]))
        print("history cleared")
    elif cmd == "/save":
        path = Path(arg) if arg else s["path"]
        print(f"saved {lab.save_json(path, log_data(s))}")
    else:
        print(HELP)
    return True


def run(cfg: dict, args) -> None:
    client = lab.make_client(cfg)
    model = lab.get_model(cfg, args.model)
    lab.check_ready(client, model)
    s = new_session(model, lab.resolve_system(cfg, args.system))
    print(f"chatting with {model['alias']} ({model['name']}). /help for commands.")

    while True:
        try:
            line = input("\nyou> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not line:
            continue
        if line.startswith("/"):
            try:
                if not handle_command(line, s, cfg, client):
                    break
            except lab.LabError as e:
                print(f"error: {e}")
            continue

        s["messages"].append({"role": "user", "content": line})
        print(f"\n{s['model']['alias']}> ", end="", flush=True)
        try:
            r = lab.stream_chat(client, s["model"], api_messages(s), hide_think=args.no_think,
                                on_text=lambda t: print(t, end="", flush=True))
        except KeyboardInterrupt:
            print("\n[interrupted]")
            s["messages"].pop()
            continue
        except lab.LabError as e:
            print(f"\nerror: {e}")
            s["messages"].pop()
            continue
        print(f"\n[{lab.format_stats(r)}]")

        stats = {k: r[k] for k in ("ttft_s", "total_s", "prompt_tokens", "completion_tokens",
                                   "tokens_estimated", "tokens_per_s")}
        s["messages"].append({"role": "assistant", "content": r["answer"], "model": r["model"],
                              "thinking": r["thinking"], "stats": stats})
        lab.save_json(s["path"], log_data(s))

    if s["messages"]:
        print(f"conversation saved to {s['path']}")


def main() -> None:
    lab.setup_console()
    cfg = lab.load_config()
    p = argparse.ArgumentParser(description="Interactive chat with a local Ollama model.")
    p.add_argument("--model", "-m", default=cfg["default_model"], help=f"one of: {', '.join(cfg['models'])}")
    p.add_argument("--system", "-s", help=f"preset ({', '.join(cfg['system_presets'])}) or literal text")
    p.add_argument("--no-think", action="store_true", help="hide <think> blocks (they are still logged)")
    args = p.parse_args()
    try:
        run(cfg, args)
    except lab.LabError as e:
        sys.exit(f"error: {e}")


if __name__ == "__main__":
    main()
