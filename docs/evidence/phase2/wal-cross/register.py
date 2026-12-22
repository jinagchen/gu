"""Bind the expected outcomes, discovered tests, binary and LF tree before CTest."""
from datetime import datetime
from pathlib import Path
import hashlib
import json
import sys

batch, dest, mode, stage, cell = sys.argv[1:]
b, d = Path(batch), Path(dest)
raw = (d/'discovery.json').read_bytes()
discovered = json.loads(raw.decode('utf-16') if raw.startswith(b'\xff\xfe') else raw.decode('utf-8-sig'))
names = [t['name'] for t in discovered['tests']]
cells = 'F00 F01 F10 F11 K00 K01 K10 K11'.split()
expected = {'single': [cell], 'related': [], 'matrix': cells, 'full': cells}[stage]
if len(names) != {'single': 1, 'related': 6, 'matrix': 8, 'full': 32}[stage] or len(names) != len(set(names)):
    raise ValueError(names)
if [i[10:] for i in names if i.startswith('wal_cross_')] != expected:
    raise ValueError(names)


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


files = {p.relative_to(b/'source').as_posix(): digest(p) for p in (b/'source').rglob('*') if p.is_file()}
before = b/'meta/before.json'
old = json.loads(before.read_bytes()) if before.exists() else {}
diff = {k: [old.get(k), files.get(k)] for k in sorted(old.keys() | files.keys()) if old.get(k) != files.get(k)}
if old and any(k not in ('CMakeLists.txt', 'tests/index/dynamic-engine-test.cpp', 'tests/index/wal-cross.inl',
                         'tests/index/wal-cross.py') and not k.startswith('docs/evidence/phase2/wal-cross/') for k in diff):
    raise ValueError('out-of-scope diff')
plan = dict(at=datetime.now().astimezone().isoformat(), mode=mode, stage=stage, directory=str(d), tests=names,
            matrix=cells, selected=expected, configurations=['Debug','Release'],
            operations=['insert X=940001 [100]*8 @1; checkpoint C1 generation 2', 'insert Y=940002 [99]*8 @2',
                        'upsert X [-100]*8 @3; 104 bytes after Y, no receipt', 'insert Z=940003 [-99]*8 @4 on copy'],
            F='exit 0; FALSE ERROR_WRITE_FAULT 29; io_error may_have_applied 3; probe recovery_required none no sequence; Close io_error 29',
            K='exit 73 inside successful real sync before API return',
            recovery='exit 0, C1 WAL [2,3] S3; X3 Y2; old nearest Y2 new nearest X3; Z4; source unchanged',
            paths='left/right: 0 graph=1 no replica; 1 bound=1 scanned=1; queries k10',
            deadlines_s=dict(checkpoint=5, cold=5, child=10, ctest_cell=30),
            binary=digest(b/'build'/mode/'dynamic_engine_test.exe'), runner=digest(Path(__file__)),
            discovery=digest(d/'discovery.json'), files=files, diff=diff)
p = d/'registration.json'
with p.open('x') as f:
    json.dump(plan, f, indent=2)
(d/'registration.sha256').write_text(digest(p))
print(mode, stage, len(names), digest(p))
