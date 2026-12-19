"""Offline, synthetic schedule checks. Run this file directly without arguments."""
import hashlib
import itertools
import json
import sys
from collections import Counter
from math import ceil, isfinite
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import time

from plan import (_HistoricalBook as Book, CONTROLS, EXTRA, FLOOR, NUMERIC, Plan, REPEATS, SEEDS,
                  TIERS, old_witness)

CASES = []


def case(group, inputs, expected, actual):
    frame = sys._getframe(1)
    row = dict(group=group, location=f'check.py#{frame.f_code.co_name}:{frame.f_lineno}',
               inputs=inputs, expected=expected, actual=actual, exit_code=int(expected != actual))
    CASES.append(row)
    if row['exit_code']:
        raise AssertionError(row)


def synthetic(plan, same_x_as_gap=False, *, checkpoint=None):
    return Book(plan, same_x_as_gap=same_x_as_gap, static_fixture=True, checkpoint=checkpoint, permits={'resourceHeadroom'}.union(*(r['permits'] for r in plan.rows.values())))


def complete(book, keys):
    for k in keys:
        if book.check(k) == 'reuse_only' and k in book.valid():
            continue
        result = book.mark(k)
        if result != 'allowed':
            raise AssertionError((k, result))


def traverse(plan, stop=None):
    book = synthetic(plan)
    for key in plan.order:
        if key == stop:
            break
        complete(book, [key])
    return book


def table(plan):
    terminal = dict(full='reports', time='bSubmit', development='bGap', numeric='aScore')[plan.route]
    if plan.ancestors(terminal) | {terminal} != plan.rows.keys():
        raise AssertionError('orphan')
    for name, row in plan.rows.items():
        if 'pool' not in row:
            continue
        cal = dict(A='aCal', graph='bGraphCal', tree='bTreeCal')[row['pool']]
        if cal not in plan.ancestors(name) or any('pool' in plan.rows[k] for k in plan.ancestors(cal)):
            raise AssertionError((name, 'calibration'))
    book = traverse(plan)
    if book.valid() != plan.rows.keys() or len(book.spent) != plan.budget()['total']:
        raise AssertionError('incomplete')
    return dict(budget=plan.budget(), order=plan.order, task_projection=plan.tasks, rows=plan.rows)


def audit_tables():
    result = {}
    for tier, limits in zip(TIERS, [(38, 8, 9, 55, 34, 112566, 12360),
                                   (46, 24, 33, 103, 42, 414042, 45420),
                                   (46, 30, 45, 121, 42, 565170, 61980)], strict=True):
        plans = {route: Plan(tier, route) for route in ('full', 'time', 'development', 'numeric')}
        result[tier] = {route: table(plan) for route, plan in plans.items()}
        scope = plans['full']
        budget = scope.budget()
        p = budget['pools']
        case('budget', tier, limits, (p['tree'], p['graph'], p['A'], budget['total'],
             plans['time'].budget()['total'], budget['physical'], budget['updates']))
        seeds = {c: {r['seed'] for r in scope.rows.values() if r.get('cfg') == c}
                 for c in FLOOR + NUMERIC + CONTROLS}
        pairs = ['H/O', 'H/C', 'H/K', 'HBB/HBA', 'U/V', 'V/W']
        for pair in pairs:
            a, b = pair.split('/')
            if seeds[a] and seeds[b]:
                case('seed', [tier, pair], [42], sorted(seeds[a] & seeds[b]))
        time = plans['time']
        case('S08', [tier, 'time tasks with calibration'], sorted(
             'bSource bBase bTreeCal bTime bGap bTune bConfirm bSubmit'.split()), sorted(time.tasks))
        case('S08', [tier, 'time routes'], [['bTime'], ['bTune', 'bGap'], ['bConfirm'], False],
             [time.tasks[k] for k in ['bTune', 'bConfirm', 'bSubmit']] +
             [any('graph' in k.lower() or 'F0+F4' in k for k in time.rows)])
        case('S08', [tier, 'numeric isolated from text/Agent'], [],
             sorted(k for k in plans['numeric'].rows if k.startswith('g') or
                    k in ('aStation', 'aEvent', 'aHeldText')))
    case('budget', 'best checkpoint validation replay, all recommended', 858,
         result['recommended']['full']['budget']['replay_separate'])
    for key, old in [('floor', 9), ('recommended', 17), ('extended', 17)]:
        first = [k for k in result[key]['full']['order'] if k.endswith('.42') and
                 result[key]['full']['rows'][k].get('pool') == 'A']
        case('S03', [key, 'first9'], sorted(FLOOR), sorted(k[:-3] for k in first[:9]))
        case('S05', [key, 'initial complete list'], sorted((FLOOR + NUMERIC + CONTROLS)[:old]),
             sorted(k[:-3] for k in first[:old]))
    # Independently enumerate skip, evidenced exit, completion, and no eligible B pair.
    count = 0
    for states in itertools.product(('run', 'skip', 'exit'), repeat=5):
        for mix in ('run', 'skip'):
            decisions = dict(zip(EXTRA + ['wrong'], states), mix=mix)
            option = Plan('extended', outcomes=decisions)
            if len(option.ancestors('reports')) + 1 != len(option.rows):
                raise AssertionError(decisions)
            total = 103 - 4 * (mix == 'skip') + 3 * states[:4].count('run') + 6 * (states[4] == 'run')
            if total != option.budget()['total']:
                raise AssertionError(decisions)
            count += 1
    case('S09', 'extension x mix route DAG, closure and count', 486, count)
    return result


