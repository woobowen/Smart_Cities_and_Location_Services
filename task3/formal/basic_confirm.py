"""Freeze one B_SH30 comparison and publish aggregate results from saved predictions."""
import argparse
import csv
import json
import math
from pathlib import Path

import numpy as np

from basic import (
    CONFIRM, DEV, DIRECTIONS, NAIVE, Origin, PEAKS, SHAPE, TEACHER_SHA, _data, day_date,
    digest, dump, error_stats, gate, get_design, get_view, load_pred, require, save_pred,
    score, stamp, teacher, utc,
)


def read(path):
    return json.loads(path.read_text())


def evaluate(root, arms, dates, view, suffix=''):
    ids, _, _ = get_design(root)
    truth = np.stack([view[d] for d in dates])
    return {arm: score(load_pred(root,arm+suffix,ids,dates),truth) for arm in arms}


def freeze(root):
    path = root/'freeze.json'
    require(not path.exists(),'B freeze already written')
    tree = read(root/'tree_development.json')
    ids, _, _ = get_design(root)
    known = get_view(root/'dev_input.npz',ids,range(1,19))
    arms = [*NAIVE,tree['chosen'],'B_DEEP']
    names = ['design.npz','dev_input.npz','custody.json','tree_development.json','deep.json','deep.pt',
             *read(root/(tree['chosen']+'.json'))['weights']]
    names.extend(arm+'.npz' for arm in arms)
    scores = evaluate(root,arms,DEV,known)
    checks = {arm:gate(scores['mean'],scores[arm]) for arm in NAIVE[1:]}
    options = [arm for arm in NAIVE[1:] if checks[arm]['pass_all']]
    naive = min(options,key=lambda arm:scores[arm]['main']) if options else 'mean'
    approvals = {arm: {p:gate(scores[p],scores[arm]) for p in dict.fromkeys([naive,'mean'])}
                 for arm in arms[-2:]}
    options = [arm for arm in arms[-2:] if all(g['pass_all'] for g in approvals[arm].values())]
    preselected = min(options,key=lambda arm:scores[arm]['main']) if options else naive
    receipt = dict(route='B_SH30',frozen_utc=utc(),teacher_sha256=TEACHER_SHA, p=arms,
        private_files={name:digest(root/name) for name in names},
        code={n:digest(Path(__file__).with_name(n)) for n in ('basic.py','basic_deep.py','basic_confirm.py')},
        weights='development checkpoints retained', depth=read(root/(tree['chosen']+'.json'))['parameters']['max_depth'],
        seed=42, confirm=[str(day_date(d)) for d in CONFIRM], development=[str(day_date(d)) for d in DEV],
        key=['date','station_id','start','end','direction'], per_day_direction=302*34,
        metrics='Clip predictions at zero in float64. Primary is equal-day equal-direction MAE. Keep directional MAE/RMSE and peak-window MAE.',
        preselected=preselected, selected_naive=naive, selected_tree=tree['chosen'], fallback='mean',
        dev_checks=checks, dev_model_checks=approvals, dev_scores=scores)
    dump(path,receipt)


class Trees:
    def __init__(self, root, arm, adjacency):
        import xgboost as xgb

        self.adj, self.xgb = adjacency, xgb
        meta = read(root/(arm+'.json'))
        self.groups, self.names = meta['groups'], meta['columns']
        self.models = []
        for direction in DIRECTIONS:
            model = xgb.Booster(params={'nthread':2})
            p = root/(arm+'.'+direction+'.ubj')
            require(meta['weights'][p.name]==digest(p),'tree weight hash')
            model.load_model(p)
            require(model.feature_names==self.names,'tree column identity')
            self.models.append(model)

    def __call__(self, origin):
        names,x = origin.features(self.groups,self.adj)
        x = x[:,[names.index(n) for n in self.names]]
        view = _data(self.xgb,x,self.names,2)
        return np.stack([m.predict(view) for m in self.models],-1).reshape(SHAPE)


