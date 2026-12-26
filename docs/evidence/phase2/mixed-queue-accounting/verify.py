"""Independent verifier; no import of the primary event or statistics code."""
from pathlib import Path
from collections import defaultdict,Counter
from itertools import pairwise,groupby
import csv,hashlib,sys,json,struct,io
assert __debug__ and sys.flags.utf8_mode and sys.dont_write_bytecode
B=Path('D:/rf-pair-20261222-145846')
tags='diag-00-1-DAB-1A diag-00-1-DAB-2B diag-00-3-DBA-1B diag-00-3-DBA-2A'.split()
names='DAB-A DAB-B DBA-B DBA-A'.split()
M=1000000
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def j(p):return json.loads(p.read_bytes())
def load(p):return [json.loads(t) for t in p.read_bytes().splitlines()]
def merge(seq):
 changes=Counter()
 for a,b in seq:
  if b>a:changes[a]+=1;changes[b]-=1
 n=0;out=[]
 for t in sorted(changes):
  if n==0:left=t
  n+=changes[t]
  if not n:out.append((left,t))
 assert n==0;return out
def measure(xs):return sum(b-a for a,b in merge(xs))
def common(xs,a,b):return sum(min(b,v)-max(a,u) for u,v in xs if a<v and b>u and b>a)
def overlap(u,v,a,b):return max(0,min(b,v)-max(a,u))
def unique(x):
 a,=x;return a
def identity(tag,arm,mix):
 assert tag in tags and tag[-1]==arm and mix=='mix-80'
def stamps(n,expected,rows):
 assert len(rows)==n==expected
 for tid,events in groupby(rows,lambda e:e[1]):
  times=[x[0] for x in events];assert times==sorted(times)
def lifecycle(x,y,z,slot,taken,freed):
 assert 1<=slot<=14 and x<=y<z and taken==freed==slot
def visible(seq,t):
 if any(c<=t<=u for c,u in seq):return None
 return sum(t>u for c,u in seq)
def checkbusy(a):assert 0<=a<=8
def join_arm(pts):
 found=set()
 for arm,k in pts:
  assert (arm,k) not in found;found.add((arm,k))
def half(xs,q,t):
 seq=merge((max(t,u),min(t+500*M,v)) for u,v,d,*_ in xs if 2*d<=q)
 return next((a-t for a,b in seq if b-a>=20*M),None)
def bounded(t):return 480*M if t is None else t
def conflict(a,b):
 return (a['res']==b['res'] and (a['res']=='gate' or 'X' in [a['mode'],b['mode']]) and a['tid']!=b['tid'])
def readtable(n,k):
 with (n/'tables'/(k+'.csv')).open(encoding='utf8') as f:return list(csv.DictReader(f))