def through(count, tier='recommended', *, checkpoint=None):
    """State after precisely count initial A42 fits. No repeat or conditional fit."""
    plan = Plan(tier)
    book = synthetic(plan, checkpoint=checkpoint)
    names = {c + '.42' for c in (FLOOR + NUMERIC + CONTROLS)[:count]}
    for key in plan.order:
        if plan.rows[key].get('pool') == 'A' and key not in names:
            continue
        if key.startswith(('b', 'decision.')) or key in ('aLock', 'aScore', 'aHeldText'):
            continue
        if 'pool' in plan.rows[key] and key not in names:
            continue
        if book.check(key) == 'allowed':
            complete(book, [key])
    if set(book.spent) != names:
        raise AssertionError(names ^ book.spent.keys())
    return book


def ordering():
    dag, first = old_witness()
    prior = set()
    for key, parents in dag.items():
        if not prior.issuperset(parents):
            raise AssertionError((key, parents))
        prior.add(key)
    case('S01', 'D0.2 recommended parents satisfied', 33, len(prior))
    case('S01', first[:9], ['E', 'N', 'SE'], sorted(set(FLOOR) - set(first[:9])))
    book = through(0)
    for i, c in enumerate(first, 1):
        result = book.mark(c + '.42')
        if result != 'allowed':
            break
    case('S01', first, [5, 'T', 'prerequisites'], [i, c, result])
    eight = through(8)
    for cfg in NUMERIC + CONTROLS:
        case('S02', [8, cfg], 'prerequisites', eight.check(cfg + '.42'))
    case('S02', '8 -> SE42 failed start', 'allowed', eight.mark('SE.42', 'failed'))
    case('S02', 'failed 9th -> core9', 'prerequisites', eight.check('core9'))
    case('S02', 'failed debited, no free retry', [9, 'debited'], [len(eight.spent), eight.check('SE.42')])
    for tier in ('recommended', 'floor'):
        nine = through(9, tier)
        case('S03', [tier, 9, 'T.42'], 'allowed' if tier == 'recommended' else 'outside', nine.check('T.42'))
    gap = through(9)
    gap.status['O.42'] = 'invalidated'
    case('S02', 'eight including SE with G1c valid, O revoked',
         [True, 'prerequisites'], ['gPost' in gap.valid(), gap.check('G.42')])
    twelve = through(12)
    twelve.status['aCost'] = 'invalid'
    case('S03', '12 valid without cost registration', 'prerequisites', twelve.check('I.42'))
    sixteen = through(16)
    sixteen.records.append(['H.42', 'valid'])
    group = [f'{c}.{seed}' for c in REPEATS for seed in SEEDS[1:]]
    claims = [record for record in sixteen.records if record[0].endswith('.42')]
    case('S04', [len(claims), 'duplicate H42', '16 distinct'], ['prerequisites'] * 16,
         [sixteen.check(k) for k in group])
    for state in ('failed', 'stale', 'inProgress', 'placeholder', 'invalidated', 'unauthorized'):
        bad = through(17)
        bad.status['W.42'] = state
        case('S04', ['W.42', state], ['prerequisites'] * 16, [bad.check(k) for k in group])
    fake = through(17)
    del fake.spent['Q.42']
    case('S04', 'unbacked completion', 'prerequisites', fake.check('H.17'))
    ready = through(17)
    case('S05', group, ['allowed'] * 16, [ready.check(k) for k in group])
    for cfg in set_sorted(FLOOR + NUMERIC + CONTROLS, REPEATS):
        case('S05', [cfg, 'no repeat'], 'outside', ready.check(cfg + '.17'))
    ready.permits.remove('repeatGroup')
    case('S05', '17 valid but no group permit', 'permission', ready.check('H.17'))
    ready.permits.remove('resourceHeadroom')
    ready.permits.add('repeatGroup')
    case('S05', '17 valid but no resources', 'resources', ready.check('H.17'))
    return dict(parents=dag, order=list(dag), first42=first)


