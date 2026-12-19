"""Run inside the mount and network namespace. Record Python opens, not syscalls."""
import os
import sys

sys.path.insert(0,'/deps')
import numpy as np
import runpy
import json

trace = []
def audit(event,args):
    if event == 'open' and isinstance(args[0],(str,bytes)):
        name = os.path.abspath(os.fsdecode(args[0]))
        if not name.startswith(('/usr/','/deps/','/lib/')):
            trace.append([name,str(args[1])])


sys.addaudithook(audit)
denied = []
for file in ['/sealed/teacher.zip','/runs/predictions.npz','/train.py','/home/private/test.npy',
             '../truth.npz','/job/link','/proc/1/root/home/private/test.npy']:
    try:
        with open(file,'rb'):
            raise RuntimeError('unexpected mount')
    except FileNotFoundError:
        denied.append(file)
try:
    with open('in.npz','r+b'):
        raise RuntimeError('writable input')
except OSError as e:
    if e.errno not in (13,30) or not os.statvfs('in.npz').f_flag & os.ST_RDONLY:
        raise
if 'R1_FORBIDDEN' in os.environ:
    raise RuntimeError('host environment')
sys.argv[0] = '/role.py'
runpy.run_path('/role.py',run_name='__main__')
print(json.dumps(dict(absent=denied,read_only=True,opens=trace)))
