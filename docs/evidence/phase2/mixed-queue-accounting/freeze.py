from scope import *
import datetime,platform
P=Path('D:/rf-pair-20261222-145846')
H=Path('D:/rf-mixed-20261221-175042')
W=Path('docs/evidence/phase2/mixed-paired').resolve()
accept=Path(r'C:\Users\将臣\Documents\Codex\2026-12-19\new-chat\outputs\RecallFlow-P0-交错配对独立验收单.md')
task=Path(r'C:\Users\将臣\.codex\attachments\942b0c03-17c3-437b-8a16-3aba0abbfd27\已粘贴的文本.txt')
tags=['diag-00-'+k for k in ['1-DAB-1A','1-DAB-2B','3-DBA-1B','3-DBA-2A']]
fixed='9c8dd98b53e1babdb31c304fda64ffea67598b908bdc543a29f3c7f3f8c2f1af de2f7e90b94b3c6a94644de3b61db2565dbeb3a79cadcb8e486ce35360bd17b7 5065df883461f590b19fd22a390eff82da3775c2787cf08b7baaf6ff7d9345ae 66892230f655ea34334b184fdcf3e4f8d1a3357cf7452b98ea05018812f862ee 2d23be9970971bc16dad2a4cd110c7209f29c63631803f919cfaaf86dd699c52'.split()
def read(p):return json.loads(p.read_bytes())
def now():return datetime.datetime.now().astimezone().isoformat()
def seal(p,x):
 save(p,x)
 with p.with_suffix('.sha256').open('x') as f:f.write(sha(p))
def check(p):
 assert sha(p)==p.with_suffix('.sha256').read_text().strip(),p
 return read(p)
def inventory():
 files={}
 def add(p,h=None):
  y=sha(p);assert not h or y==h,(p,h,y)
  files[str(p.resolve())]=[p.stat().st_size,y];return y
 def load(p,h=None):add(p,h);return read(p)
 def checked(p,h=None):
  add(p,h);add(p.with_suffix('.sha256'));return check(p)
 def tree(p,d):
  actual={f.relative_to(p).as_posix():add(f) for f in p.rglob('*') if f.is_file()}
  assert actual==d,p
 a,f,c,d,z=[checked(P/'meta'/(k+'.json'),v) for k,v in zip(['plan','formal-seal','decomposition','diagnostic','diag-seal'],fixed)]
 assert [d['parent'],d['seal'],d['decomposition']]==fixed[:3] and c['seal']==fixed[1]
 assert a['protocol']==(P/'meta/protocol.md').read_text(encoding='utf8')==d['protocol']
 for t in [accept,task,P/'meta/protocol.md',Path(sys.executable)]:add(t)
 tree(P/'tables/formal',c['tables'])
 for t in W.iterdir():
  if t.is_file():
   add(t)
   if t.suffix=='.csv':add(P/'tables/final'/t.name,sha(t))
 for t in (P/'tables/final/large').glob('*.csv'):add(t)
 for k,h in d['scripts'].items():add(P/'scripts'/k,h);add(W/k,h)
 for i,arm in enumerate('AB'):
  base=P/'diag'/arm;u=d['arms'][arm]
  tree(base/'meta',u['evidence']);tree(base/'source',checked(base/'meta/source.json',u['source']))
  for key,h in u['modes']['Debug']['programs'].items():add(base/'build/Debug'/(key+'.exe'),h)
  old=H/['base','fix01'][i]/'meta'
  add(old/'Debug-orig-source.json',a['history']['source'][i])
  assert load(old/'plan.json',a['history']['plan'][i])['inputs']==a['inputs']==d['inputs']
 for reg,ends in [(a,f),(d,z)]:
  assert list(ends)==[x['tag'] for x in reg['sequence']]
  for x in reg['sequence']:
   t=x['tag'];pair=checked(P/'meta'/(x['pair']+'.json'))
   assert pair[t]==ends[t];add(P/'runs'/t/'end.json',ends[t])
 paths={};seen=set()
 for i,t in enumerate(tags):
  x,=[v for v in d['sequence'] if v['tag']==t];r=P/'runs'/t
  end=read(r/'end.json');v=end['cases']['80']
  for k,h in end['evidence'].items():add(r/k,h)
  start=read(r/'start.json');bind=read(r/'binding.json');rc=read(r/'exit.txt')
  assert x==start['item'] and start['plan']==fixed[3] and x['mode']=='Debug' and x['group']=='diag' and x['arm']==t[-1]
  assert start['programs']==d['arms'][t[-1]]['modes']['Debug']['programs']
  folder,=map(Path,bind['added']);assert folder.parent==Path(x['out']) and str(folder) not in start['existing']
  assert rc==bind['code']==int(i==0) and bind['ended_ns']==end['ended_ns']
  con=(r/'console.log').read_text(encoding='utf8')
  assert str(folder) in con and ('Mixed run did not cross a checkpoint and compaction' in con)==bool(rc)
  tree(folder,end['raw']);p=folder/'mix-80';paths[t]=str(p)
  assert (v['q'],v['ack'],v['slots'],v['merge']==0)==(416,[58,104,104,102][i],[46,0,0,2][i],bool(rc))
  for k,h in d['inputs']['80'].items():add(p/k,h)
  assert d['inputs']['80']['trace.jsonl']=='5122a0ea94afd2f71be52ba30132ade2de923c8671558f5229177fdbcdee7799'
  e=read(p/'environment.json');eff=read(p/'effective-config.json')
  assert e['workers']==8 and e['log_directory']==str(p) and e['build_config']=='Debug' and e['run_id']=='mix-80'
  assert eff.pop('unbudgeted_metadata_bytes')==e['unbudgeted_metadata_bytes'] and eff==read(p/'run-config.json')
  assert read(p/'summary.json')['resources']['result_slots']==15 and not read(p/'compact.json')['effective']
  cur=read(p/'index/CURRENT');assert cur['instance_id']==v['instance'] and v['instance'] not in seen
  seen.add(v['instance']);add(p/'index'/cur['manifest'],cur['sha256'])
 return paths,files
