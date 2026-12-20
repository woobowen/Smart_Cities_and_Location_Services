"""Offline single-origin CPU verification of the two frozen Lab 3 predictors."""

import argparse
import json
from pathlib import Path
from time import perf_counter

import numpy as np
import torch

from task3.formal import a_data, a_train
from task3.formal.agent_run import archives, prediction_archives, read_json
from task3.formal.react_agent_student import (
    CPU_ATOL, ModelRegistry, ToolBox, hash_file, require, utc,
)


AUDIT = Path(a_train.__file__).parent / "audit" / "advanced"


def check(args):
    torch.set_num_threads(2)
    torch.set_num_interop_threads(1)
    phase = "test"
    projection = read_json(AUDIT / "test-projection.json")
    confirmation = read_json(AUDIT / "test-predictions.json")
    freeze_hash = hash_file(args.freeze)
    require(freeze_hash == projection["freeze"] == confirmation["freeze_sha256"], "FREEZE")
    drafts = read_json(args.freeze)["other_input"]
    frozen_sources = {item["name"]: item["sha256"] for item in drafts.values()}
    for module in (a_data, a_train):
        path = Path(module.__file__)
        require(hash_file(path) == frozen_sources[path.name], "FROZEN_CODE")
    for name, expected in projection["files"].items():
        require(hash_file(args.data / name) == expected, "FROZEN_PROJECTION")
    with np.load(args.data / "test.npz", allow_pickle=False) as data:
        require(set(data.files) == {"history", "days", "ids", "work", "calendar"}, "INPUT_ONLY")
    require(hash_file(args.text / "text-dev.json") == frozen_sources["text-dev.json"], "DEV_TEXT")
    require(hash_file(args.text / "text-test.json") == hash_file(AUDIT / "text-test.json"), "TEST_TEXT")
    models = ("H", "SE")
    predictions, metadata = prediction_archives(args, phase, models)
    require(all(metadata[arm]["forecast"] == confirmation["prediction_sha256"][arm] for arm in models),
            "FROZEN_PREDICTION")
    assets = archives(args.teacher, args.data, args.text, phase, True, args.freeze)
    ids = [int(row["id"]) for row in assets["rows"]]
    registry = ModelRegistry(args.runs, frozen=metadata)
    key = {"station": args.station, "date": args.date, "start_time": args.start_time}
    result = {"utc": utc(), "phase": phase, "device": "cpu", "torch": str(torch.__version__),
              "numpy": np.__version__, "threads": 2, "freeze_sha256": freeze_hash,
              "input_sha256": projection["files"]["test.npz"], "target_fields_present": False,
              "teacher_backbone_sha256": hash_file(args.teacher / "models.py"), "models": {}}
    for arm in models:
        forwards = []
        run = args.runs / arm
        ready = registry.train_model(arm)
        require(ready["status"] == "OK" and ready["mode"] == "FROZEN_HOT" and
                ready["new_fit"] is False, "FROZEN_MODEL_READY")
        require(hash_file(run / "best.pt") == metadata[arm]["files"]["best.pt"], "FROZEN_WEIGHT")
        start = perf_counter()
        predictor = a_train.Forecast(arm, args.data, args.text, args.teacher / "models.py",
                                     run, phase=phase, device="cpu")
        load_seconds = perf_counter() - start
        require(predictor.dataset.truth is None and predictor.dataset.y is None and
                not predictor.model.training and predictor.dataset.stations.tolist() == ids, "CPU_INPUT")
        with np.load(run / "test.npz", allow_pickle=False) as archive:
            require(archive["stations"].tolist() == ids, "REFERENCE_AXIS")

        def cpu_forward(model, day, origin):
            require(model == arm, "FORWARD_MODEL")
            started = perf_counter()
            actual = predictor(day, origin)
            forwards.append(perf_counter() - started)
            return actual

        cache = {}
        first_tool = ToolBox(model_name=arm, registry=registry, split=phase, predictor=cpu_forward,
                             archives=predictions, shared_predictions=cache, **assets)
        first_tool.bind(key)
        first = first_tool.predict_outflow(args.station, args.date, args.start_time, arm)
        require(first["status"] == "OK" and not first["model_cache_hit"], "CPU_FORWARD_RECEIPT")
        hot_tool = ToolBox(model_name=arm, registry=registry, split=phase, predictor=cpu_forward,
                           archives=predictions, shared_predictions=cache, **assets)
        hot_tool.bind(key)
        hot = hot_tool.predict_outflow(args.station, args.date, args.start_time, arm)
        require(hot["status"] == "OK" and hot["model_cache_hit"] and len(forwards) == 1 and
                hot["request"] != first["request"] and hot["answer_fields"] == first["answer_fields"],
                "CROSS_REQUEST_HOT_CACHE")
        cached, check = next(iter(cache.values()))
        expected = np.maximum(predictions[arm][first_tool.d][first_tool.e - 12], 0)
        # Cross-check with an independently indexed scalar calculation across the complete key.
        pos = [(window, column) for window in range(6) for column in range(302)]
        differences = [abs(float(cached[w, c]) - float(expected[w, c])) for w, c in pos]
        largest = max(differences)
        count = sum(value > CPU_ATOL for value in differences)
        require(largest == check["max_abs"] and count == check["outside_atol"] == 0, "FROZEN_MATCH")
        archived = [round(float(x), 1) for x in expected[:, first_tool.i]]
        displayed = [item[1] for item in first["answer_fields"]["rows"]]
        result["models"][arm] = {"key": first["key"], "checkpoint_sha256": ready["version"],
                                   "archive_sha256": metadata[arm]["forecast"],
                                   "state": ready["mode"], "new_fit": ready["new_fit"],
                                   "shape": list(cached.shape), "numeric_check": check,
                                   "load_seconds": load_seconds, "cpu_forward_seconds": forwards[0],
                                   "forward_count": len(forwards), "fresh_receipt_id": first["receipt_id"],
                                   "fresh_cache_hit": first["model_cache_hit"],
                                   "hot_receipt_id": hot["receipt_id"], "hot_cache_hit": hot["model_cache_hit"],
                                   "cpu_and_archive_station_display_equal": archived == displayed}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("data", "text", "teacher", "runs", "confirmed"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--freeze", type=Path, default=AUDIT / "freeze.json")
    parser.add_argument("--date", default="2017-08-30")
    parser.add_argument("--start-time", default="18:00")
    parser.add_argument("--station", default=2035, type=int)
    print(json.dumps(check(parser.parse_args()), ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
