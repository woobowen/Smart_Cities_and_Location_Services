"""Only custody process. Byte checks on legacy members, no execution/deserialization."""
import csv
from datetime import datetime, timedelta
import hashlib
import io
import json
from pathlib import Path
import stat
import sys
from zipfile import ZipFile

import numpy as np

BRIEF = 'SC_LAB3_R1_IMPLEMENTATION_BRIEF_20261219.zip'
DIGEST = '4d9f51b17c45d7c6cd3816b4b9cafeb38add522cc0edcd6db2c066c6dd1acba1'
START = datetime(2017, 5, 1)


def check(ok, message):
    if not ok:
        raise ValueError(message)


def sha(b):
    return hashlib.sha256(b).hexdigest()


def fingerprint(a):
    return dict(shape=list(a.shape), dtype=a.dtype.str, C_sha256=sha(a.tobytes('C')))


def safe(z):
    names = z.namelist()
    check(len(names) == len(set(n.casefold() for n in names)), 'duplicate path')
    for f in z.infolist():
        n = f.filename
        check(not (n.startswith('/') or '\\' in n or ':' in n or
                   any(p in ('', '.', '..') for p in n.rstrip('/').split('/')) or
                   stat.S_ISLNK(f.external_attr >> 16)), 'unsafe member')


def manifest(z):
    safe(z)
    m = dict(row.split(maxsplit=1)[::-1] for row in z.read('SHA256SUMS').decode().splitlines())
    check(set(m) == set(z.namelist()) - {'SHA256SUMS'}, 'manifest')
    for k, v in m.items():
        check(sha(z.read(k)) == v, k)
    return len(m) + 1


def rows(b):
    return list(csv.DictReader(io.StringIO(b.decode('utf-8-sig')), skipinitialspace=True))


def inputs(root, log):
    check(not (root / BRIEF).is_symlink(), 'brief link')
    b = (root / BRIEF).read_bytes()
    check(sha(b) == DIGEST, 'brief')
    z = ZipFile(io.BytesIO(b))
    log['brief'] = [DIGEST, manifest(z)]
    r = json.loads(z.read('03_REFERENCE.json'))
    log['nested'] = r['input_archives']
    for p, meta in r['input_archives'].items():
        blob = z.read(p)
        u = ZipFile(io.BytesIO(blob))
        check(dict(bytes=len(blob), sha256=sha(blob), members=manifest(u)) == meta, 'nested')
        if 'DESIGN' in p:
            members = rows(u.read('evidence/members.csv'))
            ledger = u.read('evidence/days.csv')
            slides = rows(u.read('evidence/slides.csv'))
    check(sha(ledger) == r['reference_ledger']['sha256'], 'ledger')
    log['ledger_sha'] = sha(ledger)
    wanted = {m['member']: m for m in r['teacher_members']}
    data = {}
    log['teacher'] = {}
    log['used'] = {}
    for name, ident in r['teacher_archives'].items():
        path = root / name
        with path.open('rb') as f:
            check(not path.is_symlink() and path.stat().st_size == ident['bytes'] and
                  hashlib.file_digest(f, 'sha256').hexdigest() == ident['sha256'], 'archive')
            with ZipFile(f, metadata_encoding='utf8') as t:
                safe(t)
                valid = [m for m in members if m['archive'] == name]
                names = [x['member'] for x in valid]
                check(len(names) == len(set(names)), 'member list')
                for key in wanted:
                    if key in names:
                        check(sum(Path(n).name == Path(key).name for n in t.namelist()) == 1, 'ambiguous')
                for m in valid:
                    n = m['member']
                    a = t.read(n)  # CRC checked by ZipFile; opaque bytes for old outputs
                    check(len(a) == int(m['bytes']) and sha(a) == m['sha256'], 'member hash')
                    if n in wanted:
                        check(len(a) == wanted[n]['bytes'] and sha(a) == wanted[n]['sha256'], 'source')
                        data[Path(n).name] = a
                        log['used'][n] = dict(bytes=len(a), sha256=sha(a), crc=t.getinfo(n).CRC)
                    if n.endswith('.pptx') and Path(n).name.startswith('实验'):
                        ppt = ZipFile(io.BytesIO(a))
                        pref = 'A' if '进阶' in name else 'B'
                        pages = [s for s in slides if s['page'][0] == pref]
                        for s in pages:
                            for k, col in [('slide','xml_sha256'), ('notesSlide','notes_xml_sha256')]:
                                if s[col] != '-':
                                    x = f"ppt/{k}s/{k}{s['page'][1:]}.xml"
                                    check(sha(ppt.read(x)) == s[col], x)
                log['teacher'][name] = dict(**ident, entries=len(t.namelist()), effective=len(valid),
                    pages=len(pages), notes=sum(s['notes_xml_sha256'] != '-' for s in pages))
    raw = data.pop('metroflow_30min.npz')
    npz = ZipFile(io.BytesIO(raw))
    safe(npz)
    extra = {'station_clusters','station_features','offline_train_days','offline_train_ratio'}
    check(set(npz.namelist()) == {k+'.npy' for k in set(r['arrays']) | extra}, 'npz whitelist')
    with np.load(io.BytesIO(raw), allow_pickle=False) as z:
        a = {k: z[k] for k in r['arrays']}
    log['excluded'] = sorted(extra)
    log['arrays'] = {k: fingerprint(v) for k,v in a.items()}
    check(log['arrays'] == r['arrays'], 'array identity')
    return a, data, rows(ledger), r


