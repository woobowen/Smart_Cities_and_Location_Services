"""Synthetic CPU contracts. Test substitutions emulate paths, not physical isolation."""
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json

import numpy as np

import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import independent as audit
import ridge
import scoring
import views


@contextmanager
def mounted(files):
    original = np.load

    def mapped(path):
        if str(path).startswith("/predictions/"):
            return files["/predictions"]/Path(path).name
        return files.get(str(path), Path(path))

    def read(path, *args, **kwargs):
        return original(mapped(path), *args, **kwargs)
    with patch.object(np, 'load', read), patch.object(audit, 'Path', mapped), patch.object(scoring, 'Path', mapped):
        yield


def refused(label, fn, reason, evidence):
    try:
        fn()
    except ValueError as error:
        assert reason in str(error), (label, error)
        evidence[label] = str(error)
    else:
        raise AssertionError(label + ' accepted')


def formula():
    # Two constant-output directions and one centered varying column.
    n = 23
    a = np.zeros((n, 66))
    a[:, 0] = np.arange(n) - 11
    a[:, 1:60] = 0.7
    a[:, 60:] = 23.
    a[:, 60] += 4 * a[:, 0]
    count, mean, gram = ridge.moments([a[:13], a[13:21], a[21:]])
    weights, intercept, _, _ = ridge.solve(count, mean, gram)
    expected = np.zeros((60, 6))
    expected[0, 0] = 4 * 1012 / (1012 + 23 * .001)
    assert abs(weights - expected).max() < 1e-10 and np.max(abs(intercept - 23)) < 1e-10
    # An empty same-kind class falls back to the other days, then zero.
    own = np.array([5., 7.])
    assert np.array_equal(ridge.prior(own, 1, own+6, 3, own, 1, 2), [1., 1.])
    assert np.array_equal(ridge.prior(own, 1, own, 1, own, 1, 2), [0., 0.])
    return dict(rows=count, nonzero=float(weights[0, 0]), expected=float(expected[0, 0]))


def comparison():
    def scores(value):
        return dict(all=dict(MAE=value, RMSE=12.), **{k:dict(MAE=value)
              for k in ['normal','extreme','rest','h6',*(f'drop{d}/all' for d in range(86, 98))]})
    # A raw winner can lose a single protection. HA80 is diagnostic only.
    cases = {a:scores(x) for a,x in zip(audit.ARMS,(10., 1., 9., 8., 7.),strict=True)}
    out = {}
    def test(name, expected):
        decision = audit.select(cases)
        audit.compare(scoring.decisions(cases), decision, name)
        outcome = decision['raw'], decision['provisional']
        assert outcome == expected, (name, outcome, expected)
        out[name] = outcome
    test('clear', ('RIDGE','RIDGE'))
    cases['RIDGE']['h6']['MAE'] = 10.1
    test('guard', ('RIDGE','WEEK7'))
    cases['WEEK7']['drop97/all']['MAE'] = 10.
    test('leave_one', ('RIDGE','MED86'))
    cases['MED86']['all']['RMSE'] = 12.1
    test('no_replacement', ('RIDGE','HA86'))
    cases.update(MED86=scores(9.+1.6e-9), WEEK7=scores(9.+.8e-9), RIDGE=scores(9.))
    test('no_chained_tie', ('WEEK7','WEEK7'))
    cases.update(MED86=scores(10.), WEEK7=scores(10.), RIDGE=scores(10.-.5e-9))
    test('tolerance', ('HA86','HA86'))
    cases.update(RIDGE=scores(7.))
    cases['RIDGE']['normal']['MAE'] = None
    assert audit.select(cases)['provisional'] == 'HA86'
    for target in [np.zeros(3), np.zeros(0)]:
        summary = audit.summarize(target, target)
        audit.compare(scoring.metrics(target, target), summary, 'zero')
        assert summary['WMAPE'] is None
    return out


