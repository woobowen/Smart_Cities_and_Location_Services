"""Offline policy and ledger resource checks with explicit synthetic facts."""
from dataclasses import replace
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from resource_policy import (Device, GraphInput, GIB, MIB, PURPOSES, TIER_LIMITS, admission,
                             execution_blocker, fixture_facts, measurement, quote, settlement_cost)
from routes import CurrentPlan
from test_workload import batch_count, parts, work_receipt

RESULTS = {}


def check(name, actual, expected, **evidence):
    RESULTS[name] = {'actual': actual, 'expected': expected, **evidence}
    assert actual == expected, (name, actual, expected, evidence)


def denial(call):
    try:
        call()
    except (ValueError, RuntimeError) as error:
        return str(error)
    return None


def label(facts):
    a = admission(facts)
    return [a['A_compute'], a['B_development'], a['B_spatial'], a['TEXT'], a['G3']]


def synthetic_policy():
    device = Device('card-a', 'gpu', 1000, tuple(sorted(PURPOSES)), reserved_mib=10000)
    other = replace(device, id='card-b')
    f = fixture_facts('floor', 100, 1000, 'cpu-a')
    cpu = f.devices[0]
    yes = [True, True, True, True]
    none = ['BLOCKED', False, False, False, False]
    for name, cfg, expected in (
        ('no-device', replace(f, devices=()), none),
        ('withdrawn-last-card', replace(f, devices=(replace(device, allocated=False),)), none),
        ('vram-short-1MiB', replace(f, devices=(replace(device, reserved_mib=9999),)), none),
        ('cpu-unproven', replace(f, devices=(replace(cpu, cpu_feasible=False),)), none),
        ('cpu-eligible', f, ['QUALIFIED_CPU_SERIAL', *yes]),
        ('one-gpu-exact', replace(f, devices=(device,)), ['QUALIFIED_GPU_SERIAL', *yes]),
        ('two-gpu-default-serial', replace(f, devices=(device, other)), ['QUALIFIED_GPU_SERIAL', *yes]),
        ('two-gpu-independent', replace(f, devices=(device, other), parallel_proof=True, both_jobs_independent=True),
         ['QUALIFIED_GPU_PARALLEL', *yes]),
        ('one-gpu-lost', replace(f, devices=(device, replace(other, allocated=False)), parallel_proof=True,
                                 both_jobs_independent=True), ['QUALIFIED_GPU_SERIAL', *yes]),
        ('gaps-activity', replace(f, event_source_admitted=False), ['QUALIFIED_CPU_SERIAL', True, True, False, False]),
        ('gaps-model', replace(f, encoder_present=False), ['QUALIFIED_CPU_SERIAL', True, True, False, False]),
        ('gaps-model-qualification', replace(f, encoder_qualified=False),
         ['QUALIFIED_CPU_SERIAL', True, True, False, False]),
        ('gaps-generator', replace(f, generator_present=False), ['QUALIFIED_CPU_SERIAL', True, True, True, False]),
        ('non-synthetic', replace(f, mode='live'), none),
    ):
        check(name, label(cfg), expected, admission=admission(cfg))
    check('duplicate-card', denial(lambda: admission(replace(f, devices=(device, device)))), 'duplicate_device')
    check('unknown-B-with-reserve', label(replace(f, b_tree_estimate_s=None, b_graph_estimate_s=None)),
          ['QUALIFIED_CPU_SERIAL', False, False, True, True])
    check('unknown-B-no-reserve', label(replace(f, b_tree_estimate_s=None, b_graph_estimate_s=None, dedicated_B_s=0)), none)
    f = replace(f, wall_deadline=10000, spent_project_s=60, unclosed_project_s=20, a_estimate_s=120,
                b_tree_estimate_s=80, b_graph_estimate_s=20, dedicated_B_s=140, consumed_B_s=10,
                total_project_s=700, other_outstanding_s=50)
    a = admission(f)
    # independent arithmetic: 60+20+105+150+max(140-10,100+25)+50 = 515
    check('reserve-and-wrapup-arithmetic', [a['B_reserved_seconds'], a['wrapup_seconds'], a['total_project_s_required']],
          [130, 105, 515])
    fit = CurrentPlan('floor')
    a = measurement('floor', f, now=100, expires=1000, device=cpu.id)
    row, rule = fit.rows['K.42'], fit.access_policy('K.42')
    price = quote('K.42', row, rule, a)
    check('A-86-day-fit-quote', price['cost'], {'batches': 12540, 'seconds': 1, 'disk_bytes': 48,
          'ram_bytes': 128, 'vram_bytes': 0, 'temp_bytes': 8}, price=price)
    b = quote('HBB.42', fit.rows['HBB.42'], fit.access_policy('HBB.42'), a)
    check('A-80-day-fit-quote', b['cost']['batches'], 11760, price=b)
    for replay_batch, batches in ((8, 26), (16, 13)):
        replay = quote('K.42', row, rule, a, replay_batch=replay_batch)
        check('replay-at-' + str(replay_batch), replay['cost']['batches'], batches, price=replay)
    check('uncalibrated-oversized-batch', denial(lambda: quote('K.42', row, rule, a, replay_batch=204)), 'replay_batch')
    gpu_a = measurement('floor', replace(f, devices=(device,)), now=100, expires=1000, device=device.id)
    check('explicit-gpu-fit-vram', quote('K.42', row, rule, gpu_a)['cost']['vram_bytes'], 8000 * MIB)
    check('registration-no-arbitrary-pool', quote('gReg', fit.rows['gReg'], fit.access_policy('gReg'), None)['cost'],
          dict.fromkeys(price['cost'], 0))
    check('fit-reference-wrong-direction', denial(lambda: quote('K.42', row | {'output':'in'}, rule, a)), 'invalid_A_fit_identity')
    check('require-current-allocation', denial(lambda: quote('K.42', row, rule, None)), 'resources')
    check('wrong-signed-tier', denial(lambda: measurement('extended', f, now=100, expires=1000, device=cpu.id)),
          'resource_measurement_binding')
    check('no-mode-escape', denial(lambda: measurement('floor', replace(f, mode='live'), now=100, expires=1000, device=cpu.id)),
          'resource_measurement_binding')
    oversized = replace(f, user_disk_b=40 * GIB, disk_free_b=80 * GIB, planned_disk_b=30 * GIB)
    cap = admission(oversized)
    check('tier-storage-veto', [cap['disk_bytes'], cap['TEXT'], cap['blockers']], [6 * GIB, False, ['storage_headroom']])
    oversized = replace(oversized, planned_disk_b=2 * GIB)
    cap = measurement('floor', oversized, now=100, expires=1000, device=cpu.id)
    check('tier-storage-enforced-at-operation', execution_blocker('K.42',row,rule,cap,
          price['cost'] | {'disk_bytes':30 * GIB},now=100,expires=1000,start=True), 'admitted_disk_capacity')
    check('wall-time-at-start', execution_blocker('K.42',row,rule,a,price['cost'] | {'seconds':3600},
          now=999,expires=1000,start=True), 'resource_window')
    check('exact-expiry-start', execution_blocker('K.42',row,rule,a,price['cost'],now=999,expires=1000,start=True), 'resource_window')
    check('before-expiry-start', execution_blocker('K.42',row,rule,a,price['cost'],now=998,expires=1000,start=True), None)
    check('at-expiry-finish', execution_blocker('K.42',row,rule,a,price['cost'],now=1000,expires=1000,start=False), 'resource_window')
    # The selected device, not just the present inventory, must match purpose.
    text_only = replace(cpu, purposes=('TEXT',))
    inventory = replace(f, devices=(text_only, device))
    a = measurement('floor', inventory, now=100, expires=1000, device=cpu.id)
    check('branch-capable-inventory-wrong-selected-device', [a['executable']['A'],
          execution_blocker('K.42',row,rule,a,price['cost'],now=100,expires=1000,start=True)], [True, 'no_qualified_device'])
    no_text = replace(f, encoder_qualified=False)
    a = measurement('floor', no_text, now=100, expires=1000, device=cpu.id)
    check('numeric-cannot-grant-H', execution_blocker('H.42',fit.rows['H.42'],fit.access_policy('H.42'),a,
          price['cost'],now=100,expires=1000,start=True), 'resource_capability')
    cf = quote('K.42', row, rule, a)['cost']
    payload = {'validation': b'synthetic'}
    check('unsupported-usage-keeps-quote', settlement_cost(cf,payload), (cf,None))
    reported = cf | {'seconds':2, 'disk_bytes':80}
    check('overage-retained', settlement_cost(cf,payload,reported), (reported,'actual_cost_exceeds_quote'))
    actual = cf | {'disk_bytes':9}
    check('trusted-usage-reduces-reservation', settlement_cost(cf,payload,actual), (actual,None))
    check('underreported-output-keeps-prepaid', settlement_cost(cf,payload,actual|{'disk_bytes':8}),
          (cf,'usage_below_evidence'))
    check('payload-overage-without-trusted-usage', settlement_cost(cf,{'validation':b'*'*50}),
          (cf|{'disk_bytes':50},'actual_disk_exceeds_quote'))
    check('malformed-usage-stays-prepaid', settlement_cost(cf,payload,cf|{'seconds':True}), (cf,'usage_identity'))


