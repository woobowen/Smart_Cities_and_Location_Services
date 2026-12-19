"""No course data. Four fictional stations plus hard graph and calendar cases."""
from copy import deepcopy
import csv
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent))
import facts


def reject(reasons, expected, f, *args):
    try:
        f(*args)
    except ValueError as err:
        assert str(err) == expected, str(err)
        reasons.append(str(err))
    else:
        raise AssertionError(expected)


def exercise(root):
    facts.fixtures(root)
    stations = json.loads((root / 'stations.json').read_bytes())
    daily = json.loads((root / 'activities.json').read_bytes())
    graph = np.load(root / 'graph.npy')
    gate = np.load(root / 'gate.npy')
    refused = []
    station, event, permute = [root / name for name in ('station', 'event', 'permute')]
    for path in (station, event, permute):
        path.mkdir()
    s = facts.make_station(station, stations)
    rows = json.loads((station / 'lookup.json').read_bytes())
    assert s['distinct'] == 3 and s['all_zero'] == 2
    assert rows[2]['text'] == rows[3]['text'] and 'Demo' not in rows[0]['text']
    assert rows[0]['landmarks'] == ['示例馆'] and '酒店3处' in rows[0]['text']
    with np.load(station / 'controls.npz') as controls:
        assert controls['I'].argmax(1).tolist() == [3, 1, 2, 0]
        assert np.allclose(np.linalg.norm(controls['N'], axis=1), 1)
        assert np.array_equal(controls['N'][2], controls['N'][3])
    p = facts.make_permutation(permute, station, graph)
    with (permute / 'q.csv').open() as stream:
        table = list(csv.DictReader(stream))
    assert [int(r['receiver']) for r in table] == [2, 3, 8, 9]
    assert {r['donor'] for r in table} == {'2', '3', '8', '9'}
    assert p['disconnected'] == 4 and p['two_hops'] == p['direct'] == p['self_matches'] == 0
    # Path of length seven. Every chosen edge must cross at least three hops.
    ids = [19, 8, 3, 1, 2, 5, 9, 20]
    d = np.abs(np.subtract.outer(np.arange(len(ids)), np.arange(len(ids))))
    q = facts.match(ids, d)
    assert (d[np.arange(len(q)), q] > 2).all()
    assert np.array_equal(facts.match(ids[::-1], d), (7 - q)[::-1])
    reject(refused, 'no two-hop-excluding bijection', facts.match, ids, np.minimum(d, 2))
    reject(refused, 'graph version', facts.make_permutation, root, station, graph ^ np.eye(4, dtype=bool))
    reject(refused, 'POI order', facts.make_station, root, stations | {'ids': stations['ids'][::-1]})
    bad = deepcopy(stations)
    bad['rows'][0]['餐饮'] = ''
    reject(refused, 'POI count', facts.make_station, root, bad)
    e = facts.make_event(event, daily, gate)
    assert e['train']['listed'] == 2 and e['validation']['blocks'] == 2
    assert e['validation']['new_venue'] == 2 and e['validation']['new_category'] == 0
    assert e['validation']['near_without_train_positive'] == 2
    assert json.loads((event / 'blocks.json').read_bytes()) == [[87, 88], [97]]
    days = json.loads((event / 'days.json').read_bytes())
    assert days[88]['text'] == '足球，丙馆，丙赛。' and days[86]['text'] == ''
    assert len(days[87]['items']) == 2 and days[5]['items'][0]['venue'] == '乙馆'
    with np.load(event / 'controls.npz') as controls:
        assert np.array_equal(controls['U'], controls['V'])
        assert np.array_equal(controls['gate_W'], controls['gate_V'])
        assert not controls['W'][86].any() and not controls['W'][88, 1:3].any()
        assert controls['gate_U'][87, -1] and not controls['gate_V'][87, -1]
        assert not facts.gated(np.full((98, 3), 7.0), gate)[gate == 0].any()
        vocab = json.loads((event / 'dictionary.json').read_bytes())
        def j(d):
            return facts.structured_text(controls['W'][d, :5], vocab['venue'], vocab['category'])
        assert j(88) == '有活动。类别〈足球〉。' and not j(86)
        assert j(87) == '有活动。场馆〈甲馆〉。类别〈足球〉。类别〈展会〉。'
    bad = deepcopy(daily)
    bad['records'][-1][2] = '2017-08-07'
    reject(refused, 'event scope', facts.make_event, root, bad, gate)
    reject(refused, 'missing activity source', facts.make_event, root, daily | {'records': []}, gate)
    reject(refused, 'gate mismatch', facts.make_event, root, daily, gate[:, ::-1])
    return dict(mode='synthetic', station=s, event=e, permute=p, rejected=refused)


if __name__ == '__main__':
    with TemporaryDirectory() as folder:
        print(json.dumps(exercise(Path(folder)), ensure_ascii=False, allow_nan=False))
