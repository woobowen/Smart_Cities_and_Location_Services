"""Next-day bidirectional forecasting on the teacher's Shanghai 30-minute archive."""
import argparse
from datetime import date, datetime, timedelta, timezone
from hashlib import file_digest, sha256
from io import BytesIO
import json
from pathlib import Path
import sys
from time import perf_counter
from zipfile import ZipFile

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'schedule'))
from b4 import EPS
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'advanced'))
from seal import graph, rows
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from task3.cpu.basic import divide, keep_columns, observed_reduce

D1 = date(2017, 5, 16)
DEV = tuple(range(12, 19))
CONFIRM = tuple(range(19, 26))
DIRECTIONS = ('in', 'out')
SLOTS = np.arange(34)
PEAKS = {'am': slice(2, 6), 'pm': slice(22, 26)}
SHAPE = (302, 34, 2)
NA = np.full(SHAPE, np.nan)
NAIVE = ('mean', 'yesterday', 'week', 'median')
TEACHER_SHA = '549b238f6fdf60e1f80dcf70913a2ba9d2d6b24ea3e0c1c763ded21c9c75b0ba'
GRAPH_SHA = '3d2c1102f032d3371d50f078d67b468c369c4c578ece27f323fe80baa3976992'


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(path):
    with path.open('rb') as inp:
        return file_digest(inp, 'sha256').hexdigest()


def dump(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + '\n', encoding='utf-8')


def utc():
    return datetime.now(timezone.utc).isoformat()


def day_date(day):
    return D1 + timedelta(days=int(day) - 1)


def stamp(day, slot):
    return f'{day_date(day)} {6 + slot // 2:02d}:{30 * (slot % 2):02d}:00'


def teacher(archive, days, check_design=False):
    """Custody function. Callers receive only explicitly projected days."""
    require(digest(archive) == TEACHER_SHA, 'teacher archive identity')
    with ZipFile(archive, metadata_encoding='utf8') as z:
        def get(asset):
            name, = (n for n in z.namelist() if n.endswith('/data/' + asset))
            return z.read(name)
        with np.load(BytesIO(get('metroflow_30min.npz')), allow_pickle=False) as cache:
            ids = cache['station_ids']
            index = np.asarray(days) + (D1 - date(2017, 5, 1)).days - 1
            flow = cache['flows'][index].transpose(0, 2, 1, 3).copy()
            clocks = cache['timestamps_ns'][index]
            wanted = np.asarray([[stamp(day, j) for j in SLOTS] for day in days], 'datetime64[ns]')
            require(np.array_equal(clocks, wanted.astype('i8')), 'clock alignment')
            require(flow.shape == (len(days), *SHAPE) and np.isfinite(flow).all() and
                    (flow >= 0).all() and np.equal(flow, np.floor(flow)).all(), 'B archived counts')
            require(ids.shape == (302,) and len(set(ids)) == 302, 'station identity')
            if not check_design:
                return ids, flow
            features = rows(get('stationInfo.csv'))
            weights, info = graph(features, ids)
            notes = cache['adjacency']
            require(info['union'] == 349 and info['duplicates'] == info['loops'] == 0
                    and np.allclose(weights, notes, rtol=0, atol=2e-7)
                    and np.array_equal(weights > 0, notes > 0), 'teacher graph vs labelled edges')
            require(sha256((weights > 0).tobytes()).hexdigest() == GRAPH_SHA, 'graph baseline identity')
            reverse = np.arange(len(ids))[::-1]
            other, _ = graph(features[::-1], ids[reverse])
            require(np.array_equal(weights, other[np.ix_(reverse, reverse)]), 'graph reindexing')
            bare = (weights > 0) & ~np.eye(len(ids), dtype=bool)
            require(bare.any(axis=1).all(), 'isolated stations')
            work_map = {r['date']: int(r['isWorday']) for r in rows(get('workday_calendar.csv'))}
            work = np.array([work_map[day_date(day).strftime('%Y%m%d')] for day in range(1, 30)], bool)
            require(np.array_equal(work, cache['workday'][15:44]) and not work[14], 'calendar/D15 holiday')
    return ids, flow, bare, work, info


