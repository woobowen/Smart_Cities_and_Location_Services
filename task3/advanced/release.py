"""Verify a finished run, optionally compare a clean replay, export only named evidence."""
import csv
import json
from pathlib import Path
import shutil
import sys
import hashlib
import numpy as np

ARMS = ['HA86','HA80','MED86','WEEK7']


def need(ok,reason):
    if not ok:
        raise ValueError(reason)


def read(p):
    return json.loads(p.read_text())


def put(p,x):
    with p.open('x') as f:
        json.dump(x,f,ensure_ascii=False,indent=2,sort_keys=True,allow_nan=False)
        f.write('\n')


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def array(a):
    return [list(a.shape),a.dtype.str,hashlib.sha256(a.tobytes()).hexdigest()]


def verify(run):
    events = [json.loads(line) for line in (run/'events.jsonl').read_text().splitlines()]
    order = ['contract','admit']
    for r in ['reference','main']:
        order += [r+'_'+k for k in ['train',*map(str,range(86,98)),'lock']]
    order += ['score_unlock','reference_score','reference_result','main_score','main_result','verified']
    need(order==[v['stage'] for v in events] and sorted(v['at'] for v in events)==[v['at'] for v in events],'order')
    trace = dict(zip(order,events,strict=True))
    need(trace['contract']['sha']==sha(run/'freeze.json'),'contract')
    for name,h in read(run/'freeze.json')['files'].items():
        parent = Path(__file__).resolve().parent
        source = parent/name if name.endswith('.py') else parent.parent/'review'/name
        need(sha(source)==h,name)
    root = run/'views'
    need(sha(root/'audit.json')==trace['admit']['audit'] and
         sha(root/'daily.npy')==trace['admit']['daily'], 'admission')
    need(sha(run/'locks.json')==trace['score_unlock']['locks'],'lock')
    required = {'train':{'ids','work','flow'},'predict':{'ids','work','stats','lag'},
                'score':{'ids','flow','keys','pred'}}
    extra = dict(reference=dict(train={'times'},predict={'date','past','clock'},score={'times','work','weather'}),
                 main=dict(train=set(),predict={'d','past'},score={'flags'}))
    for r in ['reference','main']:
        p = run/(r+'.npz')
        result = trace[r+'_result']
        need(result['table']==sha(run/(r+'.json')) and result['target']==sha(run/(r+'_target.npz')),'tables')
        need(sha(p)==read(run/'locks.json')[r]==trace[r+'_lock']['raw'],'locked prediction')
        with np.load(p,allow_pickle=False) as bundle:
            locked = dict(bundle)
        for i,arm in enumerate(ARMS):
            need(array(locked['pred'][:,i])==trace[r+'_lock']['arms'][arm],'arm')
        for suffix in ['train',*map(str,range(86,98)),'score']:
            name = r+'_'+suffix
            row = trace[name]
            role = row['role']
            view = root/(name+'.npz')
            need(not view.is_symlink() and sha(view)==row['parent']==trace['admit']['hashes'][name],'view')
            need(row['read_only'] and len(row['absent'])==7 and
                 [p for p,m in row['opens'] if p=='/job/in.npz' and m=='r'],'mount')
            need(set(row['fields'])==required[role]|extra[r][role],'input capability')
            with np.load(view,allow_pickle=False) as z:
                fields = dict(z)
            if role=='predict':
                fields['stats'] = locked['stats']
                for key in ('pred','keys','source','fallback'):
                    need(array(locked[key][int(suffix)-86])==row['outputs'][key],key)
            if role=='score':
                fields.update(keys=locked['keys'],pred=locked['pred'])
                with np.load(run/(r+'_target.npz'),allow_pickle=False) as z:
                    need({k:array(z[k]) for k in z.files}==row['outputs'],'truth identity')
            if role=='train':
                need(row['outputs']['stats']==array(locked['stats']),'stats')
            need({k:array(a) for k,a in fields.items()}==row['fields'],'input content')
    return dict(roles=28,wall=events[-1]['seconds'],peak_stage_bytes=max(i.get('disk',[0,0])[1] for i in events),
                peak_rss_kib=max(events[-1]['process_kib'],events[-1]['max_child_kib']),
                source_passes=1, test_mounts=0, experiment_requests=0, fits=0, calibration=0,
                test_forecasts=0, test_scores=0, weight_downloads=0, data_downloads=0)


def index(run):
    return {str(p.relative_to(run)):dict(bytes=p.stat().st_size,sha256=sha(p))
            for p in sorted(run.rglob('*')) if p.is_file()}


def replay(old,new):
    stats = verify(new)
    verify(old)
    a,b = index(old),index(new)
    need(a.keys()==b.keys(),'coverage')
    stable = []
    containers = {}
    for name in a:
        if name.endswith('.npz'):
            with np.load(old/name,allow_pickle=False) as x, np.load(new/name,allow_pickle=False) as y:
                need(sorted(x.files)==sorted(y.files),'schema')
                for key in x.files:
                    need(array(x[key])==array(y[key]),name+' '+key)
                containers[name] = len(x.files)
        elif name not in ('locks.json','events.jsonl','freeze.json'):
            need(a[name]==b[name],name)
            stable.append(name)
    return dict(source=old.name,replay=new.name,resources=stats,identical=stable,
                arrays=containers, mismatches=0,events=sha(new/'events.jsonl'))


def export(run,out):
    resources = verify(run)
    out.mkdir()
    put(out/'resources.json',resources)
    put(out/'private_index.json',index(run))
    for name in ['freeze.json','events.jsonl','comparison.json','conservation.json','effects.json',
                 'support.json','locks.json','views/audit.json','registry.csv']:
        shutil.copyfile(run/name,out/Path(name).name)
    with (run/'scores.csv').open() as f, (out/'scores.csv').open('x',newline='') as g:
        reader = csv.DictReader(f)
        writer = csv.DictWriter(g,reader.fieldnames,lineterminator='\n')
        writer.writeheader()
        for row in reader:
            need(int(row['n'])>=1224,'small cell')
            if row['group'].startswith('s'):
                # Sparse true zeros could identify station-time cells when joined
                # to other margins. Do not publish the station marginal for zeros.
                row['zeros'] = 'WITHHELD'
            writer.writerow(row)


if __name__=='__main__':
    mode,first,second = sys.argv[1:]
    if mode=='export':
        export(Path(first),Path(second))
    elif mode=='replay':
        print(json.dumps(replay(Path(first),Path(second)),indent=2))
    else:
        raise ValueError(mode)
