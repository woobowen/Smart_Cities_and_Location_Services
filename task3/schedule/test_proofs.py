"""Synthetic adversarial histories for resource, sender and generation identity."""
import json
import os
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from ledger import LedgerError, read_atomic
from resource_policy import fixture_facts
from test_routes import Fixture, fp


def meter(f, op, proof, amount=80, rank=None, device='CPU', end=1900, at=None, **changes):
    tier = f.ledger.snapshot()['tier']
    issued = f.clock if at is None else at
    facts = fixture_facts(tier, issued, end, fp(device), **changes)
    return f.ledger.measure(op, fp(proof), f.limits['total'] | {'seconds': amount},
                            end, measured_at=at, sequence=rank, device=fp(device), facts=facts)['result']


def rebind(root, proof, ordered, reopen):
    with closing(Fixture(root, f'token-{proof}-{ordered}-{reopen}')) as f:
        f.all_authorized()
        f.clock += 1
        initial = 1 if ordered else None
        assert meter(f, 'a', 'P1', rank=initial) == 'measured'
        assert meter(f, 'b', 'P2', 0, initial) == 'measurement_conflict'
        if reopen:
            f.reopen()
            f.authorize('A')
        if not ordered:
            f.clock += 1
        result = meter(f, 'c', proof, 79, 2 if ordered else None)
        allowed = proof == 'P3'
        assert result == ('measured' if allowed else 'measurement_conflict')
        if allowed:
            assert f.run('aCache') == 'committed'
        else:
            assert f.reserve('aCache')['result'] == 'resources'
        f.reopen()
        assert f.calls.count('aCache') == int(allowed)
        assert ('aCache' in f.ledger.valid()) == allowed
        return dict(proof=proof, ordered=ordered, reopen=reopen, result=result, calls=len(f.calls))


def issuer(root, case):
    with closing(Fixture(root, 'issuer-'+case,tier='recommended')) as f:
        f.all_authorized()
        f.clock += 1
        def interrupt(stage, op):
            if stage == 'before_replace' and op == 'meter':
                raise OSError('controlled loss')
        with patch.object(f.ledger, '_fault', interrupt):
            try:
                meter(f,'meter','id')
            except OSError:
                pass
            else:
                raise AssertionError('missing sender interruption')
        assert f.precheck('aCache') == 'resources'
        f.reopen()
        f.authorize('A')
        try:
            f.ledger.reserve('meter','aCache')
        except LedgerError as error:
            assert str(error) == 'operation_conflict'
        else:
            raise AssertionError('reused pending operation')
        if case == 'alias':
            assert meter(f,'another','same') == 'old_measurement'
            assert meter(f,'meter','id') == 'measured'
            assert f.precheck('aCache') == 'allowed'
            f.clock += 1
            assert meter(f,'rebind','same',amount=33) == 'measurement_conflict'
        elif case == 'downgrade':
            f.authorize('B')
            assert f.ledger.replan('reduce',tier='floor')['result'] == 'replanned'
            f.authorize('A')
            try:
                f.ledger.measure('meter',fp('id'),f.limits['total']|{'seconds':80},1900,device=fp('CPU'),
                                 facts=fixture_facts('recommended',f.clock,1900,fp('CPU')))
            except LedgerError as error:
                assert str(error) == 'resource_measurement_binding'
            else:
                raise AssertionError('pending receipt crossed tiers')
        else:
            changes = {'device':dict(device='other'), 'deadline':dict(end=1700), 'rank':dict(rank=20),
                       'source':dict(event_source_admitted=False)}
            assert meter(f,'new','id',**changes[case]) == 'measurement_conflict'
            assert meter(f,'meter','id') == 'measurement_conflict'
        assert f.reserve('aCache')['result'] == 'resources'
        f.clock += 1
        assert meter(f,'legit','issuer-new') == 'measured'
        assert meter(f,'delayed','late',at=f.clock-1) == 'old_measurement'
        assert f.precheck('aCache') == 'allowed'
        f.clock += 1
        assert meter(f,'rebound','late') == 'measurement_conflict'
        assert f.precheck('aCache') == 'resources'
        f.measure()
        assert f.run('aCache') == 'committed' and f.calls == ['aCache']
        return dict(case=case,calls=f.calls,receipts=len(f.ledger.snapshot()['events']))


