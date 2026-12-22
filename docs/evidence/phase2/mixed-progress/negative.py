"""Simulate omissions in memory only; never move, truncate or edit evidence."""
from pathlib import Path
import sys
from unittest.mock import patch
import audit

batch = Path(sys.argv[1]).resolve()
run = batch / 'fix01/runs/Debug-01'
scene = Path(audit.read(run/'binding.json')['folder']) / 'mix-80'
original = Path.read_bytes

for problem, path in [('missing round', run), ('missing log', run/'ctest.log'),
                      ('lost receipt', scene/'receipts.jsonl')]:
    def filtered(p):
        if p == path or path in p.parents:
            if problem == 'lost receipt':
                return original(p).split(b'\n', 1)[1]
            raise FileNotFoundError(p)
        return original(p)

    with patch.object(Path, 'read_bytes', filtered):
        try:
            audit.main(batch, None)
        except (AssertionError, FileNotFoundError) as e:
            assert str(path) in str(e), (problem, e)
            print('rejected', problem, path)
        else:
            raise RuntimeError('unexpected pass: ' + problem)
