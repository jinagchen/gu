"""CTest parent and read-only verifier for the two FORMAT-1 fault boundaries."""
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import uuid

CELLS = 'F00 F01 F10 F11 K00 K01 K10 K11'.split()
X, Y, Z = 940001, 940002, 940003
WRITES = [(1, X, 100), (1, Y, 99), (2, X, -100), (1, Z, -99)]


def require(ok, message):
    if not ok:
        raise ValueError(message)


def save(path, data):
    with path.open('x', encoding='utf8') as f:
        json.dump(data, f, indent=2)


def read(path):
    return json.loads(path.read_bytes())


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inventory(root):
    files = {}
    for p in sorted(root.rglob('*')):
        require(not p.is_symlink() and not p.is_junction(), str(p))
        if p.is_file():
            s = p.stat()
            require(s.st_nlink == 1, 'linked file: '+str(p))
            files[p.relative_to(root).as_posix()] = [s.st_size, sha(p)]
    return files


def crc32c(data):
    state = 0xffffffff
    for byte in data:
        state ^= byte
        for _ in range(8):
            state = (state >> 1) ^ (0x82f63b78 if state & 1 else 0)
    return state ^ 0xffffffff


def frames(root, instance, last):
    """No engine codec or recovery output is used as the frame oracle."""
    require(crc32c(b'123456789') == 0xe3069283, 'CRC32C self-check')
    records = {}
    for path in (root/'wal').glob('*.log'):
        data = path.read_bytes()
        magic, ver, length, identity, start, reserved, crc = struct.unpack('<8sII16sQ20sI', data[:64])
        require((magic, ver, length, identity, reserved, crc) ==
                (b'AGIOLOG1', 1, 64, uuid.UUID(instance).bytes, bytes(20), crc32c(data[:60])), path)
        require(len(data) > 64 and (len(data)-64) % 104 == 0, 'empty or torn WAL')
        for i, pos in enumerate(range(64, len(data), 104)):
            raw = data[pos:pos+104]
            seq = start+i
            require(1 <= seq <= last and seq not in records, 'sequence gap, extra or duplicate')
            op, ident, value = WRITES[seq-1]
            require(struct.unpack('<8sHHIQQQIIQQ', raw[:64]) ==
                    (b'AGIOWAL1', 1, op, 64, 104, seq, ident, 8, 0, 32, 0), 'wrong frame header')
            require(raw[64:96] == struct.pack('<8f', *([value]*8)), 'wrong payload')
            require(raw[96:] == struct.pack('<II', crc32c(raw[:96]), 0), 'bad CRC32C or padding')
            records[seq] = dict(file=path.name, offset=pos, op=op, id=ident, sequence=seq,
                                vector=[value]*8, crc32c=raw[96:100].hex(), length=len(raw))
    require(sorted(records) == list(range(2, last+1)), 'expected rotated tail following C=1')
    return [records[k] for k in sorted(records)]


def checkpoint(root):
    current = read(root/'CURRENT')
    manifest = root/current['manifest']
    require(manifest.resolve().is_relative_to(root.resolve()) and sha(manifest) == current['sha256'], 'CURRENT')
    m = read(manifest)
    require(current['instance_id'] == m['instance_id'] and current['format_version'] == m['format_version'] == 1
            and m['dimension'] == 8 and m['generation'] == '2' and m['live_count'] == '193'
            and m['checkpoint_sequence'] == m['wal_replay_after'] == '1', 'manifest mismatch')
    base, delta = m['segments']
    vectors = {}
    for seg, kind, count, version in [(base, 'base', 192, 0), (delta, 'flushed_delta', 1, 1)]:
        require(seg['kind'] == kind and int(seg['node_count']) == count and int(seg['generation']) == version+1
                and int(seg['covered_sequence']) == version, 'segment')
        d = root/'segments'/str(uuid.UUID(seg['uuid']))
        meta = d/'segment.json'
        require(meta.relative_to(root).as_posix() == seg['metadata']['path'] and
                sha(meta) == seg['metadata']['sha256'], 'segment digest')
        info = read(meta)
        require(info['segment_uuid'] == seg['uuid'] and info['layout'] == m['layout'] and
                {item['path'] for item in info['files']} == {'graph.bin', 'versions.bin'}, 'segment layout')
        for item in info['files']:
            f = d/item['path']
            require(f.stat().st_size == int(item['physical_bytes']) and sha(f) == item['sha256'], f)
        require(sha(d/'graph.bin') == seg['content_sha256'], 'graph digest')
        graph = (d/'graph.bin').read_bytes()
        versions = (d/'versions.bin').read_bytes()
        for row in range(count):
            ident, seq, node, pad = struct.unpack_from('<4Q', versions, 32*row)
            require(seq == version and node < count and pad == 0 and ident == (X if version else 500+row*3), 'version')
            start = node*info['row_bytes'] + info['layout']['vector_offset']
            vectors[ident] = (seq, struct.unpack_from('<8f', graph, start))
    require(vectors[X] == (1, (100,)*8) and not {Y, Z}.intersection(vectors), 'X checkpoint')
    return current, vectors


