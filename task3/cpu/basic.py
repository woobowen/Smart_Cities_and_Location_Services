"""January 2019 development only. All arrays are station × slot × (in, out).

The caller supplies a custody-approved prefix, never the undivided history.
A missing observation is NaN. A documented record zero is numeric zero.
"""
from datetime import datetime
from functools import cached_property
from hashlib import sha256
from pathlib import Path
import sys
import warnings

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'schedule'))
import b4

IDS = tuple(range(81))
SLOTS = np.arange(144)
SHAPE = (81, 144, 2)
PEAKS = (slice(42,54), slice(102,114))
NA = np.full(SHAPE, np.nan)
STAGES = {'inner': (range(2,10), range(10,12)), 'development': (range(2,12), range(12,19))}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def check_axis(matrix):
    require(matrix.shape == SHAPE and matrix.dtype.kind in 'fiu', 'axis')
    valid = matrix[~np.isnan(matrix)]
    require(np.isfinite(valid).all() and (valid >= 0).all() and (valid == np.floor(valid)).all(),
            'invalid labels')


def aggregate(rows, day, daily_total, complete, interrupted, *, seen, source):
    """Stream only the three projected fields. Coverage is supplied by custody."""
    require(type(day) is int and 1 <= day <= 18 and type(source) is str and len(source)==64
            and set(source)<=set('0123456789abcdef') and source not in seen,
            'date or source')
    require(complete.shape == interrupted.shape == SHAPE
            and complete.dtype == interrupted.dtype == bool, 'coverage proof')
    flow = np.zeros(SHAPE, np.int64)
    count = 0
    for row in rows:
        require(set(row) == {'time','stationID','status'}, 'fields')
        when = datetime.strptime(row['time'], '%Y-%m-%d %H:%M:%S')
        station, status = row['stationID'], row['status']
        require(when.strftime('%Y-%m-%d %H:%M:%S') == row['time']
                and (when.year,when.month,when.day) == (2019,1,day)
                and str(station) in STATION_CODES and str(status) in ('0','1'), 'record')
        flow[int(station),when.hour*6+when.minute//10,1-int(status)] += 1
        count += 1
    require(flow.sum() == count and flow.sum((0,1)).tolist() == list(daily_total), 'day ledger')
    observed = (flow > 0) | (complete & (flow.sum(1,keepdims=True) > 0))
    seen.add(source)
    return np.where(observed & ~interrupted, flow, np.nan)


STATION_CODES = {str(i) for i in IDS}


def road(matrix, rows, columns):
    """Both labels and values must be verified against the same raw input."""
    require(matrix.shape == (81,81) and np.isin(matrix, (0,1)).all()
            and len(rows)==len(columns)==81 and set(rows)==set(columns)==set(IDS)
            and all(type(i) is int for i in (*rows,*columns)), 'road axis')
    a = matrix[np.ix_(np.argsort(rows),np.argsort(columns))].astype(bool)
    require(np.array_equal(a,a.T), 'asymmetric road')
    np.fill_diagonal(a,False)
    return a


def weekday(d):
    return d % 7  # 1 January 2019 was a Tuesday


def workday(d):
    return d != 1 and weekday(d) < 5


def divide(num, den):
    with np.errstate(invalid='ignore',divide='ignore'):
        return np.where(den != 0, num/den, np.nan)


def observed_reduce(fn, x, axis=0):
    with warnings.catch_warnings():
        warnings.filterwarnings('ignore', message='All-NaN slice encountered')
        warnings.filterwarnings('ignore', message='Mean of empty slice')
        warnings.filterwarnings('ignore', message='Degrees of freedom <= 0 for slice')
        return fn(x, axis=axis)


def summarize(data):
    n = np.isfinite(data).sum(0)
    std = observed_reduce(np.nanstd,data)
    return dict(mean=observed_reduce(np.nanmean,data), maximum=observed_reduce(np.nanmax,data),
                minimum=observed_reduce(np.nanmin,data), std=np.where(n>=2,std,np.nan), n=n)


def hours(x):
    summed = x.reshape(*x.shape[:-2],24,6,2).sum(-2)
    return summed.repeat(6,axis=-2)


def shift(x, offset):
    indexes = SLOTS+offset
    return np.where(((indexes>=0)&(indexes<144))[:,None],x[...,indexes.clip(0,143),:],np.nan)


def cross_median(x):
    """Called for unsupported station-slots only; the target has no contribution."""
    pooled = observed_reduce(np.nanmedian,x,axis=(0,1))
    out = np.broadcast_to(pooled,SHAPE).copy()
    return out


class Prefix:
    def __init__(self, history, day, *, cutoff, masked=False, synthetic_22=False, training=False):
        require(type(day) is int and type(cutoff) is int, 'date')
        # On 11 January the inner validation origin uses labels through day 9,
        # but the development refit rebuilds that training row through day 10.
        if training:
            require(2<=day<=11 and cutoff==day-1 and not masked, 'training cutoff')
        else:
            limit = (18 if day == 22 and synthetic_22 else 11 if 12<=day<=18
                     else 9 if day in (10,11) else day-1 if 2<=day<=9 else None)
            require(cutoff==limit and (not masked or day in (15,22)), 'cutoff')
        hidden = {day-3,day-2} if masked else set()
        require(set(history)==set(range(1,day))-hidden and all(type(d) is int for d in history),
                'non-prefix history or missing date')
        for row in history.values():
            check_axis(row)
        self.day, self.cutoff = day, cutoff
        self.days = np.array(sorted(history))
        self.x = np.stack([history[d] for d in self.days]).astype(float)
        self.train = (self.days>=2)&(self.days<=cutoff)
        self.same = np.array([workday(d)==workday(day) for d in self.days])
        self.week = self.days%7==weekday(day)
        self.cold = ~np.isfinite(self.x[self.train]).any(axis=(0,2))

    def lag(self, n):
        matches = self.days == self.day-n
        return self.x[matches][0] if matches.any() else NA

    def fallback(self, x):
        means = []
        for selected in (self.same, np.ones_like(self.same)):
            rows = x[selected]
            means.append(observed_reduce(np.nanmean,rows) if len(rows) else NA)
        cross = []
        for selected in (self.train & self.same,self.train):
            rows = x[selected]
            if not len(rows):
                cross.append(NA)
                continue
            # A cross-station fallback is consumed only when the same station
            # has no valid history (or no label at any training slot).
            cross.append(cross_median(rows))
        return (*means,*cross)

    @cached_property
    def fallback_values(self):
        return self.fallback(self.x)

    def baseline(self, name):
        require(name in ('yesterday','week','mean','median','weekday','weekday_type'), 'B1 arm')
        values = self.fallback_values
        if name in ('yesterday','week'):
            ref = self.lag(1 if name=='yesterday' else 7)
            n = np.isfinite(ref).astype(int)
        else:
            subset = {'weekday':self.week, 'weekday_type':self.week & self.same}.get(name,self.same)
            rows = self.x[subset]
            ref = observed_reduce(np.nanmedian if name=='median' else np.nanmean,rows) if len(rows) else NA
            n = np.isfinite(rows).sum(0)
        # 0 direct, 1 same type, 2 all types, 3/4 cross-station.
        cold = self.cold[:,None,:]
        pred = np.full(SHAPE,np.nan)
        level = np.full(SHAPE,-1)
        for i,arr in enumerate((ref,*values)):
            valid = np.isfinite(arr) & np.isnan(pred) & (~cold if i<3 else True)
            pred[valid], level[valid] = arr[valid], i
        require((level>=0).all(), 'no B fallback')
        return pred, level, n

    def apply_cold(self, pred):
        require(pred.shape == SHAPE and np.isfinite(pred).all(), 'missing prediction')
        a,b = self.fallback_values[2:]
        out = np.where(self.cold[:,None,:], np.where(np.isfinite(a),a,b), pred)
        require(np.isfinite(out).all(), 'cold support')
        return np.maximum(0,out)

    def features(self, groups, adjacency=None):
        require(groups[0]=='F0' and set(groups)<=set(['F0',*['F'+str(i) for i in range(1,6)]])
                and len(set(groups))==len(groups), 'features')
        require(('F4' in groups)==(adjacency is not None), 'graph permission')
        fields = {}
        def add(name, values):
            arr = np.asarray(values)
            if arr.ndim == 3:
                for j,kind in enumerate(('in','out')):
                    add(name+'.'+kind, arr[...,j])
            else:
                require(name not in fields, 'feature alias')
                fields[name] = np.broadcast_to(arr,(81,144))
        def marked(name,values):
            add(name, values)
            add(name+'.na', np.isnan(values))
        d = self.day
        y = self.lag(1)
        for i in IDS:
            add(f'F0.station.{i}', (np.arange(81)==i)[:,None])
        for j in range(7):
            add(f'F0.weekday.{j}',weekday(d)==j)
        add('F0.weekend',weekday(d)>=5)
        add('F0.slot',SLOTS)
        add('F0.sin',np.sin(2*np.pi*SLOTS/144))
        add('F0.cos',np.cos(2*np.pi*SLOTS/144))
        marked('F0.yesterday',y)
        if 'F1' in groups:
            for kind,data,stride in [('slot',self.x,1),('hour',hours(self.x),6)]:
                for off in range(-2,3):
                    arr = shift(data,stride*off)
                    name = f'F1.{kind}.{off}'
                    if off!=0 or stride==6:
                        marked(name,arr[-1])
                    for w in (3,7):
                        for metric,v in summarize(arr[self.days>=d-w]).items():
                            add(f'{name}.{w}.{metric}',v)
            for name,chosen in [('prior',self.days<d),('prior_type',self.same)]:
                last, age = NA, NA
                for n,x in zip(self.days[chosen],self.x[chosen]):
                    last = np.where(np.isfinite(x), x, last)
                    age = np.where(np.isfinite(x), d-n, age)
                add('F1.'+name,last)
                add('F1.'+name+'.age',age)
        if 'F2' in groups:
            for t in (-1,0,1):
                for code,a,b in [('days',shift(y,t),shift(self.lag(2),t)),
                                 ('back',shift(y,t),shift(y,t-1)),
                                 ('center',shift(y,t+1),shift(y,t-1))]:
                    name = f'F2.{code}.{t}'
                    add(name+'.diff',a-b)
                    add(name+'.ratio',divide(a,b))
                    add(name+'.zero',b==0)
                    add(name+'.missing',~np.isfinite(a-b))
            keep = self.days>=d-7
            valid = self.x[keep]
            xx = np.where(np.isfinite(valid),self.days[keep,None,None,None],np.nan)
            n = np.isfinite(valid).sum(0)
            xm,ym = observed_reduce(np.nanmean,xx), observed_reduce(np.nanmean,valid)
            beta = divide(np.nansum((xx-xm)*(valid-ym),0),np.nansum((xx-xm)**2,0))
            err = NA
            for tx,ty in zip(xx,valid):
                err = np.where(np.isfinite(ty),ty-ym-beta*(tx-xm),err)
            add('F2.slope',np.where(n>=3,beta,np.nan))
            add('F2.residual',np.where(n>=3,err,np.nan))
            add('F2.support',n)
        if 'F3' in groups:
            for name,data,lag in [('slot',self.x,self.lag(7)), ('hour',hours(self.x),hours(self.lag(7)))]:
                marked('F3.'+name+'.d7', lag)
                choices = self.fallback(data)
                for cls,chosen in [('weekday',self.week),('weekday_type',self.week & self.same)]:
                    ident = f'F3.{name}.{cls}'
                    stats = summarize(data[chosen] if chosen.any() else NA[None])
                    level = np.where(np.isfinite(stats['mean']),0,-1)
                    for i,v in enumerate(choices,1):
                        take = (level==-1) & np.isfinite(v)
                        stats['mean'] = np.where(take,v,stats['mean'])
                        level[take] = i
                    add(ident+'.level',level)
                    for key,v in stats.items():
                        add(ident+'.'+key,v)
        if 'F4' in groups:
            a = road(adjacency,IDS,IDS)
            deg = a.sum(1)[:,None]
            add('F4.degree',deg)
            add('F4.terminal',deg==1)
            add('F4.hub',deg>=3)
            for tag,arr in [('slot',y),('hour',hours(y))]:
                n = (a.astype(int) @ np.isfinite(arr).reshape(81,-1)).reshape(SHAPE)
                total = (a @ np.nan_to_num(arr).reshape(81,-1)).reshape(SHAPE)
                avg = divide(total,n)
                peak = np.stack([observed_reduce(np.nanmax,arr[mask]) if mask.any()
                                 else NA[0] for mask in a])
                for key,v in dict(n=n, ratio=divide(n,deg[:,:,None]), total=np.where(n>0,total,np.nan),
                                  mean=avg, maximum=peak, residual=arr-avg).items():
                    add(f'F4.{tag}.{key}',v)
        if 'F5' in groups:
            add('F5.new_year',d==1)
            add('F5.shift',False)  # S06: no make-up workday in this January.
            add('F5.work',workday(d))
            add('F5.change',workday(d)!=workday(d-1))
            work = np.array([workday(n) for n in self.days])
            total = self.x.sum(2)
            both = np.isfinite(total).all(-1)
            work_all = np.where(np.isfinite(total[work]),total[work],np.nan)
            for tag,sl in zip(('am','pm'),PEAKS):
                peak = self.x[work,:,sl,:].sum(2)
                share = divide(np.nansum(np.where(np.isfinite(work_all),peak,np.nan),0),np.nansum(work_all,0))
                net = np.where(both[work],peak[...,0]-peak[...,1],np.nan)
                add('F5.'+tag+'.share',share[:,None,:])
                add('F5.'+tag+'.net',observed_reduce(np.nanmean,net)[:,None])
            days = np.where(both,total.sum(-1),np.nan)
            ratio = divide(observed_reduce(np.nanmean,days[self.days%7>=5]),
                           observed_reduce(np.nanmean,days[work]))
            add('F5.weekend_ratio',ratio[:,None])
        return tuple(fields), np.stack(list(fields.values()),axis=-1).reshape(81*144,-1).astype('f4')


def features_for_dispatch(prefix, receipt, road_view=None):
    """The worker consumes the scheduler's signed feature list, never a second set."""
    spec = receipt['features']
    require(receipt['result']=='dispatch_once' and spec['uses_road'] is ('F4' in spec['groups']),
            'dispatch binding')
    return prefix.features(spec['groups'],road_view)


def keep_columns(train, names):
    require(train.ndim==2 and train.shape[1]==len(names) and not np.isinf(train).any(), 'feature axes')
    count = np.isfinite(train).sum(0)
    lo = observed_reduce(np.nanmin,train)
    hi = observed_reduce(np.nanmax,train)
    take = (count>0)&(lo!=hi)
    return take,dict(zip(names,count.tolist()))


def tree_parameters(change='default'):
    require(change in ('default',*b4.TUNES), 'single parameter only')
    return dict(tree_method='hist',device='cpu',n_jobs=1,random_state=42,
                subsample=1.,colsample_bytree=1.,reg_lambda=1.,min_child_weight=1.,gamma=0.,
                max_depth=6 if change=='depth6' else 4,
                objective='reg:absoluteerror' if change=='L1' else 'reg:squarederror',
                learning_rate=0.03 if change=='eta03' else 0.07,
                n_estimators=600,eval_metric='mae')


def inner_round(per_round, validation, direction):
    """Consume CPU estimator outputs in order. The caller applies cold overrides."""
    require(direction in ('in','out') and set(validation)=={10,11}, 'inner split')
    c = ('in','out').index(direction)
    best, chosen = np.inf, None
    for index, prediction in enumerate(per_round,1):
        require(set(prediction)=={10,11} and index<=600, 'round')
        values = []
        for d in (10,11):
            check_axis(validation[d])
            y = validation[d][:,:,c]
            p = prediction[d]
            require(y.shape==p.shape and np.isfinite(p).all() and np.isfinite(y).any(),'inner support')
            values.append(np.nanmean(np.abs(np.maximum(p.astype(float),0)-y)))
        value = sum(values)/2
        if best-value > b4.EPS:
            best,chosen = value,index
        if index-chosen==30 or index==600:
            break
    require(chosen is not None,'no rounds')
    return chosen, float(best)


def graph_input(origin, adjacency, mean, std, *, identity=False):
    """One day of student graph examples; scale comes from legal fit prefixes."""
    a = road(adjacency,IDS,IDS)
    require(mean.shape==std.shape==(2,) and np.isfinite(mean).all()
            and np.isfinite(std).all() and (std>=0).all(), 'graph scale')
    x = np.stack([origin.lag(n) for n in range(7,0,-1)],axis=2).transpose(1,0,2,3)
    valid = np.isfinite(x)
    z = np.where(valid,(np.log1p(x)-mean)/np.where(std>0,std,1),0.)
    features = np.concatenate((z,valid),axis=-1).reshape(144,81,28)
    time = np.column_stack((np.sin(2*np.pi*SLOTS/144),np.cos(2*np.pi*SLOTS/144),
                            np.full(144,workday(origin.day))))
    features = np.concatenate((features,
                    np.broadcast_to(np.eye(7)[weekday(origin.day)],(144,81,7)),
                    np.broadcast_to(time[:,None,:],(144,81,3)),
                    np.broadcast_to(np.eye(81),(144,81,81))),axis=-1)
    supported = valid.any(axis=(-1,-2))
    matrix = (a & supported[:,None,:] & supported[:,:,None] & (not identity)).astype(float)
    matrix += np.eye(81)
    scale = matrix.sum(2)**(-.5)
    return features,matrix*scale[:,None,:]*scale[:,:,None]


def evaluate(truth, predictions, *, station_ids=IDS, directions=('in','out')):
    require(tuple(station_ids)==IDS and tuple(directions)==('in','out'), 'prediction axis')
    require(set(truth)==set(predictions)==set(range(12,19)), 'development keys')
    y = np.stack([truth[d] for d in sorted(truth)])
    p = np.stack([predictions[d] for d in sorted(truth)])
    for item in y:
        check_axis(item)
    require(p.shape==y.shape and np.isfinite(p).all(), 'prediction keys')
    error = np.maximum(p.astype('f8'),0)-y
    def by_day(arr):
        return observed_reduce(np.nanmean,arr,axis=(1,2))
    def summary(arr):
        a, b = by_day(np.abs(arr)),by_day(arr**2)
        mae = a.mean(0)
        rmse = np.sqrt(b.mean(0))
        return dict(daily=a.mean(1), count=np.isfinite(arr).sum((1,2)), direction=a, mse=b,
                    mae=mae, rmse=rmse, main=mae.mean())
    primary = summary(error)
    peaks = [summary(error[:,:,s]) for s in PEAKS]
    guards = [*primary['mae'],*primary['rmse'],*(v['main'] for v in peaks)]
    def floats(x):
        return [float(n) if np.isfinite(n) else None for n in x]
    score = dict(daily=floats(primary['daily']), guards=floats(guards))
    b4.validate({'arm':score}, ['arm'])
    return dict(score=score, primary=primary, peaks=peaks, exclude54=summary(np.delete(error,54,axis=1)),
                pooled=observed_reduce(np.nanmean,np.abs(error),axis=(0,1,2)),
                rest=summary(error[[0,1]]), work=summary(error[2:]),
                other=summary(error[:,:,np.r_[0:42,54:102,114:144]]),
                mask=sha256(np.isfinite(y).tobytes()).hexdigest())


def compare_gap(complete, masked, labels):
    """A single fitted model is used in both scenarios. The copy control is separate."""
    require(complete.day==masked.day and complete.day in (15,22) and complete.cutoff==masked.cutoff
            and set(complete.days)-set(masked.days)=={complete.day-3,complete.day-2}, 'gap protocol')
    for d,x in zip(masked.days,masked.x):
        require(np.array_equal(x,complete.x[d-1],equal_nan=True), 'unrelated change')
    check_axis(labels)
    a, al, _ = complete.baseline('yesterday')
    b, bl, _ = masked.baseline('yesterday')
    cold = np.broadcast_to(complete.cold[:,None,:],SHAPE)
    fallback = ~cold & ((al>0)|(bl>0))
    direct = ~cold & ~fallback & np.isfinite(labels)
    require(np.array_equal(a[direct],b[direct]), 'copy changed')
    return dict(cold=int(cold.sum()),fallback=int(fallback.sum()),n=int(direct.sum()),
                missing_truth=int((~cold & ~fallback & ~np.isfinite(labels)).sum()),
                delta=0 if direct.any() else None)


def development(history, method):
    """One B1 arm per invocation. Only call with admitted days 1..17."""
    require(set(history)==set(range(1,18)), 'B1 development only')
    out, support = {}, {}
    for day in STAGES['development'][1]:
        masked = day==15
        prefix = Prefix({d:history[d] for d in range(1,day) if not masked or d not in (12,13)},
                        day,cutoff=11,masked=masked)
        pred, why, n = prefix.baseline(method)
        out[day] = pred
        support[day] = dict(level=why,n=n,supervised=~prefix.cold)
    return out,support
