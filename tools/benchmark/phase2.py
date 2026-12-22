"""Append-only SIFT1M phase-two controller. Every run starts from the same sealed graph."""
from pathlib import Path
import argparse
import json
import os
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from types import SimpleNamespace

from initial_graph import digest, read, require, verify
from phase1 import driver, execute, LIMITS, now
from phase1_audit import dump, run_audit
from phase1_capacity import fingerprint, preflight

P1 = Path('D:/rf-p1-1216-1549')
SEED = 'd2e8e0bd8b2f11db4ea07bd7bcbe4a8daf803f0febf9474addc021bafe56c764'
SHORT = '4dc6880f3d6608d15dced6ee8a5f75b569be5e52a3126ed5b9157b40770b55d4'
ORDER = 'ia ib sa1 sb1 sb2 sa2 sa3 sb3 a0 b0 da db'.split()
STABLE = 'a1 b1 b2 a2 a3 b3'.split()
SENSITIVITY = ['xa','xb']


def environment(batch):
    args = read(P1/'meta/c14.start.json')['argv']
    return SimpleNamespace(batch=batch, dataset=Path(args[args.index('--dataset')+1]),
        diskann=Path(args[args.index('--diskann')+1]), reuse_seed=P1/'seed', seed_sha256=SEED,
        seed_converter=P1/'build/Release/vector_build.exe', diskann_search_gb=.02, diskann_build_gb=.25)


def command(a, name):
    ms = 40000 if name.startswith('i') else 240000 if name.startswith('s') else 1800000
    mib = 16 if name in SENSITIVITY else 14
    cmd = driver(a, name, mib, ms, a.batch/'runs'/name) + [
        '--reuse-seed', a.reuse_seed, '--seed-sha256', SEED, '--seed-converter', a.seed_converter,
        '--observe', 'detail' if name.startswith('d') else 'events',
        '--compact-delta', 'on' if 'b' in name else 'off', '--registration', a.batch/'registration.json',
        '--preflight', a.batch/'preflight']
    if ms == 1800000:
        cmd.append('--formal')
    return list(map(str, cmd))


def inventory(root):
    return {p.relative_to(root).as_posix(): digest(p) for p in sorted(root.rglob('*')) if p.is_file()}


def verify_inputs(root, template):
    cfg = read(root/'run-config.json')
    for k, sha in cfg['dataset']['sha256'].items():
        require(sha == digest(root/cfg['dataset'][k]) == digest(template/cfg['dataset'][k]), k)
    require(fingerprint(root)[0] == fingerprint(template)[0], 'payload or trace drift')


def freeze(a):
    b = a.batch
    require(shutil.disk_usage(b).free > 75 * 2**30, 'insufficient disk')
    verify(a)
    tests = {}
    for mode in ['Debug','Release']:
        junit = max((b/'meta').glob(f'{mode}-*-tests.xml'), key=lambda p:p.stat().st_mtime)
        suite = ET.parse(junit).getroot()
        require(int(suite.attrib['tests']) >= 24 and all(int(suite.attrib[k]) == 0
                for k in ['failures','skipped','disabled']), 'incomplete tests ' + mode)
        tests[mode] = dict(name=junit.name, sha=digest(junit), counts=suite.attrib)
        snapshot = read(junit.with_name(junit.name.replace('-tests.xml','-source.json')))
        for name, sha in snapshot.items():
            if name.startswith('tools/benchmark/phase2'):
                continue  # offline orchestration is frozen separately below
            if name.startswith(('src/', 'include/', 'tests/','evaluation/','configs/','tools/')) or name == 'CMakeLists.txt':
                require(digest(b/'source'/name) == sha, 'rebuild required: '+name)
    for ms in (40000,240000,1800000):
        dest = b/'preflight'/str(ms)
        cmd = driver(a, 'pre'+str(ms), 14, ms, dest) + ['--prepare-only']
        require(execute(b, 'pre'+str(ms), cmd) == 0, 'preflight failed')
        if ms != 40000:
            verify_inputs(dest, P1/'preflight'/str(ms))
    fp = preflight(b/'preflight')
    require(fp['short']['body'] == SHORT and fp['long']['distinct'] == 8630, 'trace')
    tools = [a.diskann, *a.diskann.parent.glob('*.dll'), a.seed_converter, Path(sys.executable),
             a.dataset/'dataset.json', b/'build/CMakeCache.txt']
    files = {str(p): digest(p) for p in tools}
    for root in ('source','build/Release','build/Debug','preflight'):
        files.update({str(b/root/k):v for k,v in inventory(b/root).items()})
    dump(b/'meta/frozen.json', files)
    commands = {n:command(a,n) for n in ORDER+STABLE+SENSITIVITY}
    path = b/'registration.json'
    dump(path, dict(registered_at=now(), head=read(P1/'registration.json')['candidate']['head'],
         frozen=digest(b/'meta/frozen.json'), tests=tests, preflight=fp, order=ORDER,
         conditional_stable=STABLE, conditional_16=SENSITIVITY, commands=commands,
         rules='source/docs/phase2-task.md sections 3-7 in full; no substitution. 40s integration only.',
         limits='single output; cold <=16 segments/16384 rows, <=4096 each; 30s, no retries',
         primary='last 600s scheduled successful queries: demands and nearest-rank e2e p99; paired median >=20%,10% and > relative A range',
         stop='Identity, budget, incorrect version, loss, uncertainty, recovery or missing evidence: isolate. Only fully reconciled queue rejection may proceed to diagnosis.',
         **LIMITS))
    dump(b/'registration.sha256.json', dict(sha256=digest(path)))


