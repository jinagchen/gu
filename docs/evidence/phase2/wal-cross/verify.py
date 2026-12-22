"""Recheck pre-registrations, CTest and original artifacts without opening an engine."""
import argparse
import csv
from datetime import datetime
import hashlib
from pathlib import Path
import runpy
import sys
from xml.etree import ElementTree

repo = Path(__file__).resolve().parents[4]
checker = runpy.run_path(str(repo/'tests/index/wal-cross.py'))
read, sha, require = (checker[k] for k in ('read', 'sha', 'require'))


def path_stats(path):
    data = [line.split() for line in path.read_text().splitlines()]
    stats, = [r for r in data if r[0] == 'stats']
    first, second = [r for r in data if r[0] == 'search']
    require(first[4:8] == second[4:8], 'path mismatch')
    return ':'.join(stats[1:3] + stats[7:10] + first[4:8])


def inspect(batch, tag, mode, stage, seen):
    root = batch/'runs'/f'{tag}-{mode}-{stage}'
    reg = read(root/'registration.json')
    require(reg['stage'] == stage and reg['mode'] == mode and Path(reg['directory']) == root, root)
    require(sha(root/'registration.json') == (root/'registration.sha256').read_text(), 'plan hash')
    require(sha(root/'discovery.json') == reg['discovery'], 'CTest discovery hash')
    require(reg['binary'] == sha(batch/'build'/mode/'dynamic_engine_test.exe'), 'different executable')
    require((root/'exit.txt').read_text().strip() == '0', 'nonzero CTest exit')
    for name in ('console.log','ctest.log'):
        require((root/name).stat().st_size > 0, name)
    suite = ElementTree.parse(root/'tests.xml').getroot()
    tests = suite.findall('testcase')
    require([t.get('name') for t in tests] == reg['tests'] and len(tests) == len(set(reg['tests'])), 'test names')
    require(all(t.get('status') == 'run' and t.find('failure') is None and t.find('skipped') is None
                for t in tests), 'failed / skipped')
    cells = checker['CELLS'] if stage != 'related' else []
    require(reg['selected'] == cells and sorted(p.name for p in root.iterdir() if p.is_dir()) == cells, root)
    require(len(tests) == {'matrix': 8, 'related': 6, 'full': 32}[stage], 'incomplete suite')
    print(mode, stage, len(tests), round(sum(float(t.get('time')) for t in tests), 3), 'seconds', file=sys.stderr)
    results = []
    for cell in cells:
        d = root/cell
        result = checker['verify'](cell, d)
        require(result == read(d/'result.json') and result['config'] == mode, cell)
        require(result['instance'] not in seen, 'shared fixture')
        seen.add(result['instance'])
        case = read(d/'case.json')
        require(case['sha256'] == reg['binary'] and [case['before'], case['after']] == list(map(int, cell[1:])), cell)
        for phase, arg, switch in [('fault', cell[0], cell[1]), ('recover', 'recover', cell[2])]:
            event = read(d/(phase+'.exit.json'))
            require(event['argv'] == [case['binary'], '--wal-cross', arg, switch], 'child command')
            require(not (d/(phase+'.err')).read_bytes(), phase+' stderr')
        results.append(dict(stage=stage, run=root.name, **result, left=path_stats(d/'fault.log'), right=path_stats(d/'recover.log'),
                            target='upsert X@3 104B CRC32C OK', expected='C1 S2 -> S3 -> S4',
                            actual='C1 S2 -> S3 -> S4', values='X3=-100 Y2=99 Z4=-99 (x8)',
                            fault_log=str(d/'fault.log'), recovery_log=str(d/'recover.log')))
    return reg['files'], results


def debug_repeat(batch, tag):
    """Only accept the predeclared whole-suite repeat, and prove the original failure."""
    plan = read(batch/'meta/mixed-repeat-plan.json')
    first = batch/'runs'/f'{tag}-Debug-full'
    repeat = batch/'runs'/plan['repeat']
    require(plan['first'] == first.name and repeat.parent == first.parent and repeat != first, 'repeat plan')
    old, new = [read(p/'registration.json') for p in (first, repeat)]
    require(all(old[k] == new[k] for k in ('binary', 'files', 'tests', 'selected', 'mode', 'stage', 'runner')),
            'changed test inputs')
    require(sha(first/'registration.json') == (first/'registration.sha256').read_text() and
            sha(first/'discovery.json') == old['discovery'] and new['binary'] == plan['binary'].lower() and
            datetime.fromisoformat(old['at']) < datetime.fromisoformat(plan['at']) < datetime.fromisoformat(new['at']),
            'pre-registration')
    suite = ElementTree.parse(first/'tests.xml').getroot()
    tests = suite.findall('testcase')
    require((first/'exit.txt').read_text().strip() == '8' and len(tests) == 9 and
            [t.get('name') for t in tests] == old['tests'][:9] and
            [t.get('name') for t in tests if t.find('failure') is not None] == ['benchmark_mixed'],
            'unexpected first result')
    failed = batch/plan['failedPath']
    counters = read(failed/'counters.json')
    require(counters['measurement_end_sequence'] == '39' and
            counters['engine_counters']['merge_bytes_written'] == '0' and
            counters['engine_counters']['checkpoint_bytes_written'] == '75294', 'mixed counters')
    print('FAIL retained:', first, '8 passed, benchmark_mixed failed, 23 not run; repeat:', repeat, file=sys.stderr)
    return repeat.name.removesuffix('-Debug-full')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('batch', type=Path)
    parser.add_argument('tag')
    parser.add_argument('--debug-repeat', action='store_true', help='audit the recorded mixed failure and its full repeat')
    parser.add_argument('--out', type=Path, help='new CSV path (default: stdout)')
    args = parser.parse_args()
    batch = args.batch.resolve()
    seen, rows = set(), []
    reference = None
    for mode in ('Debug', 'Release'):
        for stage in ('matrix', 'related', 'full'):
            tag = debug_repeat(batch, args.tag) if args.debug_repeat and (mode, stage) == ('Debug', 'full') else args.tag
            files, results = inspect(batch, tag, mode, stage, seen)
            if reference is None:
                reference = files
            require(reference == files, 'test versions differ')
            rows.extend(results)
    require(len(seen) == 32, 'expected 32 distinct instances')
    for name, digest in reference.items():
        require(sha(batch/'source'/name) == digest, name)
    for name in ['tests/index/wal-cross.py', 'tests/index/dynamic-engine-test.cpp',
                 'tests/index/wal-cross.inl', 'CMakeLists.txt']:
        require(sha(batch/'source'/name) == hashlib.sha256(
            (repo/name).read_bytes().replace(b'\r\n', b'\n')).hexdigest(), 'verification source differs: '+name)
    stream = args.out.open('x', encoding='utf-8-sig', newline='') if args.out else sys.stdout
    try:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    finally:
        if args.out:
            stream.close()


if __name__ == '__main__':
    main()
