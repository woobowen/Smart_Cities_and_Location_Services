"""Public offline exercises. No course inputs or prior run needed."""
import io
import json
import math
import tempfile
from pathlib import Path
import sys
from zipfile import ZipFile

import numpy as np

import compare
import main as m
import run
import seal


def test():
    log = {}
    def ok(key,condition,detail=True):
        if not condition:
            raise AssertionError(key)
        log[key] = dict(expected='accept',actual='accept',detail=detail)
    def rejects(key,fn,*args):
        try:
            fn(*args)
        except (ValueError,TypeError) as e:
            log[key] = dict(expected='reject',actual='reject',reason=str(e))
            if isinstance(e,compare.ExactError):
                log[key]['error'] = e.detail
        else:
            raise AssertionError(key)
    for n in ['../a','/a','a\\b','FILE']:
        with ZipFile(io.BytesIO(),'w') as z:
            z.writestr('file','x')
            z.writestr(n,'y')
            rejects('ZIP '+n,seal.safe,z)
    a = np.array([[1,4],[5,2]])
    # Both directions have sum 6; only the content check can tell.
    def identity(x,y):
        m.check(seal.fingerprint(x)==seal.fingerprint(y),'identity')
    rejects('direction equal sums',identity,a,a[:,::-1])
    ids = np.array([110,9])
    rejects('station order',identity,ids,ids[::-1])
    rejects('clock +8',identity,np.arange(34),np.arange(34)+16)
    rejects('changed mask',identity,np.array([1,0]),np.array([0,1]))
    with tempfile.TemporaryDirectory() as td:
        path = Path(td)/'controlled'
        path.write_bytes(b'old')
        pin = run.sha(path)
        path.write_bytes(b'new')
        rejects('view parent',run.check_view,path,pin)
        link = path.with_suffix('.link')
        link.symlink_to(path)
        rejects('view symlink',run.check_view,link,run.sha(path))
    x = np.array([0.,2,8,10,4,6])
    flag = np.array([1,1,1,1,0,0])
    s = m.statistics(x,flag,[0])
    ok('mean vs median',s.tolist()==[[5,5],[5,20/3],[5,5]],s.tolist())
    x[3] = 30
    ok('outlier',m.statistics(x,flag,[0])[:,1].tolist()==[10,40/3,5])
    ok('type fallback',m.statistics(x,flag*0,[0])[0,1]==x.mean())
    rejects('all empty',m.statistics,x,flag,range(6))
    base = np.arange(3*2*22*2,dtype='d').reshape(3,2,22,2)
    lag = np.arange(44,dtype=float).reshape(22,2)
    lag[0,1] = np.nan
    def request(d=93,past=86,z=lag,order=ids,stats=base):
        return m.predict(order,stats,np.array(1),np.array(d),np.array(past),z)
    sample = request()
    ok('zero vs fallback HA86',sample['pred'][3,0,0].tolist()==[0,45] and
       sample['fallback'][0,0].tolist()==[False,True] and sample['source'][0,0,1]==86)
    ok('station permutation',np.array_equal(request(z=lag[:,::-1],order=ids[::-1],
       stats=base[...,::-1])['pred'][...,::-1],sample['pred']))
    ok('first',request(86,79)['keys'][0,0,0].tolist()==[86,12,1,110])
    ok('last',request(97,90)['keys'][-1,-1,-1].tolist()==[97,28,6,9])
    ok('same slot different keys',np.array_equal(sample['pred'][:,0,1],sample['pred'][:,1,0])
       and not np.array_equal(sample['keys'][0,1],sample['keys'][1,0]))
    rejects('D98',request,98,91)
    rejects('current history',request,93,93)
    rejects('nearest day',request,93,85)
    keys = sample['keys'][None]
    pred = sample['pred'][None]
    ref = m.align(keys,pred,keys)
    ok('shuffle',np.array_equal(ref,m.align(keys[:,::-1],pred[:,:,::-1],keys)))
    rejects('values only',compare.exact,ref,m.align(keys,pred[:,:,::-1],keys),'binding')
    for j,bad in [(0,98),(1,11),(1,29),(2,0),(2,7),(3,1)]:
        k = keys.copy()
        k[0,0,0,0,j] = bad
        rejects('foreign '+str((j,bad)),m.align,k,pred,keys)
    rejects('fractional',m.align,keys.astype(float)+.5,pred,keys)
    k = keys.copy()
    k[:,1] = k[:,0]
    rejects('duplicate',m.align,k,pred,keys)
    rejects('missing',m.align,keys[:,:-1],pred[:,:,:-1],keys)
    rejects('extra',m.align,np.repeat(keys,2,0),np.repeat(pred,2,0),keys)
    for v in (np.nan,np.inf,-np.inf):
        rejects(str(v),m.align,keys,pred*0+v,keys)
    def metrics(y,p):
        return m.measure(np.array(y),np.array(p))
    res = metrics([0,4,5,3],[-3,0,5,7])
    ok('clip',res==[4,8,32,12,1,1,0,2,math.sqrt(8),2/3],res)
    res = metrics([0,0],[0,2])
    ok('zero denominator',res[7:]==[1,math.sqrt(2),None] and res[1]==2,res)
    ok('empty',metrics([],[])[7:]==[None]*3)
    ok('weight reversal',metrics([0]*10,[2]+[0]*9)[7]==.2<.6<(2+0)/2)
    err = [.7]*6+[2.2]
    mae,rmse = metrics([0]*7,err)[7:9]
    loo = [metrics([0]*6,err[:i]+err[i+1:])[7] for i in range(7)]
    ok('RMSE veto',mae<1 and max(loo)<1<rmse and
       not m.qualified(1-mae,[1-max(loo)]*12,[1-rmse]+[0]*4),[mae,rmse,min(loo),max(loo)])
    ok('strict guards',m.qualified(2e-9,[1]*12,[-1e-9]*5) and
       not m.qualified(1e-9,[1]*12,[0]*5) and not m.qualified(1,[1]*12,[None]*5) and
       not m.qualified(1,[0]+[1]*11,[0]*5))
    ok('lowest HA80 excluded',m.choose(dict(HA80=0,HA86=3,MED86=1,WEEK7=2))=='MED86')
    rejects('diagnostic alone',m.choose,dict(HA80=0))
    ok('tie',m.choose(dict(HA86=1+1.5e-9,MED86=1+.75e-9,WEEK7=1))=='MED86')
    masks = np.array([[0,0,0,0],[1,0,0,0],[0,0,0,1],[0,0,1,1]])
    ok('overlap',[int(masks.sum()) for masks in m.scenarios(masks).values()]==[1,2,2,1,2])
    ok('equal thresholds', not seal.mark(np.ones((1,2,4)),[1]*4,np.ones(1)).any())
    k = m.registry(range(86,98),ids)
    sel = dict(m.groups(k,np.zeros((12,17,6,4)),ids))
    for key,total,n in [('drop',12,11),('week',6,5)]:
        sets = [v for g,v in sel.items() if g.startswith(key) and g.endswith('/all')]
        ok(key,len(sets)==total and all(q.sum()==n*102 for q in sets) and
           len(set(q.tobytes() for q in sets))==total)
    def blocks(days,events):
        groups = []
        for day in sorted(set(days)&set(events)):
            if not groups or groups[-1][-1]+1!=day:
                groups.append([])
            groups[-1].append(day)
        return [sorted(set(days)-set(g)) for g in groups]
    ok('synthetic event blocks',blocks(range(5),[-1,0,1,1,3,5])==[[2,3,4],[0,1,2,4]]
       and blocks([0],[0,0,1])==[[]])
    return log