def set_sorted(left, right):
    return sorted(set(left) - set(right))


def recovery():
    with TemporaryDirectory() as directory:
        recovery_with_receipt(Path(directory) / 'ledger.json')
    recovery_scope()


def recovery_with_receipt(checkpoint):
    identity = '1' * 64
    backup = dict(weights=b'fictional weight', validation=b'fictional validation',
                  metrics=b'fictional metrics', metadata=b'fictional metadata')
    missing = {k: v for k, v in backup.items() if k != 'validation'}
    book = through(1, checkpoint=checkpoint)
    book.permits.remove('G1b')
    case('S06', 'H42 without cold start permission', 'permission', book.check('H.42'))
    book.permits.add('G1b')
    case('S06', 'H42 first atomically reserved (symbolic)', 'allowed', book.mark('H.42', fingerprint=identity, artifacts=backup))
    case('S06', 'second claim H42', 'debited', book.mark('H.42'))
    book.status['H.42'] = 'damaged'
    case('S06', 'wrong version', 'identity', book.recover('H.42', 'stale'))
    case('S06', 'intact matching backup', 'restored', book.recover('H.42', backup, fingerprint=identity))
    book.status['H.42'] = 'missingValidation'
    expires = time() + 3600
    assert book.set_replay_limits(batches=26, seconds=30, reserve_b_seconds=100,
                                  memory_bytes=4096, disk_bytes=4096) == 'registered'
    assert book.update_replay_resources(identity, seconds=30, memory_bytes=4096,
                                        disk_bytes=4096, expires_at=expires) == 'registered'
    case('S06', 'extra validation without permit', 'permission',
         book.recover('H.42', missing, fingerprint=identity, replay=True))
    book.permits.add('replayApproved')
    assert book.approve_replay('H.42', expires_at=expires, physical_batch=8, seconds=5,
                               memory_bytes=4096, disk_bytes=4096) == 'approved'

    def execute(job, weights):
        assert job['batches'] == 26 and weights == backup['weights']
        return b'fictional validation'

    def validate(job, output):
        return job['originals'] == 204 and output == backup['validation']

    case('S06', 'approved replay separate 26 physical batches', ['restored', 2, True],
         [book.recover('H.42', missing, fingerprint=identity, replay=True, execute=execute, validate=validate),
          len(book.spent), ['H.42', 'validationReplay26'] in book.records])


