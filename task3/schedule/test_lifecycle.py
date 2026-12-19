"""Directed current-ledger tests. All time, callbacks, bytes and workers are synthetic."""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from ledger import Indeterminate, Ledger, LedgerError, MANIFEST, POOLS, digest, vector
import ledger
from plan import TIERS, TRIGGERS
from resource_policy import MIB, fixture_facts
from routes import CurrentPlan
from test_workload import work_receipt
from test_spatial_support import statement

D = lambda label: sha256(label.encode()).hexdigest()
ART = {k: k.encode() for k in ('weights','validation','metadata','metrics')}
REPLAY_IN = {k:v for k,v in ART.items() if k!='validation'}
VALIDATION = {'validation':ART['validation']}
YES = lambda job, result: True
COST = {'batches':1,'seconds':4,'disk_bytes':2,'ram_bytes':2}
GO = {'batches':26,'seconds':20,'disk_bytes':48,'ram_bytes':128}
LARGE = {'batches':1200000,'seconds':1000,'disk_bytes':10000,'ram_bytes':128,
         'vram_bytes':10000*MIB,'temp_bytes':128}
CASES = {}

def check(condition, detail=None):
    if not condition:
        raise AssertionError(detail or 'case expectation')

def res(result, expected):
    check(result['result']==expected,result)
    return result

def raises(fn, name, cls=LedgerError):
    try:
        fn()
    except cls as error:
        check(name in str(error),str(error))
    else:
        raise AssertionError('not raised: '+name)

class Clock:
    value=100
    def __call__(self):
        return self.value
    def tick(self, amount=1):
        self.value+=amount

