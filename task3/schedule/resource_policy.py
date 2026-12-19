"""Resource admission and immutable tariffs for the offline synthetic ledger."""
from dataclasses import asdict, dataclass
import b4
from hashlib import sha256
import json
import re

DIMENSIONS = ('batches', 'seconds', 'disk_bytes', 'ram_bytes', 'vram_bytes', 'temp_bytes')
GIB = 1024 ** 3
MIB = 1024 ** 2
LIMIT = 2 ** 63 - 1
POLICY = 'r154-synthetic-cost-v1'
TIER_LIMITS = {
    'floor': {'seconds': 16 * 3600, 'disk_bytes': 6 * GIB},
    'recommended': {'seconds': 48 * 3600, 'disk_bytes': 10 * GIB},
    'extended': {'seconds': 72 * 3600, 'disk_bytes': 14 * GIB},
}
PURPOSES = frozenset(('A', 'B-tree', 'B-graph', 'TEXT', 'G3', 'delivery'))
TEXT_KEYS = frozenset(('aStation', 'aEvent', 'aHeldText'))
B_CALIBRATION = frozenset(('bTreeCal', 'bGraphCal'))
REGISTER = frozenset(('gReg', 'aReady', 'core9', 'first12', 'first17', 'all33', 'gPost',
                      'featureChoice', 'bSource', 'bGraph'))
# Fixed trusted miniature estimates. Ledger seconds/bytes are synthetic here;
# ordinary A fit and confirmation batch counts retain contract cardinalities.
PROCESSING_SECONDS = {
    'aCache': 4, 'aBase': 1, 'aStation': 1, 'aEvent': 1, 'aCal': 1,
    'gHVerify': 1, 'gSEVerify': 1, 'gDev': 1, 'aCost': 1, 'aHeldText': 1,
    'aScore': 1, 'gMatch': 1, 'gReplay': 1, 'gLive': 1,
    'bBase': 1, 'bTime': 1, 'bGap': 1, 'bTreeCal': 1, 'bGraphCal': 1, 'bSpatial': 1,
    'bTune': 1, 'bGnn': 1, 'bExtra': 1, 'bConfirm': 1, 'bSubmit': 1,
    'bTruth': 1, 'bTemplate': 1, 'reports': 1,
}
FIT_ARTIFACTS = ('metadata', 'metrics', 'validation', 'weights')


class CostError(ValueError):
    pass


def natural(value):
    return type(value) is int and 0 <= value <= LIMIT


def require(condition, reason):
    if not condition:
        raise CostError(reason)


def ceildiv(numerator, denominator):
    return -(-numerator // denominator)


def vector(**amounts):
    return {name: amounts.get(name, 0) for name in DIMENSIONS}


def fingerprint(value):
    raw = json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                     separators=(',', ':')).encode()
    return sha256(raw).hexdigest()


def fingerprint_ok(value):
    return type(value) is str and re.fullmatch('[0-9a-f]{64}', value) is not None

@dataclass(frozen=True)
class Device:
    id: str
    kind: str
    expires: int
    purposes: tuple
    reserved_mib: int = 0
    visible: bool = True
    allocated: bool = True
    authorized: bool = True
    calibrated: bool = True
    exclusive: bool = True
    cpu_feasible: bool = False


@dataclass(frozen=True)
class GraphInput:
    """Trusted authorization for a specific protected derived graph."""
    source: str
    station_order: str
    artifact: str
    run: str
    science: str
    expires: int
    purposes: tuple


@dataclass(frozen=True)
class Facts:
    mode: str
    tier: str
    issued_at: int
    wall_deadline: int
    devices: tuple
    total_project_s: int
    spent_project_s: int
    unclosed_project_s: int
    a_estimate_s: int | None
    b_tree_estimate_s: int | None
    b_graph_estimate_s: int | None
    dedicated_B_s: int
    consumed_B_s: int
    other_outstanding_s: int
    disk_free_b: int
    user_disk_b: int
    planned_disk_b: int
    inode_free: int
    inode_need: int
    max_ram_mib: int
    peak_ram_mib: int
    min_gpu_mib: int
    scope_current: bool = True
    role: str = 'coordinator'
    canonical_book: bool = True
    verified_receipt: bool = True
    cache_admitted: bool = True
    encoder_present: bool = True
    encoder_qualified: bool = True
    event_source_admitted: bool = True
    station_source_admitted: bool = True
    generator_present: bool = True
    generator_qualified: bool = True
    b_h25: bool = True
    b_road: bool = True
    parallel_proof: bool = False
    both_jobs_independent: bool = False
    derived_graph: GraphInput | None = None
    road_source: str | None = None
    road_station_order: str | None = None


