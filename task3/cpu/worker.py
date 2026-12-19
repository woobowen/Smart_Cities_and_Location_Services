"""Role entry inside a minimal, offline Bubblewrap namespace."""
import os,sys,json,resource,time
from pathlib import Path
sys.path.insert(0,'/src')
sys.path.insert(0,'/deps')
import numpy as np
import ridge,views

OUT=Path('/out')
def load(name):
    with np.load('/'+name,allow_pickle=False) as x:
        return dict(x)

def run(role,real,key):
    if role=='failure':
        raise SystemExit(23)
    if role=='interrupted':
        os._exit(24)
    if role=='smoke':
        np.save(OUT/'proof.npy',np.arange(13)**2)
        return dict(sum=650)
    if role=='cache':
        return views.custody(OUT) if real else views.synthetic(OUT)
    if role=='train_io':
        start=time.monotonic()
        x=load('train')
        t=time.monotonic()
        f,w,mu,sd,sums,counts=ridge.setup(x)
        y=f[...,1]
        clean=(w==1)&~np.isin(np.arange(86),ridge.LOW)
        delta=y[clean].mean(0)-sums[1]/counts[1]
        days=y.sum((1,2))
        doc=dict(n_days=len(y),nonzero_low_days=int((days[list(ridge.LOW)]>0).sum()),
             total_train_slots=len(w)*34*len(x['ids']),mean_support=counts.tolist(),
             min_support_loo=(counts-1).tolist(),work_bins_changed=int(np.count_nonzero(delta[12:])),
             raised=int((delta[12:]>0).sum()),ratio=float(sums[1,12:].sum()/counts[1]/y[clean,12:].mean(0).sum()),
             low_training_indices=list(ridge.LOW),rest_bins_changed=0,days_median=float(np.median(days)),
             load_s=t-start,load_Bps=os.stat('/train').st_size/(t-start))
        first=next(ridge.blocks((f,w,mu,sd,sums,counts)))
        np.save(OUT/'chunk.npy',first)
        with (OUT/'chunk.npy').open('rb') as stream:
            require(np.array_equal(first,np.load(stream)),'round trip')
        return doc|dict(block_rows=len(first),tail_rows=len(first)%64,write_read_seconds=time.monotonic()-t)
    if role=='ridge':
        model,mom,result=ridge.train(load('train'))
        np.savez(OUT/'model.npz',**model)
        np.savez(OUT/'moments.npz',**mom)
        return result
    if role=='predict':
        raw=ridge.predict(load('view'),load('model'))
        d,e=raw['keys'][0,0,:2]
        require(f'{d}-{e}'==key,'origin')
        np.savez(OUT/(key+'.npz'),**raw)
        return dict(origin=key,n=raw['raw'].size)
    if role in ('score','baseline','diagnose'):
        import scoring
        if role=='score':return scoring.score(OUT,real)
        if role=='baseline':return scoring.baseline(OUT)
        return scoring.diagnostics(OUT)
    if role in ('train_check','prediction_check','score_check'):
        import independent
        return {'train_check':independent.train_check,'prediction_check':independent.prediction_check,
                'score_check':independent.score_check}[role]()
    if role in ('station','permute','event'):
        import facts
        return {'station':facts.station,'permute':facts.permute,'event':facts.event}[role](OUT)
    if role in ('register','tools','replay'):
        import react_agent_student as student
        return student.component(role,OUT,real)
    raise ValueError(role)

require=ridge.require
if __name__=='__main__':
    role,domain,key,*names=sys.argv[1:]
    require(os.environ['CUDA_VISIBLE_DEVICES']=='' and os.environ['OPENBLAS_NUM_THREADS']=='1','CPU only')
    require(not set(['home','proc','sys','dev','runs','sealed','tmp'])&set(os.listdir('/')),'unexpected mount')
    for p in ['/sealed','/runs','/teacher.zip','/truth','/original','/ledger','/train','/weather']:
        if p[1:] not in names:
            require(not os.path.exists(p),'sibling access')
    result=run(role,domain=='school',key)
    print(json.dumps(dict(role=role,domain=domain,key=key,mounts=names,isolated=True,
             result=result,numpy=np.__version__,rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss*1024),
             allow_nan=False,ensure_ascii=False))