def prepare(archive, root):
    days = tuple(range(1, 19))
    ids, counts, adjacency, work, info = teacher(archive, days, check_design=True)
    require(not (root / 'dev_input.npz').exists(), 'development view already exists')
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    np.savez(root / 'design.npz', ids=ids, adjacency=adjacency, work=work)
    np.savez_compressed(root / 'dev_input.npz', ids=ids, days=days, flow=counts)
    dump(root / 'custody.json', dict(route='B_SH30', teacher=TEACHER_SHA,
        station_order=sha256(ids.tobytes()).hexdigest(), graph_sha256=GRAPH_SHA, graph=info,
        design_sha256=digest(root / 'design.npz'), dev_input_sha256=digest(root / 'dev_input.npz'),
        days=[str(day_date(d)) for d in days], slots=34, stations=302, dev_direction=list(DIRECTIONS),
        clock='Asia/Shanghai [06:00,23:00) 30min', d15_holiday=True,
        nonempty_days=int((counts.sum((1, 2, 3)) > 0).sum()),
        analysis_axis='day, station, slot, direction'))


def get_design(root):
    with np.load(root / 'design.npz', allow_pickle=False) as x:
        return x['ids'], x['adjacency'], x['work']


def get_view(path, ids, expected):
    with np.load(path, allow_pickle=False) as data:
        days, values = data['days'], data['flow']
        require(np.array_equal(data['ids'], ids) and np.array_equal(days, expected)
                and values.shape == (len(expected), *SHAPE), 'flow projection keys')
        return dict(zip(days.tolist(), values))


def hours(values):
    return values.reshape(*values.shape[:-2], 17, 2, 2).sum(-2).repeat(2, axis=-2)


def shift(values, step):
    i = SLOTS + step
    return np.where(((i >= 0) & (i < 34))[:, None], values[..., i.clip(0, 33), :], np.nan)