def _validate(f):
    require(type(f) is Facts and f.tier in TIER_LIMITS, 'invalid_resource_facts')
    integers = ('issued_at', 'wall_deadline', 'total_project_s', 'spent_project_s', 'unclosed_project_s',
                'dedicated_B_s', 'consumed_B_s', 'other_outstanding_s', 'disk_free_b', 'user_disk_b',
                'planned_disk_b', 'inode_free', 'inode_need', 'max_ram_mib', 'peak_ram_mib', 'min_gpu_mib')
    flags = ('scope_current', 'canonical_book', 'verified_receipt', 'cache_admitted', 'encoder_present',
             'encoder_qualified', 'event_source_admitted', 'station_source_admitted', 'generator_present',
             'generator_qualified', 'b_h25', 'b_road', 'parallel_proof', 'both_jobs_independent')
    require(all(natural(getattr(f, k)) for k in integers)
            and all(type(getattr(f, k)) is bool for k in flags)
            and type(f.role) is str
            and f.consumed_B_s <= f.spent_project_s + f.unclosed_project_s
            and f.issued_at < f.wall_deadline, 'invalid_resource_fact')
    estimates = (f.a_estimate_s, f.b_tree_estimate_s, f.b_graph_estimate_s)
    require(all(n is None or (natural(n) and n > 0) for n in estimates), 'invalid_resource_estimate')
    require(type(f.devices) is tuple, 'invalid_device_population')
    for d in f.devices:
        require(type(d) is Device and type(d.id) is str and bool(d.id)
                and d.kind in ('cpu', 'gpu') and natural(d.reserved_mib) and natural(d.expires)
                and type(d.purposes) is tuple and bool(d.purposes)
                and all(type(p) is str and p in PURPOSES for p in d.purposes)
                and len(set(d.purposes)) == len(d.purposes)
                and all(type(a) is bool for a in (d.visible, d.allocated, d.authorized,
                                                  d.calibrated, d.exclusive, d.cpu_feasible)),
                'invalid_device_fact')
    require(len({d.id for d in f.devices}) == len(f.devices), 'duplicate_device')
    require((f.road_source is None and f.road_station_order is None) or
            (fingerprint_ok(f.road_source) and fingerprint_ok(f.road_station_order)),
            'invalid_road_provenance')
    graph = f.derived_graph
    if graph is not None:
        require(type(graph) is GraphInput and all(fingerprint_ok(getattr(graph, k)) for k in
                ('source', 'station_order', 'artifact', 'run', 'science'))
                and natural(graph.expires) and type(graph.purposes) is tuple and graph.purposes
                and all(type(p) is str for p in graph.purposes)
                and len(set(graph.purposes)) == len(graph.purposes)
                and set(graph.purposes) <= {'B-tree','B-graph'}, 'invalid_graph_proof')


