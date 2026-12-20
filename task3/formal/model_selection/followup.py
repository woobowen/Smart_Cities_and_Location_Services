"""One separately recorded follow-up on the original positive-gate case."""
import argparse
import json
import os
from pathlib import Path
from types import SimpleNamespace

from .planners import JSON_OBJECT, cloud
from .run import Development, MODELS, PROMPT, hash_file, require, save_json, session, utc

CLARIFICATION = (
    "正文可直接用站号，也可照题干或回执原样称呼站名。请勿自行翻译站名。"
    "POI 仅据回执举一两项，活动只写查到的场馆和列项。"
    "分别交代站点向量缓存是否实际使用与本站活动分支是否启用。"
    "说明活动门的距离衰减含义和因果限制即可。"
)
LABEL = "ecnu-plus-P-followup"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assets", type=Path, required=True,
                        help="Allowlisted root with teacher, reference.json, data, text and runs.")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--online", action="store_true")
    args = parser.parse_args()
    if not args.online:
        parser.error("school inference requires --online")
    os.umask(0o077)
    out = args.output
    require(all((out / f"{model}-{case}.json").is_file()
                for model in MODELS for case in ("P", "Z")), "INITIAL_SESSIONS_REQUIRED")
    assets = args.assets
    dev = Development(SimpleNamespace(teacher=assets / "teacher", reference=assets / "reference.json",
                                      data=assets / "data", text=assets / "text", runs=assets / "runs"))
    prompt = PROMPT.read_text(encoding="utf-8").strip() + "\n" + CLARIFICATION
    with (out / "followup-plan.json").open("x", encoding="utf-8") as stream:
        json.dump({"reason": "首次正门会话完成工具链和六窗，但中文将原回执英文站名自行音译。",
                   "only_change": "通用中文表述补充提示", "question_case": "P",
                   "frozen_utc": utc(), "baseline_prompt_sha256": hash_file(PROMPT),
                   "added_instruction": CLARIFICATION, "prompt": prompt}, stream, ensure_ascii=False, indent=2)

    def generate(messages, turn):
        return cloud("ecnu-plus", messages, out.parent / "ledger", f"{LABEL}/{turn}",
                     response_format=JSON_OBJECT)
    session(out, dev, "ecnu-plus", LABEL, "P", generate, prompt)
    save_json(out / "forward-followup.json", dev.forwards)


if __name__ == "__main__":
    main()