def recovery_scope():
    for n in (8, 12):
        cut = through(n)
        case('S06', [n, 'same route lower tier'], 'reduced', cut.downgrade('floor'))
        case('S06', [n, 'recheck headroom after reduction'], 'scope_review',
             cut.check('SE.42' if n == 8 else 'aLock'))
        cut.permits.update({'resourceHeadroom', 'reducedScopeReviewed'})
        for key in cut.plan.order:
            if key in ('SE.42', 'core9', 'gPost', 'aCost', 'aLock', 'aHeldText', 'aScore') and key not in cut.valid():
                complete(cut, [key])
        case('S06', [n, 'scope reduced, no counter reset'], [max(9, n), True, 'outside'],
             [len(cut.spent), 'aScore' in cut.valid(), cut.check('I.42')])
    for start, target, expected in [('extended', 'recommended', [46, 30, 45]),
                                    ('recommended', 'floor', [46, 16, 33])]:
        cut = synthetic(Plan(start))
        complete(cut, [k for k in cut.plan.order if cut.plan.rows[k]['phase'] < 'R4' and k != 'aLock'])
        case('S06', ['late reduction', start, target], 'reduced', cut.downgrade(target))
        cut.permits.update({'resourceHeadroom', 'reducedScopeReviewed'})
        for k in cut.plan.order:
            if k not in cut.valid():
                complete(cut, [k])
        costs = Counter(cut.spent.values())
        case('S06', ['original ceiling retained', start, target], [expected, True],
             [[costs[p] for p in ('tree', 'graph', 'A')], 'bSubmit' in cut.valid()])
    full = through(8, 'floor')
    full.spent['lostAttempt'] = 'A'
    case('S06', 'no B borrowing', 'limit', full.check('SE.42'))
    same = synthetic(Plan('recommended'), same_x_as_gap=True)
    complete(same, same.plan.order)
    case('S06', 'X identical to F0+F1 at confirmation', [44, True],
         [Counter(same.spent.values())['tree'], 'bSubmit' in same.valid()])
    broken = traverse(Plan('extended'))
    broken.status['aStation'] = 'stale'
    case('S06', 'stale station -> downstream invalid', [False, True],
         ['aScore' in broken.valid(), 'bSubmit' in broken.valid()])


def rebinding():
    b = traverse(Plan('extended', outcomes={'J': 'skip'}), 'aLock')
    b.plan = Plan('extended')
    case('S09', 'skip decision reinterpreted as trigger', 'reapproval', b.check('J.42'))
    b = traverse(Plan('floor', 'numeric'), 'aLock')
    b.plan = Plan('floor')
    b.permits.update({'encoder', 'stationSource', 'eventSource', 'emptyRegistry', 'G1a'})
    case('S06', 'numeric H42 reinterpreted as G1b', [False, 'reapproval', 'reapproval'],
         ['H.42' in b.valid(), b.check('aStation'), b.check('S.42')])
    b = traverse(Plan('extended'), 'aLock')
    b.status['J.42'] = 'damaged'
    case('S06', 'remove damaged J by whole tier reduction', 'reduced', b.downgrade('recommended'))
    case('S06', 'recover a removed extension', 'outside', b.recover('J.42', 'verifiedSameFingerprint'))
    case('S06', 'restore higher tier without approval', 'reapproval', b.downgrade('extended'))
    b = traverse(Plan('recommended'))
    case('S10', 'downgrade after lock', 'reapproval', b.downgrade('floor'))
    b = through(16)
    b.plan.rows['W.42']['needs'].clear()
    case('S04', 'mutate parents in place', 'reapproval', b.check('W.42'))