def admission(f, *, now=None):
    """Derive execution labels from typed estimates and currently allocated devices."""
    _validate(f)
    now = f.issued_at if now is None else now
    require(natural(now) and now >= f.issued_at, 'invalid_resource_clock')
    tier = TIER_LIMITS[f.tier]
    total = min(tier['seconds'], f.total_project_s)
    project_storage = min(tier['disk_bytes'], f.user_disk_b)
    storage = min(project_storage, f.disk_free_b)
    overhead = ceildiv(total * 15, 100)
    outstanding_B = max(max(0, f.dedicated_B_s - f.consumed_B_s),
                        ceildiv(5 * ((f.b_tree_estimate_s or 0) + (f.b_graph_estimate_s or 0)), 4))
    # Estimates are remaining work exclusive of accrued/open costs. A distinct
    # estimate may be unknown while its positive protected reserve stays in use.
    needed = (f.spent_project_s + f.unclosed_project_s + overhead
              + ceildiv((f.a_estimate_s or 0) * 5, 4) + outstanding_B + f.other_outstanding_s)
    common = {
        'synthetic_only': f.mode == 'synthetic',
        'current_coordinator': f.scope_current and f.role == 'coordinator' and f.canonical_book and f.verified_receipt,
        'current_window': now < f.wall_deadline,
        'wall_covers_outstanding': needed - f.spent_project_s <= f.wall_deadline - now,
        'time_and_B_reserve': total > 0 and f.dedicated_B_s > 0 and needed <= total,
        'storage_headroom': 0 < f.planned_disk_b * 5 <= storage * 4 and 0 < f.inode_need <= f.inode_free,
        'ram_headroom': 0 < f.peak_ram_mib * 5 <= min(f.max_ram_mib, 6144) * 4,
    }
    admitted = {}
    for d in f.devices:
        valid = (d.visible and d.allocated and d.authorized and d.calibrated and d.exclusive and now < d.expires
                 and (d.cpu_feasible if d.kind == 'cpu' else 0 < f.min_gpu_mib * 5 <= d.reserved_mib * 4))
        if valid:
            admitted[d.id] = {'kind': d.kind, 'expires': d.expires, 'purposes': list(d.purposes),
                              'vram_bytes': d.reserved_mib * MIB}
    models = {'TEXT': {'present': f.encoder_present, 'qualified': f.encoder_present and f.encoder_qualified},
              'G3': {'present': f.generator_present, 'qualified': f.generator_present and f.generator_qualified}}
    text = models['TEXT']['qualified'] and f.cache_admitted and f.event_source_admitted and f.station_source_admitted
    graph_proven = (f.derived_graph is not None and f.derived_graph.expires > now
                    and 'B-graph' in f.derived_graph.purposes)
    static = {
        'A': f.cache_admitted and f.a_estimate_s is not None,
        'B-tree': f.b_h25 and f.b_tree_estimate_s is not None,
        'B-graph': f.b_h25 and (f.b_road or graph_proven) and f.b_graph_estimate_s is not None,
        'TEXT': text,
        'G3': text and models['G3']['qualified'],
        'delivery': True,
    }
    ready = all(common.values())
    execute = {p: ready and static[p] and any(p in d['purposes'] for d in admitted.values())
               for p in sorted(PURPOSES)}
    gpu_n = sum(d['kind'] == 'gpu' for d in admitted.values())
    a_gpu_n = sum(d['kind'] == 'gpu' and 'A' in d['purposes'] for d in admitted.values())
    a_compute = 'BLOCKED'
    if execute['A']:
        if a_gpu_n > 1 and f.parallel_proof and f.both_jobs_independent:
            a_compute = 'QUALIFIED_GPU_PARALLEL'
        else:
            a_compute = 'QUALIFIED_GPU_SERIAL' if a_gpu_n else 'QUALIFIED_CPU_SERIAL'
    return {
        'policy': POLICY, 'tier': f.tier, 'mode': f.mode, 'qualified_devices': admitted,
        'models': models, 'static_ready': static, 'executable': execute,
        'A_compute': a_compute, 'B_development': execute['B-tree'], 'B_spatial': execute['B-graph'],
        'TEXT': execute['TEXT'], 'G3': execute['G3'], 'usable_distinct_gpu_count': gpu_n,
        'blockers': [k for k, v in common.items() if not v], 'common_ready': ready,
        'issued_at': f.issued_at, 'wall_deadline': f.wall_deadline,
        'B_H25': f.b_h25, 'B_R': f.b_road, 'B_reserved_seconds': outstanding_B,
        'A_cache': f.cache_admitted, 'station_source': f.station_source_admitted,
        'event_source': f.event_source_admitted,
        'B_estimate_unknown': {'tree': f.b_tree_estimate_s is None, 'graph': f.b_graph_estimate_s is None},
        'project_seconds': total, 'wrapup_seconds': overhead, 'total_project_s_required': needed,
        'A_plan_seconds': ceildiv((f.a_estimate_s or 0) * 5, 4),
        'B_plan_seconds': ceildiv(5 * ((f.b_tree_estimate_s or 0) + (f.b_graph_estimate_s or 0)), 4),
        'disk_bytes': storage, 'project_disk_bytes': project_storage,
        'current_storage_free_bytes': f.disk_free_b, 'ram_bytes': min(f.max_ram_mib, 6144) * MIB,
        'network_inference': False, 'live_dispatch': False,
    }


