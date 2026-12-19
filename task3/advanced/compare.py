"""Exact crosswalk, conservation checks and release-safe marginal tables."""
import csv
from datetime import date, timedelta
import hashlib
import json
import math
from pathlib import Path
import sys
import numpy as np

ARMS = ['HA86','HA80','MED86','WEEK7']
FIELDS = 'n absolute squared truth zeros negative signed MAE RMSE WMAPE'.split()
EPS = 1e-9


def need(ok,why):
    if not ok:
        raise ValueError(why)


def load(p):
    with np.load(p,allow_pickle=False) as z:
        return dict(z)


def dump(p,data):
    with p.open('x') as f:
        json.dump(data,f,allow_nan=False,indent=2,sort_keys=True)
        f.write('\n')


class ExactError(ValueError):
    """Machine-readable exact comparison failure with stable human text."""

    def __init__(self, kind, key, **fields):
        self.detail = dict(schema='R1.5 exact/v1', kind=kind, key=key, **fields)
        if kind=='schema':
            super().__init__(key+' schema')
        else:
            super().__init__(f"{key} mismatch at {tuple(fields['first'])}, count {fields['count']}")


def exact(a,b,key):
    if a.dtype!=b.dtype or a.shape!=b.shape:
        raise ExactError('schema',key,
                         expected=dict(dtype=a.dtype.str,shape=list(a.shape)),
                         actual=dict(dtype=b.dtype.str,shape=list(b.shape)))
    if not np.array_equal(a,b):
        differences = a!=b
        first = [int(v) for v in np.argwhere(differences)[0]]
        raise ExactError('mismatch',key,first=first,count=int(np.count_nonzero(differences)))
    return dict(values=a.size,mismatch=0,max_abs=0,first=None,sha256=hashlib.sha256(a.tobytes()).hexdigest())


def conservation(table):
    checks = {}
    for axis in ['d','e','h','s','o','scene','type']:
        if axis=='scene':
            rows = [table[k] for k in ('normal','extreme','rest')]+[[-x if x is not None else None for x in table['both']]]
        elif axis=='type':
            rows = [table[k] for k in ('work','rest')]
        else:
            rows = [v for k,v in table.items() if k[0]==axis and k[1].isdigit()]
        delta = []
        for i,goal in enumerate(table['all'][:7]):
            vals = [r[i] for r in rows]
            err = math.fsum(vals)-goal
            limit = math.fsum(math.ulp(x) for x in vals+[goal]) if i in (1,2,6) else 0
            need(abs(err)<=limit,axis+FIELDS[i])
            delta.append([err,limit])
        checks[axis] = dict(groups=len(rows),delta_bound=delta)
    return checks


def diagnostics(report):
    table = report['scores']
    base = table['HA86']
    result = {}
    for a,t in table.items():
        def diff(key,col=7):
            x,y = base[key][col],t[key][col]
            return None if x is None or y is None else x-y
        def delta(prefix):
            return [diff(prefix+'all'),diff(prefix+'all',8),
                    *[diff(prefix+k) for k in ('normal','extreme','rest','h6')]]
        daily = {str(date(2017,5,1)+timedelta(days=i)):diff('d'+str(i)) for i in range(86,98)}
        deleted = [delta(f'drop{i}/') for i in range(86,98)]
        blocks = [delta(f'week{i}/') for i in range(86,92)]
        full = delta('')
        parts = [t[k][0]*diff(k)/t['all'][0] for k in ('work','rest')]
        need(abs(sum(parts)-full[0])<EPS,'contribution')
        result[a] = dict(full=full,work_rest_contributions=parts,daily=daily,
                         improved=sum(v>EPS for v in daily.values()), worst=min(daily,key=daily.get),
                         best=max(daily,key=daily.get),drop=deleted,week=blocks,
                         drop_min=min(r[0] for r in deleted),week_min=min(r[0] for r in blocks),
                         week_max=max(r[0] for r in blocks),
                         week_guards_failed=[sum(x is None or x<-EPS for x in r[1:]) for r in blocks],
                         bias={k:t[k][6]/t[k][0] for k in ['all','work','rest']})
    return result


