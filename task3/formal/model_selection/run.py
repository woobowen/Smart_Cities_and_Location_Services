"""Explicit opt-in model comparison on one development validation origin."""

import argparse
from collections import Counter
from importlib.metadata import version
import json
import os
from pathlib import Path
from time import perf_counter

# Configure CPU threads and offline libraries before importing the existing student tools.
os.environ.update(CUDA_VISIBLE_DEVICES="", HIP_VISIBLE_DEVICES="", NVIDIA_VISIBLE_DEVICES="void",
                  HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", OMP_NUM_THREADS="2",
                  MKL_NUM_THREADS="2", OPENBLAS_NUM_THREADS="2")

import numpy as np

from task3.formal.agent_run import archives, load_npz, prediction_archives, read_json
from task3.formal.react_agent_student import (
    ModelRegistry, StudentReActAgent, ToolBox, hash_file, require, save_json, utc,
)
from task3.formal.supplement.demo import DAY, ORIGIN, START, hash_array, select_cases

from .planners import JSON_OBJECT, PARAMS, Local, cloud

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "supplement/agent-summary.json"
FREEZE = ROOT / "audit/advanced/freeze.json"
PROMPT = Path(__file__).with_name("prompt.txt")
MODELS = ("ecnu-plus", "ecnu-max", "qwen")

VISIBLE = {
    "search_poi": ("name", "counts", "source"),
    "search_events": ("items", "scope"),
    "encode_context": ("station_used", "station_dimension", "event_dimension", "event_used",
                       "activity_state", "gate"),
    "predict_outflow": ("answer_fields", "history_windows", "weather_used", "inputs"),
    "get_weather": ("source", "ranges", "features", "used"),
    "train_model": ("mode", "model", "new_fit"),
}


class SelectionAgent(StudentReActAgent):
    def __init__(self, toolbox, model, prompt):
        super().__init__(toolbox, model, max_steps=8)
        self.prompt = prompt

    def build_prompt(self, question, scratchpad):
        message = {"question": question, "key": self.toolbox.key, "observations": scratchpad}
        if len(scratchpad) == self.max_steps - 1:
            message["notice"] = "这是最后一步，请给出终答。"
        return [{"role": "system", "content": self.prompt},
                {"role": "user", "content": json.dumps(message, ensure_ascii=False, separators=(",", ":"))}]

    def observe(self, scratchpad, thought, action, payload, observation):
        allowed = ("status", "error", "retryable", *VISIBLE.get(action, ()))
        view = {key: observation[key] for key in allowed if key in observation}
        view["step"] = len(scratchpad) + 1
        if action == "encode_context" and observation["status"] == "OK":
            view.update(encoder_name=observation["encoder"]["model"], cache_reused=True)
        return [*scratchpad, {"action": action, "arguments": payload, "observation": view}]


def check_inputs(args):
    ref = read_json(args.reference)["validation"]
    freeze = read_json(FREEZE)
    files = {"SE/best.pt": args.runs / "SE/best.pt",
             "SE/val.npz": args.runs / "SE/val.npz",
             "SE/run.json": args.runs / "SE/run.json",
             "models.py": args.teacher / "models.py",
             "data/val-oracle.npz": args.data / "val-oracle.npz",
             "text/event-val.json": args.text / "event-val.json"}
    hashes = {name: hash_file(path) for name, path in files.items()}
    require(all(ref["sha256"][name] == digest for name, digest in hashes.items()), "REFERENCE_INPUTS")
    require({name: hashes["SE/" + name] for name in ("best.pt", "run.json", "val.npz")}
            == freeze["assets"]["SE"], "FREEZE_ASSETS")
    pins = ref["pinned_se_inputs_sha256"]
    for name, expected in pins.items():
        directory = args.data if name in ("train.npz", "val.npz") else args.text
        require(hash_file(directory / name) == expected, "PIN_" + name)
    meta = read_json(files["SE/run.json"])
    require(freeze["seed"] == meta["config"]["seed"] == ref["seed"] == 42
            and meta["inputs"] == pins and meta["best_epoch"] == ref["best_epoch"], "FROZEN_SE")
    return {"assets": hashes, "inputs": pins, "manifest_sha256": hash_file(FREEZE),
            "best_epoch": ref["best_epoch"], "seed": 42}