def measurement(tier, facts, *, now, expires, device):
    """Bind a synthetic admission to one selected device and an expiring sample."""
    if facts is None:
        return None
    authority = admission(facts, now=now)
    require(facts.mode == 'synthetic' and tier == facts.tier and natural(expires)
            and facts.issued_at == now
            and now < expires <= facts.wall_deadline
            and (device is None or type(device) is str), 'resource_measurement_binding')
    authority['selected_device'] = device
    authority['sample_expires'] = expires
    authority['facts'] = asdict(facts)
    # Strict JSON round trip for tuple-valued IDs/roles preserved in event bodies.
    authority['facts']['devices'] = [{**asdict(d), 'purposes': list(d.purposes)} for d in facts.devices]
    if facts.derived_graph is not None:
        authority['facts']['derived_graph']['purposes'] = list(facts.derived_graph.purposes)
    return authority


def quote(key, row, access, authority, *, replay_batch=None):
    """Bind the current row, artifacts and trusted synthetic work estimate."""
    purpose = purpose_for(key, row, access)
    if purpose is None:
        return {'kind': 'registration', 'basis': {}, 'cost': vector(), 'device': None, 'device_kind': None,
                'required_artifacts': []}
    require(authority is not None and authority['mode'] == 'synthetic', 'resources')
    device = authority['selected_device']
    allocation = authority['qualified_devices'].get(device)
    require(allocation is not None, 'no_qualified_device')
    vram = 0 if allocation['kind'] == 'cpu' else authority['facts']['min_gpu_mib'] * MIB
    basis = {name: row[name] for name in ('cfg', 'seed', 'phase', 'stage', 'output', 'days') if name in row}
    basis.update(profile=POLICY, calibration_as_of=authority['issued_at'])
    if replay_batch is not None:
        require(row.get('pool') == 'A' and type(replay_batch) is int and replay_batch in (8, 16), 'replay_batch')
        basis.update(origins=204, physical_batch=replay_batch, calibration_class='validation_replay')
        kind = 'validation_replay'
        cost = vector(batches=ceildiv(204, replay_batch), seconds=20, disk_bytes=48, ram_bytes=128, vram_bytes=vram)
        required = ['validation']
    elif row.get('pool') == 'A':
        days = row['days']
        require(type(days) is int and days in (80, 86) and row.get('stage') == 'train_validate'
                and row.get('output') == 'out6', 'invalid_A_fit_identity')
        basis.update(train_origins=days * 17, validation_origins=204, physical_batch=8,
                     effective_batch=64, maximum_epochs=60, calibration_class='A',
                     synthetic_batches_per_second=12540)
        batches = (ceildiv(days * 17, 8) + ceildiv(204, 8)) * 60
        kind = 'A_fit'
        cost = vector(batches=batches, seconds=ceildiv(batches,basis['synthetic_batches_per_second']),
                      disk_bytes=48, ram_bytes=128, vram_bytes=vram, temp_bytes=8)
        required = list(FIT_ARTIFACTS)
    elif row.get('pool') in ('tree', 'graph'):
        tree = row['pool'] == 'tree'
        require(row['stage'] in ('inner', 'development', 'confirm', 'submit')
                and row['output'] in (('in', 'out') if tree else ('joint',)), 'invalid_B_fit_identity')
        basis.update(calibration_class=purpose, work_unit='tree_fit' if tree else 'graph_fit', work_upper_bound=1)
        kind = 'B_tree_fit' if tree else 'B_graph_fit'
        cost = vector(seconds=1, disk_bytes=48, ram_bytes=128, vram_bytes=vram)
        required = list(FIT_ARTIFACTS)
    else:
        kind = {'aCal':'calibration','bTreeCal':'calibration','bGraphCal':'calibration',
                'aScore':'frozen_confirmation','bConfirm':'frozen_confirmation',
                'aStation':'encoding','aEvent':'encoding','aHeldText':'encoding','gLive':'synthetic_planning'}.get(
                    key,'processing')
        required = []
        if key == 'aCache':
            cost = vector(batches=1, seconds=4, disk_bytes=2, ram_bytes=2, vram_bytes=vram)
        elif key == 'aScore':
            arms = {'floor': 9, 'recommended': 33, 'extended': 45}[authority['tier']]
            basis.update(origins_per_arm=425, physical_batch=8, arm_upper_bound=arms)
            cost = vector(batches=ceildiv(425, 8) * arms, seconds=1, disk_bytes=48, ram_bytes=2, vram_bytes=vram)
        else:
            cost = vector(seconds=PROCESSING_SECONDS[key], disk_bytes=48, ram_bytes=2, vram_bytes=vram)
    return {'kind': kind, 'basis': basis, 'cost': cost, 'device': device, 'device_kind': allocation['kind'],
            'required_artifacts': required}


