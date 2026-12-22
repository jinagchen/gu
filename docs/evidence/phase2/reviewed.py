"""Continue a registered schedule after a documented performance-only stop."""
from pathlib import Path
import sys
import os
import json
import msvcrt

b = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(b/'source/tools/benchmark'))
from phase2 import check_freeze, environment, ORDER, run_one, read, require, dump, digest, now
from phase2_audit import read_lines, latency


def check_integration():
    out = b/'meta/ib-review.json'
    if out.exists():
        return
    s = read(b/'evidence/ib/review.json')
    require(s['team']=='fail' and s['integrity'] and s['coverage']==1 and s['failures']==0
            and s['acks']==192 and s['continued']==193 and s['queries']==768, 'integration')
    require(read(b/'runs/ib/competition.json')['threshold_failures']==['write_p99_ms_max'], 'other failure')
    import csv
    with (b/'evidence/ib/maintenance.csv').open(encoding='utf-8-sig') as f:
        first = min(int(e['start']) for e in csv.DictReader(f))
    slow = [r for r in read_lines(b/'runs/ib/writes.jsonl') if latency(r)>400000000]
    require(len(slow)==5 and all(int(r['completed_ns']) < first for r in slow), 'later regression')
    dump(out,dict(at=now(),status='failed; diagnosis complete, proceed to short screening only',
         note='All five exceedances completed before the first staged replica. Root cause unknown. No exclusions.',
         first_checkpoint_start_ns=first,slow=slow,registration=digest(b/'registration.json'),
         controller=digest(Path(__file__))))


with (b/'meta/serial.lock').open('a+b') as lock:
    msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
    check_freeze(b)
    check_integration()
    for name in ORDER:
        if (b/'STOP').exists(): break
        out = b/'evidence'/name
        if out.exists():
            require((out/'hashes.json').is_file(), 'incomplete run')
            s = read(out/'review.json')
        else:
            s = run_one(environment(b), name)
        require(s['integrity'], 'audit failed')
        if name.startswith(('s','i')) and not s['clean']:
            require(name=='ib' and (b/'meta/ib-review.json').exists(), 'review '+name)
