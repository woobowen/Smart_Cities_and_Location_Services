"""A0c scoring, fixed candidate selection, and separated confirmation.

Custody subcommands project verified teacher assets. Training does not consume
the score files. Predictions and scoring views stay in the private workspace.
"""
import argparse
import csv
from datetime import date, datetime, timedelta, timezone
from hashlib import file_digest, sha256
import json
import math
from pathlib import Path

import numpy as np

BASE = date(2017, 5, 1)
DAYS = {"val": np.arange(86, 98), "test": np.arange(98, 123)}
ORIGINS = np.arange(12, 29)
HORIZONS = np.arange(1, 7)
SLOTS = ORIGINS[:, None] + HORIZONS - 1
STATIONS = 302
REFERENCE = ("HA86", "HA80", "MED86", "WEEK7", "RIDGE")
TRAINED = ("H", "T", "S", "E", "SE", "O", "C", "N", "Q", "I")
CANDIDATES = ("MED86", "WEEK7", "RIDGE", "T", "H")
ARMS = REFERENCE + TRAINED
PAIRS = (
    ("T", "H"), ("H", "O"), ("H", "C"), ("WEEK7", "H"),
    ("H", "S"), ("H", "E"), ("S", "SE"), ("E", "SE"),
    ("N", "S"), ("I", "S"), ("Q", "S"), ("HA86", "HA80"),
)
KEYS_PER_DAY = len(ORIGINS) * len(HORIZONS) * STATIONS
EPS = 1e-9
RIDGE_SHA = "4d719423f246d53bd7a471681a96e93692a1bd6e342ff877eac41e67146a762c"
PAIRED_SHA = "13a6965933160112c8f49bbb93d9298e26d47c7c06c01aa015cbb6fd6e46bbaf"
FILE_SHA = {
    "metroflow_30min.npz": "e1d9b42f5c3cb9560ccb9df5e909c719176e6725ff957c459964e8ca5046e7f0",
    "workday_calendar.csv": "d5c2bd28f4636f48a4ca7dc23ccf29f41d7c3e598411ad3a950702d08da03a8a",
    "stationInfo.csv": "a180d4582b696ed5fb70d5d5544bab7a6b6ceecc22bdefb100108c9a15b64fe4",
    "event_list.json": "6050d5c69b0fb57ee03ad744248d7ad0c40dfeebb5ef1839dd895c8af8d639a1",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    with Path(path).open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def utc():
    return datetime.now(timezone.utc).isoformat()


def day_name(d):
    return (BASE + timedelta(days=int(d))).isoformat()


def table(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream, skipinitialspace=True))


def read_json(path):
    return json.loads(Path(path).read_bytes())


def write_json(path, obj):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(obj, stream, ensure_ascii=False, allow_nan=False, indent=2)
        stream.write("\n")


def write_csv(path, rows):
    if rows:
        with path.open("x", encoding="utf-8", newline="") as stream:
            output = csv.DictWriter(stream, fieldnames=list(rows[0]))
            output.writeheader()
            output.writerows(rows)


def verify_sources(data, names):
    for name in names:
        require(digest(data / name) == FILE_SHA[name], f"teacher source identity: {name}")