def sandbox():
    # Two actual namespaces per step, with withheld labels changed on the host.
    ids = np.arange(302)+101
    x = np.arange(86*22*302,dtype='i8').reshape(86,22,302)%11
    train = dict(ids=ids,flow=x.astype('f4'),work=(np.arange(86)<60).astype('i1'))
    host = np.zeros((123,22,302),'f4')
    host[:86] = train['flow']
    checks = []
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        def execute(d):
            stats,_,proof = run.launch(root,'train',run.HERE/'main.py',train)
            fields = dict(ids=ids,**stats,lag=host[d-7],d=np.array(d),past=np.array(d-7),work=np.int8(1))
            result,_,audit = run.launch(root,'predict',run.HERE/'main.py',fields)
            checks.append([proof['read_only'],audit['absent'],proof['outputs']['stats']])
            return result['pred']
        np.savez(root/'truth.npz',validation=host[86:98],sealed=host[98:],weather=host*2,legacy=host*3)
        first,later = execute(86),execute(93)
        host[86:] = 177
        np.savez(root/'truth.npz',validation=host[86:98],sealed=host[98:],weather=host*2,legacy=host*3)
        same,changed = execute(86),execute(93)
        m.check(np.array_equal(first,same) and np.array_equal(later[:3],changed[:3]) and
                (changed[3]!=later[3]).all() and len({p[2][-1] for p in checks})==1,'isolation')
    return dict(checks=checks,current_changed=0,legal_lag_changed=int((changed[3]!=later[3]).sum()))


if __name__=='__main__':
    result = test()
    if '--sandbox' in sys.argv:
        result['sandbox'] = sandbox()
    print(json.dumps(result,allow_nan=False,indent=2))
