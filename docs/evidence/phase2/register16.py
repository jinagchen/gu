"""Append a 16 MiB registration only for witnessed movable workspace limits."""
from pathlib import Path
import sys
import csv
from lineage import sources

b = Path(sys.argv[1]).resolve()
parent, roots = sources(b)
sys.path.insert(0, str(parent/'source/tools/benchmark'))
from phase2 import check_freeze, digest, dump, now, read, require, STABLE, SENSITIVITY

reg = check_freeze(b)
require(not (b/'STOP').exists(), 'paused')
if parent != b:
    require(check_freeze(parent)['frozen']==reg['parent_candidate'], 'parent changed')
proof = []
names = ['a0','b0','da','db']
if read(parent/'evidence/b0/review.json')['long']=='pass':
    names += STABLE
for name in names:
    out = roots[name]/'evidence'/name
    r = read(out/'review.json')
    require(r['integrity'] and r['background']==14 and (out/'hashes.json').exists(), 'incomplete '+name)
    with (out/'maintenance.csv').open(encoding='utf-8-sig') as f:
        for event in csv.DictReader(f):
            if event['reason'] != 'soft_defer' or event['kind'] != 'merge':
                continue
            rows = int(event['input'])
            request = int(event['requested'])
            require(sum(sorted(map(int,event['segments'].split(':')[1:]))[:2]) == rows and
                    request==2*2**20 + rows*6912, 'event does not match policy')
            if 14*2**20 < request <= 16*2**20 and rows*rows*128<=4000000000:
                proof.append(dict(case=name,event=event,source_sha256=digest(out/'maintenance.csv')))
                break
require(proof, 'no direct evidence for sensitivity')
require(all(not (b/'runs'/n).exists() for n in SENSITIVITY), 'not a fresh pair')
dump(b/'meta/16-registration.json', dict(at=now(),candidate=reg['frozen'],reason='row_limit',
    registration=digest(b/'registration.json'),controller=digest(Path(__file__)),proof=proof,
    limits=[1820,2123],purpose='Sensitivity only. No pooling with 14 MiB, no stability credit.',
    order=SENSITIVITY,commands={n:reg['commands'][n] for n in SENSITIVITY}))
