"""R1.5.1 single-project synthetic execution. No scheduler or model adapters."""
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

from routes import CurrentPlan
from plan import TIERS

SCHEMA = 'lab3-r151-synthetic-1'
DIMENSIONS = ('batches', 'seconds', 'disk_bytes', 'ram_bytes', 'vram_bytes', 'temp_bytes')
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
                   for n in ('ledger.py', 'routes.py', 'plan.py')})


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
        self._fd = os.open(root / (project + '.lock'), os.O_RDWR | os.O_CREAT
                           | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        self._mutex = RLock()
        self._pid = os.getpid()
        self._session = uuid4().hex
        self._now = now or (lambda: int(time()))
        self._fault = fault or (lambda point, op: None)
        self._unknown = None
        self._lease = {}
        self._catalog = {}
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
                ensure(not os.path.lexists(self.path) and not os.path.lexists(self._anchor), 'existing_project')
                tier, b_route, limits = creation
                plan = CurrentPlan(tier, b_route=b_route)
                self._state = dict(schema=SCHEMA, project=project, registry=self._registry, route='full',
                    tier=tier, b_route=b_route, outcomes={}, plan=plan_id(plan),
                    code=execution_code(), limits=self._limits(limits, plan), events=[],
                    receipts={}, jobs={}, results={}, science_bad={}, incidents={}, grants={},
                    locks={}, decisions={}, revisions={k: 0 for k in BRANCHES}, samples={})
                self._write_anchor(self._state)
                self._commit(self._state, 'create')
            else:
                self._state = read_atomic(self.path)
                self._validate(project, self._state)
                self._verify_anchor(self._state)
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
        if self._unknown is not None:
            raise Indeterminate(self._unknown)

    def _time(self):
        v = self._now()
        ensure(natural(v) and v >= self._last_time, 'invalid_clock')
        self._last_time = v
        return v

    @staticmethod
    def _plan(state):
        return CurrentPlan(state['tier'], outcomes=state['outcomes'], b_route=state['b_route'])

    def _validate(self, project, state):
        keys = {'schema','project','registry','route','tier','b_route','outcomes','plan','code','limits',
                'events','receipts','jobs','results','science_bad','incidents','grants',
                'locks','decisions','revisions','samples'}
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

    def _write_anchor(self, state):
        head=self._head(state)
        tmp=None
        try:
            with tempfile.NamedTemporaryFile(dir=self.path.parent,delete=False,mode='wb') as f:
                tmp=f.name
                f.write(encoded({'state':head,'sha256':digest(head)}))
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp,self._anchor)
            durable_dir(self.path.parent)
        finally:
            if tmp is not None:
                Path(tmp).unlink(missing_ok=True)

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

    def _commit(self, next_state, op):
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
            # From the replacement syscall onwards treat any lost response as
            # indeterminate. SIGINT can arrive before Python sees its return.
            renamed = True
            os.replace(tmp, self.path)
            self._fault('after_replace', op)
            durable_dir(self.path.parent)
            self._fault('after_directory_fsync', op)
            self._fault('before_witness',op)
            self._write_anchor(next_state)
        except BaseException as error:
            if renamed:
                self._unknown = op
                raise Indeterminate(op) from error
            if tmp is not None:
                Path(tmp).unlink(missing_ok=True)
            raise

    def _change(self, op, kind, intent, act):
        with self._writer_mutex():
            self._ready()
            ensure(id_ok(op) and op != 'create', 'invalid_operation')
            request = digest([kind, intent])
            previous = self._state['receipts'].get(op)
            if previous is not None:
                ensure(request == previous['request'], 'operation_conflict')
                return deepcopy(previous['response'])
            state = deepcopy(self._state)
            now = self._time()
            result = act(state, now)
            event = dict(index=len(state['events']), at=now, op=op, kind=kind, request=request,
                         intent=intent, response=result, plan=state['plan'],
                         previous=state['events'][-1]['hash'] if state['events'] else None,
                         previous_state=digest(self._state))
            event['hash'] = digest(event)
            state['events'].append(event)
            state['receipts'][op] = event
            self._commit(state, op)
            self._state = state
            return deepcopy(result)

    def reconcile(self, op):
        """Open validates the durable envelope and journal before receipt lookup."""
        ensure(id_ok(op), 'invalid_operation')
        with self._writer_mutex():
            if self._unknown is not None:
                ensure(op == self._unknown, 'reconcile_original_op')
                durable_dir(self.path.parent)
                latest = read_atomic(self.path)
                self._validate(self._state['project'], latest)
                self._verify_anchor(latest)
                self._state = latest
                self._unknown = None
            self._ready()
            return self._change('q.' + digest(op)[:40], 'reconcile', {'target': op},
                lambda s, _: {'result': 'reconciled', 'target': op,
            'target_receipt': deepcopy(s['receipts'].get(op)),
            'reopened': self._opened})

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
    def _valid(state, plan):
        valid = set()
        for key in plan.order:
            item=state['results'].get(key)
            if (item and key not in state['science_bad'] and key not in state['incidents']
                    and valid.issuperset(plan.rows[key]['needs'])
                    and (not item.get('alias_of') or item['alias_of'] in valid)):
                valid.add(key)
        return valid

    def valid(self):
        with self._writer_mutex():
            self._ready()
            return self._valid(self._state, self._plan(self._state))

    def authorize(self, branch, permissions, expires, proof, manifest=None):
        """Accept a trusted simulated issuer's proof for this process only."""
        with self._writer_mutex():
            self._ready()
            ensure(branch in BRANCHES and is_hash(proof) and natural(expires)
                   and expires > self._time() and type(permissions) in (set, frozenset, list, tuple)
                   and all(id_ok(x) for x in permissions), 'invalid_lease')
            lock = self._state['locks'].get(branch)
            need = lock['manifest_sha256'] if lock else None
            ensure(manifest == need, 'frozen_manifest_required')
            self._lease_gen += 1
            intent=dict(branch=branch,permissions=sorted(set(permissions)),expires=expires,proof=proof,
                        revision=self._state['revisions'][branch],manifest=manifest)
            self._change('lease.'+digest([self._session,self._lease_gen])[:40],
                         'lease_observed',intent,lambda _,__: {'result':'current_session_only'})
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
            self._change('lease.'+digest([self._session,self._lease_gen])[:40],
                         'lease_revoked',dict(branch=branch),lambda _,__: {'result':'revoked'})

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
        if lease is None or not lease.permissions.issuperset(policy['permissions']):
            return 'permission'
        if key in state['science_bad'] or not self._valid(state, plan).issuperset(plan.rows[key]['needs']):
            return 'prerequisite'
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
        if (key == 'featureChoice' or plan.rows[key].get('cfg') == 'mix') and 'mix' not in state['decisions']:
            return 'decision_required'
        if key in state['results'] or self._existing(state, key, 'initial'):
            return 'already_claimed'
        branch = plan.access_policy(key)['branch']
        phase = plan.rows[key]['phase']
        if branch in state['locks'] and phase not in ('R4', 'R5'):
            return 'scientific_lock'
        sample = self._sample(state, now)
        if (require_resources and plan.access_policy(key).get('computes',bool(plan.rows[key].get('pool')))
                and sample is None):
            return 'resources'
        return 'allowed'

    def precheck(self, key, *, role='batch'):
        with self._writer_mutex():
            self._ready()
            return self._precheck(self._state, self._plan(self._state), key, role, self._time())

    @staticmethod
    def _totals(state, pool=None):
        jobs = [j for j in state['jobs'].values() if pool is None or j['pool'] == pool]
        spent = {k: sum(j['cost'][k] for j in jobs if j['state'] in SPENT) for k in CUMULATIVE}
        active = {k: sum(j['cost'][k] for j in jobs if j['state'] in LIVE) for k in DIMENSIONS}
        return spent, active

    def measure(self, op, sample_sha, available, expires, *, measured_at=None, device=None):
        # The proof reports gross headroom before subtracting this ledger's
        # open reservations. Measured durable output is reflected in its base.
        with self._writer_mutex():
            self._ready()
            at = self._time() if measured_at is None else measured_at
            amount = vector(available)
            ensure(is_hash(sample_sha) and (device is None or is_hash(device))
                   and natural(at) and natural(expires) and at <= self._time()
                   and expires > self._time(), 'invalid_resource_proof')
            intent = dict(sample=sample_sha, amount=amount, at=at, expires=expires,device=device)
            def act(s, now):
                if sample_sha in s['samples'] or any(x['at'] >= at for x in s['samples'].values()):
                    return {'result': 'old_measurement'}
                # Delayed receipts may arrive after another settlement.
                # Subtract only consumption strictly before the sample time;
                # equal-time settlements remain charged conservatively.
                spent = {k:sum(j['cost'][k] for j in s['jobs'].values()
                               if j['state'] in SPENT and j['finished_at']<at) for k in CUMULATIVE}
                s['samples'][sample_sha] = intent | {'baseline': spent}
                return {'result': 'measured', 'sample': sample_sha, 'baseline': spent}
            existed = op in self._state['receipts']
            result = self._change(op, 'measure', intent, act)
            # Replayed receipt is audit only. It cannot refresh a session.
            if result['result'] == 'measured' and not existed:
                if sample_sha not in self._catalog:
                    self._catalog[sample_sha] = True
                    self._active_sample = sample_sha
            return result

    def _sample(self, state, now):
        sample = state['samples'].get(self._active_sample)
        if sample and sample['expires'] > now and self._active_sample in self._catalog:
            return sample
        return None

    def _capacity(self, state, pool, branch, cost, now):
        limits = state['limits']
        sample = self._sample(state, now)
        if any(cost.values()) and sample is None:
            return 'resources'
        spent, active = self._totals(state)
        pool_spent, pool_active = self._totals(state, pool)
        basic_seconds = sum(sum(self._totals(state, p)[i].get('seconds', 0) for i in (0, 1))
                            for p in ('tree', 'graph'))
        for key in DIMENSIONS:
            reserve = (max(0, limits['reserve_b_seconds'] - basic_seconds)
                       if branch == 'A' and key == 'seconds' else 0)
            if spent.get(key, 0) + active[key] + cost[key] + reserve > limits['total'][key]:
                return 'total_' + key
            if pool_spent.get(key, 0) + pool_active[key] + cost[key] > limits['pools'][pool][key]:
                return 'pool_' + key
            if sample:
                since = spent.get(key, 0) - sample['baseline'].get(key, 0)
                if since + active[key] + cost[key] > sample['amount'][key]:
                    return 'current_' + key
        return 'allowed'

    def _new_job(self, s, plan, key, op, role, cost, kind, now, input_digests=None):
        row = plan.rows[key]
        pool = plan.access_policy(key).get('resource_pool') or row.get('pool','shared')
        if kind == 'initial' and 'pool' in row:
            fits = sum(j['pool'] == pool and j['fit'] and j['state'] != 'cancelled'
                       for j in s['jobs'].values())
            if fits >= s['limits']['fits'][pool]:
                return {'result': 'fit_limit'}
        branch = plan.access_policy(key)['branch']
        why = self._capacity(s, pool, branch, cost, now)
        if why != 'allowed':
            return {'result': why}
        lease = self._lease_for(s, branch, now)
        run_id = digest([s['project'], s['code'], key, digest(row), kind, op])
        s['jobs'][run_id] = dict(key=key,pool=pool,branch=branch,role=role,
            row=digest(row),kind=kind,fit=kind=='initial' and 'pool' in row, cost=cost,state='reserved', permission=digest([self._session,lease.epoch,lease.proof]),
            sample=self._active_sample if any(cost.values()) or row.get('pool') else None,
            reserved_at=now, charge=op, starts=0)
        if kind == 'replay':
            s['jobs'][run_id]['incident'] = s['incidents'][key]['id']
            s['jobs'][run_id]['grant'] = deepcopy(s['grants'][key])
            s['jobs'][run_id]['input_digests'] = input_digests
            del s['grants'][key]
        return {'result': 'reserved', 'job': run_id}

    def reserve(self, op, key, cost, *, role='batch'):
        amount = vector(cost)
        intent = dict(key=key, cost=amount, role=role)
        def act(s, now):
            plan = self._plan(s)
            why = self._precheck(s, plan, key, role, now)
            if why != 'allowed':
                return {'result': why}
            if (plan.access_policy(key).get('computes',bool(plan.rows[key].get('pool')))
                    and (amount['seconds'] <= 0 or amount['ram_bytes'] <= 0)):
                return {'result': 'missing_cost'}
            return self._new_job(s, plan, key, op, role, amount, 'initial', now)
        return self._change(op, 'reserve', intent, act)

    def _job_permission(self, s, run, now):
        plan = self._plan(s)
        key = run['key']
        why = self._qualify(s, plan, key, run['role'], now)
        if why != 'allowed':
            return why
        if run['row'] != digest(plan.rows[key]):
            return 'job_definition_changed'
        lease = self._lease_for(s, run['branch'], now)
        if run['permission'] != digest([self._session,lease.epoch,lease.proof]):
            return 'lease_changed'
        if run['sample'] and (run['sample'] != self._active_sample or self._sample(s, now) is None):
            return 'resources_changed'
        if run['kind'] == 'replay':
            if (run['branch'] in s['locks'] or 'replayApproved' not in lease.permissions
                    or s['incidents'].get(key,{}).get('id') != run['incident']
                    or run['grant']['expires'] <= now
                    or self._calibration(s, run['grant']['calibration'], key, now) != run['grant']['physical_batch']):
                return 'replay_authority'
        elif run['branch'] in s['locks'] and plan.rows[key]['phase'] not in ('R4','R5'):
            return 'scientific_lock'
        return 'allowed'

    def start(self, op, job, *, role='batch', inputs=None, physical_batch=None):
        proof=artifacts_hash(inputs) if inputs is not None else None
        def act(s, now):
            run = s['jobs'].get(job)
            if not run or run['role'] != role:
                return {'result': 'role_or_job'}
            if run['state'] != 'reserved':
                return {'result':'not_reserved'}
            why = self._job_permission(s, run, now)
            if why != 'allowed':
                run.update(state='cancelled', reason=why)
                return {'result': why, 'job':job, 'executor_calls':0}
            dispatch={}
            if run['kind']=='replay':
                if (proof!=run['input_digests'] or type(physical_batch) is not int
                        or physical_batch!=run['grant']['physical_batch']):
                    run.update(state='cancelled',reason='dispatch_input_identity')
                    return {'result':'dispatch_input_identity','job':job,'executor_calls':0}
                dispatch=dict(input_digests=proof,physical_batch=physical_batch,
                              origins=204,batches=run['cost']['batches'])
            elif inputs is not None or physical_batch is not None:
                return {'result':'unexpected_replay_arguments'}
            run.update(state='running', starts=1, started_at=now, dispatch=op)
            return {'result':'dispatch_once','job':job,'executor_calls':0} | dispatch
        # Receipt conveys that this operation durably authorised one dispatch,
        # not a command to dispatch again. The caller must query and settle a
        # missing reply by job ID; it cannot replay an external side effect.
        with self._writer_mutex():
            self._ready()
            previous = self._state['receipts'].get(op)
            result = self._change(op, 'start',dict(job=job,role=role,inputs=proof,physical_batch=physical_batch),act)
            if previous is not None and result['result'] == 'dispatch_once':
                cancelled=self._state['receipts'].get('d.'+digest(op)[:40])
                if cancelled:
                    return deepcopy(cancelled['response'])
                return result | {'result':'already_dispatched'}
            if result['result']=='dispatch_once':
                # Persistence is a possible time boundary. Recheck before any
                # caller sees the instruction to run a synthetic worker.
                why=self._job_permission(self._state,self._state['jobs'][job],self._time())
                if why!='allowed':
                    def cancel(s,now):
                        run=s['jobs'][job]
                        run.update(state='cancelled',starts=0,reason=why,settlement=op,finished_at=now)
                        return {'result':why,'job':job,'executor_calls':0}
                    return self._change('d.'+digest(op)[:40],'cancel_before_dispatch',
                                        dict(job=job,reason=why,start=op),cancel)
            return result

    def dispatch(self, op, job, executor, *, role='batch'):
        """Atomic in-process handoff to a synthetic callback, with no production adapter."""
        ensure(callable(executor),'synthetic_dispatch_arguments')
        with self._writer_mutex():
            receipt=self.start(op,job,role=role)
            if receipt['result']!='dispatch_once':
                return receipt,None
            return receipt,executor(deepcopy(receipt))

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

    def finish(self, op, job, artifacts, verifier, *, role='batch'):
        proof = artifacts_hash(artifacts)
        intent = dict(job=job, role=role, outputs=proof)
        with self._writer_mutex():
            self._ready()
            previous = self._state['receipts'].get(op)
            run = deepcopy(self._state['jobs'].get(job))
        verdict = False
        if previous is None and run and run['state'] == 'running' and run['role'] == role:
            verdict = callable(verifier) and verifier(deepcopy(run), deepcopy(proof)) is True
        def act(s, now):
            current = s['jobs'].get(job)
            if not current or current['role'] != role:
                return {'result':'role_or_job'}
            if current['state'] != 'running':
                return {'result':'not_running'}
            why = self._job_permission(s, current, now)
            key = current['key']
            if why == 'allowed' and (not verdict or (current['kind']=='initial' and
                   current['fit'] and set(proof) != ARTIFACTS)):
                why = 'independent_validation'
            if why == 'allowed' and current['kind'] == 'replay' and proof != {
                    'validation':s['results'][key]['artifacts']['validation']}:
                why = 'output_digest'
            if why != 'allowed':
                current.update(state='quarantined', settlement=op, reason=why, outputs=proof, finished_at=now)
                return {'result':why,'job':job,'state':'quarantined'}
            current.update(state='succeeded', settlement=op, outputs=proof, finished_at=now)
            if current['kind']=='initial':
                s['results'][key] = dict(id=job, artifacts=proof, row=current['row'],
                                         science=s['code'])
            else:
                del s['incidents'][key]
            return {'result':'committed','job':job}
        return self._change(op, 'finish', intent, act)

    def fail(self, op, job, evidence, *, terminal=False):
        """Trusted coordinator settlement. Missing or unverified stop stays live."""
        ensure(is_hash(evidence) and type(terminal) is bool, 'invalid_failure_evidence')
        def act(s, now):
            run = s['jobs'].get(job)
            if not run or run['state'] not in LIVE:
                return {'result':'not_live'}
            if not terminal:
                return {'result':'unresolved','job':job,'state':run['state']}
            state = 'cancelled' if run['state']=='reserved' else 'failed'
            run.update(state=state, settlement=op, evidence=evidence,finished_at=now)
            return {'result':state,'job':job}
        return self._change(op,'fail',dict(job=job,evidence=evidence,terminal=terminal),act)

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
                affected = [k for k in plan.order if k == key or key in plan.ancestors(k)]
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

    def restore(self, op, key, run_id, backup):
        proof = artifacts_hash(backup)
        def act(s, now):
            if key in s['science_bad']:
                return {'result':'scientifically_invalid'}
            plan = self._plan(s)
            valid = self._valid(s,plan)
            if key not in s['incidents'] or key not in plan.rows or not valid.issuperset(plan.graph[key]):
                return {'result':'no_recoverable_incident'}
            # Backup is a distinct read capability; model execution permission
            # plays no role, and terminal scientific invalidation still wins.
            branch = plan.access_policy(key)['branch']
            lease = self._lease_for(s, branch, now)
            if not lease or 'backupRead' not in lease.permissions:
                return {'result':'backup_permission'}
            result = s['results'][key]
            if run_id != result['id'] or proof != result['artifacts'] or result['row'] != digest(plan.rows[key]):
                return {'result':'backup_identity'}
            if any(j['state'] in LIVE for j in self._existing(s,key,'replay')):
                return {'result':'live_replay'}
            del s['incidents'][key]
            s['grants'].pop(key,None)
            return {'result':'restored','run':run_id,'executor_calls':0}
        return self._change(op,'restore',dict(key=key,run=run_id,outputs=proof),act)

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
            ensure(proof not in self._catalog, 'old_proof')
            self._change('calibration.'+digest([self._session,proof])[:40],'calibration_observed',
                         dict(proof=proof,batch=batch,device=device,expires=expires,key=key,
                              phase='validation',sample=self._active_sample),
                         lambda _,__: {'result':'current_session_only'})
            self._catalog[proof] = dict(batch=batch, device=device, expires=expires, key=key,
                                        version=self._state['code'],epoch=lease.epoch,row=digest(self.plan.rows[key]),
                                        sample=self._active_sample,stage='validation')
    def _calibration(self, s, proof, key, now):
        c = self._catalog.get(proof)
        lease = self._lease_for(s,'A',now)
        if (type(c) is dict and lease and c['epoch']==lease.epoch and c['expires']>now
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
            if not natural(expires) or expires<=now or amount['seconds']<=0 or amount['ram_bytes']<=0:
                return {'result':'invalid_replay_limit'}
            batches = (204 + physical_batch - 1)//physical_batch
            if amount['batches']!=batches:
                return {'result':'calibrated_cost_required'}
            if key in s['grants'] and s['grants'][key]['incident']==s['incidents'][key]['id']:
                grant=s['grants'][key]
                current=self._lease_for(s,'A',now)
                if (grant['expires']>now and grant['sample']==self._active_sample and grant['epoch']==current.epoch
                        and grant['session']==self._session):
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
            return self._new_job(s,self._plan(s),key,op,role,g['cost'],'replay',now,input_digests=proof)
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
        old = self._plan(s)
        claimed = set(s['results']) & set(new.rows)
        claimed.update(j['key'] for j in s['jobs'].values()
                       if j['state'] in LIVE and j['key'] in new.rows)
        for k in claimed:
            before, after = old.rows[k], new.rows[k]
            if before==after:
                continue
            # The two measured aggregate gates may have been satisfied using
            # a stricter tier. Preserve their original identities; the narrower
            # plan uses only the unchanged facts it requires.
            ensure(k in ('aCal','aCost','aReady') and k in s['results']
                   and new.level<old.level and new.ancestors(k)<=old.ancestors(k)
                   and set(after['permits'])<=set(before['permits'])
                   and {x:y for x,y in before.items() if x not in ('needs','permits')}==
                       {x:y for x,y in after.items() if x not in ('needs','permits')},
                   'claimed_definition_changed')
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
            kept={k:v for k,v in s['outcomes'].items() if k in ('mix',) or not reducing}
            if b=='development':
                kept.pop('mix',None)
            new=CurrentPlan(t,outcomes=kept,b_route=b)
            if b!=s['b_route']:
                protected={run['key'] for run in s['jobs'].values()
                           if run['branch']=='B' and run['state']!='cancelled'}
                if any(k not in new.rows or current.rows[k]!=new.rows[k] for k in protected):
                    return {'result':'B_scope_specific_work'}
            self._set_plan(s,new,branches)
            return {'result':'replanned','tier':t,'b_route':b,'revisions':s['revisions'].copy()}
        with self._writer_mutex():
            self._ready()
            old=self._state['tier']
            result=self._change(op,'replan',dict(tier=tier,b_route=b_route),act)
            if result['result']=='replanned' and self._state['tier']!=old:
                self._active_sample=None
            return result

    def decide(self, op, cfg, outcome, evidence):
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
            candidate=CurrentPlan(s['tier'],outcomes=s['outcomes']|{cfg:outcome}, b_route=s['b_route'])
            key='decision.'+cfg
            need=('bSpatial' if s['b_route']=='full' else 'bTime') if cfg=='mix' else key
            if cfg=='mix':
                if need not in self._valid(s,plan):
                    return {'result':'prerequisite'}
                lease=self._lease_for(s,'B',now)
                required=set(candidate.access_policy('featureChoice')['permissions'])
                if outcome=='run':
                    required.add('eligiblePair')
                if not lease or not lease.permissions.issuperset(required):
                    return {'result':'permission'}
            else:
                why=self._qualify(s,candidate,key,'coordinator',now)
                if why!='allowed':
                    return {'result':why}
            self._set_plan(s,candidate,{branch})
            s['decisions'][cfg]=dict(op=op,outcome=outcome,evidence=evidence)
            if cfg!='mix':
                s['results'][key]=dict(id=op,artifacts={'decision':evidence},
                                       row=digest(candidate.rows[key]),science=s['code'])
            return {'result':'decided','branch':branch,'outcome':outcome}
        return self._change(op,'decide',dict(cfg=cfg,outcome=outcome,evidence=evidence),act)
