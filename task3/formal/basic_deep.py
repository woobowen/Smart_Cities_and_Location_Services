"""One seed-42 graph forecaster for next-day Shanghai inputs."""
import argparse
import json
import os
from pathlib import Path
import re
import sys
from time import perf_counter

import numpy as np

if __name__ == '__main__' and 'cuda' in sys.argv:
    if not re.fullmatch(r'GPU-[0-9a-fA-F-]{36}', os.environ.get('CUDA_VISIBLE_DEVICES','')):
        raise RuntimeError('provide the checked physical GPU1 UUID before importing Torch')

import torch
from torch import nn

from basic import (DEV, Origin, digest, dump, get_design, get_view, require,
                   save_pred, score, utc)

SEED = 42
WIDTH = 48
MAX_EPOCHS = 60
PATIENCE = 12
BATCH = 2


def representation(origin, mean, std):
    history = np.stack([origin.lag(i) for i in range(7,0,-1)],axis=-2)
    support = np.isfinite(history)
    z = np.where(support,(np.log1p(history)-mean)/std,0)
    r = np.concatenate([z, support],axis=-1).reshape(302,34,28)
    slot = 2*np.pi*np.arange(34)/34
    week = 2*np.pi*origin.day/7
    days = origin.work[origin.day-1]
    clock = np.column_stack([np.sin(slot),np.cos(slot),np.full(34,days),
         np.full(34,np.sin(week)),np.full(34,np.cos(week))])
    return np.concatenate([r,np.broadcast_to(clock,(302,34,5))],-1).transpose(1,0,2).astype('f4')


class GraphModel(nn.Module):
    """Slot-wise shared graph parameters. Node axis is identical in both layers."""
    def __init__(self):
        super().__init__()
        self.self_1 = nn.Linear(33,WIDTH)
        self.graph_1 = nn.Linear(33,WIDTH,bias=False)
        self.self_2 = nn.Linear(WIDTH,WIDTH)
        self.graph_2 = nn.Linear(WIDTH,WIDTH,bias=False)
        self.output = nn.Linear(WIDTH,2)
        self.dropout = nn.Dropout(.1)

    def forward(self, x, weights):
        h = self.dropout(torch.relu(self.self_1(x)+self.graph_1(weights @ x)))
        h = torch.relu(self.self_2(h)+self.graph_2(weights @ h))
        return self.output(h)


def graph_tensor(adjacency, device):
    raw = adjacency.astype('f4')+np.eye(len(adjacency),dtype='f4')
    degree = raw.sum(1)
    return torch.as_tensor(raw/np.sqrt(degree[:,None]*degree[None]),device=device)


def make_x(origins, mean, std, device):
    return torch.as_tensor(np.stack([representation(o,mean,std) for o in origins]),device=device)


def raw_output(p, mean, std):
    z = p.detach().cpu().numpy().astype('f8').transpose(0,2,1,3)
    return np.expm1(z*std+mean)


def viewsave(path, obj):
    tmp = path.with_suffix('.tmp')
    torch.save(obj,tmp)
    tmp.replace(path)


