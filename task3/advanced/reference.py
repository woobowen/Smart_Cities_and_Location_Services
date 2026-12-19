"""R1 independent reconstruction, from reverse-order station projections only.

Each invocation accepts one role's in.npz in its isolated working directory.
Calendar arithmetic uses naive local readings, never a machine time zone.
"""

import json
import math
import sys
from datetime import date as Date, datetime, time, timedelta
from pathlib import Path

import numpy as np


DAY = timedelta(days=1)
HALF = timedelta(minutes=30)
FIRST = Date(2017, 5, 1)
START = Date(2017, 7, 26)
LAST = Date(2017, 8, 6)
LOW = {Date(2017, 5, n) for n in (4, 8, 9)} | {Date(2017, 6, n) for n in (16, 27, 28)}
ARMS = ("HA86", "HA80", "MED86", "WEEK7")
EPS = 1e-9


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def ticks(start, stop):
    while start < stop:
        yield start
        start += HALF


def at(day, hour):
    return datetime.combine(day, time(hour))


def stamp(ns):
    seconds, tail = divmod(int(ns), 10**9)
    require(not tail and seconds % 1800 == 0, "off clock")
    return datetime(1970, 1, 1) + timedelta(seconds=seconds)


def valid_counts(a):
    require(np.isfinite(a).all() and (a >= 0).all() and (np.floor(a) == a).all(), "count")


def dated_rows(times, work, flow, first):
    valid_counts(flow)
    for i, (clocks, kind, row) in enumerate(zip(times, work, flow, strict=True)):
        day = first + i * DAY
        require(kind in (0, 1), "calendar")
        actual = list(map(stamp, clocks))
        require(actual == list(ticks(at(day, 6), at(day, 23))), "day / slot")
        for clk, counts in zip(actual, row, strict=True):
            if clk.hour >= 12:
                yield clk, int(kind), counts