def contrary(root, immediate):
    name = 'facts-' + str(immediate)
    with closing(Fixture(root,name,b_route='time')) as f:
        f.all_authorized()
        f.prep({'bTime'})
        f.decide('mix','run')
        key = 'mix.inner.in.42'
        fence = root/(name+'.science-pending')
        earlier = fence.read_bytes()
        replace = os.replace
        faults = []
        def interrupt(src,dst):
            if Path(dst) == fence:
                faults.append(len(faults))
                raise OSError(28, 'controlled receiver fault')
            return replace(src,dst)
        with patch.object(os, 'replace', interrupt):
            try:
                f.authorize('B', science={'noPair'})
            except OSError:
                pass
            else:
                raise AssertionError('fault not reached')
            if immediate:
                f.reopen()
            f.authorize('A')
            assert f.precheck('gReg') == 'allowed'
            try:
                f.authorize('B')
            except OSError:
                pass
            else:
                raise AssertionError('neutral continuation before durable receipt')
        assert len(faults) == 2 and earlier == fence.read_bytes()
        for _ in range(2):
            f.authorize('B')
            assert f.precheck(key) == 'decision_required'
        pending = read_atomic(fence)['pending']['mix']
        assert pending['state'] == 'not_triggered'
        sent = read_atomic(root/(name+'.issuer'))['science'][pending['proof']]['intent']
        f.reopen()
        f.all_authorized()
        assert f.reserve(key)['result'] == 'decision_required'
        assert f.ledger.authorize('B',sent['permissions'],sent['expires'],sent['proof']) is None
        assert f.precheck(key) == 'decision_required' and f.calls.count(key) == 0
        f.authorize('B',science={'eligiblePair'})
        assert f.run(key) == 'committed'
        f.reopen()
        assert key in f.ledger.valid() and f.calls.count(key) == 1
        return dict(immediate=immediate,failures=len(faults),before_clarification=0,after_clarification=1)


def window(root, phase, left):
    with closing(Fixture(root, f'window-{phase}-{left}')) as f:
        f.all_authorized()
        f.prep({'bSource'})
        f.clock += 2
        def issue(**facts):
            t = f.clock
            assert meter(f,'sample-current','P',end=t+100,a_estimate_s=8,**facts) == 'measured'
            return t
        def launch():
            job = f.reserve('aCache')['job']
            assert f.ledger.dispatch('start',job,lambda r:f.calls.append('aCache'))[0]['result']=='dispatch_once'
            return job
        def complete(job):
            return f.ledger.finish('settle',job,{'evidence':b'ok'},lambda *_:True)['result']
        old = phase in ('open','same','prior','late')
        if old:
            j = launch()
            f.clock += 4
            if phase != 'open':
                assert complete(j) == 'committed'
                f.clock += int(phase == 'prior')
        t = issue(unclosed_project_s=4 if phase=='open' else 0,spent_project_s=4 if old and phase!='open' else 0,
                  at=f.clock if phase=='late' else None)
        if phase=='open':
            assert complete(j) == 'resources_changed'
        if phase in ('success','failure','cancel'):
            j = f.reserve('aCache')['job'] if phase=='cancel' else launch()
            if phase == 'success':
                assert complete(j) == 'committed'
            else:
                terminal = f.ledger.fail('settle',j,fp('trusted'),terminal=True)
                assert terminal['result'] == ('failed' if phase=='failure' else 'cancelled')
        f.clock = t+100-left
        key = 'bTreeCal'
        expected = ('meter_order_unresolved' if phase=='late' else
                    'allowed' if left >= (23 if phase=='success' else 27) else 'resource_wall_obligations')
        role = f.plan.access_policy(key)['actor']
        quote = f.ledger.cost_quote(key,role=role)['result']
        assert f.precheck(key) == quote == expected
        if expected == 'allowed':
            assert f.run(key) == 'committed'
        else:
            assert f.reserve(key)['result'] == expected
        f.reopen()
        assert (key in f.ledger.valid()) == (expected=='allowed')
        assert f.calls.count(key) == int(expected=='allowed')
        snap = f.ledger.snapshot()
        cut = snap['samples'][fp('P')]['cut']
        if phase == 'open':
            assert cut['open'] == [j]
        if phase in ('same','prior'):
            assert cut['spent'] == [j]
        return dict(phase=phase,left=left,quote=quote,calls=f.calls.count(key),events=len(snap['events']))


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('assertions required')
    with TemporaryDirectory() as location:
        root = Path(location)
        report = dict(mode='synthetic',
                      binding=[rebind(root,p,o,r) for p in ('P1','P2','P3') for o in (True,False) for r in (True,False)],
                      pending=[issuer(root,k) for k in ('alias','downgrade','device','deadline','rank','source')],
                      science=[contrary(root,i) for i in (False,True)],
                      windows=[window(root,k,left) for k in
                         ('none','same','prior','open','success','failure','cancel','late') for left in range(22,28)])
        print(json.dumps(report,sort_keys=True))
