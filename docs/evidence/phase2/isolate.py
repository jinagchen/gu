"""Failure forensics on an independent copy only. Never promote to an accepted run."""
from pathlib import Path
from types import SimpleNamespace
import sys,runpy,shutil
from collections import Counter

b = Path(sys.argv[1]).resolve()
dest = Path(sys.argv[2]).resolve()
sys.path.insert(0,str(b/'source/tools/benchmark'))
from phase2 import read, require, digest, dump, inventory, check_freeze, now, verify_inputs
from phase1_audit import terminals, observations, check_ledger, table, job
from phase2_audit import read_lines, demands

def main():
    require((b/'STOP').exists(),'not isolated')
    reg = check_freeze(b)
    src = b/'runs/da'
    expected = read(b/'evidence/da/hashes.json')
    require(inventory(src)==expected,'source changed')
    require(shutil.disk_usage(b).free>15*2**30,'space')
    dest.mkdir(parents=True)
    dump(dest/'isolation.json',dict(time=now(),sha=digest(Path(__file__)),original=str(src),
        inventory=digest(b/'evidence/da/hashes.json'),verdict='incomplete, no stability or capacity credit'))
    copy = dest/'recovery-copy'
    shutil.copytree(src,copy)
    require(inventory(copy)==expected and all(not (src/f).samefile(copy/f) for f in expected),'bad clone')
    verify_inputs(copy,b/'preflight/1800000')
    trace,q,w,receipts=[list(read_lines(copy/(k+'.jsonl'))) for k in ('trace','queries','writes','receipts')]
    c=read(copy/'counters.json')
    missing=set(terminals(trace,q,w,c))
    events,calls=observations(copy,trace)
    require(not missing.intersection(calls),'pending API requires manual review')
    good=[x for x in q if x['status']=='ok']
    demands(copy,trace,good,False)
    errors=[x for x in q+w if x['status']=='error']
    require(all(r['error']['write_effect']=='none' for r in errors),'uncertain error')
    end=int(c['measurement_end_sequence'])
    require(receipts==[r for r in w if r['status']=='ok'] and
            sorted(int(r['sequence']) for r in receipts)==list(range(1,end+1)), 'noncontiguous')
    require(set(calls)=={r['operation_id'] for r in q+w if r['api_start_ns'] is not None} and
            read(copy/'observation.json')['dropped']==0,'API record mismatch')
    dump(dest/'faults.json',dict(at=now(),pending=[x for x in trace if x['operation_id'] in missing],
        errors=errors,api=len(calls),end=end,confirmed=len(receipts),
        messages=dict(Counter(x['error']['message'] for x in q+w if x['status']!='ok'))))
    print('terminal reconciliation',len(missing),len(errors),len(calls),end,flush=True)
    driver=runpy.run_path(str(b/'source/tools/benchmark/run-competition.py'))
    tools=b/'build/Release'
    rec=driver['recovery'](copy,SimpleNamespace(timeout=2400,compact_delta='off'),
                           tools/'vector_bench.exe',tools/'job_runner.exe',73,c,w)
    ids=check_ledger(receipts,receipts,list(read_lines(copy/'latest-receipts.jsonl')),rec,end)
    peak=job(copy,'recover')
    require(inventory(src)==expected,'source changed during diagnostics')
    dump(dest/'verified.json',dict(at=now(),recovery=rec,ids=ids,peak=peak,unchanged=True,
        after=inventory(copy/'index'),limit=76546048,valid_for='postmortem on copy only'))
    print('recovery on separate copy',rec,peak,flush=True)

if __name__=='__main__':main()
