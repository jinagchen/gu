from register import *
from check import *
import ctypes as ct,collections
K=ct.windll.kernel32
def times():
 a,b,c=ct.c_ulonglong(),ct.c_ulonglong(),ct.c_ulonglong();assert K.GetSystemTimes(ct.byref(a),ct.byref(b),ct.byref(c));return a.value,b.value+c.value
def host():
 p=(ct.c_ubyte*12)();assert K.GetSystemPowerStatus(p)
 t=times();task=sp.check_output(['tasklist','/FO','CSV','/NH']).decode('mbcs',errors='replace');u=times();names=collections.Counter(x.split('"')[1].lower() for x in task.splitlines() if '"' in x)
 assert not set(names)&{'ctest.exe','cmake.exe','msbuild.exe','cl.exe','vector_bench.exe','vector_build.exe','job_runner.exe','dynamic_engine_test.exe'},names
 return dict(ac=p[0],battery=p[2],cpu_pct=round(100*(1-(u[0]-t[0])/max(1,u[1]-t[1])),2),free=shutil.disk_usage('D:/').free,processes=names)
def execute(b,stage):
 meta=b/'meta';diag=stage=='diag';pp=meta/('diagnostic.json' if diag else 'plan.json');d=frozen(pp);assert d['batch']==str(b) and list(schedule(b,stage,d['one']))==d['sequence']
 assert {a:metadata(b/stage/a) for a in 'AB'}==d['arms']
 assert all(sha(b/'scripts'/k)==v for k,v in d['scripts'].items()) and all(sha(P(k))==v for k,v in d['tools'].items())
 assert not (meta/(stage+'-seal.json')).exists();seen=set();last=None;end=None;state={}
 for k,x in enumerate(d['sequence']):
  tag=x['tag'];r=b/'runs'/tag;out=P(x['out']);arm=x['arm'];home=b/stage/arm;m=x['mode'];test=d['arms'][arm]['modes'][m];marker=meta/(x['pair']+'.json')
  if marker.exists():
   assert frozen(marker)[tag]==sha(r/'end.json');rec=read(r/'end.json');seen.update(o['instance'] for o in rec['cases'].values());state[tag]=sha(r/'end.json');last=rec['verified_ns'];end=rec['ended_ns'];continue
  assert not r.exists()
  if not k%2:assert not (b/'runs'/d['sequence'][k+1]['tag']).exists()
  e=env(P(x['temp']));r.mkdir();existing=sorted(str(p) for p in out.glob('mixed-*'));programs=binaries(home,m)
  assert sha(pp)==pp.with_suffix('.sha256').read_text() and programs==test['programs'] and sha(home/'source/tools/benchmark/check-mixed.py')==read(home/'meta/source.json')['tools/benchmark/check-mixed.py']
  machine=host();assert all(sha(b/'scripts'/n)==digest for n,digest in d['scripts'].items());space(b,1 if diag else 3);tim=time.time_ns()
  save(r/'start.json',dict(item=x,at=now(),start_ns=tim,previous_end_gap_s=None if not end else (tim-end)/1e9,after_verify_s=None if not last else (tim-last)/1e9,plan=sha(pp),programs=programs,existing=existing,host=machine,env={n:e[n] for n in ['TEMP','TMP','PYTHONUTF8','PYTHONDONTWRITEBYTECODE','OPENBLAS_NUM_THREADS']},removed=sorted(set(os.environ)-set(e))))
  print(now(),tag,'start',machine['cpu_pct'],flush=True)
  with (r/'console.log').open('xb') as f:rc=sp.run(x['argv'],env=e,cwd=x['cwd'],stdout=f,stderr=sp.STDOUT,timeout=130 if diag else 150).returncode
  end=time.time_ns();save(r/'exit.txt',rc);added=sorted(set(map(str,out.glob('mixed-*')))-set(existing));save(r/'binding.json',dict(end=now(),ended_ns=end,added=added,code=rc))
  folder,=map(P,added);assert re.fullmatch('mixed-[a-f0-9]{32}',folder.name);logs(r,test['test'],m,folder,rc,diag)
  cases={}
  for i in ['95','80']:
   a=folder/('mix-'+i)
   if i=='80' and rc and not a.exists() and not cases['95']['merge']:break
   v=check(a,d['inputs'][i],m,diag);assert v['instance'] not in seen;seen.add(v['instance']);cases[i]=v
  assert bool(rc)==any(not v['merge'] or not v['cp'] for v in cases.values()) and binaries(home,m)==programs
  save(r/'host-after.json',host());raw=tree(folder);evidence=tree(r);last=time.time_ns();save(r/'end.json',dict(cases=cases,verified_ns=last,ended_ns=end,at=now(),raw=raw,evidence=evidence,free=space(b,1)))
  state[tag]=sha(r/'end.json');print(now(),tag,rc,[(i,v['ack'],v['slots'],v['merge']) for i,v in cases.items()],flush=True)
  if k%2:freeze(marker,{y['tag']:state[y['tag']] for y in d['sequence'][k-1:k+1]})
  until=last+3_000_000_000
  while time.time_ns()<until:time.sleep(max(0,(until-time.time_ns())/1e9))
 freeze(meta/(stage+'-seal.json'),state)
if __name__=='__main__':execute(P(sys.argv[1]).resolve(),sys.argv[2])
