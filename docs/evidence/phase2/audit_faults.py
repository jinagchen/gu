"""Exercise the registered review function on isolated, in-memory corruptions."""
from pathlib import Path
import sys
from unittest.mock import patch

b = Path(sys.argv[1]).resolve()
sys.path.insert(0,str(b/'source/tools/benchmark'))
import phase2_audit as audit
from phase2 import read, require, dump, digest, check_freeze, now

reg = check_freeze(b)
run = b/'runs/ia'
summary = read(b/'evidence/ia/summary.json')
out = Path(sys.argv[2])
out.mkdir(parents=True)
results = []
for name,expected in [('generation','generation or settings drift'),('switch','compact switch mismatch'),
                      ('source','wrong graph provenance'),('maintenance','unsafe failure')]:
    dest = out/name
    dest.mkdir()
    def changed(p):
        value = read(p)
        if name=='generation' and p==run/'effective-config.json':
            value['index']['manifest_generation']='2'
        if name=='switch' and p==run/'compact.json':
            value['effective']=True
        if name=='source' and p==run/'seed-copy.json':
            value['build_id']='other'
        return value
    data = dict(summary)
    if name=='maintenance':
        data['maintenance_errors']=1
    with patch.object(audit,'read',changed):
        try:
            audit.review(run,dest,data,reg['commands']['ia'],reg)
        except ValueError as fault:
            require(expected in str(fault),str(fault))
            results.append(dict(case=name,expected=expected,actual=str(fault)))
        else:
            raise AssertionError(name)
dump(out/'result.json',dict(time=now(),script=digest(Path(__file__)),results=results))
