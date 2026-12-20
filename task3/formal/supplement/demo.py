"""One bounded CPU-only classroom conversation on the fixed A0c validation origin."""
import argparse
from importlib.metadata import version
import json
import os
from pathlib import Path
import resource
from time import perf_counter

# Set process visibility before importing the inference libraries.
os.environ.update(CUDA_VISIBLE_DEVICES="", HIP_VISIBLE_DEVICES="", NVIDIA_VISIBLE_DEVICES="void",
                  HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", OMP_NUM_THREADS="2",
                  MKL_NUM_THREADS="2", OPENBLAS_NUM_THREADS="2")

from task3.formal.agent_run import archives, audit_session, load_npz, prediction_archives, read_json
from task3.formal.react_agent_student import (
    LocalPlanner, ModelRegistry, StudentReActAgent, ToolBox, hash_file, require, save_json, utc,
)

ORIGIN = (88, 20)
DAY = "2017-07-28"
START = "16:00"
GOALS = {
    "当天场馆清单": "search_events",
    "所用向量及门值": "encode_context",
    "本站周边事实": "search_poi",
    "六窗预测回执": "predict_outflow",
}
RULES = """你是上海地铁出站预测助理，每次只输出一个 JSON，下一工具由你选择。
用户要的是有来源的课堂回顾。先收集周边和活动事实（两种检索均可先做），查证实际编码，再取得预测。用已有事实和缺项判断下一动作。
六个工具的用途和参数：
search_events(date) 当天活动清单和所有场馆
encode_context(station,date) 实际站点向量、活动向量与门值
search_poi(station) 本站周边 POI 计数
get_weather(date,start_time) 回顾天气
train_model(model_name) 读取冻结模型状态
predict_outflow(station,date,start_time,model_name) 六窗真实数值
动作格式示例 {"action":"search_events","arguments":{"date":"2017-07-26"}}。实际参数用本题主键，station 为整数。
终答是 {"final":{...}}，把预测回执 answer_fields 的键和值完整放入 final，再加中文 note。说明查到的周边事实及全部场馆，说明实际模型输入。历史、日历和历史均值 HA 均入模。站点 BGE 向量从已有缓存读取，活动分支有正门才启用。门是距离衰减系数，零门不启用，有活动清单也不能推断因果。天气不入模。保留六窗各值，勿把首窗当总量。只写简短公开答案。"""


class DemoAgent(StudentReActAgent):
    def __init__(self, toolbox, model, rules):
        super().__init__(toolbox, model, max_steps=8)
        self.rules = rules

    def build_prompt(self, question, scratchpad):
        seen = self.toolbox.observed
        missing = [label for label, name in GOALS.items() if name not in seen]
        message = dict(question=question, key=self.toolbox.key, missing=missing,
                       observations=scratchpad)
        if len(scratchpad) == self.max_steps - 1:
            message["time"] = "这是最后一轮，请输出终答。"
        if self.rules != RULES:
            text = (f"{question}\n本题参数：{json.dumps(self.toolbox.key, ensure_ascii=False)}"
                    f"\n已有实际回执：{json.dumps(scratchpad, ensure_ascii=False, separators=(',', ':'))}"
                    f"\n待核事实：{'、'.join(missing) or '已齐'}。")
            if len(scratchpad) == self.max_steps - 1:
                text += "\n这是最后一轮，按已有证据终答。"
            elif missing:
                text += "\n输出一个用于取得所需证据的工具动作。"
            else:
                text += "\n按实际回执输出一条完整终答。"
            return [dict(role="system", content=self.rules), dict(role="user", content=text)]
        return [dict(role="system", content=self.rules),
                dict(role="user", content=json.dumps(message, ensure_ascii=False, separators=(",", ":")))]

    def observe(self, scratchpad, thought, action, payload, observation):
        entry = super().observe([], thought, action, payload, observation)[0]
        visible = entry["observation"]
        for key in ("station_text_sha256", "forecast_seconds", "model_cache_hit", "encoder", "version"):
            visible.pop(key, None)
        if action == "encode_context" and visible["status"] == "OK":
            visible["encoder_name"] = observation["encoder"]["model"]
            visible["cache_reused"] = True
        return [*scratchpad, entry]