def read_score_source(data, split):
    """Independent custody projection from raw counts and the calendar record."""
    verify_sources(data, FILE_SHA)
    days = DAYS[split]
    start, stop = int(days[0]), int(days[-1]) + 1
    with np.load(data / "metroflow_30min.npz", allow_pickle=False) as archive:
        all_flow = archive["flows"]
        require(all_flow.shape == (123, 34, 302, 2), "archive shape")
        flow = all_flow[start:stop, ..., 1].copy()
        del all_flow
        stations = archive["station_ids"]
        marks = archive["event_flags"][start:stop]
        stamps = archive["timestamps_ns"][start:stop]
        work = archive["workday"][start:stop]
        weather = archive["weather"]
        training_weather = weather[:86].astype("d")
        local_weather = weather[start:stop].astype("d")
    require(np.isfinite(flow).all() and (flow >= 0).all() and np.equal(flow, flow.astype("i8")).all(),
            "raw outflow counts")
    rows = table(data / "stationInfo.csv")
    require(np.array_equal(stations, [int(row["stationID"]) for row in rows]), "teacher station order")
    require(sha256(json.dumps(stations.tolist(), separators=(",", ":")).encode()).hexdigest()
            == "d9747c1ea16630be52c08898fdbc05cdb903460f82e685140bb021c1e8ab9805",
            "anchored station order")
    recorded = {row["date"]: int(row["isWorday"]) for row in table(data / "workday_calendar.csv")}
    require(np.array_equal(work, [recorded[day_name(d).replace("-", "")] for d in days]), "calendar mismatch")
    expected_stamps = np.array([[np.datetime64(day_name(d), "ns") + np.timedelta64(360 + 30*s, "m")
                                 for s in range(34)] for d in days]).view("i8")
    require(np.array_equal(stamps, expected_stamps), "clock mismatch")
    quantiles = []
    for channel, probability in ((2, .95), (3, .95), (1, .05), (1, .95)):
        values = sorted(training_weather[..., channel].ravel())
        offset = (len(values) - 1) * probability
        left = int(offset)
        quantiles.append(values[left] + (offset - left) * (values[left + 1] - values[left]))
    _, temperature, rain, wind = local_weather.transpose(2, 0, 1)
    masks = np.stack((rain > quantiles[0], wind > quantiles[1],
                      (temperature < quantiles[2]) | (temperature > quantiles[3]),
                      np.broadcast_to(work[:, None] == 0, (len(days), 34))), axis=-1)
    require(np.array_equal(masks, marks), "independent exact flag check")
    listed, gate = read_activity(data, rows, days)
    return dict(day=days, stations=stations, flow=flow, flags=marks, listed=listed, gate=gate)


def read_activity(data, station_rows, days):
    """Evaluate geography using a scalar haversine path and the pinned list."""
    events = read_json(data / "event_list.json")
    gate = np.zeros((len(days), len(station_rows)), dtype="f")
    listed = np.zeros(len(days), dtype=bool)
    locations = [(math.radians(float(r["lon"])), math.radians(float(r["lat"]))) for r in station_rows]
    venue_gate = {}
    for i, d in enumerate(days):
        for start, stop, venue, *_ in events["events"]:
            if start <= day_name(d) <= stop:
                listed[i] = True
                if venue not in venue_gate:
                    lon, lat = map(math.radians, events["venues"][venue])
                    weights = []
                    for x, y in locations:
                        a = math.sin((y-lat)/2)**2 + math.cos(lat)*math.cos(y)*math.sin((x-lon)/2)**2
                        weight = math.exp(-2 * 6371000 * math.asin(math.sqrt(min(1, a))) / 800)
                        weights.append(weight if weight >= .05 else 0)
                    venue_gate[venue] = np.array(weights, dtype="f")
                gate[i] = np.maximum(gate[i], venue_gate[venue])
    return listed, gate


def axis_index(actual, expected, name):
    require(actual.ndim == 1 and actual.dtype.kind in "iu", f"{name} axis data type")
    require(len(actual) == len(expected), f"{name} axis count")
    lookup = {int(value): i for i, value in enumerate(actual)}
    require(len(lookup) == len(expected) and set(lookup) == set(expected),
            f"{name} axis contains duplicate, omitted or unknown key")
    return [lookup[int(value)] for value in expected]


def load_prediction(path, days, stations):
    with np.load(path, allow_pickle=False) as file:
        raw = file["prediction"]
        axes = [file["day"], file["origins"] if "origins" in file else ORIGINS,
                file["horizon"] if "horizon" in file else HORIZONS, file["stations"]]
    aligned = [axis_index(source, target, key) for source, target, key in zip(
        axes, [days, ORIGINS, HORIZONS, stations], ["day", "origin", "horizon", "station"], strict=True)]
    require(raw.shape == tuple(map(len, axes)), f"{path.name}: prediction shape")
    require(raw.dtype.kind in "iuf" and np.isfinite(raw).all(), f"{path.name}: invalid forecasting values")
    return raw[np.ix_(*aligned)].astype("d", copy=False)