def purpose_for(key, row, access):
    if key in REGISTER:
        return None
    if key in TEXT_KEYS:
        return 'TEXT'
    if key == 'gLive':
        return 'G3'
    if row.get('pool') == 'A' or key in PROCESSING_SECONDS and access['branch'] == 'A':
        return 'A'
    if row.get('pool') == 'graph' or key in ('bGraphCal', 'bGnn', 'bExtra'):
        return 'B-graph'
    if row.get('pool') == 'tree' or key in PROCESSING_SECONDS and access['branch'] == 'B':
        return 'B-tree'
    if key == 'reports':
        return 'delivery'
    raise CostError('unpriced_work')


def needs_road(key, row, access):
    if b4.dynamic_stage(key, row):
        binding = access.get('features') or {}
        groups = binding.get('groups')
        require(type(groups) is list and 1 <= len(groups) <= 3 and groups[0] == 'F0'
                and all(g in ('F1', 'F2', 'F3', 'F4', 'F5') for g in groups[1:])
                and len(set(groups)) == len(groups)
                and binding.get('uses_road') is ('F4' in groups)
                and binding.get('parent') == b4.dynamic_stage(key, row)
                and fingerprint_ok(binding.get('proof')), 'feature_evidence')
        return 'F4' in groups
    return (purpose_for(key, row, access) == 'B-graph' or row.get('cfg') == 'F0+F4'
            or key in {'bGraph','bSpatial'})


def execution_blocker(key, row, access, authority, cost, *, now, expires, start, graph=None):
    purpose = purpose_for(key, row, access)
    if key == 'bGraph' and authority:
        facts = authority['facts']
        if (not authority['B_H25'] or not facts['scope_current'] or facts['role'] != 'coordinator'
                or not (facts['canonical_book'] and facts['verified_receipt'])):
            return 'resource_capability'
    if authority and needs_road(key, row, access):
        graph_proof = authority['facts']['derived_graph']
        graph_purpose = 'B-tree' if purpose is None else purpose
        origin = (graph or {}).get('road_identity') or {}
        road_available = authority['B_R'] and (not origin or
             (origin['source'] == authority['facts']['road_source']
              and origin['station_order'] == authority['facts']['road_station_order']))
        protected = bool(graph_proof and graph and origin and graph_proof['expires'] > now
              and graph_purpose in graph_proof['purposes'] and graph_proof['run'] == graph['id']
              and graph_proof['artifact'] == fingerprint(graph['artifacts'])
              and graph_proof['science'] == graph['science']
              and graph_proof['source'] == origin['source']
              and graph_proof['station_order'] == origin['station_order'])
        if not (road_available or protected):
            return 'road_input'
        if not road_available and start and now + cost['seconds'] >= graph_proof['expires']:
            return 'resource_window'
    elif purpose is None and key == 'bGraph' and not authority:
        return 'resources'
    if purpose is None:
        return None
    if not authority or authority['mode'] != 'synthetic':
        return 'resources'
    if not authority['common_ready']:
        return 'resource_admission'
    d = authority['qualified_devices'].get(authority['selected_device'])
    if d is None or purpose not in d['purposes']:
        return 'no_qualified_device'
    allow_b_readiness = (key in B_CALIBRATION or key == 'bBase') and authority['B_H25']
    allow_a_readiness = key in ('aCache', 'aBase', 'aCal') and authority['A_cache']
    partial_source = {'aStation': 'station_source', 'aEvent': 'event_source'}.get(key)
    allow_partial_text = (partial_source is not None and authority[partial_source] and authority['A_cache']
                          and authority['models']['TEXT']['qualified'])
    if not authority['static_ready'][purpose] and not (allow_b_readiness or allow_a_readiness or allow_partial_text):
        return 'resource_capability'
    needs_full_text = row.get('pool') == 'A' or key in ('aCal', 'aScore')
    if needs_full_text and not authority['static_ready']['TEXT']:
        return 'resource_capability'
    stop = min(expires, authority['sample_expires'], authority['wall_deadline'], d['expires'])
    if now >= stop or (start and now + cost['seconds'] >= stop):
        return 'resource_window'
    if cost['ram_bytes'] > authority['ram_bytes'] or cost['vram_bytes'] > d['vram_bytes']:
        return 'device_capacity'
    if cost['disk_bytes'] + cost['temp_bytes'] > authority['disk_bytes']:
        return 'admitted_disk_capacity'
    return None


