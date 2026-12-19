"""R1.5.4 single-project synthetic execution. No scheduler or model adapters."""
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import tempfile
from threading import RLock
from uuid import uuid4
from time import time
from types import MappingProxyType

import b4
from routes import B_DECISIONS, CurrentPlan
from plan import TIERS, TRIGGERS
from resource_policy import (DIMENSIONS, TIER_LIMITS, CostError, capacity_blocker,
                             execution_blocker, measurement, needs_road, normalize_work,
                             quote, settlement_cost)

SCHEMA = 'lab3-r154-synthetic-1'
CUMULATIVE = DIMENSIONS[:3]
PEAK = DIMENSIONS[3:]
POOLS = ('A', 'tree', 'graph', 'shared')
LIVE = {'reserved', 'running'}
SPENT = {'succeeded', 'failed', 'quarantined'}
ARTIFACTS = {'weights', 'validation', 'metrics', 'metadata'}
MANIFEST = {'candidates', 'code', 'weights', 'seeds', 'params', 'mask', 'scorer',
            'thresholds', 'fallback'}
BRANCHES = {'A', 'B', 'shared'}
LIMIT = 2**63 - 1
MAX_CHECKPOINT_BYTES = 64 * 1024**2


class LedgerError(RuntimeError):
    pass


class Indeterminate(LedgerError):
    """The caller must reconcile this operation, never infer retry safety."""
    def __init__(self, op):
        self.op = op
        super().__init__(f'outcome_unknown:{op}')


class _EligibilityChanged(LedgerError):
    """A positive result failed the last check before durable replacement."""


def ensure(condition, reason):
    if not condition:
        raise LedgerError(reason)


def encoded(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(',', ':')).encode()


def digest(value):
    return sha256(encoded(value)).hexdigest()


def is_hash(value):
    return type(value) is str and re.fullmatch('[0-9a-f]{64}', value) is not None


def id_ok(value):
    return type(value) is str and re.fullmatch('[A-Za-z0-9][A-Za-z0-9_.+-]{0,127}', value) is not None


def natural(value):
    return type(value) is int and 0 <= value <= LIMIT


def vector(value):
    ensure(type(value) is dict and set(value) <= set(DIMENSIONS) and
           all(natural(n) for n in value.values()), 'invalid_cost')
    return {k: value.get(k, 0) for k in DIMENSIONS}


def artifacts_hash(mapping):
    ensure(type(mapping) is dict and mapping and all(id_ok(k) and type(v) is bytes and v
             for k, v in mapping.items()), 'invalid_artifacts')
    return {k: sha256(data).hexdigest() for k, data in mapping.items()}


def execution_code():
    base = Path(__file__).resolve().parent
    return digest({n: sha256((base / n).read_bytes()).hexdigest()
                   for n in ('ledger.py', 'routes.py', 'plan.py', 'resource_policy.py', 'b4.py')})


def plan_id(plan):
    return digest(dict(tier=TIERS[plan.level], b_route=plan.b_route,
                       outcomes=plan.outcomes, rows=plan.rows, order=plan.order))


def durable_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def unique_pairs(pairs):
    result=dict(pairs)
    ensure(len(result)==len(pairs),'duplicate checkpoint field')
    return result