def independent_tiers():
    # This path never calls quote() or plan.budget(). Count fit keys and calculate
    # the shared model parameters from the public route rows independently.
    expected = {'floor': (38,8,9,55,112566,12360,234,57600,6),
                'recommended': (46,24,33,103,414042,45420,858,172800,10),
                'extended': (46,30,45,121,565170,61980,1170,259200,14)}
    for tier, ceiling in expected.items():
        rows = list(CurrentPlan(tier).rows.values())
        a = [r for r in rows if r.get('pool') == 'A']
        samples = [17 * row['days'] for row in a]
        train = sum((n + 7) // 8 for n in samples) * 60
        hold = len(a) * (26 * 60 + 54)
        updates = sum((n + 63) // 64 for n in samples) * 60
        trees, graphs = (sum(r.get('pool') == pool for r in rows) for pool in ('tree','graph'))
        caps = TIER_LIMITS[tier]
        check('public-tiers-'+tier, (trees,graphs,len(a),trees+graphs+len(a),train+hold,
              updates,len(a)*26,caps['seconds'],caps['disk_bytes']//GIB), ceiling)


def synthetic_ledger(root, envelopes=None):
    from test_lifecycle import ART, COST, D, LARGE, Rig

    def sample(rig, amounts, *, ttl=2000, change=None):
        rig.clock.tick()
        now = rig.clock.value
        op = rig.op('resource-test')
        device = D('device')
        facts = fixture_facts('floor', now, now + ttl, device)
        if change is not None:
            facts = change(facts)
        return rig.b.measure(op, D(op), amounts, now + ttl, device=device, facts=facts)

    r = Rig(root/'fit', tier='floor')
    try:
        r.fill('aReady')
        policy = r.b.plan.access_policy('K.42')
        role = policy['actor']
        offer = r.b.cost_quote('K.42', role=role)['quote']
        full = offer['cost']
        sample(r, LARGE | {'batches':0, 'disk_bytes':0})
        bad = r.reserve('K.42', {'seconds':1, 'ram_bytes':128})
        check('T16-old-underquote-blocked', [bad['result'], len([j for j in r.b.snapshot()['jobs'].values() if j['fit']])],
              ['quote_mismatch',0], recent_events=r.b.snapshot()['events'][-2:])
        selected=r.b.snapshot()['events'][-2]['intent']['authority']
        check('T60-upper-label-does-not-overrule-current-limits', [selected['A_compute'],
              r.b.precheck('K.42',role=role), r.reserve('K.42')['result']],
              ['QUALIFIED_CPU_SERIAL','current_batches','current_batches'])
        for field in ('batches', 'disk_bytes', 'temp_bytes'):
            altered = full | {field:0}
            check('T17-underquote-'+field, r.reserve('K.42', altered)['result'], 'quote_mismatch')

        def select_gpu(f):
            gpu = Device(D('device'), 'gpu', f.wall_deadline, tuple(sorted(PURPOSES)), reserved_mib=10000)
            return replace(f, devices=(gpu,))

        sample(r, LARGE | {'vram_bytes':9000*MIB}, change=select_gpu)
        full = r.b.cost_quote('K.42', role=role)['quote']['cost']
        check('T17-GPU-underquote', r.reserve('K.42', full | {'vram_bytes':0})['result'], 'quote_mismatch')
        for field, value in full.items():
            assert value > 0, (field, full)
            for suffix, amount in (('minus-one',value-1),('zero',0),('unknown',None)):
                trial = full.copy()
                if amount is None:
                    del trial[field]
                else:
                    trial[field] = amount
                sample(r, trial, change=select_gpu)
                check('T20-'+field+'-'+suffix, r.reserve('K.42')['result'], 'current_'+field)
        for value in (True,-1,float('inf'),2**63):
            check('T20-malformed-'+str(value), denial(lambda: r.reserve('K.42', full|{'seconds':value})), 'invalid_cost')
        check('T18-wrong-role', r.reserve('K.42', full, role='student')['result'], 'role')
        sample(r, full, change=select_gpu)
        receipt = r.reserve('K.42', full)
        check('T20-all-exact', receipt['result'], 'reserved', job=r.b.snapshot()['jobs'][receipt['job']])
        # This checks actual inventory withdrawal at the ledger entrypoint,
        # after valid prepayment, with a callback count as well as qualification.
        sample(r, full, change=lambda f:replace(select_gpu(f), devices=()))
        called = []
        started, result = r.b.dispatch(r.op('withdrawn'), receipt['job'], lambda row: called.append(row), role=role)
        check('T53-last-card-withdrawn-after-reserve', [started['result'],len(called),result,
              r.b.snapshot()['jobs'][receipt['job']]['state']], ['resources_changed',0,None,'cancelled'])
        check('T60-qualification-denies-direct-reserve', r.reserve('K.42')['result'], 'no_qualified_device')
        check('T60-live-denied', denial(lambda: sample(r, full, change=lambda f:replace(f, mode='live'))),
              'resource_measurement_binding')
        sample(r, LARGE)
        receipt = r.reserve('K.42')
        called = []
        def execute(row):
            called.append(row['job'])
            return ART
        started, data = r.b.dispatch(r.op('eligible'), receipt['job'], execute, role=role)
        check('T16-legal-exactly-one-callback', [started['result'],len(called)], ['dispatch_once',1])
        work = work_receipt(receipt['job'], r.b.snapshot()['jobs'][receipt['job']], epochs=60)
        q = r.b.snapshot()['jobs'][receipt['job']]['cost']
        op = r.op('overuse')
        settled = r.b.finish(op, receipt['job'], data, lambda *_:True, role=role, usage=q | {'disk_bytes':60}, work=work)
        same = r.b.finish(op, receipt['job'], data, lambda *_:True, role=role, usage=q | {'disk_bytes':60}, work=work)
        snapshot = r.b.snapshot()
        check('T24-overspend-isolated-retained', [settled['result'],same==settled,
              snapshot['jobs'][receipt['job']]['settled_cost']['disk_bytes'],'K.42' in r.b.valid(),
              len([e for e in snapshot['events'] if e['op']==op])],
              ['actual_cost_exceeds_quote',True,60,False,1], events=snapshot['events'][-4:])
        check('T24-late-conflicting-usage', denial(lambda:r.b.finish(op,receipt['job'],data,lambda *_:True,
                    role=role,usage=q | {'disk_bytes':59},work=work)), 'operation_conflict')
    finally:
        r.close(envelopes/'fit-and-overspend.json' if envelopes else None)

    r = Rig(root/'admission', tier='floor')
    try:
        sample(r, LARGE, change=lambda f:replace(f, devices=()))
        started = r.do('gReg')
        check('T19-free-registration-without-device', not any(r.b.snapshot()['jobs'][started]['cost'].values()), True)
        check('T53-A-cache-no-device', r.reserve('aCache')['result'], 'no_qualified_device')
        clk = r.clock.value
        sample(r, COST, change=lambda f:replace(f, devices=(replace(f.devices[0],expires=clk+6),)))
        job = r.reserve('aCache')['job']
        r.clock.tick()
        called = []
        start,_ = r.b.dispatch(r.op('deadline'), job, lambda record:called.append(record))
        check('T57-device-deadline-after-reservation', [start['result'],len(called)], ['resource_window',0])
        sample(r, COST)
        check('T57-fresh-admissible-proof', r.reserve('aCache')['result'], 'reserved')
    finally:
        r.close(envelopes/'device-admission.json' if envelopes else None)

    r=Rig(root/'B-reserve',tier='floor')
    try:
        sample(r,LARGE,change=lambda f:replace(f,dedicated_B_s=30,b_tree_estimate_s=None,b_graph_estimate_s=None))
        r.fill('bBase','bTreeCal','aCache')
        expected=r.reserve('F0.inner.in.42')['result']
        check('T58-B-unknown-A-and-preparation-available', [expected,{'aCache','bBase','bTreeCal'}<=r.b.valid()],
              ['resource_capability',True], measurement=r.b.snapshot()['samples'])
        sample(r,LARGE)
        r.do('F0.inner.in.42')
        check('T58-measured-B-resumes-original-opportunity','F0.inner.in.42' in r.b.valid(),True)
    finally:
        r.close(envelopes/'B-reserve.json' if envelopes else None)

    uncapped_input=LARGE|{'disk_bytes':40*GIB}
    r=Rig(root/'storage-tier',tier='floor',total=uncapped_input)
    try:
        sample(r,LARGE|{'disk_bytes':80*GIB},change=lambda f:replace(f,user_disk_b=40*GIB,disk_free_b=80*GIB))
        prior=r.b.snapshot()
        rejection=r.reserve('aCache',COST|{'disk_bytes':30*GIB})
        after=r.b.snapshot()
        check('T56-overlarge-caller-disk-request-after-admission',[rejection['result'],len(after['jobs'])-len(prior['jobs'])],
              ['quote_mismatch',0], recent_events=after['events'][-2:])
        r.do('aCache')
        check('T56-normal-admitted-sized-request','aCache' in r.b.valid(),True)
    finally:
        r.close(envelopes/'storage-tier.json' if envelopes else None)

    r=Rig(root/'external-consumption',tier='floor')
    try:
        def external(f, spent=80, total=100):
            return replace(f,spent_project_s=spent,total_project_s=total,a_estimate_s=1,
                           b_tree_estimate_s=None,b_graph_estimate_s=None)
        sample(r,LARGE,change=external)
        r.do('aCache')
        check('T58-site-consumption-persists-after-admission',r.reserve('aBase')['result'],
              'admitted_project_seconds')
        # 84 settled + 16 wrap-up + 2 estimated A + 1 protected B = 103.
        sample(r,LARGE,change=lambda f:external(f,spent=84,total=104))
        r.do('aBase')
        recent=list(r.b.snapshot()['samples'].values())[-1]
        check('T58-no-double-charge-of-site-and-local-consumption',[recent['external_seconds'],
              recent['baseline']['seconds'],'aBase' in r.b.valid()],[80,4,True])
    finally:
        r.close(envelopes/'external-consumption.json' if envelopes else None)

    r=Rig(root/'encoder-withdrawal',tier='floor')
    try:
        def without_encoder(f):
            return replace(f,encoder_present=False,encoder_qualified=False)
        sample(r,LARGE,change=without_encoder)
        r.fill('aBase','gReg')
        check('T55-A-readiness-without-encoder', {'aCache','aBase','gReg'}<=r.b.valid(),True)
        sample(r,LARGE)
        r.fill('aReady')
        sample(r,LARGE,change=without_encoder)
        check('T55-fresh-encoder-withdrawal-after-aReady-K',r.reserve('K.42')['result'],'resource_capability')
        sample(r,LARGE)
        r.do('K.42')
        sample(r,LARGE,change=without_encoder)
        check('T55-fresh-encoder-withdrawal-after-K-H',r.reserve('H.42')['result'],'resource_capability')
        sample(r,LARGE)
        r.fill('aCost','gDev')
        lock=r.freeze('A')['manifest']
        r.authorize('A')
        r.do('aHeldText')
        sample(r,LARGE,change=without_encoder)
        check('T55-fresh-encoder-withdrawal-after-lock-A7',r.reserve('aScore')['result'],'resource_capability')
        sample(r,LARGE)
        r.fill('gReplay')
        run=r.b.snapshot()['results']['H.42']['id']
        sample(r,LARGE,change=lambda f:replace(without_encoder(f),devices=()))
        before=r.b.path.read_bytes()
        hit=r.b.hot_reader(role='planner',manifest=lock)('H.42',run)
        check('T55-hot-read-after-device-and-encoder-withdrawal',
              [hit,before==r.b.path.read_bytes(),r.reserve('gLive')['result']],
              [{'result':'same_run','run':run},True,'no_qualified_device'])
    finally:
        r.close(envelopes/'encoder-withdrawal.json' if envelopes else None)

    for name, alternate, independent, expected in (
            ('same-card',False,True,'device_busy'),
            ('two-cards-default-serial',True,False,'device_busy'),
            ('two-cards-proven-independent',True,True,'dispatch_once')):
        pools=LARGE | {'vram_bytes':20000*MIB}
        r = Rig(root/name, tier='floor', total=pools)
        try:
            r.fill('bSource')
            def twin(f):
                gpu = Device(D('device'), 'gpu', f.wall_deadline, tuple(sorted(PURPOSES)), reserved_mib=10000)
                return replace(f, devices=(gpu,replace(gpu,id=D('other'))),
                               parallel_proof=independent,both_jobs_independent=independent)
            sample(r,pools,change=twin)
            first=r.b.reserve(r.op('parallel_A'),'aCache')['job']
            second=r.b.reserve(r.op('parallel_B'),'bTreeCal',role='calibrator',
                               device=D('other' if alternate else 'device'))['job']
            invoked=[]
            def execute(row):
                invoked.append(row['synthetic_device'])
                return {'evidence':b'ok'}
            started,a=r.b.dispatch(r.op('dispatch_A'),first,execute)
            assert started['result']=='dispatch_once',started
            started,b=r.b.dispatch(r.op('dispatch_B'),second,execute,role='calibrator')
            check('T54-ledger-'+name,[started['result'],len(invoked)],[expected,1+(expected=='dispatch_once')],
                  invoked=invoked.copy(), prior_events=r.b.snapshot()['events'][-3:])
            assert r.b.finish(r.op('finish_A'),first,a,lambda *_:True)['result']=='committed'
            if expected=='device_busy':
                started,b=r.b.dispatch(r.op('dispatch_B_after_A'),second,execute,role='calibrator')
                check('T54-queued-fallback-'+name, [started['result'],len(invoked)], ['dispatch_once',2])
            assert r.b.finish(r.op('finish_B'),second,b,lambda *_:True,role='calibrator')['result']=='committed'
        finally:
            r.close(envelopes/(name+'.json') if envelopes else None)


def actual_fit(rig, key, *, usage='no-report', epochs=1, best=None, alter=None):
    from test_lifecycle import ART, D
    role = rig.b.plan.access_policy(key)['actor']
    claim = rig.reserve(key)
    if claim['result'] != 'reserved':
        return claim['result'], None, None
    job_id = claim['job']
    job = rig.b.snapshot()['jobs'][job_id]
    observed = []
    def execute(receipt):
        assert receipt['job'] == job_id
        sensed = work_receipt(job_id, job, epochs, best_round=best)
        observed.append(sensed)
        return ART
    start, outputs = rig.b.dispatch(rig.op('resource-executor'), job_id, execute, role=role)
    assert start['result'] == 'dispatch_once' and len(observed) == 1
    work = observed[0] if alter is None else alter(observed[0])
    report = None if usage=='no-report' else job['cost'] | {'batches':usage}
    actual = rig.b.finish(rig.op('resource-finish'), job_id, outputs,
              lambda j, h: j['reported_work'] == work and h == {k:D(v.decode()) for k,v in ART.items()},
              role=role, usage=report, work=work)
    return actual['result'], job_id, observed[0]


def execution_obligations(root, envelopes):
    from test_lifecycle import ART, D, LARGE, Rig
    from ledger import digest
    for remaining, expected in [(4,'resource_window'), (5,'resource_wall_obligations'), (100,'reserved')]:
        r=Rig(root/('wall-'+str(remaining)),tier='floor')
        try:
            r.clock.tick()
            now=r.clock.value
            expires=now+100
            facts=fixture_facts('floor',now,expires,D('device'),a_estimate_s=4)
            op=r.op('window')
            assert r.b.measure(op,D(op),LARGE,expires,device=D('device'),facts=facts)['result']=='measured'
            r.clock.tick(100-remaining)
            top=admission(facts,now=r.clock.value)
            case=r.reserve('aCache')
            invoked=[]
            if 'job' in case:
                r.b.dispatch(r.op('callback'),case['job'],lambda receipt:invoked.append(receipt['job']))
            check('Q41-'+str(remaining),[case['result'],len(invoked),top['wrapup_seconds'],top['B_reserved_seconds']],
                  [expected,int(remaining==100),12,5],observed_callbacks=invoked)
        finally:
            r.close(envelopes/('wall-'+str(remaining)+'.json') if envelopes else None)
    for free in (119,120,129,130):
        r=Rig(root/('disk-'+str(free)),tier='floor')
        try:
            r.fill('aReady')
            r.clock.tick()
            now=r.clock.value
            expires=now+1000
            facts=fixture_facts('floor',now,expires,D('device'),disk_free_b=free,planned_disk_b=96)
            op=r.op('disk')
            r.b.measure(op,D(op),LARGE,expires,device=D('device'),facts=facts)
            first, _, _=actual_fit(r,'K.42')
            second, _, _=actual_fit(r,'H.42') if first=='committed' else ('no-first-fit',None,None)
            needed=(5*(48+48+8)+3)//4
            check('Q43-'+str(free),[first,second,needed],
                ['resource_admission','no-first-fit',130] if free==119 else
                ['committed','committed' if free==130 else 'current_combined_disk',130])
        finally:
            r.close(envelopes/('disk-'+str(free)+'.json') if envelopes else None)
    for free in (139,140):
        cap=LARGE|{'ram_bytes':256,'vram_bytes':20000*MIB}
        r=Rig(root/('simultaneous-disk-'+str(free)),tier='floor',total=cap)
        try:
            r.fill('H.42')
            r.clock.tick()
            now=r.clock.value
            expires=now+1000
            left=Device(D('device'),'gpu',expires,tuple(sorted(PURPOSES)),reserved_mib=10000)
            right=replace(left,id=D('other'))
            facts=fixture_facts('floor',now,expires,D('device'),disk_free_b=free,devices=(left,right),
                                parallel_proof=True,both_jobs_independent=True)
            op=r.op('parallel-disk')
            r.b.measure(op,D(op),cap,expires,device=D('device'),facts=facts)
            one=r.reserve('O.42')['job']
            denied_or_reserved=r.b.reserve(r.op('parallel-sibling'),'C.42',device=D('other'))
            sent=[]
            def execute(row):
                sent.append(row['job'])
                return ART
            first,artifact=r.b.dispatch(r.op('work-one'),one,execute)
            assert first['result']=='dispatch_once'
            two=denied_or_reserved.get('job')
            if two:
                running,second_artifact=r.b.dispatch(r.op('work-two'),two,execute)
                assert running['result']=='dispatch_once'
            observed_peak=len(sent)
            assert r.b.finish(r.op('settle-one'),one,artifact,lambda *_:True,
                work=work_receipt(one,r.b.snapshot()['jobs'][one]))['result']=='committed'
            if two:
                assert r.b.finish(r.op('settle-two'),two,second_artifact,lambda *_:True,
                    work=work_receipt(two,r.b.snapshot()['jobs'][two]))['result']=='committed'
            else:
                assert actual_fit(r,'C.42')[0]=='committed'
            check('Q44-concurrent-'+str(free),[denied_or_reserved['result'],observed_peak,
                   all(k in r.b.valid() for k in ('O.42','C.42'))],
                  ['current_combined_disk' if free==139 else 'reserved',1 if free==139 else 2,True],
                  independent_callbacks=sent)
        finally:
            r.close(envelopes/('concurrent-disk-'+str(free)+'.json') if envelopes else None)
    for qualification in ('raw','missing','certified','bad-station-artifact','wrong-order','raw-changed','expired','tree-only'):
        r=Rig(root/('road-'+qualification),tier='floor')
        try:
            r.fill('bGraph','bTime')
            r.clock.tick()
            now=r.clock.value
            expires=now+1000
            graph=r.b.snapshot()['results']['bGraph']
            derived=GraphInput(D('teacher road'),D('exact station order'),digest(graph['artifacts']),graph['id'],
                   graph['science'],expires,('B-tree','B-graph'))
            if qualification=='bad-station-artifact':
                derived=replace(derived,artifact=D('different projected graph'))
            if qualification=='wrong-order':
                derived=replace(derived,station_order=D('wrong order'))
            if qualification=='expired':
                derived=replace(derived,expires=now)
            if qualification=='tree-only':
                derived=replace(derived,purposes=('B-tree',))
            if qualification in ('raw','missing','raw-changed'):
                derived=None
            facts=fixture_facts('floor',now,expires,D('device'),
                  b_road=qualification in ('raw','raw-changed'),derived_graph=derived,
                  **({'road_station_order':D('new order')} if qualification=='raw-changed' else {}))
            op=r.op('road')
            r.b.measure(op,D(op),LARGE,expires,device=D('device'),facts=facts)
            tree, _, _=actual_fit(r,'F0+F4.inner.in.42')
            graph_permission=r.b.precheck('bGraphCal',role='calibrator')
            check('Q46-'+qualification,[tree,graph_permission,r.b.precheck('bGap')],
                  ['committed' if qualification in ('raw','certified','tree-only') else 'road_input',
                   'allowed' if qualification in ('raw','certified') else 'road_input','allowed'])
        finally:
            r.close(envelopes/('road-'+qualification+'.json') if envelopes else None)
    r=Rig(root/'zero-registration-running',tier='floor')
    try:
        r.fill('bSource')
        registration=r.reserve('bGraph')['job']
        cache=r.reserve('aCache')['job']
        observer=[]
        def callback(receipt):
            observer.append(receipt['job'])
            return {'evidence':b'ok'}
        first,result=r.b.dispatch(r.op('road-register'),registration,callback)
        assert first['result']=='dispatch_once' and result
        assert r.b.snapshot()['jobs'][registration]['state']=='running'
        second,payload=r.b.dispatch(r.op('actual-compute'),cache,callback)
        assert second['result']=='dispatch_once' and payload
        assert r.b.finish(r.op('close-compute'),cache,payload,lambda *_:True)['result']=='committed'
        assert r.b.finish(r.op('close-register'),registration,result,lambda *_:True)['result']=='committed'
        check('N153-zero-registration-does-not-occupy-device',
              [observer,sorted(j['cost']['seconds'] for j in r.b.snapshot()['jobs'].values())],
              [[registration,cache],[0,0,4]], independent_callbacks=observer)
    finally:
        r.close(envelopes/'mixed-registration.json' if envelopes else None)

def verified_workloads(root, envelopes):
    from test_lifecycle import D, LARGE, REPLAY_IN, VALIDATION, Rig
    from ledger import Ledger
    matrix = [(8,27,x) for x in (26,1,25,0,None,'missing-work')] + [
              (16,14,x) for x in (13,1,12,None)]
    matrix += [(8,52,26),(16,26,13)]
    for index, (batch, ceiling, report) in enumerate(matrix):
        r=Rig(root/f'replay-{index}',tier='floor')
        try:
            # O/C share H as a parent but are independent siblings. They
            # prove the second hold is denied on freed resources alone.
            keys=('C.42','O.42') if index in (10,11) else ('O.42','C.42')
            r.fill(*keys)
            r.measure({'seconds':40,'disk_bytes':96,'batches':ceiling,'ram_bytes':128})
            for key in keys:
                assert r.incident(key)['result']=='incident'
            observed=[]
            def replay_one(key, requested):
                role=r.b.plan.access_policy(key)['actor']
                granted=r.approval(key,batch)
                if 'grant' not in granted:
                    return granted['result']
                claim=r.reserve_replay(key,granted['grant'])
                if 'job' not in claim:
                    return claim['result']
                job_id=claim['job']
                record=r.b.snapshot()['jobs'][job_id]
                def execute(receipt, supplied):
                    assert dict(supplied)==REPLAY_IN and receipt['job']==job_id
                    proof=work_receipt(job_id,record)
                    observed.append({'run':job_id,'entry':'replay','proof':proof})
                    return VALIDATION
                start, data=r.b.dispatch_replay(r.op('replay_exec'),job_id,REPLAY_IN,batch,execute,role=role)
                assert start['result']=='dispatch_once'
                work=None if requested=='missing-work' else observed[-1]['proof']
                actual = None if requested in (None,'missing-work') else record['cost']|{'batches':requested}
                return r.b.finish(r.op('replay_done'),job_id,data,lambda j,h:j['reported_work']==work,
                     role=role,usage=actual,work=work)['result']
            first=replay_one(keys[0],report)
            second=replay_one(keys[1],len(range(0,204,batch)))
            jobs=[j for j in r.b.snapshot()['jobs'].values() if j['kind']=='replay']
            charged=sum(j['settled_cost']['batches'] for j in jobs)
            r.b.close()
            r.b=Ledger.open(r.root,'lab',now=r.clock)
            replay_count=sum(j['kind']=='replay' for j in r.b.snapshot()['jobs'].values())
            calls=[batch_count(x['proof']) for x in observed]
            expected= len(range(0,204,batch))
            good=report in (expected,None)
            check(f'Q1{9 if index>=10 else 7 if batch==8 else 8}-{index}',
                  [first,second,charged,replay_count,calls,keys[0] in r.b.valid()],
                  ['committed' if good else 'workload_identity' if report=='missing-work' else 'usage_workload_mismatch',
                   'committed' if index>=10 else 'current_batches',
                   expected*(2 if index>=10 else 1), 2 if index>=10 else 1,
                   [expected,expected] if index>=10 else [expected],good], independent_callbacks=observed)
        finally:
            r.close(envelopes/(f'work-replay-{index}.json') if envelopes else None)

    for key, total, report in [('K.42',209,1),('K.42',209,208),('K.42',209,209),
                               ('HBB.42',196,195),('HBB.42',196,196)]:
        r=Rig(root/f'epochs-{key}-{report}',tier='floor')
        try:
            r.fill(*r.b.plan.graph[key])
            result, job, observation=actual_fit(r,key,usage=report)
            account=r.b.snapshot()['jobs'][job]['settled_cost']
            check(f'Q20-{key}-{report}',[result,account['batches'],batch_count(observation)],
                  ['committed',total,total] if report==total else ['usage_workload_mismatch',total*60,total],
                  independent_work=observation)
        finally:
            r.close(envelopes/(f'work-epochs-{key}-{report}.json') if envelopes else None)
    for name, epochs, count, alter, expected in [
            ('three-epochs-best-first',3,627,None,'committed'),
            ('maximum',60,12540,None,'committed'),
            ('no-last-tail',1,209,lambda w: w|{'runs':[w['runs'][0],w['runs'][1]|{'spans':[[0,8,25]]}]},
             'workload_incomplete'),
            ('wrong-offset',1,209,lambda w:w|{'runs':[w['runs'][0]|{'spans':[[1,8,182],[1456,6,1]]},w['runs'][1]]},
             'workload_span'),
            ('different-job',1,209,lambda w:w|{'job':'f'*64},'workload_identity'),
            ('missing-validation',1,209,lambda w:w|{'runs':[w['runs'][0]]},'workload_incomplete'),
            ('overlapping-block',1,209,lambda w:w|{'runs':[w['runs'][0]|{'spans':[[0,8,100],[792,8,82],[1456,6,1]]},w['runs'][1]]},
             'workload_span'),
            ('no-completion-evidence',1,209,lambda _:None,'workload_identity')]:
        r=Rig(root/name,tier='floor')
        try:
            r.fill('aReady')
            used='no-report' if name=='no-completion-evidence' else count
            result, job, observation=actual_fit(r,'K.42',usage=used,epochs=epochs,best=1,alter=alter)
            cost=r.b.snapshot()['jobs'][job]['settled_cost']
            check('Q21-'+name,[result,cost['batches'],batch_count(observation),len(observation['runs'])],
                  [expected,count if expected=='committed' else 12540,count,epochs*2],independent_work=observation)
        finally:
            r.close(envelopes/('work-'+name+'.json') if envelopes else None)

    r=Rig(root/'partial-terminal',tier='floor')
    try:
        r.fill('aReady')
        job=r.reserve('K.42')['job']
        observed=[]
        record=r.b.snapshot()['jobs'][job]
        def interrupted(receipt):
            partial=work_receipt(job,record)
            observed.append(partial|{'runs':[partial['runs'][0]|{'spans':parts(1462,8,limit=7)}]})
        start,_=r.b.dispatch(r.op('actually_started'),job,interrupted)
        assert start['result']=='dispatch_once'
        before=r.b.fail(r.op('unverified_stop'),job,D('unresolved'))
        stop=r.op('approved_stop')
        report=record['cost']|{'batches':7,'disk_bytes':0}
        completion=lambda: r.b.fail(stop,job,D('trusted synthetic stop'),terminal=True,usage=report,
                work=observed[0],verifier=lambda j,h:j['reported_work']==observed[0] and h==D('trusted synthetic stop'))
        first=completion(); retry=completion()
        state=r.b.snapshot()['jobs'][job]
        check('Q22-partial-terminal', [before['result'],first['result'],retry==first,state['settled_cost']['batches'],
              'K.42' in r.b.valid(),r.reserve('K.42')['result'],len(observed)],
              ['unresolved','failed',True,7,False,'already_claimed',1], independent_callbacks=observed)
    finally:
        r.close(envelopes/'work-partial-terminal.json' if envelopes else None)
    r=Rig(root/'stopped-overage',tier='floor')
    try:
        r.fill('aReady')
        job_id=r.reserve('K.42')['job']
        quote=r.b.snapshot()['jobs'][job_id]['cost']
        invoked=[]
        outcome,_=r.b.dispatch(r.op('stop-overage-start'),job_id,lambda x:invoked.append(x['job']))
        assert outcome['result']=='dispatch_once'
        terminal=r.b.fail(r.op('stop-overage-settle'),job_id,D('trusted terminal meter'),terminal=True,
              usage=quote|{'seconds':quote['seconds']+2},
              verifier=lambda request, proof:proof==D('trusted terminal meter') and
                  request['reported_usage']['seconds']==quote['seconds']+2)
        post=r.b.snapshot()['jobs'][job_id]
        check('Q22-trusted-terminal-overage-without-full-work',
            [terminal['result'],post['settled_cost']['seconds'],post['settled_cost']['batches'],
             post['work_error'],len(invoked),'K.42' in r.b.valid()],
            ['failed',quote['seconds']+2,12540,'workload_identity',1,False],
            independent_callbacks=invoked)
    finally:
        r.close(envelopes/'work-stopped-overage.json' if envelopes else None)
    r=Rig(root/'frozen-confirmation',tier='floor')
    try:
        r.fill('gDev','aCost')
        assert r.freeze('A')['result']=='frozen'
        r.fill('aHeldText')
        result, job, observation=actual_fit(r,'aScore',usage=9*54)
        check('Q23-frozen-workload',[result, len(observation['runs']),batch_count(observation),
                                    r.reserve('aScore')['result']],
              ['committed',9,486,'already_claimed'],independent_work=observation)
    finally:
        r.close(envelopes/'work-frozen-confirmation.json' if envelopes else None)

def mixed_retry_and_queue(root, envelopes):
    from test_lifecycle import D, LARGE, REPLAY_IN, VALIDATION, Rig
    r=Rig(root/'independent-retry-and-queue',tier='floor')
    try:
        r.fill('O.42','C.42')
        r.authorize(ttl=2000)
        for key in ('O.42','C.42'):
            assert r.incident(key)['result']=='incident'
        r.clock.tick()
        t=r.clock.value
        expiry=t+200
        facts=fixture_facts('floor',t,expiry,D('device'),total_project_s=130)
        op=r.op('initial-short-budget')
        r.b.measure(op,D(op),LARGE|{'batches':27},expiry,device=D('device'),facts=facts)
        first=r.approval('O.42')['grant']
        job=r.reserve_replay('O.42',first)['job']
        # Capture the independent executor call before making any claim about
        # settled quantity, and retry the same start ID with the same intent.
        role=r.b.plan.access_policy('O.42')['actor']
        dispatch_id=r.op('single-handoff')
        observed=[]
        def invoke(receipt,inputs):
            proof=work_receipt(receipt['job'],r.b.snapshot()['jobs'][receipt['job']])
            observed.append((receipt['job'],batch_count(proof),proof))
            return VALIDATION
        def dispatch():
            return r.b.dispatch_replay(dispatch_id,job,REPLAY_IN,8,invoke,role=role)
        started,output=dispatch()
        repeated,_=dispatch()
        charge=r.b.snapshot()['jobs'][job]['cost']|{'batches':1}
        kwargs=dict(role=role,usage=charge,work=observed[-1][2])
        doneop=r.op('first-settlement')
        first_end=r.b.finish(doneop,job,output,lambda *_:True,**kwargs)
        old_result=r.b.finish(doneop,job,output,lambda *_:True,**kwargs)
        next_grant=r.approval('C.42')['grant']
        short=r.reserve_replay('C.42',next_grant)
        assert short['result']=='current_batches'
        r.clock.tick()
        t=r.clock.value
        expiry=t+80
        facts=fixture_facts('floor',t,expiry,D('device'),total_project_s=130)
        op=r.op('fresh-funded-sample')
        # The sample has room for two attempt records but only one new job.
        r.b.measure(op,D(op),LARGE|{'batches':52},expiry,device=D('device'),facts=facts)
        again=r.approval('C.42')['grant']
        queued=r.reserve_replay('C.42',again)['job']
        r.clock.tick(28)
        cid=r.op('too-late-in-queue')
        held, rejected=r.b.dispatch_replay(cid,queued,REPLAY_IN,8,invoke,role='batch')
        # At t+28 this grant would itself still be valid (t+40), but
        # the complete 20-second job cannot fit in its remaining window.
        assert held['result']=='replay_window' and rejected is None
        r.measure()
        last=r.approval('C.42')['grant']
        done=r.execute_replay('C.42',last)
        state=r.b.snapshot()
        check('Q50-retry-underreport-new-sample-and-queue',
            [started['result'],repeated['result'],len(observed),first_end['result'],old_result==first_end,
             state['jobs'][job]['settled_cost']['batches'],short['result'],held['result'],done['result'],
             state['jobs'][queued]['state']],
            ['dispatch_once','already_dispatched',1,'usage_workload_mismatch',True,26,'current_batches',
             'replay_window','committed','cancelled'],independent_callbacks=observed)
    finally:
        r.close(envelopes/'work-Q50-composed.json' if envelopes else None)

if __name__ == '__main__':
    options=argparse.ArgumentParser(description=__doc__)
    options.add_argument('--envelopes',type=Path)
    args=options.parse_args()
    if args.envelopes:
        args.envelopes.mkdir(exist_ok=False)
    synthetic_policy()
    independent_tiers()
    with TemporaryDirectory() as folder:
        synthetic_ledger(Path(folder),args.envelopes)
        execution_obligations(Path(folder),args.envelopes)
        verified_workloads(Path(folder),args.envelopes)
        mixed_retry_and_queue(Path(folder),args.envelopes)
    print(json.dumps({'mode':'synthetic policy and ledger','results':RESULTS}, indent=2))
