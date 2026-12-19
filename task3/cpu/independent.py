"""CPU audit of frozen predictions and first-order conditions. No fitting entry."""
from datetime import date, datetime, timedelta
import json
import math
from pathlib import Path

import numpy as np


ARMS = ('HA86', 'HA80', 'MED86', 'WEEK7', 'RIDGE')
CANDIDATES = ('HA86', 'MED86', 'WEEK7', 'RIDGE')
DAYS = range(86, 98)
ORIGINS = range(12, 29)
EPS = 1e-9


def check(ok, message):
    if not ok:
        raise ValueError(message)


def load(path, names, optional=()):
    with np.load(path, allow_pickle=False) as source:
        keys = set(source.files)
        check(len(keys) == len(source.files) and set(names) <= keys <= set(names) | set(optional),
              'unexpected role fields')
        return {k: source[k] for k in keys if k != 'stats'}


def read_json(path):
    def unique(pairs):
        obj = dict(pairs)
        check(len(obj) == len(pairs), 'duplicate JSON field')
        return obj
    return json.loads(Path(path).read_bytes(), object_pairs_hook=unique)


def stations(ids):
    check(ids.dtype.kind == 'i' and ids.ndim == 1 and len(ids) > 0
          and len(set(ids.tolist())) == len(ids), 'station IDs')
    return len(ids)


def counts(data, shape):
    check(data.shape == shape and data.dtype.kind in 'iuf' and np.isfinite(data).all()
          and np.all(data >= 0) and np.array_equal(np.trunc(data), data), 'counts')
    return data.astype(np.float64)


def model(path, ids):
    x = load(path, ('ids', 'mu', 'sd', 'coef', 'b', 'ha'))
    check(x['ids'].dtype.kind == 'i' and np.array_equal(x['ids'], ids), 'station order')
    for key, shape in [('mu', (2,)), ('sd', (2,)), ('coef', (60, 6)), ('b', (6,)),
                       ('ha', (2, 34, len(ids)))]:
        check(x[key].dtype == np.float64 and x[key].shape == shape and np.isfinite(x[key]).all(),
              'model field ' + key)
    check(np.all(x['sd'] > 0), 'scale')
    return x


def design(history, d, e, work, prior, mu, sd):
    """Reconstruct by feature column. Each prior is indexed by target slot and station."""
    weekday = (date(2017, 5, 1) + timedelta(days=d)).weekday()
    design = np.empty((len(prior[0]), 60))
    for lag in range(1, 13):
        for direction in (0, 1):
            design[:, 2 * (lag - 1) + direction] = (
                history[12 - lag, :, direction] - mu[direction]) / sd[direction]
    for h in range(6):
        theta = math.tau * (e + h) / 34
        phi = math.tau * weekday / 7
        start = 24 + 5 * h
        design[:, start:start + 5] = work, math.sin(theta), math.cos(theta), math.sin(phi), math.cos(phi)
        design[:, 54 + h] = prior[e + h]
    return design


def train_check():
    x = load('/train', ('days', 'flow', 'ids', 'work', 'axes'))
    ids = x['ids']
    n = stations(ids)
    w = x['work']
    check(x['axes'].tolist() == ['in', 'out'] and x['days'].dtype.kind == 'i'
          and x['days'].tolist() == list(range(86)), 'training axis')
    check(w.shape == (86,) and w.dtype.kind in 'iub' and set(w.tolist()) == {0, 1}
          and int(w.sum()) == 60 and w[[3, 7, 8, 46, 57, 58]].all(), 'training calendar')
    f = counts(x['flow'], (86, 34, n, 2))
    m = model('/model', ids)
    # Population variance over original station slots, not repeated lag rows.
    mu = []
    sd = []
    for channel in (0, 1):
        values = f[..., channel].ravel()
        avg = math.fsum(values) / len(values)
        scale = math.sqrt(math.fsum((values - avg) ** 2) / len(values))
        mu.append(float(np.float32(avg)))
        sd.append(float(np.float32(max(scale, 1e-6))))
    check(np.array_equal(m['mu'], mu) and np.array_equal(m['sd'], sd), 'per-channel scale')
    outflow = f[..., 1]
    for flag in (0, 1):
        wanted = (np.mean(outflow[w == flag], axis=0) - mu[1]) / sd[1]
        check(np.max(abs(wanted - m['ha'][flag])) <= EPS, 'validation prior')
    residual_gradient = np.zeros((61, 6))
    rows = 0
    for d, flag in enumerate(w):
        other_days = [i for i in range(86) if i != d and w[i] == flag]
        check(len(other_days) == (59 if flag else 25), 'leave-one support')
        prior = (np.mean(outflow[other_days], axis=0) - mu[1]) / sd[1]
        for e in ORIGINS:
            features = design(f[d, e-12:e], d, e, flag, prior, mu, sd)
            predicted = features @ m['coef'] + m['b'] + prior[e:e+6].T
            error = predicted - (outflow[d, e:e+6].T - mu[1]) / sd[1]
            residual_gradient[:60] += features.T @ error
            residual_gradient[60] += np.sum(error, axis=0)
            rows += n
    residual_gradient /= rows
    residual_gradient[:60] += 0.001 * m['coef']
    slope = float(np.max(abs(residual_gradient[:60])))
    intercept = float(np.max(abs(residual_gradient[60])))
    check(rows == 1462*n and max(slope, intercept) <= EPS, 'ridge first-order residual')
    return dict(rows=rows, stations=n, gradient=slope, intercept_gradient=intercept,
                leave_one=[25, 59], prior=[26, 60], solves=0)