def validate_freeze(root):
    frozen = read(root/'freeze.json')
    require(all(digest(root/n)==h for n,h in frozen['private_files'].items()), 'frozen B artifact mismatch')
    require(all(digest(Path(__file__).with_name(n))==h for n,h in frozen['code'].items()), 'frozen B code mismatch')
    return frozen


def compare_gap(full, masked, truth):
    require(full.shape==masked.shape==truth.shape,'weekend pair key')
    result = {k: score(x[None],truth[None]) for k,x in [('observed',full),('hidden',masked)]}
    result['affected_values'] = np.count_nonzero(full!=masked,axis=(0,1)).tolist()
    result['delta_hidden_minus_observed'] = [h-o for h,o in zip(result['hidden']['mae'],result['observed']['mae'])]
    return result


def run_confirm(root, archive):
    from basic_deep import Predictor

    spec = validate_freeze(root)
    start = root/'confirm.started.json'
    require(not start.exists(),'confirmation already started; recover frozen predictions without rerunning.')
    ids, adjacency, work = get_design(root)
    dev = get_view(root/'dev_input.npz',ids,range(1,19))
    tree = Trees(root,spec['selected_tree'],adjacency)
    deep = Predictor(root,adjacency)
    tree_dev = np.stack([tree(Origin({j:dev[j] for j in range(1,d)},d,work)) for d in DEV])
    expected_tree = load_pred(root,spec['selected_tree'],ids,DEV)
    require(np.array_equal(tree_dev,expected_tree),'tree development replay does not match archived keys')
    predictors = {name:lambda origin, n=name: origin.naive(n)[0] for name in NAIVE}
    predictors[spec['selected_tree']] = tree
    predictors['B_DEEP'] = deep
    expected_dev = load_pred(root,'B_DEEP',ids,DEV)
    repeat_dev = np.stack([deep(Origin({j:dev[j] for j in range(1,d)},d,work)) for d in DEV])
    diff = np.abs(repeat_dev-expected_dev)
    limit = 0.02
    require((diff<=limit).all(),'CPU deep validation replay exceeds 0.02 passengers tolerance')
    replay = dict(max_abs=float(diff.max()),tolerance=limit,beyond=int((diff>limit).sum()), device='cpu')
    gaps, counts = {}, {}
    for name in [*NAIVE,spec['selected_tree']]:
        o = Origin({j:dev[j] for j in range(1,15)},15,work,unmasked=True)
        p = load_pred(root,name,ids,DEV)[DEV.index(15)]
        gaps[name] = {'15':compare_gap(predictors[name](o),p,dev[15])}
    dump(start,dict(started=utc(),freeze_sha256=digest(root/'freeze.json')))
    history = dev.copy()
    confirmed = {name:[] for name in spec['p']}
    per_day = root/'confirm_days'
    per_day.mkdir(mode=0o700)
    for d in CONFIRM:
        origin = Origin(history,d,work)
        values = {name: p(origin) for name,p in predictors.items()}
        for name,p in values.items():
            confirmed[name].append(p)
        before_truth = per_day/(str(d)+'.npz')
        np.savez_compressed(before_truth,ids=ids,day=d,
                            **{name:vals for name,vals in values.items()})
        if d==22:
            opened = Origin(history,d,work,unmasked=True)
            other = {name: predictors[name](opened) for name in gaps}
        actual_ids, truth = teacher(archive,(d,))
        require(np.array_equal(actual_ids,ids),'held station ids')
        history[d] = truth[0]
        counts[d] = [int((truth[...,i]==0).sum()) for i in range(2)]
        if d==22:
            for name, alt in other.items():
                gaps[name]['22'] = compare_gap(alt,values[name],truth[0])
    for name,preds in confirmed.items():
        save_pred(root,name+'_confirm',ids,CONFIRM,np.stack(preds))
    np.savez_compressed(root/'confirm_truth.npz', ids=ids, days=CONFIRM, flow=np.stack([history[d] for d in CONFIRM]))
    results = evaluate(root,spec['p'],CONFIRM,history,'_confirm')
    selected = spec['preselected']
    comparators = ['mean'] if selected in NAIVE else list(dict.fromkeys(['mean',spec['selected_naive']]))
    verdict = {p:gate(results[p],results[selected]) for p in comparators if p!=selected}
    recommended = selected if all(v['pass_all'] for v in verdict.values()) else 'mean'
    dump(root/'confirm_metrics.json',dict(ended=utc(),metrics=results, checks=verdict,recommended=recommended,
         cpu_deep_replay=replay,cpu_tree_replay_max_abs=0.,observed_zeros=counts,freeze_sha256=digest(root/'freeze.json'),
         prediction_sha256={arm:digest(root/(arm+'_confirm.npz')) for arm in spec['p']}))
    dump(root/'weekend_gap.json',gaps)

    this_ids, last = teacher(archive,(28,))
    require(np.array_equal(this_ids,ids),'D28 station ids')
    history[28] = last[0]
    p29 = predictors[recommended](Origin(history,29,work))
    save_pred(root,'D29',ids,(29,),p29[None])
    path = root/'D29_B_SH30.csv'
    with path.open('x',newline='') as out:
        writer = csv.writer(out)
        writer.writerow(['stationID','startTime','endTime','inNums','outNums'])
        for i,station in enumerate(ids):
            for j in range(34):
                writer.writerow([station,stamp(29,j),stamp(29,j+1),*(np.maximum(p29[i,j],0))])
    dump(root/'D29_freeze.json',dict(before_label_utc=utc(), route='B_SH30', arm=recommended,
         forecast_csv_sha256=digest(path),npz_sha256=digest(root/'D29.npz'),key_count=302*34,
         allowable_history=[*range(1,26),28],reused_checkpoint=True))
    actual_ids, y29 = teacher(archive,(29,))
    require(np.array_equal(actual_ids,ids),'D29 station ids')
    np.savez_compressed(root/'D29_truth.npz',ids=ids,days=(29,),flow=y29)
    dump(root/'D29_metrics.json',dict(arm=recommended,score=score(p29[None],y29),frozen=digest(root/'D29_freeze.json')))