def verify_inputs(args):
    ref = read_json(args.reference)["validation"]
    locations = {"SE/best.pt": args.runs / "SE/best.pt",
                 "SE/val.npz": args.runs / "SE/val.npz",
                 "SE/run.json": args.runs / "SE/run.json",
                 "models.py": args.teacher / "models.py",
                 "data/val-oracle.npz": args.data / "val-oracle.npz",
                 "text/event-val.json": args.text / "event-val.json",
                 args.gguf.name: args.gguf}
    require(set(locations) == set(ref["sha256"]), "REFERENCE_INPUTS")
    for name, path in locations.items():
        require(hash_file(path) == ref["sha256"][name], "IDENTITY_" + name)
    pins = ref["pinned_se_inputs_sha256"]
    for name, expected in pins.items():
        directory = args.data if name in ("train.npz", "val.npz") else args.text
        require(hash_file(directory / name) == expected, "IDENTITY_" + name)
    metadata = read_json(locations["SE/run.json"])
    require(metadata["inputs"] == pins and metadata["best_epoch"] == ref["best_epoch"]
            and metadata["config"]["seed"] == ref["seed"], "FROZEN_SE")
    return ref


def select_cases(args, assets):
    raw = load_npz(args.text / "event-val.npz")
    selected, = (i for i, item in enumerate(raw["days"]) if item == ORIGIN[0])
    ids = [row["id"] for row in assets["rows"]]
    require(raw["ids"].tolist() == ids, "STATION_AXIS")
    gate = raw["gate"][selected].tolist()
    toolbox = ToolBox(model_name="SE", registry=None, split="val", predictor=None, archives={}, **assets)
    positive = min(range(len(ids)), key=lambda i: (-gate[i], ids[i]))
    zero = toolbox.resolve("南京西路")
    items = assets["days"][ORIGIN[0]]["items"]
    require(items and gate[positive] > 0 and gate[zero] == 0, "P_OR_Z_SCOPE")
    cases = {
        "P": {"id": "P", "station": ids[positive], "gate": gate[positive], "column": positive,
              "question": f"请用 SE 回顾 2017 年 7 月 28 日站号 {ids[positive]} 从 16:00 起的出站客流。"
                          "给出未来六个半小时区间和各窗预测人次。我还想了解本站周边有什么、当天有哪些场馆活动、"
                          "站点和活动编码是否实际进入模型。请查证后用简短中文说明依据和限制。"},
        "Z": {"id": "Z", "station": ids[zero], "gate": gate[zero], "column": zero,
              "question": "请用 SE 回顾 2017 年 7 月 28 日南京西路从 16:00 起的六个半小时出站客流。"
                          "核实车站周边、当天活动和本站实际编码使用情况，解释能否仅凭查到活动就断言它影响了本站预测。"},
    }
    return dict(day_index=ORIGIN[0], origin=ORIGIN[1], validation_row=selected, station_count=len(ids),
                ordered_axis_verified=True, max_gate_ties=sorted(ids[i] for i, g in enumerate(gate)
                                                                 if g == gate[positive]),
                venues_count=len({item["venue"] for item in items}), cases=cases)


