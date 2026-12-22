from diag_plan import *
name=sys.argv[1];assert name in ['D1','D2','D3'];folder=b/('diag3' if name=='D3' else 'diag');r=folder/'runs'/name;r.mkdir();os.environ.update(TEMP=str(folder/'temp'),TMP=str(folder/'temp'),PYTHONUTF8='1',PYTHONDONTWRITEBYTECODE='1',OPENBLAS_NUM_THREADS='1');os.environ.pop('RF_MEET',None)
if name!='D1':os.environ['RF_MEET']='1'
assert sha(meta/'plan.json')==(meta/'plan.sha256').read_text();plan=read(b/'base/meta/plan.json');c=[x.replace((b/'base').as_posix(),folder.as_posix()) for x in plan['tests']['Debug']['command']];c[c.index('--output-parent')+1]=r.as_posix();c+=['--query-fraction','80']
launcher='''import runpy,sys,os,subprocess
from pathlib import Path
real=subprocess.run
def intercept(args,**kw):
 if '--job-metrics' in args:
  args=args+['--observe','detail'];kw['cwd']=Path(args[args.index('--output')+1]);print('bench',args,kw['cwd'],flush=True)
 return real(args,**kw)
subprocess.run=intercept
sys.argv=sys.argv[1:];runpy.run_path(sys.argv[0],run_name='__main__')
'''
c=[c[0],'-B','-c',launcher,*c[1:]]
source=folder/'source';assert read(folder/'meta/source.json')=={x.relative_to(source).as_posix():sha(x) for x in source.rglob('*') if x.is_file()};assert shutil.disk_usage(b).free>41<<30
freeze(r/'registration.json',dict(argv=c,time=now(),source=sha(folder/'meta/source.json'),binary=exe(folder,'Debug'),meet=name!='D1',plan=sha(meta/'plan.json')))
with (r/'console.log').open('xb') as f:rc=sp.run(c,stdout=f,stderr=sp.STDOUT,timeout=120).returncode
(r/'exit.txt').write_text(str(rc));print((r/'console.log').read_text()[-1100:]);a,=r.glob('mixed-*/mix-80');print(a);check(a,plan['inputs']['80']);print(read(a/'observation.json'));print((a/'probe.csv').read_text().splitlines()[0]);assert not rc
