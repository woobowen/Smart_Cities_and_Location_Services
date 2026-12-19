"""R1 static contract. All nodes and records below are symbolic. No model entry point."""
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass, field
from graphlib import TopologicalSorter
from math import ceil

FLOOR = 'K H O C HBB S N E SE'.split()
NUMERIC = 'T G HBA'.split()
CONTROLS = 'I Q U V W'.split()
REPEATS = 'H S E SE N I Q W'.split()
EXTRA = 'Hpast Hrest L J'.split()
TIERS = ('floor', 'recommended', 'extended')
SEEDS = (42, 17, 2026)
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
        if state not in ('run', 'skip'):
            raise ValueError(state)
        mix = tree('mix', 'B4', parent, 'first_admissible_pair', cap + ' eligiblePair') if state == 'run' else []
        self.add('featureChoice', [parent] + mix, 'R2', cap + (' noPair' if not mix else ''))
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
class Book:
    """Symbolic pre-debit ledger. 'valid' stands for the exact, complete audited fingerprint."""
    plan: Plan
    permits: set = field(default_factory=set)
    records: list = field(default_factory=list)
    spent: dict = field(default_factory=dict)
    status: dict = field(default_factory=dict)
    # Locked scope is separate from the original non-refundable debit counters.
    locked: set = field(default_factory=set)
    same_x_as_gap: bool = False
    _scope: dict = field(init=False, repr=False)
    _caps: dict = field(init=False, repr=False)
    _reduced: bool = field(default=False, init=False)

    def __post_init__(self):
        self._scope = self.snapshot()
        self._caps = self.plan.budget()['pools']

    def snapshot(self):
        return dict(plan=deepcopy(vars(self.plan)), same_x_as_gap=self.same_x_as_gap)

    def matches(self):
        # A different decision/role must never borrow the validity of the same node ID.
        return (self._scope['plan'] == vars(self.plan)
                and self._scope['same_x_as_gap'] == self.same_x_as_gap)

    def downgrade(self, tier):
        if not self.matches() or self.plan.route != 'full' or self.locked:
            return 'reapproval'
        if tier not in TIERS or TIERS.index(tier) >= self.plan.level:
            return 'reapproval'
        mix = self.plan.outcomes.get('mix', 'run')
        self.plan = Plan(tier, outcomes={'mix': mix})
        self._scope = self.snapshot()
        self._reduced = True
        self.permits.difference_update({'resourceHeadroom', 'reducedScopeReviewed'})
        self.records.append(['scopeReduced', tier])
        return 'reduced'

    def valid(self):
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
        if self._reduced and not {'resourceHeadroom', 'reducedScopeReviewed'} <= self.permits:
            return 'scope_review'
        if self.plan.route == 'time' and 'separateTimeScope' not in self.permits:
            return 'permission'
        if not self.permits.issuperset(row['permits']):
            return 'permission'
        if not self.valid().issuperset(row['needs']):
            return 'prerequisites'
        if 'pool' in row:
            pool = row['pool']
            if (pool == 'A' and self.locked & {'aLock', 'aScore'} or
                    pool != 'A' and row['phase'] != 'R4' and self.locked & {'bLock', 'bConfirm'}):
                return 'sealed'
            used = Counter(self.spent.values())
            if used[pool] >= self._caps[pool]:
                return 'limit'
            if 'resourceHeadroom' not in self.permits:
                return 'resources'
        return 'allowed'

    def recover(self, key, proof, *, replay=False):
        # Restoration never grants a second training attempt.
        if not self.matches() or key not in self.plan.rows:
            return 'outside'
        if key not in self.spent or self.status.get(key) not in ('damaged', 'missingValidation'):
            return 'unrecoverable'
        if proof != 'verifiedSameFingerprint' or not self.valid().issuperset(self.plan.graph[key]):
            return 'identity'
        if replay:
            if self.spent[key] != 'A' or 'replayApproved' not in self.permits:
                return 'permission'
            if self.status[key] != 'missingValidation' or 'aLock' in self.locked:
                return 'sealed'
            self.records.append([key, 'validationReplay26'])
        self.status[key] = 'valid'
        self.records.append([key, 'restored'])
        return 'restored'

    def mark(self, key, state='valid'):
        result = self.check(key)
        if result != 'allowed':
            return result
        if 'pool' in self.plan.rows[key]:
            self.spent[key] = self.plan.rows[key]['pool']
        if key in ('aLock', 'aScore', 'aHeldText', 'bLock', 'bConfirm', 'bSubmit'):
            self.locked.add(key)
        if self.same_x_as_gap and self.plan.rows[key].get('cfg') == 'Xcheck':
            alias = key.replace('Xcheck', 'gapcheck')
            self.status[alias] = state
            self.records.append([alias, 'alias_' + key])
        self.status[key] = state
        self.records.append([key, state])
        return result
