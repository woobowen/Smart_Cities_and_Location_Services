"""Independent A training view and boundary checks on CPU (no fit or test read)."""
import argparse
import json
from pathlib import Path

import numpy as np
import torch

from task3.formal import a_evaluate as score
from task3.formal import a_train as train


def close(actual, expected, label, tolerance=1e-6):
    score.require(np.allclose(actual, expected, atol=tolerance, rtol=0), label)


def audit(args):
    torch.set_num_threads(1)
    train_view = train.arrays(args.data / "train.npz")
    dev_view = train.arrays(args.data / "val.npz")
    source = train_view["flow"].astype("d")
    dtype = np.float32
    flattened = source.reshape(-1, 2)
    means = flattened.mean(0).astype(dtype)
    deviations = np.sqrt(((flattened - flattened.mean(0)) ** 2).mean(0)).astype(dtype)
    main = train.scales(train_view, "H")
    close(main["mean"], means, "training-only scaler means")
    close(main["std"], deviations, "training-only scaler deviations")
    out_only = train.scales(train_view, "O")
    changed = source.copy()
    changed[..., 0] += 123456
    altered = train.scales(dict(train_view, flow=changed), "O")
    close(altered["mean"], out_only["mean"], "O computes ingress scale", tolerance=0)
    close(altered["std"], out_only["std"], "O depends on ingress scale", tolerance=0)
    close(altered["sums"], out_only["sums"], "O prior depends on ingress", tolerance=0)
    development = train.AInput(args.data, "val", "H", main, "cpu", args.text)
    learning = train.AInput(args.data, "train", "H", main, "cpu", args.text)
    out_development = train.AInput(args.data, "val", "O", out_only, "cpu", args.text)
    close(out_development.x[..., 0].numpy(), 0, "O ingress is not hard zero", tolerance=0)
    close(out_development.x[..., 1].numpy(), development.x[..., 1].numpy(), "H/O outflow scale", tolerance=0)
    with np.load(args.score, allow_pickle=False) as evaluation:
        score.require(np.array_equal(dev_view["flow"][..., 1], evaluation["flow"]), "same dev truth source")
        listed = evaluation["listed"]
        gate = evaluation["gate"]
    choices = [int(np.flatnonzero(dev_view["work"] == day_kind)[0]) for day_kind in (0, 1)]
    choices.append(int(np.flatnonzero(listed)[0]))
    checked = []
    for d in dict.fromkeys(choices):
        for e in (12, 28):
            index = 17*d + e - 12
            true = dev_view["flow"][d, e:e+6, :, 1]
            histories = (dev_view["flow"][d, e-12:e] - means)/deviations
            group = source[train_view["work"] == dev_view["work"][d], ..., 1]
            prior = (group.mean(0)[e:e+6] - means[1])/deviations[1]
            close(development.truth[index], true, "raw target count", tolerance=0)
            close(development.x[index].numpy(), histories, "input cutoff")
            close(development.ha[index].numpy(), prior, "fixed train HA", tolerance=1e-5)
            context = development.context[index].numpy()
            close(context[:, [0, 1, 2, 3, 9, 10, 11, 12]], 0, "H weather/flags nonzero", tolerance=0)
            close(context[:, 4:9], dev_view["calendar"][d, e:e+6], "H calendar slots", tolerance=0)
            checked.append(dict(day=score.day_name(86+d), origin=e, workday=int(dev_view["work"][d]),
                                listed=bool(listed[d]), near_stations=int((gate[d] > .2).sum())))
    for d in (3, 30, 60):
        peer = (train_view["work"] == train_view["work"][d]) & (np.arange(86) != d)
        expected = (source[peer, 20:26, :, 1].mean(0) - means[1])/deviations[1]
        close(learning.ha[17*d+8].numpy(), expected, "HA retains its own day", tolerance=1e-5)
    args.output.mkdir(mode=0o700, parents=True, exist_ok=False)
    modified = dict(dev_view, flow=dev_view["flow"].copy())
    d, e = choices[-1], 20
    modified["flow"][d, e:, ...] += 100000
    np.savez_compressed(args.output / "val.npz", **modified)
    backbone = train.teacher_backbone(args.teacher)
    if args.run:
        from task3.formal.a_train import Forecast
        predictor = Forecast("H", args.data, args.text, args.teacher, args.run, phase="val", device="cpu")
        model = predictor.model
        method = "fixed trained H checkpoint"
    else:
        model = train.build("H", backbone).eval()
        method = "fixed initialized teacher H architecture fixture"
    changed_view = train.AInput(args.output, "val", "H", main, "cpu", args.text)
    index = slice(17*d+e-12, 17*d+e-11)
    with torch.inference_mode():
        before = development.forward(model, index)
        after = changed_view.forward(model, index)
        score.require(torch.equal(before, after), "changed target/future affects fixed forecast")
        event_model = train.build("E", backbone).eval()
        text0 = torch.zeros((1, 512))
        text1 = torch.ones((1, 512))
        zeros = torch.zeros((1, 302))
        history = development.x[index]
        optional = dict(prox=zeros, context=development.context[index], ha=development.ha[index])
        score.require(torch.equal(event_model(history, event=text0, **optional),
                                  event_model(history, event=text1, **optional)), "zero gate consumes text")
    score.require(np.any(development.truth[index] != changed_view.truth[index]), "fixture did not change truth")
    report = dict(phase="val", device="cpu", source="independent raw labels and indexed feature reconstruction",
                  workday_group_support=np.bincount(train_view["work"]).tolist(), sample=checked,
                  cutoff=dict(day=score.day_name(86+d), origin=e, changed_target_increment=100000,
                              fixed_model=method, max_forecast_difference=0.0),
                  O_zero_ingress=True, H_weather_and_flags_zero=True, controlled_zero_gate=True)
    score.write_json(args.output / "a-input-audit.json", report)
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("data", "score", "text", "teacher", "output", "run"):
        parser.add_argument(f"--{name}", type=Path, required=name != "run")
    audit(parser.parse_args())