def compare(run):
    evidence = {}
    a,b = [dict(**load(run/(k+'.npz')),**load(run/(k+'_target.npz'))) for k in ('main','reference')]
    for k in ('keys','stats','pred','y','source','flags','fallback'):
        reverse = b[k] if k=='flags' else b[k][...,::-1,:] if k=='keys' else b[k][...,::-1]
        evidence[k] = exact(a[k],reverse,k)
    x,y = [json.loads((run/(k+'.json')).read_text()) for k in ('main','reference')]
    need(set(x['scores'])==set(y['scores'])==set(ARMS),'arms')
    need(x['eligible']==y['eligible'] and x['choice']==y['choice'],'J2')
    total = 0
    recompose = {}
    for arm in ARMS:
        t = x['scores'][arm]
        u = y['scores'][arm]
        need(t.keys()==u.keys() and len(t)==637, 'group identity')
        for k,v in t.items():
            need(v==u[k] and len(v)==len(FIELDS),arm+' '+k)
            need(all(v[i]==x['scores']['HA86'][k][i] for i in (0,3,4)),k+' denominators')
            total += len(v)
        recompose[arm] = conservation(t)
    sizes = {k:x['scores']['HA86'][k][0] for k in ['all','normal','extreme','rest','both','h6']}
    need(list(sizes.values())==[369648,413*302,436*302,408*302,33*302,61608],'support')
    pred = a['pred']
    rest = a['flags'][...,3].astype(bool)
    evidence['rest'] = exact(pred[:,0][rest],pred[:,1][rest],'rest HA')
    need(a['keys'].shape==(12,17,6,302,4) and not a['fallback'].any(),'domain')
    evidence.update(scores_checked=total, table_mismatches=0,max_abs_table=0,
                    eligible=x['eligible'],choice=x['choice'],sizes=sizes,
                    fallback_count=int(a['fallback'].sum()),forecast_count=pred.size,
                    source_days=a['source'][:,0,0,0].tolist(), history_zeros=int((pred[:,3]==0).sum()))
    dump(run/'comparison.json',evidence)
    dump(run/'conservation.json',recompose)
    d = diagnostics(x)
    need(d==diagnostics(y),'diagnostics')
    dump(run/'effects.json',d)
    # Keep real station-level input and raw error walkthroughs under custody.
    cases = []
    with (run/'registry.csv').open('x') as f:
        w = csv.writer(f,lineterminator='\n')
        w.writerow(['date','d','e','origin','h','start','end','past'])
        def clock(t):
            return f'{6+t//2:02}:{30*(t%2):02}'
        for day in range(86,98):
            for e in range(12,29):
                for h in range(1,7):
                    w.writerow([date(2017,5,1)+timedelta(days=day),day,e,clock(e),h,
                                clock(e+h-1),clock(e+h),date(2017,5,1)+timedelta(days=day-7)])
    tr = load(run/'views/main_train.npz')
    for i in (0,-1):
        day,e,h,s = a['keys'][i,i,i,i].tolist()
        kind = load(run/f'views/main_{day}.npz')['work'].item()
        cases.append(dict(key=[day,e,h,s],same_type=tr['flow'][tr['work']==kind,i,i].tolist(),
                          pred=pred[i,:,i,i,i].tolist(),truth=int(a['y'][i,i,i,i]),past=day-7))
    dump(run/'walk.json',cases)
    with (run/'scores.csv').open('x',newline='') as f:
        w = csv.writer(f,lineterminator='\n')
        w.writerow(['M2_version','arm','group',*FIELDS])
        for arm in ARMS:
            for k,v in x['scores'][arm].items():
                w.writerow(['R1.1',arm,k,*['NA' if z is None else z for z in v]])


if __name__=='__main__':
    compare(Path(sys.argv[1]))
