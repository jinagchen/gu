"""Review only full-service short failures confined to generation one."""
from pathlib import Path
import csv
import sys
import msvcrt

b = Path(sys.argv[1]).resolve()
sys.path.insert(0,str(b/'source/tools/benchmark'))
from phase2 import check_freeze, environment, ORDER, run_one, read, require, dump, digest, now
from phase2_audit import read_lines, latency, records, DEMAND, RESOURCES


def review_start(name,s):
    out = b/'meta'/(name+'-startup.json')
    if out.exists():
        return
    run = b/'runs'/name
    require(s['correct']=='pass' and s['team']=='fail' and not s['failures'] and not s['dropped'] and
            s['acks']==1152 and s['continued']==1153 and s['queries']==4608, 'not complete')
    competition = read(run/'competition.json')
    require(not competition['gate_failures'] and set(competition['threshold_failures']) <=
            {'read_p99_ms_max','write_p99_ms_max'}, 'another failure')
    with (b/'evidence'/name/'maintenance.csv').open(encoding='utf-8-sig') as f:
        first = min(int(e['start']) for e in csv.DictReader(f))
    demand = {x['ordinal']:x for x in records(run,'demand',DEMAND)}
    resources = [x for x in records(run,'resources',RESOURCES) if x['ns'] < first]
    require(resources and not any(row['built'] or row['resident'] for row in resources), 'early build')
    issues = []
    for kind,limit in [('queries',750),('writes',400)]:
        for row in read_lines(run/(kind+'.jsonl')):
            if latency(row)<=limit*10**6:
                continue
            require(int(row['completed_ns'])<first,'post-startup tail; review separately')
            if kind=='queries':
                d = demand[int(row['operation_id'][3:])]
                require(not d['rows'] and not d['scanned'] and int(row['view_generation'])==1, 'covered segment')
            issues.append(row)
    require(issues,'no tail')
    dump(out, dict(at=now(),status='failed; short screen continues, no exclusions or stability credit',
         note='Complete reconciliation. Every exceedance ended before checkpoint. No replica in this generation. Underlying cause not measured.',
         first_checkpoint_start_ns=first,slow=issues,registration=digest(b/'registration.json'),
         controller=digest(Path(__file__))))

with (b/'meta/serial.lock').open('a+b') as lock:
    msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
    check_freeze(b)
    for name in ORDER:
        if (b/'STOP').exists(): break
        out = b/'evidence'/name
        if out.exists():
            require((out/'hashes.json').is_file(), 'incomplete run')
            s = read(out/'review.json')
        else:
            s = run_one(environment(b), name)
        require(s['integrity'], 'audit failed')
        if name.startswith('i') and not s['clean']:
            require(name=='ib' and (b/'meta/ib-review.json').exists(), 'review '+name)
        if name.startswith('s') and not s['clean']:
            review_start(name,s)
        if name == 'sb3':
            break  # compare all three pairs before long runs
