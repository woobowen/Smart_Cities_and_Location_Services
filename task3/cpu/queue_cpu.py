"""Serial, one-shot CPU subjobs of full. Start only from an admitted private release.
A controller crash without a supervisor receipt leaves the reservation unresolved.
There is no automatic retry, no dispatch from a query and no second fit namespace.
"""
import os,sys,fcntl,subprocess,hashlib,json,time,resource,math,shutil
from datetime import datetime,timezone
from pathlib import Path
import numpy as np
from ridge import require

HERE=Path(__file__).resolve().parent
FULL='SC-LAB3-R154-CPU-full'
GIB=2**30
CEILING=48*3600
# The three unmeasured branches are separately protected. No full-tier certification.
PROTECT={'closing':25920,'B':43200,'A_later':64800,'G3':11040,'calibration':1800}
PARENTS={'cache':(), 'baseline':('cache',),'train_io':('cache',),
         'ridge':('baseline','train_io'),'train_check':('ridge',),'predict':('train_check',),
         'prediction_check':('predict',),'score':('prediction_check','baseline'),
         'score_check':('score',),'diagnose':('score_check',),'station':('cache',),
         'permute':('station',),'event':('cache',),'register':('cache',),
         'tools':('station','event','register'),'replay':('tools',)}
ORIGINS=[f'{d}-{e}' for d in range(86,98) for e in range(12,29)]
ISSUES={'smoke','failure','interrupted'}
def now():
    return datetime.now(timezone.utc).isoformat()
def sha(p):
    with p.open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()
def canonical(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,separators=(',',':'),ensure_ascii=False,
                                     allow_nan=False).encode()).hexdigest()
def read(p):return json.loads(p.read_bytes())
def syncdir(p):
    fd=os.open(p,os.O_RDONLY|os.O_DIRECTORY)
    try:os.fsync(fd)
    finally:os.close(fd)
def save(p,x):
    tmp=p.with_name(p.name+'.'+str(time.monotonic_ns()))
    with tmp.open('x') as f:
        json.dump(x,f,allow_nan=False,ensure_ascii=False,sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp,p)
    syncdir(p.parent)
def inventory(folder):
    got={}
    for p in folder.rglob('*'):
        require(not p.is_symlink(),'link')
        if p.is_file():got[str(p.relative_to(folder))]=sha(p)
    return got
def disk(folder):
    return sum(p.stat().st_blocks*512 for p in folder.rglob('*'))
def code():
    return canonical(inventory(HERE.parent))
def plan(role,root,key,school):
    a=root/'cache'/'out'
    product=lambda name:root/name/'out'
    inputs={}
    if role=='cache' and school:inputs={'original':school/'controlled/INPUT'}
    if role in ('baseline','score_check'):
        ref=school/'controlled/runs/frozen-r1' if school else a
        locks=read(HERE.parent/'evidence/full/locks.json')
        for item in (['main','reference'] if role=='baseline' else ['reference']):
            p=ref/(item+'.npz')
            if school:require(sha(p)==locks[item],'R1 private lock')
            inputs[item]=p
    if role in ('ridge','train_io','train_check'):inputs['train']=a/'train.npz'
    if role in ('predict','prediction_check','train_check'):inputs['model']=product('ridge')/'model.npz'
    if role in ('predict','prediction_check'):inputs['view']=a/'history'/(key+'.npz')
    if role=='prediction_check':inputs['pred']=product('predict')/(key+'.npz')
    if role in ('score','score_check'):inputs['predictions']=product('predict')
    if role=='score':
        inputs.update(truth=a/'truth.npz',base=product('baseline')/'base.npz')
        if school:inputs['frozen']=HERE.parent/'evidence/full/scores.csv'
    if role in ('score','score_check') and (product('event')/'blocks.json').is_file():
        inputs['blocks']=product('event')/'blocks.json'
    if role=='score_check':
        inputs.update(independent=a/'independent.npz',metrics=product('score')/'metrics.json',
                      decision=product('score')/'decision.json')
    if role=='diagnose':inputs.update(metrics=product('score')/'metrics.json',paired=product('score')/'paired.npz')
    if role=='station':inputs['stations']=a/'stations.json'
    if role=='permute':inputs.update(station=product('station'),graph=a/'graph.npy')
    if role=='event':inputs.update(activities=a/'activities.json',gate=a/'gate.npy')
    if role=='register':inputs.update(identity=root/'cache'/'receipt.json')
    if role in ('tools','replay'):
        inputs.update(station=product('station'),event=product('event'),weather=a/'archive_weather.npz',
                      registry=product('register')/'registry.json')
    return inputs

