"""R1 static contract. All nodes and records below are symbolic. No model entry point."""
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timezone
from graphlib import TopologicalSorter
from hashlib import sha256
from math import ceil
import json
import os
from pathlib import Path
from stat import S_ISREG
from tempfile import NamedTemporaryFile
from threading import RLock
from time import time

FLOOR = 'K H O C HBB S N E SE'.split()
NUMERIC = 'T G HBA'.split()
CONTROLS = 'I Q U V W'.split()
REPEATS = 'H S E SE N I Q W'.split()
EXTRA = 'Hpast Hrest L J'.split()
TIERS = ('floor', 'recommended', 'extended')
SEEDS = (42, 17, 2026)
A_SEALS = {'aLock', 'aHeldText', 'aScore'}
CODE_SHA256 = sha256(Path(__file__).read_bytes()).hexdigest()
COMPARATORS = {
    'K': 'HA86', 'H': 'K', 'O': 'H', 'C': 'H', 'HBB': 'H',
    'S': 'H', 'N': 'H S', 'E': 'H', 'SE': 'S E', 'T': 'HA86', 'G': 'HA86',
    'HBA': 'HBB', 'I': 'H S', 'Q': 'H S', 'U': 'S', 'V': 'U', 'W': 'V',
    'Hpast': 'H', 'Hrest': 'H C', 'L': 'S', 'J': 'W SE',
}
TRIGGERS = {
    'Hpast': 'H_over_K', 'Hrest': 'C_vs_H_stable_nonzero_rest_delete_one',
    'L': 'S_over_H_and_landmarks_verified', 'J': 'SE_over_W',
    'wrong': 'real_over_identity_and_feasible_degree_matched_non_edges',
}
# Family IDs correspond to the approved D0.2 experiment definitions.
FAMILY = {c: name for name, group in {
    'A2': 'K H O C T G Hrest', 'A3': 'HBB HBA Hpast',
    'A5': 'S N E SE I Q L', 'A6': 'U V W J',
}.items() for c in group.split()}


def old_witness():
    """Recommended family DAG only. Historical counterexample, never active."""
    order = ('bSource aCache gReg bGraph bBase aBase aStation aEvent bTime bGnn '
             'aCal bGap bSpatial aH bTune aRest aPrior aS aSE gPost gDev aCost '
             'aControls aLock bConfirm bSubmit aHeldText aScore gMatch gReplay '
             'gLive reports aRaw').split()
    parents = ('-|-|-|bSource|bSource|aCache|aCache|aCache|bBase|bBase bGraph|'
               'aBase aStation aEvent|bTime|bGraph bTime|aBase gReg aCal|bSpatial|'
               'aH|aH|aH aStation|aS aEvent|aSE|gPost|aSE|aCost aRest aPrior|'
               'aControls aRest aPrior|bTune bGnn bGap|bConfirm|aLock|'
               'aLock aHeldText|aScore gPost|gMatch gDev|gReplay aScore|'
               'bSubmit gLive|-').split('|')
    dag = {node: ([] if p == '-' else p.split()) for node, p in zip(order, parents, strict=True)}
    families = {'aH': 'K H', 'aRest': 'O C T G', 'aPrior': 'HBB HBA',
                'aS': 'S N', 'aSE': 'E SE', 'aControls': 'I Q U V W'}
    first = [cfg for node in order for cfg in families.get(node, '').split()]
    return dag, first