class Origin:
    def __init__(self, complete, day, work, *, unmasked=False):
        hidden = {day-3, day-2} if day in (15,22) and not unmasked else set()
        expected = set(range(1, day)) - ({26, 27} if day == 29 else set())
        require(expected <= set(complete), 'missing authorized historical day')
        self.days = np.array(sorted(expected - hidden))
        self.day = day
        self.work = work
        self.x = np.stack([complete[d] for d in self.days])
        self.same = work[self.days - 1] == work[day - 1]
        self.week = (self.days - day) % 7 == 0

    def lag(self, n):
        match = self.days == self.day - n
        return self.x[match][0] if match.any() else NA

    def subset(self, data, mask, function=np.nanmean):
        return observed_reduce(function, data[mask]) if mask.any() else NA

    def naive(self, name):
        if name in ('yesterday', 'week'):
            candidate = self.lag(1 if name == 'yesterday' else 7)
            support = np.isfinite(candidate)
        else:
            candidate = self.subset(self.x, self.same, np.nanmedian if name=='median' else np.nanmean)
            support = np.isfinite(self.x[self.same]).sum(0)
        pool = (candidate, self.subset(self.x, self.same), observed_reduce(np.nanmean, self.x),
                observed_reduce(np.nanmean, self.x, axis=(0, 1)),
                observed_reduce(np.nanmean, self.x, axis=(0, 1, 2)))
        out = NA.copy()
        level = np.full(SHAPE, -1)
        for i, value in enumerate(pool):
            take = ~np.isfinite(out) & np.isfinite(value)
            out = np.where(take, value, out)
            level = np.where(take, i, level)
        require(np.isfinite(out).all(), 'no lawful fallback')
        return out, level, support

    def features(self, groups, adjacency):
        cols = {}
        def add(name, values):
            values = np.asarray(values)
            if values.ndim == 3:
                for j, label in enumerate(DIRECTIONS):
                    add(name + '.' + label, values[..., j])
            else:
                cols[name] = np.broadcast_to(values, SHAPE[:2])
        def marked(name, values):
            add(name, values)
            add(name + '.missing', ~np.isfinite(values))
        prev = self.lag(1)
        add('F0.station', np.arange(SHAPE[0])[:, None])
        weekday = day_date(self.day).weekday()
        angle = 2 * np.pi * SLOTS / 34
        for key, val in dict(weekday=weekday, sin=np.sin(angle), cos=np.cos(angle), slot=SLOTS).items():
            add('F0.' + key, val)
        marked('F0.lag1', prev)
        if 'F1' in groups:
            for name, block, steps in [('slot', self.x, (-2, -1, 0, 1, 2)),
                                       ('hour', hours(self.x), (-2, 0, 2))]:
                for step in steps:
                    hist = shift(block, step)
                    tag = f'F1.{name}.{step}'
                    if step or name == 'hour':
                        marked(tag + '.lag1', hist[-1])
                    for window in (3,7):
                        mask = self.days >= self.day - window
                        for key, func in [('mean',np.nanmean),('std',np.nanstd),('max',np.nanmax)]:
                            add(f'{tag}.{window}.{key}', self.subset(hist, mask, func))
                        add(f'{tag}.{window}.n', np.isfinite(hist[mask]).sum(0))
        if 'F2' in groups:
            for tag, a, b in [('daily', prev, self.lag(2)), ('back',prev,shift(prev,-1)),
                              ('forward',shift(prev,1),prev), ('central',shift(prev,1),shift(prev,-1))]:
                marked('F2.'+tag+'.diff', a-b)
                add('F2.'+tag+'.ratio', divide(a,b))
                add('F2.'+tag+'.zero', b==0)
            keep = self.days >= self.day-7
            valid = self.x[keep]
            t = np.where(np.isfinite(valid), self.days[keep,None,None,None], np.nan)
            t = t - observed_reduce(np.nanmean,t)
            v = valid - observed_reduce(np.nanmean,valid)
            n = np.isfinite(valid).sum(0)
            add('F2.slope', np.where(n >= 3, divide(np.nansum(t*v,0),np.nansum(t*t,0)), np.nan))
            add('F2.support', n)
        if 'F3' in groups:
            for tag, x, lag in [('slot', self.x, self.lag(7)), ('hour', hours(self.x),hours(self.lag(7)))]:
                marked(f'F3.{tag}.lag7', lag)
                for group, mask in [('weekday',self.week), ('same',self.week & self.same)]:
                    add(f'F3.{tag}.{group}.mean', self.subset(x, mask))
                    add(f'F3.{tag}.{group}.std', self.subset(x, mask, np.nanstd))
                    add(f'F3.{tag}.{group}.n', np.isfinite(x[mask]).sum(0))
        if 'F4' in groups:
            add('F4.total_degree', adjacency.sum(1)[:,None])
            for tag, x in [('slot',prev), ('hour',hours(prev))]:
                n = (adjacency.astype('f4') @ np.isfinite(x).reshape(302,-1)).reshape(SHAPE)
                total = (adjacency.astype('f4') @ np.nan_to_num(x).reshape(302,-1)).reshape(SHAPE)
                avg = divide(total,n)
                for key, val in dict(n=n,sum=np.where(n>0,total,np.nan),mean=avg,delta=x-avg).items():
                    add(f'F4.{tag}.{key}', val)
        if 'F5' in groups:
            calendar = self.work
            today = calendar[self.day-1]
            prior = calendar[self.days-1]
            add('F5.work', today)
            add('F5.holiday_weekday', not today and weekday < 5)
            add('F5.makeup_weekend', today and weekday >= 5)
            add('F5.change', today != calendar[self.day-2])
            daily = self.x.sum(2)
            for peak, sl in PEAKS.items():
                counts = self.x[:,:,sl,:].sum(2)
                share = divide(np.nansum(counts[prior],0), np.nansum(daily[prior],0))
                add(f'F5.{peak}.share', share[:,None,:])
                net = observed_reduce(np.nanmean,(counts[...,0] - counts[...,1])[prior])[:,None] if prior.any() else np.full((302,1),np.nan)
                add(f'F5.{peak}.net', net)
            denominator = self.subset(daily[:,:,None,:], prior)
            weekend = np.array([day_date(d).weekday() >= 5 for d in self.days])
            add('F5.weekend_ratio', divide(self.subset(daily[:,:,None,:], weekend), denominator))
        return tuple(cols), np.stack(list(cols.values()),axis=-1).reshape(302*34,-1).astype('f4')


def error_stats(pred, truth):
    pred = np.asarray(pred, 'f8')
    require(pred.shape == truth.shape and np.isfinite(pred).all(), 'all prediction keys required')
    err = np.maximum(pred,0) - truth
    n = err.shape[0] * err.shape[1]
    return dict(n=n, sae=np.abs(err).sum((0,1),dtype='f8'), sse=np.square(err).sum((0,1),dtype='f8'),
                truth=truth.sum((0,1),dtype='f8'), bias=err.sum((0,1),dtype='f8'),
                negative=(pred<0).sum((0,1)), zeros=(truth==0).sum((0,1)))


