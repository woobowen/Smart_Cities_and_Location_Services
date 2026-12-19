"""Synthetic B4 C26–30. Same ledger and process-local callback as normal cases."""
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json

import b4
from ledger import Ledger, digest
from resource_policy import GraphInput, fixture_facts
from test_lifecycle import ART, D, LARGE, Rig
from test_spatial_support import score, statement
from test_workload import work_receipt


@contextmanager
def fixture():
    with TemporaryDirectory() as temp:
        r = Rig(Path(temp)/'only', tier='floor')
        try:
            r.fill('bSpatial')
            yield r
        finally:
            r.close()


def reopen(r):
    r.close()
    r.b = Ledger.open(r.root, 'lab', now=r.clock)
    r.authorize('B')


def meter(r, kind):
    r.clock.tick()
    t = r.clock.value
    graph = r.b.snapshot()['results']['bGraph']
    g = GraphInput(D('teacher road'), D('exact station order'), digest(graph['artifacts']),
                   graph['id'], graph['science'], t+20, ('B-tree',))
    if kind in ('raw','off'):
        g = None
    elif kind == 'expired':
        g = replace(g, expires=t)
    elif kind == 'window':
        g = replace(g, expires=t+1)
    elif kind == 'purpose':
        g = replace(g, purposes=('B-graph',))
    elif kind != 'certified':
        g = replace(g, **{kind:D('another')})
    facts = fixture_facts('floor', t, t+500, D('device'), b_road=kind=='raw',
                          derived_graph=g)
    op = r.op('meter')
    assert r.b.measure(op, D(op), LARGE, t+500, device=D('device'), facts=facts)['result']=='measured'


def launch(r, key, *, expect='allowed', revoke=False, after=False, **options):
    role = r.b.plan.access_policy(key)['actor']
    preview = r.b.cost_quote(key, role=role)
    res = r.reserve(key)
    calls = []
    assert preview['result'] == expect and res['result'] == ('reserved' if expect=='allowed' else expect), (preview,res)
    if 'job' not in res:
        return {'quote':preview,'reservation':res,'calls':calls}
    run = res['job']
    if revoke:
        meter(r,'off')
    def execute(receipt):
        calls.append(receipt)
        if after:
            meter(r,'off')
        return ART if r.b.plan.rows[key].get('pool') else {'evidence': b'ok'}
    started, data = r.b.dispatch(r.op('start'),run,execute,role=role)
    status = dict(quote=preview, reservation=res, calls=calls, start=started)
    if revoke:
        assert started['result']=='resources_changed' and not calls
        assert r.b.snapshot()['jobs'][run]['state']=='cancelled'
        return status
    assert started['result']=='dispatch_once' and len(calls)==1
    job = r.b.snapshot()['jobs'][run]
    assert calls[0].get('features') == job['quote']['basis'].get('features')
    status['finish'] = r.b.finish(r.op('finish'),run,data,lambda *_:True,role=role,
                                  work=work_receipt(run,job), **statement(r.b,key,**options))
    assert status['finish']['result']==('resources_changed' if after else 'committed'), status
    return status


def decide(r, winners, *, outcome='run', challenge=False):
    r.authorize('B', facts={'eligiblePair' if outcome != 'skip' else 'noPair'})
    data = statement(r.b,'mix',outcome,winners=winners)['selection']
    proof = D('+'.join(winners))
    observations = []
    if challenge:
        for case, bad in [('opaque', None), ('declaration',data | {'uses_road':not data['uses_road']}),
                          ('reordered',data | {'groups':data['groups'][:1]+data['groups'][:0:-1]}),
                          ('stale',data | {'inputs':data['inputs'] | {'bTime':D('bad')}}),
                          ('scope',data | {'route':'time'})]:
            obs = r.b.decide(r.op('bad'),'mix',outcome,proof,selection=bad)
            assert obs['result']=='feature_evidence' and not r.b.snapshot()['decisions']
            observations.append(dict(case=case,result=obs))
    assert r.b.decide(r.op('decide'),'mix',outcome,proof,selection=data)['result']=='decided'
    r.authorize('B')
    return dict(negative=observations, selection=data)


KEY = 'mix.inner.in.42'