def capacity_blocker(authority, *, now, spent, active, cost, remaining_a, remaining_b,
                     external_wall, external_spent, lifetime_disk, current_disk):
    """Charge current liabilities and unclaimed plan once. Only future
    obligations count against the wall deadline, all costs against the parent.
    """
    open_seconds = active['seconds'] + cost['seconds']
    base = open_seconds + remaining_b + external_wall + authority['wrapup_seconds']
    if spent['seconds'] + external_spent + base + remaining_a > authority['project_seconds']:
        return 'admitted_project_seconds'
    if base + remaining_a > authority['wall_deadline'] - now:
        return 'resource_wall_obligations'
    f = authority['facts']
    planned = f['planned_disk_b']
    if ceildiv(5 * max(lifetime_disk, planned), 4) > authority['project_disk_bytes']:
        return 'total_combined_disk'
    if ceildiv(5 * max(current_disk, planned), 4) > authority['current_storage_free_bytes']:
        return 'current_combined_disk'
    ram = max(active['ram_bytes'] + cost['ram_bytes'], f['peak_ram_mib'] * MIB)
    if ceildiv(5 * ram, 4) > authority['ram_bytes']:
        return 'admitted_ram_capacity'
    return None


def normalize_work(work):
    """Copy well-formed evidence into a bounded, canonical journal value."""
    if work is None:
        return None
    if (type(work) is not dict or set(work) - {'job', 'quote', 'runs', 'best_round'}
            or not fingerprint_ok(work.get('job')) or not fingerprint_ok(work.get('quote'))
            or type(work.get('runs')) is not list or len(work['runs']) > 120):
        return 'invalid'
    normalized = {'job': work['job'], 'quote': work['quote'], 'runs': []}
    if 'best_round' in work:
        if not natural(work['best_round']) or not 1 <= work['best_round'] <= 60:
            return 'invalid'
        normalized['best_round'] = work['best_round']
    for run in work['runs']:
        if (type(run) is not dict or set(run) != {'phase', 'round', 'arm', 'spans'}
                or type(run['phase']) is not str or len(run['phase']) > 16
                or not natural(run['round']) or run['round'] == 0
                or (run['arm'] is not None and (type(run['arm']) is not str or len(run['arm']) > 128))
                or type(run['spans']) is not list or len(run['spans']) > 200):
            return 'invalid'
        spans = []
        for group in run['spans']:
            if type(group) is not list or len(group) != 3 or not all(natural(x) for x in group):
                return 'invalid'
            spans.append(list(group))
        normalized['runs'].append(run | {'spans': spans})
    return normalized


