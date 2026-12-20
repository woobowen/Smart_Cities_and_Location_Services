"""Predict the frozen A0c roster exactly once, without invoking the scorer."""
import argparse
import json
import os
from pathlib import Path

import torch

from task3.formal.a_data import digest, write_json
from task3.formal.a_train import ARMS, Forecast, device_guard, save_prediction, utc


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data", type=Path, required=True)
    p.add_argument("--text", type=Path, required=True)
    p.add_argument("--teacher", type=Path, required=True)
    p.add_argument("--runs", type=Path, required=True)
    p.add_argument("--freeze", type=Path, required=True)
    p.add_argument("--device", choices=["cpu", "cuda"], default="cuda")
    a = p.parse_args()
    device_guard(a.device)
    torch.set_num_threads(min(4, int(os.environ.get("LAB3_THREADS", "2"))))
    lock = json.loads(a.freeze.read_text())
    identity = digest(a.freeze)
    view = json.loads((a.data / "a-test-data.json").read_text())
    if view["freeze"] != identity or not all(digest(a.data / k) == v for k, v in view["files"].items()):
        raise ValueError("A0c test view was not created under this freeze")
    allowed = [arm for arm in lock["arms"] if arm in ARMS]
    for arm in allowed:
        for member, expected in lock["assets"][arm].items():
            if digest(a.runs / arm / member) != expected:
                raise ValueError(f"Frozen {arm} artifact changed")
    if any(arm in allowed for arm in ("E", "SE")):
        receipt = json.loads((a.text / "text-test.json").read_text())
        if (receipt["freeze_sha256"] != identity or
                digest(a.text / "event-test.npz") != receipt["activities"]["test"]["array_sha256"]):
            raise ValueError("Test activity evidence does not match frozen execution")
    began = utc()
    files = {}
    for arm in allowed:
        folder = a.runs / arm
        path = folder / "test.npz"
        if path.exists():
            previous = json.loads((folder / "test-predict.json").read_text())
            if previous["freeze_sha256"] != identity or previous["prediction_sha256"] != digest(path):
                raise ValueError(f"Cannot reconcile previously written test prediction for {arm}")
        else:
            forecast = Forecast(arm, a.data, a.text, a.teacher, folder, device=a.device)
            save_prediction(path, forecast.dataset, forecast.dataset.full_prediction(forecast.model))
            write_json(folder / "test-predict.json", dict(
                freeze_sha256=identity, prediction_sha256=digest(path), utc=utc(),
                device=a.device, weight_sha256=lock["assets"][arm]["best.pt"]))
            del forecast
        files[arm] = digest(path)
        print(json.dumps({"arm": arm, "keys": 770100, "prediction_sha256": files[arm]}), flush=True)
    write_json(a.runs / "test-predictions.json", dict(
        freeze_sha256=identity, start=began, finish=utc(), prediction_sha256=files, device=a.device,
        peak_allocated_MiB=torch.cuda.max_memory_allocated() / 2**20 if a.device == "cuda" else None,
        peak_reserved_MiB=torch.cuda.max_memory_reserved() / 2**20 if a.device == "cuda" else None))


if __name__ == "__main__":
    main()