def basic_checks():
    for name, permit, other in [('F0.inner.in.42', 'measuredTree', 'measuredGraph'),
                                ('real.inner.joint.42', 'measuredGraph', 'measuredTree')]:
        b = synthetic(Plan('recommended'))
        complete(b, ['aCache', 'aBase', 'aStation', 'aEvent', 'aCal', 'bSource', 'bBase', 'bGraph'])
        b.permits.remove(permit)
        cal = 'bTreeCal' if permit == 'measuredTree' else 'bGraphCal'
        case('S07', [name, 'A only'], 'prerequisites', b.check(name))
        case('S07', [cal, 'no evidence'], 'permission', b.check(cal))
        b.permits.add(permit)
        b.permits.remove(other)
        complete(b, [cal])
        case('S07', [name, 'own calibration only'], 'allowed', b.check(name))
    b = synthetic(Plan('floor', 'development'))
    case('S08', 'no road default development', 'outside', b.check('bTune'))
    b = synthetic(Plan('floor', 'time'))
    b.permits.remove('separateTimeScope')
    case('S08', 'time submission needs approval', 'permission', b.check('bSource'))
    b.permits.add('separateTimeScope')
    b.permits.remove('P28')
    complete(b, [k for k in b.plan.order if 'P28' not in b.plan.rows[k]['permits']])
    case('S08', 'without P28', 'permission', b.check('Xsubmit.submit.in.42'))
    b.permits.add('P28')
    complete(b, ['Xsubmit.submit.in.42', 'Xsubmit.submit.out.42', 'bSubmit'])
    for allow, score, certified in [([], False, False), (['Y'], True, False), (['M'], False, True)]:
        case('S08', ['frozen', allow], [True, score, certified], capabilities(b, set(allow)))
    b.plan = Plan('floor')
    case('S08', 'road supplied after independent time tuning', 'reapproval', b.check('bGraph'))


def capabilities(book, evidence):
    output = 'bSubmit' in book.valid()
    return [output, output and 'Y' in evidence, output and 'M' in evidence]


def locks():
    b = through(17, 'extended')
    for key in ('aHeldText', 'aScore', 'decision.J'):
        case('S09', ['initial 17 only', key], 'prerequisites', b.check(key))
    b = traverse(Plan('extended'), 'decision.J')
    b.permits.remove('SE_over_W.J')
    case('S09', 'no J trigger', 'permission', b.check('decision.J'))
    case('S09', 'no J decision', 'prerequisites', b.check('J.42'))
    b = traverse(Plan('extended'), 'aLock')
    b.status['decision.J'] = 'pending'
    case('S09', 'J pending', 'prerequisites', b.check('aLock'))
    b = traverse(Plan('extended', outcomes=dict(J='skip', L='exit', wrong='skip')))
    case('S09', 'skip and evidenced exit', True, 'reports' in b.valid())
    b = through(9, 'floor')
    b.status['gPost'] = 'invalidated'
    case('S09', 'full floor missing G1c', 'prerequisites', b.check('aLock'))
    b = traverse(Plan('floor'), 'aHeldText')
    case('S09', 'lock but missing held text', 'prerequisites', b.check('aScore'))
    b.permits.remove('unseal')
    case('S09', 'lock without unseal rights', 'permission', b.check('aHeldText'))
    b = traverse(Plan('floor'))
    case('S09', 'floor complete', [True, False], ['aScore' in b.valid(), 'HBA.42' in b.valid()])
    case('S10', 'same score twice', 'once', b.check('aScore'))
    case('S10', 'G3 attempts training', 'read_only', b.check('H.42', 'G3'))
    case('S10', 'read-only check remains possible', True, 'H.42' in b.valid())
    b.plan = Plan('recommended')
    case('S10', 'T after floor score', 'reapproval', b.check('T.42'))
    b = traverse(Plan('floor'), 'aScore')
    case('S10', 'G1d before scoring', 'prerequisites', b.check('gMatch'))
    b = traverse(Plan('floor'), 'gMatch')
    case('S10', 'locked G2 before G1d', 'prerequisites', b.check('gReplay'))
    b = traverse(Plan('floor'), 'gReplay')
    case('S10', 'G3 before locked G2', 'prerequisites', b.check('gLive'))
    b = traverse(Plan('floor'), 'gLive')
    b.permits.remove('hardControls')
    case('S10', 'no hard limit', 'permission', b.check('gLive'))