def save_prediction(folder, arm, days, stations, raw):
    with (folder / f"{arm}.npz").open("xb") as output:
        np.savez_compressed(output, prediction=raw, day=days, origins=ORIGINS,
                            horizon=HORIZONS, stations=stations)


def import_refs(paired, scores, output):
    require(digest(paired) == PAIRED_SHA, "R1.5.4 paired readback digest mismatch")
    days, stations, flow, *_ = load_score(scores, "val")
    with np.load(paired, allow_pickle=False) as archive:
        require(np.array_equal(stations, archive["ids"]), "R1.5.4 station order")
        require(np.array_equal(flow[:, SLOTS], archive["y"]), "R1.5.4 labeled values")
        predictions = archive["p"]
    require(predictions.shape == (5, 12, 17, 6, STATIONS) and np.isfinite(predictions).all(),
            "R1.5.4 prediction shape")
    output.mkdir(parents=True, exist_ok=True)
    for arm, values in zip(REFERENCE, predictions, strict=True):
        save_prediction(output, arm, days, stations, values)


def reference_inputs(data, split):
    """Custody stream. The predictor receives train, then one day of legal input."""
    verify_sources(data, ("metroflow_30min.npz",))
    days = DAYS[split]
    with np.load(data / "metroflow_30min.npz", allow_pickle=False) as archive:
        station = archive["station_ids"]
        archive_flow = archive["flows"]
        work = archive["workday"]
    yield station, archive_flow[:86, ..., 1].copy(), work[:86].copy()
    for d in days:
        lag = archive_flow[d-7, ..., 1][SLOTS].copy()
        histories = tuple(archive_flow[d, e-12:e].copy() for e in ORIGINS)
        yield d, int(work[d]), lag, histories


def reference_predict(data, split, output, ridge):
    """Recompute deterministic references from fixed train stats, without fitting."""
    if ridge:
        require(digest(ridge) == RIDGE_SHA, "ridge checkpoint identity")
        with np.load(ridge, allow_pickle=False) as source:
            model = dict(source)
    days = DAYS[split]
    view = reference_inputs(data, split)
    station, train, work = next(view)
    low = np.flatnonzero(train.sum(axis=(1, 2), dtype="d") < .1 * np.median(train.sum(axis=(1, 2), dtype="d")))
    require(low.tolist() == [3, 7, 8, 46, 57, 58] and work[low].all(), "six low-sampling workdays")
    keep = ~np.isin(np.arange(86), low)
    tables = [
        np.stack([stat(train[(work == k) & subset].astype("d"), axis=0) for k in (0, 1)])
        for stat, subset in ((np.mean, True), (np.mean, keep), (np.median, True))
    ]
    if ridge:
        require(np.array_equal(model["ids"], station) and model["coef"].shape == (60, 6)
                and model["b"].shape == (6,), "ridge axes and dimensions")
        normalized = (tables[0] - model["mu"][1]) / model["sd"][1]
        require(np.array_equal(normalized, model["ha"]), "ridge prior identity")
    output.mkdir(parents=True, exist_ok=True)
    predictions = {arm: [] for arm in REFERENCE if ridge or arm != "RIDGE"}
    for d, k, weekly, histories in view:
        for arm, mean in zip(REFERENCE[:3], tables, strict=True):
            predictions[arm].append(mean[k, SLOTS])
        predictions["WEEK7"].append(weekly)
        if ridge:
            ridge_day = []
            for e, history in zip(ORIGINS, histories, strict=True):
                raw = history.astype("d")
                lag = ((raw[::-1] - model["mu"]) / model["sd"]).transpose(1, 0, 2).reshape(STATIONS, 24)
                hour = SLOTS[e - 12] * 2 * np.pi / 34
                weekday = (d % 7) * 2 * np.pi / 7
                cal = np.column_stack([np.full(6, k), np.sin(hour), np.cos(hour),
                                       np.full(6, np.sin(weekday)), np.full(6, np.cos(weekday))]).ravel()
                ha = model["ha"][k, e:e+6].T
                inputs = np.column_stack((lag, np.broadcast_to(cal, (STATIONS, 30)), ha))
                ridge_day.append(((inputs @ model["coef"] + model["b"] + ha) * model["sd"][1] + model["mu"][1]).T)
            predictions["RIDGE"].append(ridge_day)
    for arm, values in predictions.items():
        save_prediction(output, arm, days, station, np.asarray(values))


