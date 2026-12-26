from common import *
def binaries(d,m):return {k:sha(d/'build'/m/(k+'.exe')) for k in targets}
def entry(d,m):return [str(cm/'ctest.exe'),'--test-dir',str(d/'build'),'-C',m,'-j','1','-R','^benchmark_mixed$','--no-tests=error']
def expected(d,m):
 ref=read(old['A']/'meta/plan.json')['tests'][m]
 ref['backtrace']=1 # CTest -R filters the backtrace graph
 return json.loads(json.dumps(ref).replace(old['A'].as_posix(),d.as_posix()))
def discover(d,m):
 t,=read(d/f'meta/{m}-discover.log')['tests'];assert t==expected(d,m) and dict((k['name'],k['value']) for k in t['properties'])['TIMEOUT']==120,t;return t

def build(b,phase):
 for a in 'AB':
  d=b/phase/a;meta=d/'meta';src=d/'source';out=d/'build';space(b,5 if phase=='formal' else 3)
  def call(tag,cmd):
   print(now(),phase,a,tag,flush=True);e=env(d/'temp'/tag);cmd=list(map(str,cmd))
   save(meta/(tag+'.json'),dict(argv=cmd,start=now(),cwd=str(d),temp=e['TEMP']))
   with (meta/(tag+'.log')).open('xb') as f:rc=sp.run(cmd,cwd=d,env=e,stdout=f,stderr=sp.STDOUT).returncode
   save(meta/(tag+'.exit'),rc);assert not rc,(tag,rc)
  resume=(meta/'Debug-discover.exit').exists()
  if not resume:freeze(meta/'source.json',tree(src))
  else:assert tree(src)==frozen(meta/'source.json') and all(read(meta/(tag+'.exit'))==0 for tag in ['configure','Debug-build','Debug-discover'])
  if phase=='formal':assert frozen(meta/'source.json')==read(old[a]/'meta/Debug-orig-source.json')
  if not resume:call('configure',[cm/'cmake.exe','-S',src,'-B',out,'-G','Visual Studio 17 2022','-A','x64','-DAGENT_IO_TEST_PYTHON='+py.as_posix(),'-DAGENT_IO_AGENT_TEST_PYTHON='+agent.as_posix(),'-DAGENT_IO_BOOST_INCLUDE='+boost.as_posix()])
  if not resume:shutil.copyfile(out/'CMakeCache.txt',meta/'cache.txt')
  for m in modes:
   if resume and m=='Debug':
    assert read(meta/'Debug-binary.json')==binaries(d,m);discover(d,m);continue
   call(m+'-build',[cm/'cmake.exe','--build',out,'--config',m,'--parallel','5','--target',*targets])
   save(meta/(m+'-binary.json'),binaries(d,m));call(m+'-discover',entry(d,m)+['--show-only=json-v1']);discover(d,m)
  for k in targets:shutil.copyfile(out/(k+'.vcxproj'),meta/(k+'.vcxproj'))
if __name__=='__main__':build(P(sys.argv[1]).resolve(),sys.argv[2])