def cold(supervised, yesterday, kind, any_kind):
    if not supervised:
        return median(kind or any_kind) if kind or any_kind else 'blocked'
    return yesterday if yesterday is not None else 'method_specific_missing'


def receivers(edges, visible, supervised):
    filtered = {e for e in edges if set(e) <= visible and e[0] != e[1]}
    return sorted(filtered), sorted(set().union(*filtered) & supervised)


def projection(approved, request, *, axis, expected_axis, shape, fields, version, locked):
    if not locked or request not in approved or request[-1] != version:
        return 'denied'
    if axis != expected_axis or shape != ((len(axis), 512), (1, 512), (1, len(axis))):
        return 'shape_or_axis'
    if not set(fields) <= {'status', 'receipt', 'approvedFact', 'version'}:
        return 'denied'
    return 'readonly'


def debit(wallet, pool, *, controls=True, auto=False):
    # Units are microcredits. Never refund the reservation for an unknown outcome.
    if not controls or auto or pool not in wallet:
        return 'denied'
    rate = {'chat': 983040, 'vector': 50000}[pool]
    if wallet[pool] < rate:
        return 'insufficient'
    wallet[pool] -= rate
    return 'reserved'


def capacity(a, b, reserve_b, overhead, spent, peak_memory, peak_disk):
    # Synthetic recommended envelope, seconds and GiB. Unknown B is never free.
    values = [a, b if b is not None else reserve_b, overhead, spent, peak_memory, peak_disk]
    if any(type(x) not in (int, float) or not isfinite(x) or x < 0 for x in values):
        return False
    if min(a, values[1], peak_memory, peak_disk) <= 0:
        return False
    time_b = reserve_b if b is None else 1.25 * b
    return (1.25 * a + time_b + 11040 + overhead + spent <= 48 * 3600 * .85
            and 1.25 * peak_memory <= 6 and 1.25 * peak_disk <= 10)


