"""CPU-only private fact projections. No encoder, labels, model or network."""
from collections import Counter, deque
import csv
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import re
from unicodedata import normalize

import numpy as np

BASE = date(2017, 5, 1)
CATEGORIES = ('餐饮', '购物', '酒店', '办公', '教育', '医疗', '文旅休闲', '交通', '居住')
P1 = ('站区记录中，生活服务有餐饮{}处、购物{}处、酒店{}处，公共与文旅设施有办公{}处、教育{}处、'
      '医疗{}处、文旅休闲{}处，另有交通{}处、居住{}处。')
DIM = 512


def require(ok, label):
    if not ok:
        raise ValueError(label)


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def store(path, value):
    with path.open('x', encoding='utf-8', newline='') as stream:
        stream.write(encode(value) + '\n')


def digest(text):
    return sha256(text.encode('utf-8')).hexdigest()


def station_axis(ids):
    require(isinstance(ids, list) and all(type(i) is int and i >= 0 for i in ids)
            and len(ids) == len(set(ids)) and 0 < len(ids) <= DIM, 'station IDs')
    return digest(encode(ids))


def unit_rows(values):
    norms = np.linalg.norm(values, axis=1, keepdims=True)
    unit = np.divide(values, norms, out=np.zeros_like(values), where=norms != 0)
    return np.pad(unit, ((0, 0), (0, DIM - values.shape[1]))).astype('<f4')


def read_poi(row, station_id, original):
    require(set(row) == {'stationID', 'name', *CATEGORIES} and str(station_id) == row['stationID'], 'POI order')
    name = row['name']
    require(name and name.strip() and original.startswith(f'地铁站：{name}（站号 {station_id}）'), 'POI name or ID')
    counts = {}
    for key in CATEGORIES:
        value = row[key]
        require(isinstance(value, str) and re.fullmatch('0|[1-9][0-9]*', value), 'POI count')
        counts[key] = int(value)
    text = P1.format(*counts.values())
    # Verify the rendered digits independently of the encoder and cache key.
    recovered = re.findall(r'([\u4e00-\u9fff]+)([0-9]+)处', text)
    require(len(recovered) == 9 and all(label.endswith(k) and int(v) == counts[k]
            for (label, v), k in zip(recovered, CATEGORIES)), 'P1 order')
    landmarks = []
    if '附近地标：' in original:
        items = original.split('附近地标：', 1)[1].split('。 相邻站点数：', 1)[0]
        for item in items.split('；'):
            landmark = re.sub(r'（[0-9]+ 米，[^）]+）$', '', item).strip()
            if landmark:
                landmarks.append(landmark)
    return dict(id=station_id, name=name, counts=counts, landmarks=landmarks, text=text, sha256=digest(text))


def make_station(out, source):
    ids = source['ids']
    version = station_axis(ids)
    require(set(source['texts']) == set(map(str, ids)), 'station texts')
    records = [read_poi(row, i, source['texts'][str(i)]) for i, row in zip(ids, source['rows'], strict=True)]
    x = np.asarray([[r['counts'][k] for k in CATEGORIES] for r in records], dtype='d')
    numeric = unit_rows(np.column_stack([np.log1p(x), np.ones(len(ids))]))
    identity = np.zeros((len(ids), DIM), dtype='<f4')
    order = np.argsort(ids)
    identity[order, np.arange(len(ids))] = 1
    by_id = [dict(id=ids[i], column=int(i), text=records[i]['text'], sha256=records[i]['sha256']) for i in order]
    metadata = dict(stations=len(ids), station_order=version, graph_sha256=source.get('graph_sha256'),
                    categories=CATEGORIES, rule_sha256=digest(P1), dim=DIM, p1_sha256=digest(encode(by_id)),
                    distinct=len(set(r['text'] for r in records)), all_zero=int((x.sum(1) == 0).sum()),
                    rank_N=int(np.linalg.matrix_rank(numeric[:, :10].astype('d'))), rank_I=len(ids),
                    scope='archive_only', encoded=False)
    store(out / 'lookup.json', records)
    store(out / 'p1.json', by_id)
    store(out / 'metadata.json', metadata)
    np.savez(out / 'controls.npz', ids=ids, N=numeric, I=identity)
    return metadata


def station(out):
    return make_station(out, json.loads(Path('/stations').read_bytes()))


