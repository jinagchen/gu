from pathlib import Path as P
import os,sys,subprocess as sp,json,hashlib,datetime,shutil,re,xml.etree.ElementTree as ET
h=P('D:/rf-wal-cross-20261220-192655')
ct=P('C:/Program Files/Microsoft Visual Studio/2022/Community/Common7/IDE/CommonExtensions/Microsoft/CMake/CMake/bin/ctest.exe')
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def read(p):return json.loads(p.read_bytes())
def save(p,x):
 with p.open('x',encoding='utf8') as f:json.dump(x,f,indent=2,ensure_ascii=False)
def freeze(p,x):
 save(p,x)
 with p.with_suffix('.sha256').open('x') as f:f.write(sha(p))
def inputs(a):return {p.relative_to(a).as_posix():sha(p) for p in [a/'run-config.json',a/'trace.jsonl',*sorted((a/'inputs').glob('*'))]}
def exe(b,m):return {p.name:sha(p) for p in sorted((b/'build'/m).glob('*.exe'))}
def now():return datetime.datetime.now().astimezone().isoformat()
def command(b,m,full):return [str(ct),'--test-dir',str(b/'build'),'-C',m,'-j','1',*([] if full else ['-R','^benchmark_mixed$']),'--no-tests=error']
def discover(p,c):
 with p.open('xb') as out:sp.run(c+['--show-only=json-v1'],stdout=out,check=True)
 return read(p)['tests']
def plan(b):
 cand=b.name.startswith('fix'); modes=['Debug','Release'];binaries={};tests={};sequence=[]
 for m,n in zip(modes,[10,3] if cand else [5,2]):
  alltests=discover(b/f'meta/{m}-all.json',command(b,m,True));reg=read(h/f'runs/check02-{m}-full/registration.json');assert set(reg['tests'])<=set(x['name'] for x in alltests)
  tests[m]=next(x for x in alltests if x['name']=='benchmark_mixed');binaries[m]=exe(b,m);assert {'vector_bench.exe','vector_build.exe','job_runner.exe'}<=binaries[m].keys()
  ref=read(h/f'runs/check02-{m}-full/discovery.json')['tests'][8];norm=lambda t,root:[s.replace('\\','/').replace(root.as_posix(),'@') for s in t['command']];assert norm(ref,h)==norm(tests[m],b)
  sequence.extend([(f'{m}-{i+1:02}',m,False) for i in range(n)])
 if cand:sequence.extend([(m+'-full',m,True) for m in modes])
 seq=[]
 for tag,m,full in sequence:
  r=b/'runs'/tag;c=command(b,m,full);seq.append(dict(label=tag,mode=m,full=full,dir=str(r),argv=c+['-V','--output-junit',str(r/'tests.xml'),'--output-log',str(r/'ctest.log')]))
 a=P(read(h/'meta/mixed-compare.json')['check02-Debug-full']['folder']).parent
 src=b/'meta/Debug-orig-source.json';assert read(src)==read(b/'meta/Release-orig-source.json')
 freeze(b/'meta/plan.json',dict(at=now(),batch=str(b),source=sha(src),programs=binaries,initial_checks=(["dynamic_engine_test.exe --maintenance-view: Debug then Release", "original case 80 only + check_latest on copy: Debug then Release"] if cand else []),tests=tests,inputs={str(i):inputs(a/f'mix-{i}') for i in [95,80]},config=[read(a/f'mix-{i}/run-config.json') for i in [95,80]],defaults='50ms settle on trigger 8 merge_min=0 preserve_base=false compact_delta=false; build/online Jobs 512/384 MiB; no observe',sequence=seq,gate='520 per case; 494+26 / 416+104 all successful after drain, unique ID/acks and contiguous sequence, pass independent recall >= .85, API overlap, positive checkpoint+merge, no maintenance error, duplicate negative; candidate also direct regression, recovery and all suites per brief',stop='loss/wrong version/sequence/recovery mismatch/deadlock/budget/history/conflict/input drift/free <41GiB; baseline retain all classified capacity failures; candidate stop first failure; max two candidates'))
 print(b,sha(b/'meta/plan.json'),flush=True)
