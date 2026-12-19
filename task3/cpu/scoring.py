"""Locked validation products only. No model fitting or access to original inputs."""
import csv,json,math
from pathlib import Path
import numpy as np
from ridge import require
from views import write

ARMS=['HA86','HA80','MED86','WEEK7','RIDGE']
EPS=1e-9
def domain(ids):
    return np.stack(np.meshgrid(range(86,98),range(12,29),range(1,7),ids,indexing='ij'),-1)

def checkkeys(actual,expected):
    require(actual.dtype.kind=='i' and np.array_equal(actual,expected),'missing, duplicate or misaligned key')

def baseline(out):
    with np.load('/main') as x,np.load('/reference') as z:
        ids=x['keys'][0,0,0,:,3]
        require(len(np.unique(ids))==len(ids),'station identity')
        keys=domain(ids)
        checkkeys(x['keys'],keys)
        checkkeys(z['keys'][...,::-1,:],keys)
        p=x['pred']
        require(p.shape==(12,4,17,6,len(ids)) and np.array_equal(p,z['pred'][...,::-1]) and
                np.isfinite(p).all() and (p>=0).all(),'R1 two-route mismatch')
        require(not x['fallback'].any() and not z['fallback'].any(),'weekly fallback')
        np.savez_compressed(out/'base.npz',keys=keys,pred=p.transpose(1,0,2,3,4))
    return dict(arms=ARMS[:4],keys=keys.size//4,reverse_station_match=True,weekly_fallback=0)

def inputs(ids):
    keys=domain(ids)
    with np.load('/base') as x:
        checkkeys(x['keys'],keys)
        p=list(x['pred'])
    rid=[]
    for d in range(86,98):
        day=[]
        for e in range(12,29):
            with np.load(f'/predictions/{d}-{e}.npz') as x:
                checkkeys(x['keys'],keys[d-86,e-12])
                require(np.array_equal(np.maximum(x['raw'],0.),x['pred']) and
                        np.isfinite(x['raw']).all(),'invalid clipping')
                day.append(x['raw'])
        rid.append(day)
    return keys,np.stack(p+[np.stack(rid)])

def metrics(y,p):
    e=np.maximum(p,0.)-y
    n=e.size
    u=math.fsum(abs(e).ravel())
    q=math.fsum((e*e).ravel())
    t=int(y.sum(dtype='i8'))
    return dict(n=n,absolute=u,squared=q,truth=t,MAE=u/n if n else None,
        RMSE=math.sqrt(q/n) if n else None,WMAPE=u/t if t else None,
        bias=math.fsum(e.ravel())/n if n else None,zeros=int((y==0).sum()),negative=int((p<0).sum()))

def decisions(table):
    def delta(a,k='all',metric='MAE'):
        x,y=table['HA86'][k][metric],table[a][k][metric]
        return None if x is None or y is None else x-y
    def best(eligible):
        value=min(table[a]['all']['MAE'] for a in eligible)
        return next(a for a in eligible if table[a]['all']['MAE']<=value+EPS)
    comparisons={}
    for a in ['MED86','WEEK7','RIDGE']:
        g={k:delta(a,k) for k in ('normal','extreme','rest','h6')}
        g['RMSE']=delta(a,'all','RMSE')
        leave=[delta(a,f'drop{i}/all') for i in range(86,98)]
        comparisons[a]=dict(main=delta(a),guard=g,drop_day=leave,
                    eligible=all(t is not None and t>EPS for t in [delta(a),*leave]) and
                    all(t is not None and t>=-EPS for t in g.values()))
    return dict(raw=best(['HA86',*comparisons]),
                provisional=best(['HA86']+[a for a in comparisons if comparisons[a]['eligible']]),
                comparisons=comparisons)

def score(out,real):
    with np.load('/truth') as z:
        ids=z['ids']
        keys,raw=inputs(ids)
        slots=np.add.outer(np.arange(12,29),np.arange(6))
        y=z['flow'][:,slots].astype(float)
        flags=z['flags'][:,slots]
    d,e,h=np.moveaxis(keys[...,0,:3],-1,0)
    extreme=flags[...,:3].any(-1)
    rest=flags[...,3].astype(bool)
    groups=dict(all=d>=86,normal=~(extreme|rest),extreme=extreme,rest=rest,both=rest&extreme)
    if real:
        require([int(v.sum()) for v in groups.values()]==[1224,413,436,408,33],'support')
    groups.update({f'd{i}':d==i for i in range(86,98)})
    groups.update({f'h{i}':h==i for i in range(1,7)})
    core=list(groups)
    groups.update(work=~rest)
    groups.update({f'e{i}':e==i for i in range(12,29)})
    groups.update({f't{i}':e+h-1==i for i in range(12,34)})
    groups.update({f'o{i}_{j}':(d==i)&(e==j) for i in range(86,98) for j in range(12,29)})
    groups.update({f's{sid}':(...,i) for i,sid in enumerate(ids)})
    drops={f'drop{i}':[i] for i in range(86,98)}
    drops.update({f'week{i}':list(range(i,i+7)) for i in range(86,92)})
    if Path('/blocks').exists():
        drops.update({f'event{j}':b for j,b in enumerate(json.loads(Path('/blocks').read_bytes()))})
    for k,removed in drops.items():
        keep=~np.isin(d,removed)
        for name in ('all','normal','extreme','rest','both','h6'):
            groups[k+'/'+name]=keep&groups[name]
    table={a:{k:metrics(y[mask],p[mask]) for k,mask in groups.items()} for a,p in zip(ARMS,raw)}
    if real:
        with open('/frozen',encoding='utf-8-sig') as f:
            checked=0
            for row in csv.DictReader(f):
                if row['group'] not in groups:continue
                item=table[row['arm']][row['group']]
                for k in ('MAE','RMSE','WMAPE','n','truth'):
                    if item[k] is None:continue
                    require(abs(item[k]-float(row[k]))<=EPS,'R1 score drift')
                checked+=1
    with (out/'a1.csv').open('x') as f:
        wr=csv.DictWriter(f,fieldnames=['arm','group',*table['HA86']['all']])
        wr.writeheader()
        for a in ARMS:
            for k in core:wr.writerow(dict(arm=a,group=k,**table[a][k]))
    write(out/'decision.json',decisions(table))
    write(out/'metrics.json',table)
    np.savez_compressed(out/'paired.npz',y=y,p=raw,ids=ids)
    return dict(keys=y.size,arms=5,groups=len(groups),drops=drops,
            historical_checked=checked if real else None)

def diagnostics(out):
    table=json.loads(Path('/metrics').read_bytes())
    with np.load('/paired') as z:
        ids=z['ids']
        ae=np.abs(np.maximum(z['p'],0)-z['y'])
    def pair(parent,child):
        diff=ae[ARMS.index(parent)]-ae[ARMS.index(child)]
        stations=diff.mean((0,1,2))
        origins=diff.mean((2,3))
        time=diff.mean((0,2,3))
        sd=diff.mean((1,2))
        i,j=np.unravel_index(sd.argmin(),sd.shape)
        search={k:metrics for k,metrics in [('station',stations),('origin',origins),('start',time)]}
        total=math.fsum(diff.ravel())
        section=math.fsum(diff[:,8:16].ravel())
        return dict(parent=parent,child=child,MAE_gain=total/diff.size,
            worse={k:int((v<-EPS).sum()) for k,v in search.items()},
            quantiles={k:np.quantile(v,[0,.1,.5,.9,1]).tolist() for k,v in search.items()},
            worst_station_day=[int(i)+86,int(ids[j]),float(sd[i,j])],
            best_station_day_gain=float(sd.max()),net_absolute=total,selected_absolute=section,
            share_16_20=section/total if abs(total)>EPS else None,keys_16_20=diff[:,8:16].size,
            rmse_rest_gain=table[parent]['rest']['RMSE']-table[child]['rest']['RMSE'])
    pairs=[pair(a,b) for a,b in [('HA86','WEEK7'),('HA80','WEEK7'),('HA86','RIDGE'),
                                  ('WEEK7','RIDGE'),('HA86','HA80'),('HA86','MED86')]]
    safe={a:{k:v for k,v in rows.items() if not k.startswith(('s','o'))} for a,rows in table.items()}
    write(out/'groups.json',safe)
    return dict(pairs=pairs,distinct_targets=12*22*len(ids),keys=12*17*6*len(ids),
                multiplicities=np.convolve(np.ones(17,int),np.ones(6,int)).tolist())