def rebuild(n,idx):
 tag=tags[idx];name=names[idx];r=B/'runs'/tag
 def tab(k):return [z for z in readtable(n,k) if z['run']==name]
 d=j(B/'meta/diagnostic.json');e=j(r/'end.json');a=j(r/'start.json');loc=j(r/'binding.json')
 assert sha(r/'end.json')==j(B/'meta/diag-seal.json')[tag]==j(B/'meta'/(tag[:-3]+'.json'))[tag]
 assert a['item']==unique(x for x in d['sequence'] if x['tag']==tag) and a['programs']==d['arms'][tag[-1]]['modes']['Debug']['programs']
 m=Path(unique(loc['added']))/'mix-80';identity(tag,a['item']['arm'],j(m/'environment.json')['run_id'])
 assert j(m/'index/CURRENT')['instance_id']==e['cases']['80']['instance']==unique(tab('runs'))['instance']
 assert loc['code']==j(r/'exit.txt')==int(idx==0)
 for path,h in e['raw'].items():assert sha(m.parent/path)==h
 rows=list(csv.reader((m/'probe.csv').read_text().splitlines()))
 origin,count,lost,size=map(int,rows.pop(0));assert not lost and origin>0
 events=[tuple([int(x) for x in line[:3]]+[line[3]]+[int(x) for x in line[4:]]+[i]) for i,line in enumerate(rows,2)]
 stamps(count,[20231,20191,20189,20275][idx],events)
 index=tab('events');assert [tuple(str(y) for y in x) for x in sorted(events,key=lambda e:e[0])]==[tuple(list(x.values())[1:]) for x in index]
 by=defaultdict(list);lanes=defaultdict(list)
 for x in events:by[x[3]].append(x);lanes[x[1]].append(x)
 assert len(lanes)==11 and len({x[1] for x in by['take']})==8 and not by['reject']
 tr=load(m/'trace.jsonl');ops=[x['operation_id'] for x in tr];rec=load(m/'receipts.jsonl')
 records=load(m/'queries.jsonl')+load(m/'writes.jsonl')
 assert len(set(ops))==len(records)==520 and set(ops)=={x['operation_id'] for x in records}
 assert rec==[x for x in records if 'sequence' in x and x['status']=='ok']
 assert len(rec)==[58,104,104,102][idx]
 data={x['operation_id']:x for x in records};output={x['op']:x for x in tab('requests')}
 def keyed(k):
  z={x[2]:x for x in by[k]};assert len(z)==len(by[k])==520;return z
 take,release,enq,dispatch,beg,end=map(keyed,'take release_worker enqueue dispatch begin_api end_api'.split())
 assert [x[2] for x in sorted(take.values(),key=lambda x:x[0])]==list(range(520))
 free={};cycles={}
 for slot in range(1,15):
  ts=sorted((x for x in by['take'] if x[7]==slot),key=lambda x:x[0]);fs=[x for x in by['result_free'] if x[7]==slot]
  for ii,(x,y) in enumerate(zip(ts,fs,strict=True)):
   i=x[2];lifecycle(x[0],release[i][0],y[0],slot,release[i][7],y[7])
   assert not ii or fs[ii-1][0]<=x[0]
   free[i]=y[0];cycles[i]=ii+1
 times=[];delta=defaultdict(Counter);dr=unique(by['drained'])[0]
 for i,op in enumerate(ops):
  z=data[op];o=output[op];t=take[i]
  assert t[1]==release[i][1]==beg[i][1]==end[i][1] and int(o['tid'])==t[1]
  v=(dispatch[i][4],dispatch[i][5],enq[i][0],t[0],beg[i][4],end[i][4],release[i][0],free[i])
  assert v==tuple(sorted(v))==tuple(int(o[k]) for k in 'scheduled dispatch enqueue take api done release free'.split())
  assert (v[0],v[4],v[5])==tuple(int(z[k]) for k in ['scheduled_ns','api_start_ns','completed_ns'])
  assert int(o['cycle'])==cycles[i] and int(o['slot'])==t[7]
  if z['status']!='ok':assert z['error']['write_effect']=='none' and z['sequence']==z['error']['attempted_sequence']==None and o['kind']=='fail'
  times.append(v)
  for col,(left,right) in enumerate([(2,3),(3,6),(3,7),(6,7)]):
   delta[v[left]][col]+=1;delta[v[right]][col]-=1
 delta[0];delta[dr];delta[8000*M]
 levels=Counter();ss=[];cc=defaultdict(list)
 for u,v in pairwise(sorted(delta)):
  levels.update(delta[u]);q,h,f,o=[levels[k] for k in range(4)];checkbusy(h);assert h+o==f<=14
  ss.append((u,v,q,h,f))
  if q:
   typ='I' if h==8 else 'III' if f<14 else 'II'
   cc[typ].append((u,v))
   if h==8:cc['double' if f==14 else 'solo'].append((u,v))
  if f==14:cc['all_empty'].append((u,v))
 for k in cc:cc[k]=merge(cc[k])
 for i,op in enumerate(ops):
  o=output[op];a,b=times[i][2:4];assert sum(int(o[k]) for k in ('I','II','III'))==b-a
  for k in ('I','II','III','double','solo'):assert common(cc[k],a,b)==int(o[k])
 if idx in (1,2):
  assert [int(output['w-100'][k]) for k in ['queue','I','II','III']]==[[279528500,275645700,3536400,346400],[626441300,571612500,54594200,234600]][idx-1]
 for row in tab('integrals'):
  a,b=map(int,[row['start'],row['end']])
  for k,l,r0 in [('Q',2,3),('A',3,6),('occupied',3,7),('O',6,7)]:
   assert sum(overlap(a,b,t[l],t[r0]) for t in times)==int(row[k])
  for k in ['I','II','III','double','solo']:
   sub=unique(x for x in tab('queue_breakdown') if x['window']==row['window'] and x['category']==k)
   assert int(sub['wall'])==common(cc[k],a,b)
   area=sum(common(cc[k],max(t[2],a),min(t[3],b)) for t in times)
   assert area==int(sub['area'])
  workers=unique(x for x in tab('worker_breakdown') if x['window']==row['window'] and x['kind']=='all')
  assert sum(common(cc['I'],max(t[3],a),min(t[6],b)) for t in times)==int(workers['total'])==8*common(cc['I'],a,b)
  assert sum(int(v or 0) for k,v in workers.items() if k not in ['run','window','kind','total'])==int(workers['total'])
 spans=[];waits=[];pub=[];gates=[];unlocks={};cp=[];sample=list(zip([x[0] for x in by['sample']],[x[0] for x in by['sample_end']],strict=True))
 for tid,lane in lanes.items():
  stack=None;role='other';task=None;active=None
  for e0 in lane:
   t,_,i,k=e0[:4]
   if k in ['checkpoint_start','compaction_start']:task=e0[-1];role='source'
   if k=='publishing':assert task;role='publish'
   if k=='task_end':task=None;role='other'
   if k=='take':active=i;role='front'
   if k=='release_worker':active=None;role='other'
   if k=='sample':role='sample'
   if k=='sample_end':role='other'
   if k=='poll':role='poll'
   if k=='poll_result':role='other'
   if k in ['S_ask','X_ask']:
    assert stack is None
    stack=dict(tid=tid,role='retry' if role=='poll' and not e0[4] else role,op=ops[i] if active!=None else '',mode=k[0],line=e0[-1],task=task)
    begin=t
   if k in ('gate','gate_fail','view','view_fail'):
    res=k.split('_')[0];waits.append(dict(**stack,res=res,start=begin,end=t))
    if k=='gate':g=t
    if k=='view':vv=t
    if k=='gate_fail':stack=None
   if k=='view_ask':begin=t
   if k in ['gate_leave','view_leave']:
    r0=k.split('_')[0];st=g if r0=='gate' else vv
    spans.append(dict(**stack,start=st,end=t,res=r0))
    if role=='publish':
     pub.append((st,t))
     if r0=='gate':gates.append(st)
    if k=='gate_leave' and lane[e0[-1]-lane[0][-1]-1][3]=='view_fail':stack=None
   if k=='view_free':
    if active!=None:unlocks[i]=t
    stack=None
  assert stack is None
 direct=[];retry=[];sw=[];spp=[];expected=[];byop=defaultdict(list)
 for w in waits:
  if w['role'] not in ['front','sample','publish']:continue
  if w['role']=='sample':sw.append((w['start'],w['end']))
  for h in spans:
   if w['start']>=h['end'] or h['start']>=w['end'] or not conflict(w,h):continue
   a=max(w['start'],h['start']);b=min(w['end'],h['end'])
   if a>=b:continue
   expected.append((w['line'],h['line'],a,b,w['res']))
   if w['role']=='front':
    if h['role']=='publish':direct.append((a,b));byop[w['op']].append((a,b))
    if h['role']=='retry' and h['res']=='gate':retry.append((a,b))
   elif w['role']=='sample' and h['role']=='publish':spp.append((a,b))
 matches=tab('intersections')
 assert sorted(expected)==sorted((int(x['ask_line']),int(x['owner_line']),int(x['start']),int(x['end']),x['resource']) for x in matches)
 summary=unique(tab('runs'))
 assert int(summary['retry'])==measure(retry)==[0,101200,61100,0][idx] and int(summary['direct'])==measure(direct)
 assert int(summary['affected'])==len(byop) and sum(measure(v) for v in byop.values())==int(summary['direct_thread'])
 for k in ('II','double','all_empty','all'):
  ranges=cc[k] if k!='all' else [(0,dr)]
  for x in tab('slot_summary'):
   if x['category']!=k:continue
   a,b={'run':(0,8000*M),'drain':(8000*M,dr),'all':(0,dr)}[x['window']]
   for metric,windows in [('stats',sample),('stats_wait',sw),('stats_publish',spp)]:
    assert int(x[metric])==sum(common(merge(windows),max(u,a),min(v,b)) for u,v in ranges)
 for k in ('II','double'):
  assert [(int(r['start']),int(r['end'])) for r in tab('pressure') if r['category']==k]==cc[k]
 def state(t):return (sum(u[2]<t<=u[3] for u in times),sum(u[3]<t<=u[6] for u in times),14-sum(u[3]<t<=u[7] for u in times))
 pub=merge(pub)
 sets=[[(v,'base',i) for i,(v,) in enumerate(struct.iter_unpack('<Q',(m/'inputs/base.ids.u64').read_bytes()))]]
 raw=(m/'inputs/base.f32').read_bytes();updates=(m/'inputs/updates.f32').read_bytes()
 vec={v:(k,i,hashlib.sha256(raw[64*i:64*i+64]).hexdigest()) for v,k,i in sets[0]}
 fp=lambda:hashlib.sha256(json.dumps(sorted(vec.items()),separators=(',',':')).encode()).hexdigest()
 prefix=[fp()];vis=[]
 commits={e0[2]:(e0[0],e0[4]) for e0 in by['commit']};assert len(commits)==len(rec)
 for s,x in enumerate(sorted(rec,key=lambda x:int(x['sequence'])),1):
  op=x['operation_id'];i=ops.index(op);row=int(x['payload']['row'])
  assert int(x['sequence'])==s==commits[i][1] and x['id']==tr[i]['id'] and tr[i]['payload_row']==str(row)
  vec[int(x['id'])]=(op,row,hashlib.sha256(updates[row*64:row*64+64]).hexdigest())
  prefix.append(fp());vis.append((commits[i][0],unlocks[i]))
 candidates=[[(v[2],v[3],i,ops[i]) for i,v in enumerate(times) if not common(pub,v[2],v[3])],[(a,b,i,None) for i,(a,b) in enumerate(pub) if state(b)[0]<=state(a)[0]],[(a,b,i,'II') for i,(a,b) in enumerate(cc['II']) if not common(sample,a,b)]]
 for row,choices in zip(tab('cases'),candidates,strict=True):
  assert int(row['n'])==len(choices)
  if choices:
   u,v,i,op=min(choices,key=lambda z:(z[0]-z[1],z[0],z[2]));assert [int(row['start']),int(row['end'])]==[u,v] and (not op or row['id']==op)
 pts=[]
 for k in range(151):
  t=k*50*M;q,h,f=state(t);s=visible(vis,t)
  entry=unique(x for x in tab('eligibility') if int(x['k'])==k)
  assert s!=None and prefix[s]==entry['mapping']
  swt=max([x for x in by['merged']+by['cp'] if x[0]<t],default=(0,0,0,0,0,0,1,0,1))
  z=(q,h,f,s,swt[5],swt[6],s-swt[5],swt[8],sum(t<=u<t+50*M for u in gates),sum(v[0]<t for v in times))
  assert z==tuple(int(entry[key]) for key in 'Q A F S C G delta segments new prefix'.split())
  cross=any(a<t<=b for a,b in pub);assert str(cross)==entry['cross']
  pts.append((z,cross,prefix[s],entry))
 import deepcheck
 deepcheck.run(tab,name,spans,waits,cc,events,times,ops,common,merge,unique,M)
 print(name,'OK',count,len(times),len(rec),len(matches),flush=True)
 return pts,ss,times
