"""Supplemental audit, dated at collection. Not the original candidate registration."""
import base64
from importlib.metadata import distribution
from pathlib import Path
import re
import sys

batch, destination = map(Path, sys.argv[1:3])
sys.path.insert(0,str(batch/'source/tools/benchmark'))
from phase2 import read, dump, digest, now, require

build = batch/'build'
cmake = (build/'CMakeCache.txt').read_text(encoding='utf-8')
def cache(key):
    return Path(re.search(r'^'+key+r':[^=]+=(.*)$',cmake,re.M)[1])


def compiler_inputs():
    paths = set()
    for logfile in build.glob('*.dir/*/*.tlog/*.read.1.tlog'):
        if logfile.name.lower() not in ('cl.read.1.tlog', 'link.read.1.tlog'):
            continue
        for row in logfile.read_text(encoding='utf-16').splitlines():
            if not row.startswith('^') and Path(row).is_absolute():
                paths.add(Path(row))
    return sorted(paths)


boost = cache('AGENT_IO_BOOST_INCLUDE')
package = boost.parents[1]/'package-manifest.json'
expected = {Path(k):v for k,v in read(package)['files'].items() if k.startswith('vendor/boost/')}
deps = {str(p):digest(p) for p in compiler_inputs() if not p.is_relative_to(batch) and p.is_file()}
headers = {Path(k).relative_to(package.parent):sha for k,sha in deps.items() if Path(k).is_relative_to(boost)}
require(headers and all(expected.get(k)==sha for k,sha in headers.items()),'Boost drift')
compiler, = (build/'CMakeFiles').glob('*/CMakeCXXCompiler.cmake')
cl = Path(re.search(r'set\(CMAKE_CXX_COMPILER "([^"]+)"',compiler.read_text())[1])
cm = cache('CMAKE_COMMAND')
for p in [cm, cm.with_name('ctest.exe'), cl, cl.with_name('link.exe'), package, Path(sys.executable),
          Path(sys.base_prefix)/'python312.dll', build/'vector_bench.dir/Release/config.obj',
          build/'vector_bench.dir/Release/engine-target.obj']:
    deps[str(p)] = digest(p)

packages = {}
for line in (batch/'source/evaluation/requirements.lock.txt').read_text().splitlines():
    if not line.strip() or line.startswith('#'):
        continue
    name, version = line.split('==')
    dist = distribution(name)
    require(dist.version==version, 'version drift '+name)
    count = 0
    for item in dist.files:
        if not item.hash or item.hash.mode!='sha256':
            continue
        p = Path(dist.locate_file(item)).resolve()
        sha = digest(p)
        require(base64.urlsafe_b64encode(bytes.fromhex(sha)).decode().rstrip('=')==item.hash.value,
                'wheel file drift '+str(p))
        deps[str(p)] = sha
        count += 1
    require(count, 'no wheel hashes '+name)
    packages[name] = dict(version=version, hashed=count)

dump(destination, dict(checked=now(), script=digest(Path(__file__)), boost_headers=len(headers),
    packages=packages, note='Post-build capture of present MSBuild inputs, tools and locked wheel files.',
    files=deps))
print('Dependency audit:',len(headers),'Boost headers,',len(packages),'Python packages,',len(deps),'files')
