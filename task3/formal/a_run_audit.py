"""Verify finished A0c runs using published validation summaries and retained assets."""
import argparse
import json
import math
from pathlib import Path

from task3.formal import a_evaluate as score


ARMS = score.TRAINED
FIXED = dict(seed=42, epochs=60, stop=15, tol=.0001, logical_batch=64, eval_batch=32,
             lr=.001, weight_decay=.0001, clip=1.0, lr_factor=.5, lr_patience=4,
             lr_threshold=.0001, d_model=64, nhead=4, num_layers=2, dropout=.1,
             order_seed=1042, dropout_seed=2042, precision="FP32")


def inspect(folder, dev_scores, freeze):
    selected = []
    checkpoint_digests = set()
    for arm in ARMS:
        root = folder / arm
        if not (root / "run.json").exists():
            continue
        stats = score.read_json(root / "run.json")
        config = stats["config"]
        score.require(config["arm"] == arm and all(config[key] == value for key, value in FIXED.items()),
                      f"{arm}: training configuration")
        score.require(stats["teacher_models_sha256"] ==
                      "8067aba87f104f2f1fbe2c002c5c895783f703be27f380e51d93a21df610fba8",
                      f"{arm}: teacher source")
        score.require(stats["exit_code"] == 0 and stats["device"] == "cuda",
                      f"{arm}: execution device/status")
        checkpoint, val_digest = [score.digest(root / name) for name in ("best.pt", "val.npz")]
        score.require(checkpoint not in checkpoint_digests and checkpoint == stats["checkpoint_sha256"]
                      and val_digest == stats["validation_sha256"], f"{arm}: checkpoint/forecast binding")
        checkpoint_digests.add(checkpoint)
        if freeze:
            observed = {"best.pt": checkpoint, "val.npz": val_digest, "run.json": score.digest(root / "run.json")}
            score.require(observed == freeze["assets"][arm], f"{arm}: frozen assets")
        history = stats["history"]
        epochs = stats["epochs"]
        score.require(1 <= epochs <= 60 and len(history) == epochs, f"{arm}: reported epochs")
        best, chosen = math.inf, 0
        physical = config["physical_batch"]
        score.require(physical in (2, 4, 8), f"{arm}: physical batch size")
        batches = {22 * math.ceil(64 / x) + math.ceil(54 / x) for x in (2, 4, 8)}
        for epoch, item in enumerate(history, 1):
            value = item["validation_mae"]
            score.require(math.isfinite(value) and item["epoch"] == epoch and item["updates"] == 23
                          and item["physical_batches"] in batches, f"{arm}: epoch {epoch} run stats")
            if best - value > 1e-4:
                best, chosen = value, epoch
            if epoch != epochs:
                score.require(epoch - chosen < 15, f"{arm}: stop earlier")
        score.require(epochs == 60 or epochs - chosen == 15, f"{arm}: stop trigger")
        score.require(chosen == stats["best_epoch"] and best == stats["validation_mae"]
                      and abs(best-float(dev_scores[arm]["MAE"])) <= 1e-9, f"{arm}: selected epoch score")
        maxima = {}
        for name in ("allocated_MiB", "reserved_MiB", "process_MiB"):
            measured = [round(item[name], 5) for item in history if item.get(name) is not None]
            maxima[name] = max(measured) if measured else None
        selected.append(dict(arm=arm, epochs=epochs, best_epoch=chosen, validation_MAE=best,
                             parameters=stats["parameters"], physical_batches=sorted({i["physical_batches"] for i in history}),
                             updates_per_epoch=23, wall_s=stats["wall_s"], peaks_MiB=maxima,
                             checkpoint_sha256=checkpoint, validation_predictions_sha256=val_digest))
    score.require(selected, "no fitted A model checked")
    return selected


def repredict(args, checked):
    import numpy as np
    import torch

    from task3.formal.a_train import Forecast
    from task3.formal.react_agent_student import CPU_ATOL

    torch.set_num_threads(1)
    cases = ((86, 12), (89, 20), (97, 28))
    for record in checked:
        arm = record["arm"]
        folder = args.runs / arm
        forecast = Forecast(arm, args.data, args.text, args.teacher, folder, phase="val", device="cpu")
        score.require(all(p.dtype == torch.float32 for p in forecast.model.parameters()), f"{arm}: weight dtype")
        saved = score.load_prediction(folder / "val.npz", score.DAYS["val"], forecast.dataset.stations)
        largest = 0.0
        differing = 0
        for d, e in cases:
            change = abs(forecast(d, e) - saved[d-86, e-12])
            largest = max(largest, float(change.max()))
            differing += int(np.count_nonzero(change > CPU_ATOL))
        score.require(differing == 0, f"{arm}: checkpoint does not reproduce validation sample")
        record["sampled_cpu_replay"] = dict(origins=[dict(day=score.day_name(d), e=e) for d, e in cases],
                                            keys=len(cases)*6*302, atol_people=CPU_ATOL,
                                            maximum_difference=largest, keys_outside_atol=differing)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--runs", type=Path, required=True)
    p.add_argument("--metrics", type=Path, required=True)
    p.add_argument("--freeze", type=Path)
    p.add_argument("--output", type=Path, required=True)
    for name in ("data", "text", "teacher"):
        p.add_argument(f"--{name}", type=Path)
    args = p.parse_args()
    metrics = {row["arm"]: row for row in score.table(args.metrics) if row["split"] == "val"}
    freeze = score.read_json(args.freeze) if args.freeze else None
    checked = inspect(args.runs, metrics, freeze)
    if any((args.data, args.text, args.teacher)):
        score.require(all((args.data, args.text, args.teacher)), "CPU model replay requires data, text and teacher")
        repredict(args, checked)
    missing = sorted(set(ARMS) - {row["arm"] for row in checked})
    score.write_json(args.output, dict(checked=checked, missing=missing, epochs=sum(r["epochs"] for r in checked),
                                      freeze_sha256=score.digest(args.freeze) if args.freeze else None))
    print(json.dumps(dict(checked=len(checked), missing=missing)))


if __name__ == "__main__":
    main()
