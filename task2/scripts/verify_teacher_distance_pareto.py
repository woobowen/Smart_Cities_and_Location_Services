"""Independent scalar chromosome/edge decode, KM solve and 2D box-union HV.
No imports from evolution.py or front_metrics.py.
"""
from pathlib import Path
import json,hashlib
import numpy as np
from scipy.optimize import linear_sum_assignment
TASK=Path(__file__).resolve().parents[1]
def main():
 p=TASK/'results/teacher_submission_20261113/distance_pareto';m=json.loads((p/'metrics.json').read_text());private=p.parent/'private/distance_pareto'
 with np.load(TASK/'results/evolution/batches/inner_hour18_batchseed2024.npz') as z:b={k:z[k] for k in z.files}
 distances=np.abs(b['o_xy']-b['d_xy']).sum(1);P=b['pickup'];candidates=[];checked=0;hv_error=0
 for j in range(80):
  ids=sorted(range(40),key=lambda i:(P[i,j],i));candidates.append([i for i in ids if P[i,j]<=3][:6])
 def scalar(g):
  used=set();pairs=[]
  for j,value in enumerate(g):
   assert int(value)==value and 0<=value<=6
   c=candidates[j]
   if value==0 or not c:continue
   for k in range(len(c)):
    driver=c[(int(value)-1+k)%len(c)]
    if driver not in used:used.add(driver);pairs.append((driver,j));break
  return [-sum(float(distances[j]) for i,j in pairs),sum(float(P[i,j]) for i,j in pairs)]
 def front(F):
  F=np.unique(np.round(np.array(F),10),axis=0);return F[~((F[:,None]<=F[None]).all(2)&(F[:,None]<F[None]).any(2)).any(0)]
 for r in m['rows']:
  if r['algorithm']=='weighted_km':
   raw=json.loads((private/'weighted_km.json').read_text());F=[]
   feas=np.zeros_like(P,dtype=bool)
   for j,ids in enumerate(candidates):feas[ids,j]=True
   for q in raw:
    pairs=q['pairs'];assert len({i for i,j in pairs})==len(pairs)==len({j for i,j in pairs})
    assert all(i in candidates[j] for i,j in pairs)
    expected=[-sum(float(distances[j]) for i,j in pairs),sum(float(P[i,j]) for i,j in pairs)];assert np.allclose(expected,q['F'],atol=1e-7);F.append(expected)
    W=np.where(feas,distances[None]-q['lam']*P,0);W=np.maximum(W,0);ii,jj=linear_sum_assignment(-W)
    assert np.isclose(W[ii,jj].sum(),-q['F'][0]-q['lam']*q['F'][1],atol=1e-7);checked+=1
  else:
   raw=json.loads((private/f"{r['algorithm']}_s{r['seed']}.json").read_text());F=[]
   for g,f in zip(raw['genes'],raw['F']):
    value=scalar(g);assert np.allclose(value,f,atol=1e-7);F.append(value);checked+=1
  f=front(F);assert np.array_equal(f,front(r['front']))
  norm=(f-np.array(m['ideal']))/(np.array(m['nadir'])-m['ideal']);ref=np.array([1.1,1.1]);norm=norm[(norm<ref).all(1)]
  # Coordinate-compressed union of dominated rectangles, different from production sweep.
  xs=np.unique(np.r_[norm[:,0],ref[0]]);ys=np.unique(np.r_[norm[:,1],ref[1]]);area=0.
  for xa,xb in zip(xs[:-1],xs[1:]):
   for ya,yb in zip(ys[:-1],ys[1:]):
    if np.any((norm[:,0]<=xa)&(norm[:,1]<=ya)):area+=(xb-xa)*(yb-ya)
  err=abs(area-r['metrics']['HV']);assert err<1e-8;hv_error=max(hv_error,err)
 out=TASK/'evidence/teacher_submission_20261113/independent/distance_pareto_audit.json'
 result={'status':'PASS_IN_EXECUTED_SCOPE','objects':len(m['rows']),'scalar_solutions':checked,'max_HV_error':hv_error,'methods':['independent candidate graph and scalar chromosome decoding','independent scipy KM weighted optimum','coordinate compressed rectangle union HV'],'limitation':'Parent-executed independent calculation method; no subagent tool execution or all-history recheck','metrics_sha256':hashlib.sha256((p/'metrics.json').read_bytes()).hexdigest()}
 out.write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2))
if __name__=='__main__':main()
