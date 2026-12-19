"""Synthetic public regressions for exact comparison, locking and receipt integrity."""
import copy
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import numpy as np

import check

sys.path.insert(0,str(check.BASE/'advanced'))
import compare
import main
import release
import run


def rejected(cases,label,operation,reason):
    try:
        operation()
    except ValueError as e:
        if str(e)!=reason:
            raise
        cases[label] = {'expected':'rejection','actual':'rejection','reason':reason}
    else:
        raise AssertionError(label)


def require(condition):
    if not condition:
        raise AssertionError('synthetic regression changed')


def tests():
    rows = {}
    a = np.zeros((2,3,4),dtype='<i8')
    b = a.copy()
    b[0,2,3] = 7
    b[1,0,0] = -3
    try:
        compare.exact(a,b,'key-4D')
    except compare.ExactError as e:
        expected = dict(schema='R1.5 exact/v1',kind='mismatch',key='key-4D',first=[0,2,3],count=2)
        check.same(e.detail,expected,'mismatch details')
        require(all(type(x) is int for x in [e.detail['count'],*e.detail['first']]))
        require(str(e)=='key-4D mismatch at (0, 2, 3), count 2')
        rows['T22'] = e.detail
    else:
        raise AssertionError('nonzero coordinate accepted')
    require(compare.exact(a,a.copy(),'ok')['mismatch']==0)
    old = check.read(check.E/'cases.json')
    cases = json.loads(subprocess.check_output([sys.executable,'-B',check.BASE/'advanced/test_cases.py']))
    check.check_examples(cases,copy.deepcopy(old))
    for label,k,v in [('count','count',767),('count_type','count',768.0),('first','first',[0,0,0,0,1]),
                      ('kind','kind','schema'),('key','key','other')]:
        bad = copy.deepcopy(cases)
        bad['values only']['error'][k] = v
        rejected(rows,'T23.'+label,lambda:check.check_examples(bad,copy.deepcopy(old)),'advanced/test_cases.py')
    bad = copy.deepcopy(cases)
    bad['values only'] = dict(expected='accept',actual='accept',detail=True)
    rejected(rows,'T23.accept',lambda:check.check_examples(bad,copy.deepcopy(old)),'advanced/test_cases.py')
    for label,bad in [('dtype',a.astype('<f8')),('shape',a.reshape(3,2,4))]:
        try:
            compare.exact(a,bad,'registry')
        except compare.ExactError as e:
            check.same(e.detail,dict(schema='R1.5 exact/v1',kind='schema',key='registry',
                expected=dict(dtype=a.dtype.str,shape=list(a.shape)),
                actual=dict(dtype=bad.dtype.str,shape=list(bad.shape))),label)
            rows['T24.'+label] = e.detail
        else:
            raise AssertionError(label)
    ids = np.array([14,8],dtype='i8')
    keys = main.registry([86],ids)
    table = np.arange(1*4*17*6*2,dtype=float).reshape(1,4,17,6,2)
    canonical = table.swapaxes(0,1)
    reversed_origins = np.arange(17)[::-1]
    fixed = main.align(keys[:,reversed_origins],table[:,:,reversed_origins],keys)
    require(np.array_equal(fixed,canonical))
    rows['T30.four_key_permutation'] = {'origins':17,'values':table.size,'exact':True}
    try:
        compare.exact(canonical,main.align(keys,table[:,:,reversed_origins],keys),'binding')
    except compare.ExactError as e:
        require(e.detail['count']==768 and e.detail['first']==[0,0,0,0,0])
        rows['T24.key_value_drift'] = e.detail
    else:
        raise AssertionError('values rebound to wrong keys')
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        old_path,new_path = tmp/'old',tmp/'new'
        old_path.mkdir()
        new_path.mkdir()
        data = dict(pred=a,flags=np.ones_like(a,dtype=bool))
        for p in (old_path,new_path):
            np.savez(p/'by_key.npz',**data)
        def replay():
            return release.compare_payloads(old_path,new_path,release.index(old_path),release.index(new_path))
        require(replay()[1]=={'by_key.npz':2})
        for key in data:
            changed = data[key].copy()
            changed.flat[-1] = 0 if key=='flags' else 1
            np.savez(new_path/'by_key.npz',**(data|{key:changed}))
            rejected(rows,'T25.'+key,replay,'by_key.npz '+key)
        shutil.copytree(check.BASE,tmp/'candidate')
        candidate = tmp/'candidate'
        manifest = check.read(check.PIN)
        check.verify_version(candidate,False,manifest)
        script = candidate/'advanced/compare.py'
        # The temporary copy may inherit the source snapshot's read-only mode.
        script.chmod(0o600)
        script.write_bytes(script.read_bytes()+b'\n# changed bytes\n')
        rejected(rows,'T27.frozen_bytes',lambda:check.verify_version(candidate,False,manifest),'advanced/compare.py')
        rejected(rows,'T27.mixed_revision',lambda:check.verify_version(candidate,True,manifest),
                 'use the untouched 36-file historical task3 snapshot')
        (tmp/'reference.npz').write_bytes(b'fixture')
        locks = {'reference':run.sha(tmp/'reference.npz')}
        rejected(rows,'T29.single_lock',lambda:run.bind_score_locks(tmp,locks),
                 'both routes must be locked before scoring')
        require(not (tmp/'locks.json').exists())
        (tmp/'main.npz').write_bytes(b'fixture')
        locks['main'] = run.sha(tmp/'main.npz')
        run.bind_score_locks(tmp,locks)
        check.same(check.read(tmp/'locks.json'),locks,'dual-lock receipt')
        rows['T29.dual_lock'] = {'lock_receipt_written':True,'routes':len(locks)}

    fixed = [1.,20.776279258728028,17.228611946105957,40.]
    expected = {'weather':{'f64':fixed,'direct':fixed.copy(),'delta':[0.]*4,'flag_diff':[0,0,0]}}
    alternate = copy.deepcopy(expected)
    alternate['weather']['direct'][1] = 20.77627944946289
    alternate['weather']['delta'][1] = 20.77627944946289-fixed[1]
    require(len(release.diagnostic_differences(copy.deepcopy(expected),copy.deepcopy(alternate)))==2)
    bad = copy.deepcopy(alternate)
    bad['weather']['delta'][1] = 0.
    rejected(rows,'T26.inconsistent_delta',lambda:release.diagnostic_differences(copy.deepcopy(expected),bad),
             'weather delta identity')
    bad = copy.deepcopy(alternate)
    bad['weather']['flag_diff'][0] = 1
    rejected(rows,'T26.mask_evidence',lambda:release.diagnostic_differences(copy.deepcopy(expected),bad),
             'unknown weather diagnostic')
    return rows


if __name__=='__main__':
    print(json.dumps(tests(),indent=2,ensure_ascii=False,allow_nan=False))
