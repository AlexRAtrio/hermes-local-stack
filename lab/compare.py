r"""Send the same prompt to each model in turn and write a report to runs/<timestamp>.md.

    python compare.py "write a python function that merges overlapping intervals"
    Get-Content .\prompt.txt | python compare.py -s coder

Models run one after the other and each is unloaded afterwards, since they don't
fit in memory together.
"""
import argparse
import sys
from datetime import datetime

import lab


def quote(text: str) -> str:
    return "\n".join("> " + line for line in text.splitlines())


def render(prompt: str, system: str, models: list[dict], results: list[dict], when: datetime) -> str:
    out = [f"# Compare run {when:%Y-%m-%d %H:%M:%S}", "", "**Prompt**", "", quote(prompt), ""]
    out += ["**System**", "", quote(system) if system else "_(none)_", ""]
    out += ["| model | first token | total | tokens | tok/s |", "|---|---|---|---|---|"]
    for r in results:
        approx = "~" if r["tokens_estimated"] else ""
        out.append(f"| {r['alias']} | {r['ttft_s']:.2f}s | {r['total_s']:.2f}s | "
                   f"{approx}{r['completion_tokens']} | {approx}{r['tokens_per_s']} |")
    out += ["", "_First-token time includes loading the model into memory._", ""]
    for m, r in zip(models, results):
        params = {**m.get("params", {}), **m.get("extra_body", {})}
        out += [f"## {r['alias']} (`{r['model']}`)", "",
                "params: " + ", ".join(f"{k}={v}" for k, v in params.items()), "", r["answer"], ""]
        if r["thinking"]:
            out += ["<details><summary>thinking</summary>", "", r["thinking"], "", "</details>", ""]
    return "\n".join(out)


def main() -> None:
    lab.setup_console()
    cfg = lab.load_config()
    p = argparse.ArgumentParser(description="Compare local models on one prompt.")
    p.add_argument("prompt", nargs="*", help="prompt text; piped stdin is appended after it")
    p.add_argument("--models", nargs="+", default=list(cfg["models"]), help="aliases to run, in order")
    p.add_argument("--system", "-s", help=f"preset ({', '.join(cfg['system_presets'])}) or literal text")
    args = p.parse_args()

    prompt = " ".join(args.prompt)
    if not sys.stdin.isatty():
        piped = sys.stdin.read()
        prompt = f"{prompt}\n\n{piped}" if prompt and piped.strip() else (prompt or piped)
    if not prompt.strip():
        p.error("no prompt: pass it as arguments or pipe it on stdin")

    system = lab.resolve_system(cfg, args.system)
    messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
    when = datetime.now()
    try:
        client = lab.make_client(cfg)
        models = [lab.get_model(cfg, a) for a in args.models]
        for m in models:  # fail before spending minutes on the first model
            lab.check_ready(client, m)
        results = []
        for m in models:
            print(f"[{m['alias']}] generating...", file=sys.stderr, flush=True)
            r = lab.stream_chat(client, m, messages, hide_think=True)
            print(f"[{m['alias']}] {lab.format_stats(r)}", file=sys.stderr)
            results.append(r)
            lab.unload(cfg, m)
    except lab.LabError as e:
        sys.exit(f"error: {e}")

    lab.RUNS_DIR.mkdir(exist_ok=True)
    path = lab.RUNS_DIR / f"{when:%Y%m%d-%H%M%S}.md"
    path.write_text(render(prompt, system, models, results, when), encoding="utf-8")
    lab.save_json(lab.new_log_path("compare"), {
        "tool": "compare", "started": when.isoformat(timespec="seconds"),
        "system": system, "prompt": prompt, "results": results,
    })
    print(path)


if __name__ == "__main__":
    main()