def postprocess(root, out, audit):
    """Rebuild public tables without reading wholesale teacher or model files."""
    spec, checked = read(root/'freeze.json'),read(root/'confirm_metrics.json')
    ids, adjacency, work = get_design(root)
    comparisons = {}
    dev = get_view(root/'dev_input.npz',ids,range(1,19))
    confirm = get_view(root/'confirm_truth.npz',ids,CONFIRM)
    tree_meta = read(root/'tree_development.json')
    tree_arms = [r['arm'] for r in tree_meta['models']]
    out.mkdir(parents=True,exist_ok=True)
    audit.mkdir(parents=True,exist_ok=True)
    fields = 'task route split arm day direction n sae sse truth'.split()
    group_fields = ['split','arm','group','direction','n','MAE','RMSE','WMAPE','bias','negative','zeros']
    detail_fields = [*fields,'negative','bias','zeros']
    with (out/'daily.csv').open('w',newline='') as fp, (out/'groups.csv').open('w',newline='') as fg, (
        out/'daily_diagnostics.csv').open('w',newline='') as dd:
        daily = csv.DictWriter(fp,fieldnames=fields)
        groups = csv.DictWriter(fg,fieldnames=group_fields)
        detail = csv.DictWriter(dd,fieldnames=detail_fields)
        daily.writeheader()
        groups.writeheader()
        detail.writeheader()
        max_diff = 0.
        independent_keys = 0
        for split,dates,arms,view in [('dev',DEV,[*NAIVE,*tree_arms,'B_DEEP'],dev),
                                     ('confirm',CONFIRM,spec['p'],confirm)]:
            y = np.stack([view[d] for d in dates])
            suffix = '' if split=='dev' else '_confirm'
            comparisons[split] = evaluate(root,arms,dates,view,suffix)
            cold = ~np.isfinite(np.stack([dev[d] for d in range(2,12)])).any((0,2,3))
            for arm in arms:
                p = load_pred(root,arm+suffix,ids,dates)
                for day, forecast, truth in zip(dates,p,y,strict=True):
                    stats = error_stats(forecast,truth)
                    for j,direction in enumerate(DIRECTIONS):
                        row = dict(task='B',route='B_SH30',split=split,arm=arm,day=str(day_date(day)),
                                   direction=direction,n=stats['n'],
                                   **{k:float(stats[k][j]) for k in ('sae','sse','truth')})
                        daily.writerow(row)
                        detail.writerow({**row,**{k:float(stats[k][j]) for k in ('negative','bias','zeros')}})
                        truth_desc = truth[::-1,::-1,j].ravel().tolist()
                        errors = [max(float(pred),0.)-obs for pred,obs in
                                  zip(forecast[::-1,::-1,j].ravel().tolist(),truth_desc,strict=True)]
                        sums = [math.fsum(map(abs,errors)),math.fsum(e*e for e in errors),math.fsum(truth_desc)]
                        max_diff = max(max_diff, *(abs(row[k]-ref) for k,ref in zip(('sae','sse','truth'),sums)))
                        require(all(math.isclose(row[k],ref,rel_tol=5e-14,abs_tol=1e-8) for k,ref in
                                    zip(('sae','sse','truth'),sums)),'independent grouped arithmetic')
                        independent_keys += len(errors)
                select = {'all':(list(range(len(dates))),slice(None),slice(None)),
                          'work':([i for i,d in enumerate(dates) if work[d-1]],slice(None),slice(None)),
                          'weekend':([i for i,d in enumerate(dates) if day_date(d).weekday()>=5],slice(None),slice(None)),
                          'holiday_weekday':([i for i,d in enumerate(dates) if day_date(d).weekday()<5 and not work[d-1]],slice(None),slice(None)),
                          'cold':(list(range(len(dates))),cold,slice(None)),
                          **{k:(list(range(len(dates))),slice(None),v) for k,v in PEAKS.items()}}
                for group,(ix,station,slots) in select.items():
                    if not ix or (group=='cold' and not cold.any()):
                        for direction in DIRECTIONS:
                            groups.writerow(dict(split=split,arm=arm,group=group,direction=direction,n=0))
                        continue
                    xs, ys = p[ix][:,station,slots],y[ix][:,station,slots]
                    details = [error_stats(a,b) for a,b in zip(xs,ys,strict=True)]
                    n = sum(s['n'] for s in details)
                    mae = np.mean([s['sae']/s['n'] for s in details],0)
                    rmse = np.sqrt(np.mean([s['sse']/s['n'] for s in details],0))
                    real = sum(s['truth'] for s in details)
                    sae = sum(s['sae'] for s in details)
                    for j,direction in enumerate(DIRECTIONS):
                        groups.writerow(dict(split=split,arm=arm,group=group,direction=direction,n=n,
                            MAE=mae[j],RMSE=rmse[j],WMAPE=sae[j]/real[j] if real[j] else None,
                            bias=sum(s['bias'][j] for s in details)/n,
                            negative=sum(s['negative'][j] for s in details),zeros=sum(s['zeros'][j] for s in details)))
    for path in ('naive_development.json','weekend_gap.json','D29_metrics.json','D29_freeze.json','freeze.json'):
        dump(out/path,read(root/path))
    dump(out/'metrics.json', dict(**comparisons,selection=checked,tree=tree_meta['chosen']))
    dump(out/'tree_receipts.json',read(root/'tree_development.json'))
    dump(out/'deep_receipt.json',read(root/'deep.json'))
    dump(audit/'custody.json',read(root/'custody.json'))
    dump(audit/'independent.json',dict(method='Reverse station and slot ordering; scalar Python math.fsum',
        keys_compared=independent_keys, max_abs_total_difference=max_diff))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command',choices=('freeze','confirm','publish'))
    parser.add_argument('root',type=Path)
    parser.add_argument('--archive',type=Path)
    parser.add_argument('--out',type=Path)
    parser.add_argument('--audit',type=Path)
    a = parser.parse_args()
    if a.command=='freeze':
        freeze(a.root)
    elif a.command=='confirm':
        require(a.archive is not None,'--archive')
        run_confirm(a.root,a.archive)
    else:
        require(a.out is not None and a.audit is not None,'--out and --audit')
        postprocess(a.root,a.out,a.audit)


if __name__=='__main__':
    main()
