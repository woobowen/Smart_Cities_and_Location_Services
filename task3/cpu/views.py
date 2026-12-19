"""The custody role alone has access to the original archive and full file identities."""
from datetime import date,timedelta
import hashlib,io,json
from pathlib import Path
import zipfile
import numpy as np
from ridge import LOW,require

BASE=date(2017,5,1)
def write(path,obj):
    with Path(path).open('x') as out:
        json.dump(obj,out,ensure_ascii=False,allow_nan=False,sort_keys=True)

def split(out,f,ids,w,weather,flags,clock):
    require(len(f)==98 and np.array_equal(np.where(f[:86,...,1].sum((1,2))<
            np.median(f[:86,...,1].sum((1,2)))*.1)[0],LOW),'low days')
    common=dict(ids=ids,axes=['in','out'])
    np.savez(out/'train.npz',**common,days=np.arange(86),flow=f[:86],work=w[:86])
    np.savez(out/'truth.npz',ids=ids,flow=f[86:,...,1],flags=flags[86:])
    np.savez(out/'independent.npz',ids=ids,flow=f[86:,...,1],times=clock[86:],weather=weather,work=w)
    np.savez(out/'archive_weather.npz',weather=weather,work=w)
    (out/'history').mkdir()
    for d in range(86,98):
        for e in range(12,29):
            np.savez(out/'history'/f'{d}-{e}.npz',**common,d=d,e=e,slots=np.arange(e-12,e),
                     flow=f[d,e-12:e],work=w[d])

def custody(out):
    import seal
    log={}
    a,data,days,r=seal.inputs(Path('/original'),log)
    # seal.inputs reads complete byte identities. Discard the held suffix before any business operation.
    f,w,weather,flags,clock=[a[k][:98].copy() for k in ('flows','workday','weather','event_flags','timestamps_ns')]
    ids=a['station_ids']
    stations=seal.rows(data['stationInfo.csv'])
    graph,info=seal.graph(stations,ids)
    require(info['union']==349 and np.array_equal(graph>0,a['adjacency']>0),'graph')
    require(f.shape==(98,34,302,2) and (f>=0).all() and (f==np.floor(f)).all(),'axes')
    dates=[BASE+timedelta(days=j) for j in range(98)]
    cal={c['date']:int(c['isWorday']) for c in seal.rows(data['workday_calendar.csv'])}
    for j,day in enumerate(dates):
        row=days[j]
        require(row['local_date']==day.isoformat() and int(row['d'])==j and
                w[j]==cal[day.strftime('%Y%m%d')] and
                [int(row[k]) for k in ('in_total','out_total')]==f[j].sum((0,1),dtype='i8').tolist(),'day ledger')
    stamps=np.datetime64('2017-05-01T06:00','ns')+np.arange(98)[:,None]*np.timedelta64(1,'D')+np.arange(34)*np.timedelta64(30,'m')
    require(np.array_equal(stamps.astype('i8'),clock),'slot times')
    quantiles=[np.quantile(weather[:86,:,j].astype(float),p) for j,p in [(2,.95),(3,.95),(1,.05),(1,.95)]]
    require(np.array_equal(seal.mark(weather.astype(float),quantiles,w),flags),'scenario masks')
    del a
    split(out,f,ids,w,weather,flags,clock)
    path=next(Path('/original').glob('*进阶题.zip'))
    with zipfile.ZipFile(path,metadata_encoding='utf8') as z:
        def get(name):
            key,=[n for n in z.namelist() if n.endswith('/data/'+name)]
            return z.read(key)
        poi=seal.rows(get('poi_features.csv'))
        acts=json.loads(get('event_list.json'))
        with np.load(io.BytesIO(get('event_sem.npz')),allow_pickle=False) as ev:
            prox=ev['proximity'][:98].copy()
        texts=json.loads(get('station_texts.json'))
    require([int(c['stationID']) for c in poi]==ids.tolist(),'POI order')
    write(out/'stations.json',dict(ids=ids.tolist(),rows=poi,texts=texts,graph_sha256=hashlib.sha256((graph>0).tobytes()).hexdigest()))
    np.save(out/'graph.npy',graph>0)
    valid=[[j,*row[:4]] for j,row in enumerate(acts['events'],1) if row[0]<='2017-08-06']
    write(out/'activities.json',dict(ids=ids.tolist(),records=valid,venues={v:acts['venues'][v] for _,_,_,v,_ in valid},
          coordinates=[[float(s['lon']),float(s['lat'])] for s in stations]))
    np.save(out/'gate.npy',prox)
    return dict(domain='teacher',days=98,train=86,validation=12,low=list(LOW),
        station_order=seal.sha(ids.tobytes()),axes=['in','out'],clock='UTC+8 06:00/30min',
        graph=info,views=204,ledger=log['ledger_sha'],teacher=log['teacher'],cache=r['arrays']['flows'],
        held_business_rows=0,flags_checked=98*34,quantiles=quantiles)

def synthetic(out):
    rng=np.random.default_rng(154)
    ids=np.array([9,3,8,2])
    f=rng.integers(0,100,(98,34,len(ids),2))
    f[list(LOW)]=1
    w=np.ones(98,'i1')
    w[[i for i in range(86) if i not in LOW][:26]+[88,89,95,96]]=0
    weather=rng.random((98,34,4))
    q=[np.quantile(weather[:86,:,j],p) for j,p in [(2,.95),(3,.95),(1,.05),(1,.95)]]
    flags=np.stack([weather[:,:,2]>q[0],weather[:,:,3]>q[1],
              (weather[:,:,1]<q[2])|(weather[:,:,1]>q[3]),np.broadcast_to(w[:,None]==0,(98,34))],-1)
    clock=(np.datetime64('2017-05-01T06:00','ns')+np.arange(98)[:,None]*np.timedelta64(1,'D')+
           np.arange(34)*np.timedelta64(30,'m')).astype('i8')
    split(out,f,ids,w,weather,flags,clock)
    stats=[np.array([fn(f[:86,...,1][(w[:86]==k)&keep],axis=0) for k in (0,1)])
           for fn,keep in [(np.mean,True),(np.mean,~np.isin(np.arange(86),LOW)),(np.median,True)]]
    keys=np.stack(np.meshgrid(np.arange(86,98),np.arange(12,29),np.arange(1,7),ids,indexing='ij'),-1)
    index=np.add.outer(np.arange(12,29),np.arange(6))
    preds=np.array([[a[w[d]][index] for a in stats]+[f[d-7,index,:,1]] for d in range(86,98)])
    for name,s in [('main',1),('reference',-1)]:
        np.savez(out/(name+'.npz'),keys=keys[...,::s,:],pred=preds[...,::s],fallback=np.zeros(keys.shape[:-1],bool))
    import facts
    facts.fixtures(out)
    return dict(domain='synthetic',views=204,stations=4)