def load_score(path, split):
    with np.load(path, allow_pickle=False) as file:
        days, stations, flow, flags, listed, gate = (file[k] for k in ("day", "stations", "flow", "flags", "listed", "gate"))
    require(np.array_equal(days, DAYS[split]) and stations.shape == (STATIONS,)
            and stations.dtype.kind in "iu" and len(np.unique(stations)) == STATIONS, "score key domain")
    require(flow.shape == (len(days), 34, STATIONS) and flags.shape == (len(days), 34, 4), "truth axes")
    require(flow.dtype.kind in "iuf" and np.isfinite(flow).all() and (flow >= 0).all()
            and np.equal(flow, flow.astype("i8")).all(), "invalid truth counts")
    require(np.isin(flags, [0, 1]).all() and ((flags[..., 3] == flags[:, :1, 3]).all()), "unknown flags")
    require(listed.shape == (len(days),) and gate.shape == (len(days), STATIONS)
            and listed.dtype.kind == "b" and np.isfinite(gate).all()
            and np.isin(gate[~listed], [0]).all() and ((gate == 0) | ((gate >= .05) & (gate <= 1))).all(),
            "invalid listed days or gate")
    return days, stations, flow, flags, listed, gate


def metrics(truth, errors, negative, mask):
    y = truth[mask]
    e = errors[mask]
    n = y.size
    sae = float(np.sum(np.abs(e), dtype="d"))
    sse = float(np.sum(e*e, dtype="d"))
    total = int(np.sum(y, dtype="i8"))
    return dict(n=n, N=int(mask.sum()), sae=sae, sse=sse, truth=total,
                MAE=sae/n if n else None, RMSE=math.sqrt(sse/n) if n else None,
                WMAPE=sae/total if total else None, bias=float(np.sum(e, dtype="d"))/n if n else None,
                zeros=int(np.count_nonzero(y == 0)), negative=int(np.count_nonzero(negative[mask])),
                negative_rate=float(np.count_nonzero(negative[mask]))/n if n else None)


def axis_metrics(truth, errors, negative, axis):
    """Pool the supplied axes while keeping either station or forecast origin."""
    n = math.prod(truth.shape[i] for i in axis)
    sae = np.abs(errors).sum(axis=axis, dtype="d")
    sse = (errors * errors).sum(axis=axis, dtype="d")
    total = truth.sum(axis=axis, dtype="i8")
    bias = errors.sum(axis=axis, dtype="d") / n
    zeros = np.count_nonzero(truth == 0, axis=axis)
    below = np.count_nonzero(negative, axis=axis)
    return [
        dict(n=n, N=n, sae=float(s), sse=float(q), truth=int(t), MAE=float(s/n),
             RMSE=math.sqrt(q/n), WMAPE=float(s/t) if t else None, bias=float(b), zeros=int(z),
             negative=int(m), negative_rate=float(m/n))
        for s, q, t, b, z, m in zip(sae.flat, sse.flat, total.flat, bias.flat,
                                    zeros.flat, below.flat, strict=True)
    ]


def scope_groups(truth, days, flags, listed, gate):
    flags = flags[:, SLOTS].astype(bool)
    ext = flags[..., :3].any(-1)
    rest = flags[..., 3]
    mask = {
        "all": np.ones(ext.shape, dtype=bool), "normal": ~(ext | rest), "extreme": ext,
        "rest": rest, "both": ext & rest, **{f"h{h}": HORIZONS == h for h in HORIZONS},
    }
    groups = {k: np.broadcast_to(v[..., None], truth.shape) for k, v in mask.items()}
    groups.update({f"origin_{e:02d}": np.broadcast_to((ORIGINS == e)[None, :, None, None], truth.shape)
                   for e in ORIGINS})
    groups.update({day_name(d): np.broadcast_to((days == d)[:, None, None, None], truth.shape) for d in days})
    event_scope = {"event_near": gate > .2, "event_other": listed[:, None] & (gate <= .2),
                   "event_no_list": ~listed[:, None], "event_positive": gate > 0,
                   "event_zero_on_list": listed[:, None] & (gate == 0)}
    groups.update({k: np.broadcast_to(v[:, None, None, :], truth.shape) for k, v in event_scope.items()})
    return groups


