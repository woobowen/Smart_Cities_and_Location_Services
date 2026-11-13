"""Teacher time-income study: reuse valid traces; finite frozen-policy replays only.
Private events stay local; public outputs contain totals and across-instance aggregates.
"""
from pathlib import Path
import argparse, hashlib, json, sys, time
from dataclasses import asdict
from datetime import datetime, timezone
import numpy as np
import pandas as pd
TASK=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(TASK/'src'));sys.path.insert(0,str(TASK/'scripts'))
from rl_dispatch import DEFAULT,run_episode,greedy_nearest,km_fare,make_q_km,region_long_term_value
from run_rl import load_model
OUT=TASK/'results/teacher_submission_20261113'

def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def dump(p,x): p.write_text(json.dumps(x,ensure_ascii=False,indent=2))
def load_episode(p):
    with np.load(p) as z: return ({k:z[k] for k in z.files if k!='drivers'},z['drivers'])
def content_hash(ep):
    h=hashlib.sha256()
    for k,a in sorted(dict(ep[0],drivers=ep[1]).items()):
        h.update(k.encode());h.update(str(a.dtype).encode());h.update(str(a.shape).encode());h.update(a.tobytes())
    return h.hexdigest()

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--output',type=Path,default=OUT)
    args=parser.parse_args();out=args.output
    if out.exists(): raise SystemExit('Refuse overwrite: choose fresh --output')
    out.mkdir(parents=True);private=out/'private';private.mkdir()
    contract={'identity':'frozen evaluation and historical trace reaggregation; no training or selection',
      'primary_seeds':list(range(50000,50005)),'secondary_seeds':list(range(60000,60020)),
      'fleets':[40,60,100],'beta':.5,'config':asdict(DEFAULT),'statistical_windows_min':[10,30,60],
      'decision_periods_min':[10,20,30],'decision_sensitivity_fleet':60,
      'budget':'Reuse 45 primary and 40 secondary K/Q traces; run only 20 secondary Greedy + 30 frequency-transfer episodes (50 max); stop after one batch; no tuning',
      'time':'t=0 dispatch at06:00; steps[t].revenue is AFTER matching at t. C(boundary k)=steps[k-1].revenue, C(0)=0. [a,b) includes t in[a,b). Horizon24:00.',
      'frequency':'decision gate t % (period/10)==0; physical10min/Q state/gamma/patience unchanged. Frozen-policy transfer, not reoptimized policy.',
      'public_boundary':'No per-order or per-instance time windows; only day totals/hashes and across-seed temporal aggregates.'}
    dump(out/'contract.json',contract)
    clock=time.perf_counter();rows=[];windows=[];refs=[];run_count=0
    def consume(fleet,seed,period,policy,ep_path,trace,metrics,identity,trace_path,model_path):
        ep=load_episode(ep_path);h=content_hash(ep)
        # Only cumulative step ledger used for production aggregation; verifier uses event fare.
        cumulative=np.r_[0.,[s['revenue'] for s in trace['steps']]]
        accepted=np.array([s['accepted'] for s in trace['steps']])
        demand=np.bincount(ep[0]['step'],minlength=DEFAULT.T)
        for width in [1,3,6]:
            for a in range(0,DEFAULT.T,width):
                b=min(a+width,DEFAULT.T)
                windows.append(dict(fleet=fleet,seed=seed,period=period,policy=policy,width_min=width*10,
                  start_min=360+a*10,end_min=360+b*10,revenue=float(cumulative[b]-cumulative[a]),
                  served=int(accepted[a:b].sum()),arrivals=int(demand[a:b].sum())))
        row={k:v for k,v in metrics.items() if k!='trace'}
        row.update(fleet=fleet,seed=seed,period=period,policy=policy,input_sha256=h,
          episode_sha256=sha(ep_path),model_sha256=sha(model_path),execution_identity=identity)
        rows.append(row)
        refs.append(dict(fleet=fleet,seed=seed,period=period,policy=policy,
          episode=str(ep_path.relative_to(TASK)),trace=str(trace_path.relative_to(TASK)),
          episode_sha256=sha(ep_path),trace_sha256=sha(trace_path),input_sha256=h,model=str(model_path.relative_to(TASK))))
    for fleet in [40,60,100]:
        base=TASK/f'results/rl/final_v1/fleet{fleet}';model=TASK/f'results/rl/final_v1/q_f{fleet}/model.npz'
        old=json.loads((base/'day_metrics.json').read_text())
        for seed in range(50000,50005):
            for name in ['greedy','km','qkm']:
                tp=base/f'trace_{name}_{seed}.json';ep=base/f'episode_{seed}.npz'
                m=next(r for r in old if r['policy']==name and r['day_seed']==seed)
                assert sha(ep)==m['episode_sha256']
                consume(fleet,seed,10,name,ep,json.loads(tp.read_text()),m,'HISTORICAL_TRACE_REAGGREGATION',tp,model)
    qt,_=load_model(TASK/'results/rl/final_v1/q_f60');model=TASK/'results/rl/final_v1/q_f60/model.npz'
    model_before=sha(model);V_before=qt.V.copy()
    policies={'greedy':greedy_nearest,'km':km_fare,'qkm':make_q_km(region_long_term_value(qt.V),.5)}
    base=TASK/'results/rl/final_montecarlo_v1';old=json.loads((base/'day_metrics.json').read_text())
    for seed in range(60000,60020):
        ep=base/f'episode_{seed}.npz'
        for name,p in policies.items():
            if name=='greedy':
                m,_=run_episode(load_episode(ep),p,trace=True);trace=m.pop('trace');tp=private/f'trace_p10_{name}_{seed}.json';dump(tp,trace)
                identity='NEW_FROZEN_GREEDY_EVALUATION_EXISTING_SECONDARY_INPUT';run_count+=1
            else:
                tp=base/f'trace_{name}_{seed}.json';trace=json.loads(tp.read_text())
                m=next(r for r in old if r['policy']==name and r['day_seed']==seed)
                assert sha(ep)==m['episode_sha256'];identity='HISTORICAL_SECONDARY_TRACE_REAGGREGATION'
            consume(60,seed,10,name,ep,trace,m,identity,tp,model)
    base=TASK/'results/rl/final_v1/fleet60'
    for period in [20,30]:
        for seed in range(50000,50005):
            ep=base/f'episode_{seed}.npz'
            for name,p in policies.items():
                def gate(ctx,p=p,period=period):return p(ctx) if ctx['t']%(period//10)==0 else []
                m,_=run_episode(load_episode(ep),gate,trace=True);trace=m.pop('trace')
                tp=private/f'trace_p{period}_{name}_{seed}.json';dump(tp,trace)
                consume(60,seed,period,name,ep,trace,m,'NEW_FROZEN_FREQUENCY_TRANSFER',tp,model);run_count+=1
    assert sha(model)==model_before and np.array_equal(qt.V,V_before)
    frame=pd.DataFrame(rows);frame['cohort']=np.where(frame.seed>=60000,'secondary20','primary5')
    frame=frame.drop(columns=['nonpositive_edges','feasible_edges','nonpositive_fraction','idle_opportunities','diagnostic_net_revenue'],errors='ignore')
    frame.to_csv(out/'instances.csv',index=False)
    w=pd.DataFrame(windows);w['cohort']=np.where(w.seed>=60000,'secondary20','primary5')
    w.to_csv(private/'instance_windows.csv',index=False)
    group=['cohort','fleet','period','policy','width_min','start_min','end_min']
    summary=w.groupby(group).agg(revenue_mean=('revenue','mean'),revenue_sd=('revenue','std'),
        served_mean=('served','mean'),arrivals_mean=('arrivals','mean'),n=('seed','count')).reset_index()
    summary.to_csv(out/'windows.csv',index=False)
    keys=['cohort','fleet','period','seed','width_min','start_min','end_min']
    paired=w.pivot(index=keys,columns='policy',values='revenue').reset_index()
    paired['q_minus_k']=paired.qkm-paired.km;paired['g_minus_k']=paired.greedy-paired.km
    paired.groupby([k for k in keys if k!='seed']).agg(q_minus_k_mean=('q_minus_k','mean'),
      q_minus_k_sd=('q_minus_k','std'),q_minus_k_negative_fraction=('q_minus_k',lambda x:float((x < -1e-7).mean())),
      g_minus_k_mean=('g_minus_k','mean'),n=('seed','count')).reset_index().to_csv(out/'paired_windows.csv',index=False)
    small=w[w.width_min==10].sort_values('start_min').copy()
    small['cumulative']=small.groupby(['cohort','fleet','period','policy','seed']).revenue.cumsum()
    small['boundary_min']=small.end_min
    c=small.groupby(['cohort','fleet','period','policy','boundary_min']).cumulative.agg(['mean','std']).reset_index().rename(columns={'mean':'revenue_mean','std':'revenue_sd'})
    c0=c[c.boundary_min==370].copy();c0['boundary_min']=360;c0['revenue_mean']=0.;c0['revenue_sd']=0.
    pd.concat([c0,c]).sort_values(['cohort','fleet','period','policy','boundary_min']).to_csv(out/'cumulative.csv',index=False)
    dump(private/'references.json',refs)
    public_refs=[{k:v for k,v in r.items() if k not in ['episode','trace']} for r in refs]
    dump(out/'provenance.json',{'created_utc':datetime.now(timezone.utc).isoformat(),'new_policy_episodes':run_count,
      'historical_traces_reaggregated':len(rows)-run_count,'wall_seconds':time.perf_counter()-clock,
      'model_unchanged':sha(model)==model_before,'config':asdict(DEFAULT),'references':public_refs,
      'code_hashes':{str(p.relative_to(TASK)):sha(p) for p in [Path(__file__),TASK/'src/rl_dispatch.py',TASK/'scripts/run_rl.py']}})
    print(frame.groupby(['cohort','fleet','period','policy']).revenue.agg(['mean','std']).to_string())
    print('new episodes',run_count,'elapsed',time.perf_counter()-clock)
if __name__=='__main__':main()
