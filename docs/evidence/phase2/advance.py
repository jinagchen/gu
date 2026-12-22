"""Advance reviewed batch via frozen run_one, without overriding a single verdict."""
import msvcrt
from pathlib import Path
import sys

b = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(b / 'source/tools/benchmark'))
from phase2 import (ORDER, check_freeze, digest, dump, environment, now, read,
                    require, run_one, STABLE, SENSITIVITY)


def advance():
    reg = check_freeze(b)
    m = b / 'meta'
    identity = digest(b/'registration.json')
    require(identity == '447b171a745e43dfffc41050289a15df47101971a00076fe06697b249ff01a20', 'other batch')
    negative = read(m/'negatives.json')
    require(len(negative['rejected']) == 8 and not negative['maintenance'] and not negative['mean_ok_only'], 'controls')
    early = {}
    for name in ORDER[:8]:
        out = b/'evidence'/name
        r = read(out/'review.json')
        require(r['integrity'] and r['correct']=='pass' and not r['failures'] and
                (out/'hashes.json').is_file() and r['continued']==r['acks']+1, name)
        if not r['clean']:
            reason = {'ib':'ib-review.json', 'sb2':'sb2-startup.json'}[name]
            require((m/reason).is_file(), reason)
        early[name] = {k:r[k] for k in ('read99','write99','team','recall','avg_blocks','coverage')}
    if not (m/'short-review.json').exists():
        dump(m/'short-review.json', dict(at=now(), cases=early, controller=digest(Path(__file__)),
             registration=identity, note='ib/sb2 failed, retained. Gen1 latency before checkpoint; cause unknown. '
             'No repeat in sb3. Full coverage, no new errors, stable demand. Screen only.'))
    cases = ORDER[8:]
    mode = sys.argv[2] if len(sys.argv)>2 else 'screen'
    if mode in ('stable','sensitivity'):
        if mode=='stable':
            proof = read(m/'stability-freeze.json')
            require(read(b/'evidence/b0/review.json')['long']=='pass' and proof['mechanism_ok'] and
                    proof['same_snapshot_loss']<=.005, 'stability withheld')
            cases += STABLE
        else:
            proof = read(m/'16-registration.json')
            require(proof['reason'] in ('row_limit','no_pair','workspace_busy','slots'), '16 withheld')
            cases += SENSITIVITY
        require(proof['candidate']==reg['frozen'], 'candidate mismatch')
    else:
        require(mode=='screen','mode')
    for name in cases:
        if (b/'STOP').exists():
            break
        out = b/'evidence'/name
        r = read(out/'review.json') if out.exists() else run_one(environment(b), name)
        require(r['integrity'] and (out/'hashes.json').is_file(), 'isolate '+name)
        if r['queue_only']:
            require(r['score']=='pass' and r['failures']>0 and r['continued']==r['acks']+1 and
                    not any(r[k] for k in ['missing','uncertain','incomplete','dropped','maintenance_errors','io_errors','timeouts']), name)
            review = m/(name+'-queue.json')
            if not review.exists():
                dump(review, dict(at=now(), facts=r, sha=digest(out/'hashes.json'),
                     reason='Frozen review verified only client queue rejections, terminal coverage, limits, versions, scoring, receipts and recovery. Failure retained; diagnosis only.'))
            require(name not in STABLE, 'stability queue failure')
        print(name, 'reviewed', now(), flush=True)


with (b/'meta/serial.lock').open('a+b') as lock:
    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    advance()