def independent(flow, raw, report, flags, listed, gate):
    """Separate scalar residual and group reduction, keeping target index explicit."""
    expected_groups = ("all", "normal", "extreme", "rest", "both", "h6",
                       "event_near", "event_other", "event_no_list")
    accumulators = {g: [0, [], [], 0] for g in expected_groups}

    def accumulate(group, values, errors):
        row = accumulators[group]
        row[0] += len(values)
        row[1].append(math.fsum(map(abs, errors)))
        row[2].append(math.fsum(error * error for error in errors))
        row[3] += sum(map(int, values))

    for d in range(len(flow)):
        activity = ["event_near" if value > .2 else "event_other" if listed[d] else "event_no_list"
                    for value in gate[d]]
        for ei, e in enumerate(ORIGINS):
            for hi, h in enumerate(HORIZONS):
                rain, wind, temperature, rest = flags[d, e+h-1]
                extreme = bool(rain or wind or temperature)
                group = ["all"]
                if not (extreme or rest):
                    group.append("normal")
                if extreme:
                    group.append("extreme")
                if rest:
                    group.append("rest")
                if extreme and rest:
                    group.append("both")
                if h == 6:
                    group.append("h6")
                y = flow[d, e+h-1].tolist()
                err = [max(float(v), 0.0)-float(t) for v, t in zip(raw[d, ei, hi], y, strict=True)]
                eligible_y, eligible_err = {}, {}
                for scope, value, error in zip(activity, y, err, strict=True):
                    eligible_y.setdefault(scope, []).append(value)
                    eligible_err.setdefault(scope, []).append(error)
                for scope, values in eligible_y.items():
                    accumulate(scope, values, eligible_err[scope])
                for g in group:
                    accumulate(g, y, err)
    max_diff = dict(MAE=0.0, RMSE=0.0, WMAPE=0.0)
    for group, (n, sae, sse, total) in accumulators.items():
        row = report[group]
        require(row["n"] == n and row["truth"] == total, f"independent support {group}")
        if n:
            for name, value in (("MAE", math.fsum(sae)/n), ("RMSE", math.sqrt(math.fsum(sse)/n)),
                                ("WMAPE", math.fsum(sae)/total if total else None)):
                if value is not None:
                    max_diff[name] = max(max_diff[name], abs(value-row[name]))
    require(max(max_diff.values()) <= EPS, "independent metric mismatch")
    return max_diff


def date_blocks(days, listed):
    blocks = []
    for d in days[listed].tolist():
        if not blocks or blocks[-1][-1] != d-1:
            blocks.append([])
        blocks[-1].append(d)
    return blocks