def pairs(n,recon):
 actual=readtable(n,'matches');join_arm((x['arm'],x['k']) for x in actual)
 good=[];out=readtable(n,'pairs')
 for ix in [0,1]:
  last=-10
  for k,((a,x,f,p),(b,y,g,q)) in enumerate(zip(recon[ix][0],recon[3-ix][0],strict=True)):
   reasons=[x or y,bool(a[8])==bool(b[8]),a[9]!=b[9],0 in (a[0],b[0]),8!=min(a[1],b[1]),a[3]!=b[3],f!=g,abs(a[0]-b[0])>2,bool(a[2])!=bool(b[2]) or abs(a[2]-b[2])>2]
   flags=';'.join(k0 for k0,v in zip('crossing exposure prefix empty idle sequence mapping depth slots'.split(),reasons) if v)
   assert p['flags']==q['flags']==flags and p['first']==q['first']==(flags.split(';')[0] if flags else 'matched')
   if flags:continue
   keep=k-last>=10
   if keep:last=k
   exp=ix if a[8] else 3-ix
   good.append((str(k),names[exp],names[3-exp],str(keep),str(a[4:8]==b[4:8])))
   row=unique(r for r in out if r['exposed']==names[exp] and int(r['k'])==k)
   for label,side in [('exp_',exp),('ctrl_',3-exp)]:
    pts,ss,v=recon[side];t=k*50*M;u=t+500*M;R=sum(min(z[6],u)-t for z in v if z[3]<t<=z[6]);L=sum(overlap(t,u,z[2],z[3]) for z in v)
    T=half(ss,pts[k][0][0],t)
    assert int(row[label+'R8'])==R and int(row[label+'Larea'])==L and row[label+'T']==('' if T is None else str(T)) and int(row[label+'restricted'])==bounded(T)
 assert len(out)==len(good) and good==[tuple(x[k] for k in ('k','exposed','control','keep','physical')) for x in actual]
