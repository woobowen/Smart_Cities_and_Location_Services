"""Partition the teacher A0c cache before fitting or reading evaluation truth."""
import argparse
from datetime import date, timedelta
from hashlib import sha256
import json
from pathlib import Path

import numpy as np

from task3.cpu.facts import station_axis
from task3.cpu.ridge import LOW

CACHE = "e1d9b42f5c3cb9560ccb9df5e909c719176e6725ff957c459964e8ca5046e7f0"
STATION_AXIS = "d9747c1ea16630be52c08898fdbc05cdb903460f82e685140bb021c1e8ab9805"
START = date(2017, 5, 1)
ENDS = np.arange(12, 29)
HISTORY = ENDS[:, None] + np.arange(-12, 0)
TARGETS = ENDS[:, None] + np.arange(6)
SPLITS = {"train": (0, 86), "val": (86, 98), "test": (98, 123)}


def digest(path):
    with Path(path).open("rb") as stream:
        return sha256_file(stream)


def sha256_file(stream):
    from hashlib import file_digest

    return file_digest(stream, "sha256").hexdigest()


def write_json(path, data):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
    temporary.replace(path)


def load_archive(path):
    if digest(path) != CACHE:
        raise ValueError("A0c cache digest differs from the teacher member")
    return np.load(path, allow_pickle=False)


def validate_station(stations):
    if stations.shape != (302,) or station_axis(stations.tolist()) != STATION_AXIS:
        raise ValueError("A0c native station order mismatch")


def prepare(cache, out, phase, freeze=None):
    if phase == "test":
        frozen = json.loads(Path(freeze).read_text()) if freeze else None
        if not frozen:
            raise ValueError("Freeze validation decisions before projecting A test inputs")
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    names = ("train", "val") if phase == "dev" else ("test",)
    products = [out / (f"{name}{suffix}.npz") for name in names for suffix in ("", "-oracle")]
    receipt = out / f"a-{phase}-data.json"
    if receipt.is_file():
        previous = json.loads(receipt.read_text())
        if previous["files"] == {p.name: digest(p) for p in products}:
            if phase != "test" or previous["freeze"] == digest(freeze):
                return previous
        raise ValueError("Previously projected input differs from its receipt")
    if any(p.exists() for p in products):
        raise FileExistsError("Unreceipted A projection exists")
    with load_archive(cache) as z:
        stations = z["station_ids"]
        validate_station(stations)
        for name in names:
            lo, hi = SPLITS[name]
            days = np.arange(lo, hi, dtype="i8")
            flow = z["flows"][lo:hi]
            work = z["workday"][lo:hi]
            calendar = z["calendar"][lo:hi]
            timestamps = z["timestamps_ns"][lo:hi]
            expected_clock = (np.datetime64("2017-05-01T06:00", "ns")
                              + days[:, None] * np.timedelta64(1, "D")
                              + np.arange(34) * np.timedelta64(30, "m")).astype("i8")
            if (flow.shape != (hi - lo, 34, 302, 2) or not np.isfinite(flow).all()
                    or not (flow >= 0).all() or not (flow == np.floor(flow)).all()
                    or not np.array_equal(timestamps, expected_clock)
                    or not np.isin(work, (0, 1)).all()
                    or not np.array_equal(calendar[:, :, 0], np.broadcast_to(work[:, None], (len(days), 34)))):
                raise ValueError(f"Invalid teacher axes or counts on {name}")
            if name == "train":
                total = flow[..., 1].sum((1, 2), dtype="f8")
                if tuple(np.flatnonzero(total < .1 * np.median(total))) != LOW:
                    raise ValueError("Six retained low-sampling days no longer agree")
            # Test model callers receive only the per-origin overlapping history windows.
            # Development keeps day arrays for the leave-one-day training prior.
            if name == "test":
                model_input = {"history": flow[:, HISTORY]}
            else:
                model_input = {"flow": flow}
            np.savez_compressed(out / f"{name}.npz", **model_input, days=days,
                                ids=stations, work=work, calendar=calendar)
            # Only the C retrospective arm loads this separate file.
            np.savez_compressed(out / f"{name}-oracle.npz", days=days, ids=stations,
                                weather=z["weather"][lo:hi], flags=z["event_flags"][lo:hi])
    summary = {"cache_sha256": CACHE, "station_axis": STATION_AXIS, "phase": phase,
               "files": {p.name: digest(p) for p in products}, "clock": "Asia/Shanghai 06:00, 30 min",
               "splits": {key: SPLITS[key] for key in names}, "low_train_days": list(LOW)}
    if phase == "test":
        summary["freeze"] = digest(freeze)
    write_json(receipt, summary)
    return summary


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("phase", choices=["dev", "test"])
    p.add_argument("cache", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--freeze", type=Path)
    a = p.parse_args()
    print(json.dumps(prepare(a.cache, a.output, a.phase, a.freeze), ensure_ascii=False))


if __name__ == "__main__":
    main()