def limit():
    os.sched_setaffinity(0,{min(os.sched_getaffinity(0))})
    os.nice(8)
    for kind,n in [(resource.RLIMIT_AS,3*GIB),(resource.RLIMIT_FSIZE,256*2**20),(resource.RLIMIT_CORE,0)]:
        resource.setrlimit(kind,(n,n))

def launch(folder,role,domain,inputs,key,deadline):
    nd=Path(np.__file__).resolve().parent
    libs=nd.parent/'numpy.libs'
    require(libs.is_dir() and sys.base_prefix=='/usr','wheel and system ABI')
    cmd=['/usr/bin/bwrap','--unshare-all','--die-with-parent','--new-session','--clearenv',
         '--setenv','LC_ALL','C.UTF-8','--setenv','OPENBLAS_NUM_THREADS','1','--setenv','OMP_NUM_THREADS','1',
         '--setenv','CUDA_VISIBLE_DEVICES','','--setenv','NVIDIA_VISIBLE_DEVICES','void',
         '--ro-bind','/usr','/usr','--symlink','usr/lib','/lib','--symlink','usr/lib64','/lib64',
         '--ro-bind',str(nd),'/deps/numpy','--ro-bind',str(libs),'/deps/numpy.libs',
         '--ro-bind',str(HERE),'/src','--bind',str(folder/'out'),'/out']
    if role=='cache' and domain=='school':
        cmd+=['--ro-bind',str(HERE.parent/'advanced/seal.py'),'/deps/seal.py']
    for name,path in inputs.items():
        require(path.exists() and not path.is_symlink(),'missing role input')
        cmd+=['--ro-bind',str(path),'/'+name]
    cmd+=['--','/usr/bin/python3','-ISB','/src/worker.py',role,domain,key,*inputs]
    log=folder/(key+'.log')
    started=now()
    tick=time.monotonic()
    require(time.time()<deadline,'expired window')
    with log.open('xb') as output,(folder/'stderr').open('ab') as err:
        child=subprocess.Popen(cmd,stdin=subprocess.DEVNULL,stdout=output,stderr=err,
            env={'PATH':'/usr/bin','CUDA_VISIBLE_DEVICES':'','NVIDIA_VISIBLE_DEVICES':'void'},preexec_fn=limit)
        while True:
            pid,status,used=os.wait4(child.pid,os.WNOHANG)
            if pid:break
            if time.time()>=deadline:
                child.kill()
                pid,status,used=os.wait4(child.pid,0)
                break
            time.sleep(.01)
        child.returncode=os.waitstatus_to_exitcode(status)
    meta=dict(pid=child.pid,start=started,end=now(),wall=time.monotonic()-tick,exit=child.returncode,
              cpu=used.ru_utime+used.ru_stime,peak=used.ru_maxrss*1024,key=key,stdout=sha(log),mounts=list(inputs))
    if child.returncode==0:
        doc=read(log)
        require((doc['role'],doc['domain'],doc['key'],doc['mounts'])==(role,domain,key,list(inputs)),'receipt identity')
        meta['peak']=max(meta['peak'],doc['rss'])
    return meta