def main(n,sealed):
 if sealed:
  m=n/'manifest.json';assert sha(m)==m.with_suffix('.sha256').read_text().strip()
  manifest=j(m);assert manifest=={f.relative_to(n).as_posix():[f.stat().st_size,sha(f)] for f in n.rglob('*') if f.is_file() and f not in (m,m.with_suffix('.sha256'))}
 for k in ('plan','inputs','selection','results'):
  p=n/'meta'/(k+'.json');assert sha(p)==p.with_suffix('.sha256').read_text().strip()
 for path,(size,h) in j(n/'meta/inputs.json').items():assert sha(path)==h,path
 for key,h in j(n/'meta/results.json')['tables'].items():assert sha(n/'tables'/key)==h
 recon=[rebuild(n,i) for i in range(4)];pairs(n,recon)
 path=j(n/'meta/paths.json')
 assert path['decision']=='foreground' and path['pair']=='insufficient'
 assert all(sha(n/'tables'/k)==h for k,h in path['tables'].items())
 pairrows=readtable(n,'pairs')
 assert any(len([x for x in pairrows if x['keep']=='True' and x['exposed']==k])<2 for k in ['DAB-B','DBA-B'])
 print('VERIFIED 80886 events 2080 operations 368 receipts 48 no-effect failures 604 anchors',flush=True)
if __name__=='__main__':main(Path(sys.argv[1]).resolve(),'--sealed' in sys.argv)
