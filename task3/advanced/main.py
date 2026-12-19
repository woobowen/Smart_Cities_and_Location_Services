"""R1 production roles. Input is a single purpose-limited projection."""
import json
import math
from pathlib import Path
import sys
import numpy as np

ARMS = ('HA86','HA80','MED86','WEEK7')
EPS = 1e-9
LOW = (3,7,8,46,57,58)
SLOTS = np.add.outer(np.arange(12,29),np.arange(6))
GUARDS = (('all',8),('normal',7),('extreme',7),('rest',7),('h6',7))


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def statistics(flow, work, low):
    x = flow.astype('d')
    check(np.isfinite(x).all() and (x>=0).all() and (x==np.floor(x)).all(), 'count')
    keep = np.ones(len(work),bool)
    keep[list(low)] = False
    rows = []
    for exclude,method in [(False,np.mean),(True,np.mean),(False,np.median)]:
        ok = keep if exclude else np.ones(len(work),bool)
        check(ok.any(), 'empty training support')
        groups = []
        for kind in (0,1):
            take = ok & (work==kind)
            groups.append(method(x[take if take.any() else ok],axis=0))
        rows.append(groups)
    return np.array(rows)


def train(ids, flow, work):
    check(flow.shape==(86,22,len(ids)) and work.shape==(86,), 'training domain')
    check(np.isin(work,[0,1]).all() and work.sum()==60 and work[list(LOW)].sum()==6,'group support')
    stats = statistics(flow,work,LOW)
    check(np.array_equal(stats[0,0],stats[1,0]),'rest')
    quality = dict(support=[[26,60],[26,54],[26,60]], bins=stats[0,1].size,
                   lower=int((stats[0,1]<stats[1,1]).sum()),
                   ratio=float(stats[0,1].sum()/stats[1,1].sum()), rest_diff=0)
    return dict(stats=stats),quality


def registry(days, ids):
    check(len(ids)==len(set(ids)) and ids.dtype==np.int64, 'ID')
    check(all(86<=d<=97 for d in days),'validation domain')
    return np.stack(np.meshgrid(days,range(12,29),range(1,7),ids,indexing='ij'),-1)


def predict(ids, stats, work, d, past, lag):
    check(d.dtype==past.dtype==np.int64 and d.shape==past.shape==() and past==d-7,'D-7')
    check(work.shape==() and work.item() in (0,1),'type')
    check(stats.shape==(3,2,22,len(ids)) and stats.dtype==np.float64 and
          np.isfinite(stats).all() and lag.shape==(22,len(ids)), 'prior')
    check((np.isnan(lag) | (np.isfinite(lag) & (lag>=0) & (np.floor(lag)==lag))).all(),'history')
    keys = registry([int(d)],ids)[0]
    index = SLOTS-12
    base = stats[:,work.item()][:,index]
    missing = np.isnan(lag[index])
    week = np.where(missing,base[0],lag[index])
    return dict(keys=keys,pred=np.concatenate([base,week[None]]),
                source=np.full(week.shape,int(past)),fallback=missing)


def align(got,pred,expected):
    check(pred.dtype==np.float64 and np.isfinite(pred).all(), 'nonfinite / precision')
    check(got.dtype==np.int64 and got.shape==expected.shape and
          pred.shape==(len(expected),4,*expected.shape[1:-1]),'key count or type')
    a,b = got.reshape(-1,4),expected.reshape(-1,4)
    # expected is a Cartesian product with unique axes, including unsorted station IDs.
    p = pred.transpose(1,0,2,3,4).reshape(4,-1)
    if not np.array_equal(a,b):
        order = {tuple(k): i for i,k in enumerate(a)}
        check(len(order)==len(b),'duplicate')
        pos = [order.get(tuple(k),-1) for k in b]
        check(min(pos)>=0,'foreign key')
        p = p[:,pos]
    return p.reshape(4,*expected.shape[:-1])


