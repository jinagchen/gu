"""Replay raw audits for a supplement without running the engine or writing to a run."""
import msvcrt
from pathlib import Path
import sys

from lineage import sources

batch, name, out = Path(sys.argv[1]).resolve(), sys.argv[2], Path(sys.argv[3]).resolve()
parent, roots = sources(batch)
sys.path.insert(0,str(parent/'source/tools/benchmark'))
from phase2 import check_freeze, inventory, read, dump, require, run_audit
from phase2_audit import review

with (parent/'meta/serial.lock').open('a+b') as lock:
    msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
    root = roots[name]
    require(not out.exists() and not any(out.is_relative_to(p/k) for p in (batch,parent)
            for k in ('runs','source','build','preflight','evidence')), 'need new output')
    reg = check_freeze(root)
    run, proof = root/'runs'/name, root/'evidence'/name
    require(inventory(run)==read(proof/'hashes.json'), 'raw hash mismatch')
    summary = run_audit(run,out)
    actual = review(run,out,summary,reg['commands'][name],reg)
    dump(out/'review.json',actual)
    require(actual==read(proof/'review.json'), 'review changed')
    print(actual['run'],'reproduced')