def rows(a,n):return [json.loads(x) for x in (a/(n+'.jsonl')).read_bytes().splitlines()]
def check(a,expected):
 assert inputs(a)==expected
 env=read(a/'environment.json');cfg=read(a/'effective-config.json');cfg.pop('unbudgeted_metadata_bytes');assert cfg==read(a/'run-config.json') and env['input_hashes_verified'] and env['engine_options_applied'] and env['direct_reads'] and env['workers']==8 and env['io_backend']=='synchronous'
 maint=read(a/'summary.json')['maintenance'];assert int(maint['maintenance_failures'])==0 and maint['last_error'] is None and int(maint['workspace_peak_bytes'])<=8<<20
 assert all(x=='pass' for x in read(a/'evaluation.json')['checks'].values())
 q,w,t,s,ack=[rows(a,n) for n in ('queries','writes','trace','samples','receipts')]; ev=read(a/'evaluation.json');c=read(a/'counters.json');j=read(a/'job.json');ec=c['engine_counters']
 ids=lambda x:{v['operation_id'] for v in x}; assert len(t)==len(q+w)==len(ids(t))==520 and ids(t)==ids(q+w)
 assert [x for x in w if x['status']=='ok']==ack and sorted(int(x['sequence']) for x in ack)==list(range(1,len(ack)+1)) and int(c['measurement_end_sequence'])==len(ack)
 assert j['exit_code']==0 and not j['timed_out'] and j['kernel_peak_job_commit_bytes']<=j['limit_commit_bytes']==384<<20
 assert all(x['status']=='ok' for x in q) and not c['run_incomplete'] and not c['requires_review']
 for x in w:
  if x['status']!='ok':assert x['error']==dict(code='resource_exhausted',message='Delta slot capacity exhausted; checkpoint is required',write_effect='none',system_error=0,attempted_sequence=None) and x['sequence'] is None
 assert ev['verdict']=='pass' and ev['recall_at_k']['mean']>=.85 and any(int(v['api_start_ns'])<int(u['completed_ns']) and int(u['api_start_ns'])<int(v['completed_ns']) for v in q for u in ack)
 assert not any(int(x['engine']['maintenance_failures']) for x in s)
 if a.name=='mix-80':assert 'Duplicate trace operation ID' in (a/'duplicate-trace.log').read_text()
 info=[len(q),len(ack),len(w)-len(ack),int(ec['checkpoint_bytes_written']),int(ec['merge_bytes_written'])];print(a.name,info,flush=True);return info
def run(b):
 pp=b/'meta/plan.json';d=read(pp);assert d['batch']==str(b)
 for item in d['sequence']:
  r=P(item['dir']);m=item['mode'];full=item['full'];root=b/'build'/('benchmark-mixed-'+m);existing=set(root.glob('mixed-*'));assert sha(pp)==pp.with_suffix('.sha256').read_text() and exe(b,m)==d['programs'][m]
  if (r/'classified.json').exists():
   assert read(r/'classified.json')['continue'];continue
  r.mkdir();free=shutil.disk_usage(b).free;assert free>41<<30
  if full:os.environ['RF_WAL_CROSS_OUT']=str(r/'wal');(r/'wal').mkdir()
  tests=discover(r/'discovery.json',command(b,m,full));assert [x['command'] for x in tests if x['name']=='benchmark_mixed']==[d['tests'][m]['command']] and (full or len(tests)==1)
  save(r/'start.json',dict(at=now(),free=free,existing=list(map(str,existing)),plan=sha(pp),argv=item['argv']));print(now(),r,flush=True)
  with (r/'console.log').open('xb') as log:code=sp.run(item['argv'],stdout=log,stderr=sp.STDOUT).returncode
  with (r/'exit.txt').open('x') as f:f.write(str(code))
  a,=set(root.glob('mixed-*'))-existing;log=(r/'ctest.log').read_text(errors='replace');assert str(a) in log
  save(r/'binding.json',dict(folder=str(a),end=now(),code=code,free=shutil.disk_usage(b).free))
  cases=[check(a/('mix-'+i),d['inputs'][i]) for i in ('95','80')];xml=ET.parse(r/'tests.xml');assert len(xml.findall('testcase'))==len(tests)
  if code:assert code==8 and 'Mixed run did not cross a checkpoint and compaction' in log and any(not v[4] for v in cases)
  passed=not code and all(not v[2] and v[3] and v[4] for v in cases);go=passed or b.name=='base';save(r/'classified.json',{'cases':cases,'pass':passed,'continue':go});assert go
if __name__=='__main__':
 assert __debug__;batch=P(sys.argv[1]).resolve();os.environ.update(TEMP=str(batch/'temp'),TMP=str(batch/'temp'),PYTHONUTF8='1',PYTHONDONTWRITEBYTECODE='1',OPENBLAS_NUM_THREADS='1')
 {'plan':plan,'run':run}[sys.argv[2]](batch)