def measure(y,raw):
    check(y.shape==raw.shape and np.isfinite(raw).all(),'invalid prediction')
    e = np.maximum(0.,raw.astype('d'))-y
    n = e.size
    den = int(y.sum(dtype='i8'))
    ae = math.fsum(abs(e).ravel().tolist())
    se = math.fsum((e*e).ravel().tolist())
    return [n,ae,se,den,int((y==0).sum()),int((raw<0).sum()),math.fsum(e.ravel().tolist()),
            ae/n if n else None, math.sqrt(se/n) if n else None,ae/den if den else None]


def scenarios(flags):
    check(np.isin(flags,[0,1]).all(),'mask')
    extreme = flags[...,:3].any(-1)
    rest = flags[...,3]==1
    return dict(normal=~(extreme|rest),extreme=extreme,rest=rest,both=rest&extreme,work=~rest)


def groups(keys,flags,ids):
    d,e,h = np.moveaxis(keys[...,0,:3],-1,0)
    masks = dict(all=d>=86,**scenarios(flags))
    masks.update({f'h{i}':h==i for i in range(1,7)})
    yield from masks.items()
    for i in range(86,98):
        yield f'd{i}',d==i
        for j in range(12,29):
            yield f'o{i}_{j}',(d==i)&(e==j)
    for j in range(12,29):
        yield f'e{j}',e==j
    for j,s in enumerate(ids):
        yield f's{s}', (...,j)
    for name,width in [('drop',1),('week',7)]:
        for i in range(86,99-width):
            keep = (d<i)|(d>=i+width)
            for key,col in GUARDS:
                yield f'{name}{i}/{key}',keep&masks[key]


def difference(a,b):
    return None if a is None or b is None else a-b


def qualified(main,daily,guards):
    return (len(daily)==12 and len(guards)==5 and
            all(x is not None and x>EPS for x in [main,*daily]) and
            all(x is not None and x>=-EPS for x in guards))


def choose(scores):
    permitted = [a for a in ('HA86','MED86','WEEK7') if a in scores]
    check(permitted and all(math.isfinite(scores[a]) for a in permitted),'no valid ranking')
    minimum = min(scores[a] for a in permitted)
    return next(a for a in permitted if scores[a]-minimum<=EPS)


def decision(scores):
    anchor = scores['HA86']
    eligible = []
    for arm in ARMS[2:]:
        def diff(group,index=7):
            return difference(anchor[group][index],scores[arm][group][index])
        if qualified(diff('all'),[diff(f'drop{i}/all') for i in range(86,98)],
                     [diff(k,j) for k,j in GUARDS]):
            eligible.append(arm)
    return eligible,choose({arm:scores[arm]['all'][7] for arm in ['HA86',*eligible]})


def score(ids,flow,flags,keys,pred):
    expected = registry(range(86,98),ids)
    p = align(keys,pred,expected)
    check(flow.shape==(12,34,len(ids)) and flags.shape==(12,34,4),'label domain')
    check(np.isfinite(flow).all() and (flow>=0).all() and (flow==np.floor(flow)).all(),'label')
    y = flow[:,SLOTS].astype('i8')
    masks = flags[:,SLOTS]
    parts = list(groups(expected,masks,ids))
    scores = {a:{name:measure(y[ix],v[ix]) for name,ix in parts} for a,v in zip(ARMS,p,strict=True)}
    eligible,choice = decision(scores)
    return dict(y=y,flags=masks),dict(scores=scores,eligible=eligible,choice=choice)


def run(role):
    with np.load('in.npz',allow_pickle=False) as z:
        x = dict(z)
    check(len(x['ids'])==302 and len(set(x['ids']))==302,'station domain')
    if role=='predict':
        out = predict(**x)
    else:
        out,report = {'train':train,'score':score}[role](**x)
        Path('report.json').write_text(json.dumps(report,allow_nan=False))
    np.savez('out.npz',**out)


if __name__=='__main__':
    run(sys.argv[1])
