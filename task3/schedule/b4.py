"""B4 decision reconstruction from an adjudicator's aligned M2 summaries.

The synthetic ledger trusts the scorer to compute summaries and the same-key
mask from the named development results. It recomputes every gate and choice.
"""
from hashlib import sha256
from itertools import combinations
import json
from math import isfinite
from statistics import fmean

EPS = 1e-9
TUNES = ('depth6', 'eta03', 'L1')
POST_X = {'bConfirm', 'bSubmit', 'bTemplate', 'bTruth'}
SINGLES = tuple('F0+F' + str(i) for i in range(1, 6))


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                             ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def check(condition):
    if not condition:
        raise ValueError('feature_evidence')


def validate(scores, keys):
    check(set(scores) == set(keys))
    for score in scores.values():
        daily, guards = score['daily'], score['guards']
        check(set(score) == {'daily', 'guards'} and type(daily) is list and len(daily) == 7
              and type(guards) is list and len(guards) == 6)
        for val in daily + guards:
            check(val is None or type(val) in (int, float) and isfinite(val) and val >= 0)
        # A direction or peak without support prevents promotion.
        if None not in daily + guards[:2]:
            check(abs(fmean(daily) - fmean(guards[:2])) <= EPS)
        for mae, rmse in zip(guards[:2], guards[2:4]):
            check(mae is None or rmse is None or mae <= rmse + EPS)


def passes(child, parent):
    """Deterministic seed 42. Guard order: in/out MAE, in/out RMSE, AM/PM."""
    if any(None in row['daily'] + row['guards'] for row in (child, parent)):
        return False
    diff = [p - c for c, p in zip(child['daily'], parent['daily'], strict=True)]
    return (fmean(diff) > EPS and
            all(fmean(diff[:i] + diff[i+1:]) > EPS for i in range(len(diff))) and
            all(c - p <= EPS for c, p in zip(child['guards'], parent['guards'], strict=True)))


def rank(scores, names, baseline):
    remaining = [name for name in names if passes(scores[name], scores[baseline])]
    ordered = []
    while remaining:
        best = min(fmean(scores[name]['daily']) for name in remaining)
        # The caller supplies the prespecified tie order, never a dict order.
        first = next(name for name in remaining if fmean(scores[name]['daily']) - best <= EPS)
        ordered.append(first)
        remaining.remove(first)
    return ordered


def pair_choice(scores, full):
    singles = [c for c in SINGLES if full or c != 'F0+F4']
    validate(scores, ['F0'] + singles)
    ranked = rank(scores, singles, 'F0')
    days = {}
    for name in ranked:
        gains = [b - c for b, c in zip(scores['F0']['daily'], scores[name]['daily'])]
        days[name] = next(i + 12 for i, gain in enumerate(gains) if max(gains) - gain <= EPS)
    for a, b in combinations(ranked, 2):
        if days[a] != days[b] or ('F0+F4' in (a, b) and {a, b}.intersection(SINGLES[:3])):
            return ranked, days, [a, b]
    return ranked, days, []


def feature_choice(initial, mixed):
    ranked = initial['ranked']
    default = ranked[0] if ranked else 'F0'
    if mixed and all(passes(mixed, initial['scores'][k]) for k in ['F0'] + initial['pair']):
        return 'mix', initial['groups']
    return default, default.split('+')


def tuning_choice(chosen, scores, tier):
    names = TUNES[:1] if tier == 'floor' else TUNES
    validate(scores, names)
    eligible = rank({**scores, 'default': chosen}, names, 'default')
    return eligible, eligible[0] if eligible else 'default'


def selection(state, stage, scores, mask, *, outcome=None):
    """Build a statement including the exact fit parents and selected features."""
    results = state['results']
    check(type(mask) is str and len(mask) == 64 and set(mask) <= set('0123456789abcdef'))
    source = ['bSource', 'bTime']
    if state['b_route'] == 'full':
        source.extend(['bGraph', 'bSpatial'])
    previous = None
    info = {}
    if stage == 'mix':
        ranked, days, pair = pair_choice(scores, state['b_route'] == 'full')
        check((outcome == 'skip' and not pair) or (outcome in ('run','exit') and pair))
        groups = ['F0'] + [name.split('+')[1] for name in pair]
        info = dict(ranked=ranked, best_days=days, pair=pair, outcome=outcome)
    elif stage == 'featureChoice':
        first = state['decisions']['mix']['selection']
        check(mask == first['mask'])
        previous = digest(state['decisions']['mix'])
        validate(scores, ['mix'] if first['outcome'] == 'run' else [])
        chosen, groups = feature_choice(first, scores.get('mix'))
        info = dict(chosen=chosen, selected_score=scores.get(chosen) or first['scores'][chosen])
    elif stage == 'bTune':
        chosen = results['featureChoice']['selection']
        source.append('featureChoice')
        check(mask == chosen['mask'])
        eligible, tuning = tuning_choice(chosen['selected_score'], scores, state['tier'])
        groups = chosen['groups']
        info = dict(chosen=chosen['chosen'], tuning=tuning, ranked=eligible)
    else:
        raise ValueError('unknown B4 stage')
    for cfg in scores:
        source.extend(f'{cfg}.development.{direction}.42' for direction in ('in', 'out'))
    return dict(stage=stage, scores=scores, mask=mask, science=state['code'],
                route=state['b_route'], tier=state['tier'], groups=groups, uses_road='F4' in groups,
                previous=previous, inputs={k:digest(results[k]) for k in sorted(source)}, **info)


def checked(state, stage, supplied, outcome=None):
    try:
        expected = selection(state, stage, supplied['scores'], supplied['mask'], outcome=outcome)
        return digest(expected) == digest(supplied)
    except (KeyError, TypeError, AttributeError, IndexError, ValueError, OverflowError):
        return False


def dynamic_stage(key, row):
    cfg = row.get('cfg')
    if cfg == 'mix':
        return 'mix'
    if cfg in TUNES:
        return 'featureChoice'
    if cfg in ('Xcheck', 'Xsubmit') or key in POST_X:
        return 'bTune'
    return None


def features(state, key, row):
    """Only model users need a current road lease, unlike score aggregation."""
    stage = dynamic_stage(key, row)
    cfg = row.get('cfg')
    if not stage:
        if row.get('pool') != 'tree':
            return None
        check(cfg in ('F0', 'gapcheck', *SINGLES))
        groups = ('F0+F1' if cfg == 'gapcheck' else cfg).split('+')
        return dict(groups=groups, uses_road='F4' in groups, tuning='default')
    parent = (state['decisions']['mix'] if stage == 'mix' else state['results'][stage])
    choice = parent['selection']
    check(checked(state, stage, choice, parent.get('outcome')))
    groups = choice['groups']
    check(stage != 'mix' or (choice['outcome'] == 'run' and len(groups) == 3))
    return dict(groups=groups, uses_road='F4' in groups, parent=stage,
                proof=digest(parent), mask=choice['mask'],
                tuning=cfg if cfg in TUNES else choice.get('tuning', 'default'))