def graph(stations, ids):
    order = [int(s['stationID']) for s in stations]
    check(len(set(order)) == 302 and np.array_equal(ids, order), 'station order')
    directed = [(i, j) for i,s in zip(order, stations) for j in json.loads(s['neighbour'])]
    check(all(j in order for _,j in directed), 'foreign station')
    edges = set(directed)
    g = np.eye(len(ids))
    for i,j in edges:
        x,y = order.index(i),order.index(j)
        g[x,y] = g[y,x] = 1
    deg = g.sum(1)
    return g / np.sqrt(np.outer(deg,deg)), dict(directed=len(directed),
        loops=sum(i==j for i,j in directed), duplicates=len(directed)-len(edges),
        out_of_range=0, asymmetric=sum((j,i) not in edges for i,j in edges),
        union=int((g.sum()-len(ids))/2), max_degree=int(max(deg)-1))


def mark(weather, q, work):
    _, a, rain, wind = weather.transpose(2,0,1)
    return np.stack([rain>q[0], wind>q[1], (a<q[2]) | (a>q[3]),
                     np.broadcast_to(work[:,None]==0, a.shape)], axis=2)


def weather_audit(data, a, r):
    records = rows(data['shanghai_weatherHourly.csv'])
    cols = r['weather']['columns']
    check(list(records[0]) == ['date']+cols, 'weather order')
    hourly = {}
    for row in records:
        hourly.setdefault(datetime.strptime(row['date'], '%Y%m%d %H:%M:%S'),
                          [float(row[c]) for c in cols])
    check(sorted(hourly) == [START+timedelta(hours=h) for h in range(2952)], 'hour support')
    arr = np.array([hourly[k] for k in sorted(hourly)]).reshape(123,24,4)
    rebuilt = np.empty((123,34,4), np.float32)
    rebuilt[:,::2] = arr[:,6:23]
    rebuilt[:,1::2] = (arr[:,6:23]+arr[:,7:24])/2
    w = a['weather']
    check(np.array_equal(rebuilt,w), 'weather interpolation')
    specs = [(2,.95),(3,.95),(1,.05),(1,.95)]
    def limits(x):
        return [float(np.quantile(x[:86,:,j],p,method='linear')) for j,p in specs]
    q, direct = limits(w.astype('d')), limits(w)
    sorted_q = []
    for j,p in specs:
        v = sorted(map(float,w[:86,:,j].ravel()))
        k = (len(v)-1)*p
        i = int(k)
        sorted_q.append(v[i]+(k-i)*(v[i+1]-v[i]))
    check(np.allclose(q,sorted_q,rtol=0,atol=1e-13) and q == list(r['weather']['limits'].values()), 'limits')
    diffs = [int(np.count_nonzero(mark(x,y,a['workday']) != a['event_flags']))
             for x,y in [(w.astype('d'),q),(w,direct),(w.astype('d'),sorted_q)]]
    check(diffs == [0,0,0], 'flags')
    return dict(rows=len(records), duplicate=len(records)-len(hourly), sorted=list(hourly)==sorted(hourly),
                columns=cols, mismatch=int(np.count_nonzero(rebuilt!=w)), training_slots=86*34,
                f64=q, direct=direct, sorted_q=sorted_q, delta=(np.array(direct)-q).tolist(), flag_diff=diffs)


