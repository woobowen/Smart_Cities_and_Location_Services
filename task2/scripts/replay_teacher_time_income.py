"""Recompute the frozen time study after lawful data acquisition; never train models.
All raw outputs go to an explicit fresh local directory. Compare against published
input-content hashes and per-instance totals. NPZ byte hashes may differ by writer.
"""
from pathlib import Path
import argparse,json,sys,time,hashlib
import numpy as np
import pandas as pd
TASK=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(TASK/'src'));sys.path.insert(0,str(TASK/'scripts'))
from dispatch_data import load_data
from rl_dispatch import sample_episode,run_episode,greedy_nearest,km_fare,make_q_km,region_long_term_value
from run_rl import load_model
from teacher_time_income import content_hash

def main():
 parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--output',required=True,type=Path);a=parser.parse_args()
 if a.output.exists():parser.error('output must be fresh')
 a.output.mkdir(parents=True);b=load_data()
 # Match original export->read round-trip exactly, rather than assuming binary float parity.
 b.trips_test.to_csv(a.output/'trips_test.csv',index=False);b.checkins_train.to_csv(a.output/'checkins_train.csv',index=False)
 test=pd.read_csv(a.output/'trips_test.csv');initial=pd.read_csv(a.output/'checkins_train.csv')
 expected=pd.read_csv(TASK/'results/teacher_submission_20261113/instances.csv');models={};rows=[];windows=[];clock=time.perf_counter()
 for fleet,g in expected.groupby('fleet'):
  qt,meta=load_model(TASK/f'results/rl/final_v1/q_f{fleet}');models[fleet]=qt
  h=hashlib.sha256((TASK/f'results/rl/final_v1/q_f{fleet}/model.npz').read_bytes()).hexdigest()
  assert set(g.model_sha256)=={h}
  pol={'greedy':greedy_nearest,'km':km_fare,'qkm':make_q_km(region_long_term_value(qt.V),.5)}
  for seed,sg in g.groupby('seed'):
   ep=sample_episode(test,int(fleet),int(seed),initial);ih=content_hash(ep);assert set(sg.input_sha256)=={ih},'Input content differs: data/float/library/source audit required'
   for r in sg.itertuples():
    def gate(ctx):return pol[r.policy](ctx) if ctx['t']%(r.period//10)==0 else []
    m,_=run_episode(ep,gate,trace=True);trace=m.pop('trace')
    for k in ['revenue','completed_revenue','served','canceled','horizon_unassigned','outstanding','pickup_km']:assert np.isclose(m[k],getattr(r,k),rtol=1e-10,atol=1e-7),(fleet,seed,r.policy,r.period,k)
    (a.output/f'trace_f{fleet}_s{seed}_p{r.period}_{r.policy}.json').write_text(json.dumps(trace))
    rows.append(dict(fleet=int(fleet),seed=int(seed),period=r.period,policy=r.policy,input_sha256=ih,**m))
    for width in [10,30,60]:
     for left in range(360,1440,width):
      ev=[e for e in trace['assignments'] if left<=360+10*e['t']<left+width]
      windows.append(dict(cohort='secondary20' if seed>=60000 else 'primary5',fleet=int(fleet),seed=int(seed),period=r.period,policy=r.policy,width_min=width,start_min=left,end_min=left+width,revenue=sum(e['fare'] for e in ev),served=len(ev),arrivals=int(sum(left<=360+10*t<left+width for t in ep[0]['step']))))
 pd.DataFrame(rows).to_csv(a.output/'replayed_instances.csv',index=False)
 w=pd.DataFrame(windows)
 w.to_csv(a.output/'instance_windows.csv',index=False)
 keys=['cohort','fleet','period','policy','width_min','start_min','end_min']
 summary=w.groupby(keys).agg(revenue_mean=('revenue','mean'),revenue_sd=('revenue','std'),served_mean=('served','mean'),arrivals_mean=('arrivals','mean'),n=('seed','count')).reset_index()
 published=pd.read_csv(TASK/'results/teacher_submission_20261113/windows.csv').sort_values(keys).reset_index(drop=True)
 summary=summary.sort_values(keys).reset_index(drop=True)
 assert np.allclose(summary[['revenue_mean','revenue_sd','served_mean','arrivals_mean','n']],published[['revenue_mean','revenue_sd','served_mean','arrivals_mean','n']],rtol=1e-9,atol=1e-7)
 summary.to_csv(a.output/'windows.csv',index=False)
 pairkeys=['cohort','fleet','period','seed','width_min','start_min','end_min']
 pair=w.pivot(index=pairkeys,columns='policy',values='revenue').reset_index()
 pair['q_minus_k']=pair.qkm-pair.km;pair['g_minus_k']=pair.greedy-pair.km
 resultkeys=[k for k in pairkeys if k!='seed']
 pair=pair.groupby(resultkeys).agg(q_minus_k_mean=('q_minus_k','mean'),q_minus_k_sd=('q_minus_k','std'),q_minus_k_negative_fraction=('q_minus_k',lambda v:float((v < -1e-7).mean())),g_minus_k_mean=('g_minus_k','mean'),n=('seed','count')).reset_index()
 old=pd.read_csv(TASK/'results/teacher_submission_20261113/paired_windows.csv').sort_values(resultkeys)
 assert np.allclose(pair.sort_values(resultkeys).select_dtypes('number'),old.select_dtypes('number'),rtol=1e-9,atol=1e-7)
 pair.to_csv(a.output/'paired_windows.csv',index=False)
 small=w[w.width_min==10].sort_values('start_min').copy();small['cumulative']=small.groupby(['cohort','fleet','period','policy','seed']).revenue.cumsum();small['boundary_min']=small.end_min
 keys=['cohort','fleet','period','policy','boundary_min'];cum=small.groupby(keys).cumulative.agg(['mean','std']).reset_index().rename(columns={'mean':'revenue_mean','std':'revenue_sd'})
 zero=cum[cum.boundary_min==370].copy();zero['boundary_min']=360;zero['revenue_mean']=0.;zero['revenue_sd']=0.
 cum=pd.concat([zero,cum]).sort_values(keys).reset_index(drop=True);old=pd.read_csv(TASK/'results/teacher_submission_20261113/cumulative.csv').sort_values(keys).reset_index(drop=True)
 assert np.allclose(cum[['revenue_mean','revenue_sd']],old[['revenue_mean','revenue_sd']],rtol=1e-9,atol=1e-7)
 cum.to_csv(a.output/'cumulative.csv',index=False)
 # No input/trace membership is copied into the public aggregate results.
 result={'status':'PASS_IN_EXECUTED_SCOPE','runs':len(rows),'seconds':time.perf_counter()-clock,'model_training':False,'identity':'REPLAY same frozen study inputs, not new independent evidence'}
 (a.output/'replay_check.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2))
if __name__=='__main__':main()