def check_keys(keys, d, e, ids):
    # Match every tuple by its named coordinates, including station order.
    check(keys.shape == (6, len(ids), 4) and keys.dtype.kind == 'i'
          and (keys[:, :, 0] == d).all() and (keys[:, :, 1] == e).all()
          and (keys[:, :, 2] == np.arange(1, 7)[:, None]).all()
          and (keys[:, :, 3] == ids).all(), 'invalid, duplicate or missing four-key tuple')


def prediction(path, d, e, ids):
    z = load(path, ('keys', 'raw', 'pred'))
    check_keys(z['keys'], d, e, ids)
    raw, clipped = z['raw'], z['pred']
    check(raw.dtype == np.float64 and clipped.dtype == np.float64
          and raw.shape == (6, len(ids)) and np.isfinite(raw).all()
          and np.array_equal(np.where(raw < 0, 0., raw), clipped), 'invalid clipping')
    return raw


def prediction_check():
    x = load('/view', ('flow', 'ids', 'work', 'd', 'e', 'axes', 'slots'))
    ids = x['ids']
    n = stations(ids)
    m = model('/model', ids)
    check(all(x[k].shape == () and x[k].dtype.kind in 'iu' for k in ('d', 'e', 'work')), 'clock fields')
    d, e, work = (int(x[k]) for k in ('d', 'e', 'work'))
    check(d in DAYS and e in ORIGINS and work in (0, 1) and x['axes'].tolist() == ['in', 'out']
          and x['slots'].dtype.kind == 'i' and x['slots'].tolist() == list(range(e - 12, e)), 'cutoff')
    hist = counts(x['flow'], (12, n, 2))
    raw = prediction('/pred', d, e, ids)
    features = design(hist, d, e, work, m['ha'][work], m['mu'], m['sd'])
    # Deliberately different reduction order from the production matrix multiply.
    normalized = m['b'] + np.einsum('sc,ch->sh', features, m['coef'], optimize=False)
    wanted = m['mu'][1] + m['sd'][1] * (normalized.T + m['ha'][work, e:e+6])
    maximum = float(np.max(abs(raw - wanted)))
    check(maximum <= EPS, 'prediction residual')
    return dict(d=d, e=e, keys=raw.size, max_error=maximum, negative=int((raw < 0).sum()))


def flag_cutoffs(weather):
    def linear(column, q):
        seq = sorted(map(float, weather[:86, :, column].ravel()))
        j, fraction = divmod((len(seq) - 1) * q, 1.)
        return seq[int(j)] * (1 - fraction) + seq[int(j) + 1] * fraction
    return linear(2, .95), linear(3, .95), linear(1, .05), linear(1, .95)


def observations(truth, ref, directory):
    ids = truth['ids']
    n = stations(ids)
    times, work, weather = truth['times'], truth['work'], truth['weather']
    check(times.shape == (12, 34) and times.dtype.kind == 'i' and weather.shape == (98, 34, 4)
          and np.isfinite(weather).all() and work.shape == (98,) and work.dtype.kind in 'iub'
          and set(work.tolist()) == {0, 1}, 'scorer fields')
    y = counts(truth['flow'], (12, 34, n))
    wet, gust, low, high = flag_cutoffs(weather)
    shape = (12, 17, 6, n)
    check(ref['keys'].shape == (*shape, 4) and ref['pred'].shape == (12, 4, 17, 6, n)
          and ref['fallback'].shape == shape and not ref['fallback'].any()
          and np.isfinite(ref['pred']).all() and (ref['pred'] >= 0).all(), 'reference grid')
    check({p.name for p in directory.iterdir()} == {f'{d}-{e}.npz' for d in DAYS for e in ORIGINS},
          'origin files')
    rows, goals, forecasts = [], [], []
    first = datetime(2017, 7, 26, 6)
    for i, d in enumerate(DAYS):
        for slot in range(34):
            moment = first + timedelta(days=i, minutes=30*slot)
            seconds = int((moment - datetime(1970, 1, 1)).total_seconds())
            check(times[i, slot] == seconds * 10**9, 'clock mismatch')
        if 'source' in ref:
            check(ref['source'].shape == shape and (ref['source'][i] == d-7).all(), 'weekly source')
        for j, e in enumerate(ORIGINS):
            check_keys(ref['keys'][i, j], d, e, ids[::-1])
            values = prediction(directory / f'{d}-{e}.npz', d, e, ids)
            for h, new in enumerate(values, 1):
                target = e - 1 + h
                _, temp, rain, wind = weather[d, target].tolist()
                extreme = rain > wet or wind > gust or temp < low or temp > high
                rows.append((d, e, h, target, extreme, int(work[d]) == 0))
                goals.append(y[i, target])
                forecasts.append([*ref['pred'][i, :, j, h-1, ::-1], new])
    return np.array(rows).T, np.stack(goals), np.stack(forecasts, axis=1)


