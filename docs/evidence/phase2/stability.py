"""Fail-closed mechanism review before independent stability runs. No verdict overrides."""
from pathlib import Path
import csv
import sys
from lineage import sources

b, diag = (Path(p).resolve() for p in sys.argv[1:3])
parent, roots = sources(b)
sys.path.insert(0,str(parent/'source/tools/benchmark'))
from phase2 import check_freeze, read, digest, require, dump, now, STABLE


def rows(path):
    with path.open(encoding='utf-8-sig',newline='') as f:
        return list(csv.DictReader(f))


reg = check_freeze(b)
if parent != b:
    require(check_freeze(parent)['frozen']==reg['parent_candidate'], 'parent changed')
require(not (b/'STOP').exists(), 'paused')
require(all(not (b/'runs'/n).exists() for n in STABLE), 'not fresh')
trials = {}
for name in ('a0','b0','da','db'):
    root = roots[name]/'evidence'/name
    r = read(root/'review.json')
    require(r['integrity'] and (root/'hashes.json').is_file() and r['detail']==name.startswith('d'),name)
    if 'b' in name:
        require(r['correct']=='pass' and not r['failures'] and r['coverage']==1 and not r['fallback'],name)
    if name=='b0':
        require(r['long']=='pass' and r['continued']==8641,'B0 veto')
    if r['queue_only']:
        require((roots[name]/'meta'/(name+'-queue.json')).is_file(),'unreviewed '+name)
    periods = rows(root/'periods.csv')
    tail, = [x for x in periods if float(x['start_s'])==1200 and float(x['end_s'])==1800]
    t = dict(sha=digest(root/'review.json'), n=int(tail['n']), blocks=float(tail['avg_blocks']),
             p99=float(tail['query_e2e_p99_ms']), cpu=float(tail['cpu_s']),
             L=float(tail['L']), recall=r['recall'],acks=r['acks'])
    if r['detail']:
        profiles = rows(root/'extra/profiles.csv')
        for op, fields in [('query',['incremental_ns','incremental_issued','incremental_bytes']),('write',['lock_ns'])]:
            p, = [x for x in profiles if x['operation']==op and x['cohort']=='all' and int(x['start'])==1200]
            require(int(p['n'])==int(p['population'])>0,'missing observations')
            t.update({k:float(p[k]) for k in fields})
    trials[name] = t
# These are conservative sufficient conditions for unattended progression,
# not new scoring thresholds. Mixed evidence stops for individual review.
for a,c in [('a0','b0'),('da','db')]:
    x,y = trials[a],trials[c]
    require(x['recall']-y['recall']<=.005 and y['acks']>=x['acks'], 'quality or work veto')
    require(all(y[k]<x[k] for k in ('blocks','p99','L')),'review time and demand')
    if a=='da':
        require(all(y[k]<x[k] for k in ('incremental_ns','incremental_issued','lock_ns')), 'review mechanism')
pairs = rows(diag/'tables/pairs.csv')
for name in ('a0/b0','da/db'):
    pair, = [r for r in pairs if r['pair']==name]
    require(int(pair['common_ids'])>0 and int(pair['common_buckets'])>0 and
            float(pair['matched_blocks_improvement'])>0,'no matched comparison')
quality = diag/'quality/result.json'
q = read(quality)
require(q['pass'] and q['loss']<=.005 and q['on']['coverage']==1 and q['off']['coverage']==0 and
        all(len(q[k]['scores'])==512 for k in ('on','off')),'snapshot quality')
dump(b/'meta/stability-freeze.json',dict(at=now(),candidate=reg['frozen'],mechanism_ok=True,
    controller=digest(Path(__file__)),registration=digest(b/'registration.json'),
    same_snapshot_loss=q['loss'],quality_sha=digest(quality),measured=trials,
    order=STABLE,commands={n:reg['commands'][n] for n in STABLE},
    rules='Unchanged registered candidate; no replacement runs. B0 and detail excluded.'))