def transcript(path, enabled, vectors, recovered):
    rows = [line.split() for line in path.read_text().splitlines()]
    snap = 3 if recovered else 2
    # Open starts a process-local view at 1. Only the fault process publishes
    # the checkpoint. checkpoint() independently checks manifest generation 2.
    view = 1 if recovered else 2
    latest = dict(vectors)
    latest[Y] = (2, (99,)*8)
    if recovered:
        latest[X] = (3, (-100,)*8)
    def expect(*values):
        actual = rows.pop(0)
        require(actual == list(map(str, values)), (actual, 'expected', values))

    def gets(ids, sequence):
        for ident in ids:
            version, vector = latest[ident]
            expect('get', ident, version, sequence, *map(int, vector))

    if not recovered:
        expect('receipt', X, 1)
        expect('checkpoint', 1, 1, 2)
        expect('receipt', Y, 2)
        gets([X, Y], 2)
    stats = rows.pop(0)
    on = int(enabled)
    require(stats[0] == 'stats' and list(map(int, stats[1:9])) == [on, on, snap, 1, view, 2, on, on]
            and int(stats[9]) == on*int(recovered) and (int(stats[10]) > 0) == bool(on)
            and stats[11:] == ['194'], stats)
    for query in (100, -100):
        search = rows.pop(0)
        require(search[0] == 'search' and list(map(int, search[1:8])) == [query, snap, view, 1, on, on, 1-on]
                and int(search[8]) > 0, search)
        result = []
        for _ in range(10):
            label, key, version, distance = rows.pop(0)
            key = int(key)
            seq, vector = latest[key]
            require(label == 'neighbor' and int(version) == seq <= snap and
                    math.isclose(float(distance), sum((query-x)**2 for x in vector), rel_tol=1e-10), key)
            result.append((float(distance), key))
        require(result == sorted(result) and len({key for _, key in result}) == 10, result)
        if query == 100:
            require(result[0] == ((8, Y) if recovered else (0, X)), 'near old X')
            if recovered:
                require(all(key != X for _, key in result), 'old X leaked')
        elif recovered:
            require(result[0] == (0, X), 'new X missing')
    if recovered:
        gets([X, Y], 3)
        expect('receipt', Z, 4)
        latest[Z] = (4, (-99,)*8)
        gets([X, Y, Z], 4)
        expect('close', 'ok')
        require(not rows, rows)
    return rows


def verify_source(cell, d):
    src = d/'fixture/index'
    current, vectors = checkpoint(src)
    tail = frames(src, current['instance_id'], 3)
    require(tail[0]['file'] == tail[1]['file'] and tail[1]['offset'] == 168, 'wrong tail')
    file_id = str((src/'wal'/tail[1]['file']).stat().st_ino)
    fault, left, _ = cell
    rows = transcript(d/'fault.log', left, vectors, False)
    expected = [f'arm {fault} {file_id} 3 {X}', f'append {file_id} 3 {X} upsert 104 104 272']
    if fault == 'K':
        expected += [f'hit K 1 {file_id} after_real_flush_before_return 73']
    else:
        expected += [f'hit F 1 {file_id} before_return_false 29', 'target io_error 29 may_have_applied 3',
                     'get 940001 1 2'+' 100'*8, 'get 940002 2 2'+' 99'*8,
                     'probe recovery_required 0 none absent', 'blocked 1 2', 'close io_error 29 may_have_applied absent']
    require(rows == [line.split() for line in expected], (rows, expected))
    return dict(current=current, checkpoint=1, confirmed=2, frames=tail, file_id=file_id)


