"""Public verification from the repository or the extracted review, no private inputs."""
import argparse
import csv
from datetime import date, timedelta
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import sys

BASE = Path(__file__).resolve().parents[1]
E = BASE/'evidence'
F = E/'full'
ARMS = ['HA86','HA80','MED86','WEEK7']
EPS = 1e-9
PIN = BASE/'review/r15_manifest.json'
FROZEN_R1 = '9a7ff4132e399c3b8879c6b7908ef3bf09d7cfa8'


def require(ok,key):
    if not ok:
        raise ValueError(key)


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def read(p):
    return json.loads(p.read_text())


def same(got,want,context):
    require(canonical(got)==canonical(want),context)


def canonical(obj):
    return json.dumps(obj,sort_keys=True,allow_nan=False).encode()


def check_examples(got,saved,historical=False):
    saved.pop('sandbox',None)
    binding = saved['values only']
    expected = dict(schema='R1.5 exact/v1',kind='mismatch',key='binding',first=[0]*5,count=768)
    if historical:
        # Precisely the recorded second-audit representation, confined to the
        # exact archived test. No normalization of arbitrary failure text.
        legacy = 'binding mismatch at (np.int64(0), np.int64(0), np.int64(0), np.int64(0), np.int64(0)), count 768'
        if got.get('values only',{}).get('reason')==legacy:
            binding['reason'] = legacy
    else:
        binding['error'] = expected
    same(got,saved,'advanced/test_cases.py')


def paths_check(base,paths):
    for path,digest in paths.items():
        p = base/path
        require(p.resolve().is_relative_to(base) and p.is_file() and not p.is_symlink()
                and sha(p)==digest,path)


def verify_version(base,historical,manifest):
    require(manifest['schema']=='R1.5 public source/v1' and manifest['frozen_r1']==FROZEN_R1,'manifest identity')
    r1 = manifest['historical']
    require(len(r1)==36,'R1 source coverage')
    changed = manifest['candidate']
    if historical:
        require({str(p.relative_to(base)) for p in base.rglob('*') if p.is_file()}==set(r1),
                'use the untouched 36-file historical task3 snapshot')
        paths_check(base,r1)
    else:
        expected = {str(p.relative_to(base)) for name in ('advanced','schedule')
                    for p in (base/name).glob('*.py')}
        require(expected<=changed.keys(),'candidate executable coverage')
        paths_check(base,changed)
        paths_check(base,{k:d for k,d in r1.items() if k.startswith('evidence/')})


def checks(historical,manifest):
    for source,params,receipt in [('advanced/test_cases.py',[],'cases'),
                                  ('advanced/reference.py',['selftest'],'reference_cases'),
                                  ('schedule/check.py',[],'schedule')]:
        got = json.loads(subprocess.check_output([sys.executable,'-B',BASE/source,*params]))
        saved = read(E/(receipt+'.json'))
        if receipt=='cases':
            check_examples(got,saved,historical)
        elif receipt=='schedule' and not historical:
            require(hashlib.sha256(canonical(got)).hexdigest()==manifest['candidate_schedule_sha256'],
                    'candidate static schedule receipt')
            # The versioned receipt binds the candidate source and line
            # locations. All other static results must agree with R1.
            for result in (got,saved):
                result.pop('code_sha256')
                for row in result['cases']:
                    row.pop('location')
            same(got,saved,source)
        else:
            same(got,saved,source)
    schedule = read(E/'schedule.json')
    require(all(row['actual']==row['expected'] and not row['exit_code'] for row in schedule['cases']),'static')
    require({f'S{i:02}' for i in range(1,11)}<={row['group'] for row in schedule['cases']},'Sxx')
    for tier,total in zip(('floor','recommended','extended'),(55,103,121)):
        routes = schedule['plans'][tier]
        for route,details in routes.items():
            done = set()
            for node in details['order']:
                require(node not in done and set(details['rows'][node]['needs'])<=done,node)
                done.add(node)
            require(done==details['rows'].keys(),route)
            count = sum('pool' in row for row in details['rows'].values())
            require(count==details['budget']['total'] and (route!='full' or count==total),tier)
    freeze = read(F/'freeze.json')
    for name,digest in freeze['files'].items():
        old_path = ('advanced/' if name.endswith('.py') else 'review/')+name
        require(manifest['historical'][old_path]==digest,name)
    events = [json.loads(s) for s in (F/'events.jsonl').read_text().splitlines()]
    steps = {r['stage']:i for i,r in enumerate(events)}
    require(len(steps)==len(events) and steps['contract']<steps['admit'] and
            max(steps[k+'_lock'] for k in ['main','reference']) < steps['score_unlock'] <
            steps['reference_score'] < steps['reference_result'] < steps['main_score'] < steps['verified'],'order')
    for e in events:
        if 'role' in e:
            require(e['read_only'] and len(e['absent'])==7 and
                    events[1]['hashes'][e['stage']]==e['parent'],e['stage'])
            if e['role']!='score':
                require(not {'weather','flags','y'}&e['fields'].keys(),'fields')
    index = read(F/'private_index.json')
    for name,item in index.items():
        p = F/Path(name).name
        if p.exists() and name!='scores.csv':
            require(sha(p)==item['sha256'],name)
    require(read(E/'replay.json')['mismatches']==0,'replay')
    return len(schedule['cases'])


