from freeze import *
import csv,bisect,struct,itertools,statistics,collections
from collections import Counter,defaultdict,deque,namedtuple
M=10**6;W8=8000*M;D=50*M;H5=500*M
names=['DAB-A','DAB-B','DBA-B','DBA-A']
ev=namedtuple('ev','t tid i k a b c d e line')
def lines(p):return [json.loads(x) for x in p.read_bytes().splitlines()]
def union(seq):
 out=[]
 for a,b in sorted(seq):
  if b<=a:continue
  if out and a<=out[-1][1]:out[-1]=(out[-1][0],max(out[-1][1],b))
  else:out.append((a,b))
 return out
def length(xs):return sum(b-a for a,b in union(xs))
def clip(a,b,c,d):return max(0,min(b,d)-max(a,c))
def hit(xs,a,b):return sum(clip(a,b,c,d) for c,d in xs)
def inter(xs,ys):return union((max(a,c),min(b,d)) for a,b in xs for c,d in ys if a<d and c<b)
def join(v):return ';'.join(map(str,v))
def one(seq):
 a,=seq;return a
def dist(v):
 v=sorted(v);n=len(v)
 return dict(n=n,avg=sum(v)/n if n else 'NA',**{'p'+str(k):v[(n*k-1)//100] if n else 'NA' for k in (50,95,99,100)})
def savecsv(f,v,fields=None):
 with f.open('x',encoding='utf8',newline='') as out:
  w=csv.DictWriter(out,fieldnames=fields or list(dict.fromkeys(k for r in v for k in r)),lineterminator='\n');w.writeheader();w.writerows(v)
def cat(q,f,a):return '-' if not q else 'I' if a==8 else 'II' if not f else 'III'
def key(x):return x['op']
def fingerprint(data):return hashlib.sha256(json.dumps(sorted(data.items()),separators=(',',':')).encode()).hexdigest()
def periods(a,b):return [(a,b)] if a is not None and b is not None and a<b else []
def first(xs,t):return min((x for x in xs if x>=t),default=None)
class Scene:
 def __init__(s,tag,p,tables):
  s.tag=tag;s.p=p;s.out=tables;s.name=names[tags.index(tag)]
  s.trace=lines(p/'trace.jsonl');s.rec={x['operation_id']:x for k in ['queries','writes'] for x in lines(p/(k+'.jsonl'))}
  s.ids=[x['operation_id'] for x in s.trace];assert len(set(s.ids))==len(s.rec)==len(s.ids)==520
  s.rs=[];s.lanes=defaultdict(list);s.events=defaultdict(list)
  with (p/'probe.csv').open() as f:
   rows=csv.reader(f);s.origin,n,lost,size=map(int,next(rows))
   for ln,line in enumerate(rows,2):
    x=ev(*(int(v) if j!=3 else v for j,v in enumerate(line)),ln)
    lane=s.lanes[x.tid];assert not lane or x.t>=lane[-1].t
    lane.append(x);s.events[x.k].append(x);s.rs.append(x)
  obs=read(p/'observation.json')
  assert s.origin>0 and n==len(s.rs)==[20231,20191,20189,20275][tags.index(tag)] and lost==obs['dropped']==0 and len(s.lanes)==obs['streams']==11 and obs['bytes']==size+163840
  s.rs.sort(key=lambda x:x.t)
  for x in s.rs:s.add('events',**x._asdict())
  s.end=one(s.events['drained']).t
  s.windows={'run':(0,W8),'drain':(W8,s.end),'all':(0,s.end)}
  s.queue();s.locks();s.versions();s.grid()
 def add(s,table,**row):s.out[table].append(dict(run=s.name,**row))
 def queue(s):
  q=f=a=0;f=14;fifo=deque();ready=deque();busy={};used={};cycles=Counter()
  s.ops={};s.states=[];s.times=[];prev=0;s.segs=[]
  changes={'dispatch':(0,0,0),'enqueue':(1,0,0),'take':(-1,-1,1),'release_worker':(0,0,-1),'result_free':(0,1,0)}
  assert not s.events['reject']
  for t,group in itertools.groupby((x for x in s.rs if x.k in changes),key=lambda x:x.t):
   pending=list(group)
   if prev<t:s.segs.append((prev,t,q,f,a,cat(q,f,a)))
   prev=t
   while pending:
    viable=[]
    for x in pending:
     y=changes[x.k];post=(q+y[0],f+y[1],a+y[2]);want=x[6:9] if x.k=='dispatch' else x[4:7]
     if post==want and not any(z.tid==x.tid and z.line<x.line for z in pending):viable.append((x,post))
    assert len(viable)==1,(pending,viable)
    x,(q,f,a)=viable[0];pending.remove(x)
    if x.k=='dispatch':
     assert x.i==len(s.ops) and x.b<=x.t
     op=s.ids[x.i];s.ops[op]=dict(op=op,ordinal=x.i,scheduled=x.a,dispatch=x.b)
    elif x.k=='enqueue':
     op=s.ids[x.i];fifo.append(op);s.ops[op].update(enqueue=t,enqQ=q,enqF=f,enqA=a)
    elif x.k=='take':
     op=fifo.popleft();assert op==s.ids[x.i] and x.tid not in busy and 1<=x.d<=14 and x.d not in used
     busy[x.tid]=used[x.d]=op;cycles[x.d]+=1
     s.ops[op].update(take=t,tid=x.tid,slot=x.d,cycle=cycles[x.d])
    elif x.k=='release_worker':
     op=busy.pop(x.tid);assert used[x.d]==op==s.ids[x.i];ready.append(op);s.ops[op]['release']=t
    else:
     assert x.d!=0;op=used.pop(x.d);assert ready.popleft()==op
     s.ops[op]['free']=t
    assert q==len(fifo) and a==len(busy)<=8 and f==14-len(used) and 14-f-a==len(ready)
    s.times.append(t);s.states.append((q,f,a));s.add('resources',line=x.line,t=t,event=x.k,op=op,Q=q,F=f,A=a,O=14-f-a)
  assert (q,f,a)==(0,14,0) and prev<=s.end
  s.segs.append((prev,s.end,0,14,0,'-'))
  for u,v,q,f,a,k in s.segs:s.add('segments',start=u,end=v,Q=q,A=a,F=f,O=14-f-a,category=k)
  s.workers={x.tid for x in s.events['take']};assert len(s.workers)==8
  s.byop=defaultdict(list)
  for tid in s.workers:
   active=None
   for x in s.lanes[tid]:
    if x.k=='take':assert active is None;active=s.ids[x.i]
    if active:
     assert x.i==s.ops[active]['ordinal'];s.byop[active].append(x)
    if x.k=='release_worker':active=None
   assert active is None
  assert len(s.ops)==520 and len(s.events['result_free'])==520
  for op,o in s.ops.items():
   z=s.rec[op];tr=s.trace[o['ordinal']];events=s.byop[op]
   assert z['run_id']=='mix-80' and tr['arrival_index']==o['ordinal'] and z['status'] in ('ok','error')
   val=lambda name:one(x for x in events if x.k==name)
   o.update(api=val('begin_api').a,done=val('end_api').a,kind='q' if tr['kind']=='query' else 'w' if z['status']=='ok' else 'fail')
   if o['kind']=='q':assert z['status']=='ok' and z['query_id']==tr['query_id']
   assert [o[k] for k in ['scheduled','api','done']]==[int(z[k+'_ns']) for k in ['scheduled','api_start','completed']]
   tt=[o[k] for k in 'scheduled dispatch enqueue take api done release free'.split()]
   assert tt==sorted(tt)
   o.update(dict(zip('late before_enqueue queue prepare service post held'.split(),[b-a for a,b in zip(tt,tt[1:])])),total=tt[-1]-tt[3],worker=tt[-2]-tt[3],e2e=tt[5]-tt[0])
 def state(s,t,before=True):
  j=(bisect.bisect_left if before else bisect.bisect_right)(s.times,t)
  return s.states[j-1] if j else (0,14,0)
 def locks(s):
  s.tasks=[];s.lk=[];s.samples=[];s.stats=[];s.workerlock={}
  for tid,lane in s.lanes.items():
   task=lock=poll=stats=sample=op=None;closing=False
   for x in lane:
    k=x.k
    if k=='take':op=s.ids[x.i]
    if k=='release_worker':op=None
    if k=='sample':sample=x
    if k=='sample_end':s.samples.append((sample.t,x.t));sample=None
    if k=='stats':stats=x
    if k=='stats_end':s.stats.append((stats.t,x.t));stats=None
    if k=='stop':closing=True
    if k=='poll':poll=x
    if k=='poll_result':poll=None
    if k in ('checkpoint_start','compaction_start'):
     assert task is None
     task=dict(id=x.line,type=k.split('_')[0],start=x.t,tid=tid);s.tasks.append(task)
    if task and k in 'serial capture cp_materialize read graph write_graph staged publishing manifest replace current adopt cp merged recycled task_end failure no_pair workspace_busy slots'.split():
     task[k]=x.t
     if k in ('cp','merged'):task.update(success=x.t,S=x.a,C=x.b,G=x.c,delta=x.d,segments=x.e)
     if k=='task_end':task=None
    if k in ['X_ask','S_ask']:
     assert lock is None
     role=('reader' if k=='S_ask' else 'writer') if op else 'stats' if stats else ('publish' if 'publishing' in task else 'capture' if task['type']=='checkpoint' else 'merge_source') if task else ('retry' if not x.a else 'poll') if poll else 'close' if closing else 'other'
     lock=dict(tid=tid,op=op,role=role,task=task['id'] if task else None,mode=k[0],line=x.line,ask=x.t,logger=int(bool(sample)))
     s.lk.append(lock)
     if op:assert op not in s.workerlock;s.workerlock[op]=lock
     if role=='publish':assert k=='X_ask';task['lock']=lock
    if k in 'gate gate_fail view_ask view view_fail gate_leave view_leave view_free'.split():
     assert lock and k not in lock,(tid,x)
     lock[k]=x.t
     if k in ('gate_fail','view_free') or k=='gate_leave' and 'view_fail' in lock:lock=None
   assert not any([task,lock,stats,poll,op,sample])
  assert len(s.workerlock)==520
  for l in s.lk:
   if 'gate' in l:
    assert l['ask']<=l['gate']<=l['view_ask']<=l.get('view',l.get('view_fail'))<=l['gate_leave']
    if 'view' in l:assert l['gate_leave']<=l['view_leave']<=l['view_free']
   s.add('locks',**l)
  s.tasks.sort(key=lambda x:x['start'])
  s.pub=union([i for l in s.lk if l['role']=='publish' for i in held(l)])
  s.samples.sort()
  samples=lines(s.p/'samples.jsonl');assert len(samples)==len(s.samples)
  for ((a,b),sample),x in zip(zip(s.samples,samples),s.events['sample_end'],strict=True):
   assert int(sample['sampled_ns'])<=a and x.a==int(sample['engine']['stats_collection_ns']) and b==x.t
 def versions(s):
  w=lines(s.p/'writes.jsonl');rc=lines(s.p/'receipts.jsonl')
  assert [x for x in w if x['status']=='ok']==rc
  rc.sort(key=lambda x:int(x['sequence']))
  assert len(rc)==[58,104,104,102][tags.index(s.tag)]
  folder=s.p/'inputs';base=(folder/'base.f32').read_bytes();up=(folder/'updates.f32').read_bytes()
  data={v:('base',i,hashlib.sha256(base[i*64:i*64+64]).hexdigest()) for i,(v,) in enumerate(struct.iter_unpack('<Q',(folder/'base.ids.u64').read_bytes()))}
  assert len(data)==256 and len(base)==256*64
  for v,(op,i,h) in data.items():s.add('writeset',S=0,id=v,op=op,row=i,hash=h)
  s.fp=[fingerprint(data)];s.writes=[]
  for seq,z in enumerate(rc,1):
   assert int(z['sequence'])==seq
   op=z['operation_id'];o=s.ops[op];l=s.workerlock[op];v=int(z['id']);i=int(z['payload']['row'])
   raw=up[i*64:i*64+64];assert len(raw)==64
   data[v]=(op,i,hashlib.sha256(raw).hexdigest())
   c=one(x for x in s.byop[op] if x.k=='commit')
   assert c.a==seq and l['view']<=c.t<=l['view_leave']<=l['view_free']
   s.writes.append((c.t,l['view_free']));s.fp.append(fingerprint(data))
   s.add('writeset',S=seq,id=v,op=op,row=i,hash=data[v][2],map_hash=s.fp[-1],commit=c.t,unlock=l['view_free'])
  s.switch=sorted((x.t,x) for k in ('cp','merged') for x in s.events[k])
  def physical(t):
   prev=[x for u,x in s.switch if u<t]
   c,g,n=(prev[-1].b,prev[-1].c,prev[-1].e) if prev else (0,1,1)
   return c,g,n
  s.physical=physical
  for j,(t,x) in enumerate(s.switch,2):
   assert x.a==sum(u<t for u,v in s.writes) and x.c==j and x.d==x.a-x.b,(x,j)
  for x in s.events['state']+s.events['slot']:
   c,g,n=physical(x.t)
   assert (x.a,x.b)==(sum(u<x.t for u,v in s.writes),c) and (x.c,x.d)==((g,x.a-c) if x.k=='state' else (x.a-c,g)),x
  for op,o in s.ops.items():
   z=s.rec[op];l=s.workerlock[op];tr=s.trace[o['ordinal']]
   if o['kind']=='q':
    assert int(z['snapshot_sequence'])==sum(a<l['view'] for a,b in s.writes) and int(z['view_generation'])==physical(l['view'])[1]
   else:
    assert (z['id'],z['operation'],z['payload']['row'])==(tr['id'],tr['operation'],tr['payload_row'])
    x=one(x for x in s.byop[op] if x.k=='slot');assert (x.c==16)==bool(x.e)==(o['kind']=='fail')
    if x.e:
     assert z['sequence'] is None and z['error']['write_effect']=='none' and z['error']['attempted_sequence'] is None and not any(x.k=='commit' for x in s.byop[op])
  ctr=one(s.events['counters']);su=read(s.p/'summary.json')['maintenance']
  assert ctr[4:7]==tuple(int(su[k]) for k in ('published_sequence','checkpoint_sequence','view_generation')) and ctr.a==len(rc)
  assert physical(ctr.t)[:2]==(ctr.b,ctr.c)
  s.points=[]
 def grid(s):
  for k in range(151):
   t=k*D;q,f,a=s.state(t)
   S=sum(v<t for u,v in s.writes);c,g,n=s.physical(t)
   pending=any(u<=t<=v for u,v in s.writes)
   gates=[l['gate'] for l in s.lk if l['role']=='publish' and 'gate' in l]
   cross=any(u<t<=v for u,v in s.pub)
   exposure=sum(t<=u<t+D for u in gates)
   s.points.append(dict(run=s.name,k=k,t=t,Q=q,A=a,F=f,S=S,mapping=s.fp[S],pending=pending,C=c,G=g,delta=S-c,segments=n,prefix=sum(o['scheduled']<t for o in s.ops.values()),cross=cross,new=exposure,control=not hit(s.pub,t,t+D),later=sum(t+D<=u<t+H5 for u in gates),physical_known=not (pending or cross)))
def held(l):return periods(l.get('gate'),l.get('gate_leave'))+periods(l.get('view'),l.get('view_leave'))
reasons='unknown crossing exposure prefix empty idle sequence mapping depth slots'.split()
def select(scenes,tables):
 for arm,j in [('A',0),('B',1)]:
  x,y=scenes[j],scenes[3-j];last=-20
  for a,b in zip(x.points,y.points):
   e,c=(a,b) if a['new'] else (b,a)
   flags=[a['pending'] or b['pending'],a['cross'] or b['cross'],bool(a['new'])==bool(b['new']),a['prefix']!=b['prefix'],not min(a['Q'],b['Q']),min(a['A'],b['A'])!=8,a['S']!=b['S'],a['mapping']!=b['mapping'],abs(a['Q']-b['Q'])>2,(not a['F'])!=(not b['F']) or abs(a['F']-b['F'])>2]
   why=[r for r,f in zip(reasons,flags) if f];k=a['k'];direction='NA' if flags[2] else e['run']
   for u in (a,b):
    u.update(direction=direction,flags=join(why),first=why[0] if why else 'matched')
    tables['eligibility'].append(u)
   if not why:
    assert c['control'] and e['new']
    strict=all(a[key]==b[key] for key in ['C','G','delta','segments'])
    keep=k>=last+10
    tables['matches'].append(dict(arm=arm,k=k,exposed=e['run'],control=c['run'],keep=keep,covered_by='' if keep else last,physical=strict))
    if keep:last=k
  for src,peer in [(x,y),(y,x),(None,None)]:
   pts=x.points if not src else [u for u in src.points if u['new']]
   match=[v for v in tables['matches'] if v['arm']==arm and (not src or v['exposed']==src.name)]
   tables['coverage'].append(dict(arm=arm,source=src.name if src else 'all',den=len(pts),new=sum(bool(u['new']) for u in pts) if src else sum(bool(a['new'] or b['new']) for a,b in zip(x.points,y.points)),one=sum(u['direction']!='NA' for u in pts),clear=sum(u['direction']!='NA' and not {'unknown','crossing'}.intersection(u['flags'].split(';')) for u in pts),both_busy=sum(not set(reasons[:6]).intersection(u['flags'].split(';')) for u in pts),same_S=sum(not set(reasons[:7]).intersection(u['flags'].split(';')) for u in pts),matched=len(match),unmatched=1-len(match)/len(pts) if pts else 'NA',keep=sum(v['keep'] for v in match),strict=sum(v['physical'] for v in match),**{r:sum(u['first']==r for u in pts) for r in reasons}))
def parse(n):
 st=check(n/'meta/plan.json');assert st['input_sha256']==sha(n/'meta/inputs.json')
 for f,(size,h) in check(n/'meta/inputs.json').items():assert sha(f)==h,f
 tables=defaultdict(list);scenes=[Scene(t,Path(st['sources'][t]),tables) for t in tags]
 assert all(x.trace==scenes[0].trace for x in scenes)
 select(scenes,tables);return scenes,tables
def match_stage(n,tables):
 base=n/'tables';files={}
 for k in ('eligibility','matches','coverage'):
  p=base/(k+'.csv')
  savecsv(p,tables[k],None if k!='matches' else 'arm k exposed control keep covered_by physical'.split());files[k]=sha(p)
 seal(n/'meta/selection.json',dict(time=now(),plan=sha(n/'meta/plan.json'),files=files))
def start(n):
 ss,t=parse(n);match_stage(n,t)
 print(t['coverage'],t['matches'])
def blocks(l):
 return [('gate',l['ask'],l.get('gate',l.get('gate_fail')))]+([('view',l['view_ask'],l.get('view',l.get('view_fail')))] if 'gate' in l else [])
def conflicts(s):
 s.direct=[];s.sw=[];s.swpub=[];s.retry=[];s.joins=[];s.causes=defaultdict(list)
 for l in s.lk:
  if not (l['op'] or l['logger'] or l['role']=='publish'):continue
  for r,a,b in blocks(l):
   if l['logger']:s.sw.append((a,b))
   cuts={a,b};edges=[]
   for h in s.lk:
    if h is l or r not in h or (r=='view' and l['mode']==h['mode']=='S'):continue
    u,v=max(a,h[r]),min(b,h[r+'_leave'])
    if v<=u:continue
    cuts.update([u,v]);edges.append((u,v,h['role']))
    z=dict(resource=r,start=u,end=v,waiter=l['role'],thread=l['tid'],op=l['op'],owner=h['role'],owner_op=h['op'],owner_thread=h['tid'],owner_task=h['task'],ask_line=l['line'],owner_line=h['line'])
    s.joins.append(z);s.add('intersections',**z)
    if l['op'] and h['role']=='publish':s.direct.append((u,v))
    if l['op'] and h['role']=='retry' and r=='gate':s.retry.append((u,v))
    if l['logger'] and h['role']=='publish':s.swpub.append((u,v))
   if l['op']:
    for m,n in itertools.pairwise(sorted(cuts)):
     roles={k for u,v,k in edges if u<=m<v}
     role='mixed' if len(roles)>1 else next(iter(roles),'unknown')
     s.causes[l['op']].append((m,n,r,role))
 for k in ('direct','sw','swpub','retry'):setattr(s,k,union(getattr(s,k)))
def phases(s):
 s.phases=[];s.parts=defaultdict(list)
 for op,o in s.ops.items():
  lane=s.byop[op];a=o['api'];b=o['done'];l=s.workerlock[op]
  scope=one(x for x in lane if x.k=='api')
  assert scope.a==o['ordinal'] and scope.b<=a<=b<=scope.c
  steps=[(scope.b,0)]+[(x.t,x.a) for x in lane if x.k=='phase']
  assert steps[-1]==(scope.c,0)
  clocks=Counter()
  for (u,k),(v,j) in itertools.pairwise(steps):clocks[k]+=v-u
  assert clocks==Counter({x.a:x.b for x in lane if x.k=='metric'})
  stage='admission lock base incremental refine delta versions append sync publish_self background'.split()
  w=blocks(l);reserve=[x.t for x in lane if x.k in ('reserve','slot')]
  cuts=sorted({o['take'],a,b,o['release'],*[t for t,i in steps if a<t<b],*[t for _,u,v in w for t in (u,v)],*reserve})
  assert a<=w[0][1]<=w[-1][2]<=b
  for u,v in itertools.pairwise(cuts):
   if u<a:k='prepare'
   elif u>=b:k='post'
   elif any(m<=u<n for _,m,n in w):k=next(r for r,m,n in w if m<=u<n)
   elif reserve and reserve[0]<=u<reserve[1]:k='reserve_span'
   else:
    k=stage[next(i for t,i in reversed(steps) if t<=u)]
    if k in ['admission','lock']:k='write_admit' if k=='admission' and o['kind']!='q' else 'unknown'
   s.phases.append((u,v,op,k));s.parts[op].append((u,v,k))
   s.add('phases',op=op,tid=o['tid'],kind=o['kind'],start=u,end=v,phase=k)
  assert sum(v-u for u,v,k in s.parts[op])==o['worker']
  for x in lane:
   if x.k in 'api demand demand2 metric slot appended synced commit'.split():s.add('markers',op=op,**x._asdict())
  if o['kind']=='q':assert one(x for x in lane if x.k=='demand').a==o['ordinal']
  assert (o['kind']=='w')==any(x.k=='synced' for x in lane)
  s.add('slots',**o)
def active(s,t):
 return [o for o in s.ops.values() if o['take']<=t<o['release']]
def showing(s,t):
 return join(str(o['tid'])+':'+o['op']+':'+next(k for u,v,k in s.parts[o['op']] if u<=t<v) for o in active(s,t))
def pending(s,t):
 return join(str(o['slot'])+':'+str(o['cycle'])+':'+o['op'] for o in s.ops.values() if o['release']<=t<o['free'])
def minus(xs,ys):
 return union((u,v) for a,b in xs for u,v in itertools.pairwise(sorted({a,b,*[t for y in ys for t in y if a<t<b]})) if not hit(ys,u,v))
def measure(s):
 s.categories={k:union((u,v) for u,v,q,f,a,c in s.segs if c==k) for k in ['I','II','III']}
 cc=s.categories;I=cc['I'];s.empty=union((u,v) for u,v,q,f,a,c in s.segs if not f)
 cc.update(double=inter(I,s.empty),solo=minus(I,s.empty),direct=inter(I,s.direct),held_only=inter(I,minus(s.pub,s.direct)),absent=minus(I,s.pub))
 ops=list(s.ops.values())
 for o in ops:
  u=o['enqueue'];v=o['take']
  o.update({k:hit(xs,u,v) for k,xs in cc.items()})
  assert o['queue']==o['I']+o['II']+o['III'] and o['I']==o['direct']+o['held_only']+o['absent']==o['double']+o['solo']
  o.update(self_pub=length([(z['start'],z['end']) for z in s.joins if z['op']==o['op'] and z['owner']=='publish']))
  s.add('requests',**o)
 for label,subset in [('query',['q']),('writes',['w','fail']),('ack',['w']),('fail',['fail'])]:
  ls=[o for o in ops if o['kind'] in subset]
  s.add('quantiles',kind=label,**dist([o['queue'] for o in ls]))
  if ls:s.add('slowest',group=label,**max(ls,key=lambda x:x['queue']))
 for window,(a,b) in s.windows.items():
  zz=[(q,f,n,c,clip(a,b,u,v)) for u,v,q,f,n,c in s.segs if u<b and v>a]
  tw=sum(dt for q,f,n,c,dt in zz if q);ta=sum(q*dt for q,f,n,c,dt in zz)
  integrals=[ta]+[sum(dt*factor(f,n) for q,f,n,c,dt in zz) for factor in (lambda f,n:n,lambda f,n:14-f,lambda f,n:14-f-n)]
  assert integrals==[sum(clip(a,b,o[left],o[right]) for o in ops) for left,right in [('enqueue','take'),('take','release'),('take','free'),('release','free')]]
  s.add('integrals',window=window,start=a,end=b,Q=ta,A=integrals[1],occupied=integrals[2],O=integrals[3])
  for k,xs in cc.items():
   inside=inter(xs,[(a,b)]);wall=length(inside)
   tally=[hit(inside,o['enqueue'],o['take']) for o in ops]
   area=sum(tally);peaks=[(q,hit(inside,u,v)) for u,v,q,f,n,c in s.segs if q and (c==k or c=='I' and k not in ['II','III'])]
   assert area==sum(q*h for q,h in peaks)
   s.add('queue_breakdown',window=window,category=k,wall=wall,area=area,total_wall=tw,total_area=ta,wall_share=wall/tw if tw else 'NA',area_share=area/ta if ta else 'NA',longest=max((v-u for u,v in inside),default=0),requests=sum(h>0 for h in tally),avg=area/wall if wall else 'NA',peak=max((q for q,h in peaks if h),default=0))
  focus=inter(I,[(a,b)]);parts=defaultdict(Counter);causes=Counter();thread=defaultdict(Counter)
  for u,v,op,k in s.phases:
   dt=hit(focus,u,v);o=s.ops[op];parts[o['kind']][k]+=dt;thread[o['tid']][k]+=dt
  for op,z in s.causes.items():
   for u,v,r,h in z:causes[h]+=hit(focus,u,v)
  total=sum(parts.values(),Counter());assert sum(total.values())==8*length(focus)
  assert sum(causes.values())==total['gate']+total['view']
  for kind,row in list(parts.items())+[('all',total)]:
   s.add('worker_breakdown',window=window,kind=kind,total=sum(row.values()),**row)
  for tid,row in thread.items():s.add('threads',tid=tid,window=window,**row)
  s.add('owners',window=window,**causes)
def pubs(s):
 s.pubs=[]
 for task in s.tasks:
  l=task.get('lock',{});xs=union(held(l))
  status='success' if 'success' in task else 'no_switch' if 'view' in l else 'view_failed' if 'gate' in l else 'gate_failed' if l else 'before_publish'
  r={k:v for k,v in task.items() if k!='lock'}
  r.update(status=status,**{k:v for k,v in l.items() if k not in ('tid','op','task','role','mode','logger')})
  if xs:
   a=xs[0][0];b=xs[-1][1];pre=s.state(a);post=s.state(b)
   blocked=[z for z in s.joins if z['op'] and z['owner_task']==task['id'] and z['owner']=='publish']
   ops=list(s.ops.values());prior=min((o for o in ops if o['take']<b<=o['release']),key=lambda o:o['release'],default={})
   later=min((o for o in ops if o['take']>=prior.get('release',s.end+1)),key=lambda o:o['take'],default={})
   wall=length((z['start'],z['end']) for z in blocked)
   thread=sum(length((z['start'],z['end']) for z in blocked if z['op']==op) for op in set(z['op'] for z in blocked))
   g=l['gate_leave']-a;v=l.get('view_leave',0)-l.get('view',0)
   r.update(begin=a,end=b,gate_ns=g,X_ns=v,union_ns=length(xs),overlap=g+v-length(xs),gate_view_wait=l.get('view',l.get('view_fail'))-l['view_ask'],Q0=pre[0],F0=pre[1],A0=pre[2],Q1=post[0],F1=post[1],A1=post[2],arrivals=sum(a<=o['enqueue']<b for o in ops),takes=sum(a<=o['take']<b for o in ops),affected=len(set(z['op'] for z in blocked)),ops=join(sorted(set(z['op'] for z in blocked))),direct_wall=wall,direct_thread=thread,no_wait=length(xs)-wall,prior=prior.get('op'),release=prior.get('release'),later=later.get('op'),take=later.get('take'),workers=showing(s,a))
   assert post[0]-pre[0]==r['arrivals']-r['takes']
   for op in sorted(set(z['op'] for z in blocked)):
    o=s.ops[op];rel=o['release'];firsttake=min((x for x in ops if x['take']>=rel),key=lambda x:x['take'],default={})
    matches=[(x['start'],x['end']) for x in blocked if x['op']==op]
    waiting=[x for x in ops if x['enqueue']<rel<=x['take']]
    s.add('chains',task=task['id'],gate=a,end=b,op=op,tid=o['tid'],wait_start=min(u for u,v in matches),wait_end=max(v for u,v in matches),I_direct=length(inter(matches,s.categories['I'])),release=rel,state=s.state(rel),waiting=join(x['op'] for x in waiting),next=firsttake.get('op'),take=firsttake.get('take'),next_tid=firsttake.get('tid'),enqueue=firsttake.get('enqueue'))
   s.pubs.append(r)
  s.add('publications',**r)
def logger(s):
 ops=list(s.ops.values());free=sorted(o['free'] for o in ops);take=sorted(o['take'] for o in ops)
 assert not any(hit(s.samples,o['free'],o['free']+1) for o in ops)
 for a,b in s.samples:
  u,v=one((u,v) for u,v in s.stats if a<=u<=v<=b)
  f=first(free,b);t=first(take,f) if f else None
  s.add('logger',start=a,end=b,stats=u,stats_end=v,wait=hit(s.sw,a,b),publish=hit(s.swpub,a,b),state0=s.state(a),state1=s.state(b),free=f,take=t,lag=f-b if f else None,resume=t-f if t else None)
 for k in ('II','double'):
  for a,b in s.categories[k]:
   held0=[o for o in ops if o['take']<=a<o['free']]
   old=[o for o in held0 if o['release']<=a];longest=min(old,key=lambda o:o['release'])
   ret=min(held0,key=lambda o:o['free']);f=ret['free'];t=first(take,f)
   sample=[(u,v) for u,v in s.samples if v>a and u<b]
   sample_end=max((v for u,v in sample),default=None)
   state=s.state(a,False);end=s.state(b,False)
   if k=='II':assert f==b and t is not None
   s.add('pressure',category=k,start=a,end=b,dt=b-a,prior=s.state(a),Q=state[0],A=state[2],O=len(old),Q1=end[0],A1=end[2],F1=end[1],slots=join(str(o['slot'])+':'+str(o['cycle'])+':'+o['op'] for o in held0),retained=pending(s,a),oldest=longest['op'],oldest_slot=longest['slot'],age=a-longest['release'],released=join(o['op'] for o in held0 if a<o['release']<=b),first_free=f,returned=ret['op'],take=t,resume=t-f if t else None,exit='free' if b==f else 'worker',stats=hit(s.samples,a,b),inner=hit(s.stats,a,b),stats_wait=hit(s.sw,a,b),stats_publish=hit(s.swpub,a,b),sample_end=sample_end,lag=f-sample_end if sample_end else None,publish=hit(s.pub,a,b),workers=showing(s,a))
 for label,xs in [('II',s.categories['II']),('double',s.categories['double']),('all_empty',s.empty),('all',[(0,s.end)])]:
  for window,(a,b) in s.windows.items():
   z=inter(xs,[(a,b)]);dt=length(z);sample=length(inter(s.samples,z))
   s.add('slot_summary',window=window,category=label,count=len(z),wall=dt,backlog=length(inter(z,union((u,v) for u,v,q,f,n,c in s.segs if q))),idle=length(inter(z,union((u,v) for u,v,q,f,n,c in s.segs if n<8))),stats=sample,outside=dt-sample,inner=length(inter(s.stats,z)),stats_wait=length(inter(s.sw,z)),stats_publish=length(inter(s.swpub,z)))
 for k in ('total','held','worker'):
  m=max(ops,key=lambda x:x[k]);s.add('slot_dist',metric=k,longest=m['op'],**dist([x[k] for x in ops]))
 for k in ('II','double'):
  rows=[x for x in s.out['pressure'] if x['run']==s.name and x['category']==k]
  for metric in ('lag','resume'):s.add('slot_dist',metric=k+'_'+metric,longest='',**dist([x[metric] for x in rows if x[metric]!=None]))
def cases(s):
 ops=list(s.ops.values())
 A=[(o['enqueue'],o['take'],o['ordinal'],o['op']) for o in ops if not hit(s.pub,o['enqueue'],o['take'])]
 B=[(x['begin'],x['end'],x['id'],x['id']) for x in s.pubs if x['Q1']<=x['Q0']]
 C=[(u,v,0,'II') for u,v in s.categories['II'] if not hit(s.samples,u,v)]
 for kind,choices in zip('ABC',[A,B,C]):
  if not choices:s.add('cases',case=kind,n=0,id='NA');continue
  a,b,_,name=min(choices,key=lambda x:(x[0]-x[1],x[0],x[2]))
  s.add('cases',case=kind,n=len(choices),id=name,start=a,end=b,dt=b-a,state0=s.state(a,kind=='B'),state1=s.state(b),workers=showing(s,a),retained=pending(s,a),stats=hit(s.samples,a,b),publish=hit(s.pub,a,b))
  detail(s,a,b,kind)
 o=s.ops['w-100'];s.add('w100',**o,workers=showing(s,o['enqueue']),stats=hit(s.samples,o['enqueue'],o['take']),stats_pub=hit(s.swpub,o['enqueue'],o['take']))
 detail(s,o['enqueue'],o['take'],'w100')
def detail(s,a,b,label):
 for u,v,op,k in s.phases:
  if u<b and v>a:
   o=s.ops[op];x=max(a,u);y=min(b,v)
   s.add('case_workers',case=label,op=op,tid=o['tid'],kind=o['kind'],phase=k,start=x,end=y,I=hit(s.categories['I'],x,y),state0=s.state(x,False),slot=o['slot'],released=o['release'],owners=join(str(z['owner'])+':'+str(z['owner_op'] or z['owner_task']) for z in s.joins if z['op']==op and z['start']<y and z['end']>x))
 for u,v,q,f,n,c in s.segs:
  if u<b and v>a:
   x=max(a,u);y=min(b,v)
   s.add('case_states',case=label,start=x,end=y,Q=q,F=f,A=n,category=c,slots=pending(s,x),workers=showing(s,x),stats=hit(s.samples,x,y),sw=hit(s.sw,x,y),sp=hit(s.swpub,x,y),pub=hit(s.pub,x,y))
def outcomes(scene,k):
 t=k*D;b=t+H5;pt=scene.points[k];q=pt['Q'];ops=list(scene.ops.values())
 prev=[o for o in ops if o['take']<t<=o['release']];assert len(prev)==8
 spans=union((max(t,u),min(v,b)) for u,v,n,*rest in scene.segs if n<=q//2)
 T=next((u-t for u,v in spans if v-u>=20*M),None)
 L=sum(clip(t,b,u,v)*n for u,v,n,*rest in scene.segs)
 R=sum(min(H5,o['release']-t) for o in prev)
 gate=first([x['begin'] for x in scene.pubs],t)
 return dict(R8=R,R=R/8,T=T,restricted=T if T!=None else H5-20*M,censored=T==None,Larea=L,L=L/H5,gate=gate,release_before=sum(o['release']<gate for o in prev) if gate else 'NA',half_before=t+T<gate if T!=None and gate else 'NA',later=pt['later'],remaining=join(o['op']+':'+str(o['release']-t) for o in prev),workers=showing(scene,t-1),trend=q-scene.state(t-D)[0],Q0=q,Q1=scene.state(b)[0],F=pt['F'],C=pt['C'],S=pt['S'],G=pt['G'],delta=pt['delta'],segments=pt['segments'],stats=hit(scene.samples,t,b),direct=hit(scene.direct,t,b))
def paired(ss,t):
 for m in t['matches']:
  a,b=[outcomes(ss[names.index(m[f])],m['k']) for f in ['exposed','control']]
  t['pairs'].append(dict(**m,**{'exp_'+k:v for k,v in a.items()},**{'ctrl_'+k:v for k,v in b.items()},dR=(a['R8']-b['R8'])/8,dT=a['restricted']-b['restricted'],actual=a['T']-b['T'] if None not in (a['T'],b['T']) else 'NA',dL=(a['Larea']-b['Larea'])/H5))
def run_summary(s):
 ops=list(s.ops.values());ctr=read(s.p/'counters.json')
 raw=read(P/'runs'/s.tag/'end.json')['cases']['80']
 s.add('runs',tag=s.tag,path=str(s.p),instance=raw['instance'],exit=read(P/'runs'/s.tag/'exit.txt'),origin=s.origin,events=len(s.rs),lost=0,threads=len(s.lanes),start=s.rs[0].t,end=s.rs[-1].t,workers=len(s.workers),ops=len(ops),queries=sum(x['kind']=='q' for x in ops),writes=len(s.writes),fail=sum(x['kind']=='fail' for x in ops),last_schedule=max(o['scheduled'] for o in ops),last_dispatch=max(o['dispatch'] for o in ops),last_done=max(o['done'] for o in ops),last_release=max(o['release'] for o in ops),last_return=max(o['free'] for o in ops),drained=s.end,drain=int(ctr['drain_ns']),difference=s.end-W8-int(ctr['drain_ns']),stop=join(x.t for x in s.events['stop']),closed=join(x.t for x in s.events['closed']),cp=len(s.events['cp']),merge=len(s.events['merged']),attempts=len(s.tasks),pub=length(s.pub),pub_gate=sum(x['gate_ns'] for x in s.pubs),pub_X=sum(x['X_ns'] for x in s.pubs),direct=length(s.direct),direct_thread=sum(o['self_pub'] for o in ops),affected=sum(o['self_pub']>0 for o in ops),retry=length(s.retry))
 assert ctr['run_incomplete']==False and int(ctr['measurement_end_sequence'])==len(s.writes)
def crosscheck(ss):
 base=P/'tables/final/large'
 for kind in ['operations','locks','tasks','polls']:
  with (base/(kind+'.csv')).open() as f:r=[x for x in csv.DictReader(f) if x['tag'] in tags and x['ratio']=='80']
  for s in ss:
   z=[x for x in r if x['tag']==s.tag]
   if kind=='operations':
    assert len(z)==520
    for x in z:
     o=s.ops[x['op']]
     for j,k in zip('scheduled dispatch enqueue take api completed worker_end'.split(),'scheduled dispatch enqueue take api done release'.split()):assert int(x[j])==o[k]
   elif kind=='locks':assert sorted((int(x['tid']),int(x['ask'])) for x in z)==sorted((x['tid'],x['ask']) for x in s.lk)
   elif kind=='tasks':assert sorted(int(x['start']) for x in z)==[x['start'] for x in s.tasks]
   else:assert sorted(int(x['start']) for x in z)==sorted(x.t for x in s.events['poll'])
def analyze(n):
 ss,t=parse(n);m=n/'meta';d=n/'tables'
 if not (m/'selection.json').exists():match_stage(n,t)
 sel=check(m/'selection.json');assert sel['plan']==sha(m/'plan.json')
 for key,h in sel['files'].items():
  f=d/(key+'.csv');assert sha(f)==h
  with f.open(encoding='utf8') as fp:assert list(csv.DictReader(fp))==[{k:str(v) for k,v in x.items()} for x in t[key]]
 for s in ss:
  conflicts(s);phases(s);measure(s);pubs(s);logger(s);cases(s);run_summary(s)
 paired(ss,t);crosscheck(ss)
 for k,v in t.items():
  if k not in sel['files']:savecsv(d/(k+'.csv'),v)
 if not t['pairs']:savecsv(d/'pairs.csv',[],'arm k exposed control keep physical dR dT dL'.split())
 seal(m/'results.json',dict(time=now(),selection=sha(m/'selection.json'),tables={f.name:sha(f) for f in d.glob('*.csv')}))
 print('ANALYSIS OK',len(t['events']),len(t['requests']),len(t['matches']),len(t['pressure']))
if __name__=='__main__':analyze(Path(sys.argv[1]).resolve())
