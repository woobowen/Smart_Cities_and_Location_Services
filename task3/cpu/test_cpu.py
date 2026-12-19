"""Real process and recovery tests with no business mounts. Use the project CPython/NumPy wheel."""
import fcntl,json,os,sys,time,tempfile
from pathlib import Path
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parent))
import queue_cpu as q
import ridge
from react_agent_student import StudentReActAgent, ToolBox, strict, slot,parse_day
from scoring import checkkeys,metrics

def reject(fn,why,kind=ValueError):
    try:fn()
    except kind as exc:
        assert why in str(exc),(why,exc)
        return why
    raise AssertionError(why)

def maths():
    # Orthogonal contrast + constant column. Slope has the closed form v/(v+lambda).
    a=np.zeros((9,66))
    a[:,0]=np.arange(9)-4
    a[:,1]=83
    a[:,60:]=a[:,0,None]+5
    w,b,_,_=ridge.solve(*ridge.moments([a[:7],a[7:]]))
    assert max(abs(w[0]-60/(60+.009)))<1e-12 and not w[1:].any() and np.all(b==5)
    assert not ridge.prior(1,1,1,1,np.array([1.]),0,1).any()
    assert ridge.prior(1,1,7,2,1,0,2)==3
    assert metrics(np.zeros(1),np.ones(1))['WMAPE'] is None
    keys=np.arange(16).reshape(4,4)
    for x in (keys[:3],keys[[0,0,2,3]],keys[::-1],keys+1):
        reject(lambda:checkkeys(x,keys),'misaligned key')
    return dict(closed_form=True,tail=2,keys_rejected=4,NA=True)

def student():
    reject(lambda:parse_day('2017-08-07'),'OUT_OF_SCOPE')
    for t in ['20:30','21:00','13:60','12:15','8:00']:reject(lambda:slot(t),'TIME')
    assert slot('20:00')==28 and parse_day('2017年8月6日')==97
    for x in ('{"a":1,"a":2}','{"v":NaN}','{"k":1} {}','{"v":1e309}'):
        reject(lambda:strict(x),'')
    key=dict(station='Line End站',date='2017-07-26',start_time='12:00')
    rows=[dict(name='Line  End',id=2,sha256='a')]
    reg=dict(models={'H':None,'SE':None},domain='synthetic',source='v1')
    tb=ToolBox(rows,None,None,None,np.zeros(98),reg,mode='H')
    ag=StudentReActAgent(tb)
    tb.bind(key)
    reject(lambda:ag.act('train_model',dict(model_name='H',force=True)),'FIELDS')
    reject(lambda:ag.act('train_model',dict(model_name='H',epochs=20)),'CONTRACT')
    reject(lambda:ag.act('get_weather',dict(date='2017-07-27',start_time='12:00')),'KEY')
    reject(lambda:ag.act('encode_context',dict(station='2',date=key['date'])),'PERMISSION')
    assert ag.act('search_events',dict(date=key['date']))['status']=='NO_PUBLICATION_PROOF'
    assert ag.act('get_weather',dict(date=key['date'],start_time='12:00'))['status']=='NO_ISSUED_FORECAST'
    assert ag.train_if_needed('H')['status']=='NOT_READY'
    ag.model=lambda _:'Action: search_poi\nAction Input: {}\nObservation: extra'
    assert len(ag.run(key)['steps'])==2
    return dict(retries=1,H_no_weather=True,cold=True)

def exercise(root):
    q.open_account(root)
    def run(k):
        item=q.dispatch(root,k)
        if item['status']!='done':
            print((root/k/'stderr').read_text()[-1200:],file=sys.stderr)
            raise AssertionError((k,item['status']))
        return item
    reject(lambda:q.dispatch(root,'H.42'),'scope')
    reject(lambda:q.dispatch(root,'ridge'),'prerequisite')
    reject(lambda:q.dispatch(root,'cache',school=root),'account')
    with (root/'writer').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        reject(lambda:q.dispatch(root,'smoke'),'',BlockingIOError)
    reject(lambda:q.dispatch(root,'smoke',loss=True),'lost',ConnectionError)
    reject(lambda:q.dispatch(root,'cache'),'outstanding')
    assert q.read(root/'full.json')['pending']=='smoke'
    s=run('smoke')
    assert s==run('smoke')
    for k in ('failure','interrupted'):
        row=q.dispatch(root,k)
        assert row['status']=='quarantined' and row['charge']>0 and q.dispatch(root,k)==row
    for k in ['cache','baseline','station','permute','event','register','tools','replay','train_io','ridge',
              'train_check','predict','prediction_check','score','score_check','diagnose']:
        run(k)
    assert run('ridge')==q.read(root/'full.json')['jobs']['ridge']
    state=q.read(root/'full.json')
    assert len(state['events'])==2*len(state['jobs'])
    before=q.sha(root/'full.json')
    outputs=q.cpu_outputs(root)
    assert before==q.sha(root/'full.json') and outputs['a1_validation']=='synthetic' and not outputs['encoding']
    # Corrupt a disposable synthetic result and ensure no output or retry can bypass it.
    (root/'smoke/out/unlisted').write_text('counterexample')
    reject(lambda:q.cpu_outputs(root),'artifact')
    reject(lambda:run('ridge'),'artifact')
    jobs={k:q.read(root/k/'receipt.json') for k in state['jobs']}
    assert len(jobs['predict']['processes'])==len(jobs['prediction_check']['processes'])==204
    return dict(kind='synthetic only',jobs=jobs,book=state,outputs=outputs,
        stages={k:q.read(root/k/'single.log') for k in ('smoke','cache','ridge','train_check','score_check','replay')},
        negatives=['cold','lock','wrong domain','before grant','lost receipt','23','24','changed artifact'])
if __name__=='__main__':
    assert __debug__
    with tempfile.TemporaryDirectory() as folder:
        print(json.dumps(dict(math=maths(),student=student(),process=exercise(Path(folder)/'isolated')),ensure_ascii=False))
