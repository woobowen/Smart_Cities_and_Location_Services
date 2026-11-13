"""Independent event-ledger reference (does not import simulator or producer).
Rebuild order status, vehicle occupancy, physical distances and window fares.
"""
from pathlib import Path
import collections,hashlib,json,math
import numpy as np
import pandas as pd
TASK=Path(__file__).resolve().parents[1]
OUT=TASK/'results/teacher_submission_20261113'
EVIDENCE=TASK/'evidence/teacher_submission_20261113/independent'
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def close(a,b):assert math.isclose(float(a),float(b),rel_tol=1e-10,abs_tol=1e-7),(a,b)
def main():
    c=json.loads((OUT/'contract.json').read_text())['config'];T=(c['end']-c['start'])//c['step_min'];kmstep=c['speed']*c['step_min']/60
    rows=pd.read_csv(OUT/'instances.csv');w=pd.read_csv(OUT/'private/instance_windows.csv')
    refs=json.loads((OUT/'private/references.json').read_text());maximum=0.;events=0;checks=0
    for ref in refs:
        r=rows[(rows.fleet==ref['fleet'])&(rows.seed==ref['seed'])&(rows.period==ref['period'])&(rows.policy==ref['policy'])].iloc[0]
        ep=TASK/ref['episode'];trp=TASK/ref['trace'];assert sha(ep)==ref['episode_sha256'];assert sha(trp)==ref['trace_sha256']
        with np.load(ep) as z:o={k:z[k] for k in z.files}
        tr=json.loads(trp.read_text());a=tr['assignments'];assert not tr['movements']
        assert len({e['order'] for e in a})==len(a)
        bytime=collections.defaultdict(list)
        for e in a:bytime[e['t']].append(e)
        free=[0]*ref['fleet'];pos=[list(p) for p in o['drivers']];dest=[list(p) for p in o['drivers']]
        waiting=set();served=set();canceled=set();fares=[];complete=[]
        for t in range(T):
            for d in range(ref['fleet']):
                if free[d]<=t:pos[d]=dest[d].copy()
            waiting.update(int(j) for j in np.flatnonzero(o['step']==t))
            expired={j for j in waiting if t-int(o['step'][j])>c['patience']};waiting-=expired;canceled|=expired
            available=sum(f<=t for f in free)
            used=set()
            for e in bytime[t]:
                d,j=e['driver'],e['order'];assert j in waiting and d not in used and free[d]<=t
                assert t%(ref['period']//10)==0
                pickup=sum(abs(float(pos[d][k])-float(o['oxy'][j][k])) for k in range(2))
                trip=sum(abs(float(o['oxy'][j][k])-float(o['dxy'][j][k])) for k in range(2))
                fare=5+2*trip;duration=max(1,math.ceil((pickup+trip)/kmstep))
                close(pickup,e['pickup']);close(trip,e['trip']);close(fare,e['fare']);assert pickup<=c['radius']+1e-10
                assert e['release']==t+duration
                for k in range(2):close(pos[d][k],e['origin'][k]);close(o['dxy'][j][k],e['destination'][k])
                free[d]=e['release'];dest[d]=list(o['dxy'][j]);waiting.remove(j);served.add(j);used.add(d)
                fares.append(fare)
                if free[d]<=T:complete.append(fare)
            s=tr['steps'][t];assert s['t']==t and s['accepted']==len(bytime[t])
            assert s['available']==available and s['waiting']==len(waiting)
            error=abs(math.fsum(fares)-s['revenue']);maximum=max(maximum,error);close(math.fsum(fares),s['revenue'])
            checks+=1
        assert served.isdisjoint(canceled) and served.isdisjoint(waiting) and canceled.isdisjoint(waiting)
        assert len(served)+len(canceled)+len(waiting)==len(o['step'])
        assert len(served)==r.served and len(complete)==r.completed and len(canceled)==r.canceled
        assert len(waiting)==r.horizon_unassigned and len(served)-len(complete)==r.outstanding
        close(math.fsum(complete),r.completed_revenue);close(math.fsum(fares),r.revenue);close(len(served)/len(o['step']),r.answer_rate)
        assert free==tr['final_free_at']
        local=w[(w.fleet==ref['fleet'])&(w.seed==ref['seed'])&(w.period==ref['period'])&(w.policy==ref['policy'])]
        for width,g in local.groupby('width_min'):
            sums=[]
            for wr in g.itertuples():
                # Event-time half-open bins; production uses cumulative endpoint subtraction.
                ev=[e for e in a if wr.start_min<=c['start']+10*e['t']<wr.end_min]
                value=math.fsum(e['fare'] for e in ev);close(value,wr.revenue);assert len(ev)==wr.served
                assert wr.arrivals==sum(wr.start_min<=c['start']+10*int(t)<wr.end_min for t in o['step'])
                sums.append(value)
            close(math.fsum(sums),r.revenue)
        events+=len(a)
        assert sha(TASK/ref['model'])==r.model_sha256
    assert (rows.groupby(['fleet','seed','period']).input_sha256.nunique()==1).all()
    assert (rows.groupby(['fleet','seed','period']).episode_sha256.nunique()==1).all()
    # Reproduce every public aggregate from independently verified event windows.
    for f in ['windows.csv','paired_windows.csv']:
        tab=pd.read_csv(OUT/f)
        for row in tab.to_dict('records'):
            x=w.copy()
            for k in ['cohort','fleet','period','width_min','start_min','end_min']:
                x=x[x[k]==row[k]]
            if f=='windows.csv':
                x=x[x.policy==row['policy']];close(x.revenue.mean(),row['revenue_mean']);close(x.revenue.std(ddof=1),row['revenue_sd'])
            else:
                p=x.pivot(index='seed',columns='policy',values='revenue');v=p.qkm-p.km
                close(v.mean(),row['q_minus_k_mean']);close(v.std(ddof=1),row['q_minus_k_sd']);close((v < -1e-7).mean(),row['q_minus_k_negative_fraction'])
                close((p.greedy-p.km).mean(),row['g_minus_k_mean'])
            assert x.seed.nunique()==row['n']
    EVIDENCE.mkdir(parents=True,exist_ok=True)
    result=dict(status='PASS_IN_EXECUTED_SCOPE',method='Independent event-time summation and vehicle/order state reconstruction; no producer/simulator imports',
        policy_runs=len(refs),assignments=events,checked_steps=checks,max_fsum_vs_cumulative_error=maximum,
        checks=['shared input hash','half-open bins','day/window conservation','no duplicate orders','physical pickup/duration/fare','vehicle busy/release/positions','cancel/pending/completion partition','all public paired aggregates','model file hash'],
        limitation='Reference program executed by parent author in separate implementation; child execution tools unavailable. No claim of independent agent tool execution, full model retraining, or optimality validation.',
        source_sha256=sha(__file__),instances_sha256=sha(OUT/'instances.csv'),private_reference_manifest_sha256=sha(OUT/'private/references.json'))
    (EVIDENCE/'event_ledger_audit.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2))
if __name__=='__main__':main()