def distances(graph):
    nodes = len(graph)
    neighbors = [np.flatnonzero(row) for row in graph]
    distance = np.full((nodes, nodes), np.inf)
    for i in range(nodes):
        distance[i, i] = 0
        queue = deque([i])
        while queue:
            parent = queue.popleft()
            for child in neighbors[parent]:
                if not np.isfinite(distance[i, child]):
                    distance[i, child] = distance[i, parent] + 1
                    queue.append(child)
    return distance


def match(ids, distance):
    # One deterministic augmenting-path pass. No demand, POI or score inputs.
    candidates = []
    for i, target in enumerate(ids):
        allowed = [j for j in range(len(ids)) if distance[i, j] > 2]
        candidates.append(sorted(allowed, key=lambda j: (digest(f'D02Q/{target}/{ids[j]}'), ids[j])))
    owner = {}

    def augment(i, visited):
        for j in candidates[i]:
            if j not in visited:
                visited.add(j)
                if j not in owner or augment(owner[j], visited):
                    owner[j] = i
                    return True
        return False

    for i in np.argsort(ids):
        require(augment(int(i), set()), 'no two-hop-excluding bijection')
    permutation = np.empty(len(ids), dtype=int)
    for j, i in owner.items():
        permutation[i] = j
    require(set(permutation) == set(range(len(ids))) and
            (distance[np.arange(len(ids)), permutation] > 2).all(), 'invalid Q')
    return permutation


def correlations(x, y):
    result = {}
    for key, a, b in zip(CATEGORIES, x.T, y.T, strict=True):
        result[key] = (float(np.corrcoef(a, b)[0, 1]) if len(a) > 1 and np.ptp(a) and np.ptp(b) else None)
    return dict(n=len(x), pearson=result)