def execute(root):
    product = root/'predictions'
    product.mkdir()
    views.synthetic(root)
    files = {f'/{name}': root/f'{name}.npz' for name in ('train', 'model', 'main', 'base',
             'reference', 'truth', 'independent')}
    files.update({f'/{name}':root/f'{name}.json' for name in ('metrics', 'decision', 'blocks')})
    files['/blocks'].write_text('[[86,87],[95]]')
    files['/predictions'] = product
    negative = {}
    with mounted(files):
        with np.load('/train') as x:
            train = dict(x)
        model, _, summary = ridge.train(train)
        np.savez(files['/model'], **model)
        gradient = audit.train_check()
        assert gradient['rows'] == summary['n'] == 5848
        wrong = model['coef'].copy()
        wrong[1, 0] += .003
        defect = root/'changed.npz'
        np.savez(defect, **(model | dict(coef=wrong)))
        with patch.dict(files, {'/model':defect}):
            refused('corrupted_slope', audit.train_check, 'first-order', negative)
        np.savez(defect, **(model | dict(ha=model['ha']+.01)))
        with patch.dict(files, {'/model':defect}):
            refused('wrong_prior', audit.train_check, 'prior', negative)
        # Repeated station ID and wrong channel order must be rejected.
        for key, bad, reason in [('ids', np.full(4,3), 'station'), ('axes', ['out','in'], 'axis')]:
            np.savez(defect, **(train | {key:bad}))
            with patch.dict(files, {'/train':defect}):
                refused('invalid_'+key, audit.train_check, reason, negative)
        const = train | dict(flow=np.full_like(train['flow'], 11))
        fixed, _, _ = ridge.train(const)
        np.savez(defect, **const)
        np.savez(root/'constant.npz', **fixed)
        with patch.dict(files, {'/train':defect, '/model':root/'constant.npz'}):
            assert audit.train_check()['gradient'] == 0 and not fixed['coef'].any()
        predictions = []
        for day in range(86,98):
            for origin in range(12,29):
                name = f'{day}-{origin}.npz'
                files['/view'], files['/pred'] = root/'history'/name, product/name
                with np.load('/view') as x:
                    view = dict(x)
                    pred = ridge.predict(view, model)
                np.savez(files['/pred'], **pred)
                predictions.append(audit.prediction_check()['max_error'])
        for label, corrupt, reason in [
            ('wrong_slot',dict(slots=view['slots']+1),'cutoff'),
            ('future_field',dict(target=pred['raw']),'fields'),
            ('reordered',dict(ids=view['ids'][::-1]),'station order'),
            ('extra_history',dict(flow=np.repeat(view['flow'], 2, axis=0)),'counts')]:
            np.savez(defect, **(view | corrupt))
            with patch.dict(files, {'/view':defect}):
                refused(label,audit.prediction_check,reason,negative)
        # Predictions computed at the same cutoff are independent of future perturbations.
        extended = np.concatenate([view['flow'], np.zeros_like(view['flow'][:6])])
        extended[12:] += 9999
        assert np.array_equal(ridge.predict(view | dict(flow=extended[:12]), model)['raw'], pred['raw'])
        duplicate = pred['keys'].copy()
        duplicate[0, 1] = duplicate[0, 0]
        for label, corrupt, reason in [
            ('missing',dict(keys=pred['keys'][:-1]),'four-key'),
            ('duplicate',dict(keys=duplicate),'four-key'),
            ('swapped',dict(keys=pred['keys'][::-1]),'four-key'),
            ('not_clipped',dict(pred=pred['pred']+1.),'clipping'),
            ('wrong_raw',dict(raw=pred['raw']+1., pred=np.maximum(pred['raw']+1.,0.)),'residual')]:
            np.savez(defect, **(pred | corrupt))
            with patch.dict(files, {'/pred':defect}):
                refused(label,audit.prediction_check,reason,negative)
        scoring.baseline(root)
        scoring.score(root, False)
        score = audit.score_check()
        changed = audit.read_json('/metrics')
        changed['WEEK7']['week91/h6']['n'] += 1
        bad_json = root/'bad.json'
        bad_json.write_text(json.dumps(changed))
        with patch.dict(files, {'/metrics':bad_json}):
            refused('changed_support', audit.score_check, 'mismatch', negative)
        with np.load('/independent') as x:
            independent = dict(x)
        independent['times'][0, 0] += 1
        np.savez(defect, **independent)
        with patch.dict(files, {'/independent':defect}):
            refused('nanosecond', audit.score_check, 'clock', negative)
    return dict(gradient=gradient, origin_count=len(predictions), max_error=max(predictions),
                scoring=score, rejected=negative)


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('assertions required')
    with TemporaryDirectory(prefix='cpu-observer-') as folder:
        print(json.dumps(dict(domain='synthetic', formula=formula(), comparison=comparison(),
                              recomputation=execute(Path(folder))), allow_nan=False))