def contrast(winners):
    with fixture() as r:
        out = decide(r,winners,challenge=True)
        assert out['selection']['groups']==['F0',*winners]
        meter(r,'off')
        spatial = 'F4' in winners
        assert r.b.precheck(KEY)==('road_input' if spatial else 'allowed')
        reopen(r)
        assert r.b.precheck(KEY)=='resources'
        meter(r,'off')
        out['after_reopen'] = launch(r,KEY,expect='road_input' if spatial else 'allowed')
        if spatial:
            for kind in ('station_order','purpose','source','artifact','science','run','expired','window'):
                meter(r,kind)
                out[kind] = launch(r,KEY,expect='resource_window' if kind=='window' else 'road_input')
            meter(r,'certified')
            assert r.b.precheck('bGraphCal',role='calibrator')=='road_input'
            out['queue'] = launch(r,KEY,revoke=True)
            meter(r,'certified')
            out['success'] = launch(r,KEY)
        assert KEY in r.b.valid()
        initial = r.b.snapshot()['results'][KEY]['id']
        assert r.incident(KEY,'damaged')['result']=='incident'
        meter(r,'off')
        # A validation replay is an A-only operation. Recovering the original
        # B bytes neither recomputes a feature nor grants downstream access.
        assert r.restore(KEY)['result']=='restored'
        assert r.b.snapshot()['results'][KEY]['id']==initial
        out['child_after_restore'] = launch(r,'mix.development.in.42',expect='road_input' if spatial else 'allowed')
        return out


def downstream(winners, *, mixed=4, spatial=True, outcome='run'):
    with fixture() as r:
        out = decide(r,winners,outcome=outcome)
        if outcome=='run':
            r.fill(*r.b.plan.graph['featureChoice'])
        launch(r,'featureChoice',mix=mixed)
        out['selected'] = r.b.snapshot()['results']['featureChoice']['selection']
        assert out['selected']['uses_road']==spatial
        meter(r,'off')
        key = 'depth6.inner.in.42'
        out['tune'] = launch(r,key,expect='road_input' if spatial else 'allowed')
        meter(r,'raw')
        r.fill(*r.b.plan.graph['bTune'])
        launch(r,'bTune',tuning=3)
        out['X'] = r.b.snapshot()['results']['bTune']['selection']
        assert out['X']['tuning']=='depth6' and out['X']['uses_road']==spatial
        r.fill('bGap','bGnn')
        assert r.freeze('B')['result']=='frozen'
        reopen(r)
        meter(r,'off')
        expected = 'road_input' if spatial else 'allowed'
        out['confirm'] = launch(r,'Xcheck.confirm.in.42',expect=expected)
        assert r.b.precheck('gapcheck.confirm.in.42')=='allowed'
        meter(r,'raw')
        r.fill('bConfirm')
        meter(r,'off')
        out['submission'] = launch(r,'Xsubmit.submit.in.42',expect=expected)
        meter(r,'raw')
        r.fill('bSubmit')
        meter(r,'off')
        out['template'] = launch(r,'bTemplate',expect=expected)
        assert 'bTune' in r.b.valid()
        return out


def ranking():
    rows = {k:score(13) for k in ('F0',*b4.SINGLES)}
    rows.update({'F0+F1':score(7), 'F0+F2':score(7), 'F0+F3':score(8,1)})
    assert b4.pair_choice(rows,True)[2]==['F0+F1','F0+F3']
    rows['F0+F2']['guards'][4] = 20
    rows['F0+F3'] = score(13,1)
    rows['F0+F4'] = score(8)
    ranked, days, pair = b4.pair_choice(rows,True)
    assert pair==ranked==['F0+F1','F0+F4'] and set(days.values())=={12}
    rows['F0+F4']['guards'][5]=None
    assert not b4.pair_choice(rows,True)[2]
    rows['F0+F4'] = score(13)
    rows['F0+F4']['daily'][0]-=1
    rows['F0+F4']['guards'][:2]=[sum(rows['F0+F4']['daily'])/7]*2
    assert not b4.passes(rows['F0+F4'],rows['F0'])
    return dict(same_peak=pair, guard_rejection=True, leave_one_day_gate=True)


if __name__=='__main__':
    out = dict(ranking=ranking())
    for pair in [('F1','F2'),('F1','F4'),('F4','F1'),('F2','F1')]:
        out['+'.join(pair)] = contrast(pair)
    out['combined'] = downstream(('F1','F4'))
    out['fallback_time'] = downstream(('F1','F4'),mixed=14,spatial=False)
    out['fallback_space'] = downstream(('F4','F1'),mixed=14)
    out['single_space'] = downstream(('F4',),outcome='skip')
    with fixture() as r:
        decide(r,('F4','F1'))
        out['during_execution'] = launch(r,KEY,after=True)
        assert KEY not in r.b.valid()
        assert r.reserve(KEY)['result']=='already_claimed'
    print(json.dumps(out,sort_keys=True))