class Development:
    def __init__(self, args):
        import torch

        require("+cpu" in version("torch"), "CPU_TORCH_REQUIRED")
        torch.set_num_threads(2)
        torch.set_num_interop_threads(1)
        self.args = args
        self.verified = check_inputs(args)
        self.assets = archives(args.teacher, args.data, args.text, "val", True)
        self.predicted, frozen = prediction_archives(args, "val", ["SE"])
        self.registry = ModelRegistry(args.runs, frozen=frozen)
        self.selected = select_cases(args, self.assets)
        historical = read_json(CASES)["case_selection"]
        require(self.selected == historical, "HISTORICAL_CASE_IDENTITY")
        require(load_npz(args.runs / "SE/val.npz")["stations"].tolist()
                == [row["id"] for row in self.assets["rows"]], "ARCHIVED_STATION_AXIS")
        self.forecast = None
        self.cache = {}
        self.forwards = []

    def predict(self, model, day, origin):
        from task3.formal.a_train import Forecast

        require(model == "SE" and (day, origin) == ORIGIN, "SINGLE_VALIDATION_ORIGIN")
        begin = perf_counter()
        if self.forecast is None:
            self.forecast = Forecast("SE", self.args.data, self.args.text, self.args.teacher / "models.py",
                                     self.args.runs / "SE", phase="val", device="cpu")
        loaded = perf_counter()
        ds = self.forecast.dataset
        ids = [row["id"] for row in self.assets["rows"]]
        require(ds.stations.tolist() == ids, "FORECAST_STATION_AXIS")
        idx = (day - int(ds.days[0])) * 17 + origin - 12
        checks = {}
        for case_id, case in self.selected["cases"].items():
            column = case["column"]
            served = {"station": hash_array(ds.station[column]), "event": hash_array(ds.event[idx]),
                      "gate": float(ds.gate[idx, column])}
            require(served == {"station": hash_array(self.assets["station_embeddings"][column]),
                               "event": hash_array(self.assets["event_embeddings"][day]),
                               "gate": case["gate"]}, "ACTUAL_INPUT_IDENTITY")
            checks[case_id] = {**served, "station_id": ids[column], "column": column}
        begin_forward = perf_counter()
        actual = self.forecast(day, origin)
        forward_elapsed = perf_counter() - begin_forward
        reference = self.predicted[model][day][origin - 12]
        delta = np.abs(np.maximum(actual.astype("f8"), 0) - np.maximum(reference.astype("f8"), 0))
        where = np.unravel_index(delta.argmax(), delta.shape)
        self.forwards.append({"scope": {"stage": "val", "d": day, "e": origin, "device": "cpu",
                                        "history_windows": 12, "shape": list(delta.shape)},
                              "cases": checks, "load_s": loaded - begin, "forward_s": forward_elapsed,
                              "numeric": {"n": int(delta.size), "max_abs": float(delta[where]),
                                          "cpu_at_max": float(actual[where]),
                                          "archive_at_max": float(reference[where]),
                                          "outside_atol": int((delta > 0.02).sum())}})
        return actual

    def toolbox(self):
        return ToolBox(model_name="SE", registry=self.registry, split="val", predictor=self.predict,
                       archives=self.predicted, shared_predictions=self.cache, **self.assets)

    def direct(self):
        trials = {}
        for cid, case in self.selected["cases"].items():
            tb = self.toolbox()
            tb.bind(tb.parse_request(case["question"]))
            station = case["station"]
            trials[cid] = {
                "search_poi": tb.search_poi(station), "search_events": tb.search_events(DAY),
                "encode_context": tb.encode_context(station, DAY),
                "predict_outflow": tb.predict_outflow(station, DAY, START, "SE"),
                "train_model": tb.train_model("SE"), "get_weather": tb.get_weather(DAY, START),
            }
        return trials


def session(out, dev, model, label, cid, generate, prompt):
    case = dev.selected["cases"][cid]
    generations = []

    def record(messages):
        number = len(generations) + 1
        response = generate(messages, number)
        generations.append({"messages": messages, "response": response})
        # Persist each completed exchange, including the model's public response to rejected actions.
        save_json(out / f"{label}.progress.json", generations)
        if response["status"] != "OK" or not isinstance(response.get("content"), str):
            raise ValueError("PLANNER_RESPONSE")
        return response["content"]

    start = utc()
    agent = SelectionAgent(dev.toolbox(), record, prompt)
    result = agent.run(case["question"], {"station": case["station"], "date": DAY, "start_time": START})
    require(len(result["steps"]) == len(generations) <= 8, "TURN_COUNT")
    result.update(model=model, case_id=cid, generations=generations, started_utc=start,
                  completed_utc=utc(), label=label)
    save_json(out / f"{label}.json", result)
    print(label, result["status"], Counter(row["action"] for row in result["steps"]), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("teacher", "reference", "data", "text", "runs", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--gguf", type=Path)
    parser.add_argument("--models", nargs="+", choices=MODELS)
    parser.add_argument("--cases", nargs="+", choices=("P", "Z"), default=("P", "Z"))
    parser.add_argument("--online", action="store_true")
    parser.add_argument("--direct", action="store_true")
    args = parser.parse_args()
    models = args.models or ()
    if not models and not args.direct:
        parser.error("choose --models or --direct")
    if len(set(models)) != len(models) or len(set(args.cases)) != len(args.cases):
        parser.error("select each model and case once")
    if any(model != "qwen" for model in models) and not args.online:
        parser.error("school inference requires --online")
    if "qwen" in models and args.gguf is None:
        parser.error("qwen requires --gguf")
    os.umask(0o077)
    out = args.output
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    sessions = [(model, cid) for model in models for cid in args.cases]
    require(not any((out / f"{model}-{cid}.progress.json").exists() for model, cid in sessions),
            "SESSION_EXISTS")
    dev = Development(args)
    prompt = PROMPT.read_text(encoding="utf-8").strip()
    run_context = {"torch": version("torch"), "numpy": version("numpy"), "torch_threads": 2,
                   "assets": dev.verified, "comparison": "teacher-order-v1",
                   "prompt_sha256": hash_file(PROMPT), "cases": dev.selected,
                   "parameters": {**PARAMS, "response_format": JSON_OBJECT, "max_steps": 8,
                                  "ecnu_thinking": "disabled"}}
    save_json(out / "run-context.json", run_context)
    for model, cid in sessions:
        label = f"{model}-{cid}"
        if model == "qwen":
            if cid == args.cases[0]:
                local = Local(args.gguf)
                save_json(out / "local-runtime.json", {"load_s": local.load_seconds, **local.config,
                                                     "response_format": JSON_OBJECT})
            def generate(messages, turn):
                return local(messages, response_format=JSON_OBJECT)
        else:
            def generate(messages, turn):
                return cloud(model, messages, out.parent / "ledger", f"{label}/{turn}",
                             response_format=JSON_OBJECT)
        session(out, dev, model, label, cid, generate, prompt)
        save_json(out / "forward.json", dev.forwards)
    if args.direct:
        save_json(out / "direct.json", dev.direct())
        save_json(out / "forward.json", dev.forwards)


if __name__ == "__main__":
    main()