def freeze(n):
 m=n/'meta';assert __debug__ and sys.flags.utf8_mode and sys.dont_write_bytecode
 paths,files=inventory();assert sha(m/'task.txt')==sha(task);seal(m/'inputs.json',files)
 full=task.read_text(encoding='utf-8-sig');assert len(full)>10000
 plan=dict(time=now(),root=str(n),cwd=str(Path.cwd()),sources=paths,task=full,history=accept.read_text(encoding='utf8'),prescreen=full.split('## 12.6')[1].split('# 十三')[0],scope=sha(m/'before.json'),input_sha256=sha(m/'inputs.json'),python=sys.version,platform=platform.platform(),exe=sys.executable,free=shutil.disk_usage(n).free,estimate='<=1 GiB incl replicas',scripts={f.name:sha(f) for f in (n/'scripts').glob('*.py')},commands=['-B -X utf8 scope.py N before','freeze.py N','analyze.py N','verify.py N','negative.py N','scope.py N after','seal.py N','verify.py N --sealed'],rules='按任务全文5-16。整数ns，半开，t前基线；同刻队列按锁载荷，不能判定则标不明。pending含commit至free边界。前台phase从api scope初始admission到下一步，显式等锁优先，reserve至slot仅作探针包络。锁来源按同资源冲突区间并集，多个同类共享持有者不叠加，多类同时标mixed。两B分别按0-8s面积、全忙线程占用及已识别等待排序，门和视图分开；前台持锁来源与实际工作阶段互证。无唯一可识别路径则不足。Stats主用sample..sample_end，内层另列。配对先封两表再算R/T/L。反例全程，B用持锁并集首末t前状态，零候选NA。')
 seal(m/'plan.json',plan);print('PLAN',sha(m/'plan.json'),len(files),paths)
if __name__=='__main__':freeze(Path(sys.argv[1]).resolve())