def pair_result(parent, child, delta, report, groups, days, stations, listed, check_eligibility):
    def part(g):
        return float(delta[g].mean()) if g.any() else None
    gain = {k: part(g) for k, g in groups.items() if k.startswith("event_") or k in
            ("all", "normal", "extreme", "rest", "both", *(f"h{i}" for i in HORIZONS))}
    day_diff = delta.mean(axis=(1, 2, 3))
    guard = {k: gain[k] for k in ("normal", "extreme", "rest", "h6")}
    guard["RMSE"] = report[parent]["all"]["RMSE"] - report[child]["all"]["RMSE"]
    deletions = {day_name(d): float(np.delete(day_diff, i).mean()) for i, d in enumerate(days)}
    selected = None
    if check_eligibility:
        selected = (gain["all"] > EPS and all(v > EPS for v in deletions.values())
                    and all(v is not None and v >= -EPS for v in guard.values()))
    day_station = delta.mean(axis=(1, 2))
    def record(index):
        i, j = np.unravel_index(index, day_station.shape)
        return dict(day=day_name(days[i]), station=int(stations[j]), MAE_gain=float(day_station[i, j]))
    blocks = date_blocks(days, listed)
    return dict(parent=parent, child=child, gain=gain, guard=guard, eligible=selected,
                drop_day=deletions, drop_7d={day_name(d): float(np.delete(day_diff, np.arange(i, i+7)).mean())
                                            for i, d in enumerate(days[:-6])},
                drop_event_block=[dict(days=[day_name(d) for d in b], gain=float(day_diff[~np.isin(days, b)].mean()))
                                  for b in blocks],
                event_block=[dict(days=[day_name(d) for d in b], gain=float(day_diff[np.isin(days, b)].mean()))
                             for b in blocks],
                improved=dict(days=int(np.count_nonzero(day_diff>EPS)),
                              stations=int(np.count_nonzero(delta.mean(axis=(0, 1, 2))>EPS)),
                              origins=int(np.count_nonzero(delta.mean(axis=(2, 3))>EPS))),
                count=dict(days=len(days), stations=len(stations), origins=len(days)*len(ORIGINS)),
                best=record(day_station.argmax()), worst=record(day_station.argmin()))


