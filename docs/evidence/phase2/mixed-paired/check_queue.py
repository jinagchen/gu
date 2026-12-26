from common import *
import xml.etree.ElementTree as ET
W=8_000_000_000
def rows(p,n):return [json.loads(x) for x in (p/(n+'.jsonl')).read_bytes().splitlines()]
def inputs(p):return dict({'run-config.json':sha(p/'run-config.json'),'trace.jsonl':sha(p/'trace.jsonl')},**{'inputs/'+k:v for k,v in tree(p/'inputs').items()})
def byid(z):
 d={x['operation_id']:x for x in z};assert len(d)==len(z);return d
def ns(x,k):return int(x[k+'_ns'])
def inside(x):return ns(x,'completed')<W
def receipts(w,ack):
 assert [x for x in w if x['status']=='ok']==ack and sorted(int(x['sequence']) for x in ack)==list(range(1,len(ack)+1))
 for x in w:
  if x['status']=='rejected':assert x['sequence'] is None;continue
  if x['status']!='ok':assert x['status']=='error' and x['sequence'] is None and x['error']==dict(code='resource_exhausted',message='Delta slot capacity exhausted; checkpoint is required',write_effect='none',attempted_sequence=None,system_error=0)
def verify_inputs(p,expected):assert inputs(p)==expected,p
def check(p,expected,m,diag):
 verify_inputs(p,expected);ratio=p.name[-2:];cfg=read(p/'run-config.json');eff=read(p/'effective-config.json');e=read(p/'environment.json')
 assert eff.pop('unbudgeted_metadata_bytes')==e['unbudgeted_metadata_bytes'] and eff==cfg
 assert e['log_directory']==str(p) and e['build_config']==m and e['engine_options_applied'] and e['input_hashes_verified'] and e['input_content_used'] and e['direct_reads'] and e['io_backend']=='synchronous' and e['workers']==8 and e['sample_interval_ms']=='50' and e['index_manifest_generation']=='1' and int(e['job_limit_commit_bytes'])==384<<20
 assert e['compiler_version']==1943 and e['boost_json_version']=='1.78.0' and e['external_job_metrics']=='job.json'
 assert (p/'observation.json').exists()==(p/'probe.csv').exists()==(p/'compact.json').exists()==diag
 if diag:
  obs=read(p/'observation.json');assert obs['detail'] and not obs['dropped'] and not read(p/'compact.json')['effective']
  head,*data=(p/'probe.csv').read_bytes().splitlines();zero,n,lost,size=map(int,head.split(b','));assert zero>0 and n==len(data) and lost==0 and obs['bytes']==size+163840
 for f,limit in [('job',384),('build-job',512)]:
  j=read(p/(f+'.json'));assert not j['exit_code'] and not j['timed_out'] and 0<j['kernel_peak_job_commit_bytes']<=j['limit_commit_bytes']==limit<<20 and j['elapsed_ms']<=120000
 assert 'published=true nodes=256' in (p/'build.log').read_text() and 'exit=0' in (p/'bench.log').read_text()
 assert (p/'stdout.log').stat().st_size and (p/'stderr.log').is_file()
 if ratio=='80':assert 'Duplicate trace operation ID' in (p/'duplicate-trace.log').read_text()
 q,w,t,s,ack,g=[rows(p,n) for n in ['queries','writes','trace','samples','receipts','ground-truth']];tr=byid(t)
 assert len(q)==(494 if ratio=='95' else 416) and len(t)==520 and tr.keys()==byid(q+w).keys() and byid([o for o in q if o['status']=='ok']).keys()==byid(g).keys()
 for o in q+w:
  if o['status']=='rejected':
   assert o['api_start_ns'] is None and o['error']==dict(code='resource_exhausted',message='Client queue is full',system_error=0,write_effect='none',attempted_sequence=None)
   assert not o.get('neighbors') and o.get('snapshot_sequence') is None and o.get('sequence') is None
  else:assert o['api_start_ns'] is not None
 good=[x for x in q if x['status']=='ok'];assert all(x['status'] in ('ok','rejected') for x in q);receipts(w,ack);n=len(ack)
 assert [int(x['arrival_index']) for x in t]==list(range(520))
 for x in q+w:
  y=tr[x['operation_id']];assert abs(ns(x,'scheduled')-int(y['arrival_index'])*1e9/65)<=1 and ns(x,'scheduled')<=ns(x,'completed') and (x['status']=='rejected' or ns(x,'scheduled')<=ns(x,'api_start')<=ns(x,'completed'))
  if y['kind']=='write':assert (x['operation'],x['id'],x['payload']['row'])==(y['operation'],y['id'],y['payload_row']) and x['payload']['sha256']==cfg['dataset']['sha256']['updates'] and x['payload']['file']==cfg['dataset']['updates']
  else:assert x['query_id']==y['query_id'] and (x['status']=='rejected' or 0<=int(x['snapshot_sequence'])<=n)
 c=read(p/'counters.json');ec=c['engine_counters'];su=read(p/'summary.json');mt=su['maintenance'];ev=read(p/'evaluation.json')
 assert int(c['duration_ns'])==W and int(c['drain_ns'])<=30_000_000_000 and not any(map(int,c['pending_at_cutoff'].values())) and not c['run_incomplete'] and not c['requires_review']
 assert int(c['measurement_start_sequence'])==0 and int(c['measurement_end_sequence'])==int(mt['published_sequence'])==n and not su['exit_code']
 for kind,v in c['by_type'].items():
  z=q if kind=='query' else [x for x in w if x['operation']==kind];ok=[x for x in z if x['status']=='ok']
  assert {k:int(x) for k,x in v.items()}==dict(scheduled=len(z),succeeded=len(ok),failed=sum(o['status']=='error' for o in z),rejected=sum(o['status']=='rejected' for o in z),pending=0,window_completed=sum(map(inside,z)),window_succeeded=sum(map(inside,ok))),v
 assert not int(mt['maintenance_failures']) and mt['last_error'] is None and int(mt['workspace_peak_bytes'])<=8<<20 and not int(ec['prefetch_submitted']) and not int(ec['io_read_errors'])
 assert s and all(not int(x['engine']['maintenance_failures']) and int(x['engine']['memory_accounted_bytes'])<=256<<20 and not int(x['engine']['cache_hits']) for x in s)
 assert ev['verdict']=='pass' and ev['recall_at_k']['mean']>=.85 and all(x=='pass' for x in ev['checks'].values()) and ev['queries']['ok']==len(good) and ev['queries']['rejected']==len(q)-len(good) and ev['writes']['acknowledged']==n and not ev['writes']['uncertain']
 overlap=sum(any(ns(x,'api_start')<ns(y,'completed') and ns(y,'api_start')<ns(x,'completed') for y in ack) for x in good);assert overlap>0
 cur=read(p/'index/CURRENT');man=p/'index'/cur['manifest'];assert sha(man)==cur['sha256'];idx=read(man);uid=idx['instance_id'];assert uid==cur['instance_id'] and int(idx['generation'])>=int(mt['view_generation']) and 0<=n-int(idx['checkpoint_sequence'])<=16
 extra=dict(q_client=len(q)-len(good),w_client=sum(o['status']=='rejected' for o in w))
 return dict(**(extra if any(extra.values()) else {}),instance=uid,q=len(good),ack=n,slots=sum(o['status']=='error' for o in w),overlap=overlap,cp=int(ec['checkpoint_bytes_written']),merge=int(ec['merge_bytes_written']))
def logs(r,d,m,folder,rc,diag):
 files=['console.log']
 if not diag:
  files.append('ctest.log');x,=ET.parse(r/'tests.xml').findall('testcase');assert x.get('name')=='benchmark_mixed' and x.get('status')==('fail' if rc else 'run') and (x.find('failure') is not None)==bool(rc) and x.find('skipped') is None
 for f in files:
  txt=(r/f).read_text(encoding='utf8',errors='replace');assert str(folder) in txt or (rc and not (folder/'mix-80').exists() and str(folder.parent).replace(chr(92),'/') in txt.replace(chr(92),'/'))
  if not diag:
   cmd,=[x for x in txt.splitlines() if 'Test command:' in x];assert all(x in cmd.replace('\\','/') for x in d['command'])
  assert ('Mixed run did not cross a checkpoint and compaction' in txt)==bool(rc)
  if not rc:assert txt.index(str(folder/'mix-95'))<txt.index(str(folder/'mix-80'))
 assert rc in (0,1 if diag else 8)