def priors(records, kind):
    """Input tuples are (civil date, work bit, integer outflow)."""
    same = [(d, n) for d, w, n in records if w == kind]
    base = [n for _, n in same] or [n for _, _, n in records]
    clean = [n for d, n in same if d not in LOW] or [n for d, _, n in records if d not in LOW]
    require(base and clean, "unsupported reference")
    order = sorted(base)
    m = len(order)
    median = (order[(m - 1) // 2] + order[m // 2]) / 2
    return math.fsum(base) / m, math.fsum(clean) / len(clean), median


def train(ids, times, work, flow):
    require(int(work.sum()) == 60 and all(work[(d - FIRST).days] == 1 for d in LOW),
            "training calendar support")
    by_time = {}
    for clk, kind, counts in dated_rows(times, work, flow, FIRST):
        by_time.setdefault(clk.time(), []).append((clk.date(), kind, counts))
    station = {sid: j for j, sid in enumerate(ids.tolist())}
    stats = np.empty((3, 2, 22, len(station)), dtype="f8")
    for slot, clock in enumerate(sorted(by_time)):
        for sid in sorted(station):
            j = station[sid]
            history = [(d, w, int(x[j])) for d, w, x in by_time[clock]]
            for flag in (0, 1):
                stats[:, flag, slot, j] = priors(history, flag)
    require(np.array_equal(stats[0, 0], stats[1, 0]), "rest priors")
    return {"stats": stats}


def requests(day):
    require(START <= day <= LAST, "validation only")
    for origin in ticks(at(day, 12), at(day, 20) + HALF):
        for goal in ticks(origin, origin + 6 * HALF):
            yield ((day - FIRST).days, (origin - at(day, 6)) // HALF,
                   1 + (goal - origin) // HALF), goal


def predict(ids, stats, date, work, past, lag, clock):
    day = Date.fromisoformat(date.item())
    prior = day - 7 * DAY
    require(START <= day <= LAST and Date.fromisoformat(past.item()) == prior, "lag date")
    seen = list(map(stamp, clock))
    require(seen == list(ticks(at(prior, 12), at(prior, 23))), "lag clock")
    valid_counts(lag[~np.isnan(lag)])
    require(work.item() in (0, 1) and np.isfinite(stats).all() and (stats >= 0).all(), "frozen")
    moments = {t.time(): i for i, t in enumerate(ticks(at(day, 12), at(day, 23)))}
    station = {sid: j for j, sid in enumerate(ids.tolist())}
    history = dict(zip(seen, lag, strict=True))
    n = len(ids)
    keys = np.empty((102, n, 4), dtype="i8")
    pred = np.empty((4, 102, n), dtype="f8")
    for i, (key, target) in enumerate(requests(day)):
        recent = history[target - 7 * DAY]
        for sid, col in station.items():
            keys[i, col] = (*key, sid)
            pred[:3, i, col] = stats[:, work.item(), moments[target.time()], col]
            pred[3, i, col] = recent[col]
    fallback = np.isnan(pred[3])
    pred[3, fallback] = pred[0, fallback]
    return dict(pred=pred.reshape(4, 17, 6, n), keys=keys.reshape(17, 6, n, 4),
                source=np.full((17, 6, n), (prior - FIRST).days, dtype="i8"),
                fallback=fallback.reshape(17, 6, n))


def quantile(data, q):
    ordered = sorted(map(float, data))
    j = (len(ordered) - 1) * q
    a, b = ordered[math.floor(j)], ordered[math.ceil(j)]
    return a + (b - a) * (j - math.floor(j))


def flags_at_target(times, flow, work, weather):
    require(np.isfinite(weather).all(), "weather")
    size = (START - FIRST).days
    _, temp, rain, wind = weather[:size].reshape(-1, 4).T
    wet, gust = quantile(rain, .95), quantile(wind, .95)
    lo, hi = quantile(temp, .05), quantile(temp, .95)
    table = {}
    for clk, flag, row in dated_rows(times, work, flow, START):
        d = (clk.date() - FIRST).days
        slot = (clk - at(clk.date(), 6)) // HALF
        _, t, r, w = map(float, weather[d, slot])
        table[clk] = row, (r > wet, w > gust, t < lo or t > hi, 1 - flag)
    return table


def align(keys, pred, expected):
    """An exact key join, independent of input row or station ordering."""
    p = np.moveaxis(pred, 1, 0)
    require(np.isfinite(p).all(), "nonfinite")
    require(keys.shape == expected.shape and keys.shape[:-1] == p.shape[1:], "key count")
    if np.array_equal(keys, expected):
        return p
    original = keys.reshape(-1, 4)
    target = expected.reshape(-1, 4)
    a = np.lexsort(original.T[::-1])
    b = np.lexsort(target.T[::-1])
    require(np.array_equal(original[a], target[b]), "key set")
    joined = np.empty(p.shape)
    joined.reshape(len(p), -1)[:, b] = p.reshape(len(p), -1)[:, a]
    return joined


def partitions(ids, flags):
    """Selections are over (calendar day, origin, horizon, station)."""
    rain, wind, temp, rest = np.moveaxis(flags.astype(bool), -1, 0)
    extreme = rain | wind | temp
    normal = ~(extreme | rest)
    yield "all", (...,)
    yield "normal", normal
    yield "extreme", extreme
    yield "rest", rest
    yield "both", extreme & rest
    yield "work", ~rest
    full = slice(None)
    for i in range(6):
        yield f"h{i+1}", (full, full, i)
    for j, sid in enumerate(ids):
        yield f"s{sid}", (..., j)
    for j in range(17):
        yield f"e{j+12}", (full, j)
    dates = [START + i * DAY for i in range((LAST - START).days + 1)]
    h6 = np.zeros_like(rest)
    h6[:, :, -1] = True
    for i, day in enumerate(dates):
        d = (day - FIRST).days
        yield f"d{d}", i
        for j in range(17):
            yield f"o{d}_{j+12}", (i, j)
        for prefix, span in (("drop", 1), ("week", 7)):
            if day + (span - 1) * DAY > LAST:
                continue
            keep = np.array([not day <= x < day + span * DAY for x in dates])
            name = f"{prefix}{d}/"
            yield name + "all", keep
            for label, mask in (("normal", normal), ("extreme", extreme), ("rest", rest), ("h6", h6)):
                yield name + label, mask & keep[:, None, None]


def total(x):
    return math.fsum(x.ravel().tolist())


def metrics(y, p):
    n = y.size
    err = np.maximum(0., p) - y
    ae, se = total(abs(err)), total(err * err)
    denom = int(y.sum(dtype=np.int64))
    return [n, ae, se, denom, int(np.count_nonzero(y == 0)), int(np.count_nonzero(p < 0)),
            total(err), ae / n if n else None, math.sqrt(se / n) if n else None,
            ae / denom if denom else None]


def decision(scores):
    base = scores["HA86"]
    guards = [("all", 8), ("normal", 7), ("extreme", 7), ("rest", 7), ("h6", 7)]
    strict = ["all"] + [f"drop{d}/all" for d in range(86, 98)]
    passed = []
    for arm in ("MED86", "WEEK7"):
        table = scores[arm]
        if any(base[g][i] is None or table[g][i] is None for g, i in guards):
            continue
        if any(base[g][i] - table[g][i] < -EPS for g, i in guards):
            continue
        if all(base[g][7] is not None and table[g][7] is not None
               and base[g][7] - table[g][7] > EPS for g in strict):
            passed.append(arm)
    ranking = ["HA86", *passed]
    best = min(scores[a]["all"][7] for a in ranking)
    winner = next(a for a in ranking if scores[a]["all"][7] - best <= EPS)
    return passed, winner


def score(ids, times, flow, work, weather, keys, pred):
    table = flags_at_target(times, flow, work, weather)
    expected = np.empty_like(keys)
    y = np.empty(keys.shape[:-1], dtype="i8")
    flags = np.empty((*keys.shape[:3], 4), dtype="i1")
    for i in range((LAST - START).days + 1):
        for index, (key, target) in enumerate(requests(START + i * DAY)):
            row = i, *divmod(index, 6)
            expected[row][:, :3] = key
            expected[row][:, 3] = ids
            y[row], flags[row] = table[target]
    aligned = align(keys, pred, expected)
    scores = {arm: {} for arm in ARMS}
    for name, selection in partitions(ids, flags):
        truth = y[selection]
        for arm, values in zip(ARMS, aligned, strict=True):
            scores[arm][name] = metrics(truth, values[selection])
    eligible, choice = decision(scores)
    report = dict(scores=scores, eligible=eligible, choice=choice)
    return dict(y=y, flags=flags), report


# Role-specific physical interfaces. No role can request arbitrary file names.
SCHEMAS = {
    "train": {"times": ("i8", (86, 34)), "work": ("i1", (86,)),
              "flow": ("f4", (86, 34, 302))},
    "predict": {"stats": ("f8", (3, 2, 22, 302)), "date": ("U10", ()),
                "work": ("i1", ()), "past": ("U10", ()), "lag": ("f4", (22, 302)),
                "clock": ("i8", (22,))},
    "score": {"times": ("i8", (12, 34)), "work": ("i1", (12,)),
              "flow": ("f4", (12, 34, 302)), "weather": ("f4", (98, 34, 4)),
              "pred": ("f8", (12, 4, 17, 6, 302)), "keys": ("i8", (12, 17, 6, 302, 4))},
}


def run(role):
    spec = {"ids": ("i8", (302,)), **SCHEMAS[role]}
    with np.load("in.npz", allow_pickle=False) as archive:
        require(sorted(archive.files) == sorted(spec), "role fields")
        data = {k: archive[k] for k in spec}
    for name, (kind, shape) in spec.items():
        require(data[name].dtype == np.dtype(kind) and data[name].shape == shape, name)
    require(len(set(data["ids"])) == 302, "station duplicates")
    if role == "score":
        result, report = score(**data)
        Path("report.json").write_text(json.dumps(report, allow_nan=False), encoding="utf-8")
    elif role == "predict":
        result = predict(**data)
    else:
        result = train(**data)
    np.savez("out.npz", **result)


def selftest():
    """Two artificial stations. Bypass the file interface, exercise every stage."""
    rejected = []

    def reject(name, fn, *args):
        try:
            fn(*args)
        except ValueError:
            rejected.append(name)
        else:
            raise AssertionError(name)

    records = [(Date(2017, 5, d), int(d <= 7), n)
               for d, n in zip((4, 5, 6, 7, 10, 11), (0, 2, 8, 10, 4, 6))]
    require(priors(records, 1) == (5., 20 / 3, 5.) and priors(records, 0) == (5., 5., 5.), "HA")
    records[3] = (Date(2017, 5, 7), 1, 30)
    require(priors(records, 1) == (10., 40 / 3, 5.), "median")
    require(priors(records[-2:], 1) == (5., 5., 5.), "all types")
    reject("unsupported", priors, records[:1], 1)
    require(metrics(np.array([0, 4, 5, 3]), np.array([-3., 0., 5., 7.]))
            == [4, 8., 32., 12, 1, 1, 0., 2., math.sqrt(8), 2 / 3], "M2")
    ids = np.array([103, 7])
    times = np.arange("2017-05-01", "2017-08-07", 30, dtype="datetime64[m]")
    times = times.astype("datetime64[ns]").astype("i8").reshape(-1, 48)[:, 12:46]
    work = (np.arange(98) < 60).astype("i1")
    work[86:94] = 1
    flow = np.arange(98 * 34 * 2, dtype="f4").reshape(98, 34, 2)
    stats = train(ids, times[:86], work[:86], flow[:86])["stats"]
    reject("clock", train, ids, times[:86] + 8 * 3600 * 10**9, work[:86], flow[:86])
    daily = []
    for d in range(86, 98):
        today = np.array(str(FIRST + d * DAY))
        past = np.array(str(FIRST + (d - 7) * DAY))
        clock = times[d - 7, 12:]
        lag = flow[d - 7, 12:].copy()
        if d == 93:
            lag[0] = [0., np.nan]
            reject("wrong day", predict, ids, stats, today, work[d], today, lag, clock)
        result = predict(ids, stats, today, work[d], past, lag, clock)
        if d == 93:
            require(result["source"][0, 0, 0] == 86 and result["pred"][3, 0, 0, 0] == 0
                    and result["fallback"][0, 0].tolist() == [False, True]
                    and result["pred"][3, 0, 0, 1] == stats[0, 1, 0, 1], "legal zero / fallback")
        daily.append(result)
    keys = np.stack([x["keys"] for x in daily])
    pred = np.stack([x["pred"] for x in daily])
    reject("duplicate", align, np.broadcast_to(keys[0], keys.shape), pred, keys)
    reject("nonfinite", align, keys, np.full_like(pred, -np.inf), keys)
    weather = np.zeros((98, 34, 4), dtype="f4")
    weather[86, 12, 2] = 1
    out, report = score(ids, times[86:], flow[86:], work[86:], weather,
                        keys[::-1, ::-1], pred[::-1, :, ::-1])
    require(out["flags"][0, 0, 0].tolist() == [1, 0, 0, 0]
            and not out["flags"][0, 0, 1].any(), "strict threshold")
    require(out["y"][-1, -1, -1, 1] == flow[-1, -1, 1], "final clock")
    table = report["scores"]["WEEK7"]
    # Two perturbed D-7 cells on d93 replace two ordinary errors of 476.
    expected_normal = (1630 - 2) * 476 + 6348 + (6349 - 2031)
    require(table["all"][0] == 2448 and table["normal"][:2] == [1630, expected_normal]
            and table["week86/all"][0] == 1020 and table["drop86/extreme"][7] is None,
            "join / groups")
    print(json.dumps({"synthetic": True, "expected_rejections": rejected,
                      "keys_per_arm": table["all"][0], "groups_per_arm": len(table)}))


if __name__ == "__main__":
    require(len(sys.argv) == 2, "one role required")
    if sys.argv[1] == "selftest":
        selftest()
    else:
        run(sys.argv[1])