def inspect(a,data,ledger,r,log,out):
    f = a['flows']
    check(np.isfinite(f).all() and (f>=0).all() and np.equal(f,f.astype('i8')).all(), 'invalid count')
    daily = f.sum((1,2),dtype='i8')
    work = a['workday']
    dates = [START+timedelta(days=d) for d in range(123)]
    stamps = np.array([[d+timedelta(minutes=360+30*t) for t in range(34)] for d in dates], 'datetime64[ns]')
    check(np.array_equal(stamps.astype('i8'),a['timestamps_ns']), 'clock')
    table = rows(data['workday_calendar.csv'])
    types = {row['date']:int(row['isWorday']) for row in table}
    check(len(table)==len(types)==123 and np.array_equal(work,[types[d.strftime('%Y%m%d')] for d in dates]),'calendar')
    angle = np.arange(34)*2*np.pi/34
    week = np.arange(123)[:,None]%7*2*np.pi/7
    cal = np.stack(np.broadcast_arrays(work[:,None],np.sin(angle),np.cos(angle),np.sin(week),np.cos(week)),2)
    err = abs(cal-a['calendar']).max((0,1))
    check(err[0]==0 and max(err)<1e-6,'harmonics')
    check(len(ledger)==123,'days')
    for i,row in enumerate(ledger):
        check((int(row['d']),row['local_date'],int(row['in_total']),int(row['out_total'])) ==
              (i,dates[i].date().isoformat(),*daily[i]), 'daily')
    np.save(out/'daily.npy',daily)
    log.update(days_checked=len(ledger),daily_mismatch=0, totals=daily.sum(0).tolist(),
        range=[int(f.min()),int(f.max())], directions=[sha(f[...,i].tobytes()) for i in (0,1)],
        clocks=[stamps.size,str(stamps[0,0]),str(stamps[-1,-1])],calendar_error=err.tolist())
    stations = rows(data['stationInfo.csv'])
    g,info = graph(stations,a['station_ids'])
    adj = a['adjacency']
    info.update(error=float(abs(g-adj).max()), structure_diff=int(np.count_nonzero((g>0)!=(adj>0))),
                cache_asymmetric=int(np.count_nonzero(adj!=adj.T)))
    check(info['union']==349 and not info['structure_diff'] and info['error']<2e-7, 'adjacency')
    log['graph'] = info
    log['weather'] = weather_audit(data,a,r)
    tr = daily[:86,1]
    med = float(np.median(tr))
    low = np.where(tr<.1*med)[0]
    values = {str(dates[i].date()):[int(work[i]),int(tr[i])] for i in low}
    check(values == r['full_source_identity_only']['low_workdays'], 'six days')
    log['quality'] = dict(median=med, low=values)
    return types, stations


def project(a, types, stations, out):
    ids = a['station_ids']
    f = a['flows']
    w = a['workday']
    # The main route uses day offsets. The second lookup uses CSV order, ID,
    # and a dictionary of all cache timestamps before selecting authorized rows.
    times = a['timestamps_ns']
    locations = {int(t):(d,j) for (d,j),t in np.ndenumerate(times)}
    other = np.array([int(row['stationID']) for row in reversed(stations)],'i8')
    col = [int(np.flatnonzero(ids==s).item()) for s in other]
    def select(start, count):
        days = [start+timedelta(days=i) for i in range(count)]
        ts = np.array([[d+timedelta(minutes=m) for m in range(360,1380,30)] for d in days],
                      'datetime64[ns]').astype('i8')
        di,ti = np.array([locations[int(t)] for t in ts.ravel()]).T
        flow = f[di,ti,:,1][:,col].reshape(count,34,-1)
        flags = np.array([types[d.strftime('%Y%m%d')] for d in days], 'i1')
        return dict(ids=other,times=ts,work=flags,flow=flow)
    def save(name,**fields):
        path = out/(name+'.npz')
        np.savez_compressed(path, **fields)
        path.chmod(0o400)
    save('main_train',ids=ids,work=w[:86],flow=f[:86,12:,:,1])
    save('main_score',ids=ids,flow=f[86:98,:,:,1],flags=a['event_flags'][86:98])
    train = select(START,86)
    val = select(datetime(2017,7,26),12)
    check(np.array_equal(train['flow'][:,:,::-1],f[:86,:,:,1]) and
          np.array_equal(val['flow'][:,:,::-1],f[86:98,:,:,1]),'projection')
    save('reference_train',**train)
    save('reference_score',**val,weather=a['weather'][:98])
    for d in range(86,98):
        day = datetime(2017,7,26)+timedelta(days=d-86)
        prior = day-timedelta(days=7)
        history = select(prior,1)
        save('reference_'+str(d),ids=other,date=str(day.date()),past=str(prior.date()),
             work=np.int8(types[day.strftime('%Y%m%d')]),clock=history['times'][0,12:],
             lag=history['flow'][0,12:])
        save('main_'+str(d),ids=ids,d=d,work=w[d],past=d-7,lag=f[d-7,12:,:,1])


if __name__ == '__main__':
    root,out = map(Path,sys.argv[1:])
    out.mkdir(mode=0o700)
    log = {}
    a,data,ledger,r = inputs(root,log)
    types,stations = inspect(a,data,ledger,r,log,out)
    project(a,types,stations,out)
    bounds = {p.stem:sha(p.read_bytes()) for p in out.glob('*.npz')}
    (out/'bound.json').write_text(json.dumps(bounds,sort_keys=True))
    (out/'bound.json').chmod(0o400)
    log.update(full_identity_passes=1,business_test_reads=0,projection_checks=[86*34*302,12*34*302])
    (out/'audit.json').write_text(json.dumps(log,ensure_ascii=False,indent=2,allow_nan=False)+'\n')