def read_atomic(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        st = os.fstat(stream.fileno())
        ensure(stat.S_ISREG(st.st_mode) and st.st_nlink == 1
               and st.st_uid == os.getuid() and st.st_mode & 0o077 == 0
               and st.st_size <= MAX_CHECKPOINT_BYTES, 'unsafe ledger file')
        try:
            env = json.load(stream,object_pairs_hook=unique_pairs)
            body = env['state']
            ensure(set(env) == {'state', 'sha256'} and digest(body) == env['sha256'],
                   'ledger envelope digest')
            return body
        except (ValueError, TypeError, KeyError) as error:
            raise LedgerError('invalid ledger envelope') from error


@dataclass(frozen=True)
class Lease:
    permissions: frozenset
    expires: int
    proof: str
    revision: int
    epoch: int
    manifest: str | None


class Ledger:
    """Trusted coordinator owns this object, the root and the injected clock.

    Callers' roles, meter, artifact verifier and reconciliation are simulated by
    its trusted caller. They are not self-authenticating strings or digests.
    """

    @classmethod
    def create(cls, root, project, *, limits, tier='recommended', b_route='full',
               now=None, fault=None, route='full'):
        ensure(route == 'full', 'full_project_only')
        return cls(root, project, now, fault, (tier, b_route, limits))

    @classmethod
    def open(cls, root, project, *, now=None, fault=None, route='full'):
        ensure(route == 'full', 'full_project_only')
        return cls(root, project, now, fault, None)

    def __init__(self, root, project, now, fault, creation):
        root = Path(root).absolute()
        ensure(id_ok(project) and root.is_dir() and root.resolve() == root
               and root.stat().st_uid == os.getuid() and root.stat().st_mode & 0o077 == 0,
               'unsafe project registry')
        registry_stat=root.stat()
        self._registry=digest([registry_stat.st_dev,registry_stat.st_ino])
        self.path = root / (project + '.json')
        self._anchor = root / (project + '.anchor')
        self._fact_fence = root / (project + '.science-pending')
        self._issuer_file = root / (project + '.issuer')
        self._issued = dict(registry=self._registry, project=project, science={}, meters={})
        self._issuer_dirty = False
        self._fd = os.open(root / (project + '.lock'), os.O_RDWR | os.O_CREAT
                           | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        self._mutex = RLock()
        self._pid = os.getpid()
        self._session = uuid4().hex
        self._now = now or (lambda: int(time()))
        self._fault = fault or (lambda point, op: None)
        self._unknown = None
        self._committing = None
        self._changing = False
        self._unwritten_facts = {}
        self._lease = {}
        self._catalog = {}
        self._current_calibration = {}
        self._lease_gen = 0
        self._last_time = 0
        self._opened = creation is None
        try:
            st = os.fstat(self._fd)
            ensure(stat.S_ISREG(st.st_mode) and st.st_nlink == 1
                   and st.st_uid == os.getuid() and st.st_mode & 0o077 == 0,
                   'unsafe writer lock')
            try:
                fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise LedgerError('second_writer') from error
            durable_dir(root)
            self._active_sample = None
            if creation:
                ensure(not any(os.path.lexists(p) for p in (self.path,self._anchor,self._fact_fence,self._issuer_file)),
                       'existing_project')
                tier, b_route, limits = creation
                plan = CurrentPlan(tier, b_route=b_route, dynamic=True)
                self._state = dict(schema=SCHEMA, project=project, registry=self._registry, route='full',
                    tier=tier, b_route=b_route, outcomes={}, plan=plan_id(plan),
                    code=execution_code(), limits=self._limits(limits, plan), events=[],
                    receipts={}, jobs={}, results={}, science_bad={}, incidents={}, grants={},
                    locks={}, decisions={}, decision_history=[], science_facts={},
                    revisions={k: 0 for k in BRANCHES}, samples={})
                self._write_local_record(self._issuer_file, self._issued)
                self._write_anchor(self._state)
                self._commit(self._state, 'create')
            else:
                self._state = read_atomic(self.path)
                self._validate(project, self._state)
                self._verify_anchor(self._state)
                self._load_fact_fence()
                if self._state['events']:
                    self._last_time=self._state['events'][-1]['at']
        except BaseException:
            self.close()
            raise

    @staticmethod
    def _limits(limits, plan):
        ensure(type(limits) is dict and set(limits) == {'total', 'pools', 'fits', 'reserve_b_seconds'},
               'invalid_limits')
        total = vector(limits['total'])
        caps = limits['pools']
        ceilings = limits['fits']
        ensure(type(caps) is dict and set(caps) <= set(POOLS) and type(ceilings) is dict
               and set(ceilings) <= set(POOLS[:-1]), 'invalid_pool_limits')
        # Approval fixes the original tier ceilings even if a later downgrade
        # removes unclaimed rows. It can never mint another total envelope.
        maximum = {'A': (9, 33, 45)[plan.level], 'tree': (38, 46, 46)[plan.level],
                   'graph': (8, 24, 30)[plan.level]}
        fits = {k: ceilings.get(k, 0) for k in maximum}
        ensure(all(natural(n) and n <= maximum[k] for k, n in fits.items()), 'invalid_fit_ceiling')
        reserve = limits['reserve_b_seconds']
        ensure(natural(reserve) and 0 < reserve <= total['seconds'], 'invalid_B_reserve')
        return dict(total=total, pools={k: vector(caps.get(k, {})) for k in POOLS},
                    fits=fits, reserve_b_seconds=reserve)

    def close(self):
        if os.getpid() != self._pid:
            raise LedgerError('inherited_writer')
        with self._writer_mutex():
            ensure(not self._changing, 'state_change_in_progress')
            if self._fd is not None:
                os.close(self._fd)
                self._fd = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _writer_mutex(self):
        ensure(os.getpid() == self._pid, 'inherited_writer')
        return self._mutex

    def _ready(self):
        ensure(os.getpid() == self._pid, 'inherited_writer')
        ensure(self._fd is not None, 'closed_ledger')
        ensure(not self._changing, 'state_change_in_progress')
        if self._unknown is not None:
            raise Indeterminate(self._unknown)

    def _time(self):
        v = self._now()
        ensure(natural(v) and v >= self._last_time, 'invalid_clock')
        self._last_time = v
        return v

    @staticmethod
    def _plan(state):
        return CurrentPlan(state['tier'], outcomes=state['outcomes'], b_route=state['b_route'], dynamic=True)

    def _validate(self, project, state):
        keys = {'schema','project','registry','route','tier','b_route','outcomes','plan','code','limits',
                'events','receipts','jobs','results','science_bad','incidents','grants',
                'locks','decisions','decision_history','science_facts','revisions','samples'}
        ensure(type(state) is dict and set(state) == keys and state['schema'] == SCHEMA
               and state['project'] == project and state['registry']==self._registry
               and state['route'] == 'full'
               and self._plan(state) and plan_id(self._plan(state)) == state['plan']
               and execution_code() == state['code'], 'incompatible_project_state')
        prev = None
        events = state['events']
        ensure(type(events) is list and type(state['receipts']) is dict
               and len(events) == len(state['receipts']), 'journal receipt count')
        for i, record in enumerate(events):
            ensure(record['index'] == i and record['previous'] == prev
                   and record['hash'] == digest({k: v for k,v in record.items() if k != 'hash'})
                   and state['receipts'].get(record['op']) == record, 'journal identity')
            prev = record['hash']

    @staticmethod
    def _head(state):
        events=state['events']
        return dict(project=state['project'],registry=state['registry'],size=len(events),
                    head=events[-1]['hash'] if events else None, genesis=digest(state['limits']),
                    state_hash=digest(state))

    def _write_local_record(self, path, body):
        tmp=None
        try:
            with tempfile.NamedTemporaryFile(dir=self.path.parent,delete=False,mode='wb') as f:
                tmp=f.name
                f.write(encoded({'state':body,'sha256':digest(body)}))
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp,path)
            durable_dir(self.path.parent)
        finally:
            if tmp is not None:
                Path(tmp).unlink(missing_ok=True)

    def _write_anchor(self, state):
        self._write_local_record(self._anchor, self._head(state))

    def _flush_issuer(self):
        """Trusted single-writer outbox. Do not acknowledge a volatile send."""
        if self._issuer_dirty:
            self._write_local_record(self._issuer_file, self._issued)
            self._issuer_dirty = False

    def _retain(self, domain, name, intent, **metadata):
        # This receipt is owned by the simulated sender. It precedes *both*
        # receiver writes, including the first attempt at .science-pending.
        stream = self._issued[domain]
        if name in stream:
            ensure(stream[name]['intent'] == intent, 'operation_conflict')
            return stream[name]
        item = dict(serial=len(stream), intent=intent, **metadata)
        stream[name] = item
        self._issuer_dirty = True
        try:
            self._flush_issuer()
        except OSError:
            # Preserve the first error even if a transient failure clears.
            self._flush_issuer()
            raise
        return item

    def _load_fact_fence(self):
        state = self._state
        self._issued = read_atomic(self._issuer_file)
        ensure(self._issued['registry'] == self._registry
               and self._issued['project'] == state['project'], 'wrong_issuer')
        for domain in ('meters', 'science'):
            stream = self._issued[domain]
            ensure(sorted(x['serial'] for x in stream.values()) == list(range(len(stream))),
                   'issuer_sequence_gap')
        sent = self._issued['science']
        for event in state['events']:
            intent = event['intent']
            if event['kind'] == 'measure':
                ensure(self._issued['meters'].get(event['op'], {}).get('intent') == intent,
                       'missing_meter_observation')
            if event['kind'] == 'lease_observed' and intent['science_facts']:
                ensure(sent.get(intent['proof'], {}).get('intent') == intent, 'missing_science_observation')
        # An earlier local fence (or none, after a first-write failure) is
        # never evidence that no contrary statement has since been sent.
        latest = {}
        for row in sorted(sent.values(), key=lambda x:x['serial']):
            latest.update(row['intent']['science_facts'])
        try:
            record = read_atomic(self._fact_fence)
        except FileNotFoundError:
            record = None
        if record is not None:
            ensure(record['registry'] == self._registry and record['project'] == state['project']
                   and record['serial'] <= len(sent) and type(record['pending']) is dict,
                   'invalid_scientific_fence')
        self._unwritten_facts = {cfg: fact for cfg, fact in latest.items()
                                 if state['science_facts'].get(cfg) != fact}

    def _flush_facts(self, branch):
        self._flush_issuer()
        if any(('B' if cfg in B_DECISIONS else 'A') == branch for cfg in self._unwritten_facts):
            self._write_local_record(self._fact_fence, dict(registry=self._registry,
                project=self._state['project'], serial=len(self._issued['science']),
                pending=self._unwritten_facts))

    def _verify_anchor(self, state):
        # Same private root and an independent monotonic witness protect
        # against accidental checkpoint rollback. An adversary that can
        # rewrite both trusted files is outside this coordinator model.
        try:
            anchor=read_atomic(self._anchor)
        except OSError as error:
            raise LedgerError('missing checkpoint witness') from error
        head=self._head(state)
        prior=state['events'][-1]['previous'] if state['events'] else None
        ensure(type(anchor) is dict and anchor.keys()==head.keys()
               and anchor['project']==head['project'] and anchor['registry']==head['registry']
               and anchor['genesis']==head['genesis']
               and natural(anchor['size']), 'bad checkpoint witness')
        if anchor==head:
            return
        ensure(head['size']==anchor['size']+1 and prior==anchor['head']
               and state['events'][-1]['previous_state']==anchor['state_hash'], 'rollback_or_conflict')
        self._write_anchor(state)

    def _commit(self, next_state, op, guard=None):
        data = encoded(dict(state=next_state, sha256=digest(next_state)))
        ensure(len(data) <= MAX_CHECKPOINT_BYTES, 'checkpoint_size_cap')
        tmp = None
        renamed = False
        try:
            self._fault('before_create', op)
            with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False, mode='wb') as f:
                tmp = f.name
                self._fault('before_write', op)
                f.write(data)
                self._fault('before_flush', op)
                f.flush()
                self._fault('before_file_fsync', op)
                os.fsync(f.fileno())
            self._fault('before_replace', op)
            if guard is not None:
                guard()
            # From the replacement syscall onwards treat any lost response as
            # indeterminate. SIGINT can arrive before Python sees its return.
            renamed = True
            self._committing = op
            os.replace(tmp, self.path)
            self._fault('after_replace', op)
            durable_dir(self.path.parent)
            self._fault('after_directory_fsync', op)
            self._fault('before_witness',op)
            self._write_anchor(next_state)
            self._fault('before_response', op)
        except BaseException as error:
            if renamed:
                self._unknown = op
                raise Indeterminate(op) from error
            if tmp is not None:
                Path(tmp).unlink(missing_ok=True)
            raise

    def _change(self, op, kind, intent, act, *, internal=False, regulated=True):
        with self._writer_mutex():
            self._ready()
            ensure((type(op) is str and op.startswith('@') and id_ok(op[1:]))
                   if internal else (id_ok(op) and op != 'create'), 'invalid_operation')
            ensure(kind == 'measure' or op not in self._issued['meters'], 'operation_conflict')
            request = digest([kind, intent])
            previous = self._state['receipts'].get(op)
            if previous is not None:
                ensure(request == previous['request'], 'operation_conflict')
                return deepcopy(previous['response'])
            original = self._state
            self._changing = True
            try:
                for _ in range(4):
                    state = deepcopy(original)
                    now = self._time()
                    result = act(state, now)
                    event = dict(index=len(state['events']), at=now, op=op, kind=kind, request=request,
                                 intent=intent, response=result, plan=state['plan'],
                                 previous=state['events'][-1]['hash'] if state['events'] else None,
                                 previous_state=digest(original))
                    event['hash'] = digest(event)
                    state['events'].append(event)
                    state['receipts'][op] = event

                    def guard():
                        last = self._time()
                        if last != now:
                            raise _EligibilityChanged('commit_clock_advanced')

                    try:
                        self._commit(state, op, guard if regulated else None)
                    except _EligibilityChanged:
                        # The prepared file never replaced the last snapshot.
                        # Rebuild eligibility and timestamp together so a meter
                        # taken while prepared work was pending cannot miss it.
                        continue
                    self._state = state
                    self._committing = None
                    break
                else:
                    raise LedgerError('unstable_commit_clock')
            except BaseException as error:
                # The durable checkpoint can lead memory even if the witness
                # was written. Only a verified reread may resolve this window.
                if self._unknown is not None or self._committing == op:
                    self._unknown = op
                    self._lease.clear()
                    self._active_sample = None
                    self._catalog.clear()
                    self._current_calibration.clear()
                    if not isinstance(error, Indeterminate):
                        raise Indeterminate(op) from error
                raise
            finally:
                self._changing = False
            return deepcopy(result)

    def reconcile(self, op):
        """Read the current durable receipt without writing a business event."""
        ensure(id_ok(op) or (type(op) is str and op.startswith('@') and id_ok(op[1:])),
               'invalid_operation')
        with self._writer_mutex():
            ensure(self._fd is not None, 'closed_ledger')
            ensure(not self._changing, 'state_change_in_progress')
            if self._unknown is not None:
                ensure(op == self._unknown, 'reconcile_original_op')
                durable_dir(self.path.parent)
            latest = read_atomic(self.path)
            self._validate(self._state['project'], latest)
            self._verify_anchor(latest)
            self._state = latest
            for cfg, reference in list(self._unwritten_facts.items()):
                if latest['science_facts'].get(cfg, {}).get('proof') == reference['proof']:
                    del self._unwritten_facts[cfg]
            self._unknown = None
            self._committing = None
            return {'result': 'reconciled', 'target': op, 'reopened': self._opened,
                    'target_receipt': deepcopy(latest['receipts'].get(op)),
                    'execution_authority': False}

    @property
    def plan(self):
        with self._writer_mutex():
            self._ready()
            return self._plan(self._state)

    def snapshot(self):
        with self._writer_mutex():
            self._ready()
            return deepcopy(self._state)

    @staticmethod
    def _result_matches(state, plan, key, item):
        if item['science'] != state['code']:
            return False
        after = plan.rows[key]
        if item['row'] == digest(after):
            return True
        origin = item.get('origin')
        if origin is None or key not in ('aCal', 'aCost', 'aReady'):
            return False
        # A smaller projection may consume a verified aggregate while its
        # stored identity still names the stricter scientific definition.
        before = origin['definition']
        def science(row):
            return {k: v for k, v in row.items() if k not in ('permits', 'needs')}
        return (plan.level < origin['level'] and item['row'] == digest(before)
                and plan.ancestors(key) <= set(origin['ancestors'])
                and set(after['permits']) <= set(before['permits'])
                and science(before) == science(after))

    @staticmethod
    def _fact_scope(state, cfg):
        return [state['tier'], state['b_route'] if cfg in B_DECISIONS else 'full']

    @staticmethod
    def _fact_markers(cfg):
        if cfg == 'mix':
            return 'eligiblePair', 'noPair'
        return TRIGGERS[cfg] + '.' + cfg, 'notTriggered.' + cfg

    def _scientific_fact(self, state, cfg, now):
        scope = self._fact_scope(state, cfg)
        pending = self._unwritten_facts.get(cfg)
        fact = state['science_facts'].get(cfg)
        if pending and pending['scope'] == scope and (not fact or pending['proof'] != fact['proof']):
            return 'unresolved'
        if fact and fact['scope'] == scope and now < fact['expires']:
            return fact['state']
        return 'unknown'

    def _active_decision(self, state, plan, cfg, valid):
        decision = state['decisions'].get(cfg)
        if not decision or plan.outcomes.get(cfg) != decision['outcome']:
            return False
        if decision['tier'] != state['tier'] or (
                cfg in B_DECISIONS and decision['route'] != plan.b_route):
            return False
        policy_key = 'featureChoice' if cfg == 'mix' else 'decision.' + cfg
        if decision['rule'] != digest(plan.access_policy(policy_key)):
            return False
        if cfg == 'mix' and not b4.checked(state, 'mix', decision.get('selection'), decision['outcome']):
            return False
        expected = 'not_triggered' if decision['outcome'] == 'skip' else 'triggered'
        if self._scientific_fact(state, cfg, self._last_time) != expected:
            return False
        return all(parent in valid and digest(state['results'][parent]) == proof
                   for parent, proof in decision['parents'].items())

    def _valid(self, state, plan):
        valid = set()
        for key in plan.order:
            item=state['results'].get(key)
            if (item and key not in state['science_bad'] and key not in state['incidents']
                    and Ledger._result_matches(state, plan, key, item)
                    and valid.issuperset(plan.rows[key]['needs'])
                    and (key != 'featureChoice' or self._active_decision(state, plan, 'mix', valid))
                    and (plan.rows[key].get('cfg') != 'mix'
                         or self._active_decision(state, plan, 'mix', valid))
                    and (not key.startswith('decision.') or
                         self._active_decision(state, plan, key.split('.')[1], valid))
                    and (key not in ('featureChoice', 'bTune') or
                         b4.checked(state, key, item.get('selection')))
                    and (not item.get('alias_of') or item['alias_of'] in valid)):
                valid.add(key)
        return valid

    def valid(self):
        with self._writer_mutex():
            self._ready()
            self._time()
            return self._valid(self._state, self._plan(self._state))

    def authorize(self, branch, permissions, expires, proof, manifest=None, *, science_expires=None):
        """Accept a trusted simulated issuer's proof for this process only."""
        with self._writer_mutex():
            self._ready()
            now = self._time()
            fact_until = expires if science_expires is None else science_expires
            ensure(branch in BRANCHES and is_hash(proof) and natural(expires)
                   and expires > now and natural(fact_until) and fact_until > now
                   and type(permissions) in (set, frozenset, list, tuple)
                   and all(id_ok(x) for x in permissions), 'invalid_lease')
            lock = self._state['locks'].get(branch)
            need = lock['manifest_sha256'] if lock else None
            ensure(manifest == need, 'frozen_manifest_required')
            # An accepted replacement invalidates the preceding grant before
            # the first write, including an exception before rename.
            ensure(not any(event['kind'] == 'lease_observed' and
                           event['intent']['proof'] == proof for event in self._state['events']),
                   'old_proof')
            plan = self._plan(self._state)
            facts = {}
            for cfg in sorted(plan.reviewed):
                if branch != ('B' if cfg in B_DECISIONS else 'A'):
                    continue
                yes, no = (marker in permissions for marker in self._fact_markers(cfg))
                if yes or no:
                    facts[cfg] = dict(scope=self._fact_scope(self._state,cfg), proof=proof,
                        state='conflicting' if yes and no else 'triggered' if yes else 'not_triggered',
                        expires=fact_until)
            intent=dict(branch=branch,permissions=sorted(set(permissions)),expires=expires,proof=proof,
                        revision=self._state['revisions'][branch],manifest=manifest,science_facts=facts)
            sent = self._issued['science'].get(proof)
            # A retransmission may complete an interrupted receive, never
            # overwrite newer evidence or renew a superseded permission.
            if sent is not None:
                ensure(sent['intent'] == intent and all(self._unwritten_facts.get(cfg) == v
                       for cfg, v in facts.items()), 'old_proof')
            # A resent, previously unacknowledged scientific statement may
            # resolve a gap but is never a second source of execution rights.
            self._lease_gen += 1
            if sent is None:
                self._lease.pop(branch, None)
            if facts:
                self._unwritten_facts.update(facts)
                self._retain('science', proof, intent)
            self._flush_facts(branch)
            def observe(state, current):
                if current >= expires or (facts and current >= fact_until):
                    return {'result':'invalid_lease'}
                state['science_facts'].update(facts)
                return {'result':'current_session_only' if sent is None else 'science_only'}
            result = self._change('@lease.'+digest([self._session,self._lease_gen])[:40],
                                  'lease_observed',intent,observe,internal=True)
            ensure(result['result'] in ('current_session_only','science_only'), result['result'])
            for cfg in facts:
                self._unwritten_facts.pop(cfg, None)
            if sent is not None:
                return None
            self._lease[branch] = Lease(frozenset(permissions), expires, proof,
                    self._state['revisions'][branch], self._lease_gen, manifest)
            return self._lease_gen

    def revoke(self, branch):
        with self._writer_mutex():
            self._ready()
            ensure(branch in BRANCHES, 'invalid_branch')
            if branch == 'shared':
                self._lease.clear()
                self._active_sample = None
            else:
                self._lease.pop(branch, None)
            self._lease_gen+=1
            self._change('@lease.'+digest([self._session,self._lease_gen])[:40],
                         'lease_revoked',dict(branch=branch),lambda _,__: {'result':'revoked'},
                         internal=True, regulated=False)

    def _lease_for(self, state, branch, now):
        lease = self._lease.get(branch)
        if (lease and lease.expires > now and lease.revision == state['revisions'][branch]
                and lease.manifest == state['locks'].get(branch, {}).get('manifest_sha256')):
            return lease
        return None

    def _qualify(self, state, plan, key, role, now):
        if key not in plan.rows:
            return 'outside_current_plan'
        policy = plan.access_policy(key)
        if role != policy['actor']:
            return 'role'
        lease = self._lease_for(state, policy['branch'], now)
        science_cfg = ('mix' if key == 'featureChoice' else key.split('.')[1]
                       if key.startswith('decision.') else plan.rows[key].get('cfg'))
        required = set(policy['permissions'])
        if science_cfg in (TRIGGERS.keys() | {'mix'}):
            required.difference_update(self._fact_markers(science_cfg))
            if not key.startswith('decision.'):
                required.discard('documentedExit.' + science_cfg)
        if lease is None or not lease.permissions.issuperset(required):
            return 'permission'
        valid = self._valid(state, plan)
        if key in state['science_bad'] or not valid.issuperset(plan.rows[key]['needs']):
            return 'prerequisite'
        if (key == 'featureChoice' or plan.rows[key].get('cfg') == 'mix'):
            if not self._active_decision(state, plan, 'mix', valid):
                return 'decision_required'
        return 'allowed'

    def lookup(self, key, run_id, *, role='batch'):
        """Check same-result reuse, with no start, debit or new validation."""
        with self._writer_mutex():
            self._ready()
            state=self._state
            plan=self._plan(state)
            why=self._qualify(state,plan,key,role,self._time())
            if why!='allowed':
                return {'result':why}
            result=state['results'].get(key,{})
            if key not in self._valid(state,plan) or result.get('id')!=run_id:
                return {'result':'no_valid_match'}
            return {'result':'same_run','run':run_id,'artifacts':deepcopy(result['artifacts'])}

    def hot_reader(self, *, role, manifest):
        """Return a query-only adapter bound to the coordinator's actor and manifest."""
        def lookup(key, run_id):
            return self.hot_lookup(key, run_id, role=role, manifest=manifest)
        return lookup

    def hot_lookup(self, key, run_id, *, role, manifest):
        """Read frozen H/SE registration in the same scope used by G3."""
        with self._writer_mutex():
            self._ready()
            state = self._state
            lock = state['locks'].get('A', {})
            if role != 'planner':
                return {'result': 'role'}
            lease = self._lease_for(state, 'A', self._time())
            if (not lease or not {'R4', 'G3', 'hotOnly', 'fullScope', 'hardControls',
                                  'generatorQualified'} <= lease.permissions):
                return {'result': 'permission'}
            if not manifest or manifest != lock.get('manifest_sha256'):
                return {'result': 'frozen_manifest_required'}
            valid = self._valid(state, self._plan(state))
            item = state['results'].get(key, {}) if type(key) is str else {}
            if (type(key) is not str or key not in ('H.42', 'SE.42')
                    or not {key, 'gReplay', 'aScore', 'aLock'} <= valid or item.get('id') != run_id):
                return {'result': 'no_valid_match'}
            return {'result': 'same_run', 'run': run_id}

    def alias_confirm(self, op, key, source, fingerprint, comparison):
        """Reuse a confirmed fit when a trusted adjudicator proves exact X=gap."""
        ensure(is_hash(fingerprint) and is_hash(comparison),'alias_evidence')
        def act(s,now):
            plan=self._plan(s)
            if (not re.fullmatch(r'gapcheck\.confirm\.(in|out)\.42',key)
                    or source!=key.replace('gapcheck.','Xcheck.',1)
                    or source not in plan.rows):
                return {'result':'outside_alias'}
            why=self._precheck(s,plan,key,'batch',now,require_resources=False)
            if why!='allowed':
                return {'result':why}
            a=self._lease_for(s,'B',now)
            if 'sameXAsGap' not in a.permissions:
                return {'result':'alias_permission'}
            x = b4.features(s, source, plan.rows[source])
            if x['groups'] != ['F0', 'F1'] or x['tuning'] != 'default':
                return {'result':'alias_source_identity'}
            original=s['results'].get(source)
            if (source not in self._valid(s,plan) or not original
                    or original['artifacts'].get('metadata')!=fingerprint):
                return {'result':'alias_source_identity'}
            s['results'][key]=dict(id=original['id'],artifacts=deepcopy(original['artifacts']),
                row=digest(plan.rows[key]),science=s['code'],alias_of=source,equivalence=comparison)
            return {'result':'same_run','source':source,'run':original['id'],'executor_calls':0}
        return self._change(op,'alias_confirm',dict(key=key,source=source,fingerprint=fingerprint,
                                                    comparison=comparison),act)

    def _existing(self, state, key, kind=None):
        return [job for job in state['jobs'].values()
                if job['key'] == key and (kind is None or kind == job['kind'])
                and job['state'] != 'cancelled']

    def _precheck(self, state, plan, key, role, now, *, require_resources=True):
        why = self._qualify(state, plan, key, role, now)
        if why != 'allowed':
            return why
        if key in ('aLock', 'bLock') or key.startswith('decision.'):
            return 'use_science_transition'
        if key in state['results'] or self._existing(state, key, 'initial'):
            return 'already_claimed'
        branch = plan.access_policy(key)['branch']
        phase = plan.rows[key]['phase']
        if branch in state['locks'] and phase not in ('R4', 'R5'):
            return 'scientific_lock'
        if require_resources:
            offer, why = self._offer(state, plan, key, now)
            if why != 'allowed':
                return why
            pool = plan.access_policy(key)['resource_pool'] or 'shared'
            if plan.rows[key].get('pool') and self._fit_count(state, pool) >= state['limits']['fits'][pool]:
                return 'fit_limit'
            return (self._capacity(state, pool, branch, offer['cost'], now)
                    if any(offer['cost'].values()) else 'allowed')
        return 'allowed'

    def precheck(self, key, *, role='batch'):
        with self._writer_mutex():
            self._ready()
            return self._precheck(self._state, self._plan(self._state), key, role, self._time())

    @staticmethod
    def _totals(state, pool=None):
        jobs = [j for j in state['jobs'].values() if pool is None or j['pool'] == pool]
        spent = {k: sum(j.get('settled_cost', j['cost'])[k] for j in jobs if j['state'] in SPENT) for k in CUMULATIVE}
        active = {k: sum(j['cost'][k] for j in jobs if j['state'] in LIVE) for k in DIMENSIONS}
        return spent, active

    def _classify_meter(self, op, intent):
        """A proof binds its first content even if it was late or unacknowledged."""
        first = {}
        for item in sorted(self._issued['meters'].values(), key=lambda x:x['serial']):
            reading = item['intent']
            first.setdefault(reading['sample'], item)
        at, sequence = intent['at'], intent['sequence']
        proof = intent['sample']
        # A proven late reading cannot revoke or revive a newer admission.
        if any(row['intent']['at'] > at for row in first.values()):
            return 'old_measurement'
        peers = [row['intent'] for row in first.values() if row['intent']['at'] == at]
        ordered = sequence is not None and all(row['sequence'] is not None for row in peers)
        if ordered and any(row['sequence'] > sequence for row in peers):
            return 'old_measurement'
        def equivalent(row):
            return all(row[k] == value for k, value in intent.items() if k != 'sample')
        if proof in first:
            if first[proof]['intent'] != intent:
                return 'measurement_conflict'
            if first[proof] != self._issued['meters'].get(op):
                return 'old_measurement'
            # The original operation failed before durable receipt. Check
            # *other* observations before accepting a retransmission.
            sent = first[proof]
            peers = [row for row in peers if not (equivalent(row)
                     and first[row['sample']]['serial'] >= sent['serial'])]
            # A conflicting use of an unacknowledged token cannot be
            # resolved by simply retrying the interrupted operation.
            for row in self._issued['meters'].values():
                other = row['intent']
                if (other['sample'] == proof and other != intent and other['at'] >= at
                        and not (other['at'] == at and ordered and other['sequence'] is not None
                                 and other['sequence'] < sequence)):
                    return 'measurement_conflict'
        if not peers:
            return 'measured'
        if any(equivalent(row) for row in peers):
            return 'old_measurement'
        if ordered and all(row['sequence'] < sequence for row in peers):
            return 'measured'
        return 'measurement_conflict'

    @staticmethod
    def _meter_cut(state, at, direct):
        """The cut identifies work already done/open, not work on the new plan."""
        # An immediate observation holds the writer lock. A supplied past
        # timestamp does not order simultaneous changes in the job journal.
        events = state['events']
        cut = len(events) if direct else sum(e['at'] < at for e in events)
        paid, outstanding, ambiguous = [], [], []
        for uid, job in state['jobs'].items():
            if not any(job['cost'].values()):
                continue
            reserve = state['receipts'][job['charge']]['index']
            finish = state['receipts'][job['settlement']]['index'] if 'settlement' in job else None
            if not direct and (job['reserved_at'] == at or job.get('finished_at') == at):
                ambiguous.append(uid)
            if reserve < cut:
                if finish is None or finish >= cut:
                    outstanding.append(uid)
                elif job['state'] in SPENT:
                    paid.append(uid)
        return dict(before=cut, direct=direct, spent=sorted(paid), open=sorted(outstanding),
                    unresolved=sorted(ambiguous))

    @staticmethod
    def _observed_balance(state, intent, cut):
        paid = [state['jobs'][uid] for uid in cut['spent']]
        spent = {k:sum(j.get('settled_cost', j['cost'])[k] for j in paid) for k in CUMULATIVE}
        b_spent = sum(j.get('settled_cost', j['cost'])['seconds'] for j in paid if j['branch'] == 'B')
        external_spent = external_open = external_b = other = 0
        plan = {}
        if intent['authority']:
            authority = intent['authority']
            truth = authority['facts']
            open_at_meter = sum(state['jobs'][uid]['cost']['seconds'] for uid in cut['open'])
            # Site totals include locally identifiable old commitments.
            external_spent = max(0, truth['spent_project_s'] - spent['seconds'])
            external_open = max(0, truth['unclosed_project_s'] - open_at_meter)
            open_b = sum(state['jobs'][uid]['cost']['seconds'] for uid in cut['open']
                         if state['jobs'][uid]['branch'] == 'B')
            external_b = max(0, truth['consumed_B_s'] - b_spent - open_b)
            other = truth['other_outstanding_s']
            plan = dict(A=authority['A_plan_seconds'], B=authority['B_plan_seconds'])
        return dict(baseline=spent, baseline_B_seconds=b_spent, cut=cut, plan=plan,
                    external_spent=external_spent, external_open=external_open, external_B=external_b,
                    external_seconds=external_spent + external_open + other)

    def measure(self, op, sample_sha, available, expires, *, measured_at=None, device=None, facts=None,
                sequence=None):
        # The proof reports gross headroom before subtracting this ledger's
        # open reservations. Measured durable output is reflected in its base.
        with self._writer_mutex():
            self._ready()
            ensure(id_ok(op) and op != 'create', 'invalid_operation')
            now = self._time()
            receipt = self._state['receipts'].get(op)
            sent = self._issued['meters'].get(op)
            prior = sent['intent'] if sent else None
            at = (prior['at'] if prior else now) if measured_at is None else measured_at
            amount = vector(available)
            ensure(is_hash(sample_sha) and (device is None or is_hash(device))
                   and natural(at) and natural(expires) and at <= now
                   and (sequence is None or natural(sequence))
                   and expires > at and (prior is not None or expires > now), 'invalid_resource_proof')
            try:
                previous_authority = (prior or {}).get('authority') or {}
                tier = previous_authority.get('tier', self._state['tier'])
                authority = (measurement(tier, facts, now=at, expires=expires, device=device)
                             if facts is not None else None)
            except CostError as error:
                raise LedgerError(str(error)) from error
            intent = dict(sample=sample_sha, amount=amount, at=at, expires=expires, device=device,
                          authority=authority, sequence=sequence)
            if receipt:
                ensure(receipt['kind'] == 'measure' and receipt['intent'] == intent, 'operation_conflict')
                return deepcopy(receipt['response'])
            if sent:
                ensure(sent['intent'] == intent, 'operation_conflict')
                ensure(tier == self._state['tier'] and not any(
                    event['kind'] == 'lease_revoked' and event['intent']['branch'] == 'shared'
                    for event in self._state['events'][sent['received_before']:]),
                    'resource_measurement_binding')
            status = self._classify_meter(op, intent)
            if status != 'old_measurement':
                self._active_sample = None
            cut = sent['cut'] if sent else self._meter_cut(self._state, at, measured_at is None)
            self._retain('meters', op, intent, cut=cut, received_before=len(self._state['events']))
            self._flush_issuer()
            def act(s, now):
                if status != 'measured':
                    # The events preserve all attempts; samples is a *first*
                    # observation index, not an alternative operation journal.
                    first = min((r for r in self._issued['meters'].values()
                                 if r['intent']['sample'] == sample_sha), key=lambda r:r['serial'])
                    s['samples'].setdefault(sample_sha, first['intent'] | {
                        'conflicting': status == 'measurement_conflict', 'disposition':status})
                    return {'result': status, 'sample':sample_sha}
                if expires <= now:
                    return {'result': 'invalid_resource_proof'}
                reading = self._observed_balance(s, intent, cut)
                s['samples'][sample_sha] = intent | reading | {'generation': len(s['events'])}
                return {'result': 'measured', 'sample': sample_sha, 'baseline': reading['baseline']}
            result = self._change(op, 'measure', intent, act)
            # Replayed receipt is audit only. It cannot refresh a session.
            if result['result'] == 'measured':
                self._active_sample = sample_sha
            return result

    def _sample(self, state, now):
        sample = state['samples'].get(self._active_sample)
        if sample and sample['expires'] > now and (sample['authority'] is None
                or sample['authority']['tier'] == state['tier']):
            return sample
        return None

    def _offer(self, state, plan, key, now, *, replay_batch=None, device=None):
        policy = plan.access_policy(key)
        sample = self._sample(state, now) or {}
        authority = sample.get('authority')
        if device is not None and authority is not None:
            authority = authority | {'selected_device': device}
        lease = self._lease_for(state, policy['branch'], now)
        try:
            features = b4.features(state, key, plan.rows[key])
            if features:
                policy = policy | {'features': features}
                if features['uses_road'] and 'road' not in lease.permissions:
                    return None, 'permission'
            value = quote(key, plan.rows[key], policy, authority, replay_batch=replay_batch)
            if features:
                value['basis']['features'] = deepcopy(features)
            why = execution_blocker(key, plan.rows[key], policy, authority, value['cost'],
                                    now=now, expires=lease.expires, start=True,
                                    graph=self._certified_graph(state, plan, key, policy, authority))
        except CostError as error:
            return None, str(error)
        except (KeyError, ValueError):
            return None, 'feature_evidence'
        return value, why or 'allowed'

    def _certified_graph(self, state, plan, key, policy, authority):
        if (authority and needs_road(key, plan.rows[key], policy)
                and 'bGraph' in self._valid(state, plan)):
            return state['results']['bGraph']
        return None

    def cost_quote(self, key, *, role='batch'):
        """Return the bound quote for an otherwise authorized synthetic row."""
        with self._writer_mutex():
            self._ready()
            state = self._state
            plan = self._plan(state)
            now = self._time()
            why = self._qualify(state, plan, key, role, now)
            if why != 'allowed':
                return {'result': why}
            value, why = self._offer(state, plan, key, now)
            if why == 'allowed' and any(value['cost'].values()):
                policy = plan.access_policy(key)
                why = self._capacity(state, policy['resource_pool'] or 'shared', policy['branch'],
                                     value['cost'], now)
            return {'result': why, 'quote': value} if why == 'allowed' else {'result': why}

    @staticmethod
    def _fit_count(state, pool):
        return sum(j['pool'] == pool and j['fit'] and j['state'] != 'cancelled'
                   for j in state['jobs'].values())

    @staticmethod
    def _remaining_plan(state, sample, finishing=None):
        """Reconstruct unpaid work from the claims of this generation only."""
        left = sample['plan'].copy()
        for job in state['jobs'].values():
            allocation = job['quote'].get('allocation')
            if not allocation or allocation['generation'] != sample['generation']:
                continue
            if job is finishing or job['state'] == 'succeeded':
                seconds = job.get('settled_cost', job['cost'])['seconds']
            elif job['state'] in LIVE:
                seconds = job['cost']['seconds']
            else:
                # A failed, isolated or cancelled job cannot certify any
                # completed plan item. Its actual cost remains chargeable.
                continue
            if allocation['planned']:
                left[job['branch']] -= min(seconds, allocation['planned'])
        return left

    @staticmethod
    def _claimable(sample, remaining, branch, pool, kind, seconds):
        if (kind != 'initial' or branch not in remaining or
                (branch == 'B' and sample['authority']['B_estimate_unknown'].get(pool))):
            return 0
        return min(seconds, remaining[branch])

    def _capacity(self, state, pool, branch, cost, now, *, finishing=None, kind='initial'):
        limits = state['limits']
        sample = self._sample(state, now)
        if any(cost.values()) and sample is None:
            return 'resources'
        if not any(cost.values()) and sample is None:
            return 'allowed'
        spent, active = self._totals(state)
        pool_spent, pool_active = self._totals(state, pool)
        basic_seconds = sum(sum(self._totals(state, p)[i].get('seconds', 0) for i in (0, 1))
                            for p in ('tree', 'graph'))
        for key in DIMENSIONS:
            reserve = (max(0, limits['reserve_b_seconds'] - basic_seconds)
                       if branch != 'B' and key == 'seconds' else 0)
            ceiling = min(limits['total'][key], TIER_LIMITS[state['tier']].get(key, LIMIT))
            if spent.get(key, 0) + active[key] + cost[key] + reserve > ceiling:
                return 'total_' + key
            if pool_spent.get(key, 0) + pool_active[key] + cost[key] > limits['pools'][pool][key]:
                return 'pool_' + key
            if sample:
                since = spent.get(key, 0) - sample['baseline'].get(key, 0)
                if since + active[key] + cost[key] > sample['amount'][key]:
                    return 'current_' + key
        authority = (sample or {}).get('authority')
        if authority:
            added_disk = active['disk_bytes'] + active['temp_bytes'] + cost['disk_bytes'] + cost['temp_bytes']
            lifetime_disk = spent['disk_bytes'] + added_disk
            if lifetime_disk > limits['total']['disk_bytes']:
                return 'total_combined_disk'
            if sample['cut']['unresolved']:
                return 'meter_order_unresolved'
            remaining = self._remaining_plan(state, sample, finishing)
            if branch in remaining:
                remaining[branch] -= self._claimable(sample, remaining, branch, pool, kind, cost['seconds'])
            if finishing is not None:
                # A successful settlement is checked against the same plan
                # as the prospective successor. Only proven seconds retire it.
                held = finishing['cost']['seconds']
                actual = finishing.get('settled_cost', finishing['cost'])['seconds']
                active = active | {'seconds': active['seconds'] - held}
                spent = spent | {'seconds': spent['seconds'] + actual}
                if branch == 'B':
                    basic_seconds += actual - held
            if branch == 'B':
                basic_seconds += cost['seconds']
            protection = max(0, limits['reserve_b_seconds'] - basic_seconds,
                             authority['facts']['dedicated_B_s'] - basic_seconds - sample['external_B'])
            if any(authority['B_estimate_unknown'].values()) and not protection:
                return 'unmeasured_B_reserve'
            denial = capacity_blocker(authority, now=now, spent=spent, active=active, cost=cost,
                remaining_a=remaining['A'], remaining_b=max(remaining['B'], protection),
                external_wall=sample['external_seconds'] - sample['external_spent'],
                external_spent=sample['external_spent'],
                lifetime_disk=lifetime_disk, current_disk=lifetime_disk - sample['baseline']['disk_bytes'])
            if denial:
                return denial
        return 'allowed'

    def _new_job(self, s, plan, key, op, role, offer, kind, now, input_digests=None):
        row = plan.rows[key]
        cost = offer['cost']
        pool = plan.access_policy(key).get('resource_pool') or row.get('pool','shared')
        if kind == 'initial' and 'pool' in row:
            if self._fit_count(s, pool) >= s['limits']['fits'][pool]:
                return {'result': 'fit_limit'}
        branch = plan.access_policy(key)['branch']
        why = self._capacity(s, pool, branch, cost, now, kind=kind) if any(cost.values()) else 'allowed'
        if why != 'allowed':
            return {'result': why}
        lease = self._lease_for(s, branch, now)
        run_id = digest([s['project'], s['code'], key, digest(row), kind, op])
        offer = deepcopy(offer)
        if cost['seconds']:
            sample = self._sample(s, now)
            remaining = self._remaining_plan(s, sample)
            planned = self._claimable(sample, remaining, branch, pool, kind, cost['seconds'])
            offer['allocation'] = dict(generation=sample['generation'], branch=branch, item=key,
                                       job=run_id, planned=planned, additional=cost['seconds'] - planned)
        if key == 'aScore':
            prior = sorted(k for k in plan.ancestors('aLock') if plan.rows[k].get('pool') == 'A')
            unique = {}
            for arm in prior:
                unique.setdefault(s['results'][arm]['id'], arm)
            offer['basis']['arms'] = list(unique.values())
        offer.update(tier=s['tier'], version=s['code'], row=digest(row),
                     parents={k: digest(s['results'][k]) for k in row['needs']},
                     meter=self._active_sample if any(cost.values()) else None,
                     lease=digest([self._session, lease.epoch, lease.proof]))
        s['jobs'][run_id] = dict(key=key,pool=pool,branch=branch,role=role,
            row=digest(row),kind=kind,fit=kind=='initial' and 'pool' in row, cost=cost,
            quote=deepcopy(offer), state='reserved', permission=digest([self._session,lease.epoch,lease.proof]),
            sample=self._active_sample if any(cost.values()) or key=='bGraph' else None,
            reserved_at=now, charge=op, starts=0)
        if kind == 'replay':
            s['jobs'][run_id]['incident'] = s['incidents'][key]['id']
            s['jobs'][run_id]['grant'] = deepcopy(s['grants'][key])
            s['jobs'][run_id]['input_digests'] = input_digests
            del s['grants'][key]
        return {'result': 'reserved', 'job': run_id}

    def reserve(self, op, key, cost=None, *, role='batch', device=None):
        amount = vector(cost) if cost is not None else None
        ensure(device is None or is_hash(device), 'invalid_device_identity')
        intent = dict(key=key, cost=amount, role=role, device=device)
        def act(s, now):
            plan = self._plan(s)
            why = self._precheck(s, plan, key, role, now, require_resources=False)
            if why != 'allowed':
                return {'result': why}
            offer, why = self._offer(s, plan, key, now, device=device)
            if why != 'allowed':
                return {'result': why}
            if amount is not None and amount != offer['cost']:
                return {'result': 'quote_mismatch'}
            return self._new_job(s, plan, key, op, role, offer, 'initial', now)
        return self._change(op, 'reserve', intent, act)

    def _job_permission(self, s, run, now, *, starting=False):
        plan = self._plan(s)
        key = run['key']
        why = self._qualify(s, plan, key, run['role'], now)
        if why != 'allowed':
            return why
        if run['row'] != digest(plan.rows[key]):
            return 'job_definition_changed'
        if any(digest(s['results'][key]) != identity for key, identity in run['quote']['parents'].items()):
            return 'prerequisite_version'
        lease = self._lease_for(s, run['branch'], now)
        if run['permission'] != digest([self._session,lease.epoch,lease.proof]):
            return 'lease_changed'
        if run['sample'] and (run['sample'] != self._active_sample or self._sample(s, now) is None):
            return 'resources_changed'
        if run['sample']:
            policy = plan.access_policy(key)
            try:
                features = b4.features(s, key, plan.rows[key])
            except (KeyError, ValueError):
                return 'feature_evidence'
            if features != run['quote']['basis'].get('features'):
                return 'feature_evidence'
            if features:
                policy = policy | {'features': features}
                if features['uses_road'] and 'road' not in lease.permissions:
                    return 'permission'
            authority = self._sample(s, now)['authority'] | {'selected_device': run['quote']['device']}
            why = execution_blocker(key, plan.rows[key], policy, authority, run['cost'],
                                    now=now, expires=lease.expires,
                                    start=starting or run['state']=='reserved',
                                    graph=self._certified_graph(s, plan, key, policy, authority))
            if why:
                return why
            if any(run['cost'].values()) and (starting or run['state'] == 'reserved'):
                device = run['quote']['device']
                parallel = (authority['facts']['parallel_proof']
                            and authority['facts']['both_jobs_independent']
                            and run['quote']['device_kind'] == 'gpu')
                if any(other is not run and other['state'] == 'running' and any(other['cost'].values())
                       and (other['quote']['device'] == device or not parallel
                            or other['quote']['device_kind'] != 'gpu'
                            or other['sample'] != self._active_sample)
                       for other in s['jobs'].values()):
                    return 'device_busy'
            why = self._capacity(s, run['pool'], run['branch'], vector({}), now,
                                 finishing=run if not starting and run['state']=='running' else None)
            if why != 'allowed':
                return why
        if run['kind'] == 'replay':
            if (run['branch'] in s['locks'] or 'replayApproved' not in lease.permissions
                    or s['incidents'].get(key,{}).get('id') != run['incident']
                    or run['grant']['expires'] <= now
                    or self._calibration(s, run['grant']['calibration'], key, now) != run['grant']['physical_batch']):
                return 'replay_authority'
            if (starting or run['state'] == 'reserved') and now + run['cost']['seconds'] >= min(
                    run['grant']['expires'], self._catalog[run['grant']['calibration']]['expires']):
                return 'replay_window'
        elif run['branch'] in s['locks'] and plan.rows[key]['phase'] not in ('R4','R5'):
            return 'scientific_lock'
        return 'allowed'

    def start(self, op, job, *, role='batch', inputs=None, physical_batch=None):
        return self._start(op, job, role=role, inputs=inputs, physical_batch=physical_batch)

    def _start(self, op, job, *, role, inputs=None, physical_batch=None, hot_manifest=None):
        proof=artifacts_hash(inputs) if inputs is not None else None
        def act(s, now):
            run = s['jobs'].get(job)
            if not run or run['role'] != role:
                return {'result': 'role_or_job'}
            if run['key'] == 'gLive' and (not hot_manifest or
                    hot_manifest != s['locks'].get('A', {}).get('manifest_sha256')):
                return {'result': 'use_g3_dispatch'}
            if run['state'] != 'reserved':
                return {'result':'not_reserved'}
            why = self._job_permission(s, run, now)
            if why != 'allowed':
                if why != 'device_busy':
                    run.update(state='cancelled', reason=why, settlement=op, finished_at=now)
                return {'result': why, 'job':job, 'executor_calls':0}
            dispatch={}
            if run['kind']=='replay':
                if (proof!=run['input_digests'] or type(physical_batch) is not int
                        or physical_batch!=run['grant']['physical_batch']):
                    run.update(state='cancelled',reason='dispatch_input_identity',
                               settlement=op,finished_at=now)
                    return {'result':'dispatch_input_identity','job':job,'executor_calls':0}
                dispatch=dict(input_digests=proof,physical_batch=physical_batch,
                              origins=204,batches=run['cost']['batches'])
            elif inputs is not None or physical_batch is not None:
                return {'result':'unexpected_replay_arguments'}
            if run['quote']['basis'].get('features'):
                dispatch['features'] = deepcopy(run['quote']['basis']['features'])
            run.update(state='running', starts=1, started_at=now, dispatch=op)
            return {'result':'dispatch_once', 'job':job, 'executor_calls':0,
                    'synthetic_device':run['quote']['device'], 'quote_sha256':digest(run['quote'])} | dispatch
        # Receipt conveys that this operation durably authorised one dispatch,
        # not a command to dispatch again. The caller must query and settle a
        # missing reply by job ID; it cannot replay an external side effect.
        with self._writer_mutex():
            self._ready()
            previous = self._state['receipts'].get(op)
            result = self._change(op, 'start',dict(job=job,role=role,inputs=proof,
                                  physical_batch=physical_batch,hot_manifest=hot_manifest),act)
            if previous is not None and result['result'] == 'dispatch_once':
                run = self._state['jobs'][job]
                return result | {'result':'already_dispatched','durable_job_state':run['state']}
            if result['result']=='dispatch_once':
                # Persistence is a possible time boundary. Recheck before any
                # caller sees the instruction to run a synthetic worker.
                why=self._job_permission(self._state,self._state['jobs'][job],
                                         self._time(), starting=True)
                if why!='allowed':
                    control = '@cancel.' + digest([op, job, role])[:40]
                    def cancel(s,now):
                        run=s['jobs'][job]
                        ensure(run['state'] == 'running' and run['dispatch'] == op
                               and run['role'] == role, 'dispatch_identity')
                        run.update(state='cancelled',starts=0,reason=why,settlement=control,finished_at=now)
                        return {'result':why,'job':job,'executor_calls':0}
                    return self._change(control,'cancel_before_dispatch',
                        dict(job=job, role=role, reason=why, start=op), cancel,
                        internal=True, regulated=False)
            return result

    def dispatch(self, op, job, executor, *, role='batch'):
        """Atomic in-process handoff to a synthetic callback, with no production adapter."""
        ensure(callable(executor),'synthetic_dispatch_arguments')
        with self._writer_mutex():
            receipt=self.start(op,job,role=role)
            if receipt['result']!='dispatch_once':
                return receipt,None
            return receipt,executor(deepcopy(receipt))

    def dispatch_g3(self, op, job, executor, *, role, manifest):
        """Give the synthetic planner only the frozen H/SE query capability."""
        ensure(callable(executor), 'synthetic_dispatch_arguments')
        with self._writer_mutex():
            self._ready()
            run = self._state['jobs'].get(job)
            if role != 'planner' or not run or run['key'] != 'gLive':
                return {'result': 'role_or_job'}, None
            self._time()
            valid = self._valid(self._state, self._plan(self._state))
            if not {'H.42', 'SE.42', 'gReplay', 'aScore', 'aLock'} <= valid:
                return {'result': 'prerequisite'}, None
            receipt = self._start(op, job, role=role, hot_manifest=manifest)
            if receipt['result'] != 'dispatch_once':
                return receipt, None
            reader = self.hot_reader(role=role, manifest=manifest)
            return receipt, executor(deepcopy(receipt), reader)

    def dispatch_replay(self, op, job, inputs, physical_batch, executor, *, role='batch'):
        """Run only the caller's synthetic executor with the verified immutable bytes."""
        ensure(type(inputs) is dict and callable(executor),'synthetic_dispatch_arguments')
        frozen=MappingProxyType(inputs.copy())
        with self._writer_mutex():
            receipt=self.start(op,job,role=role,inputs=dict(frozen),physical_batch=physical_batch)
            if receipt['result']!='dispatch_once':
                return receipt, None
            # A process lost here still has a running durable job and must not
            # retry. Adapter settlement is an explicit separate operation.
            return receipt,executor(deepcopy(receipt),frozen)

    def finish(self, op, job, artifacts, verifier, *, role='batch', usage=None, work=None,
               selection=None):
        selection = deepcopy(selection)
        proof = artifacts_hash(artifacts)
        artifacts = dict(artifacts)
        ensure(artifacts_hash(artifacts) == proof, 'changing_artifacts')
        # Keep invalid numeric forms out of the canonical event while retaining
        # an explicit record that malformed usage was presented.
        valid_usage = (type(usage) is dict and set(usage) == set(DIMENSIONS)
                       and all(natural(n) for n in usage.values()))
        usage = deepcopy(usage) if usage is None or valid_usage else 'invalid'
        work = normalize_work(work)
        intent = dict(job=job, role=role, outputs=proof, usage=usage, selection=selection,
                      output_bytes=sum(map(len, artifacts.values())), work=work)
        with self._writer_mutex():
            self._ready()
            previous = self._state['receipts'].get(op)
            run = deepcopy(self._state['jobs'].get(job))
        verdict = False
        if previous is None and run and run['state'] == 'running' and run['role'] == role:
            check = run | {'selection': deepcopy(selection), 'reported_work': deepcopy(work),
                           'reported_usage': deepcopy(usage)}
            verdict = callable(verifier) and verifier(check, deepcopy(proof)) is True
        def act(s, now):
            current = s['jobs'].get(job)
            if not current or current['role'] != role:
                return {'result':'role_or_job'}
            if current['state'] != 'running':
                return {'result':'not_running'}
            key = current['key']
            cost, usage_error = settlement_cost(current['cost'], artifacts, usage, job_id=job,
                                               job=current, work=work)
            # An adverse verifier verdict cannot free any part of the quote.
            if not verdict:
                cost = {k: max(cost[k], current['cost'][k]) for k in DIMENSIONS}
            current['settled_cost'] = cost
            current['work_attested'] = verdict
            why = self._job_permission(s, current, now)
            expected = current['quote']['required_artifacts']
            if why == 'allowed' and (not verdict or (expected and set(proof) != set(expected))):
                why = 'independent_validation'
            if why == 'allowed' and key in ('featureChoice', 'bTune'):
                if not b4.checked(s, key, selection):
                    why = 'feature_evidence'
            if why == 'allowed' and usage_error:
                why = usage_error
            if why == 'allowed' and current['kind'] == 'replay' and proof != {
                    'validation':s['results'][key]['artifacts']['validation']}:
                why = 'output_digest'
            if why != 'allowed':
                current.update(state='quarantined', settlement=op, reason=why, outputs=proof, finished_at=now)
                return {'result':why,'job':job,'state':'quarantined'}
            current.update(state='succeeded', settlement=op, outputs=proof, finished_at=now)
            if current['kind']=='initial':
                plan = self._plan(s)
                s['results'][key] = dict(id=job, artifacts=proof, row=current['row'],
                    science=s['code'], origin=dict(definition=deepcopy(plan.rows[key]),
                        level=plan.level, ancestors=sorted(plan.ancestors(key))))
                if key in ('featureChoice', 'bTune'):
                    s['results'][key]['selection'] = selection
                if key == 'bGraph':
                    facts = self._sample(s, now)['authority']['facts']
                    if facts['road_source'] is not None:
                        s['results'][key]['road_identity'] = {
                            'source':facts['road_source'], 'station_order':facts['road_station_order']}
            else:
                del s['incidents'][key]
            return {'result':'committed','job':job}
        return self._change(op, 'finish', intent, act)

    def fail(self, op, job, evidence, *, terminal=False, usage=None, work=None, verifier=None):
        """Trusted coordinator settlement. Missing or unverified stop stays live."""
        ensure(is_hash(evidence) and type(terminal) is bool, 'invalid_failure_evidence')
        valid_usage = (type(usage) is dict and set(usage) == set(DIMENSIONS)
                       and all(natural(n) for n in usage.values()))
        usage = deepcopy(usage) if usage is None or valid_usage else 'invalid'
        work = normalize_work(work)
        with self._writer_mutex():
            self._ready()
            previous = self._state['receipts'].get(op)
            original = deepcopy(self._state['jobs'].get(job))
        attested = (previous is None and terminal and original and original['state'] == 'running'
                    and callable(verifier) and verifier(original | {'reported_work': deepcopy(work),
                        'reported_usage':deepcopy(usage)}, evidence) is True)
        def act(s, now):
            run = s['jobs'].get(job)
            if not run or run['state'] not in LIVE:
                return {'result':'not_live'}
            if not terminal:
                return {'result':'unresolved','job':job,'state':run['state']}
            state = 'cancelled' if run['state']=='reserved' else 'failed'
            run.update(state=state, settlement=op, evidence=evidence,finished_at=now)
            if state == 'failed' and attested and (work is not None or usage is not None):
                counted, denial = settlement_cost(run['cost'], {}, usage, job_id=job,
                    job=run, work=work, complete=False)
                run.update(settled_cost=counted, work_error=denial, work_attested=True)
            return {'result':state,'job':job}
        return self._change(op,'fail',dict(job=job,evidence=evidence,terminal=terminal,usage=usage,work=work),act)

    def invalidate(self, op, key, reason, evidence):
        ensure(reason in {'scientific','missing_validation','damaged'} and is_hash(evidence),
               'invalid_incident')
        def act(s, now):
            plan = self._plan(s)
            if key not in s['results'] and key not in {r['key'] for r in s['jobs'].values()}:
                return {'result':'unknown_result'}
            if key in s['science_bad']:
                return {'result':'scientifically_invalid'}
            if reason == 'scientific':
                affected = sorted({k for k in plan.order if k == key or key in plan.ancestors(k)}
                    | {k for k, item in s['results'].items()
                       if k == key or key in item.get('origin', {}).get('ancestors', ())})
                for k in affected:
                    s['science_bad'][k] = op
                    s['grants'].pop(k,None)
                return {'result':'scientifically_invalidated','affected':affected}
            if key not in s['results']:
                return {'result':'no_original_output'}
            incident = digest([s['results'][key]['id'], op, reason, evidence])
            s['incidents'][key] = dict(id=incident, reason=reason, evidence=evidence, at=now)
            s['grants'].pop(key,None)
            return {'result':'incident','incident':incident}
        return self._change(op,'invalidate',dict(key=key,reason=reason,evidence=evidence),act)

    def restore(self, op, key, run_id, backup, *, incident=None):
        proof = artifacts_hash(backup)
        def act(s, now):
            if key in s['science_bad']:
                return {'result':'scientifically_invalid'}
            plan = self._plan(s)
            valid = self._valid(s,plan)
            if key not in s['incidents'] or key not in plan.rows or not valid.issuperset(plan.graph[key]):
                return {'result':'no_recoverable_incident'}
            if incident != s['incidents'][key]['id']:
                return {'result':'incident_identity'}
            # Backup is a distinct read capability; model execution permission
            # plays no role, and terminal scientific invalidation still wins.
            branch = plan.access_policy(key)['branch']
            lease = self._lease_for(s, branch, now)
            if not lease or 'backupRead' not in lease.permissions:
                return {'result':'backup_permission'}
            result = s['results'][key]
            if (run_id != result['id'] or proof != result['artifacts']
                    or not self._result_matches(s, plan, key, result)):
                return {'result':'backup_identity'}
            if any(j['state'] in LIVE for j in self._existing(s,key,'replay')):
                return {'result':'live_replay'}
            del s['incidents'][key]
            s['grants'].pop(key,None)
            return {'result':'restored','run':run_id,'executor_calls':0}
        return self._change(op,'restore',dict(key=key,run=run_id,outputs=proof,incident=incident),act)

    def calibrate_replay(self, proof, batch, device, expires, *, key):
        with self._writer_mutex():
            self._ready()
            now = self._time()
            lease = self._lease_for(self._state,'A',now)
            sample=self._sample(self._state,now)
            ensure(lease and 'replayApproved' in lease.permissions and is_hash(proof)
                   and type(batch) is int and batch in (8,16) and is_hash(device)
                   and natural(expires) and expires>now and sample and sample['device']==device
                   and key in self.plan.rows and self.plan.rows[key].get('pool')=='A',
                   'calibration_permission_or_batch')
            ensure(proof not in self._catalog and not any(
                event['kind'] == 'calibration_observed' and event['intent']['proof'] == proof
                for event in self._state['events']), 'old_proof')
            self._current_calibration.pop(key, None)
            def observe(s, current):
                if (current >= expires or not self._lease_for(s,'A',current)
                        or not self._sample(s,current)):
                    return {'result':'calibration_permission_or_batch'}
                return {'result':'current_session_only'}
            receipt = self._change('@calibration.'+digest([self._session,proof])[:40],
                'calibration_observed', dict(proof=proof,batch=batch,device=device,expires=expires,key=key,
                    phase='validation',sample=self._active_sample), observe, internal=True)
            ensure(receipt['result'] == 'current_session_only', receipt['result'])
            self._catalog[proof] = dict(batch=batch, device=device, expires=expires, key=key,
                                        version=self._state['code'],epoch=lease.epoch,row=digest(self.plan.rows[key]),
                                        sample=self._active_sample,stage='validation')
            self._current_calibration[key] = proof
    def _calibration(self, s, proof, key, now):
        c = self._catalog.get(proof)
        lease = self._lease_for(s,'A',now)
        if (type(c) is dict and self._current_calibration.get(key) == proof
                and lease and c['epoch']==lease.epoch and c['expires']>now
                and c['version']==s['code'] and c['sample']==self._active_sample
                and c['key']==key and c['row']==digest(self._plan(s).rows[key]) and c['stage']=='validation'):
            return c['batch']
        return None

    def _replay_permission(self, s, key, role, now):
        plan = self._plan(s)
        if (key not in plan.rows or plan.rows[key].get('pool')!='A' or key not in s['results']
                or s['results'][key]['row'] != digest(plan.rows[key])
                or s['incidents'].get(key,{}).get('reason')!='missing_validation'
                or key in s['science_bad'] or not self._existing(s,key,'initial')):
            return 'no_recoverable_incident'
        if 'A' in s['locks']:
            return 'scientific_lock'
        why = self._qualify(s,plan,key,role,now)
        if why != 'allowed':
            return why
        if 'replayApproved' not in self._lease_for(s,'A',now).permissions:
            return 'permission'
        if self._sample(s,now) is None:
            return 'resources'
        if self._existing(s,key,'replay'):
            return 'replay_consumed'
        return 'allowed'

    def approve_replay(self, op, key, run_id, calibration, expires, cost, *,
                       physical_batch=8, role='batch'):
        amount = vector(cost)
        def act(s, now):
            why = self._replay_permission(s,key,role,now)
            if why != 'allowed':
                return {'result':why}
            if run_id != s['results'][key]['id']:
                return {'result':'run_identity'}
            if not (type(physical_batch) is int and physical_batch in (8,16)
                    and self._calibration(s,calibration,key,now)==physical_batch):
                return {'result':'uncalibrated_batch'}
            if not natural(expires) or expires<=now:
                return {'result':'invalid_replay_limit'}
            batches = (204 + physical_batch - 1)//physical_batch
            offer, why = self._offer(s, self._plan(s), key, now, replay_batch=physical_batch)
            if why != 'allowed':
                return {'result':why}
            if amount != offer['cost']:
                return {'result':'calibrated_cost_required'}
            if key in s['grants'] and s['grants'][key]['incident']==s['incidents'][key]['id']:
                grant=s['grants'][key]
                current=self._lease_for(s,'A',now)
                if (grant['expires']>now and grant['sample']==self._active_sample and grant['epoch']==current.epoch
                        and grant['session']==self._session
                        and self._calibration(s, grant['calibration'], key, now) == grant['physical_batch']):
                    return {'result':'existing_live_grant'}
            s['grants'][key] = dict(id=op, run=run_id, branch='A', role=role, session=self._session,
                incident=s['incidents'][key]['id'], calibration=calibration, expires=expires,
                epoch=self._lease_for(s,'A',now).epoch,sample=self._active_sample,
                physical_batch=physical_batch, cost=amount)
            return {'result':'intent_only','grant':op,'batches':batches}
        return self._change(op,'approve_replay',dict(key=key,run=run_id,calibration=calibration,
                 expires=expires,cost=amount,physical_batch=physical_batch,role=role),act)

    def reserve_replay(self, op, key, grant, weights, *, role='batch'):
        proof = artifacts_hash(weights)
        def act(s, now):
            why=self._replay_permission(s,key,role,now)
            if why!='allowed':
                return {'result':why}
            g=s['grants'].get(key)
            if (not g or g['id']!=grant or g['expires']<=now or g['epoch']!=self._lease_for(s,'A',now).epoch
                    or g['session']!=self._session or g['sample']!=self._active_sample or g['incident']!=s['incidents'][key]['id']
                    or self._calibration(s,g['calibration'],key,now)!=g['physical_batch']):
                return {'result':'stale_grant'}
            if proof != {k:v for k,v in s['results'][key]['artifacts'].items() if k!='validation'}:
                return {'result':'replay_inputs'}
            plan = self._plan(s)
            offer, why = self._offer(s, plan, key, now, replay_batch=g['physical_batch'])
            if why != 'allowed':
                return {'result':why}
            if g['cost'] != offer['cost']:
                return {'result':'calibrated_cost_required'}
            return self._new_job(s,plan,key,op,role,offer,'replay',now,input_digests=proof)
        return self._change(op,'reserve_replay',dict(key=key,grant=grant,inputs=proof,role=role),act)

    @staticmethod
    def _manifest_fields(s, plan, branch):
        key='aLock' if branch=='A' else 'bLock'
        ensure(key in plan.rows,'no_scientific_lock')
        fitted = {k:s['results'][k] for k in sorted(plan.ancestors(key))
                  if 'pool' in plan.rows[k] and k in s['results']}
        return dict(candidates=digest(sorted(fitted)),code=s['code'],
                    weights=digest({k: v['artifacts']['weights'] for k,v in fitted.items()}),
                    seeds=digest({k:plan.rows[k]['seed'] for k in fitted}))

    def manifest_fields(self, branch):
        ensure(branch in ('A','B'),'invalid_branch')
        with self._writer_mutex():
            self._ready()
            return self._manifest_fields(self._state,self._plan(self._state),branch)

    def freeze(self, op, branch, manifest):
        ensure(branch in ('A','B') and type(manifest) is dict and set(manifest)==MANIFEST
               and all(is_hash(v) for v in manifest.values()), 'invalid_science_manifest')
        manifest = deepcopy(manifest)
        def act(s, now):
            plan = self._plan(s)
            key = 'aLock' if branch=='A' else 'bLock'
            if branch in s['locks']:
                return {'result':'scientific_lock'}
            why = self._qualify(s,plan,key,'coordinator',now)
            if why!='allowed':
                return {'result':why}
            if any(manifest[k]!=v for k,v in self._manifest_fields(s,plan,branch).items()):
                return {'result':'manifest_identity'}
            if any(r['branch']==branch and r['state'] in LIVE for r in s['jobs'].values()):
                return {'result':'in_flight'}
            used = {k:s['results'][k] for k in sorted(plan.ancestors(key))}
            receipt=dict(manifest=manifest, manifest_sha256=digest(manifest),
                         ancestors=digest(used), definition=digest(plan.rows[key]), at=now)
            s['locks'][branch]=receipt
            s['results'][key]=dict(id=op,artifacts={'manifest':receipt['manifest_sha256']},
                                   row=receipt['definition'],science=s['code'])
            return {'result':'frozen','manifest':receipt['manifest_sha256']}
        with self._writer_mutex():
            self._ready()
            lease=self._lease_for(self._state,branch,self._time())
            result=self._change(op,'freeze',dict(branch=branch,manifest=manifest),act)
            if lease and not lease.manifest and result['result']=='frozen':
                self._lease[branch]=Lease(lease.permissions,lease.expires,lease.proof,lease.revision,
                                          lease.epoch,result['manifest'])
            return result

    def _set_plan(self, s, new, branch):
        for key, item in s['results'].items():
            if key in new.rows:
                ensure(self._result_matches(s, new, key, item), 'claimed_definition_changed')
        for job in s['jobs'].values():
            if job['state'] in LIVE and job['key'] in new.rows:
                ensure(job['row'] == digest(new.rows[job['key']]), 'in_flight_definition_changed')
        ensure(all(j['key'] in new.rows for j in s['jobs'].values() if j['state'] in LIVE), 'in_flight')
        s.update(tier=TIERS[new.level],b_route=new.b_route,outcomes=dict(new.outcomes),plan=plan_id(new))
        for b in branch:
            s['revisions'][b]+=1

    def replan(self, op, *, tier=None, b_route=None):
        ensure(tier is None or tier in TIERS, 'unknown_tier')
        ensure(b_route in (None,'full','time','development'), 'unknown_B_route')
        def act(s, now):
            current=self._plan(s)
            t=tier or s['tier']
            b=b_route or s['b_route']
            if t==s['tier'] and b==s['b_route']:
                return {'result':'no_change'}
            reducing=t!=s['tier']
            if ((reducing and (s['locks'] or TIERS.index(t)>=current.level)) or
                    (b!=s['b_route'] and 'B' in s['locks'])):
                return {'result':'route_locked'}
            branches = {'A','B','shared'} if reducing else {'B'}
            if any(j['branch'] in branches and j['state'] in LIVE for j in s['jobs'].values()):
                return {'result':'in_flight'}
            if any(not (self._lease_for(s,g,now) and 'scopeChange' in self._lease_for(s,g,now).permissions)
                   for g in branches-{'shared'}):
                return {'result':'scope_review'}
            changed = set(s['decisions']) if reducing else s['decisions'].keys() & B_DECISIONS
            claimed = {j['key'] for j in s['jobs'].values() if j['state'] != 'cancelled'}
            claimed |= {k for k in s['results'] if not k.startswith('decision.')}
            for cfg in changed:
                gate = 'featureChoice' if cfg == 'mix' else 'decision.' + cfg
                if any(k in current.rows and (k == gate or gate in current.ancestors(k)
                       or current.rows[k].get('cfg') == cfg) for k in claimed):
                    return {'result':'decision_consumed'}
            kept = {k: v for k, v in s['outcomes'].items() if k not in changed}
            new = CurrentPlan(t, outcomes=kept, b_route=b, dynamic=True)
            if b!=s['b_route']:
                protected={run['key'] for run in s['jobs'].values()
                           if run['branch']=='B' and run['state']!='cancelled'}
                if any(k not in new.rows or current.rows[k]!=new.rows[k] for k in protected):
                    return {'result':'B_scope_specific_work'}
            for cfg in sorted(changed):
                s['decision_history'].append(s['decisions'].pop(cfg))
                s['results'].pop('decision.' + cfg, None)
            for cfg in set(s['science_facts']):
                if reducing or cfg in B_DECISIONS:
                    del s['science_facts'][cfg]
            self._set_plan(s,new,branches)
            return {'result':'replanned','tier':t,'b_route':b,'revisions':s['revisions'].copy()}
        with self._writer_mutex():
            self._ready()
            old=self._state['tier']
            result=self._change(op,'replan',dict(tier=tier,b_route=b_route),act)
            if result['result']=='replanned' and self._state['tier']!=old:
                self._active_sample=None
            return result

    def decide(self, op, cfg, outcome, evidence, *, selection=None):
        selection = deepcopy(selection)
        ensure(outcome in ('run','skip','exit') and is_hash(evidence), 'decision_evidence')
        def act(s, now):
            plan=self._plan(s)
            if cfg not in plan.reviewed or cfg in s['decisions']:
                return {'result':'decision_unavailable'}
            branch='B' if cfg in ('mix','wrong') else 'A'
            if branch in s['locks']:
                return {'result':'scientific_lock'}
            if any(r['branch']==branch and r['state'] in LIVE for r in s['jobs'].values()):
                return {'result':'in_flight'}
            candidate=CurrentPlan(s['tier'], outcomes=s['outcomes']|{cfg:outcome},
                                  b_route=s['b_route'], dynamic=True)
            key='decision.'+cfg
            need=('bSpatial' if s['b_route']=='full' else 'bTime') if cfg=='mix' else key
            if cfg=='mix':
                if need not in self._valid(s,plan):
                    return {'result':'prerequisite'}
                lease=self._lease_for(s,'B',now)
                required=set(candidate.access_policy('featureChoice')['permissions'])
                required.difference_update(self._fact_markers(cfg))
                if not lease or not lease.permissions.issuperset(required):
                    return {'result':'permission'}
            else:
                why=self._qualify(s,candidate,key,'coordinator',now)
                if why!='allowed':
                    return {'result':why}
            fact = self._scientific_fact(s, cfg, now)
            if fact == 'conflicting':
                return {'result':'conflicting_decision_evidence'}
            if fact != ('not_triggered' if outcome == 'skip' else 'triggered'):
                return {'result':'missing_trigger' if outcome == 'exit' else 'decision_evidence'}
            if cfg == 'mix' and not b4.checked(s, 'mix', selection, outcome):
                return {'result':'feature_evidence'}
            self._set_plan(s,candidate,{branch})
            parents = [need] if cfg == 'mix' else plan.rows[key]['needs']
            s['decisions'][cfg] = dict(op=op, cfg=cfg, outcome=outcome, evidence=evidence,
                tier=s['tier'], route=s['b_route'] if cfg in B_DECISIONS else 'full',
                trigger_proof=s['science_facts'][cfg]['proof'],
                rule=digest(candidate.access_policy('featureChoice' if cfg == 'mix' else key)),
                parents={parent: digest(s['results'][parent]) for parent in parents})
            if cfg=='mix':
                s['decisions'][cfg]['selection'] = selection
            else:
                s['results'][key]=dict(id=op,artifacts={'decision':evidence},
                                       row=digest(candidate.rows[key]),science=s['code'])
            return {'result':'decided','branch':branch,'outcome':outcome}
        return self._change(op,'decide',dict(cfg=cfg,outcome=outcome,evidence=evidence,
                                              selection=selection),act)