def workload_cost(job_id, job, work, *, complete=True):
    """Verify contiguous physical work separately from workload upper bounds."""
    quotation = job['quote']
    kind, basis = quotation['kind'], quotation['basis']
    tracked = (kind in {'A_fit', 'validation_replay', 'B_tree_fit', 'B_graph_fit'}
               or 'arms' in basis)
    if not tracked:
        require(work is None, 'workload_unexpected')
        return None
    require(type(work) is dict and work['job'] == job_id and work['quote'] == fingerprint(quotation),
            'workload_identity')
    records = work['runs']
    require(records or not complete, 'workload_incomplete')
    if kind == 'A_fit':
        specs = [(phase, epoch, None, n, basis['physical_batch'])
                 for epoch in range(1, basis['maximum_epochs'] + 1)
                 for phase, n in [('train', basis['train_origins']), ('validation', basis['validation_origins'])]]
    elif kind == 'validation_replay':
        specs = [('validation', 1, None, basis['origins'], basis['physical_batch'])]
    elif 'arms' in basis:
        specs = [('held', 1, arm, basis['origins_per_arm'], basis['physical_batch']) for arm in basis['arms']]
    else:
        specs = [(basis['work_unit'], 1, None, 1, 1)]
    require(len(records) <= len(specs), 'workload_extra')
    if complete:
        require((len(records) >= 2 and len(records) % 2 == 0) if kind == 'A_fit'
                else len(records) == len(specs), 'workload_incomplete')
    if 'best_round' in work:
        require(kind == 'A_fit' and work['best_round'] <= len(records) // 2, 'workload_best_round')
    batches = updates = 0
    for index, (record, (phase, epoch, arm, origins, width)) in enumerate(zip(records, specs)):
        require((record['phase'], record['round'], record['arm']) == (phase, epoch, arm),
                'workload_phase')
        cursor = 0
        for first, length, repeat in record['spans']:
            require(first == cursor and repeat > 0 and length == min(width, origins - cursor)
                    and length > 0 and cursor + length * repeat <= origins, 'workload_span')
            cursor += length * repeat
            batches += repeat
        if complete or index + 1 < len(records):
            require(cursor == origins, 'workload_incomplete')
        if phase == 'train' and cursor == origins:
            updates += ceildiv(cursor, basis['effective_batch'])
    # B work is attested by unit, with no artificial neural-batch charge.
    if kind in {'B_tree_fit', 'B_graph_fit'}:
        batches = 0
    return {'batches': batches, 'update_steps': updates}


def settlement_cost(quoted_cost, artifacts, usage=None, *, job_id=None, job=None, work=None,
                    complete=True):
    """Charge verified use or retain the quote. Record real overage in full."""
    durable_bytes = sum(len(data) for data in artifacts.values())
    retained = quoted_cost | {'disk_bytes': max(durable_bytes, quoted_cost['disk_bytes'])}
    # Registration records its small synthetic evidence in the journal as
    # control metadata. It has no produced scientific artifact to charge.
    if not any(quoted_cost.values()):
        if work is not None:
            return retained, 'workload_unexpected'
        return (dict(quoted_cost), None) if usage is None or usage == quoted_cost else (retained, 'usage_identity')
    resource_error = None
    if job is not None:
        try:
            verified = workload_cost(job_id, job, work, complete=complete)
            if usage is not None and type(usage) is dict and verified is not None:
                require(usage.get('batches') == verified['batches'], 'usage_workload_mismatch')
        except CostError as error:
            resource_error = str(error)
    if resource_error is not None:
        if type(usage) is dict and set(usage) == set(DIMENSIONS) and all(natural(n) for n in usage.values()):
            retained = {k: max(retained[k], usage[k]) for k in DIMENSIONS}
        return retained, resource_error
    if usage is None:
        return retained, 'actual_disk_exceeds_quote' if durable_bytes > quoted_cost['disk_bytes'] else None
    if (type(usage) is not dict or set(usage) != set(DIMENSIONS)
            or not all(natural(n) for n in usage.values())):
        return retained, 'usage_identity'
    required = ('seconds', 'ram_bytes', 'vram_bytes')
    if complete:
        required += ('batches',)
    if usage['disk_bytes'] < durable_bytes or any(quoted_cost[k] > 0 and usage[k] == 0 for k in required):
        return {k: max(retained[k], usage[k]) for k in DIMENSIONS}, 'usage_below_evidence'
    if any(usage[k] > quoted_cost[k] for k in DIMENSIONS):
        return {k: max(retained[k], usage[k]) for k in DIMENSIONS}, 'actual_cost_exceeds_quote'
    return dict(usage), None


def fixture_facts(tier, now, expires, device, **overrides):
    """Explicit synthetic facts for tests. No real inventory/measurement input."""
    limits = TIER_LIMITS[tier]
    cpu = Device(device, 'cpu', expires, tuple(sorted(PURPOSES)), cpu_feasible=True)
    window = expires - now
    # Close-to-deadline tests should issue a normal allocation then advance
    # their clock; short new windows must fail admission if they omit wrap-up.
    project = min(limits['seconds'], max(80, window // 2))
    defaults = dict(mode='synthetic', tier=tier, issued_at=now, wall_deadline=expires, devices=(cpu,),
                    total_project_s=project, spent_project_s=0, unclosed_project_s=0, a_estimate_s=2,
                    b_tree_estimate_s=2, b_graph_estimate_s=2, dedicated_B_s=1, consumed_B_s=0,
                    other_outstanding_s=0, disk_free_b=limits['disk_bytes'] * 2, user_disk_b=limits['disk_bytes'],
                    planned_disk_b=96, inode_free=64, inode_need=8, max_ram_mib=6144, peak_ram_mib=256,
                    min_gpu_mib=8000, road_source=sha256(b'teacher road').hexdigest(),
                    road_station_order=sha256(b'exact station order').hexdigest())
    return Facts(**(defaults | overrides))
