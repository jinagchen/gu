"""Advance the AC supplement at audited boundaries. Never retry a measured run."""
import argparse
import json
import msvcrt
import os
from pathlib import Path
import subprocess
import sys

from lineage import sources
from resume import ac, original, check_freeze, digest, dump, environment, now, read, require, run_one, STABLE, SENSITIVITY

HERE = Path(__file__).resolve().parent


def power(b):
    ac()
    require(not (b/'STOP').exists(), 'paused')
    since = read(b/'meta/da.start.json')['at']
    return json.loads(subprocess.check_output([
        'powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File',
        HERE/'ac-history.ps1', '-Since', since]))


def step(b, script, *args):
    power(b)
    print(now(), script, flush=True)
    subprocess.run([sys.executable, '-B', HERE/script, *args], check=True)


def checked(root, name):
    out = root/'evidence'/name
    r = read(out/'review.json')
    require(r['run']==root.name+'-'+name and r['integrity'] and r['score']=='pass'
            and r['continued']==r['acks']+1 and (out/'hashes.json').is_file(), 'incomplete '+name)
    require(not any(r[k] for k in ('missing','uncertain','incomplete','dropped','maintenance_errors',
                                   'io_errors','timeouts','review')), 'unsafe '+name)
    if 'b' in name:
        require(not r['failures'] and r['correct']=='pass' and r['coverage']==1 and not r['fallback'],
                'B requires diagnosis: '+name)
    if r['failures']:
        require(r['queue_only'] and 'a' in name, 'not queue-only '+name)
        proof = root/'meta'/(name+'-queue.json')
        if not proof.exists() and name in STABLE+SENSITIVITY:
            dump(proof, dict(at=now(), facts=r, sha=digest(out/'hashes.json'),
                 reason='Client queue only, no API call. Limits, versions, scoring, terminals, receipts and recovery audited. Failure retained.'))
        require(read(proof)['facts']==r, 'missing queue review '+name)
    return r


def series(b, reg, names, proof_file):
    proof = read(b/'meta'/proof_file)
    require(proof['candidate']==reg['frozen'] and proof['registration']==digest(b/'registration.json')
            and proof['order']==names and proof['commands']=={n:reg['commands'][n] for n in names},
            'incorrect series registration')
    for name in names:
        before = power(b)
        out = b/'evidence'/name
        if not out.exists():
            run_one(environment(b), name)
        r = checked(b, name)
        log = b/'meta'/(name+'-reviewed.json')
        if not log.exists():
            dump(log, dict(before=before, after=power(b), sha=digest(out/'review.json'),
                           raw=digest(out/'hashes.json'), registration=digest(b/'meta'/proof_file)))
        require(read(log)['sha']==digest(out/'review.json') and
                read(log)['raw']==digest(out/'hashes.json'), 'review changed '+name)
        if name in STABLE and 'b' in name:
            require(r['long']=='pass', 'stable veto: '+name)
        print(now(), name, 'reviewed', flush=True)


def advance(b, diag, stage):
    parent, roots = sources(b)
    require(parent==original and b!=parent, 'supplement only')
    os.environ['TEMP']=os.environ['TMP']=str(b/'temp')
    meta = b/'meta'
    power(b)
    reg = check_freeze(b)
    require(check_freeze(parent)['frozen']==reg['parent_candidate'] and
            reg['controller']==digest(HERE/'resume.py'), 'candidate or controller changed')
    for name in ('a0','b0','da','db'):
        r = checked(roots[name], name)
        require(r['detail']==name.startswith('d') and r['background']==14 and
                r['seconds']==1800 and r['formal'], name)
        if name=='b0':
            require(r['long']=='pass', 'B0 veto')
    if stage=='diagnose':
        diag.mkdir()
        dump(diag/'ac.json', power(b))
        step(b, 'export.py', b, diag/'tables')
        step(b, 'audit_faults.py', parent, diag/'faults')
        step(b, 'dependencies.py', parent, diag/'dependencies.json')
        step(b, 'quality.py', parent, 'b0', diag/'quality')
    require(len(read(diag/'faults/result.json')['results'])==4 and
            read(diag/'quality/result.json')['pass'], 'faults or quality veto')
    deps = read(diag/'dependencies.json')
    require(deps['boost_headers'] and deps['packages']['numpy']['hashed'], 'dependency evidence')
    if not (meta/'stability-freeze.json').exists():
        step(b, 'stability.py', b, diag)
    freeze = read(meta/'stability-freeze.json')
    require(freeze['mechanism_ok'] and freeze['same_snapshot_loss']<=.005 and
            freeze['quality_sha']==digest(diag/'quality/result.json') and
            all(v['sha']==digest(roots[k]/'evidence'/k/'review.json')
                for k,v in freeze['measured'].items()), 'mechanism veto')
    series(b, reg, STABLE, 'stability-freeze.json')
    if not (meta/'16-registration.json').exists():
        step(b, 'register16.py', b)
    sensitivity = read(meta/'16-registration.json')
    require(sensitivity['reason']=='row_limit' and sensitivity['proof'], '16 MiB withheld')
    series(b, reg, SENSITIVITY, '16-registration.json')
    step(b, 'export.py', b, diag/'final-tables')
    dump(diag/'completed.json',power(b))


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('batch', type=Path)
    parser.add_argument('diagnosis', type=Path)
    parser.add_argument('stage', choices=['diagnose','resume'])
    args = parser.parse_args()
    with (original/'meta/serial.lock').open('a+b') as lock:
        msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        advance(args.batch.resolve(), args.diagnosis.resolve(), args.stage)