def train(root, device):
    import fcntl
    with (root/'deep.fit.lock').open('a') as guard:
        try:
            fcntl.flock(guard,fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError('B deep fit is already running') from error
        return _train_locked(root,device)


def _train_locked(root, device):
    if (root/'deep.json').exists():
        saved = json.loads((root/'deep.json').read_text())
        require(saved['weight_sha256']==digest(root/'deep.pt') and
                saved['prediction_sha256']==digest(root/'B_DEEP.npz'),'existing deep artifacts')
        return
    if device == 'cuda':
        require(torch.cuda.device_count()==1,'one visible authorized GPU required')
    elif os.environ.get('CUDA_VISIBLE_DEVICES') not in ('','-1'):
        raise RuntimeError('hide CUDA for CPU work')
    device = torch.device(device)
    torch.set_num_threads(2)
    torch.manual_seed(SEED)
    order_rng = torch.Generator().manual_seed(SEED)
    ids, adj, work = get_design(root)
    development = get_view(root/'dev_input.npz',ids,range(1,19))
    train_days = tuple(range(2,12))
    train_rows = np.stack([development[day] for day in train_days])
    train_log = np.log1p(train_rows.astype('f8'))
    mean = train_log.mean((0,1,2))
    std = np.maximum(train_log.std((0,1,2)),1e-6)
    x_fit = make_x([Origin(development,d,work) for d in train_days],mean,std,device)
    y_fit = torch.as_tensor(((train_log-mean)/std).transpose(0,2,1,3),dtype=torch.float32,device=device)
    x_dev = make_x([Origin(development,d,work) for d in DEV],mean,std,device)
    y_dev = np.stack([development[d] for d in DEV])
    graph = graph_tensor(adj,device)
    model = GraphModel().to(device)
    optim = torch.optim.AdamW(model.parameters(),lr=.001,weight_decay=1e-4)
    scheduler = torch.optim.lr_scheduler.ReduceLROnPlateau(optim,mode='min',factor=.5,patience=4)
    signature = {p: digest(root/p) for p in ('design.npz','dev_input.npz')}
    signature.update({p.name:digest(p) for p in (Path(__file__),Path(__file__).with_name('basic.py'))})
    best, epoch_choice, epoch_start, timeline = float('inf'), 0, 1, []
    started = utc()
    state_file = root/'deep.resume.pt'
    elapsed = 0.
    prior_peak = (0,0)
    if state_file.exists():
        r = torch.load(state_file,map_location='cpu',weights_only=True)
        require(r['signature']==signature and r['device']==device.type,'resume signature/device')
        model.load_state_dict(r['state'])
        optim.load_state_dict(r['optimizer'])
        scheduler.load_state_dict(r['scheduler'])
        torch.set_rng_state(r['cpu_rng'])
        order_rng.set_state(r['order_rng'])
        if device.type=='cuda':
            torch.cuda.set_rng_state(r['cuda_rng'])
        best, epoch_choice, epoch_start = r['best'],r['best_epoch'],r['epoch']+1
        timeline, started, elapsed = r['timeline'], r['started'], r['elapsed']
        prior_peak = r['peak']
    if device.type=='cuda':
        torch.cuda.reset_peak_memory_stats()
        torch.cuda.synchronize()
    def peak():
        if device.type=='cpu':
            return (0,0)
        return tuple(map(max,zip(prior_peak,(torch.cuda.max_memory_allocated(),torch.cuda.max_memory_reserved()))))
    train_begin = perf_counter()
    if epoch_start - 1 - epoch_choice >= PATIENCE:
        epoch_start = MAX_EPOCHS+1
    for epoch in range(epoch_start, MAX_EPOCHS+1):
        begin = perf_counter()
        model.train()
        order = torch.randperm(len(x_fit),generator=order_rng)
        train_loss = []
        for indexes in order.split(BATCH):
            optim.zero_grad(set_to_none=True)
            p = model(x_fit[indexes], graph)
            loss = nn.functional.l1_loss(p,y_fit[indexes])
            loss.backward()
            nn.utils.clip_grad_norm_(model.parameters(),1.,error_if_nonfinite=True)
            optim.step()
            train_loss.append(float(loss.detach()))
        model.eval()
        with torch.inference_mode():
            pred = raw_output(model(x_dev,graph),mean,std)
        dev = score(pred,y_dev)['main']
        if dev < best - 1e-4:
            best, epoch_choice = dev, epoch
            viewsave(root/'deep.pt',dict(signature=signature, state=model.state_dict(),
                       mean=mean.tolist(),std=std.tolist(),epoch=epoch,seed=SEED))
            save_pred(root,'B_DEEP',ids,DEV,pred)
        scheduler.step(dev)
        if device.type=='cuda':
            torch.cuda.synchronize()
        log = dict(epoch=epoch, seconds=perf_counter()-begin, train_l1=float(np.mean(train_loss)),
                   dev_mae=dev,best_epoch=epoch_choice, learning_rate=optim.param_groups[0]['lr'])
        print(json.dumps(log),flush=True)
        timeline.append(log)
        viewsave(state_file,dict(state=model.state_dict(), optimizer=optim.state_dict(),
             scheduler=scheduler.state_dict(),cpu_rng=torch.get_rng_state(),order_rng=order_rng.get_state(),
             cuda_rng=torch.cuda.get_rng_state() if device.type=='cuda' else None,epoch=epoch,
             best=best,best_epoch=epoch_choice,timeline=timeline,started=started,signature=signature,
             elapsed=elapsed+perf_counter()-train_begin,device=device.type,peak=peak()))
        if epoch-epoch_choice>=PATIENCE:
            break
    allocated, reserved = peak()
    dump(root/'deep.json',dict(arm='B_DEEP',route='B_SH30', seed=SEED,device=device.type,
         physical='school-GPU1' if device.type=='cuda' else None, started=started,ended=utc(),
         seconds=elapsed+perf_counter()-train_begin,timeline=timeline,max_epochs=MAX_EPOCHS,
         best_epoch=epoch_choice,best_dev_mae=best,fit_calls=1,width=WIDTH,layers=2,
         patience=PATIENCE,batch=BATCH, optimizer='AdamW 0.001, wd=0.0001', loss='L1 standardized log1p counts',
         peak_allocated_bytes=allocated if device.type=='cuda' else None,
         peak_reserved_bytes=reserved if device.type=='cuda' else None,
         torch=torch.__version__,numpy=np.__version__,signature=signature,
         weight_sha256=digest(root/'deep.pt'),prediction_sha256=digest(root/'B_DEEP.npz')))


class Predictor:
    def __init__(self, root, adjacency):
        torch.set_num_threads(2)
        self.weights = graph_tensor(adjacency,'cpu')
        meta = json.loads((root/'deep.json').read_text())
        require(digest(root/'deep.pt')==meta['weight_sha256'],'deep inference weight identity')
        checkpoint = torch.load(root/'deep.pt',map_location='cpu',weights_only=True)
        require(all(checkpoint['signature'][p]==digest(root/p) for p in ('design.npz','dev_input.npz')),
                'deep inference view identity')
        self.model=GraphModel().eval()
        self.model.load_state_dict(checkpoint['state'])
        self.mean, self.std = (np.array(checkpoint[k]) for k in ('mean','std'))

    def __call__(self, origin):
        x = make_x([origin],self.mean,self.std,'cpu')
        with torch.inference_mode():
            return raw_output(self.model(x,self.weights),self.mean,self.std)[0]


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command',choices=('fit',))
    parser.add_argument('root',type=Path)
    parser.add_argument('--device',choices=('cpu','cuda'),required=True)
    args = parser.parse_args()
    train(args.root,args.device)