class Plan:
    """Expand a hypothetical scope into a prerequisite table with one row per fit."""
    def __init__(self, tier, route='full', outcomes=None):
        if route not in {'full', 'time', 'development', 'numeric'}:
            raise ValueError(route)
        self.level = TIERS.index(tier)
        self.route = route
        self.rows = {}
        self.tasks = {}
        self.outcomes = dict(outcomes or {})
        self.reviewed = set()
        if route in ('full', 'numeric'):
            self.advanced()
        if route != 'numeric':
            self.basic()
        if route == 'full':
            self.add('reports', ['bSubmit', 'gLive'], 'R5', 'deliveryEvidence')
        if self.outcomes.keys() - self.reviewed:
            raise ValueError('unknown or out-of-range trigger')
        self.graph = {k: row['needs'] for k, row in self.rows.items()}
        self.order = list(TopologicalSorter(self.graph).static_order())
        if set(self.order) != self.rows.keys():
            raise ValueError('unresolved prerequisites')
        self.order.sort(key=lambda key: self.rows[key]['phase'])
        for k, parents in self.graph.items():
            if any(self.rows[parent]['phase'] > self.rows[k]['phase'] for parent in parents):
                raise ValueError('phase inversion')

    def add(self, key, needs, phase, permits='', **fit):
        if key in self.rows:
            raise ValueError(key)
        self.rows[key] = dict(needs=list(dict.fromkeys(needs)), phase=phase,
                              permits=[phase] + permits.split(), **fit)
        return key

    def extension(self, cfg, needs):
        self.reviewed.add(cfg)
        state = self.outcomes.get(cfg, 'run')
        if state not in ('run', 'skip', 'exit'):
            raise ValueError(state)
        evidence = {'skip': 'notTriggered', 'exit': 'documentedExit',
                    'run': TRIGGERS[cfg]}[state]
        self.add('decision.' + cfg, needs, 'R3', 'extension ' + evidence + '.' + cfg)
        return state == 'run'

    def advanced(self):
        full = self.route == 'full'
        self.add('aCache', [], 'R1', 'A0c')
        self.add('aBase', ['aCache'], 'R2', 'A1approved')
        if full:
            self.add('gReg', [], 'R2', 'emptyRegistry G1a')
            self.add('aStation', ['aCache'], 'R2', 'stationSource encoder')
            self.add('aEvent', ['aCache'], 'R2', 'eventSource encoder')
            structures = 'SE68 station302 positiveGate' + (' G68' if self.level else '')
            self.add('aCal', ['aBase', 'aStation', 'aEvent'], 'R2', 'trainingOnly ' + structures)
            self.add('aReady', ['aCal', 'gReg'], 'R2', 'measuredA reserveB fullScope')
        else:
            self.add('aCal', ['aBase'], 'R2', 'trainingOnly numericCalibration')
            self.add('aReady', ['aCal'], 'R2', 'measuredA reserveB separateNumericScope')

        def fit(cfg, seed, needs, phase, permits=''):
            key = f'{cfg}.{seed}'
            return self.add(key, ['aReady'] + needs, phase, 'fitA ' + permits,
                            cfg=cfg, seed=seed, family=FAMILY[cfg], pool='A',
                            compare=COMPARATORS[cfg], stage='train_validate', output='out6',
                            days=80 if cfg in ('HBB', 'HBA') else 86)

        first = []
        for cfg, parents in zip(FLOOR, ['', 'K.42', 'H.42', 'H.42', 'H.42',
                                      'H.42 aStation', 'S.42 aStation',
                                      'S.42 N.42 aEvent', 'S.42 E.42 aEvent'], strict=True):
            if not full and cfg not in ('K', 'H', 'O', 'C', 'HBB'):
                continue
            permit = {'C': 'futureWeatherTeaching', 'H': 'G1b' if full else ''}.get(cfg, '')
            first.append(fit(cfg, 42, parents.split(), 'R2', permit))
        if not full:
            # A separately approved five-configuration numerical branch only.
            self.add('aLock', first, 'R3', 'manifest partialDisclosure')
            self.add('aScore', ['aLock'], 'R4', 'unseal scoringRole')
            return

        self.add('core9', first, 'R2')
        self.add('gPost', ['H.42', 'SE.42'], 'R2', 'G1c')
        self.add('gDev', ['gPost'], 'R2', 'developmentOnly')
        self.add('aCost', ['S.42', 'SE.42', 'first12' if self.level else 'core9'],
                 'R3', 'costRegistered')
        lock = ['core9', 'aCost', 'gPost']
        if self.level:
            more = [fit(c, 42, ['core9', 'gPost'], 'R2',
                        'graphA' if c == 'G' else '') for c in NUMERIC]
            self.add('first12', ['core9'] + more, 'R2')
            controls = []
            for cfg in CONTROLS:
                needs = ['first12', 'aCost', 'aStation']
                if cfg in ('U', 'V', 'W'):
                    needs.append('aEvent')
                needs.extend({'V': ['U.42'], 'W': ['V.42']}.get(cfg, []))
                controls.append(fit(cfg, 42, needs, 'R3', 'Qverified' if cfg == 'Q' else ''))
            self.add('first17', ['first12'] + controls, 'R3')
            repeated = [fit(c, seed, ['first17'], 'R3', 'repeatGroup')
                        for c in REPEATS for seed in SEEDS[1:]]
            self.add('all33', repeated, 'R3')
            lock.append('all33')
        if self.level == 2:
            for c in EXTRA:
                if self.extension(c, ['all33']):
                    lock.extend(fit(c, s, ['decision.' + c], 'R3',
                                    'extraEncoding' if c in ('J', 'L') else '') for s in SEEDS)
                else:
                    lock.append('decision.' + c)
        self.add('aLock', lock, 'R3', 'manifest')
        self.add('aHeldText', ['aLock'], 'R4', 'unseal textRole encoder')
        self.add('aScore', ['aLock', 'aHeldText'], 'R4', 'unseal scoringRole')
        self.add('gMatch', ['aScore', 'gPost'], 'R4', 'G1d')
        self.add('gReplay', ['gMatch', 'gDev'], 'R4', 'lockedG2')
        self.add('gLive', ['gReplay', 'aScore'], 'R4', 'G3 hardControls')

    def basic(self):
        full = self.route == 'full'
        # Task projection records family-level dependencies separately from member IDs.
        def task(key, parents, members=(), phase='R2', permits=''):
            self.tasks[key] = parents.split()
            return self.add(key, parents.split() + list(members), phase, permits)

        def fit(c, family, stage, direction, seed, compare, needs, permit=''):
            pool = 'graph' if family == 'B5' else 'tree'
            phase = 'R4' if stage in ('confirm', 'submit') else 'R3' if c == 'wrong' else 'R2'
            key = f'{c}.{stage}.{direction}.{seed}'
            cal = 'bGraphCal' if pool == 'graph' else 'bTreeCal'
            return self.add(key, [cal] + needs, phase, 'fit' + pool + ' ' + permit,
                            cfg=c, family=family, stage=stage, output=direction,
                            seed=seed, compare=compare, pool=pool)

        def tree(c, family, parent, compare, permit='', extra=()):
            results = []
            for d in ('in', 'out'):
                pre = fit(c, family, 'inner', d, 42, compare, [parent, *extra], permit)
                results.append(fit(c, family, 'development', d, 42, compare, [pre], permit))
            return results

        task('bSource', '', phase='R1', permits='H25')
        task('bBase', 'bSource', phase='R1', permits='calendarB')
        task('bTreeCal', 'bSource', permits='trainingOnly measuredTree treeStructure')
        times = []
        for c in ('F0', 'F0+F1', 'F0+F2', 'F0+F3', 'F0+F5'):
            times.extend(tree(c, 'B3', 'bBase', 'B1' if c == 'F0' else 'F0'))
        task('bTime', 'bBase bTreeCal', times)
        task('bGap', 'bTime')
        if self.route == 'development':
            return
        if full:
            task('bGraph', 'bSource', phase='R1', permits='road')
            task('bGraphCal', 'bGraph', permits='trainingOnly measuredGraph graphStructure')
            spatial = tree('F0+F4', 'B3', 'bTime', 'F0', 'road', ['bGraph'])
            task('bSpatial', 'bGraph bTime', spatial)
        parent = 'bSpatial' if full else 'bTime'
        cap = 'fullB' if full else 'separateTimeScope'
        self.reviewed.add('mix')
        state = self.outcomes.get('mix', 'run')
        if state not in ('run', 'skip', 'exit'):
            raise ValueError(state)
        mix = tree('mix', 'B4', parent, 'first_admissible_pair', cap + ' eligiblePair') if state == 'run' else []
        self.add('featureChoice', [parent] + mix, 'R2', cap + (' noPair' if state == 'skip' else ' documentedExit.mix' if state == 'exit' else ''))
        tuned = []
        for c in (['depth6', 'eta03', 'L1'] if self.level else ['depth6']):
            tuned.extend(tree(c, 'B4', 'featureChoice', 'fixed_default', cap))
        task('bTune', parent, tuned, permits=cap)
        confirm = 'bTune bGap'
        graphs = []
        if full:
            def gnn(c, parent, compare):
                members = []
                for seed in SEEDS if self.level else (42,):
                    inner = fit(c, 'B5', 'inner', 'joint', seed, compare, [parent, 'bBase'])
                    members.append(fit(c, 'B5', 'development', 'joint', seed, compare, [inner]))
                return members
            for c in ('identity', 'real'):
                graphs.extend(gnn(c, 'bGraph', 'B1' if c == 'identity' else 'identity'))
            task('bGnn', 'bBase bGraph bGraphCal', graphs)
            confirm += ' bGnn'
            if self.level == 2:
                run = self.extension('wrong', ['bGnn'])
                extra = gnn('wrong', 'decision.wrong', 'real') if run else ['decision.wrong']
                task('bExtra', 'bGnn', extra, phase='R3')
                confirm += ' bExtra'
        self.add('bLock', confirm.split(), 'R4', 'manifestB')
        check = [fit(c, 'B6', 'confirm', d, 42, ref, ['bLock'])
                 for d in ('in', 'out') for c, ref in [('Xcheck', 'X'), ('gapcheck', 'F0+F1')]]
        submit = [fit('Xsubmit', 'B6', 'submit', d, 42, 'X', ['bConfirm'], 'P28')
                  for d in ('in', 'out')]
        for key in graphs:
            row = self.rows[key]
            for stage, first, target in [('confirm', 'bLock', check), ('submit', 'bConfirm', submit)]:
                target.append(fit(row['cfg'], 'B5', stage, 'joint', row['seed'],
                                  row['compare'], [first], 'P28' if stage == 'submit' else ''))
        task('bConfirm', confirm, check, 'R4', 'confirmOnce')
        task('bSubmit', 'bConfirm', submit, 'R4', 'P28')

    def ancestors(self, node):
        found = set()
        stack = list(self.graph[node])
        while stack:
            k = stack.pop()
            if k not in found:
                found.add(k)
                stack.extend(self.graph[k])
        return found

    def budget(self):
        counts = Counter(row['pool'] for row in self.rows.values() if 'pool' in row)
        days = [r['days'] for r in self.rows.values() if r.get('pool') == 'A']
        train = sum(ceil(d * 17 / 8) * 60 for d in days)
        validation = ceil(12 * 17 / 8) * 60 * len(days)
        held = ceil(25 * 17 / 8) * len(days)
        updates = sum(ceil(d * 17 / 64) * 60 for d in days)
        return dict(pools=dict(counts), total=counts.total(), train=train,
                    validation=validation, held=held, physical=train + validation + held,
                    updates=updates, replay_separate=validation // 60)


@dataclass
class _HistoricalBook:
    """Single-writer symbolic ledger. There is no training or scheduler adapter.

    Actors, resources and signed scope decisions must be authenticated by a
    future caller. The static fixture mode is only for historical graph tests.
    """
    plan: Plan
    permits: set = field(default_factory=set)
    records: list = field(default_factory=list)
    spent: dict = field(default_factory=dict)
    status: dict = field(default_factory=dict)
    # Locked scope is separate from the original non-refundable debit counters.
    locked: set = field(default_factory=set)
    same_x_as_gap: bool = False
    static_fixture: bool = False
    checkpoint: Path | None = field(default=None, repr=False)
    _scope: dict = field(init=False, repr=False)
    _caps: dict = field(init=False, repr=False)
    _reduced: bool = field(default=False, init=False)
    _checkpoint_failed: bool = field(default=False, init=False, repr=False)
    _revision: int = field(default=0, init=False)
    _resource_epoch: int = field(default=0, init=False)
    _resource_proof: dict = field(default_factory=dict, init=False)
    _scope_review: dict = field(default_factory=dict, init=False)
    _guard: RLock = field(default_factory=RLock, init=False, repr=False)
    _runs: dict = field(default_factory=dict, init=False)
    _grants: dict = field(default_factory=dict, init=False)
    _limits: dict = field(default_factory=dict, init=False)
    _replays: dict = field(default_factory=dict, init=False)
    _decisions: dict = field(default_factory=dict, init=False)
    audit: list = field(default_factory=list, init=False)

    def __post_init__(self):
        self._scope = self.snapshot()
        self._caps = self.plan.budget()['pools']
        if self.checkpoint is not None:
            self.checkpoint = Path(self.checkpoint)
            self.checkpoint.touch(mode=0o600, exist_ok=False)
            self._save()

    def snapshot(self):
        return dict(plan=deepcopy(vars(self.plan)), same_x_as_gap=self.same_x_as_gap,
                    static_fixture=self.static_fixture)

    def matches(self):
        # A different decision/role must never borrow the validity of the same node ID.
        return (not self._checkpoint_failed and self._scope['plan'] == vars(self.plan)
                and self._scope['same_x_as_gap'] == self.same_x_as_gap
                and self._scope['static_fixture'] == self.static_fixture)

    def downgrade(self, tier, *, actor='coordinator'):
        with self._guard:
            if actor != 'coordinator':
                return 'read_only'
            if not self.matches() or self.plan.route != 'full' or self.locked or self._busy():
                return 'reapproval'
            if tier not in TIERS or TIERS.index(tier) >= self.plan.level:
                return 'reapproval'
            old = self.plan.level
            mix = self.plan.outcomes.get('mix', 'run')
            self.plan = Plan(tier, outcomes={'mix': mix})
            self._advance_revision()
            self._reduced = True
            self._scope_review = {}
            self._resource_epoch += 1
            self._resource_proof = {}
            self.permits.difference_update({'resourceHeadroom', 'reducedScopeReviewed'})
            self.records.append(['scopeReduced', tier])
            self._event('scopeReduced', before=TIERS[old], after=tier, revision=self._revision)
            self._save()
            return 'reduced'

    def _event(self, action, **fields):
        event = dict(utc=datetime.now(timezone.utc).isoformat(), action=action, **fields)
        self.audit.append(event)
        return event

    def _plan_digest(self):
        snapshot = self.snapshot()
        snapshot['plan']['reviewed'] = sorted(snapshot['plan']['reviewed'])
        return sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()

    def _advance_revision(self):
        self._revision += 1
        self._scope = self.snapshot()

    def _busy(self):
        return any(row['state'] in ('reserved', 'executing') for row in self._replays.values())

    def decide(self, branch, outcome, reason, evidence, *, actor='coordinator'):
        """Record a triggered run, an unsupported skip, or a documented exit."""
        with self._guard:
            if actor != 'coordinator':
                return 'read_only'
            if not self.matches() or self._busy():
                return 'reapproval'
            if branch not in self.plan.reviewed:
                return 'outside'
            relevant_locks = {'bLock', 'bConfirm'} if branch in ('mix', 'wrong') else A_SEALS
            if self.locked & relevant_locks:
                return 'sealed'
            if branch in self._decisions:
                return 'once'
            if self._reduced and not self._reduction_current():
                return 'scope_review'
            if (outcome not in ('run', 'skip', 'exit') or not isinstance(reason, str)
                    or not reason.strip() or not valid_digest(evidence)):
                return 'evidence'
            parent = {'mix': ['bSpatial' if self.plan.route == 'full' else 'bTime'],
                      'wrong': ['bGnn']}.get(branch, ['all33'])
            if not self.valid().issuperset(parent):
                return 'prerequisites'
            old = self.plan.outcomes.get(branch, 'pending')
            candidate = Plan(TIERS[self.plan.level], self.plan.route, self.plan.outcomes | {branch: outcome})
            changed = {key for key in self.plan.rows.keys() | candidate.rows.keys()
                       if self.plan.rows.get(key) != candidate.rows.get(key)}
            gate = 'featureChoice' if branch == 'mix' else 'decision.' + branch
            if (changed | {gate}) & (self.spent.keys() | self.status.keys()):
                return 'once'
            row = candidate.rows[gate]
            required = set(row['permits'])
            if branch == 'mix' and outcome == 'run':
                required.add('eligiblePair')
            if not self.permits.issuperset(required):
                return 'permission'
            before = self._revision
            before_digest = self._plan_digest()
            self.plan = candidate
            self._advance_revision()
            self._decisions[branch] = self._event(
                'branchDecision', branch=branch, previous=old, outcome=outcome, parents=parent,
                reason=reason, evidence=evidence, before_revision=before, revision=self._revision,
                before_plan=before_digest, after_plan=self._plan_digest(),
                route=self.plan.route, tier=TIERS[self.plan.level])
            self._save()
            return 'registered'

    def _branch_pending(self, key, row):
        if self.static_fixture:
            return False
        if key == 'featureChoice' or row.get('cfg') == 'mix':
            return 'mix' not in self._decisions
        return key.startswith('decision.') and key.split('.', 1)[1] not in self._decisions

    def review_reduced_scope(self, evidence, *, expires_at, actor='coordinator'):
        with self._guard:
            if actor != 'coordinator':
                return 'read_only'
            if not self.matches() or not self._reduced or self.locked or self._busy():
                return 'reapproval'
            if not valid_digest(evidence) or not valid_time(expires_at) or expires_at <= time():
                return 'evidence'
            self._scope_review = dict(revision=self._revision, plan=self._plan_digest(),
                                      evidence=evidence, expires_at=expires_at)
            self._event('reducedScopeReviewed', proof=self._scope_review)
            self._save()
            return 'registered'

    def _reduction_current(self):
        if 'resourceHeadroom' not in self.permits:
            return False
        if self.static_fixture:
            return 'reducedScopeReviewed' in self.permits
        return (self._scope_review.get('revision') == self._revision
                and self._scope_review['expires_at'] > time())

    def _common(self, row, *, compute):
        if compute and self._reduced and not self._reduction_current():
            return 'scope_review'
        if self.plan.route == 'time' and 'separateTimeScope' not in self.permits:
            return 'permission'
        if not self.permits.issuperset(row['permits']):
            return 'permission'
        if not self.valid().issuperset(row['needs']):
            return 'prerequisites'
        return 'allowed'

    def valid(self):
        with self._guard:
            if not self.matches():
                return set()
            passed = set()
            for key in self.plan.order:
                source = key.replace('gapcheck.', 'Xcheck.') if self.same_x_as_gap else key
                if 'pool' in self.plan.rows[source] and self.spent.get(source) != self.plan.rows[source]['pool']:
                    continue
                if self.status.get(source) == 'valid' and passed.issuperset(self.plan.graph[key]):
                    passed.add(key)
            return passed

    def check(self, key, actor='batch'):
        with self._guard:
            if not self.matches():
                return 'reapproval'
            if key not in self.plan.rows:
                return 'outside'
            row = self.plan.rows[key]
            if actor != 'batch':
                return 'read_only'
            if self.same_x_as_gap and row.get('cfg') == 'gapcheck':
                return 'reuse_only'
            if key in self.locked or (key in self.status and key not in self.spent):
                return 'once'
            if key in self.spent:
                return 'debited'
            if self._branch_pending(key, row):
                return 'decision_required'
            permission = self._common(row, compute=True)
            if permission != 'allowed':
                return permission
            if self._busy():
                return 'busy'
            if 'pool' in row:
                pool = row['pool']
                if (pool == 'A' and self.locked & A_SEALS or
                        pool != 'A' and row['phase'] != 'R4' and self.locked & {'bLock', 'bConfirm'}):
                    return 'sealed'
                used = Counter(self.spent.values())
                if used[pool] >= self._caps[pool]:
                    return 'limit'
                if 'resourceHeadroom' not in self.permits or (self._limits and not self._resources_current()):
                    return 'resources'
            return 'allowed'

    def set_replay_limits(self, *, batches, seconds, memory_bytes, disk_bytes, reserve_b_seconds,
                          actor='coordinator'):
        """Set a single explicitly approved symbolic A replay envelope."""
        with self._guard:
            if actor != 'coordinator':
                return 'read_only'
            if not self.matches() or self._limits or self.locked or self._busy():
                return 'reapproval'
            limits = dict(batches=batches, seconds=seconds, memory_bytes=memory_bytes,
                          disk_bytes=disk_bytes, reserve_b_seconds=reserve_b_seconds)
            if any(type(value) is not int or value <= 0 for value in limits.values()):
                return 'resources'
            hours = (16, 48, 72)[self.plan.level]
            gib = 1024**3
            if (batches > self.plan.budget()['replay_separate']
                    or seconds + reserve_b_seconds > hours * 3600
                    or memory_bytes > 6 * gib or disk_bytes > (6, 10, 14)[self.plan.level] * gib):
                return 'resources'
            self._limits = limits
            self._event('replayLimits', revision=self._revision, limits=limits)
            self._save()
            return 'registered'

    def update_replay_resources(self, evidence, *, seconds, memory_bytes, disk_bytes,
                                expires_at, actor='coordinator'):
        with self._guard:
            if actor != 'coordinator':
                return 'read_only'
            if not self.matches() or not self._limits:
                return 'reapproval'
            available = dict(seconds=seconds, memory_bytes=memory_bytes, disk_bytes=disk_bytes)
            if (not valid_digest(evidence) or not valid_time(expires_at) or expires_at <= time()
                    or any(type(v) is not int or not 0 <= v <= self._limits[k] for k, v in available.items())):
                return 'resources'
            self._resource_epoch += 1
            self._resource_proof = dict(available=available, evidence=evidence,
                                        expires_at=expires_at, epoch=self._resource_epoch)
            if min(available.values()) == 0:
                self.permits.discard('resourceHeadroom')
            else:
                self.permits.add('resourceHeadroom')
            self._event('replayResources', proof=self._resource_proof)
            self._save()
            return 'registered'

    def _resources_current(self):
        return ('resourceHeadroom' in self.permits
                and self._resource_proof.get('expires_at', 0) > time()
                and min(self._resource_proof['available'].values()) > 0)

    def approve_replay(self, key, *, expires_at, physical_batch, seconds, memory_bytes, disk_bytes,
                       actor='coordinator'):
        with self._guard:
            if actor != 'coordinator':
                return 'read_only'
            if (not self.matches() or key not in self.plan.rows or self.spent.get(key) != 'A'
                    or key not in self._runs or self.plan.rows[key].get('pool') != 'A'
                    or self.plan.rows[key].get('stage') != 'train_validate'
                    or self.status.get(key) != 'missingValidation' or self.locked & A_SEALS
                    or key in self._replays or self._busy()):
                return 'unrecoverable'
            if not valid_time(expires_at) or expires_at <= time():
                return 'permission'
            if any(type(x) is not int or x <= 0 for x in (physical_batch, seconds, memory_bytes, disk_bytes)):
                return 'resources'
            if physical_batch > 204:
                return 'resources'
            ok = self._common(self.plan.rows[key], compute=True)
            if ok != 'allowed':
                return ok
            if not self._resources_current():
                return 'resources'
            if 'replayApproved' not in self.permits:
                return 'permission'
            self._grants[key] = dict(revision=self._revision, expires_at=expires_at,
                                     resource_epoch=self._resource_epoch,
                                     fingerprint=self._runs[key]['fingerprint'],
                                     physical_batch=physical_batch, batches=ceil(204 / physical_batch),
                                     seconds=seconds, memory_bytes=memory_bytes, disk_bytes=disk_bytes)
            self._event('replayApproved', key=key, grant=dict(self._grants[key]))
            self._save()
            return 'approved'

    def _replay_permission(self, key):
        row = self.plan.rows[key]
        if self.locked & A_SEALS:
            return 'sealed'
        if (row.get('pool') != 'A' or row.get('stage') != 'train_validate'
                or self.status.get(key) != 'missingValidation'):
            return 'unrecoverable'
        common = self._common(row, compute=True)
        if common != 'allowed':
            return common
        if not self._resources_current():
            return 'resources'
        grant = self._grants.get(key)
        if ('replayApproved' not in self.permits or not grant or grant['revision'] != self._revision
                or grant['resource_epoch'] != self._resource_epoch or grant['expires_at'] <= time()
                or grant['fingerprint'] != self._runs[key]['fingerprint']):
            return 'permission'
        return 'allowed'

    def _denied(self, key, reason):
        self._event('recoveryRejected', key=key, reason=reason, revision=self._revision)
        self._save()
        return reason

    def recover(self, key, proof, *, fingerprint=None, replay=False, actor='batch', execute=None, validate=None):
        """Verify a full backup or execute one precharged validation-only job.

        Proof maps artifact names to bytes read by the caller. The replay
        executor only gets a synthetic job and its supplied weight bytes.
        The independent validator returns True only after checking the output.
        """
        with self._guard:
            if not self.matches() or key not in self.plan.rows:
                return self._denied(key, 'outside')
            if actor != 'batch':
                return self._denied(key, 'read_only')
            if replay and key in self._replays:
                return self._denied(key, 'once')
            row = self.plan.rows[key]
            if (self.spent.get(key) != row.get('pool') or key not in self.spent
                    or self.status.get(key) not in ('damaged', 'missingValidation')):
                return self._denied(key, 'unrecoverable')
            if self._busy():
                return self._denied(key, 'busy')
            run = self._runs.get(key)
            if run is None or fingerprint != run['fingerprint'] or row != run['row']:
                return self._denied(key, 'identity')
            if replay:
                allowed = self._replay_permission(key)
            else:
                allowed = self._common(row, compute=False)
            if allowed != 'allowed':
                return self._denied(key, allowed)
            expected = run['artifacts']
            if replay:
                expected = {k: v for k, v in expected.items() if k != 'validation'}
            backup = proof.copy() if type(proof) is dict else {}
            if artifact_digests(backup) != expected:
                return self._denied(key, 'incomplete_backup' if not replay else 'identity')
            if not replay:
                return self._commit_recovery(key, 'restore')
            if not callable(execute) or not callable(validate) or execute is validate:
                return self._denied(key, 'executor_required')
            if self.checkpoint is None:
                return self._denied(key, 'checkpoint_required')
            grant = self._grants[key]
            current = self._resource_proof['available']
            if (any(grant[unit] > current[unit] for unit in current)
                    or any(sum(r['cost'][unit] for r in self._replays.values()) + grant[unit] > self._limits[unit]
                           for unit in ('batches', 'seconds', 'disk_bytes'))):
                return self._denied(key, 'limit')
            job = dict(key=key, fingerprint=fingerprint, scope_revision=self._revision,
                       physical_batch=grant['physical_batch'], originals=204, batches=grant['batches'])
            self._event('replayPrepared', job=job)
            self._replays[key] = dict(state='reserved', job=job,
                                      cost={u: grant[u] for u in ('batches', 'seconds', 'disk_bytes', 'memory_bytes')})
            self._event('replayReserved', key=key, cost=self._replays[key]['cost'])
            self._save()  # Durably debit before the executor gets any control.
            self._replays[key]['state'] = 'executing'
            self._event('replayExecuting', key=key)
            self._save()
            if self._replay_permission(key) != 'allowed':
                return self._fail_replay(key, 'permission_before_execution')
        try:
            output = execute(deepcopy(job), backup['weights'])
            valid = (validate(deepcopy(job), output) is True and type(output) is bytes
                     and sha256(output).hexdigest() == run['artifacts']['validation'])
        except BaseException as error:
            with self._guard:
                self._fail_replay(key, type(error).__name__)
            if not isinstance(error, Exception):
                raise
            return 'failed'
        with self._guard:
            if not valid or not self.matches() or self._replay_permission(key) != 'allowed':
                return self._fail_replay(key, 'receipt_or_permission')
            return self._commit_recovery(key, 'replay', receipt=sha256(output).hexdigest())

    def _commit_recovery(self, key, method, *, receipt=None):
        before_status, before_records, before_audit = self.status[key], len(self.records), len(self.audit)
        if receipt is not None:
            replay = self._replays[key]
            replay.update(state='committed', receipt=receipt)
            self._event('replayVerified', key=key, receipt=receipt)
            self.records.append([key, f'validationReplay{replay["cost"]["batches"]}'])
        self.status[key] = 'valid'
        self.records.append([key, 'restored'])
        self._event('recovered', key=key, method=method, fingerprint=self._runs[key]['fingerprint'])
        try:
            self._save()
        except OSError:
            self._checkpoint_failed = True
            self.status[key] = before_status
            del self.records[before_records:]
            del self.audit[before_audit:]
            if receipt is not None:
                replay.pop('receipt')
                replay.update(state='failed', reason='checkpoint_error')
            self._event('checkpointError', key=key, during=method)
            raise
        return 'restored'

    def _fail_replay(self, key, reason):
        self._replays[key].update(state='failed', reason=reason)
        self._event('replayFailed', key=key, reason=reason)
        self._save()
        return 'failed'

    def _save(self):
        if self.checkpoint is None:
            return
        if not self.matches():
            return
        path = Path(self.checkpoint)
        state = dict(schema=1, schedule_code_sha256=CODE_SHA256, plan_sha256=self._plan_digest(),
                     plan=[TIERS[self.plan.level], self.plan.route, self.plan.outcomes],
                     permits=sorted(self.permits), locked=sorted(self.locked), records=self.records,
                     spent=self.spent, status=self.status, same_x_as_gap=self.same_x_as_gap,
                     static_fixture=self.static_fixture, caps=self._caps, reduced=self._reduced,
                     revision=self._revision, resource_epoch=self._resource_epoch,
                     resource_proof=self._resource_proof, scope_review=self._scope_review, runs=self._runs,
                     grants=self._grants, limits=self._limits,
                     replays=self._replays, decisions=self._decisions, audit=self.audit)
        temp_path = None
        try:
            with NamedTemporaryFile(dir=path.parent, delete=False, mode='w', encoding='utf-8') as temp:
                temp_path = Path(temp.name)
                json.dump(state, temp, allow_nan=False)
                temp.flush()
                os.fsync(temp.fileno())
            os.replace(temp_path, path)
            temp_path = None
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        except OSError:
            self._checkpoint_failed = True
            if temp_path is not None:
                # The sole writer owns this staging file even if replacement fails.
                try:
                    temp_path.unlink(missing_ok=True)
                except OSError:
                    pass
            raise

    @classmethod
    def resume(cls, path):
        """Open the private latest checkpoint after the previous writer has stopped."""
        path = Path(path)
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), encoding='utf-8') as file:
            info = os.fstat(file.fileno())
            if not S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise ValueError('checkpoint must be a private owned regular file')
            state = json.load(file)
        if state['schema'] != 1 or state['schedule_code_sha256'] != CODE_SHA256:
            raise ValueError('unsupported ledger schema or schedule source changed')
        book = cls(Plan(*state['plan']), permits=set(state['permits']), locked=set(state['locked']),
                   records=state['records'], spent=state['spent'], status=state['status'],
                   same_x_as_gap=state['same_x_as_gap'], static_fixture=state['static_fixture'])
        if book._plan_digest() != state['plan_sha256']:
            raise ValueError('checkpoint schedule content changed')
        book.checkpoint = path
        for k in ('caps', 'reduced', 'revision', 'resource_epoch', 'resource_proof', 'scope_review', 'runs',
                  'grants', 'limits', 'replays', 'decisions'):
            setattr(book, '_' + k, state[k])
        book.audit = state['audit']
        book._resource_epoch += 1
        book._resource_proof = {}
        book.permits.discard('resourceHeadroom')
        book._event('resumed', revision=book._revision, resource_epoch=book._resource_epoch)
        for key, job in book._replays.items():
            if job['state'] in ('reserved', 'executing'):
                book._fail_replay(key, 'interrupted')
        book._save()
        return book

    def invalidate(self, key, state, *, actor='auditor'):
        with self._guard:
            if actor != 'auditor':
                return 'read_only'
            if not self.matches() or key not in self.plan.rows or key not in self.status:
                return 'outside'
            if state not in ('damaged', 'missingValidation', 'invalidated'):
                return 'identity'
            old = self.status[key]
            self.status[key] = state
            self._event('invalidated', key=key, before=old, after=state, revision=self._revision)
            self._save()
            return 'registered'

    def mark(self, key, state='valid', *, fingerprint=None, artifacts=None, actor='batch'):
        with self._guard:
            result = self.check(key, actor)
            if result != 'allowed':
                return result
            row = self.plan.rows[key]
            if state not in ('valid', 'failed', 'inProgress'):
                return 'invalid_state'
            if fingerprint is not None or artifacts is not None:
                digests = artifact_digests(artifacts)
                if (not valid_digest(fingerprint) or 'pool' not in row or state != 'valid'
                        or set(digests) != {'weights', 'validation', 'metrics', 'metadata'}):
                    return 'identity'
                self._runs[key] = dict(fingerprint=fingerprint, artifacts=digests, row=deepcopy(row))
            if 'pool' in row:
                self.spent[key] = row['pool']
            if key in ('aLock', 'aScore', 'aHeldText', 'bLock', 'bConfirm', 'bSubmit'):
                self.locked.add(key)
            if self.same_x_as_gap and row.get('cfg') == 'Xcheck':
                alias = key.replace('Xcheck', 'gapcheck')
                self.status[alias] = state
                self.records.append([alias, 'alias_' + key])
            self.status[key] = state
            self.records.append([key, state])
            self._save()
            return result


def valid_digest(value):
    return (isinstance(value, str) and len(value) == 64
            and all(char in '0123456789abcdef' for char in value))


def artifact_digests(mapping):
    if not isinstance(mapping, dict) or any(type(k) is not str or type(v) is not bytes for k, v in mapping.items()):
        return {}
    return {name: sha256(blob).hexdigest() for name, blob in mapping.items()}


def valid_time(value):
    # Unix seconds must fit within the supported UTC calendar (years through 9999).
    return type(value) in (int, float) and 0 < value < 253402300800