def verify(root,state):
    school=state['domain']=='school'
    require(state['domain'] in ('synthetic','school') and
            ((state['run']==FULL and root.name==FULL) if school else state['run'].startswith('exercise-')) and
            state['remaining_reserved']==PROTECT and state['calibrations']==0 and
            state['prior_seconds']==(23 if school else 0) and state['prior_probes']==int(school),'account identity')
    prior=state['prior_seconds']
    events=state['events']
    settled=set()
    for i,row in enumerate(events):
        at,role,kind,value=row
        require(role in state['jobs'] and (not i or at>=events[i-1][0]),'event sequence')
        item=state['jobs'][role]
        if i%2==0:
            require(kind=='reserved' and value==item['reservation'] and role not in settled and
                    item['ticket']['prior']==prior and set(PARENTS.get(role,()))<=settled,'reservation sequence')
        else:
            require(kind in ('done','quarantined') and kind==item['status'] and role==events[i-1][1] and
                    value==item['charge'] and type(value) is int and value>0,'event charge')
            settled.add(role)
            prior+=value
    seen=set()
    for role,item in state['jobs'].items():
        require(canonical(item['ticket'])==item['reservation'] and item['ticket']['role']==role
                and item['ticket']['run']==state['run'] and item['ticket']['code']==state['code'],'ticket drift')
        if item['status']=='reserved':
            require(state['pending']==role,'missing obligation')
            continue
        p=root/role
        require(item['receipt']==sha(p/'receipt.json'),'receipt changed')
        doc=read(p/'receipt.json')
        require(doc['role']==role and doc['run']==state['run'] and doc['domain']==state['domain']
                and doc['reservation']==item['reservation'] and doc['code']==state['code'],'foreign receipt')
        require(doc['files']==inventory(p/'out'),'artifact changed')
        check_execution(root,state,role,doc)
        require(item['charge']==math.ceil(doc['wall']) and (item['status']=='done')==doc['success'],
                'settlement drift')
        if item['status']=='done':
            require(doc['success'],'unverified result')
            seen.add(role)
    require(state['parent']=='full' and set(state['jobs'])=={r[1] for r in state['events'] if r[2]=='reserved'}
            and len(state['events'])==len(state['jobs'])*2-int(state['pending'] is not None),'journal continuity')
    for role in seen:
        require(set(PARENTS.get(role,()))<=seen and (role in PARENTS or state['domain']=='synthetic' and role in ISSUES),
                'unqualified dependency')
        item=state['jobs'][role]
        require(item['ticket']['parents']=={k:state['jobs'][k]['receipt'] for k in PARENTS.get(role,())},
                'replaced parent')
    return seen

def cpu_outputs(root):
    state=read(root/'full.json')
    done=verify(root,state)
    require(state['code']==code(),'code changed')
    return {k:state['domain'] if v in done else None for k,v in {
      'a1_validation':'score_check','station_facts':'station','event_facts':'event',
      'encoding':'encoding','student_tools':'tools','development_replay':'replay'}.items()}

def open_account(root,school=None):
    if school:
        require(root.resolve()==school.resolve()/'audit'/FULL,'one school root')
    root.mkdir(mode=0o700)
    syncdir(root.parent)
    save(root/'full.json',dict(run=FULL if school else 'exercise-'+root.name,parent='full',
        code=code(),domain='school' if school else 'synthetic',prior_seconds=23 if school else 0,
        prior_probes=1 if school else 0,calibrations=0,remaining_reserved=PROTECT,
        jobs={},pending=None,events=[]))

def expected_products(role,school):
    names={'smoke':'proof.npy','baseline':'base.npz','train_io':'chunk.npy',
           'station':'controls.npz lookup.json metadata.json p1.json','permute':'q.csv',
           'event':'blocks.json controls.npz days.json dictionary.json gate.npy',
           'ridge':'model.npz moments.npz','register':'registry.json',
           'tools':'development.json','replay':'development.json',
           'score':'a1.csv decision.json metrics.json paired.npz','diagnose':'groups.json'}
    if role=='cache':
        fields={'train.npz','truth.npz','independent.npz','stations.json','graph.npy',
                'activities.json','archive_weather.npz','gate.npy'}
        if not school:fields.update(['main.npz','reference.npz'])
        return fields|{'history/'+name+'.npz' for name in ORIGINS}
    if role=='predict':return {name+'.npz' for name in ORIGINS}
    return set(names.get(role,'').split())

