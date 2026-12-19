"""CPU synthetic B0–B5 fixtures. No estimators, data files, or network."""
import json
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np
import basic as b


def reject(fn, part):
    try:
        fn()
    except ValueError as e:
        assert part in str(e),e
        return
    raise AssertionError(part)


def run():
    source = '5'*64
    proven = np.ones(b.SHAPE,bool)
    interrupted = np.zeros(b.SHAPE,bool)
    interrupted[0,5,0] = True
    seen = set()
    def record(time, status):
        return dict(time='2019-01-01 '+time, stationID=0, status=status)
    rows = [record('00:00:00',1),record('00:09:59',1),record('00:10:00',0),
            record('23:59:59',1),record('23:59:59',1)]
    ingest = lambda rows:b.aggregate(rows,1,(4,1),proven,interrupted,seen=seen,source=source)
    reject(lambda:ingest([dict(rows[0],status=4)]),'record')
    reject(lambda:ingest([dict(rows[0],time='2019-01-02 00:00:00')]),'record')
    reject(lambda:ingest([dict(rows[0],private='excluded')]),'fields')
    day = ingest(rows)
    reject(lambda:ingest(rows),'source')
    assert day[0,0,0]==2 and day[0,1,1]==1 and day[0,-1,0]==2
    assert np.isnan(day[54]).all() and np.isnan(day[0,5,0]) and day[0,3,1]==0

    data = {d:np.full(b.SHAPE,[d,d+1.],float) for d in range(1,23)}
    for d in range(2,12):
        data[d][54,:,0]=np.nan
    data[14][54,:,0]=99
    data[14][0,0,0]=0
    data[14][2,3,0]=np.nan
    data[14][0,3,0]=7
    train = {d:data[d] for d in range(1,15)}
    full = b.Prefix(train,15,cutoff=11)
    gap = b.Prefix({d:v for d,v in train.items() if d not in (12,13)},15,cutoff=11,masked=True)
    reject(lambda:b.Prefix(train,15,cutoff=11,masked=True),'prefix')
    reject(lambda:b.Prefix({**train,15:data[15]},15,cutoff=11),'prefix')
    reject(lambda:b.Prefix(train,15,cutoff=14),'cutoff')
    controls = b.compare_gap(full,gap,data[15])
    assert controls['n']==81*144*2-145 and controls['cold']==144 and controls['fallback']==1
    forecast,source,_ = gap.baseline('yesterday')
    assert forecast[0,0,0]==source[0,0,0]==0
    assert forecast[54,0,0]==7.5 and forecast[54,0,1]==15
    assert gap.baseline('week')[0][0,0,0]==8
    assert gap.baseline('weekday')[0][0,0,0]==4.5 and gap.baseline('weekday_type')[0][0,0,0]==8
    late = b.Prefix({d:data[d] for d in range(1,22) if d not in (19,20)},22,cutoff=18,
                    masked=True,synthetic_22=True)
    assert late.lag(7)[0,50,0]==15 and late.lag(1)[0,50,0]==21 and np.isnan(late.lag(2)).all()
    adj = np.zeros((81,81),int)
    adj[0,2] = adj[2,0] = 1
    reverse = b.IDS[::-1]
    assert np.array_equal(b.road(adj[::-1,::-1],reverse,reverse),adj)
    reject(lambda:b.road(adj[::-1],b.IDS,b.IDS),'asymmetric')
    names,x = gap.features(['F0','F1','F2','F3','F4','F5'],adj)
    assert x.shape[0]==11664 and x.dtype==np.float32 and len(names)==len(set(names))
    cell = lambda name,i=0,t=50:x[i*144+t,names.index(name)]
    assert cell('F1.slot.0.3.n.in')==1 and cell('F1.slot.0.7.n.in')==5
    assert cell('F1.hour.0.in')==84 and np.isnan(cell('F1.slot.-1.in',0,0))
    assert np.isnan(cell('F1.hour.0.in',2,0)) and np.isnan(cell('F2.days.0.diff.in'))
    assert cell('F2.back.0.zero.in',0,1)==1 and np.isnan(cell('F2.back.0.ratio.in',0,1))
    assert cell('F2.slope.in')==1 and cell('F2.residual.in')==0
    assert cell('F3.hour.d7.in')==48 and cell('F3.slot.weekday_type.n.in')==1
    assert np.isnan(cell('F3.slot.weekday_type.std.in')) and np.isnan(cell('F4.slot.mean.in',3))
    assert cell('F4.slot.n.in')==1 and cell('F4.slot.n.in',0,3)==0
    assert cell('F4.hour.n.in',0,0)==0 and cell('F4.hour.mean.in')==84
    assert abs(cell('F5.am.share.in',1)-12/144)<1e-6
    take,_ = b.keep_columns(x,names)
    assert not take[names.index('F5.shift')]
    assert not np.isinf(x).any()
    initial = b.Prefix({1:data[1]},2,cutoff=1)
    training = b.Prefix({d:data[d] for d in range(1,11)},11,cutoff=10,training=True)
    assert training.train.sum()==9
    reject(lambda:b.Prefix({d:data[d] for d in range(1,11)},11,cutoff=10),'cutoff')
    first_cols,first = initial.features(['F0','F1','F2','F3','F4','F5'],adj)
    assert first_cols==names and np.isnan(first[0,names.index('F3.slot.d7.in')])
    receipt = dict(result='dispatch_once', features=dict(groups=['F0','F4'],uses_road=False))
    reject(lambda:b.features_for_dispatch(gap,receipt,adj),'binding')
    receipt['features']['uses_road']=True
    assert b.features_for_dispatch(gap,receipt,adj)[1].shape[0]==11664
    graph_args = (gap,adj,np.zeros(2),np.ones(2))
    feats,norm = b.graph_input(*graph_args)
    feats2,identity = b.graph_input(*graph_args,identity=True)
    assert feats.shape==(144,81,119) and np.array_equal(feats2,feats)
    assert np.isclose(norm[0,0,2],.5) and np.isclose(norm[0,0,0],.5) and norm[0,1,1]==1
    assert np.all(identity==np.eye(81))
    y = {d:data[d] for d in range(12,19)}
    p = {d:y[d]+[d-12,0] for d in y}
    reject(lambda:b.evaluate(y,p),'prediction keys')
    p[14][2,3,0]=0  # still predict the key with no truth
    support = b.evaluate(y,p)
    assert np.isclose(support['score']['guards'][2],np.sqrt(13))
    assert np.isclose(support['primary']['main'],1.5)
    reject(lambda:b.evaluate(y,p,directions=('out','in')),'axis')
    reject(lambda:b.evaluate(y,{**p,19:y[12]}),'keys')
    nopeak = {d:v.copy() for d,v in y.items()}
    nopeak[15][:,42:54,:]=np.nan
    unavailable = b.evaluate(nopeak,p)
    assert unavailable['score']['guards'][4] is None
    inner = {d:np.ones(b.SHAPE) for d in (10,11)}
    rounds = [{d:np.full((81,144),z) for d in inner} for z in (0,1,1,4)]
    assert b.inner_round(rounds,inner,'out')==(2,0.)
    assert b.tree_parameters('eta03')['learning_rate']==.03 and b.tree_parameters()['device']=='cpu'
    results = {}
    for method in ('yesterday','week','mean','median'):
        preds,flags = b.development({d:data[d] for d in range(1,18)}, method)
        out = b.evaluate(y,preds)
        assert not flags[15]['supervised'][54,0] and preds[15][54,0,0]==7.5
        results[method] = out['score']
    return dict(domain='synthetic', shape=b.SHAPE,columns=len(names), graph_width=feats.shape[-1],
                real_fits=0, gap=controls, baselines=results, sample_score=support['score'])


if __name__=='__main__':
    print(json.dumps(run(),sort_keys=True,allow_nan=False))
