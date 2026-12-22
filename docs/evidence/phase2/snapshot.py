from pathlib import Path
import sys, subprocess, hashlib, json
root = Path(sys.argv[1]) / 'source'
files = subprocess.check_output(['git','ls-files','-co','--exclude-standard','-z']).decode().strip(chr(0)).split(chr(0))
manifest = {}
for name in files:
    p = Path(name)
    target = root / p
    data = p.read_bytes()
    if b'\0' not in data:
        data = data.replace(b'\r\n', b'\n')
    manifest[name] = hashlib.sha256(data).hexdigest()
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists() or target.read_bytes() != data:
        target.write_bytes(data)
extra = [str(p) for p in root.rglob('*') if p.is_file() and p.relative_to(root).as_posix() not in manifest]
if extra:
    raise ValueError(extra)
with open(sys.argv[2] + '-source.json','x') as f:
    json.dump(manifest, f, indent=2)