def run(args):
    require(1 <= args.threads <= 4 and "+cpu" in version("torch"), "CPU_TORCH_REQUIRED")
    from task3.formal.a_train import Forecast
    import torch

    torch.set_num_threads(args.threads)
    torch.set_num_interop_threads(1)
    ref = verify_inputs(args)
    predicted, frozen = prediction_archives(args, "val", ["SE"])
    assets = archives(args.teacher, args.data, args.text, "val", True)
    selected = select_cases(args, assets)
    args.output.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = args.output / "selection.json"
    if target.exists():
        require(read_json(target) == selected, "CASE_SELECTION_CHANGED")
    else:
        save_json(target, selected)
    if args.case is None:
        print(json.dumps(selected, ensure_ascii=False))
        return
    case = selected["cases"][args.case]
    attempt = args.output / args.case
    if args.retry_reason:
        require((attempt / "case.json").exists() and all(
            not (args.output / (case_id + "2")).exists() for case_id in ("P", "Z")), "RETRY_SCOPE")
        prior = read_json(attempt / "case.json")
        if args.case == "Z":
            require((args.output / "P/case.json").exists() and not (args.output / "P2").exists()
                    and prior["rules"] == RULES, "RETRY_SCOPE")
        require(args.strategy is not None and args.strategy.read_text().strip() != prior["rules"],
                "ONE_DOCUMENTED_PROMPT_CHANGE")
        attempt = args.output / (args.case + "2")
    else:
        expected_prompt = args.output / "P2/case.json"
        if expected_prompt.exists():
            require(args.case == "Z" and args.strategy is not None
                    and args.strategy.read_text().strip() == read_json(expected_prompt)["rules"], "FINAL_STRATEGY")
        else:
            require(args.strategy is None, "INITIAL_STRATEGY")
        if args.case == "Z":
            require((args.output / "P/case.json").exists(), "PRIMARY_FIRST")
    rules = args.strategy.read_text().strip() if args.strategy is not None else RULES
    attempt.mkdir(mode=0o700)  # A started directory consumes this attempt, even if interrupted.
    started = utc()
    save_json(attempt / "started.json", dict(utc=started, case=args.case, threads=args.threads,
                                           rules=rules, retry_reason=args.retry_reason, question=case["question"]))
    begin = perf_counter()
    planner = LocalPlanner(args.gguf, args.threads)
    bound = []

    def observed_generation(messages):
        number = len(bound) + 1
        save_json(attempt / f"input-{number}.json", messages)
        bound.append(messages)
        return planner(messages)

    forecast = None
    forwards = []

    def prediction(arm, day, origin):
        nonlocal forecast
        require(arm == "SE" and (day, origin) == ORIGIN, "SINGLE_VALIDATION_ORIGIN")
        if forecast is None:
            forecast = Forecast("SE", args.data, args.text, args.teacher / "models.py",
                                args.runs / "SE", phase="val", device="cpu")
        idx = (day - int(forecast.dataset.days[0])) * 17 + origin - 12
        column = case["column"]
        dataset = forecast.dataset
        require(int(dataset.stations[column]) == case["station"], "FORECAST_STATION")
        served = dict(station=hash_array(dataset.station[column]),
                      event=hash_array(dataset.event[idx]), gate=float(dataset.gate[idx, column]))
        require(served == {"station": hash_array(assets["station_embeddings"][column]),
                           "event": hash_array(assets["event_embeddings"][day]), "gate": case["gate"]},
                "ACTUAL_INPUT_IDENTITY")
        values = forecast(day, origin)
        forwards.append(served)
        return values

    toolbox = ToolBox(model_name="SE", registry=ModelRegistry(args.runs, frozen=frozen),
                      split="val", predictor=prediction, archives=predicted, **assets)
    raw = DemoAgent(toolbox, observed_generation, rules).run(
        case["question"], {"station": case["station"], "date": DAY, "start_time": START})
    require(len(bound) == len(raw["steps"]) <= 8, "GENERATION_BUDGET")
    audit = audit_session(raw, {"id": args.case, "start": START, "date": DAY, "model": "SE"},
                          {row["venue"] for row in assets["days"][ORIGIN[0]]["items"]})
    save_json(attempt / "case.json", dict(raw=raw, audit=audit, planner=planner.config, started=started,
              ended=utc(), attempt=attempt.name, selected=case, rules=rules, retry_reason=args.retry_reason,
              forward_input=forwards, cpu_build=version("torch"), model_sha256=ref["sha256"][args.gguf.name],
              generation_inputs=[hash_file(attempt / f"input-{i}.json") for i in range(1, len(bound) + 1)],
              wall_s=perf_counter() - begin, peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss))
    print(json.dumps(dict(case=attempt.name, status=raw["status"], **audit), ensure_ascii=False))


def hash_array(value):
    from hashlib import sha256

    if hasattr(value, "detach"):
        value = value.detach().numpy()
    return sha256(value.tobytes()).hexdigest()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("teacher", "reference", "data", "text", "runs", "gguf", "output"):
        p.add_argument("--" + name, type=Path, required=True)
    p.add_argument("--case", choices=("P", "Z"))
    p.add_argument("--strategy", type=Path)
    p.add_argument("--retry-reason")
    p.add_argument("--threads", type=int, default=4)
    run(p.parse_args())