def summarize(args, split, arms):
    days, stations, flow, flags, listed, gate = load_score(args.score, split)
    truth = flow[:, SLOTS].astype("d")
    require(truth.shape == (len(days), 17, 6, 302), "target key shape")
    groups = scope_groups(truth, days, flags, listed, gate)
    scene_counts = [int(groups[k].sum())//STATIONS for k in ("normal", "extreme", "rest", "both")]
    expected = {"val": [413, 436, 408, 33], "test": [1586, 419, 612, 67]}
    require(scene_counts == expected[split], f"scene denominators {scene_counts}")
    if split == "val":
        require((int(listed.sum()), len(date_blocks(days, listed)), int((gate > .2).sum())) == (7, 3, 24),
                "validation activity support")
    daily = []
    by_station = []
    by_origin = []
    scores = {}
    absolute = {}
    audit = {"source_sha256": digest(args.score), "files": {}, "independent_max_diff": {},
             "scenario_origin_horizons": dict(zip(("normal", "extreme", "rest", "both"), scene_counts)),
             "station_key_scope": {"days": [day_name(days[0]), day_name(days[-1])],
                                   "origins": [12, 28], "horizons": [1, 6], "stations": len(stations),
                                   "keys": int(truth.size), "distinct_targets": len(days)*22*len(stations)},
             "event_days": int(listed.sum()), "near_station_days": int((gate > .2).sum())}
    anchors = read_json(args.anchors)["cpu_validation_full"] if getattr(args, "anchors", None) else None
    for arm in arms:
        path = args.predictions / f"{arm}.npz"
        raw = load_prediction(path, days, stations)
        error = np.maximum(raw, 0) - truth
        negative = raw < 0
        arm_score = {g: metrics(truth, error, negative, m) for g, m in groups.items()}
        scores[arm] = arm_score
        absolute[arm] = np.abs(error)
        audit["files"][arm] = digest(path)
        audit["independent_max_diff"][arm] = independent(flow, raw, arm_score, flags, listed, gate)
        if anchors and arm in anchors:
            official = anchors[arm]
            require(all(abs(official[k] - arm_score["all"][k]) <= EPS
                        for k in ("MAE", "RMSE", "WMAPE", "n", "truth", "zeros", "negative")), f"historical identity {arm}")
        for d in days:
            record = arm_score[day_name(d)]
            daily.append(dict(task="A", route="A0c", split=split, arm=arm, day=day_name(d), direction="out",
                              **{k: record[k] for k in ("n", "sae", "sse", "truth")}))
        by_station.extend(dict(split=split, arm=arm, station=int(r), **m)
                          for r, m in zip(stations, axis_metrics(truth, error, negative, (0, 1, 2)), strict=True))
        by_origin.extend(dict(split=split, arm=arm, day=day_name(d), origin=int(e), **m)
                         for (d, e), m in zip(((d, e) for d in days for e in ORIGINS),
                                              axis_metrics(truth, error, negative, (2, 3)), strict=True))
    pairs = [(p, c) for p, c in PAIRS + tuple(("HA86", a) for a in CANDIDATES) if p in arms and c in arms]
    frozen = read_json(args.freeze)["preselected"] if split == "test" else None
    comparison = {f"{p}->{c}": pair_result(
        p, c, absolute[p]-absolute[c], scores, groups, days, stations, listed,
        p == "HA86" and c in (CANDIDATES if split == "val" else (frozen,)))
                  for p, c in pairs}
    effects = {}
    if all(c in scores for c in ("H", "S", "E", "SE")):
        effects["interaction"] = {k: (scores["S"][k]["MAE"]+scores["E"][k]["MAE"]
                                      -scores["H"][k]["MAE"]-scores["SE"][k]["MAE"])
                                  for k in groups if scores["H"][k]["n"]}
        contrast = absolute["S"]-absolute["SE"]
        partition = ("event_near", "event_other", "event_no_list")
        require(np.all(sum(groups[k].astype("i1") for k in partition) == 1), "activity partition")
        effects["S_to_SE_partition"] = {g: dict(n=int(groups[g].sum()), N=int(contrast.size),
                                                SAE_gain=float(contrast[groups[g]].sum(dtype="d")))
                                         for g in partition}
        conserved = sum(v["SAE_gain"] for v in effects["S_to_SE_partition"].values())/contrast.size
        require(abs(conserved - comparison["S->SE"]["gain"]["all"]) <= EPS, "event attribution mismatch")
        effects["conserved_MAE_gain"] = conserved
    available = [c for c in CANDIDATES if f"HA86->{c}" in comparison and comparison[f"HA86->{c}"]["eligible"]]
    recommended = min(available, key=lambda a: scores[a]["all"]["MAE"]) if available else "HA86"
    candidate = dict(minimum_error=min(arms, key=lambda a: scores[a]["all"]["MAE"]), eligible=available)
    candidate["minimum_primary_error"] = min((a for a in ("HA86", *CANDIDATES) if a in arms),
                                             key=lambda a: scores[a]["all"]["MAE"])
    if split == "val":
        candidate.update(preselected=recommended, fallback="HA86")
    else:
        keep = frozen != "HA86" and frozen in available
        candidate.update(dev_preselected=frozen, confirmed=keep if frozen != "HA86" else None,
                         recommendation=frozen if keep else "HA86")
    args.output.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_csv(args.output / "daily.csv", daily)
    write_csv(args.output / "groups.csv", [dict(split=split, arm=a, group=g, **r)
                                        for a, arm_score in scores.items() for g, r in arm_score.items()])
    write_csv(args.output / "metrics.csv", [dict(split=split, arm=a, **group["all"])
                                          for a, group in scores.items()])
    write_csv(args.output / "by_station.csv", by_station)
    write_csv(args.output / "by_origin.csv", by_origin)
    write_json(args.output / "comparison.json", comparison)
    write_json(args.output / "activity.json", effects)
    write_json(args.output / "decision.json", candidate)
    write_json(args.output / "independent.json", audit)
    return candidate


def check_freeze(path):
    record = read_json(path)
    require(record["task"] == "A0c" and record["scorer_sha256"] == digest(__file__), "scorer does not match freeze")
    require(record["test_days"] == [98, 122] and record["keys"] == 770100, "frozen target domain")
    require("HA86" in record["arms"] and record["preselected"] in record["arms"], "frozen roster")
    return record


def freeze(args):
    audit = read_json(args.development / "independent.json")
    decision = read_json(args.development / "decision.json")
    assets = {}
    for arm in TRAINED:
        if arm not in audit["files"]:
            continue
        assets[arm] = {
            f: digest(args.runs / arm / f) for f in ("best.pt", "run.json", "val.npz")
        }
        require(assets[arm]["val.npz"] == audit["files"][arm], f"{arm} validation product differs")
    test_arms = [a for a in ARMS if a in audit["files"] and a != "RIDGE"]
    if args.ridge:
        require(digest(args.ridge) == RIDGE_SHA, "ridge identity")
        assets["RIDGE"] = {"model.npz": RIDGE_SHA}
        if "RIDGE" in audit["files"]:
            test_arms.insert(4, "RIDGE")
    excluded = [arm for arm in ARMS if arm not in test_arms]
    require(not excluded or args.missing_reason, "explicit blocked arm reason required")
    require(decision["preselected"] in test_arms, "dev winner lacks assets for confirmation")
    other = {str(i): {"name": p.name, "sha256": digest(p)} for i, p in enumerate(args.input)}
    write_json(args.output, dict(
        task="A0c", frozen_utc=utc(), scorer_sha256=digest(__file__), seed=42, test_days=[98, 122], keys=770100,
        development_sha256=digest(args.development / "decision.json"), score_val_sha256=audit["source_sha256"],
        assets=assets, other_input=other, val_predictions=audit["files"], arms=test_arms,
        preselected=decision["preselected"], fallback="HA86", excluded=excluded,
        excluded_reason=args.missing_reason, refit=False,
        policy="Raw outflow; clip at zero; A pooled MAE/RMSE/WMAPE; fixed J2; one test confirmation",
    ))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    custody = commands.add_parser("score-view")
    refs = commands.add_parser("reference")
    for step in (custody, refs):
        step.add_argument("--data", type=Path, required=True)
        step.add_argument("--split", required=True, choices=DAYS)
        step.add_argument("--output", type=Path, required=True)
        step.add_argument("--freeze", type=Path)
    refs.add_argument("--ridge", type=Path)
    heritage = commands.add_parser("import-refs")
    heritage.add_argument("--paired", type=Path, required=True)
    heritage.add_argument("--score", type=Path, required=True)
    heritage.add_argument("--output", type=Path, required=True)
    develop = commands.add_parser("develop")
    confirm = commands.add_parser("confirm")
    for step in (develop, confirm):
        step.add_argument("--score", type=Path, required=True)
        step.add_argument("--predictions", type=Path, required=True)
        step.add_argument("--output", type=Path, required=True)
    develop.add_argument("--anchors", type=Path)
    develop.add_argument("--allow-partial", action="store_true")
    confirm.add_argument("--freeze", type=Path, required=True)
    seal = commands.add_parser("freeze")
    seal.add_argument("--development", type=Path, required=True)
    seal.add_argument("--runs", type=Path, required=True)
    seal.add_argument("--output", type=Path, required=True)
    seal.add_argument("--ridge", type=Path)
    seal.add_argument("--input", type=Path, action="append", default=[])
    seal.add_argument("--missing-reason")
    args = parser.parse_args()
    if args.command in ("score-view", "reference") and args.split == "test":
        require(args.freeze, "test custody requires the model and scoring freeze")
        check_freeze(args.freeze)
    if args.command == "score-view":
        values = read_score_source(args.data, args.split)
        with args.output.open("xb") as output:
            np.savez_compressed(output, **values)
    elif args.command == "reference":
        reference_predict(args.data, args.split, args.output, args.ridge)
    elif args.command == "import-refs":
        import_refs(args.paired, args.score, args.output)
    elif args.command == "develop":
        arms = [a for a in ARMS if (args.predictions / f"{a}.npz").is_file()]
        require("HA86" in arms and (len(arms) == len(ARMS) or args.allow_partial), "missing A validation forecasts")
        print(json.dumps(summarize(args, "val", arms), ensure_ascii=False))
    elif args.command == "freeze":
        freeze(args)
    elif args.command == "confirm":
        record = check_freeze(args.freeze)
        require(args.output.is_dir() is False, "test confirmation already started")
        require({p.stem for p in args.predictions.glob("*.npz")} == set(record["arms"]),
                "test prediction roster differs from freeze")
        args.output.mkdir(mode=0o700, parents=True)
        write_json(args.output / "start.json", dict(utc=utc(), freeze_sha256=digest(args.freeze)))
        print(json.dumps(summarize(args, "test", record["arms"]), ensure_ascii=False))


if __name__ == "__main__":
    main()