def tables():
    with (F/'registry.csv').open() as f:
        rows = list(csv.DictReader(f))
    require(len(rows)==1224,'registry size')
    def clock(s):
        return f'{6+s//2:02}:{30*(s%2):02}'
    for i,row in enumerate(rows):
        d,j = divmod(i,102)
        e,h = divmod(j,6)
        day = date(2017,7,26)+timedelta(days=d)
        require(list(row.values())==list(map(str,[day,86+d,e+12,clock(12+e),h+1,clock(12+e+h),
                                               clock(13+e+h),day-timedelta(days=7)])),i)
    require(len({(r['date'],r['start']) for r in rows})==264,'target dates')
    scores = {a:{} for a in ARMS}
    with (F/'scores.csv').open() as f:
        for row in csv.DictReader(f):
            a,k = row['arm'],row['group']
            require(k not in scores[a] and row['M2_version']=='R1.1',k)
            x = {j:float(v) for j,v in list(row.items())[3:] if v!='WITHHELD'}
            require(('zeros' not in x)==k.startswith('s') and all(math.isfinite(v) for v in x.values()),k)
            require(x['n']>0 and x['truth']>0 and x['negative']==0,k)
            for field,v in [('MAE',x['absolute']/x['n']),('RMSE',math.sqrt(x['squared']/x['n'])),
                            ('WMAPE',x['absolute']/x['truth'])]:
                require(x[field]==v,k+field)
            scores[a][k] = x
    anchor = scores['HA86']
    effects = read(F/'effects.json')
    comp = read(F/'comparison.json')
    selected = []
    for a,t in scores.items():
        require(len(t)==637 and t.keys()==anchor.keys(),a)
        for k,row in t.items():
            require(all(row.get(f)==anchor[k].get(f) for f in ('n','truth','zeros')),k)
        for prefix,n in zip('hdeso',[6,12,17,302,204]):
            parts = [r for k,r in t.items() if k.startswith(prefix) and k[1].isdigit()]
            require(len(parts)==n,prefix)
            for f in ['n','truth','absolute','squared','signed']:
                total = math.fsum(r[f] for r in parts)
                require(math.isclose(total,t['all'][f],rel_tol=2e-14,abs_tol=1e-9),f)
        def deltas(p=''):
            return [anchor[p+k][v]-t[p+k][v] for k,v in [('all','MAE'),('all','RMSE'),
                    ('normal','MAE'),('extreme','MAE'),('rest','MAE'),('h6','MAE')]]
        full = deltas()
        require(full==effects[a]['full'],a)
        for mode,width in [('drop',1),('week',7)]:
            for i in range(13-width):
                p = f'{mode}{86+i}/'
                require(deltas(p)==effects[a][mode][i],p)
                for f in ['n','truth','absolute','squared','signed']:
                    v = math.fsum(t[f'd{j}'][f] for j in range(86,98) if not 86+i<=j<86+i+width)
                    require(math.isclose(t[p+'all'][f],v,rel_tol=2e-14,abs_tol=1e-9),p+f)
        if (a in ARMS[2:] and full[0]>EPS and min(full[1:])>=-EPS and
                min(d[0] for d in effects[a]['drop'])>EPS):
            selected.append(a)
    choices = ['HA86',*selected]
    best = min(scores[a]['all']['MAE'] for a in choices)
    choice = next(a for a in choices if scores[a]['all']['MAE']-best<=EPS)
    require(comp['eligible']==selected and comp['choice']==choice,'choice')
    return choice


def references():
    for p in BASE.rglob('*.md'):
        for link in re.findall(r'\]\(([^)]+)\)',p.read_text()):
            if not link.startswith('https://'):
                dest = (p.parent/link.split('#')[0]).resolve()
                require(dest.is_relative_to(BASE) and dest.exists(),link)
    for file,ids in [('acceptance.csv',[f'R{i:02}' for i in range(1,39)]),
                     ('issues.csv',[f'{i:02}' for i in range(1,15)]+[f'N{i:02}' for i in range(1,17)])]:
        with (BASE/'review'/file).open() as f:
            rows = list(csv.DictReader(f))
        require([r['id'] for r in rows]==ids,file)
        for r in rows:
            require(all(r.values()),r['id'])
            for name in r['evidence'].split('|'):
                require((BASE/name).is_file(),name)


if __name__=='__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--historical',type=Path,help='path to an untouched fixed R1 task3 snapshot')
    args = p.parse_args()
    manifest = read(PIN)
    historical = args.historical is not None
    if historical:
        BASE = args.historical.resolve()
        E = BASE/'evidence'
        F = E/'full'
    verify_version(BASE,historical,manifest)
    n = checks(historical,manifest)
    if not historical:
        ledger = json.loads(subprocess.check_output([sys.executable,'-B',BASE/'schedule/test_ledger.py']))
        require(ledger['count']>0 and ledger['count']==len(ledger['rows']),'dynamic ledger')
    choice = tables()
    references()
    print(json.dumps(dict(offline=True,static=n,aggregates=4*637,registry=1224,
                          choice=choice,issues=30,acceptance=38,receipt='R1' if historical else 'R1.5')))
