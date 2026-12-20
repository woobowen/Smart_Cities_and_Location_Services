"""B_SH30 feature and exact key audit. Requires controlled views and receipts."""
import argparse
import csv
from datetime import date, datetime, timedelta
import math
from pathlib import Path
import numpy as np

from basic import DEV, DIRECTIONS, Origin, day_date, digest, dump, get_design, get_view, load_pred, require
from basic_confirm import Trees, read


def audit_features(root, out):
    ids, graph, work = get_design(root)
    x = get_view(root/'dev_input.npz',ids,range(1,19))
    chooser = read(root/'tree_development.json')['chosen']
    predictor = Trees(root,chooser,graph)
    example_days = (12,13,15,18)
    feature_count = None
    for day in example_days:
        base = Origin(x,day,work)
        changed = {k: (v.copy() if k < day else v+10000) for k,v in x.items()}
        other = Origin(changed,day,work)
        n,a = base.features([f'F{i}' for i in range(6)],graph)
        nn,b = other.features([f'F{i}' for i in range(6)],graph)
        require(n==nn and np.array_equal(a,b,equal_nan=True),'future feature perturbation')
        feature_count = len(n)
        require(np.array_equal(predictor(base),predictor(other)), 'future prediction perturbation')
        for station in (0,171,301):
            near = [j for j in range(302) if j!=station and graph[station,j]]
            for slot in (0,3,22,33):
                for i, direction in enumerate(DIRECTIONS):
                    own = float(x[day-1][station,slot,i])
                    counts = [float(x[day-1][j,slot,i]) for j in near]
                    total = math.fsum(counts)
                    j = n.index('F4.slot.mean.'+direction)
                    m = n.index('F4.slot.delta.'+direction)
                    z=a[station*34+slot]
                    require(math.isclose(float(z[j]),total/len(near),rel_tol=2e-6,abs_tol=1e-4),
                            'neighbour mean from previous day only')
                    require(math.isclose(float(z[m]),own-total/len(near),rel_tol=3e-5,abs_tol=2e-4),
                            'neighbour delta')
    hidden = Origin(x,15,work)
    open_history = Origin(x,15,work,unmasked=True)
    require(set(open_history.days)-set(hidden.days)=={12,13},'D15 missing weekend sample')
    require(np.array_equal(hidden.lag(1),open_history.lag(1)),'D15 prior endpoint')

    p,q = [load_pred(root,arm,ids,DEV) for arm in ('F0','F0_F4')]
    truth = np.stack([x[d] for d in DEV])
    delta = np.abs(np.maximum(p.astype('f8'),0)-truth)-np.abs(np.maximum(q.astype('f8'),0)-truth)
    station_effect = delta.mean((0,2,3))
    sample = dict(stations_improved=int((station_effect>0).sum()), stations_worsened=int((station_effect<0).sum()),
        ties=int((station_effect==0).sum()), best=[],worst=[],peak_direction_delta={})
    all_stations = np.argsort(station_effect)
    private = {}
    for label, stations in [('best',all_stations[-2:][::-1]),('worst',all_stations[:2])]:
        for i,s in enumerate(stations):
            key = f'{label}-{i+1}'
            private[key]=int(ids[s])
            sample[label].append(dict(example=key,delta=float(station_effect[s]),degree=int(graph[s].sum()),
                 am=delta[:,s,2:6].mean((0,1)).tolist(),pm=delta[:,s,22:26].mean((0,1)).tolist()))
    for label,slice_ in [('am',slice(2,6)),('pm',slice(22,26))]:
        sample['peak_direction_delta'][label] = delta[:,:,slice_].mean((0,1,2)).tolist()
    dump(root/'station_example_private_ids.json',private)
    dump(out/'feature_audit.json',dict(dates=[str(day_date(d)) for d in example_days],
        future_perturbation=10000, keys_unchanged=True, features=feature_count, graph_checks=4*3*4*2,
        D15_removed_days=['2017-05-27','2017-05-28'], spatial=sample,
        station_example_ids='Private; listed by degree and signed error change only'))


def audit_d29(root,out):
    ids, _, _ = get_design(root)
    title = root/'D29_B_SH30.csv'
    freeze = read(root/'D29_freeze.json')
    require(digest(title)==freeze['forecast_csv_sha256'],'D29 hash')
    with title.open() as inp:
        table = csv.DictReader(inp)
        require(table.fieldnames==['stationID','startTime','endTime','inNums','outNums'],'D29 columns')
        by_key = {}
        for row in table:
            start,stop = [datetime.fromisoformat(row[k]) for k in ('startTime','endTime')]
            key = (int(row['stationID']),start,stop)
            require(key not in by_key,'duplicate prediction key')
            by_key[key] = [float(row[k]) for k in ('inNums','outNums')]
    first = datetime(2017,6,13,6)
    starts = [first+timedelta(minutes=30*j) for j in range(34)]
    expected = [(int(s),t,t+timedelta(minutes=30)) for s in ids for t in starts]
    require(set(expected)==set(by_key),'D29 key union')
    p = np.array([by_key[k] for k in expected]).reshape(302,34,2)
    expected_p = np.maximum(load_pred(root,'D29',ids,(29,))[0],0)
    require(np.array_equal(p,expected_p),'D29 exact CSV vs stored forecast')
    require(freeze['allowable_history']==[*range(1,26),28],'D29 masked history')
    dump(out/'D29_audit.json',dict(keys=len(expected),values=p.size,first=str(starts[0]),
        last_end=str(starts[-1]+timedelta(minutes=30)), calendar=str(date(2017,6,13)),
        station_count=len(ids), strict_unique=True,binary_csv_delta=0.))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root',type=Path)
    parser.add_argument('out',type=Path)
    parser.add_argument('--d29',action='store_true')
    opts=parser.parse_args()
    opts.out.mkdir(parents=True,exist_ok=True)
    audit_features(opts.root,opts.out)
    if opts.d29:
        audit_d29(opts.root,opts.out)