def partitions(index, ids, blocks):
    d, e, h, target, extreme, rest = index
    groups = dict(all=np.ones(len(d), bool), normal=(extreme + rest == 0),
                  extreme=extreme == 1, rest=rest == 1, both=extreme + rest == 2)
    support = {name:int(v.sum()) for name, v in groups.items()}
    if len(ids) == 302:
        check(support == dict(all=1224, normal=413, extreme=436, rest=408, both=33),
              'validation support')
    groups['work'] = rest == 0
    for values, prefix in ((d, 'd'), (e, 'e'), (h, 'h'), (target, 't')):
        for value in set(values):
            groups[prefix + str(value)] = values == value
    for day in DAYS:
        for origin in ORIGINS:
            groups[f'o{day}_{origin}'] = (d == day) & (e == origin)
    deleted = {f'drop{i}': [i] for i in DAYS}
    for i in range(6):
        deleted[f'week{86+i}'] = list(DAYS[i:i+7])
    previous = 84
    for i, block in enumerate(blocks):
        check(type(block) is list and block and all(type(day) is int and day in DAYS for day in block)
              and block == list(range(block[0], block[-1] + 1)) and block[0] > previous + 1,
              'invalid activity block')
        previous = block[-1]
        deleted[f'event{i}'] = block
    for name, days in deleted.items():
        keep = (d < days[0]) | (d > days[-1])
        for group in ('all', 'normal', 'extreme', 'rest', 'both', 'h6'):
            groups[name + '/' + group] = keep & groups[group]
    groups.update({f's{sid}': (slice(None), j) for j, sid in enumerate(ids)})
    return groups, support


def summarize(truth, raw):
    err = np.clip(raw, 0, None) - truth
    n = len(err.ravel())
    amount = sum(map(int, truth.flat))
    absolute = math.fsum(abs(err).flat)
    squared = math.fsum((err**2).flat)
    return dict(n=n, truth=amount, absolute=absolute, squared=squared,
                zeros=n-int(np.count_nonzero(truth)), negative=int(np.count_nonzero(raw < 0)),
                bias=math.fsum(err.flat)/n if n else None, MAE=absolute/n if n else None,
                RMSE=math.sqrt(squared/n) if n else None, WMAPE=absolute/amount if amount else None)


def select(rows):
    def best(pool):
        minimum = min(rows[a]['all']['MAE'] for a in pool)
        return next(a for a in pool if rows[a]['all']['MAE'] - minimum <= EPS)
    ref = rows['HA86']
    comparisons = {}
    eligible = ['HA86']
    for arm in CANDIDATES[1:]:
        def difference(group, field='MAE'):
            x, y = ref[group][field], rows[arm][group][field]
            return x - y if x is not None and y is not None else None
        main = difference('all')
        leave = [difference(f'drop{i}/all') for i in DAYS]
        guard = {k:difference(k) for k in ('normal', 'extreme', 'rest', 'h6')}
        guard['RMSE'] = difference('all', 'RMSE')
        passed = all(val is not None and val > EPS for val in [main, *leave])
        passed &= all(val is not None and val >= -EPS for val in guard.values())
        if passed:
            eligible.append(arm)
        comparisons[arm] = dict(main=main, drop_day=leave, guard=guard, eligible=passed)
    return dict(raw=best(CANDIDATES), provisional=best(eligible), comparisons=comparisons)


def compare(actual, expected, field):
    if type(expected) is dict:
        check(type(actual) is dict and actual.keys() == expected.keys(), field + ' fields')
        for k in expected:
            compare(actual[k], expected[k], field + '/' + k)
    elif type(expected) is list:
        check(type(actual) is list and len(actual) == len(expected), field + ' length')
        for i, val in enumerate(expected):
            compare(actual[i], val, field)
    elif type(expected) is float:
        check(type(actual) in (int, float) and abs(actual - expected) <= EPS, field + ' disagreement')
    else:
        check(type(actual) is type(expected) and actual == expected, field + ' mismatch')


def score_check():
    truth = load('/independent', ('ids', 'flow', 'weather', 'times', 'work'))
    ref = load('/reference', ('keys', 'pred', 'fallback'), ('source', 'stats'))
    index, y, estimates = observations(truth, ref, Path('/predictions'))
    blocks = read_json('/blocks') if Path('/blocks').exists() else []
    groups, support = partitions(index, truth['ids'], blocks)
    table = {arm:{name:summarize(y[pick], values[pick]) for name,pick in groups.items()}
             for arm,values in zip(ARMS, estimates, strict=True)}
    compare(read_json('/metrics'), table, 'metrics')
    decision = select(table)
    compare(read_json('/decision'), decision, 'decision')
    return dict(arms=len(ARMS), groups=len(groups), keys=y.size, support=support,
                decision=decision, blocks=len(blocks), all_statistics_checked=True)
