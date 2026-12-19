"""R1.5 validation-only ledger and branch tests. Standard library, no project data."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
from time import time
from unittest.mock import patch

from check import capacity, through
from plan import _HistoricalBook as Book, FLOOR, NUMERIC, CONTROLS, Plan, REPEATS, TRIGGERS

IDENTITY = sha256(b'synthetic v1 scope and immutable run fingerprint').hexdigest()
BACKUP = dict(weights=b'2', validation=b'408', metrics=b'4', metadata=b'toy scalar')
MISSING = {k: v for k, v in BACKUP.items() if k != 'validation'}
EXPIRES = 30 * 60
ROWS = []


def check(function, situation, expected, actual):
    row = dict(case=function, fixture=situation, expected=expected, actual=actual,
               exit_code=int(expected != actual))
    ROWS.append(row)
    assert not row['exit_code'], row


def run(key, weight):
    return str(key['originals'] * int(weight)).encode()


def verify(key, output):
    return key['originals'] == 204 and int(output) // 204 == 2


def make(path=None, *, tier='recommended', initial=12):
    plan = Plan(tier)
    permissions = set.union({'resourceHeadroom', 'replayApproved', 'eligiblePair', 'noPair',
                             'documentedExit.mix'}, *(set(row['permits']) for row in plan.rows.values()),
                            *(set(f'{p}.{branch}' for p in ('notTriggered', 'documentedExit'))
                              for branch in TRIGGERS))
    book = Book(plan, permits=permissions, checkpoint=path)
    names = {f'{name}.42' for name in (FLOOR + NUMERIC + CONTROLS)[:initial]}
    for key in plan.order:
        if key.startswith(('b', 'decision.')) or key in ('aLock', 'aScore', 'aHeldText'):
            continue
        row = plan.rows[key]
        if (row.get('pool') and key not in names) or book.check(key) != 'allowed':
            continue
        binding = dict(fingerprint=IDENTITY, artifacts=BACKUP) if key in ('H.42', 'K.42', 'O.42', 'C.42') else {}
        assert book.mark(key, **binding) == 'allowed'
    assert book.spent.keys() == names
    return book


def resources(book, *, seconds=60, available=True):
    return book.update_replay_resources(IDENTITY, expires_at=time() + EXPIRES,
                                        seconds=seconds if available else 0,
                                        disk_bytes=96 if available else 0,
                                        memory_bytes=128 if available else 0)


def configure(book, *, batches=26, seconds=60):
    assert book.set_replay_limits(batches=batches, seconds=seconds, memory_bytes=128,
                                  disk_bytes=96, reserve_b_seconds=500) == 'registered'
    assert resources(book, seconds=seconds) == 'registered'


def approve(book, key='H.42', *, seconds=20, physical_batch=8):
    return book.approve_replay(key, expires_at=time() + EXPIRES, physical_batch=physical_batch,
                               seconds=seconds, memory_bytes=128, disk_bytes=48)


def replay(book, key='H.42', **kwargs):
    opts = dict(replay=True, fingerprint=IDENTITY, execute=run, validate=verify)
    return book.recover(key, MISSING, **(opts | kwargs))


def state(book, key='H.42'):
    return dict(fits=len(book.spent), key_valid=key in book.valid(),
                attempted={k: v['state'] for k, v in book._replays.items()},
                batches=sum(v['cost']['batches'] for v in book._replays.values()),
                seconds=sum(v['cost']['seconds'] for v in book._replays.values()))


def guard_scenarios(directory):
    for scen, refreshed, reviewed, expected in [
        ('T01', False, False, 'scope_review'), ('T02', True, False, 'scope_review'),
        ('T03', False, True, 'scope_review'), ('T05', True, True, 'permission')
    ]:
        book = make(directory / f'{scen}.json')
        configure(book)
        assert book.invalidate('H.42', 'missingValidation') == 'registered'
        assert approve(book) == 'approved'
        assert book.downgrade('floor') == 'reduced'
        if refreshed:
            assert resources(book) == 'registered'
        if reviewed:
            assert book.review_reduced_scope(IDENTITY, expires_at=time() + EXPIRES) == 'registered'
        before = state(book)
        result = replay(book)
        check(scen, ['downgraded', refreshed, reviewed], [expected, before],
              [result, state(book)])

    assert book.review_reduced_scope(IDENTITY, expires_at=time() + EXPIRES) == 'registered'
    assert approve(book) == 'approved'
    assert resources(book, available=False) == 'registered'
    before = state(book)
    check('T04', 'withdraw current resources', ['scope_review', before],
          [replay(book), state(book)])
    normal = make(directory / 'normal.json')
    configure(normal)
    assert normal.invalidate('H.42', 'missingValidation') == 'registered'
    assert approve(normal) == 'approved'
    assert resources(normal, available=False) == 'registered'
    check('T04', 'withdraw current resources without downgrade', ['resources', state(normal)],
          [replay(normal), state(normal)])
    assert resources(normal) == 'registered'
    check('T04', 'restored resources still require a new grant', 'permission', replay(normal))
    assert approve(normal) == 'approved'
    with patch('plan.time', return_value=time() + EXPIRES+1):
        check('T05', 'expired measured allocation and grant', 'resources', replay(normal))
    normal._grants['H.42']['expires_at'] = time() - 1
    check('T05', 'expired grant with current resource proof', 'permission', replay(normal))
    assert approve(normal) == 'approved'
    normal.permits.remove('replayApproved')
    check('T06', 'permission removed', ['permission', state(normal)], [replay(normal), state(normal)])
    normal.permits.add('replayApproved')
    check('T06', 'readonly caller cannot recover, grant or mark',
          ['read_only'] * 3, [replay(normal, actor='reviewer'),
                            normal.approve_replay('H.42', actor='reviewer', expires_at=time()+EXPIRES,
                                                  physical_batch=8, seconds=20, memory_bytes=128, disk_bytes=48),
                            normal.mark('aLock', actor='reviewer')])
    unauthorized_scope = normal.downgrade('floor', actor='reviewer')
    impossible_time = normal.approve_replay('H.42', expires_at=10**1000,
                                            physical_batch=8, seconds=20, memory_bytes=128, disk_bytes=48)
    check('T06', 'read-only downgrade and invalid expiration denied',
          ['read_only', 'permission', 1], [unauthorized_scope, impossible_time, normal.plan.level])
    assert normal.invalidate('K.42', 'invalidated') == 'registered'
    check('T07', 'invalid parent cascades', ['prerequisites', False], [replay(normal), 'O.42' in normal.valid()])
    normal.plan.rows['H.42']['cfg'] = 'H-swapped'
    check('T07', 'same key with unapproved replacement configuration', ['outside', False],
          [replay(normal), 'H.42' in normal.valid()])


def backup_scenarios(directory):
    book = make(directory / 'backup.json')
    configure(book)
    assert book.invalidate('H.42', 'missingValidation') == 'registered'
    assert approve(book) == 'approved'
    held = book.spent.pop('H.42')
    check('T08', 'no original debit', 'unrecoverable', replay(book))
    book.spent['H.42'] = held
    assert book.invalidate('H.42', 'damaged') == 'registered'
    check('T08', 'other than validation missing', 'unrecoverable', replay(book))
    head = make(tier='recommended', initial=0)
    for key in ('bSource', 'bBase', 'bTreeCal'):
        assert head.mark(key) == 'allowed'
    tree = 'F0.inner.in.42'
    assert head.mark(tree, fingerprint=IDENTITY, artifacts=BACKUP) == 'allowed'
    assert head.invalidate(tree, 'missingValidation') == 'registered'
    check('T08', 'non-A pool', 'unrecoverable', replay(head, tree))
    assert book.invalidate('H.42', 'missingValidation') == 'registered'
    for lock in ('aLock', 'aScore'):
        book.locked.add(lock)
        check('T09', lock, ['sealed', state(book)], [replay(book), state(book)])
        book.locked.remove(lock)
    for artifact in ('weights', 'metrics'):
        check('T10', f'only {artifact}', ['incomplete_backup', state(book)],
              [book.recover('H.42', {artifact: BACKUP[artifact]}, fingerprint=IDENTITY), state(book)])
    check('T10', 'wrong original identity', 'identity', book.recover('H.42', BACKUP, fingerprint='2'*64))
    frozen = make(directory / 'frozen.json', tier='floor', initial=9)
    for key in ('aLock', 'aHeldText', 'aScore'):
        assert frozen.mark(key) == 'allowed'
    assert frozen.invalidate('H.42', 'missingValidation') == 'registered'
    snapshot = json.loads(frozen.checkpoint.read_text())
    check('T09', 'explicit invalidation after real symbolic lock keeps it in durable state',
          ['once', ['aHeldText', 'aLock', 'aScore'], 'missingValidation', False],
          [frozen.mark('aScore'), snapshot['locked'], snapshot['status']['H.42'], 'aScore' in frozen.valid()])
    assert resources(book, available=False) == 'registered'
    book.locked.add('aScore')
    check('T11', 'byte-identical complete backup works with no compute and frozen scoring',
          ['restored', True, 0, 12, True],
          [book.recover('H.42', BACKUP, fingerprint=IDENTITY), 'H.42' in book.valid(),
           state(book)['batches'], len(book.spent), 'aScore' in book.locked])


def executor_scenarios(directory):
    book = make(directory / 'commit.json')
    configure(book, batches=32)
    assert book.invalidate('H.42', 'missingValidation') == 'registered'
    assert approve(book) == 'approved'
    saved = []

    def examine_precharge(job, weights):
        disk = json.loads(book.checkpoint.read_text())
        saved.append([disk['replays']['H.42']['state'], disk['replays']['H.42']['cost']['batches'],
                      len(disk['spent']), 'H.42' not in book.valid()])
        return run(job, weights)

    def examine_verify(job, output):
        saved.append(['independent validator', 'H.42' not in book.valid()])
        return verify(job, output)

    expected = ['restored', [['executing', 26, 12, True], ['independent validator', True]],
                ['replayPrepared', 'replayReserved', 'replayExecuting', 'replayVerified', 'recovered'],
                dict(fits=12, key_valid=True, attempted={'H.42': 'committed'}, batches=26, seconds=20)]
    check('T12', 'durable charge before execute, check output before releasing child', expected,
          [replay(book, execute=examine_precharge, validate=examine_verify), saved,
           [row['action'] for row in book.audit[-5:]], state(book)])

    alt = make(directory / 'alt-batch.json')
    configure(alt)
    assert alt.invalidate('H.42', 'missingValidation') == 'registered'
    assert approve(alt, physical_batch=16) == 'approved'
    check('T12', '204 evaluated with physical batch 16', ['restored', 13],
          [replay(alt), state(alt)['batches']])

    for label, args in [('one batch short', dict(batches=25)), ('one second short', dict(seconds=19))]:
        subject = make(directory / ('low-' + label.split()[1] + '.json'))
        configure(subject, **args)
        assert subject.invalidate('H.42', 'missingValidation') == 'registered'
        assert approve(subject) == 'approved'
        before = state(subject)
        check('T13', label, ['limit', before], [replay(subject), state(subject)])

    for label, mode, expected_error in [('damaged output', lambda job, weight: b'409', 'receipt_or_permission'),
                                        ('raised error', lambda job, weight: 1/0, 'ZeroDivisionError')]:
        subject = make(directory / (expected_error + '.json'))
        configure(subject)
        assert subject.invalidate('H.42', 'missingValidation') == 'registered'
        assert approve(subject) == 'approved'
        check('T14', label, ['failed', 'once', expected_error,
                             dict(fits=12, key_valid=False, attempted={'H.42': 'failed'}, batches=26, seconds=20)],
              [replay(subject, execute=mode), replay(subject), subject._replays['H.42']['reason'], state(subject)])

    racing = make(directory / 'racing.json')
    configure(racing)
    assert racing.invalidate('H.42', 'missingValidation') == 'registered'
    assert approve(racing) == 'approved'
    arrived, release = Event(), Event()

    def wait_to_finish(job, weights):
        arrived.set()
        assert release.wait(15)
        return run(job, weights)

    with ThreadPoolExecutor(2) as threads:
        first = threads.submit(replay, racing, execute=wait_to_finish)
        assert arrived.wait(15)
        second = threads.submit(replay, racing)
        try:
            check('T15', 'two same-key requests interleave around reservation', ['once', 26, False],
                  [second.result(timeout=15), state(racing)['batches'], 'H.42' in racing.valid()])
        finally:
            release.set()
        check('T15', 'one success, exactly one debit', ['restored', 'once', 26],
              [first.result(timeout=15), replay(racing), state(racing)['batches']])

    shared = make(directory / 'last-capacity.json')
    configure(shared)
    for key in ('O.42', 'C.42'):
        assert shared.invalidate(key, 'missingValidation') == 'registered'
        assert approve(shared, key) == 'approved'
    arrived.clear()
    release.clear()
    with ThreadPoolExecutor(2) as threads:
        first = threads.submit(replay, shared, 'O.42', execute=wait_to_finish)
        assert arrived.wait(15)
        try:
            second = threads.submit(replay, shared, 'C.42')
            check('T35', 'distinct keys compete for the last reservation', ['busy', 26],
                  [second.result(timeout=15), state(shared)['batches']])
        finally:
            release.set()
        check('T35', 'last 26 batches consumed once; no free second reservation',
              ['restored', 'limit', 26],
              [first.result(timeout=15), replay(shared, 'C.42'), state(shared)['batches']])
    assert resources(shared, available=False) == 'registered'
    check('T35', 'remove allocated resource before the next job', 'resources', replay(shared, 'C.42'))

    lost_resource = make(directory / 'withdraw-while-executing.json')
    configure(lost_resource)
    assert lost_resource.invalidate('H.42', 'missingValidation') == 'registered'
    assert approve(lost_resource) == 'approved'

    def withdraw_during_execution(job, weights):
        assert resources(lost_resource, available=False) == 'registered'
        return run(job, weights)

    check('T14', 'resource withdrawn during execution; valid output still cannot commit',
          ['failed', False, 26], [replay(lost_resource, execute=withdraw_during_execution),
                                 'H.42' in lost_resource.valid(), state(lost_resource)['batches']])

    storage = make(directory / 'commit-enospc.json')
    configure(storage)
    assert storage.invalidate('H.42', 'missingValidation') == 'registered'
    assert approve(storage) == 'approved'
    real_replace = os.replace

    def replace_writes_except_for_success(src, dst):
        snapshot = json.loads(Path(src).read_text())
        if snapshot['replays']['H.42']['state'] == 'committed':
            raise OSError(28, 'synthetic full filesystem')
        return real_replace(src, dst)

    with patch('plan.os.replace', side_effect=replace_writes_except_for_success):
        try:
            replay(storage)
        except OSError as error:
            report = error.errno
        else:
            report = None
    persisted = json.loads(storage.checkpoint.read_text())
    check('T14', 'ENOSPC just before commit leaves no ready in memory or durable success',
          [28, 'missingValidation', False, 'executing', 26, 'reapproval'],
          [report, storage.status['H.42'], 'H.42' in storage.valid(), persisted['replays']['H.42']['state'],
           persisted['replays']['H.42']['cost']['batches'], storage.check('aLock')])
    resumed = Book.resume(storage.checkpoint)
    check('T16', 'restart after failed commit retires interrupted reservation with charge intact',
          ['failed', 26, 'once'], [resumed._replays['H.42']['state'], state(resumed)['batches'], replay(resumed)])

    immutable = make(directory / 'input-proof.json')
    configure(immutable)
    assert immutable.invalidate('H.42', 'missingValidation') == 'registered'
    assert approve(immutable) == 'approved'
    mutable_proof = MISSING.copy()

    def replace_and_mutate_caller(src, dst):
        real_replace(src, dst)
        mutable_proof['weights'] = b'999'

    with patch('plan.os.replace', side_effect=replace_and_mutate_caller):
        restored = immutable.recover('H.42', mutable_proof, fingerprint=IDENTITY,
                                     replay=True, execute=run, validate=verify)
    check('T07', 'caller mutates its dictionary during reservation; executor only sees verified bytes',
          [b'999'.decode(), 'restored', 26],
          [mutable_proof['weights'].decode(), restored, state(immutable)['batches']])

    no_checkpoint = make()
    configure(no_checkpoint)
    assert no_checkpoint.invalidate('H.42', 'missingValidation') == 'registered'
    assert approve(no_checkpoint) == 'approved'
    check('T16', 'cannot start with no durable receipt', ['checkpoint_required', 0],
          [replay(no_checkpoint), state(no_checkpoint)['batches']])


def interruption(directory):
    file = directory / 'crash.json'
    b = make(file)
    configure(b)
    assert b.invalidate('H.42', 'missingValidation') == 'registered'
    assert approve(b) == 'approved'
    child = subprocess.run([sys.executable, '-B', str(Path(__file__).resolve()), '--crash', str(file)],
                           capture_output=True, text=True, check=False)
    check('T16', 'child exits during executor after reservation', 73, child.returncode)
    resumed = Book.resume(file)
    check('T16', 'opening the same checkpoint preserves failed charge and prevents retry',
          ['once', 'interrupted',
           dict(fits=12, key_valid=False, attempted={'H.42': 'failed'}, batches=26, seconds=20)],
          [replay(resumed), resumed._replays['H.42']['reason'], state(resumed)])
    try:
        make(file)
    except FileExistsError:
        fresh = 'refused'
    else:
        fresh = 'allowed'
    check('T16', 'existing checkpoint cannot be overwritten by a new Book', 'refused', fresh)
    stale = directory / 'different-version.json'
    snapshot = json.loads(file.read_text())
    snapshot['schedule_code_sha256'] = '0' * 64
    stale.touch(mode=0o600)
    stale.write_text(json.dumps(snapshot))
    try:
        Book.resume(stale)
    except ValueError:
        reopened = 'refused'
    else:
        reopened = 'opened'
    check('T16', 'changed schedule must not reopen the old ledger silently', 'refused', reopened)


def branch_scenarios():
    b = make(tier='extended', initial=17)
    check('T17', 'missing decided trigger and evidence', ['decision_required', 'evidence', 'prerequisites'],
          [b.check('decision.J'), b.decide('J', 'run', '', ''),
           b.decide('J', 'run', 'ready', IDENTITY)])
    for key in b.plan.order:
        row = b.plan.rows[key]
        if (row.get('cfg') in REPEATS and row.get('seed') != 42) or key == 'all33':
            assert b.mark(key) == 'allowed', key
    for key in b.plan.order:
        if b.check(key) != 'allowed' or key in ('aLock', 'bLock'):
            continue
        if key in b.plan.ancestors('bSpatial') | b.plan.ancestors('bGnn') | {'bSpatial', 'bGnn'}:
            assert b.mark(key) == 'allowed'
    debits = deepcopy(b.spent)
    check('T17', 'dynamic branches on the same ledger after actual parents',
          ['registered'] * 6,
          [b.decide(branch, outcome, 'synthetic parent result', IDENTITY)
           for branch, outcome in [('mix','skip'), ('Hpast','run'), ('Hrest','skip'),
                                   ('L','run'), ('J','exit'), ('wrong','exit')]])
    check('T17', 'decisions keep spend; skip/exit remove nodes, run retains them',
          [True, 'outside', 'outside', 'outside', 'prerequisites', 'outside', 'once'],
          [b.spent == debits, b.check('mix.inner.in.42'), b.check('Hrest.42'), b.check('J.42'),
           b.check('Hpast.42'), b.check('wrong.inner.joint.42'),
           b.decide('mix', 'run', 'cannot reverse', IDENTITY)])
    for branch in ('Hpast', 'Hrest', 'L', 'J', 'wrong'):
        assert b.mark('decision.' + branch) == 'allowed'
    assert b.mark('Hpast.42') == 'allowed'
    assert b.mark('featureChoice') == 'allowed'
    check('T17', 'original branch parents, scope and revisions remain logged',
          [['bSpatial'], [1, 2, 3, 4, 5, 6], True],
          [b._decisions['mix']['parents'], [r['revision'] for r in b.audit if r['action']=='branchDecision'],
           set(debits) < set(b.spent)])
    b.locked.add('aScore')
    before = deepcopy(b.locked)
    check('T17', 'locked branch cannot be reconsidered', ['sealed', True],
          [b.decide('J', 'run', 'too late', IDENTITY), b.locked == before])

    start = through(0)
    for key in ('K.42', 'H.42', 'O.42', 'C.42'):
        assert start.mark(key) == 'allowed'
    check('T18', 'fifth T and new seed with 16 valid', ['prerequisites', 'prerequisites'],
          [start.mark('T.42'), through(16).mark('H.17')])
    current = make(tier='recommended')
    configure(current)
    for key in current.plan.order:
        if key in current.plan.ancestors('bSpatial') | {'bSpatial'}:
            assert current.mark(key) == 'allowed'
    assert current.invalidate('H.42', 'missingValidation') == 'registered'
    assert current.downgrade('floor') == 'reduced'
    assert resources(current) == 'registered'
    assert current.review_reduced_scope(IDENTITY, expires_at=time() + EXPIRES) == 'registered'
    assert approve(current) == 'approved'
    assert current.decide('mix', 'skip', 'synthetic B graph-supported decision', IDENTITY) == 'registered'
    check('T05', 'branch revision requires fresh reduced-scope review even with current resources',
          ['scope_review', 'scope_review'], [approve(current), replay(current)])
    assert current.review_reduced_scope(IDENTITY, expires_at=time() + EXPIRES) == 'registered'
    check('T05', 'old operation grant cannot cross into a newly reviewed revision', 'permission', replay(current))
    reduced = through(12)
    count = deepcopy(reduced.spent)
    results = [reduced.downgrade('floor'), reduced.downgrade('floor'), reduced.downgrade('extended')]
    check('T19', 'downgrade retains 12 including 3 spent beyond floor, denies reset',
          [['reduced', 'reapproval', 'reapproval'], True, 9, 12, 33],
          [results, count == reduced.spent, reduced.plan.budget()['pools']['A'],
           len(reduced.spent), reduced._caps['A']])

    low = make()
    check('T36', 'no dedicated B time; no A replay resource grant', 'resources',
          low.set_replay_limits(batches=26, seconds=30, memory_bytes=64, disk_bytes=64, reserve_b_seconds=None))
    check('T36', 'missing B has positive reserve', [False, True],
          [capacity(a=50000, b=None, reserve_b=reserve, overhead=1000, spent=1000,
                    peak_memory=4, peak_disk=7) for reserve in (None, 50000)])


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--crash':
        resumed = Book.resume(sys.argv[2])
        assert resources(resumed) == 'registered'
        assert approve(resumed) == 'approved'
        replay(resumed, execute=lambda job, weights: os._exit(73))
        raise AssertionError('executor was not called')
    with TemporaryDirectory() as path:
        root = Path(path)
        guard_scenarios(root)
        backup_scenarios(root)
        executor_scenarios(root)
        interruption(root)
    branch_scenarios()
    print(json.dumps(dict(count=len(ROWS), rows=ROWS), ensure_ascii=False, indent=2))
