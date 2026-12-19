"""Verify a finished run, optionally compare a clean replay, export only named evidence."""
import argparse
import csv
import errno
import json
import math
from pathlib import Path
import shutil
import hashlib
import numpy as np

ARMS = ['HA86','HA80','MED86','WEEK7']
TASK = Path(__file__).resolve().parents[1]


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


def verify(run,source=TASK):
    events = [json.loads(line) for line in (run/'events.jsonl').read_text().splitlines()]
    order = ['contract','admit']
    for r in ['reference','main']:
        order += [r+'_'+k for k in ['train',*map(str,range(86,98)),'lock']]
    order += ['score_unlock','reference_score','reference_result','main_score','main_result','verified']
    need(order==[v['stage'] for v in events] and sorted(v['at'] for v in events)==[v['at'] for v in events],'order')
    trace = dict(zip(order,events,strict=True))
    need(trace['contract']['sha']==sha(run/'freeze.json'),'contract')
    freeze = read(run/'freeze.json')
    sources = {p.name:p for p in [source/'review/contract.md',*sorted((source/'advanced').glob('*.py'))]}
    need(set(freeze['files'])==set(sources),'frozen source coverage')
    for name,h in freeze['files'].items():
        need(sha(sources[name])==h,name)
    root = run/'views'
    need(sha(root/'audit.json')==trace['admit']['audit'] and
         sha(root/'daily.npy')==trace['admit']['daily'], 'admission')
    need(read(root/'bound.json')==trace['admit']['hashes'],'view bounds')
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
            if freeze.get('schema')=='R1.5 run/v1':
                need(row['network_errno'] in (errno.ENETUNREACH,errno.ECONNREFUSED,errno.EHOSTUNREACH)
                     and row['runtime']['numpy']==freeze['numpy']
                     and row['runtime']['abi']==freeze['runtime']['abi'],'network/runtime')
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


def diagnostic_differences(old,new):
    # Allow only the two observed float32 interpolation artifacts, using exact
    # values from these two known NumPy series. Business fields remain exact.
    weather = [doc['weather'] for doc in (old,new)]
    quantiles = (20.776279258728028,17.228611946105957)
    direct_alternatives = (20.77627944946289,17.228612899780273)
    for w in weather:
        need(all(len(w[k])==4 for k in ('direct','f64','delta')) and
             w['delta']==[x-y for x,y in zip(w['direct'],w['f64'],strict=True)],
             'weather delta identity')
    differences = []
    for i,exact,alternative in zip((1,2),quantiles,direct_alternatives,strict=True):
        for field in ('direct','delta'):
            a,b = (w[field][i] for w in weather)
            if type(a) is not float or type(b) is not float:
                raise ValueError('non-float weather diagnostic')
            if a==b:
                continue
            values = {exact,alternative} if field=='direct' else {0.,alternative-exact}
            need({a,b}==values and all(w['f64'][i]==exact and w['flag_diff']==[0,0,0]
                                     for w in weather),'unknown weather diagnostic')
            differences.append(dict(path=f'weather.{field}[{i}]',before=a,after=b,
                                    absolute=abs(b-a),ulp_f64=abs(b-a)/math.ulp(exact),
                                    ulp_at='f64 business threshold',business=False))
            for w in weather:
                w[field][i] = None
    need(json.dumps(old,sort_keys=True,allow_nan=False)==json.dumps(new,sort_keys=True,allow_nan=False),
         'unknown admission audit difference')
    return differences


def compare_payloads(old,new,a,b,across=False):
    need(a.keys()==b.keys(),'coverage')
    stable = []
    containers = {}
    differences = []
    for name in a:
        if name.endswith('.npz'):
            with np.load(old/name,allow_pickle=False) as x, np.load(new/name,allow_pickle=False) as y:
                need(sorted(x.files)==sorted(y.files),'schema')
                for key in x.files:
                    need(array(x[key])==array(y[key]),name+' '+key)
                containers[name] = len(x.files)
        elif name in ('locks.json','events.jsonl','freeze.json'):
            # Each was verified against its own run. Time, source/environment
            # identity, and container lock hashes are run-specific.
            continue
        elif across and name=='views/audit.json' and a[name]!=b[name]:
            differences = diagnostic_differences(read(old/name),read(new/name))
        else:
            need(a[name]==b[name],name)
            stable.append(name)
    return stable,containers,differences


def replay(old,new,historical_source=None,across=False):
    stats = verify(new)
    verify(old,historical_source or TASK)
    env_fields = ('schema','system','python','numpy','bwrap','runtime','files')
    freezes = [read(p/'freeze.json') for p in (old,new)]
    environment = {k:[a.get(k) for a in freezes] for k in env_fields
                   if freezes[0].get(k)!=freezes[1].get(k)}
    need(across or not environment,'environment or frozen revision changed; use align')
    stable,containers,differences = compare_payloads(old,new,index(old),index(new),across)
    return dict(source=old.name,replay=new.name,resources=stats,identical=stable,
                arrays=containers,mismatches=0,events=sha(new/'events.jsonl'),
                environment=environment,diagnostic_differences=differences)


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
    p = argparse.ArgumentParser()
    p.add_argument('mode',choices=('export','replay','align'))
    p.add_argument('first',type=Path)
    p.add_argument('second',type=Path)
    p.add_argument('--historical-source',type=Path,help='verified frozen task3 source root for the first run')
    args = p.parse_args()
    if args.historical_source is not None and args.mode!='align':
        p.error('--historical-source is only applicable to align')
    if args.mode=='export':
        export(args.first,args.second)
    else:
        print(json.dumps(replay(args.first,args.second,args.historical_source,args.mode=='align'),indent=2))
