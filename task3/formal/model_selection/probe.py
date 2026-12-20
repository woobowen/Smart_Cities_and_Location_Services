"""Opt-in synthetic probes. Uses no course data."""
import argparse
import json
from pathlib import Path

from .planners import Local, cloud, smoke


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", choices=("ecnu-plus", "ecnu-max", "qwen"))
    parser.add_argument("--gguf", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--online", action="store_true")
    parser.add_argument("--native-only", action="store_true")
    args = parser.parse_args()
    if args.model != "qwen" and not args.online:
        parser.error("ECNU requires --online")
    if args.model == "qwen" and args.gguf is None:
        parser.error("Qwen requires --gguf")
    if args.native_only and args.model == "qwen":
        parser.error("--native-only is an ECNU probe")
    args.output.mkdir(mode=0o700, parents=True, exist_ok=True)
    label = f"smoke-{args.model}" + ("-native" if args.native_only else "")
    with (args.output / f"{label}.json").open("x", encoding="utf-8") as out:
        if args.model == "qwen":
            model = Local(args.gguf)
            result = {"config": model.config, "load_seconds": model.load_seconds,
                      "text": smoke(lambda messages, _turn: model(messages))}
        else:
            def native(messages, turn, **kw):
                return cloud(args.model, messages, args.output.parent / "ledger",
                             f"{label}/native/{turn}", **kw)
            def text(messages, turn):
                return cloud(args.model, messages, args.output.parent / "ledger",
                             f"smoke-{args.model}/text/{turn}")
            result = {"native": smoke(native, native=True)}
            if not args.native_only:
                result["text"] = smoke(text)
        json.dump(result, out, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