def make_permutation(out, source, graph):
    records = json.loads((source / 'lookup.json').read_bytes())
    meta = json.loads((source / 'metadata.json').read_bytes())
    ids = [r['id'] for r in records]
    order = station_axis(ids)
    require(order == meta['station_order'] and graph.shape == (len(ids), len(ids))
            and graph.dtype.kind == 'b' and np.array_equal(graph, graph.T), 'graph axes')
    fingerprint = sha256(graph.tobytes()).hexdigest()
    require(meta.get('graph_sha256') == fingerprint, 'graph version')
    for r in records:
        require(r['text'] == P1.format(*(r['counts'][k] for k in CATEGORIES))
                and digest(r['text']) == r['sha256'], 'fact version')
    graph = graph.copy()
    np.fill_diagonal(graph, False)
    distance = distances(graph)
    q = match(ids, distance)
    x = np.asarray([[r['counts'][k] for k in CATEGORIES] for r in records], dtype='d')
    degree = graph.sum(1)
    connected = degree > 0
    neighbors = graph[connected] @ x / degree[connected, None]
    hist = Counter()
    with (out / 'q.csv').open('x', encoding='utf-8', newline='') as stream:
        table = csv.writer(stream, lineterminator='\n')
        table.writerow(['receiver', 'donor', 'receiver_col', 'donor_col', 'hops',
                        'receiver_facts', 'donor_facts', 'donor_vector', 'graph', 'axis'])
        for i in np.argsort(ids):
            j = q[i]
            d = distance[i, j]
            label = str(int(d)) if np.isfinite(d) else 'inf'
            hist[label] += 1
            table.writerow([ids[i], ids[j], i, j, label, records[i]['sha256'], records[j]['sha256'],
                            '', fingerprint, order])
    return dict(n=len(ids), table_sha256=sha256((out / 'q.csv').read_bytes()).hexdigest(),
                station_order=order, graph_sha256=fingerprint, edges=int(degree.sum() // 2),
                forbidden_max=int((distance <= 2).sum(1).max()), hops=dict(hist), disconnected=hist['inf'],
                same_facts=int((x == x[q]).all(1).sum()), self_matches=hist['0'], direct=hist['1'],
                two_hops=hist['2'], paired=correlations(x, x[q]),
                donor_to_receiver_neighbors=correlations(neighbors, x[q][connected]), vectors_checked=False)


def permute(out):
    return make_permutation(out, Path('/station'), np.load('/graph', allow_pickle=False))


def category(row):
    require(type(row) is int and 1 <= row <= 28, 'event source index')
    if row in (9, 10, 11, 14, 22):
        return '展会'
    return '足球' if row < 25 else '电竞' if row == 25 else '演出'


def date_blocks(days):
    blocks = []
    for d in sorted(set(days)):
        if not blocks or blocks[-1][-1] + 1 != d:
            blocks.append([])
        blocks[-1].append(d)
    return blocks


def gate_from_source(stations, venue):
    # Reproduce the teaching proxy only. No claim of verified geodetic accuracy.
    x = np.asarray([*stations, venue], dtype='d')
    require(x.shape == (len(stations) + 1, 2) and np.isfinite(x).all() and
            (np.abs(x) <= [180, 90]).all(), 'source lon/lat axes')
    lon, lat = np.deg2rad(x).T
    h = np.sin((lat[:-1] - lat[-1]) / 2)**2
    h += np.cos(lat[:-1]) * np.cos(lat[-1]) * np.sin((lon[:-1] - lon[-1]) / 2)**2
    z = np.exp(-2 * 6371000 * np.arcsin(np.sqrt(np.clip(h, 0, 1))) / 800).astype('f')
    return np.where(z < .05, 0, z)


def structured_text(bits, venues, classes):
    """J contract only. Used in synthetic tests, never an encoding request."""
    require(len(bits) == 1 + len(venues) + len(classes), 'W vocabulary')
    if not bits[0]:
        require(not any(bits[1:]), 'unlisted facts')
        return ''
    labels = [f'场馆〈{v}〉。' for v in venues] + [f'类别〈{c}〉。' for c in classes]
    return '有活动。' + ''.join(label for bit, label in zip(bits[1:], labels, strict=True) if bit)


def gated(values, gate):
    """Apply the station gate *after* the affine map, including its bias."""
    require(values.ndim == 2 and gate.ndim == 2 and len(values) == len(gate), 'gate shape')
    return gate[..., None] * values[:, None, :]


def make_event(out, source, gate):
    ids = source['ids']
    version = station_axis(ids)
    require(len(ids) == len(source['coordinates']) and gate.shape == (98, len(ids))
            and gate.dtype == np.dtype('f')
            and np.isfinite(gate).all() and (gate >= 0).all() and (gate <= 1).all(), 'event axes')
    require(source['records'], 'missing activity source')
    seen = set()
    days = [set() for _ in range(98)]
    origins = [[] for _ in days]
    proxy = np.zeros_like(gate, dtype='f')
    for row, start, end, venue, title in source['records']:
        a, b = [(date.fromisoformat(label) - BASE).days for label in (start, end)]
        require(0 <= a <= b < 98 and row not in seen, 'event scope')
        seen.add(row)
        require(venue in source['venues'] and title.strip(), 'activity facts')
        fact = (venue, category(row), normalize('NFC', title.strip()))
        g = gate_from_source(source['coordinates'], source['venues'][venue])
        for d in range(a, b + 1):
            origins[d].append(row)
            days[d].add(fact)
            proxy[d] = np.maximum(proxy[d], g)
    require(np.array_equal(proxy > 0, gate > 0) and np.array_equal(proxy > .2, gate > .2)
            and np.allclose(gate, proxy, rtol=0, atol=1e-6), 'gate mismatch')
    venues, classes, titles = (set(f[i] for day in days[:86] for f in day) for i in range(3))
    known = sorted(venues, key=lambda s: s.encode('utf-8'))
    kinds = [k for k in ('足球', '展会') if k in classes]
    require(classes == set(kinds) and known, 'training activity dictionary')
    listed = np.array([bool(items) for items in days])
    binary = np.broadcast_to(listed[:, None], gate.shape).astype('<f4')
    features = np.zeros((98, 1 + len(known) + len(kinds)))
    records = []
    for d, day in enumerate(days):
        rows = [dict(venue=v, category=k, title=t) for v, k, t in sorted(day)]
        text = ''.join(f'{k}，{v}，{t}。' for v, k, t in sorted(day))
        records.append(dict(text=text, items=rows, sha256=digest(text), source_rows=sorted(origins[d]),
                            evidence='teacher_list_only', advance_notice='unverified'))
        where = {v for v, _, _ in day}
        what = {k for _, k, _ in day}
        features[d] = [int(bool(day)), *(v in where for v in known), *(k in what for k in kinds)]
    w = unit_rows(features)
    u = unit_rows(features[:, :1])
    require(not w[~listed].any() and not gate[~listed].any(), 'unlisted gate')
    for g in (binary, gate):
        contribution = gated(np.ones((98, 1)), g)
        require(not contribution[g == 0].any(), 'bias leakage')

    def support(lo, hi):
        active = [d for d in range(lo, hi) if days[d]]
        novel = [{d for d in active if any(item[i] not in vocabulary for item in days[d])}
                 for i, vocabulary in enumerate((venues, classes, titles))]
        new_v, new_k, new_t = novel
        near = gate[lo:hi] > .2
        return dict(records=len({r for d in active for r in origins[d]}),
                    expanded=sum(len(origins[d]) for d in active), listed=len(active),
                    blocks=len(date_blocks(active)), multiple_venues=sum(
                        len({v for v, _, _ in days[d]}) > 1 for d in active),
                    new_venue=len(new_v), new_category=len(new_k), new_title=len(new_t),
                    new_both=len(new_v & new_k), new_either=len(new_v | new_k),
                    positive=int((gate[lo:hi] > 0).sum()), near=int(near.sum()),
                    near_without_train_positive=int(near[:, ~(gate[:86] > 0).any(0)].sum()),
                    total_station_days=int(near.size))

    train = features[:86][listed[:86]]
    blocks = date_blocks((np.flatnonzero(listed[86:]) + 86).tolist())
    store(out / 'blocks.json', blocks)
    store(out / 'days.json', records)
    store(out / 'dictionary.json', dict(venue=known, category=kinds, ids=ids))
    np.save(out / 'gate.npy', gate)
    np.savez(out / 'controls.npz', U=u, V=u, W=w, gate_U=binary, gate_V=gate, gate_W=gate)
    return dict(scope='archive_only', station_order=version, train=support(0, 86), validation=support(86, 98),
                width_W=train.shape[1], rank_W=int(np.linalg.matrix_rank(train)),
                rank_W_unit=int(np.linalg.matrix_rank(w[:86, :train.shape[1]])),
                rank_UV=int(np.linalg.matrix_rank(train[:, :1])), max_gate_error=float(abs(proxy - gate).max()),
                unique_structured_rows=len(np.unique(train, axis=0)), training_venues=len(known),
                training_categories=len(kinds),
                encoded=False)


def event(out):
    return make_event(out, json.loads(Path('/activities').read_bytes()), np.load('/gate', allow_pickle=False))


def fixtures(out):
    """Four fictional stations and a training/validation calendar without labels."""
    ids = [9, 3, 8, 2]
    rows, texts = [], {}
    for i, sid in enumerate(ids):
        name = ('West Demo', 'Demo', 'East Demo', 'North Demo')[i]
        counts = {k: str(j + 1 + i if i < 2 else 0) for j, k in enumerate(CATEGORIES)}
        rows.append(dict(stationID=str(sid), name=name, **counts))
        texts[str(sid)] = f'地铁站：{name}（站号 {sid}） 附近地标：示例馆（30 米，文旅休闲）。 相邻站点数：1。'
    graph = np.kron(np.eye(2, dtype=bool), np.ones((2, 2), dtype=bool))
    store(out / 'stations.json', dict(ids=ids, rows=rows, texts=texts,
                                      graph_sha256=sha256(graph.tobytes()).hexdigest()))
    np.save(out / 'graph.npy', graph)
    coords = [[110.0, 31], [110.01, 31], [110.2, 31], [110.4, 31]]
    venues = {'甲馆': coords[0], '乙馆': coords[1], '丙馆': coords[2]}
    records = [[1, '2017-05-05', '2017-05-06', '甲馆', '甲赛'],
               [9, '2017-05-06', '2017-05-06', '乙馆', '乙展'],
               [2, '2017-07-27', '2017-07-28', '丙馆', ' 丙赛 '],
               [10, '2017-07-27', '2017-07-27', '甲馆', '甲展'],
               [3, '2017-08-06', '2017-08-06', '乙馆', '末日赛']]
    store(out / 'activities.json', dict(ids=ids, coordinates=coords, venues=venues, records=records))
    a, b, c = (gate_from_source(coords, venues[key]) for key in ('甲馆', '乙馆', '丙馆'))
    gate = np.zeros((98, len(ids)), dtype='f')
    gate[[4, 5, 87, 88, 97]] = [a, np.maximum(a, b), np.maximum(a, c), c, b]
    np.save(out / 'gate.npy', gate)
