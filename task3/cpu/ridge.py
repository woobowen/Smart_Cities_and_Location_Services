"""One shared six-output residual ridge. No validation targets in this module."""
import math
import numpy as np

LOW = (3,7,8,46,57,58)
LAMBDA = .001

def require(ok, why):
    if not ok:
        raise ValueError(why)

def validate(x):
    require(set(x)=={'ids','days','flow','work','axes'},'training fields')
    f,w,ids = x['flow'],x['work'],x['ids']
    require(ids.ndim==1 and ids.dtype.kind=='i' and len(np.unique(ids))==len(ids),'station axis')
    require(f.shape==(86,34,len(ids),2) and x['axes'].tolist()==['in','out'],'flow axes')
    require(np.array_equal(x['days'],np.arange(86)) and w.shape==(86,) and
            np.isin(w,[0,1]).all() and w.sum()==60 and w[list(LOW)].all(),'calendar')
    require(np.isfinite(f).all() and (f>=0).all() and (f==np.floor(f)).all(),'counts')
    return f.astype('d'),w

def calendar(d,e,kind):
    a=np.arange(e,e+6)*2*np.pi/34
    b=(d%7)*2*np.pi/7
    return np.stack(np.broadcast_arrays(float(kind),np.sin(a),np.cos(a),np.sin(b),np.cos(b)),1).ravel()

def prior(sums,n,total,days,own,mu,sd):
    if n>1:
        return ((sums-own)/(n-1)-mu)/sd
    if days>1:
        return ((total-own)/(days-1)-mu)/sd
    return np.zeros_like(own)

def setup(x):
    f,w=validate(x)
    mu=f.mean((0,1,2)).astype('f').astype('d')
    sd=np.maximum(f.std((0,1,2)),1.e-6).astype('f').astype('d')
    y=f[...,1]
    sums=np.stack([y[w==k].sum(0) for k in (0,1)])
    counts=np.bincount(w.astype(int))
    return f,w,mu,sd,sums,counts

def features(history,cal,ha,mu,sd):
    require(history.shape==(12,len(ha),2) and ha.shape[1:]==(6,) and cal.shape==(30,),'history')
    lag=((history[::-1]-mu)/sd).transpose(1,0,2).reshape(len(ha),24)
    return np.column_stack([lag,np.broadcast_to(cal,(len(ha),30)),ha])

def blocks(inputs):
    f,w,mu,sd,sums,counts=inputs
    for d,k in enumerate(w.astype(int)):
        y=f[d,...,1]
        base=prior(sums[k],counts[k],sums.sum(0),len(f),y,mu[1],sd[1])
        rows=[]
        for e in range(12,29):
            ha=base[e:e+6].T
            a=features(f[d,e-12:e],calendar(d,e,k),ha,mu,sd)
            r=(y[e:e+6].T-mu[1])/sd[1]-ha
            rows.append(np.column_stack([a,r]))
        yield np.concatenate(rows)

def moments(chunks):
    # Parallel variance identity, merged in increasing service-day order.
    n=0
    mean=np.zeros(66)
    gram=np.zeros((66,66))
    for x in chunks:
        m=len(x)
        shift=x.mean(0)-mean
        centered=x-(mean+shift)
        gram+=centered.T@centered+np.outer(shift,shift)*(n*m/(n+m))
        mean+=shift*(m/(n+m))
        n+=m
    return n,mean,gram

def solve(n,mean,gram):
    lhs=gram[:60,:60]/n+np.eye(60)*LAMBDA
    rhs=gram[:60,60:]/n
    coef=np.linalg.solve(lhs,rhs)
    intercept=mean[60:]-mean[:60]@coef
    error=float(abs(lhs@coef-rhs).max())
    require(np.isfinite(intercept).all() and error<1e-9,'linear solve')
    return coef,intercept,float(np.linalg.cond(lhs)),error

def train(x):
    inputs=setup(x)
    _,_,mu,sd,sums,counts=inputs
    n,mean,gram=moments(blocks(inputs))
    coef,b,cond,resid=solve(n,mean,gram)
    stats=(sums/counts[:,None,None]-mu[1])/sd[1]
    model=dict(mu=mu,sd=sd,coef=coef,b=b,ha=stats,ids=x['ids'])
    return model,dict(mean=mean,gram=gram),dict(n=n,p=60,outputs=6,condition=cond,
        residual=resid,loo_support=(counts-1).tolist(),fallback=0,precision='float64/scales-f32',
        columns='lag1..12(in,out), h1..6(work,sin34,cos34,sin7,cos7), HA1..6',
        device='cpu',**{'lambda':LAMBDA})

def predict(x,m):
    require(set(x)=={'ids','flow','work','d','e','slots','axes'},'prediction fields')
    require(all(x[k].shape==() and x[k].dtype.kind in 'iu' for k in ('d','e','work')),'integer calendar')
    f=x['flow']
    require(np.isfinite(f).all() and (f>=0).all() and (f==np.floor(f)).all(),'invalid history')
    d,e,k=map(lambda a:int(x[a]),('d','e','work'))
    require(x['axes'].tolist()==['in','out'] and np.array_equal(x['ids'],m['ids']),'axis mismatch')
    require(86<=d<98 and k in (0,1) and 12<=e<=28 and
            np.array_equal(x['slots'],np.arange(e-12,e)),'cutoff')
    ha=m['ha'][k,e:e+6].T
    a=features(x['flow'],calendar(d,e,k),ha,m['mu'],m['sd'])
    raw=((a@m['coef']+m['b']+ha)*m['sd'][1]+m['mu'][1]).T
    require(np.isfinite(raw).all(),'nonfinite')
    keys=np.stack(np.broadcast_arrays(d,e,np.arange(1,7)[:,None],x['ids']),-1)
    return dict(keys=keys,raw=raw,pred=np.maximum(0.,raw))