def score(pred, truth):
    daily = [error_stats(p,t) for p,t in zip(pred,truth,strict=True)]
    mae = np.mean([x['sae']/x['n'] for x in daily],0)
    rmse = np.sqrt(np.mean([x['sse']/x['n'] for x in daily],0))
    wmape = divide(sum(r['sae'] for r in daily), sum(r['truth'] for r in daily))
    peaks = {peak: float(np.mean(np.abs(np.maximum(pred[:,:,sl,:].astype('f8'),0)-truth[:,:,sl,:])))
             for peak, sl in PEAKS.items()}
    return dict(main=float(mae.mean()), mae=mae.tolist(), rmse=rmse.tolist(),
                wmape=[float(x) if np.isfinite(x) else None for x in wmape], peaks=peaks,
                daily=[float((row['sae']/row['n']).mean()) for row in daily])


def gate(parent, child):
    diff = np.array(parent['daily']) - np.array(child['daily'])
    guards = np.array(parent['mae']+parent['rmse']+list(parent['peaks'].values())) - np.array(
        child['mae']+child['rmse']+list(child['peaks'].values()))
    # Peak order matters when values are replayed from JSON; emit explicit order.
    delta = parent['main']-child['main']
    loo = (sum(diff)-diff)/(len(diff)-1)
    return dict(delta=delta, delete_day_min=float(min(loo)), guards=guards.tolist(),
                pass_all=bool(delta>EPS and (loo>EPS).all() and (guards>=-EPS).all()))


def save_pred(root, name, ids, dates, pred):
    np.savez_compressed(root / (name+'.npz'), ids=ids, days=dates, slots=SLOTS, axes=DIRECTIONS, pred=pred)


def load_pred(root, name, ids, dates):
    with np.load(root / (name+'.npz'), allow_pickle=False) as y:
        arr = y['pred']
        require(np.array_equal(y['ids'], ids) and np.array_equal(y['days'], dates) and
                np.array_equal(y['slots'], SLOTS) and np.array_equal(y['axes'], DIRECTIONS)
                and arr.shape == (len(dates),*SHAPE), 'prediction key identity')
        return arr


def _data(xgb, x, names, threads, y=None):
    kinds = ['c' if s=='F0.station' else 'q' for s in names]
    return xgb.DMatrix(x,label=y,feature_names=list(names),feature_types=kinds,nthread=threads)


def _features(origins, groups, adjacency):
    records = [origin.features(groups, adjacency) for origin in origins]
    names = records[0][0]
    require(all(n==names for n,_ in records), 'feature names')
    return names, np.concatenate([a for _,a in records])


def tree_fit(root, arm, groups, depth, origins, y, ids, adjacency, threads):
    import xgboost as xgb

    metrics_path = root / (arm+'.json')
    if metrics_path.exists():
        result = json.loads(metrics_path.read_text())
        for name, expected in result['weights'].items():
            require(digest(root/name)==expected, 'existing XGBoost weight')
        require(digest(root/(arm+'.npz'))==result['prediction_sha256'], 'existing XGBoost prediction')
        return result
    names, x = _features(origins, groups, adjacency)
    stride = 302 * 34
    inner_end, refit_end = 8 * stride, 10*stride
    active, _ = keep_columns(x[:inner_end], names)
    final_active, support = keep_columns(x[:refit_end], names)
    n_inner = np.asarray(names)[active].tolist()
    n_final = np.asarray(names)[final_active].tolist()
    y = y.reshape(-1,2)
    setup = dict(tree_method='hist', device='cpu', nthread=threads, seed=42, max_depth=depth, eta=.07,
                 objective='reg:squarederror', eval_metric='mae')
    direction_results, pred, weights = [], [], {}
    for i, direction in enumerate(DIRECTIONS):
        begin = perf_counter()
        training = _data(xgb,x[:inner_end,active],n_inner,threads,y[:inner_end,i])
        tuning = _data(xgb,x[inner_end:refit_end,active],n_inner,threads,y[inner_end:refit_end,i])
        if (root / (arm + '.started')).exists() and i==0:
            raise RuntimeError(f'incomplete {arm} receipt; inspect prior failure before restarting')
        if i==0:
            (root / (arm + '.started')).write_text(utc())
        progress = {}
        def clipped_metric(output, check):
            err = np.abs(np.maximum(output,0).astype('f8')-check.get_label())
            return 'clipped_mae', float(err.mean())
        inner = xgb.train(setup,training,num_boost_round=600,evals=[(tuning,'D10_D11')],
                          custom_metric=clipped_metric,early_stopping_rounds=30,
                          evals_result=progress,verbose_eval=False)
        rounds = inner.best_iteration + 1
        refit = _data(xgb,x[:refit_end,final_active],n_final,threads,y[:refit_end,i])
        final = xgb.train(setup,refit,num_boost_round=rounds)
        output = _data(xgb,x[refit_end:,final_active],n_final,threads)
        pred.append(final.predict(output))
        name = arm+'.'+direction+'.ubj'
        final.save_model(root/name)
        weights[name] = digest(root/name)
        direction_results.append(dict(direction=direction, best_round=rounds,
             inner_attempted_rounds=inner.num_boosted_rounds(), inner_mae=inner.best_score,
             seconds=perf_counter()-begin))
        print(utc(),arm,direction,'round',rounds,'seconds',round(direction_results[-1]['seconds'],3),flush=True)
    pred = np.stack(pred,-1).reshape(len(DEV),*SHAPE)
    save_pred(root,arm,ids,DEV,pred)
    result = dict(arm=arm,groups=groups,parameters=setup, directions=direction_results, fit_calls=4,
                  columns=n_final, support=support, inner_columns=len(n_inner), weights=weights,
                  prediction_sha256=digest(root/(arm+'.npz')), xgboost=xgb.__version__,
                  score=score(pred,y[refit_end:].reshape(len(DEV),*SHAPE)))
    dump(metrics_path,result)
    return result


