"""Explicit online student Agent on frozen metro forecasts, with offline preflight."""

import argparse
from importlib.metadata import version
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from time import sleep

os.environ.update(CUDA_VISIBLE_DEVICES="", HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")

import numpy as np

from task3.formal.agent_run import TEACHER_DATA, archives, load_npz, prediction_archives, read_json
from task3.formal.react_agent_student import (
    ModelRegistry, StudentReActAgent, ToolBox, hash_file, require, save_json, stamp, utc,
)

HERE = Path(__file__).resolve().parent
FORMAL = HERE.parent
ROOT = FORMAL.parents[1]
ADVANCED = FORMAL / "audit/advanced"
FROZEN = ADVANCED / "freeze.json"
CASES = HERE / "cases.json"
PROMPT = HERE / "prompt.txt"

VISIBLE = {
    "search_poi": ("name", "counts", "source", "used"),
    "search_events": ("items", "scope", "reason"),
    "encode_context": ("station_used", "station_dimension", "event_dimension", "event_used",
                       "activity_state", "gate", "used", "reason"),
    "predict_outflow": ("answer_fields", "history_windows", "history_interval", "history_window_minutes",
                        "history_sufficient_for_model",
                        "weather_used", "inputs",
                        "activity_state", "gate", "prediction_source", "reason"),
    "get_weather": ("source", "features", "used", "forecast_available", "injected", "reason"),
    "train_model": ("mode", "model", "new_fit"),
}
PARAMS = {"temperature": 0, "stream": False, "thinking": {"type": "disabled"},
          "response_format": {"type": "json_object"}}
TRANSIENT = {"CONCURRENCY", "SERVICE", "TIMEOUT", "NETWORK", "RESPONSE_PROTOCOL",
             "CLIENT_PROCESS_ERROR", "CLIENT_TIMEOUT"}


class ArchiveTools(ToolBox):
    """Keep the student's bound tools. Here prediction is a keyed archive read."""

    def search_poi(self, station):
        result = super().search_poi(station)
        return self.reply(status=result["status"], name=result["name"], counts=result["counts"],
                          used=result["used"],
                          source="教师归档的本站 500 米 POI；无法核实快照是否来自 2017 年。")

    def predict_outflow(self, station, date, start_time, model_name=None):
        # StudentReActAgent.act already checks all dispatched keys; enforce this at the tool too.
        require(self.resolve(station) == self.i and date == self.key["date"]
                and start_time == self.key["start_time"]
                and model_name in (None, self.model_name), "KEY")
        ready = self.registry.train_model(self.model_name)
        if ready["status"] != "OK":
            return self.reply(status=ready["status"])
        array = self.archives[self.model_name][self.d][self.e - 12]
        values = np.maximum(array[:, self.i].astype("f8"), 0)
        state, gate, _ = self.activity_state() if self.model_name == "SE" else ("excluded", None, None)
        if state == "unavailable":
            return self.reply(status="UNAVAILABLE", reason="verified activity cache missing")
        inputs = ["双向历史", "日历", "历史均值 HA"]
        if self.model_name == "SE":
            inputs.append("512维站点向量")
        if state == "positive_gate":
            inputs.append("活动向量（正门启用）")
        fields = {**self.key, "model": self.model_name, "direction": "出站", "unit": "人次",
                  "source": "A0c", "rows": [[f"{stamp(self.e + i)}-{stamp(self.e + i + 1)}",
                                            round(float(value), 1)]
                                           for i, value in enumerate(values)]}
        fields.pop("model_name")
        self.receipt = self.reply(status="OK", answer_fields=fields,
                                  prediction_source="既有冻结预测查询", model_cache_hit=False,
                                  history_windows=12, history_interval=f"{stamp(self.e - 12)}-{stamp(self.e)}",
                                  history_window_minutes=30,
                                  history_sufficient_for_model=True, weather_used=False, inputs=inputs,
                                  activity_state=state, gate=gate)
        return self.receipt


class FinalAgent(StudentReActAgent):
    def __init__(self, tools, generate, prompt, steps):
        # The historical constructor caps its development entry at eight. The
        # inherited formal run loop reads this per-session attribute on every turn.
        super().__init__(tools, generate, max_steps=min(steps, 8))
        self.max_steps = steps
        self.prompt = prompt

    def build_prompt(self, question, scratchpad):
        message = {"question": question, "key": self.toolbox.key, "observations": scratchpad}
        if len(scratchpad) == self.max_steps - 1:
            message["notice"] = "这是最后一步，请按已取得的回执给出终答。"
        return [{"role": "system", "content": self.prompt},
                {"role": "user", "content": json.dumps(message, ensure_ascii=False, separators=(",", ":"))}]

    def observe(self, scratchpad, thought, action, payload, observation):
        allowed = ("status", "error", "retryable", *VISIBLE.get(action, ()))
        view = {key: observation[key] for key in allowed if key in observation}
        if action == "encode_context" and observation["status"] == "OK" and "encoder" in observation:
            view.update(encoder_name=observation["encoder"]["model"], cache_reused=True)
        if observation["status"] == "ERROR":
            # Unvalidated parameters and unexpected exceptions cannot re-enter the outbound context.
            public_errors = {"KEY", "STATION", "TIME", "DATE", "ACTION", "FIELDS", "FORMAT", "OBJECT",
                             "DUPLICATE", "NONFINITE", "FINAL_FIELDS", "FINAL_NEEDS_FORECAST_RECEIPT",
                             "FINAL_NUMERIC_OR_KEY", "FINAL_REQUIRED"}
            if view.get("error") not in public_errors:
                view["error"] = "ACTION_OR_TOOL_ERROR"
            payload = None
        return [*scratchpad, {"step": len(scratchpad) + 1,
                             "action": action if action in VISIBLE or action == "final" else None,
                             "arguments": payload, "observation": view}]


def load_assets(args, phase, active):
    freeze = read_json(FROZEN)
    freeze_hash = hash_file(FROZEN)
    args.freeze = FROZEN
    verified = {"freeze_sha256": freeze_hash, "phase": phase, "clock": "Asia/Shanghai", "arms": {}}
    view_name = f"a-{'test' if phase == 'test' else 'dev'}-data.json"
    view_hash = hash_file(args.data / view_name)
    if phase == "test":
        for private, public in (("start.json", ADVANCED / "confirmation-start.json"),
                                ("independent.json", FORMAL / "results/advanced/test/independent.json"),
                                ("decision.json", FORMAL / "results/advanced/test/decision.json")):
            require(hash_file(args.confirmed / private) == hash_file(public), "PUBLIC_CONFIRMATION")
        require(view_hash == hash_file(ADVANCED / "test-projection.json"), "PUBLIC_VIEW")
        archived_receipt = read_json(ADVANCED / "test-predictions.json")
        require(archived_receipt["freeze_sha256"] == freeze_hash, "CONFIRMED_FREEZE")
        with np.load(args.data / "test.npz", allow_pickle=False) as test:
            require(set(test.files) == {"history", "days", "ids", "work", "calendar"},
                    "TEST_VIEW_FIELDS")
    else:
        require(view_hash == freeze["other_input"]["0"]["sha256"], "PINNED_VAL_VIEW")
    verified["data_manifest_sha256"] = view_hash
    data_receipt = read_json(args.data / view_name)
    verified["data_inputs"] = {name: data_receipt["files"][name]
                               for name in (f"{phase}.npz", f"{phase}-oracle.npz")}
    verified["teacher_facts"] = {**TEACHER_DATA,
                                 "station_texts.json": hash_file(args.teacher / "data/station_texts.json")}
    for arm in active:
        run = args.runs / arm
        pins = freeze["assets"][arm]
        require(all(hash_file(run / name) == sha for name, sha in pins.items()), "FROZEN_ARM")
        meta = read_json(run / "run.json")
        require(meta["config"]["seed"] == freeze["seed"] == 42
                and meta["config"]["arm"] == arm, "ARM_IDENTITY")
        verified["arms"][arm] = dict(pins)
        if phase == "test":
            pred = read_json(run / "test-predict.json")
            require(pred["prediction_sha256"] == archived_receipt["prediction_sha256"][arm]
                    and pred["freeze_sha256"] == freeze_hash
                    and pred["weight_sha256"] == pins["best.pt"], "PREDICTION_RECEIPT")
            verified["arms"][arm]["test.npz"] = pred["prediction_sha256"]
    if "SE" in active:
        receipt_name = f"text-{'test' if phase == 'test' else 'dev'}.json"
        require(hash_file(args.text / receipt_name) == hash_file(ADVANCED / receipt_name),
                "ENCODER_RECEIPT")
        text_pins = read_json(args.runs / "SE/run.json")["inputs"]
        require(hash_file(args.text / "station.npz") == text_pins["station.npz"], "STATION_CACHE")
        receipt = read_json(args.text / receipt_name)
        verified["encoded"] = {"station.npz": text_pins["station.npz"],
                               "encoder": receipt["model"], "revision": receipt["revision"],
                               "event": receipt["activities"][phase]}
    facts = archives(args.teacher, args.data, args.text, phase, "SE" in active, FROZEN)
    predictions, registry_info = prediction_archives(args, phase, active)
    ids = [row["id"] for row in facts["rows"]]
    for arm in active:
        require(load_npz(args.runs / arm / f"{phase}.npz")["stations"].tolist() == ids, "STATION_AXIS")
    registry = ModelRegistry(args.runs, frozen=registry_info)
    require(all(registry.train_model(arm)["status"] == "OK" for arm in active), "FROZEN_NOT_READY")
    return facts, predictions, registry, verified


def content_hashes():
    own = ("run.py", "ecnu.py", "prompt.txt", "cases.json")
    reuse = ("agent_run.py", "react_agent_student.py", "model_selection/ecnu.py")
    return {str(path.relative_to(ROOT)): hash_file(path)
            for path in [*(HERE / name for name in own), *(FORMAL / name for name in reuse),
                         ROOT / "task3/cpu/react_agent_student.py"]}


def session(args, case_id, case, facts, predictions, registry, verified):
    fault = args.inject_weather
    label = f"{args.batch}-{case_id}" + ("-recovery" if fault else "")
    target = args.output / f"{label}.json"
    progress = args.output / f"{label}.progress.json"
    require(not target.exists() and not progress.exists(), "ATTEMPT_EXISTS")
    tools = ArchiveTools(model_name=case["model"], registry=registry, split=case["phase"],
                         predictor=None, archives=predictions, allow_timeout=fault, **facts)
    parsed = tools.parse_request(case["question"])
    tools.bind(parsed)
    if not args.online:
        print(case_id, tools.key, flush=True)
        return
    steps = args.steps or (8 if case_id in {"Q1", "Q2", "Q3", "Q4", "V1"} else 12)
    config = {**PARAMS, "max_tokens": args.tokens, "max_steps": steps}
    hashes = content_hashes()
    prompt = PROMPT.read_text(encoding="utf-8").strip()
    record = {"case_id": case_id, "label": label, "question": case["question"],
              "key": tools.key, "requested_model": args.model, "injected_weather": fault,
              "phase": case["phase"], "started_utc": utc(), "config": config, "sources": hashes,
              "asset_identity": verified, "environment": {"python": sys.version.split()[0],
                                                          "numpy": version("numpy")},
              "generations": []}
    save_json(progress, record)

    def generate(messages):
        turns = record["generations"]
        step = len(turns) + 1
        call = {"payload": {"model": args.model, "messages": messages, **PARAMS,
                            "max_tokens": args.tokens}, "label": f"{label}/{step}"}
        calls = []
        for trial in range(2):
            try:
                proc = subprocess.run([sys.executable, "-m", "task3.formal.agent_final.ecnu"],
                                      cwd=ROOT, input=json.dumps(call, ensure_ascii=False),
                                      capture_output=True, encoding="utf-8", timeout=65,
                                      env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"})
                reply = (json.loads(proc.stdout) if proc.returncode == 0
                         else {"status": "CLIENT_PROCESS_ERROR"})
            except subprocess.TimeoutExpired:
                reply = {"status": "CLIENT_TIMEOUT"}
            except (OSError, ValueError):
                reply = {"status": "CLIENT_PROCESS_ERROR"}
            calls.append(reply)
            if trial == 0:
                turns.append({"step": step, "messages": messages, "response": reply,
                              "requests": calls})
            else:
                turns[-1]["response"] = reply
            save_json(progress, record)
            if reply["status"] not in TRANSIENT or trial == 1:
                break
            sleep(3)
            call["label"] += "-retry"
        if reply["status"] != "OK" or not isinstance(reply.get("content"), str):
            raise ValueError("PLANNER_RESPONSE")
        return reply["content"]

    result = FinalAgent(tools, generate, prompt, steps).run(case["question"], parsed)
    result.update(record, completed_utc=utc())
    require(len(result["steps"]) == len(result["generations"]), "TURN_ALIGNMENT")
    save_json(target, result)
    print(label, result["status"], [step["action"] for step in result["steps"]], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("teacher", "data", "text", "runs", "confirmed", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    cases = read_json(CASES)
    parser.add_argument("--cases", nargs="+", choices=cases, required=True)
    parser.add_argument("--online", action="store_true")
    parser.add_argument("--inject-weather", action="store_true")
    parser.add_argument("--batch", default="final")
    parser.add_argument("--model", choices=("ecnu-max", "ecnu-plus"), default="ecnu-max")
    parser.add_argument("--steps", type=int)
    parser.add_argument("--tokens", type=int, default=700)
    args = parser.parse_args()
    if (not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", args.batch)
            or len(set(args.cases)) != len(args.cases)
            or args.steps is not None and args.steps < 2 or args.tokens < 1):
        parser.error("invalid attempt label, selected cases or generation limits")
    if args.inject_weather and not set(args.cases) <= {"Q5", "Q8", "V2"}:
        parser.error("weather fault allowed in Q5, Q8 or the development case V2")
    os.umask(0o077)
    args.output.mkdir(parents=True, exist_ok=True)
    loaded = {}
    for case_id in args.cases:
        case = cases[case_id]
        phase = case["phase"]
        if phase not in loaded:
            active = sorted({cases[c]["model"] for c in args.cases if cases[c]["phase"] == phase})
            loaded[phase] = load_assets(args, phase, active)
        session(args, case_id, case, *loaded[phase])


if __name__ == "__main__":
    main()
