"""Offline policy and ledger resource checks with explicit synthetic facts."""
from dataclasses import replace
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from resource_policy import (Device, GIB, MIB, PURPOSES, TIER_LIMITS, admission,
                             execution_blocker, fixture_facts, measurement, quote, settlement_cost)
from routes import CurrentPlan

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
        q = r.b.snapshot()['jobs'][receipt['job']]['cost']
        op = r.op('overuse')
        settled = r.b.finish(op, receipt['job'], data, lambda *_:True, role=role, usage=q | {'disk_bytes':60})
        same = r.b.finish(op, receipt['job'], data, lambda *_:True, role=role, usage=q | {'disk_bytes':60})
        snapshot = r.b.snapshot()
        check('T24-overspend-isolated-retained', [settled['result'],same==settled,
              snapshot['jobs'][receipt['job']]['settled_cost']['disk_bytes'],'K.42' in r.b.valid(),
              len([e for e in snapshot['events'] if e['op']==op])],
              ['actual_cost_exceeds_quote',True,60,False,1], events=snapshot['events'][-4:])
        check('T24-late-conflicting-usage', denial(lambda:r.b.finish(op,receipt['job'],data,lambda *_:True,
                    role=role,usage=q | {'disk_bytes':59})), 'operation_conflict')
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
    print(json.dumps({'mode':'synthetic policy and ledger','results':RESULTS}, indent=2))