def fit(root, threads):
    ids, adjacency, work = get_design(root)
    history = get_view(root/'dev_input.npz',ids,range(1,19))
    dev_truth = np.stack([history[i] for i in DEV])
    origins = {d: Origin(history,d,work) for d in range(2,19)}
    summary, support = {}, {}
    for arm in NAIVE:
        forecasts = [origins[d].naive(arm) for d in DEV]
        pred = np.stack([p for p,_,_ in forecasts])
        save_pred(root,arm,ids,DEV,pred)
        summary[arm] = score(pred,dev_truth)
        support[arm] = [dict(day=str(day_date(d)), levels=np.bincount(level.ravel(),minlength=5).tolist(),
                             support_min=int(n.min()),support_max=int(n.max()))
                        for d,(_,level,n) in zip(DEV,forecasts,strict=True)]
    dump(root/'naive_development.json',dict(scores=summary,support=support))
    print(utc(),'naive development done',flush=True)
    y = np.stack([history[d] for d in origins])
    def run(name, groups, depth):
        return tree_fit(root, name, groups, depth, list(origins.values()), y, ids, adjacency, threads)
    default_arms = [run('F0', ['F0'], 4)]
    default_arms += [run('F0_F'+str(i), ['F0','F'+str(i)], 4) for i in range(1,6)]
    improved = [i for i,arm in enumerate(default_arms[1:], 1)
                if arm['score']['main'] < default_arms[0]['score']['main']]
    # Combine only improving groups. At least two groups are needed to make a distinct combination.
    if len(improved)<2:
        improved = sorted(range(1,6), key=lambda i:default_arms[i]['score']['main'])[:2]
    groups = ['F0', *['F'+str(i) for i in sorted(improved)]]
    default_arms += [run('F_COMBO', groups, 4)]
    def rank(r):
        return (r['score']['main'],len(r['columns']),r['parameters']['max_depth'],
                sum(k['best_round'] for k in r['directions']))
    first_winner = min(default_arms,key=rank)
    entries = default_arms + [run(first_winner['arm']+'_D6',first_winner['groups'],6)]
    chosen = min(entries,key=rank)['arm']
    dump(root/'tree_development.json',dict(models=entries, chosen=chosen,
         single_groups_improved=improved, tuning_depths=[4,6], refit_supervision=[2,11]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase',choices=('prepare','fit'))
    parser.add_argument('root', type=Path)
    parser.add_argument('--archive',type=Path)
    parser.add_argument('--threads',type=int,default=2)
    args = parser.parse_args()
    if args.phase=='prepare':
        require(args.archive is not None,'--archive required')
        prepare(args.archive,args.root)
    else:
        fit(args.root,args.threads)


if __name__ == '__main__':
    main()