def check_execution(root,state,role,doc):
    folder=root/role
    processes=doc['processes']
    keys=ORIGINS if role in ('predict','prediction_check') else ['single']
    require(math.isfinite(doc['wall']) and doc['wall']>0 and
            doc['wall']>=sum(p['wall'] for p in processes),'wall time')
    require(len(processes)<=len(keys) and [p['key'] for p in processes]==keys[:len(processes)],
            'work order')
    school=root.parent.parent if state['domain']=='school' else None
    if doc['success']:
        require(set(doc['files'])==expected_products(role,school) and
                all((folder/'out'/path).stat().st_size for path in doc['files']),'incomplete products')
        require(not doc['error'] and len(processes)==len(keys) and all(p['exit']==0 for p in processes),
                'unfinished work')
    for p in processes:
        key=p['key']
        require(p['start']<=p['end'] and doc['peak']>=p['peak']
                and doc['after_bytes']>=state['jobs'][role]['ticket']['before_bytes'],'peak or timing')
        require(p['wall']>0 and p['peak']>0 and p['cpu']>=0 and p['pid']>0,'process accounting')
        path=folder/(key+'.log')
        require(p['stdout']==sha(path),'stdout')
        if p['exit']==0:
            log=read(path)
            expected=list(plan(role,root,key,school))
            # The presence of a later optional event product cannot change an earlier score.
            if role in ('score','score_check') and 'blocks' not in state['jobs'][role]['ticket']['mounts']:
                expected=[e for e in expected if e!='blocks']
            require(log['rss']>0 and log['rss']<=p['peak'] and state['jobs'][role]['ticket']['mounts']==expected,
                    'measured peak or mounts')
            require(log['role']==role and log['key']==key and log['domain']==state['domain']
                    and log['isolated'] and log['mounts']==p['mounts']==expected,'process evidence')
    require(all(a['end']<=b['start'] for a,b in zip(processes,processes[1:])),'overlap')
    require(doc['cpu']==sum(p['cpu'] for p in processes),'CPU charge')

def settle(root,state,role):
    item=state['jobs'][role]
    folder=root/role
    doc=read(folder/'receipt.json')
    require(doc['run']==state['run'] and doc['reservation']==item['reservation'] and
            doc['role']==role and doc['domain']==state['domain'] and doc['code']==state['code'] and
            doc['files']==inventory(folder/'out'),'reconciliation')
    check_execution(root,state,role,doc)
    ok=doc['success']
    if ok:
        require(doc['peak']*1.25<=6*GIB and doc['after_bytes']*1.25<=10*GIB,'safety limits')
    item.update(status='done' if ok else 'quarantined',charge=math.ceil(doc['wall']),
                receipt=sha(folder/'receipt.json'))
    state['pending']=None
    state['events'].append([now(),role,item['status'],item['charge']])
    verify(root,state)
    save(root/'full.json',state)
    return item

