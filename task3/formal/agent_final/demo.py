"""Offline display of a selected, real school-model session."""

from datetime import datetime, timedelta
import json
from pathlib import Path

REPLAY = Path(__file__).with_name("replay.json")


def load_replay():
    record = json.loads(REPLAY.read_text(encoding="utf-8"))
    final = record["answer"]
    steps = record["tools"]
    prediction = [step for step in steps if step["action"] == "predict_outflow"][-1]
    start = datetime.fromisoformat(final["date"] + "T" + final["start_time"])
    windows = [f"{start + i * timedelta(minutes=30):%H:%M}-"
               f"{start + (i + 1) * timedelta(minutes=30):%H:%M}" for i in range(6)]
    if (record["mode"] != "真实会话的离线回放"
            or [row[0] for row in final["rows"]] != windows
            or final["rows"] != prediction["rows"]
            or final["direction"] != "出站" or final["unit"] != "人次"):
        raise ValueError("Replay key or displayed forecast mismatch")
    return record


def render(record):
    final = record["answer"]
    lines = [f'# {record["mode"]}', "",
             f'{record["question"]}', "",
             f'请求模型 `{record["requested_model"]}`，接口返回 `{record["returned_model"]}`。',
             "", "## 模型实际选择的工具", ""]
    for tool in record["tools"]:
        args = json.dumps(tool["arguments"], ensure_ascii=False, separators=(",", ":"))
        lines.append(f'- `{tool["action"]}({args})` · {tool["status"]} · {tool["observation"]}')
    lines += ["", "## 六个半小时窗", "", "| 时间（上海） | 出站预测（人次） |", "|---|---:|"]
    lines.extend(f"| {window} | {value:.1f} |" for window, value in final["rows"])
    lines += ["", "## 模型中文原答节选", "", final["note"]]
    return "\n".join(lines)


if __name__ == "__main__":
    print(render(load_replay()))
