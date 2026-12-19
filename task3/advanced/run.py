"""Offline R1 coordinator. Custody, training, one-day prediction and scoring are separate processes."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import resource
import socket
import subprocess
import sys
import sysconfig
import tempfile
import time
from datetime import datetime, timezone

import numpy as np

HERE = Path(__file__).resolve().parent
CONTRACT = HERE.parent/'review/contract.md'
LOCK = '998f9e34c1578dff30ca93557b00cbf88b8fbb6c6e487bd554e515d888b2a589'
ROUTES = ('reference','main')
ARMS = ('HA86','HA80','MED86','WEEK7')
SYSTEM_PYTHON = Path('/usr/bin/python3')
BWRAP = Path('/usr/bin/bwrap')


def require(ok, name):
    if not ok:
        raise ValueError(name)


def sha(p):
    with p.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()


def put(path,obj):
    with path.open('x') as f:
        json.dump(obj,f,allow_nan=False,ensure_ascii=False,sort_keys=True,indent=2)
        f.write('\n')
    path.chmod(0o400)


def digest(a):
    return [list(a.shape),a.dtype.str,hashlib.sha256(a.tobytes('C')).hexdigest()]


def load(p):
    with np.load(p,allow_pickle=False) as z:
        return dict(z)


def snapshot():
    return {p.name:sha(p) for p in [CONTRACT,*sorted(HERE.glob('*.py'))]}


def size(p):
    entries = [v.stat() for v in p.rglob('*') if not v.is_symlink()]
    return [sum(s.st_size for s in entries),sum(s.st_blocks*512 for s in entries)]


def now():
    return datetime.now(timezone.utc).isoformat()


def worker_environment():
    # Use the interpreter inside the read-only /usr mount. A wheel for a
    # different interpreter ABI may import under the coordinator only.
    require(SYSTEM_PYTHON.resolve().is_relative_to('/usr') and BWRAP.resolve().is_relative_to('/usr'),
            'sandbox runtime outside /usr')
    abi = subprocess.check_output(
        [SYSTEM_PYTHON,'-ISB','-c','import sysconfig; print(sysconfig.get_config_var("SOABI"))'],
        text=True).strip()
    require(abi==sysconfig.get_config_var('SOABI'),f'sandbox Python ABI mismatch: {abi}')
    numpy_dir = Path(np.__file__).resolve().parent
    libs = numpy_dir.parent/'numpy.libs'
    require(numpy_dir.is_dir() and libs.is_dir(),'select a compatible NumPy wheel with numpy.libs')
    provenance = dict(abi=abi,python_sha256=sha(SYSTEM_PYTHON),bwrap_sha256=sha(BWRAP))
    return numpy_dir,libs,provenance


def launch(stage,role,script,inputs):
    # Empty output directory; private working file overlaid read-only.
    with tempfile.TemporaryDirectory(dir=stage) as t:
        tmp = Path(t)
        job = tmp/'job'
        job.mkdir()
        (job/'link').symlink_to('../teacher.zip')
        (tmp/'teacher.zip').write_bytes(b'forbidden surrogate')
        (tmp/'truth.npz').write_bytes(b'forbidden sibling')
        src = tmp/'input'
        with src.open('xb') as stream:
            np.savez_compressed(stream,**inputs)
        src.chmod(0o400)
        numpy_dir,libs,runtime = worker_environment()
        cmd = [BWRAP,'--unshare-all','--die-with-parent','--new-session','--clearenv',
               '--setenv','OPENBLAS_NUM_THREADS','1','--setenv','LC_ALL','C.UTF-8',
               '--ro-bind','/usr','/usr','--symlink','usr/lib','/lib','--symlink','usr/lib64','/lib64',
               '--ro-bind',str(numpy_dir),'/deps/numpy',
               '--ro-bind',str(libs),'/deps/numpy.libs',
               '--ro-bind',str(HERE/'worker.py'),'/worker.py','--ro-bind',str(script),'/role.py',
               '--bind',str(job),'/job','--ro-bind',str(src),'/job/in.npz','--chdir','/job',
               '--',SYSTEM_PYTHON,'-ISB','/worker.py',role]
        # A loopback-only listener is reachable outside the namespace. The
        # worker must fail to reach it from inside, even on an offline host.
        with socket.socket() as listener:
            listener.bind(('127.0.0.1',0))
            listener.listen()
            port = str(listener.getsockname()[1])
            result = subprocess.run([*cmd,port],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,text=True,
                                    env={'PATH':'/usr/bin','R1_FORBIDDEN':'surrogate'},check=True)
        audit = json.loads(result.stdout)
        require(any(p=='/job/in.npz' and m=='r' for p,m in audit['opens']), 'read trace')
        require(audit['runtime']['abi']==runtime['abi'] and audit['runtime']['numpy']==np.__version__,
                'loaded sandbox runtime mismatch')
        output = load(job/'out.npz')
        file = job/'report.json'
        report = json.loads(file.read_text()) if file.exists() else None
        audit.update(input_sha=sha(src),disk=size(tmp),role=role,
                     fields={k:digest(a) for k,a in inputs.items()},
                     outputs={k:digest(a) for k,a in output.items()})
    return output,report,audit


def check_view(path,expected):
    require(not path.is_symlink() and sha(path)==expected,'view changed')


def bind_score_locks(run,locks):
    require(set(locks)==set(ROUTES),'both routes must be locked before scoring')
    for route in ROUTES:
        check_view(run/(route+'.npz'),locks[route])
    put(run/'locks.json',locks)


def execute(root,run,only_seal=False):
    start = time.monotonic()
    require(sha(CONTRACT)==LOCK and sys.byteorder=='little','contract/platform')
    require(not run.is_relative_to(root) and not run.is_relative_to(HERE.parents[1]),'private output required')
    run.mkdir(mode=0o700)
    version = snapshot()
    _,_,runtime = worker_environment()
    record = dict(schema='R1.5 run/v1',run=run.name,start=now(),files=version,system=platform.release(),
                  python=platform.python_version(),numpy=np.__version__,runtime=runtime,
                  bwrap=subprocess.check_output([BWRAP,'--version'],text=True).strip())
    put(run/'freeze.json',record)
    def event(label,**info):
        require(snapshot()==version,'version changed')
        with (run/'events.jsonl').open('a') as f:
            print(json.dumps(dict(at=now(),stage=label,**info),allow_nan=False),file=f)
    event('contract',sha=sha(run/'freeze.json'))
    views = run/'views'
    subprocess.run([sys.executable,'-IB',HERE/'seal.py',root,views],check=True)
    view_hashes = json.loads((views/'bound.json').read_text())
    require(len(view_hashes)==28, 'view count')
    event('admit',hashes=view_hashes,audit=sha(views/'audit.json'),daily=sha(views/'daily.npy'))
    if only_seal:
        return
    def call(route,key,**locks):
        name = route+'_'+key
        path = views/(name+'.npz')
        check_view(path,view_hashes[name])
        role = key if key in ('train','score') else 'predict'
        x = load(path)
        require(not set(x)&locks.keys(),'field overwrite')
        out,report,audit = launch(run,role,HERE/(route+'.py'),dict(**x,**locks))
        require(max(audit['disk'])<=64*2**20,'disk')
        event(name,parent=view_hashes[name],**audit)
        return out,report

    locks = {}
    for route in ROUTES:
        train,quality = call(route,'train')
        if quality:
            put(run/'support.json',quality)
        batch = []
        for d in range(86,98):
            out,_ = call(route,str(d),**train)
            require(np.all(out['keys'][...,0]==d) and np.all(out['source']==d-7),'history')
            require(not out['fallback'].any() and np.isfinite(out['pred']).all() and
                    (out['pred']>=0).all(), 'unexpected missing or invalid raw prediction')
            batch.append(out)
        arrays = {k:np.stack([row[k] for row in batch]) for k in batch[0]}
        path = run/(route+'.npz')
        np.savez_compressed(path,**arrays,**train)
        path.chmod(0o400)
        locks[route] = sha(path)
        event(route+'_lock',raw=locks[route],arms={a:digest(arrays['pred'][:,i]) for i,a in enumerate(ARMS)})
    bind_score_locks(run,locks)
    event('score_unlock',locks=sha(run/'locks.json'))
    for route in ROUTES:
        path = run/(route+'.npz')
        require(sha(path)==locks[route],'prediction lock')
        prediction = load(path)
        out,report = call(route,'score',keys=prediction['keys'],pred=prediction['pred'])
        put(run/(route+'.json'),report)
        target = run/(route+'_target.npz')
        np.savez_compressed(target,**out)
        target.chmod(0o400)
        event(route+'_result',table=sha(run/(route+'.json')),target=sha(target))
    subprocess.run([sys.executable,'-IB',HERE/'compare.py',run],check=True)
    event('verified',seconds=time.monotonic()-start,process_kib=resource.getrusage(0).ru_maxrss,
          max_child_kib=resource.getrusage(-1).ru_maxrss, retained=size(run))
    print(run.name,'verified')


if __name__=='__main__':
    p = argparse.ArgumentParser()
    p.add_argument('input_root',type=Path)
    p.add_argument('private_new_directory',type=Path)
    p.add_argument('--seal-only',action='store_true')
    args = p.parse_args()
    os.umask(0o077)
    execute(args.input_root.resolve(),args.private_new_directory.resolve(),args.seal_only)
