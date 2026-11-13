"""Literal teacher distance-objective cross-check: same frozen batch and methods.
Ten 100x300 EA runs + one 41-direction KM scan; no historical overwrite.
"""
from pathlib import Path
import argparse,json,hashlib,sys,time
from datetime import datetime,timezone
import numpy as np
TASK=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(TASK/'src'))
from evolution import DispatchProblem,make_batch,run_nsga,weighted_km
from dispatch_data import load_data
from front_metrics import evaluate_front

def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def serial(x):
 if isinstance(x,np.ndarray):return x.tolist()
 if isinstance(x,(np.integer,np.floating)):return x.item()
 if isinstance(x,dict):return {k:serial(v) for k,v in x.items()}
 if isinstance(x,(list,tuple)):return [serial(v) for v in x]
 return x

def main():
 a=argparse.ArgumentParser(description=__doc__);a.add_argument('--output',type=Path,default=TASK/'results/teacher_submission_20261113/distance_pareto');args=a.parse_args();out=args.output
 if out.exists():a.error('Fresh output required')
 out.mkdir(parents=True);private=out.parent/'private/distance_pareto';private.mkdir(parents=True,exist_ok=True)
 contract={'trigger':'PPT2p25 literal revenue proxy delivered OD distance differs from5+2d when service count changes; required independent control, within approved methods',
  'batch':'inner_hour18_batchseed2024','seeds':list(range(5)),'algorithms':['nsga2','nsga3','weighted_km'],'pop':100,'generations':300,'K':6,'radius':3,'objective':['negative sum Manhattan delivered OD km','sum pickup km'],
  'budget':'tenEA runs, one41direction weightedKM scan; no hyperparameter search; existing115runs and Q models unchanged'}
 (out/'contract.json').write_text(json.dumps(contract,indent=2));clock=time.perf_counter()
 b=load_data();batch=make_batch(b.trips_train_inner,b.checkins_train_inner,18,seed=2024)
 old=TASK/'results/evolution/batches/inner_hour18_batchseed2024.npz'
 if old.exists():
  with np.load(old) as z:assert all(np.array_equal(z[k],batch[k]) for k in batch)
 distance=np.abs(batch['d_xy']-batch['o_xy']).sum(1);assert np.allclose(batch['fare'],5+2*distance,atol=1e-8)
 base_problem=DispatchProblem(batch);dist_batch={**batch,'fare':distance};problem=DispatchProblem(dist_batch)
 assert np.array_equal(problem.cand,base_problem.cand)
 ideal,nadir=problem.normalization();lambdas=np.r_[0.,np.geomspace(.05,60,40)];rows=[]
 def check_pairs(pairs,F):
  assert len({d for d,j in pairs})==len(pairs)==len({j for d,j in pairs})
  assert all(j>=0 and d in problem.cand[j] and batch['pickup'][d,j]<=3 for d,j in pairs)
  direct=[-sum(float(distance[j]) for d,j in pairs),sum(float(batch['pickup'][d,j]) for d,j in pairs)]
  assert np.allclose(F,direct,atol=1e-7)
 for algo in ['nsga2','nsga3']:
  for seed in range(5):
   r=run_nsga(problem,algo=algo,pop_size=100,n_gen=300,seed=seed)
   # Independent scalar decode/pair sum against vector fitness for final chromosomes.
   for gene,F in zip(r['genes'],r['F']):check_pairs(problem.decode(gene),F)
   (private/f'{algo}_s{seed}.json').write_text(json.dumps(serial(r)))
   metric=evaluate_front(r['F'],ideal,nadir)
   row=dict(algorithm=algo,seed=seed,front=metric.pop('front'),metrics=metric,runtime=r['runtime'],n_eval=r['n_eval'],history=[dict(generation=h['generation'],HV=evaluate_front(h['F'],ideal,nadir)['HV']) for h in r['history']])
   rows.append(row);print(algo,seed,metric['HV'],flush=True)
 started=time.perf_counter();kr=weighted_km(problem,lambdas);secs=time.perf_counter()-started
 for r in kr:check_pairs(r['pairs'],r['F'])
 (private/'weighted_km.json').write_text(json.dumps(serial(kr)))
 km=evaluate_front(np.array([r['F'] for r in kr]),ideal,nadir);rows.append(dict(algorithm='weighted_km',seed=None,front=km.pop('front'),metrics=km,runtime=secs,scalar_solves=len(lambdas)))
 content=hashlib.sha256()
 for k,v in sorted(batch.items()):content.update(k.encode());content.update(v.tobytes())
 result={'created_utc':datetime.now(timezone.utc).isoformat(),'identity':'NEW_LITERAL_DISTANCE_OBJECTIVE_CONTROL','batch_content_sha256':content.hexdigest(),'same_candidates_as_historical_fare':True,'ideal':ideal.tolist(),'nadir':nadir.tolist(),'rows':serial(rows),'wall_seconds':time.perf_counter()-clock,'source_sha256':sha(__file__),'evolution_sha256':sha(TASK/'src/evolution.py'),'independent_scalar_final_fitness_check':'PASS','checks':'Same physical inputs/candidate graph; every final gene scalar-decoded and summed; allKM pairs feasible, unique, scalar objective sum matches. Canonical front/HV standard existing implementation; independent HV computation in separate audit.'}
 (out/'metrics.json').write_text(json.dumps(result,indent=2));print('wall',result['wall_seconds'])
if __name__=='__main__':main()