def verify(cell, d):
    reg = read(d/'case.json')
    require(reg['cell'] == cell and reg['config'] in ('Debug', 'Release'), 'wrong case')
    src, copy = d/'fixture/index', d/'copy'
    require(read(d/'before.json') == read(d/'copied.json') == inventory(src) == read(d/'after.json'), 'source changed')
    evidence = verify_source(cell, d)
    require(evidence == read(d/'source.json'), 'source mismatch')
    current, vectors = checkpoint(copy)
    require(current == evidence['current'], 'changed manifest')
    require(frames(copy, current['instance_id'], 4) == read(d/'continued.json'), 'continued WAL')
    transcript(d/'recover.log', cell[2], vectors, True)
    exits = [read(d/(phase+'.exit.json'))['code'] for phase in ('fault', 'recover')]
    require(exits == [73 if cell[0] == 'K' else 0, 0], exits)
    require(read(d/'final-copy.json') == inventory(copy), 'copy changed')
    return dict(config=reg['config'], cell=cell, instance=current['instance_id'],
                fault_exit=exits[0], recovery_exit=exits[1], hits=1, source_unchanged=True,
                effect='may_have_applied' if cell[0] == 'F' else 'no_reply',
                wal=[2, 3], replay=3, continued=4, verdict='pass')


def run(exe, cell):
    parent = os.environ.get('RF_WAL_CROSS_OUT')
    d = Path(parent)/cell if parent else Path(tempfile.mkdtemp(prefix='rf-wal-'))/cell
    d = d.resolve()
    d.mkdir(parents=True, exist_ok=False)
    print('WAL cross:', cell, d, flush=True)
    save(d/'case.json', dict(cell=cell, config=exe.parent.name, binary=str(exe), sha256=sha(exe),
                              before=int(cell[1]), after=int(cell[2]), writes=WRITES, child_timeout=10))

    def child(phase, setting, expected):
        name = 'recover' if phase == 'recover' else 'fault'
        argv = [str(exe), '--wal-cross', phase, setting]
        with (d/(name+'.log')).open('xb') as log, (d/(name+'.err')).open('xb') as err:
            proc = subprocess.run(argv, cwd=d, stdout=log, stderr=err, timeout=10,
                                  creationflags=subprocess.CREATE_NO_WINDOW)
        save(d/(name+'.exit.json'), dict(argv=argv, code=proc.returncode, expected=expected))
        require(proc.returncode == expected, (name, proc.returncode, 'expected', expected))

    child(cell[0], cell[1], 73 if cell[0] == 'K' else 0)
    src, copy = d/'fixture/index', d/'copy'
    before = inventory(src)
    save(d/'before.json', before)
    save(d/'source.json', verify_source(cell, d))
    shutil.copytree(src, copy)
    copied = inventory(copy)
    save(d/'copied.json', copied)
    require(copied == before and all(not (src/f).samefile(copy/f) for f in before), 'copy not independent')
    try:
        child('recover', cell[2], 0)
    finally:
        save(d/'after.json', inventory(src))
    save(d/'continued.json', frames(copy, read(copy/'CURRENT')['instance_id'], 4))
    save(d/'final-copy.json', inventory(copy))
    result = verify(cell, d)
    save(d/'result.json', result)
    print(json.dumps(result))


if __name__ == '__main__':
    command, path, name = sys.argv[1:]
    require(name in CELLS and command in ('run', 'verify'), 'usage: run EXE CELL | verify DIR CELL')
    if command == 'run':
        run(Path(path).resolve(), name)
    else:
        result = verify(name, Path(path))
        require(read(Path(path)/'result.json') == result, 'result differs')
        print(json.dumps(result))