def dispatch(root,role,school=None,loss=False):
    with (root/'writer').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        book=root/'full.json'
        state=read(book)
        require(state['parent']=='full' and state['code']==code() and
                state['domain']==('school' if school else 'synthetic'),'wrong account')
        if school:
            require(root.resolve()==school.resolve()/'audit'/FULL and state['run']==FULL and
                    role in PARENTS and not loss,'school identity')
        valid=verify(root,state)
        if state['pending']:
            require(state['pending']==role and (root/role/'receipt.json').exists(),'outstanding reservation')
            return settle(root,state,role)
        if role in state['jobs']:return state['jobs'][role]
        require(role in PARENTS or (role in ISSUES and not school),'scope')
        require(set(PARENTS.get(role,()))<=valid,'prerequisite')
        if school:
            grant=read(root/'grant.json')
            require(all(sha(root/(label+'.json'))==grant['attestations'][label]
                and read(root/(label+'.json'))['code']==code()
                and read(root/(label+'.json'))['verdict']=='PASS' for label in ('local','school','independent')),
                'missing engineering evidence')
            require(grant['run']==FULL and grant['code']==code() and grant['status']=='CPU_ADMITTED' and
                grant['school']==grant['local']==grant['independent']==True and
                role in grant['roles'] and grant['valid_until']>time.time() and
                state['prior_probes']==1 and state['prior_seconds']>=8,'authorization')
        if role in ('score','score_check') and (root/'event').exists():require('event' in valid,'event status')
        limit_s=180 if role in ('predict','prediction_check','score_check','score') else 90
        prior=state['prior_seconds']+sum(i['charge'] for i in state['jobs'].values())
        require(prior+sum(PROTECT.values())+math.ceil(limit_s*1.25)<=CEILING,'parent budget')
        deadline=min(time.time()+math.ceil(1.25*limit_s)+30,grant['valid_until'] if school else float('inf'))
        require(time.time()+math.ceil(1.25*limit_s)<deadline,'short window')
        fs=os.statvfs(root)
        avail=fs.f_bavail*fs.f_frsize
        before=disk(root)
        require(avail>=2*GIB and fs.f_favail>4000 and (before+GIB)*1.25<=10*GIB,'disk or inodes')
        mem_kib=int(next(x for x in Path('/proc/meminfo').read_text().splitlines() if x.startswith('MemAvailable:')).split()[1])
        require(mem_kib*1024>=6*GIB,'headroom')
        require(shutil.which('bwrap') and os.sched_getaffinity(0),'runtime')
        ticket=dict(run=state['run'],domain=state['domain'],role=role,code=state['code'],at=now(),
            available_memory=mem_kib*1024,budget=limit_s,available=avail,inodes=fs.f_favail,before_bytes=before,prior=prior,
            hard_stop=deadline,grant=sha(root/'grant.json') if school else None,
            mounts=list(plan(role,root,ORIGINS[0] if role in ('predict','prediction_check') else 'single',school)),
            parents={r:state['jobs'][r]['receipt'] for r in PARENTS.get(role,())})
        token=canonical(ticket)
        state['pending']=role
        state['jobs'][role]=dict(status='reserved',reservation=token,ticket=ticket)
        state['events'].append([now(),role,'reserved',token])
        save(book,state)
        folder=root/role
        folder.mkdir()
        out=folder/'out'
        out.mkdir()
        start=time.monotonic()
        processes=[]
        error=None
        keys=ORIGINS if role in ('predict','prediction_check') else ['single']
        try:
            for key in keys:
                inputs=plan(role,root,key,school)
                p=launch(folder,role,state['domain'],inputs,key,min(deadline-5,time.time()+limit_s-(time.monotonic()-start)))
                processes.append(p)
                if p['exit']:break
        except Exception as exc:
            error=type(exc).__name__+': '+str(exc)
        for p in out.rglob('*'):
            if p.is_file():
                p.chmod(0o400)
                with p.open('rb') as f:os.fsync(f.fileno())
        syncdir(out)
        peak=max([p['peak'] for p in processes]+[0])+resource.getrusage(resource.RUSAGE_SELF).ru_maxrss*1024
        passed=(not error and len(processes)==len(keys) and all(p['exit']==0 for p in processes)
                and time.time()<deadline and peak*1.25<=6*GIB and disk(root)*1.25<=10*GIB and code()==ticket['code']
                and (not school or ticket['grant']==sha(root/'grant.json')))
        receipt=dict(run=state['run'],role=role,domain=state['domain'],reservation=token,code=ticket['code'],
            success=passed,error=error,processes=processes,wall=time.monotonic()-start,
            cpu=sum(p['cpu'] for p in processes),peak=peak,after_bytes=disk(root),files=inventory(out))
        save(folder/'receipt.json',receipt)
        if loss:raise ConnectionError('synthetic lost acknowledgement')
        return settle(root,state,role)

if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('root',type=Path)
    parser.add_argument('action',choices=['query','dispatch'])
    parser.add_argument('roles',nargs='*')
    args=parser.parse_args()
    target=args.root.resolve()
    if args.action=='dispatch':
        for role in args.roles:
            item=dispatch(target,role,target.parent.parent)
            print(json.dumps([role,item]),flush=True)
            if item['status']!='done':sys.exit(2)
    print(json.dumps(cpu_outputs(target)))