class Rig:
    def __init__(self, root, tier='recommended', route='full', total=None, reserve=1, pool_caps=None):
        root.mkdir(exist_ok=True, mode=0o700)
        self.root=root
        self.clock=Clock()
        self.index=0
        self.calls=0
        plan=CurrentPlan(tier,b_route=route)
        all_cost=total or LARGE
        self.b=Ledger.create(root,'lab',tier=tier,b_route=route,now=self.clock,
              limits=dict(total=all_cost,pools={p:all_cost for p in POOLS} | (pool_caps or {}),
                          fits={'A':(9,33,45)[plan.level],
                                'tree':(38,46,46)[plan.level],
                                'graph':(8,24,30)[plan.level]},reserve_b_seconds=reserve))
        self.authorize()
        self.measure()

    def op(self,label):
        self.index+=1
        return f'{label}.{self.index}'

    def authorize(self, branch=None, ttl=1000, absent=(), facts=()):
        for subject in (branch,) if branch else ('A','B','shared'):
            p=self.b.plan
            base={'scopeChange','backupRead','replayApproved',
                  'documentedExit.mix','sameXAsGap'}
            for k in p.rows:
                rule=p.access_policy(k)
                if rule['branch']==subject:
                    base.update(rule['permissions'])
            for name in p.reviewed:
                base.update(f'{t}.{name}' for t in ('notTriggered','documentedExit'))
            lock=self.b.snapshot()['locks'].get(subject,{})
            triggers={'eligiblePair','noPair'}|{f'{t}.{k}' for k,t in TRIGGERS.items()}|{f'notTriggered.{k}' for k in TRIGGERS}
            self.b.authorize(subject,((base-triggers)|set(facts))-set(absent),
                             self.clock.value+ttl,D(self.op('lease.'+subject)),
                             lock.get('manifest_sha256'))

    def measure(self, amount=None, ttl=1000, proof=None):
        self.clock.tick()
        op=self.op('meter')
        return self.measure_at(op,proof or D(op),LARGE if amount is None else amount,self.clock.value+ttl)

    def measure_at(self, op, proof, amount, expires, *, at=None):
        at=self.clock.value if at is None else at
        device=D('device')
        facts=fixture_facts(TIERS[self.b.plan.level],at,expires,device)
        return self.b.measure(op,proof,amount,expires,measured_at=at,device=device,facts=facts)

    def reserve(self,key,cost=None,role=None):
        policy=self.b.plan.access_policy(key)
        return self.b.reserve(self.op('reserve'),key,cost,role=role or policy['actor'])

    def do(self,key,cost=None,artifacts=None):
        policy=self.b.plan.access_policy(key)
        role=policy['actor']
        data=artifacts or (ART if policy['requires_calibration'] else {'evidence':b'ok'})
        run=res(self.reserve(key,cost), 'reserved')['job']
        def execute(receipt):
            self.calls+=1
            return data
        started,outputs=self.b.dispatch(self.op('start'),run,execute,role=role)
        res(started,'dispatch_once')
        res(self.b.finish(self.op('finish'),run,outputs,YES,role=role,
                          work=work_receipt(run,self.b.snapshot()['jobs'][run]),
                          **statement(self.b,key)),'committed')
        return run

    def fill(self,*keys,allow_skips=()):
        p=self.b.plan
        needed=set(keys)
        for key in keys:
            needed.update(p.ancestors(key))
        for key in p.order:
            if key in needed and key not in self.b.valid() and key not in allow_skips:
                self.do(key)

    def incident(self,key,reason='missing_validation'):
        return self.b.invalidate(self.op('damage'),key,reason,D('fault'))

    def approval(self,key,batch=8,cost=None,calibrate=True):
        op=self.op('approve')
        proof=D(op)
        role=self.b.plan.access_policy(key)['actor']
        if calibrate:
            self.b.calibrate_replay(proof,batch,D('device'),self.clock.value+50,key=key)
        amount=cost or GO | {'batches':(204+batch-1)//batch}
        s=self.b.snapshot()
        return self.b.approve_replay(op,key,s['results'][key]['id'],proof,self.clock.value+40,
                                          amount,physical_batch=batch,role=role)

    def reserve_replay(self,key,grant,inputs=None):
        role=self.b.plan.access_policy(key)['actor']
        return self.b.reserve_replay(self.op('repeat'),key,grant,inputs or REPLAY_IN,role=role)

    def execute_replay(self,key,grant,outputs=VALIDATION,verify=YES):
        row=self.reserve_replay(key,grant)
        if row['result']!='reserved':
            return row
        run=row['job']
        role=self.b.plan.access_policy(key)['actor']
        batch=self.b.snapshot()['jobs'][run]['grant']['physical_batch']
        def execute(receipt,received):
            check(dict(received)==REPLAY_IN and receipt['physical_batch']==batch)
            self.calls+=1
            return outputs
        started,evidence=self.b.dispatch_replay(self.op('dispatch'),run,REPLAY_IN,batch,execute,role=role)
        if started['result']!='dispatch_once':
            return started
        return self.b.finish(self.op('settle'),run,evidence,verify,role=role,
                             work=work_receipt(run,self.b.snapshot()['jobs'][run]))

    def replay(self,key,**kw):
        return self.execute_replay(key,res(self.approval(key,**kw),'intent_only')['grant'])

    def freeze(self,branch):
        manifest={n:D('approved.'+n) for n in MANIFEST} | self.b.manifest_fields(branch)
        return self.b.freeze(self.op('freeze'),branch,manifest)

    def skip(self,cfg):
        branch='B' if cfg in ('mix','wrong') else 'A'
        negative='noPair' if cfg=='mix' else 'notTriggered.'+cfg
        self.authorize(branch,facts={negative})
        return self.b.decide(self.op(cfg),cfg,'skip',D('not supported: '+cfg),
                             **statement(self.b,cfg,'skip'))

    def restore(self,key,data=ART):
        state=self.b.snapshot()
        return self.b.restore(self.op('restore'),key,state['results'][key]['id'],data,
                              incident=state['incidents'].get(key,{}).get('id'))

    def close(self,raw=None):
        self.b.close()
        if raw:
            shutil.copyfile(self.root/'lab.json',raw)

def case(case_id, expected, observed, rig=None, before=None):
    check(expected==observed,(case_id,expected,observed))
    if case_id not in CASES:
        CASES[case_id]=[]
    row=dict(expected=expected,actual=observed,exit_code=0)
    if rig:
        s=rig.b.snapshot()
        row.update(executor_calls=rig.calls,receipts=len(s['events']),last_events=s['events'][-3:],
                   fits=sum(j['fit'] and j['state']!='cancelled' for j in s['jobs'].values()))
    if before is not None:
        row['before']=before
    CASES[case_id].append(row)

def balance(b,key):
    s=b.b.snapshot()
    return sum(j['cost'][key] for j in s['jobs'].values() if j['kind']=='replay'
               and j['state'] in ('failed','succeeded','quarantined'))

def cents(root,out):
    for i,(sec,space,expected) in enumerate(((30,96,'current_seconds'),(60,64,'current_disk_bytes'),(40,96,'committed')),1):
        # Separate completed preparation from the measured remaining allowance
        # reserved for the two replays. The project caps include preparation.
        r=Rig(root/f'capacity{i}')
        r.fill('O.42')
        r.measure({'seconds':sec,'disk_bytes':space,'batches':52,'ram_bytes':128})
        for k in ('H.42','O.42'):
            res(r.incident(k),'incident')
        one=r.replay('H.42')['result']
        two=r.replay('O.42')['result']
        case(f'C0{i}',['committed',expected,40 if i==3 else 20,96 if i==3 else 48,3],
             [one,two,balance(r,'seconds'),balance(r,'disk_bytes'),
             sum(j['fit'] for j in r.b.snapshot()['jobs'].values())],r)
        r.close(out/f'capacity-{i}.json' if out else None)
    for i,k in enumerate(GO):
        r=Rig(root/f'short{i}')
        r.fill('H.42')
        r.incident('H.42')
        r.measure(GO|{k:GO[k]-1})
        case('C04','current_'+k,r.replay('H.42')['result'],r)
        r.close()
    r=Rig(root/'intents')
    r.fill('O.42','C.42')
    r.measure(GO)
    for k in ('O.42','C.42'):
        r.incident(k)
    grants={k:res(r.approval(k),'intent_only')['grant'] for k in ('O.42','C.42')}
    # Two intents may coexist, but no observable over-reservation.
    with ThreadPoolExecutor(max_workers=2) as pool:
        claims=list(pool.map(lambda key:r.reserve_replay(key,grants[key])['result'],grants))
    case('C05',['current_batches','reserved'],sorted(claims),r)
    r.close()
    r=Rig(root/'refresh')
    r.fill('H.42','bSource')
    r.incident('H.42')
    claim=res(r.reserve_replay('H.42',res(r.approval('H.42'),'intent_only')['grant']),'reserved')['job']
    res(r.b.start(r.op('dispatch'),claim,role='student',inputs=REPLAY_IN,physical_batch=8),'dispatch_once')
    old_sample=next(reversed(r.b.snapshot()['samples']))
    original=r.b.snapshot()['samples'][old_sample]
    r.measure(GO)
    r.clock.tick()
    old=r.measure_at(r.op('meter'),old_sample,LARGE,original['expires'],at=original['at'])['result']
    altered=r.measure_at(r.op('meter'),old_sample,LARGE,r.clock.value+100)['result']
    case('C06',['old_measurement','measurement_conflict','running',26],
         [old,altered,r.b.snapshot()['jobs'][claim]['state'],r.b.snapshot()['jobs'][claim]['cost']['batches']],r)
    r.b.close()
    r.b=Ledger.open(r.root,'lab',now=r.clock)
    r.authorize()
    # Restored process loads no active resource or authority state.
    case('C06',['resources','running'],[r.b.precheck('bTreeCal',role='calibrator'),r.b.snapshot()['jobs'][claim]['state']],r)
    r.close()
    r=Rig(root/'settlement',total=LARGE | {'ram_bytes':2})
    r.fill('bSource')
    claim=res(r.reserve('aCache'),'reserved')['job']
    role=r.b.plan.access_policy('aCache')['actor']
    res(r.b.start(r.op('start'),claim,role=role),'dispatch_once')
    pending=r.b.fail(r.op('fail'),claim,D('ticket'))['result']
    still=r.b.snapshot()['jobs'][claim]['state']
    active=r.reserve('bTreeCal')['result']
    failed=r.b.fail(r.op('finish_failure'),claim,D('confirmed_terminal'),terminal=True)['result']
    released=r.reserve('bTreeCal')['result']
    case('C07',['unresolved','running','total_ram_bytes','failed',2,'reserved'],
         [pending,still,active,failed,r.b.snapshot()['jobs'][claim]['cost']['disk_bytes'],released],r)
    r.close()
    r=Rig(root/'validation')
    for resource in ({'nonsense':1},{'seconds':-1},{'seconds':True},{'seconds':float('inf')},{'seconds':2**63}):
        raises(lambda:r.b.measure(r.op('bad'),D('bad'),resource,150),'invalid_cost')
    r.clock.tick()
    raises(lambda:r.b.measure(r.op('expired'),D('bad'),COST,r.clock.value),'invalid_resource_proof')
    r.measure(COST | {'seconds':0})
    zero=r.reserve('aCache',COST)['result']
    case('C08','current_seconds',zero,r)
    r.close()
    r=Rig(root/'B-short',total=LARGE|{'seconds':43},reserve=40)
    case('C09','total_seconds',r.reserve('aCache')['result'],r)
    r.close()
    r=Rig(root/'B-exact',total=LARGE|{'seconds':44},reserve=40)
    r.fill('bSource')
    r.do('bTreeCal')
    case('C09','reserved',r.reserve('aCache')['result'],r)
    t=r.b.snapshot()['limits']
    case('C09',[44,40],[t['total']['seconds'],t['reserve_b_seconds']],r)
    r.close()
    r=Rig(root/'pool-limit',pool_caps={'A':LARGE|{'seconds':1}})
    case('C09','pool_seconds',r.reserve('aCache')['result'],r)
    r.close()

def controls(root,out):
    r=Rig(root/'revoke')
    r.fill('H.42')
    r.incident('H.42')
    approval=res(r.approval('H.42'),'intent_only')['grant']
    r.authorize('A',absent={'fullScope'})
    p=r.b.precheck('O.42')
    q=r.reserve_replay('H.42',approval)['result']
    case('C10',['permission','permission'],[p,q],r)
    r.close(out/'revoked.json' if out else None)
    raises(lambda: Ledger.create(root,'new',limits={},route='numeric'),'full_project_only')
    legacy=CurrentPlan('floor')
    case('C11',[True,True],[legacy.route=='full','separateNumericScope' not in str(legacy.projection())])
    for route in ('development','time'):
        r=Rig(root/route,route=route)
        r.b.revoke('B')
        case('C12','permission',r.reserve('bSource')['result'],r)
        r.close()
    r=Rig(root/'prestart')
    r.fill('H.42')
    r.incident('H.42')
    grant=res(r.approval('H.42'),'intent_only')['grant']
    r.b.revoke('A')
    before=r.reserve_replay('H.42',grant)['result']
    r.authorize('A')
    grant=res(r.approval('H.42'),'intent_only')['grant']
    job=res(r.reserve_replay('H.42',grant),'reserved')['job']
    r.b.revoke('A')
    after=r.b.start(r.op('start'),job,role='student')['result']
    case('C13',['permission','permission','cancelled',0],[before,after,
         r.b.snapshot()['jobs'][job]['state'],r.b.snapshot()['jobs'][job]['starts']],r)
    r.close()
    r=Rig(root/'expiry-after-durable')
    job=res(r.reserve('aCache'),'reserved')['job']
    role=r.b.plan.access_policy('aCache')['actor']
    op=r.op('after_durable')
    def expiry(point,name):
        if point=='after_directory_fsync' and name==op:
            r.clock.tick(2000)
    r.b._fault=expiry
    seen=[]
    verdict,_=r.b.dispatch(op,job,lambda receipt:seen.append(receipt),role=role)
    case('C13',['permission',0,0],[verdict['result'],len(seen),
         r.b.snapshot()['jobs'][job]['starts']],r)
    r.close()
    for n in ('authority','parent','expiry'):
        r=Rig(root/n)
        r.fill('H.42')
        job=res(r.reserve('O.42'),'reserved')['job']
        res(r.b.start(r.op('start'),job),'dispatch_once')
        def veto(_,__):
            if n=='authority': r.b.revoke('A')
            if n=='parent': r.incident('H.42','scientific')
            if n=='expiry': r.clock.tick(1500)
            return True
        verdict=r.b.finish(r.op('finish'),job,ART,veto,work=work_receipt(job,r.b.snapshot()['jobs'][job]))
        case('C14',['prerequisite' if n=='parent' else 'permission','quarantined',False],
             [verdict['result'],verdict['state'],'O.42' in r.b.valid()],r)
        r.close()
    r=Rig(root/'restart')
    r.fill('H.42')
    r.incident('H.42')
    stale=res(r.approval('H.42'),'intent_only')['grant']
    r.b.close()
    r.b=Ledger.open(r.root,'lab',now=r.clock)
    first=r.reserve_replay('H.42',stale)['result']
    r.authorize()
    r.measure()
    second=r.reserve_replay('H.42',stale)['result']
    third=r.replay('H.42')['result']
    case('C15',['permission','stale_grant','committed'],[first,second,third],r)
    r.close()
    r=Rig(root/'backup')
    r.fill('H.42')
    r.incident('H.42')
    r.b.revoke('A')
    one=r.restore('H.42')['result']
    r.b.authorize('A',{'backupRead'},r.clock.value+30,D('readonly'))
    two=r.restore('H.42',{'weights':b'lonely'})['result']
    three=r.restore('H.42')['result']
    case('C16',['backup_permission','backup_identity','restored'],[one,two,three],r)
    r.close()

def locks(root,out):
    r=Rig(root/'AthenB')
    r.fill('aCost','gDev','bSpatial')
    # aCost recommended entails all first 12 fits. Narrowing preserves existing
    # experiment identity/budget and must not require fresh H.42.
    res(r.b.replan(r.op('reduce'),tier='floor'),'replanned')
    r.authorize()
    r.measure()
    a=res(r.freeze('A'),'frozen')['manifest']
    first=r.b.precheck('aHeldText',role='custodian')
    res(r.skip('mix'),'decided')
    second=r.b.precheck('aHeldText',role='custodian')
    r.authorize('B')
    b=r.b.precheck('featureChoice')
    case('C17',['allowed','allowed','allowed',a],[first,second,b,r.b.snapshot()['locks']['A']['manifest_sha256']],r)
    r.authorize('A',ttl=3)
    r.clock.tick(4)
    stopped=r.b.precheck('aHeldText',role='custodian')
    r.authorize('A')
    ready=r.b.precheck('aHeldText',role='custodian')
    case('C18',['permission','allowed',a],[stopped,ready,r.b.snapshot()['locks']['A']['manifest_sha256']],r)
    manifest={n:D('replacement') for n in MANIFEST}
    case('C20','scientific_lock',r.b.freeze(r.op('re-elect'),'A',manifest)['result'],r)
    r.fill('aScore')
    case('C20','already_claimed',r.b.precheck('aScore',role='scorer'),r)
    r.close(out/'freeze-branch.json' if out else None)
    r=Rig(root/'BthenA',tier='extended')
    r.fill('bSpatial','bGnn','all33')
    res(r.skip('mix'),'decided')
    res(r.skip('wrong'),'decided')
    r.authorize('B')
    r.fill('bTune','bExtra','bGap')
    m=res(r.freeze('B'),'frozen')['manifest']
    res(r.skip('Hpast'),'decided')
    untouched=r.b.snapshot()['locks']['B']['manifest_sha256']
    r.b.revoke('shared')
    case('C19',[m,'permission'],[untouched,r.b.precheck('aLock',role='coordinator')],r)
    r.close()

def persistence(root,out):
    r=Rig(root/'io')
    stable=(r.root/'lab.json').read_bytes()
    for point in ('before_create','before_write','before_flush','before_file_fsync','before_replace'):
        def fault(at, op):
            if at==point: raise OSError('synthetic '+point)
        r.b._fault=fault
        def reserve():
            r.reserve('aCache')
        raises(reserve,point,OSError)
        case('C21',True,stable==(r.root/'lab.json').read_bytes(),r)
    r.b._fault=lambda *args:None
    job=res(r.reserve('aCache'),'reserved')['job']
    role=r.b.plan.access_policy('aCache')['actor']
    res(r.b.start(r.op('start'),job,role=role),'dispatch_once')
    end=r.op('finish')
    def late(at,op):
        if at=='after_replace' and op==end:
            raise OSError('directory sychronization injection')
    r.b._fault=late
    kw=dict(role=role)
    end_call=lambda:r.b.finish(end,job,{'evidence':b'ok'},YES,**kw)
    raises(end_call,end,Indeterminate)
    raises(r.b.valid,end,Indeterminate)
    r.b.close()
    r.b=Ledger.open(r.root,'lab',now=r.clock)
    restored=res(r.b.reconcile(end),'reconciled')
    case('C22',['committed',True,True],[restored['target_receipt']['response']['result'],
         'aCache' in r.b.valid(),restored['reopened']],r)
    after=len(r.b.snapshot()['events'])
    case('C23',['committed',after],[end_call()['result'],len(r.b.snapshot()['events'])],r)
    raises(lambda:r.b.finish(end,job,{'evidence':b'other'},YES,**kw),'operation_conflict')
    r.close(out/'reconciled.json' if out else None)
    r=Rig(root/'ack')
    op=r.op('reserve')
    def loss(at,key):
        if at=='before_witness' and key==op:
            raise ConnectionError('synthetic acknowledgement loss')
    r.b._fault=loss
    raises(lambda:r.b.reserve(op,'aCache',COST),op,Indeterminate)
    r.b._fault=lambda *args:None
    answer=r.b.reconcile(op)['target_receipt']['response']
    same=r.b.reserve(op,'aCache',COST)
    case('C23',[answer,1],[same,len(r.b.snapshot()['jobs'])],r)
    r.close()

    kid=root/'crash'
    kid.mkdir(mode=0o700)
    call=[sys.executable,'-B',__file__,'--child-crash',str(kid)]
    done=subprocess.run(call,capture_output=True,text=True,check=False)
    check(done.returncode==42,done.stderr)
    claim=json.loads(done.stdout)
    with Ledger.open(kid,'lab',now=lambda:200) as b:
        looked=b.reconcile(claim['start'])['target_receipt']['response']
        pending=b.fail('unknown',claim['job'],D('no scheduler receipt'))['result']
        started=b.start('retry',claim['job'],role=claim['role'])['result']
        settled=b.fail('certified',claim['job'],D('confirmed terminal'),terminal=True)['result']
        case('C24',[42,'dispatch_once','unresolved','not_reserved','failed'],
            [done.returncode,looked['result'],pending,started,settled])
    r=Rig(root/'writer')
    done=subprocess.run([sys.executable,'-B',__file__,'--second',str(r.root)],
                        capture_output=True,text=True,check=False)
    case('C25',[0,'second_writer'],[done.returncode,done.stdout.strip()],r)
    read,write=os.pipe()
    pid=os.fork()
    if pid==0:
        os.close(read)
        try:
            r.b.reserve('fork','aCache',COST)
        except LedgerError as e:
            os.write(write,str(e).encode())
        os._exit(0)
    os.close(write)
    result=os.read(read,100).decode()
    os.close(read)
    os.waitpid(pid,0)
    case('C25','inherited_writer',result,r)
    r.close()
    with Ledger.open(root/'writer','lab',now=Clock()) as writer:
        case('C25','lab',writer.snapshot()['project'])

    for name,mode in [('invalid','truncate'),('stale','schema'),('drift','digest'),('plan','plan')]:
        r=Rig(root/name)
        r.close()
        p=r.root/'lab.json'
        env=json.loads(p.read_text())
        if mode=='truncate':
            p.write_bytes(b'{')
            expected='invalid ledger'
        elif mode=='digest':
            env['state']['tier']='floor'
            p.write_text(json.dumps(env))
            expected='envelope digest'
        else:
            env['state'][mode]='older'
            env['sha256']=digest(env['state'])
            p.write_text(json.dumps(env))
            expected='incompatible_project_state'
        raises(lambda:Ledger.open(r.root,'lab',now=r.clock),expected)
        case('C26','rejected','rejected',before=mode)

def recovery(root,out):
    r=Rig(root/'science')
    r.fill('O.42')
    res(r.incident('H.42','scientific'),'scientifically_invalidated')
    case('C27',['scientifically_invalid','scientifically_invalid',False,False],
         [r.incident('H.42')['result'],r.restore('H.42')['result'],
          'H.42' in r.b.valid(),'O.42' in r.b.valid()],r)
    r.close()
    r=Rig(root/'incidents')
    orig=r.fill('H.42')
    r.incident('H.42')
    g=res(r.approval('H.42'),'intent_only')['grant']
    res(r.restore('H.42'),'restored')
    res(r.incident('H.42'),'incident')
    stale=r.reserve_replay('H.42',g)['result']
    r.incident('H.42','damaged')
    case('C28','stale_grant',stale,r)
    case('C29','no_recoverable_incident',r.approval('H.42')['result'],r)
    r.incident('H.42')
    a=res(r.approval('H.42'),'intent_only')['grant']
    wrong=r.reserve_replay('H.42',a,{'weights':b'wrong'})['result']
    case('C29','replay_inputs',wrong,r)
    r.close()
    for batch in (8,16,204):
        r=Rig(root/f'physical{batch}')
        r.fill('H.42')
        r.incident('H.42')
        case('C30','uncalibrated_batch',r.approval('H.42',batch=batch,calibrate=False)['result'],r)
        if batch!=204:
            raises(lambda:r.b.calibrate_replay(D('bad.device'),batch,D('foreign'),r.clock.value+20,
                                               key='H.42'),'calibration_permission_or_batch')
            res(r.replay('H.42',batch=batch),'committed')
            case('C30',26 if batch==8 else 13,balance(r,'batches'),r)
        r.close()
    r=Rig(root/'shape')
    r.fill('O.42','C.42')
    r.incident('O.42')
    r.incident('C.42')
    cert=D('only-O')
    r.b.calibrate_replay(cert,8,D('device'),r.clock.value+30,key='O.42')
    focal=r.b.snapshot()['results']['C.42']['id']
    case('C30','uncalibrated_batch',r.b.approve_replay(r.op('other_shape'),'C.42',focal,cert,
                                 r.clock.value+20,GO)['result'],r)
    r.close()
    r=Rig(root/'normal')
    j=res(r.reserve('aCache'),'reserved')['job']
    role=r.b.plan.access_policy('aCache')['actor']
    case('C31','not_running',r.b.finish(r.op('out_of_order'),j,{'evidence':b'out'},YES,role=role)['result'],r)
    started=r.op('start')
    res(r.b.start(started,j,role=role),'dispatch_once')
    res(r.b.start(started,j,role=role),'already_dispatched')
    done=r.op('end')
    finish=lambda:r.b.finish(done,j,{'evidence':b'ok'},YES,role=role)
    case('C31',['committed','committed',1],[finish()['result'],finish()['result'],r.b.snapshot()['jobs'][j]['starts']],r)
    j=res(r.reserve('aBase'),'reserved')['job']
    role=r.b.plan.access_policy('aBase')['actor']
    res(r.b.start(r.op('start'),j,role=role),'dispatch_once')
    res(r.b.fail(r.op('failed'),j,D('scheduler-exited'),terminal=True),'failed')
    case('C32',['not_running',False,False],
         [r.b.finish(r.op('late'),j,{'evidence':b'late'},YES,role=role)['result'],
          'aBase' in r.b.valid(),hasattr(r.b,'mark')],r)
    r.close()
    for output,verify,reason in (({'validation':b'wrong'},YES,'output_digest'),
                                 (VALIDATION,lambda *_:False,'independent_validation')):
        r=Rig(root/reason)
        r.fill('H.42')
        r.incident('H.42')
        grant=res(r.approval('H.42'),'intent_only')['grant']
        case('C33',reason,r.execute_replay('H.42',grant,output,verify)['result'],r)
        check('H.42' not in r.b.valid())
        r.close()
    r=Rig(root/'recover_children')
    r.fill('O.42')
    res(r.incident('H.42'),'incident')
    one='O.42' in r.b.valid()
    r.restore('H.42')
    two='O.42' in r.b.valid()
    count=sum(j['fit'] for j in r.b.snapshot()['jobs'].values())
    res(r.incident('H.42','scientific'),'scientifically_invalidated')
    case('C34',[False,True,False,3],[one,two,'O.42' in r.b.valid(),count],r)
    r.close()
    r=Rig(root/'alias',route='time',tier='floor')
    r.fill('bTime')
    res(r.skip('mix'),'decided')
    r.authorize('B')
    r.fill('bTune','bGap')
    res(r.freeze('B'),'frozen')
    key='Xcheck.confirm.in.42'
    alias='gapcheck.confirm.in.42'
    r.do(key)
    mark=r.b.snapshot()['results'][key]['artifacts']['metadata']
    wrong=r.b.alias_confirm(r.op('alias'),alias,key,D('bad_identity'),D('same_config'))['result']
    right=r.b.alias_confirm(r.op('alias'),alias,key,mark,D('same_config'))['result']
    valid=alias in r.b.valid()
    r.b.revoke('B')
    denial=r.reserve('gapcheck.confirm.out.42')['result']
    r.authorize('B')
    r.incident(key,'scientific')
    case('C34',['alias_source_identity','same_run',True,False],
         [wrong,right,valid,alias in r.b.valid()],r)
    case('C12','permission',denial,r)
    r.close()
    r=Rig(root/'twelve')
    r.fill('first12')
    r.incident('H.42')
    g=res(r.approval('H.42'),'intent_only')['grant']
    res(r.b.replan(r.op('downgrade'),tier='floor'),'replanned')
    first=r.reserve_replay('H.42',g)['result']
    r.authorize()
    r.measure()
    old=r.reserve_replay('H.42',g)['result']
    new=r.replay('H.42')['result']
    fits=sum(j['fit'] for j in r.b.snapshot()['jobs'].values())
    case('C35',['permission','stale_grant','committed',12,26],[first,old,new,fits,balance(r,'batches')],r)
    r.close(out/'downgrade.json' if out else None)

def extra(root):
    r=Rig(root/'cap')
    with patch.object(ledger,'MAX_CHECKPOINT_BYTES',100):
        raises(lambda:r.reserve('aCache'),'checkpoint_size_cap')
    case('N151-001',0,len(r.b.snapshot()['jobs']),r)
    r.close()
    r=Rig(root/'same-session')
    last=r.b.snapshot()['events'][-1]
    r.b.close()
    r.b=Ledger.open(r.root,'lab',now=r.clock)
    r.authorize()
    m=last['intent']
    result=r.measure_at(last['op'],m['sample'],m['amount'],m['expires'],at=m['at'])
    case('N151-002',['measured','resources'],[result['result'],r.b.precheck('aCache')],r)
    r.close()
    r=Rig(root/'delay')
    r.fill('H.42','O.42')
    prior_time=r.clock.value
    r.incident('H.42')
    r.clock.tick()
    res(r.replay('H.42'),'committed')
    # The measurement was sampled before the first replay finished, but arrived after.
    res(r.measure_at(r.op('delayed'),D('delayed'),GO|{'seconds':30,'batches':52,'disk_bytes':96},
                     r.clock.value+150,at=prior_time+1),'measured')
    r.incident('O.42')
    case('N151-003','current_seconds',r.replay('O.42')['result'],r)
    r.close()
    r=Rig(root/'rollback')
    old=(r.root/'lab.json').read_bytes()
    r.do('aCache')
    r.close()
    (r.root/'lab.json').write_bytes(old)
    raises(lambda:Ledger.open(r.root,'lab',now=r.clock),'rollback_or_conflict')
    case('N151-004','rollback_or_conflict','rollback_or_conflict')
    r=Rig(root/'dispatch-input')
    r.fill('H.42','O.42')
    r.incident('H.42')
    g=res(r.approval('H.42'),'intent_only')['grant']
    job=res(r.reserve_replay('H.42',g),'reserved')['job']
    supplied=dict(REPLAY_IN,weights=b'replacement')
    calls=[]
    name=r.op('input_mismatch')
    rejected,empty=r.b.dispatch_replay(name,job,supplied,8,lambda *x:calls.append(x),role='student')
    case('N151-005',['dispatch_input_identity',None,0],[rejected['result'],empty,len(calls)],r)
    r.incident('H.42')
    g=res(r.approval('H.42'),'intent_only')['grant']
    job=res(r.reserve_replay('H.42',g),'reserved')['job']
    supplied=dict(REPLAY_IN)
    op=r.op('input_mutation')
    def mutate(at,name):
        if at=='after_directory_fsync' and name==op: supplied['weights']=b'replaced'
    r.b._fault=mutate
    observed,output=r.b.dispatch_replay(op,job,supplied,8,
         lambda receipt, content: {'actual':content['weights']},role='student')
    case('N151-005',['dispatch_once',True,True],[observed['result'],
         supplied['weights']!=REPLAY_IN['weights'],output['actual']==REPLAY_IN['weights']],r)
    r.close()
    r=Rig(root/'unknown-root')
    r.close()
    sibling=root/'encounter-new-root'
    sibling.mkdir(mode=0o700)
    for name in ('lab.json','lab.anchor'):
        shutil.copy2(r.root/name,sibling/name)
    raises(lambda:Ledger.open(sibling,'lab',now=r.clock),'incompatible_project_state')
    case('N151-004','copied registry rejected','copied registry rejected')
    r=Rig(root/'recomputed-envelope')
    r.do('aCache')
    r.close()
    file=r.root/'lab.json'
    env=json.loads(file.read_bytes())
    env['state']['results']['aCache']['artifacts']['evidence']=D('mutated')
    env['sha256']=digest(env['state'])
    file.write_text(json.dumps(env))
    raises(lambda:Ledger.open(r.root,'lab',now=r.clock),'rollback_or_conflict')
    case('N151-004','same-sequence drift rejected','same-sequence drift rejected')

def main():
    p=ArgumentParser()
    p.add_argument('--envelopes',type=Path)
    p.add_argument('--child-crash',type=Path)
    p.add_argument('--second',type=Path)
    ns=p.parse_args()
    if ns.second:
        try: Ledger.open(ns.second,'lab',now=Clock())
        except LedgerError as e: print(str(e))
        return
    if ns.child_crash:
        fixture=Rig(ns.child_crash)
        j=res(fixture.reserve('aCache'),'reserved')['job']
        role=fixture.b.plan.access_policy('aCache')['actor']
        op=fixture.op('start')
        res(fixture.b.start(op,j,role=role),'dispatch_once')
        print(json.dumps(dict(job=j,start=op,role=role)),flush=True)
        os._exit(42)
    if ns.envelopes:
        ns.envelopes.mkdir(exist_ok=False)
    with TemporaryDirectory() as d:
        root=Path(d)
        for fn in (cents,controls,locks,persistence,recovery):
            fixture=root/fn.__name__
            fixture.mkdir(mode=0o700)
            fn(fixture,ns.envelopes)
        extra(root)
    check({f'C{i:02d}' for i in range(1,36)}<=set(CASES),set(CASES))
    print(json.dumps(dict(engine='synthetic only',cases=CASES),indent=2))

if __name__=='__main__':
    main()