def check_freeze(b):
    path = b/'registration.json'
    require(digest(path) == read(b/'registration.sha256.json')['sha256'], 'registration changed')
    reg = read(path)
    require(digest(b/'meta/frozen.json') == reg['frozen'], 'inventory changed')
    for p, sha in read(b/'meta/frozen.json').items():
        require(digest(Path(p)) == sha, 'candidate changed: '+p)
    return reg


def run_one(a, name):
    from phase2_audit import review
    b = a.batch
    reg = check_freeze(b)
    argv = command(a, name)
    require(argv == reg['commands'][name], 'argv drift')
    run, out = b/'runs'/name, b/'evidence'/name
    require(not run.exists() and not out.exists(), 'never retry an existing run')
    code = execute(b, name, argv)
    try:
        summary = run_audit(run, out)
        result = review(run, out, summary, argv, reg)
        require(code == int(bool(read(run/'competition.json')['gate_failures'] or
                                 read(run/'competition.json')['threshold_failures'])), 'unexpected exit')
        dump(out/'review.json', result)
        print(name, result, flush=True)
    finally:
        out.mkdir(exist_ok=True)
        dump(out/'hashes.json', inventory(run))
    return result


def dispatch(a, group, single):
    b = a.batch
    reg = check_freeze(b)
    if group == 'stable':
        require(read(b/'evidence/b0/review.json')['long'] == 'pass', 'B0 failed')
        approval = read(b/'meta/stability-freeze.json')
        require(approval['candidate'] == reg['frozen'] and approval['mechanism_ok'] and
                approval['same_snapshot_loss'] <= .005, 'no mechanism clearance')
    if group == 'sensitivity':
        proof = read(b/'meta/16-registration.json')
        require(proof['candidate'] == reg['frozen'] and proof['reason'] in
                ('row_limit','no_pair','workspace_busy','slots'), 'no workspace evidence')
    names = ORDER + dict(primary=[], stable=STABLE, sensitivity=SENSITIVITY)[group]
    for name in names:
        if (b/'STOP').exists():
            raise RuntimeError('paused between runs')
        out = b/'evidence'/name
        if out.exists():
            require((out/'hashes.json').exists(), 'unfinished run: '+name)
            r = read(out/'review.json')
        else:
            require(not single or single == name, 'next case is '+name)
            r = run_one(a, name)
        require(r['integrity'], 'isolate '+name)
        if name.startswith(('i','s')):
            require(r['clean'], 'short run requires diagnosis: '+name)
        if name == 'ia' and not (b/'meta/negatives.json').exists():
            from phase2_negative import negatives
            negatives(b, b/'runs/ia', b/'meta/negatives.json')
        if single == name:
            return


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('batch', type=Path)
    parser.add_argument('action', choices=['freeze','primary','stable','sensitivity','audit'])
    parser.add_argument('--case', choices=ORDER+STABLE+SENSITIVITY)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    b = args.batch.resolve()
    a = environment(b)
    if args.action == 'freeze':
        freeze(a)
    elif args.action == 'audit':
        from phase2_audit import review
        reg = read(b/'registration.json')
        run = b/'runs'/args.case
        require(inventory(run) == read(b/'evidence'/args.case/'hashes.json'), 'changed run')
        result = run_audit(run, args.out)
        dump(args.out/'review.json', review(run, args.out, result, reg['commands'][args.case], reg))
    else:
        dispatch(a, args.action, args.case)


if __name__ == '__main__':
    main()
