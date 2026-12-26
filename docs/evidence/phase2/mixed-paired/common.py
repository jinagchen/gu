from pathlib import Path as P
import os,sys,datetime as dt,hashlib,shutil,json,subprocess as sp,re,time
if not __debug__:raise RuntimeError('no -O')
h=P('D:/rf-mixed-20261221-175042')
old={'A':h/'base','B':h/'fix01'}
roots=['21ce02fa0ac363d8b690bd13553c75c5908234c8c50af8fb770feac0a1fdcb35','b5829e2b858a6c558a8f90e8f53978996c64a105a96b5e62f10e85e7e8c2a01f']
plans=['1c101b040a04a6d6a7376102c551abf204aa518c3187c4bc108e4bbb42248b5c','fbabd466f5d22ec96e9a2f7e6292f235f01fd64c39d2b54fb9f3bb34801f6063']
cm=P('C:/Program Files/Microsoft Visual Studio/2022/Community/Common7/IDE/CommonExtensions/Microsoft/CMake/CMake/bin')
dep=P('D:/rf-rc-20261210');py=dep/'evaluation-env/Scripts/python.exe';agent=dep/'agent-env/Scripts/python.exe';boost=dep/'offline-package/vendor/boost'
modes=['Debug','Release'];targets=['vector_bench','vector_build','job_runner']
def sha(p):
 with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def read(p):return json.loads(p.read_bytes())
def save(p,x):
 with p.open('x',encoding='utf8') as f:json.dump(x,f,ensure_ascii=False,indent=1)
def freeze(p,x):
 save(p,x)
 with p.with_suffix('.sha256').open('x') as f:f.write(sha(p))
def frozen(p):
 assert sha(p)==p.with_suffix('.sha256').read_text().strip();return read(p)
def now():return dt.datetime.now().astimezone().isoformat()
def tree(p):return {f.relative_to(p).as_posix():sha(f) for f in sorted(p.rglob('*')) if f.is_file()}
def env(t):
 t.mkdir(parents=True);d={k:v for k,v in os.environ.items() if not re.match('RF_|RECALLFLOW|AGENT_IO|CTEST_|PYTHONPATH|PYTHONHOME|.*(FAULT|OBSERVE|INJECT|HANDSHAKE|MEET)',k,re.I)}
 return dict(d,TEMP=str(t),TMP=str(t),PYTHONUTF8='1',PYTHONDONTWRITEBYTECODE='1',OPENBLAS_NUM_THREADS='1')
def space(p,g):
 v=shutil.disk_usage(p).free;assert v>=max(41,40+g)*2**30,v;return v
def git(*args):return sp.check_output(['git',*args]).decode('utf8').strip('\0\n')
def checkout():return {n:sha(P(n)) for n in git('ls-files','-co','--exclude-standard','-z').split('\0') if not n.startswith('docs/evidence/phase2/mixed-paired/')}
def origin():
 src={}
 for i,(a,d) in enumerate(old.items()):
  assert sha(d/'meta/plan.json')==plans[i]
  for m in modes:assert sha(d/f'meta/{m}-orig-source.json')==roots[i]
  src[a]=read(d/'meta/Debug-orig-source.json');assert src[a]==tree(d/'source')
  assert read(d/'meta/plan.json')['inputs']==read(old['A']/'meta/plan.json')['inputs']
 assert src['A'].keys()==src['B'].keys() and sorted(k for k,v in src['A'].items() if src['B'][k]!=v)==['src/engine/engine.cpp','src/engine/maintenance_test_hook.hpp','tests/index/dynamic-engine-test.cpp']
 return src
def prep(b):
 for f in [cm/'cmake.exe',cm/'ctest.exe',py,agent,boost/'boost/json/src.hpp']:assert f.is_file()
 meta=b/'meta';src=origin();print('verified',len(src['A']),flush=True)
 freeze(meta/'before.json',dict(at=now(),repo=str(P.cwd()),head=git('rev-parse','HEAD'),branch=git('branch','--show-current'),status=git('status','--porcelain=v2','-uall'),staged=git('diff','--cached','--name-status'),files=checkout(),free=space(b,6),estimate='4 x 1 GiB build+source, 60 x 16 MiB runs, 1 GiB margin (historical full build 695 MB, 4.6 MB/run)',history=tree(h)))
 for phase in ['formal','diag']:
  for a,d in old.items():
   p=b/phase/a
   for n in ['build','temp','meta']:(p/n).mkdir(parents=True)
   shutil.copytree(d/'source',p/'source');assert tree(p/'source')==src[a] and all((p/'source'/n).stat().st_nlink==1 for n in src[a]);print(phase,a,'copied',flush=True)
if __name__=='__main__':prep(P(sys.argv[1]).resolve())