def boundaries():
    base = dict(a=50000, b=None, reserve_b=50000, overhead=1000, spent=1000,
                peak_memory=4, peak_disk=7)
    for change, expected in [({}, True), (dict(b=40000), True), (dict(reserve_b=None), False),
                             (dict(b=0), False), (dict(reserve_b=0), False),
                             (dict(reserve_b=-1), False), (dict(spent=-10), False),
                             (dict(overhead=None), False), (dict(spent=30000), False),
                             (dict(peak_memory=5), False), (dict(peak_disk=9), False)]:
        case('budget', base | change, expected, capacity(**(base | change)))
    for value in ('nan', 'inf', '-inf'):
        case('budget', ['nonfinite B time', value], False, capacity(**(base | dict(b=float(value)))))
    for covered, outage, expected in [(True, False, 'record_zero'), (False, False, 'unknown'),
                                        (True, True, 'outage')]:
        case('B0', ['empty night', covered, outage], expected,
             'outage' if outage else 'record_zero' if covered else 'unknown')
    for args, expected in [((False, 9, [3], []), 3), ((True, 9, [], []), 9),
                           ((True, 0, [], []), 0), ((False, 9, [], [2, 4]), 3),
                           ((False, 9, [], []), 'blocked')]:
        case('B0', args, expected, cold(*args))
    good = [(0, 1), (2, 3), (4, 5)]
    wrong = [(0, 2), (1, 4), (3, 5)]
    visible = {0, 1, 3, 5}
    true_edges, a = receivers(good, visible, visible)
    false_edges, b = receivers(wrong, visible, visible)
    case('B5', [good, wrong, sorted(visible)], [[(0, 1)], [(3, 5)], [0, 1], [3, 5], []],
         [true_edges, false_edges, a, b, sorted(set(a) & set(b))])
    for values, expected in [([-1, 1, 1], False), ([1, -2, 0], False), ([1, -1, 0], True)]:
        case('J2', ['seed42,17,2026 protection', values], expected,
             sum(values)/len(values) >= -1e-9 and values[0] >= -1e-9)
    for scores, expected in [([5, 3, 4], False), ([5, 3, 2], True)]:
        anchor, diagnostic, future = scores
        case('J2', ['beat HA86 and HA80 on same validation keys, main score only', scores],
             expected, min(anchor, diagnostic) - future > 1e-9)
    for diffs, expected in [([1, 1, -1], False), ([1, 1, 0], False), ([1, 1, 1], True)]:
        case('J2', ['activity deletion S/SE,E/SE,interaction necessary conditions', diffs],
             expected, all(x > 1e-9 for x in diffs))
    req = ('stationA', 'dayA', 'originA', 'SE_readonly', 'v1')
    defaults = dict(axis=('A', 'B'), expected_axis=('A', 'B'),
                    shape=((2, 512), (1, 512), (1, 2)), fields=['receipt'], version='v1', locked=True)
    for change, expected in [({}, 'readonly'), (dict(locked=False), 'denied'),
                             (dict(version='v2'), 'denied'), (dict(axis=('B', 'A')), 'shape_or_axis'),
                             (dict(shape=((1, 512), (1, 512), (1, 2))), 'shape_or_axis')]:
        case('projection', [req, change], expected, projection({req}, req, **(defaults | change)))
    for i in range(len(req)):
        denied = req[:i] + ('other',) + req[i+1:]
        case('projection', denied, 'denied', projection({req}, denied, **defaults))
    for name in ['labels', 'error', 'matrix', 'credentials']:
        case('projection', ['planner receives', name], 'denied',
             projection({req}, req, **(defaults | dict(fields=[name]))))
    station = ceil(302 / 32)
    events = ceil((19 + 7) / 32) + ceil(14 / 32)
    case('online', 'old retries', [12, 70], [station + events, station * 6 + events * 5])
    funds = {'chat': 126000000, 'vector': 600000}
    for pool in funds:
        for blocked in [dict(auto=True), dict(controls=False)]:
            case('online', [pool, blocked], 'denied', debit(funds, pool, **blocked))
    case('online', '12 unknown outcomes then extra attempt',
         ['reserved'] * 12 + ['insufficient'], [debit(funds, 'vector') for _ in range(13)])
    case('online', 'chat remains separate', 126000000, funds['chat'])
    case('online', '128 hard reservations then no headroom',
         {'reserved': 128, 'insufficient': 1}, dict(Counter(debit(funds, 'chat') for _ in range(129))))
    case('online', 'wallet balances, microcredits', {'chat': 170880, 'vector': 0}, funds)
    case('online', 'input and time ceilings', [3904, 192, 11040],
         [2048 + 512 + 7*192, 4096 - 2048 - 512 - 7*192, 128*60 + 112*30])
    case('calibration', '68 training examples and 17 training-only evaluation examples',
         [9, (1, 4), 3], [ceil(68/8), divmod(68, 64), ceil(17/8)])
    case('budget', 'seconds per batch optimistic bounds, no B or overhead debits yet',
         [0.41735, 0.26247], [round(48*3600/414042, 5), round((48*3600*.85-11040)/1.25/414042, 5)])


def main():
    witness = ordering()
    tables = audit_tables()
    recovery()
    rebinding()
    basic_checks()
    locks()
    boundaries()
    sources = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
               for p in sorted(Path(__file__).parent.glob('*.py'))}
    print(json.dumps(dict(mode='symbolic_only', code_sha256=sources,
                          old_witness=witness, plans=tables, cases=CASES, count=len(CASES)),
                     ensure_ascii=False, allow_nan=False, separators=(',', ':')))


if __name__ == '__main__':
    main()
