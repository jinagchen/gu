"""Compare the actual checkout to both P0 freezes and the pre-task LF inventory."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys


def sha(data):
    return hashlib.sha256(data).hexdigest()


def normalized(path):
    data = path.read_bytes()
    return data if b'\0' in data else data.replace(b'\r\n', b'\n')


def read(path):
    return json.loads(path.read_bytes())


repo = Path(__file__).resolve().parents[4]
b = Path(sys.argv[1]).resolve()
parent = Path('D:/rf-p0-1219-172247')
ac = Path('D:/rf-p0-20261220-122930')
prior = read(b/'meta/before.json')
initial = read(b/'meta/baseline.json')
frozen = parent/'meta/frozen.json'
new = ac/'meta/frozen.json'
stable = ac/'meta/stability-freeze.json'
if not (initial['original'] == sha(frozen.read_bytes()) == read(parent/'registration.json')['frozen']
        == read(ac/'registration.json')['parent_candidate'] and initial['stability'] == sha(stable.read_bytes())
        and initial['supplement'] == sha(new.read_bytes()) == read(stable)['candidate'] == read(ac/'registration.json')['frozen']):
    raise ValueError('P0 identity mismatch')
source = {Path(k).relative_to(parent/'source').as_posix(): v for k,v in read(frozen).items()
          if Path(k).is_relative_to(parent/'source')}
if not all(prior[k] == h == sha((parent/'source'/k).read_bytes()) for k,h in source.items()):
    raise ValueError('initial snapshot is not P0')
paths = subprocess.check_output(['git', 'ls-files', '-co', '--exclude-standard', '-z'], cwd=repo)
actual = {k: sha(normalized(repo/k)) for k in paths.decode().strip('\0').split('\0')}
diff = {k: [prior.get(k), actual.get(k)] for k in sorted(actual.keys() | prior.keys()) if prior.get(k) != actual.get(k)}
allowed = {'CMakeLists.txt','tests/index/dynamic-engine-test.cpp','tests/index/wal-cross.py','tests/index/wal-cross.inl'}
for key in diff:
    if key not in allowed and not key.startswith('docs/evidence/phase2/wal-cross/'):
        raise ValueError(key)
original = normalized(b/'before/CMakeLists.txt')
current = normalized(repo/'CMakeLists.txt')
start = current.index(b'if(EXISTS "${AGENT_IO_TEST_PYTHON}")\n    foreach(cell F00')
end = current.index(b'endif()\n', start) + len(b'endif()\n')
if current[:start]+current[end:] != original or b'target_' in current[start:end]:
    raise ValueError('non-test CMake changes')
if subprocess.check_output(['git','rev-parse','HEAD'], cwd=repo) != (b/'meta/head.txt').read_bytes() or \
        subprocess.check_output(['git','diff','--cached'], cwd=repo) != (b/'meta/index.patch').read_bytes():
    raise ValueError('HEAD or staging changed')
print(json.dumps(dict(original=initial['original'], supplement=initial['supplement'], stability=initial['stability'],
                      frozen_count=len(source), before_count=len(prior), production_changes=[],
                      cmake='test registration only', changes=diff),indent=2))
