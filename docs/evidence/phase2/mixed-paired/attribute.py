from decompose import *
from collections import defaultdict,Counter

def union(intervals):
 out=[]
 for a,b in sorted(intervals):
  if b<=a:continue
  if out and out[-1][1]>=a:out[-1]=(out[-1][0],max(b,out[-1][1]))
  else:out.append((a,b))
 return out

def length(intervals):return sum(b-a for a,b in union(intervals))
def intersect(u,v):
 return union((max(a,c),min(b,d)) for a,b in u for c,d in v if a<d and c<b)
def cover(u,v):return length(intersect(u,v))

def read_probe(p):
 head,*rows0=csv.reader((p/'probe.csv').read_text().splitlines());zero,n,lost,size=map(int,head);obs=read(p/'observation.json')
 assert not lost and n==len(rows0) and zero>0 and obs['bytes']==size+163840 and not obs['dropped']
 lanes=defaultdict(list);events=defaultdict(list);ops=defaultdict(dict)
 for row in rows0:
  t,tid,i=map(int,row[:3]);name=row[3];v=tuple(map(int,row[4:]));lanes[tid].append((t,i,name,v));events[name].append((t,tid,i,*v))
  if name in ('dispatch','enqueue','reject','take','begin_api','end_api','release_worker','commit','slot','reserve'):
   assert 0<=i<520 and name not in ops[i],(p,i,name);ops[i][name]=(t,tid,*v)
 assert len(ops)==520 and len(lanes)==obs['streams'];assert all(l==sorted(l,key=lambda x:x[0]) for l in lanes.values())
 assert events['worker'][0][3:]==(50,1,0,0,0) and events['drained'][-1][0]<=events['counters'][0][0]<=events['stop'][0][0]<=events['closed'][0][0]
 return lanes,events,ops,n

def chain(lanes):
 intervals=defaultdict(list);locks=[];polls=[];tasks=[];phases=defaultdict(list);metrics=defaultdict(list)
 for tid,entries in lanes.items():
  role='control';task=ask=poll=active=phase=None;stamps={}
  for t,i,k,v in entries:
   if k=='worker':role='maintenance'
   if k=='take':role='foreground';active=i
   if k=='stats':role='stats';stamps['stats']=t
   if k=='stats_end':intervals['stats'].append((stamps.pop('stats'),t));role='control'
   if k=='tick':role='maintenance'
   if k=='poll':role='poll';poll=dict(start=t,point=v[0],attempts=[])
   if k=='poll_result':
    poll.update(end=t,ok=v[0]);polls.append(poll);poll=None;role='maintenance'
   if k in ('checkpoint_start','compaction_start'):
    role='capture' if k.startswith('check') else 'merge_source';task=dict(kind=k.split('_')[0],start=t)
   if task is not None:
    if k=='publishing':role='cp_publish' if task['kind']=='checkpoint' else 'merge_publish'
    if k in ('serial','capture','cp_materialize','pub_ask','pub_lock','pub_end','publishing','read','graph','write_graph','staged','manifest','replace','current','adopt','merged','cp','recycled','task_end'):
     task[k]=t
    if k in ('cp','merged'):task.update(S=v[0],C=v[1],generation=v[2],remaining=v[3],segments=v[4])
    if k=='task_end':tasks.append(task);task=None;role='maintenance'
   if k in ('S_ask','X_ask'):
    assert ask is None
    typ='retry' if role=='poll' and not v[0] else role
    if role=='foreground':typ='reader' if k=='S_ask' else 'writer'
    ask=dict(kind=typ,tid=tid,id=i,ask=t,mode=k[0]);locks.append(ask)
    if poll is not None:poll['attempts'].append(ask)
   if k in ('gate','view_ask','gate_leave','gate_free','gate_fail','view','view_fail','view_leave','view_free'):
    assert ask is not None,(k,t);ask[k]=t
    if k=='gate_fail' or k=='view_free' or (k=='gate_leave' and 'view_fail' in ask):ask=None
   if k=='phase':
    if phase is not None and active is not None:phases[active].append((phase[0],phase[1],t))
    phase=(v[0],t)
   if k=='metric' and active is not None:metrics[active].append(v)
   if k=='release_worker':active=phase=None
   if k in ['flush','recycle']:stamps[k]=t
   if k in ['flushed','recycled']:
    label='flush' if k=='flushed' else 'recycle';intervals[label].append((stamps.pop(label),t))
  assert ask is None and task is None and poll is None and not stamps
 for x in locks:
  tag=x['kind']
  if 'gate' in x:
   end=x.get('gate_leave',x.get('gate_free'));assert end is not None
   intervals[tag+'_gate'].append((x['gate'],end))
   if 'view' in x:intervals[tag+'_view'].append((x['view'],x['view_leave']))
 for x in polls:
  a=x['attempts'];assert len(a) in (1,2) and a[0]['kind']=='poll' and bool(x['ok'])==('view' in a[-1]);x['miss']=int('view' not in a[0]);x['wait']=0
  if len(a)>1:
   assert x['miss'] and a[1]['kind']=='retry';x['wait']=x['end']-a[1]['ask'];intervals['retry_total'].append((a[1]['ask'],x['end']))
 return intervals,locks,polls,tasks,phases,metrics

def group_windows(dt,spans):return union([v for k in spans for v in dt[k]])

def parse(row,rawout=None):
 p=P(row['path']);lanes,ev,ops,n=read_probe(p);it,locks,polls,tasks,phases,metrics=chain(lanes)
 assert all(len(x['attempts'])==1+(row['arm']=='B' and x['miss']) for x in polls)
 trace=rows(p,'trace');records=byid(rows(p,'queries')+rows(p,'writes'));ids={o['operation_id']:i for i,o in enumerate(trace)}
 pub=['cp_publish','merge_publish'];bylock={z['id']:z for z in locks if z['kind'] in ('reader','writer')};workers=[];detail={};full=[];changes=[]
 for i,z in ops.items():
  op=trace[i]['operation_id'];o=records[op];s=ns(o,'scheduled');c=ns(o,'completed');t=z['dispatch'];dis=t[3];assert s==t[2] and s<=dis
  if o['status']=='rejected':assert 'reject' in z and 'take' not in z and t[4]==128;continue
  a=ns(o,'api_start');q=z['enqueue'];take=z['take'];stop=z['release_worker'][0]
  assert z['begin_api'][2]==a and z['end_api'][2]==c and s<=dis<=q[0]<=take[0]<=a<=c<=stop
  assert q[2]==t[4]+1 and 0<take[4]<=8 and take[1]==z['begin_api'][1]==z['end_api'][1]
  if 'reserve' in z:
   assert z['reserve'][2]==z['reserve'][3]==z['slot'][4]<=16==z['reserve'][4]
   assert bool(z['slot'][-1])==(o['status']=='error')==(z['reserve'][2]==16)
   if o['status']=='ok':assert int(o['sequence'])==z['commit'][2]
  workers.append((take[0],stop,op,take[1]));changes.extend([(take[0],1),(stop,-1)])
  lock=bylock[i];assert a<=lock['ask']<=lock['gate']<=lock['view_ask']<=lock['view']<=lock['view_leave']<=c
  gate=[(lock['ask'],lock['gate'])];view=[(lock['view_ask'],lock['view'])];wait=gate+view
  matched={}
  for name,tags in [('retry',['retry']),('publish',pub),('capture',['capture']),('stats',['stats']),('reader',['reader']),('writer',['writer']),('other',['poll','merge_source','maintenance','control'])]:
   gate_owner=group_windows(it,[k+'_gate' for k in tags]);view_owner=group_windows(it,[k+'_view' for k in tags if k not in ['reader','retry','stats','poll','merge_source'] or lock['mode']=='X'])
   matched[name]=union(intersect(gate,gate_owner)+intersect(view,view_owner))
  # A publisher waiting for existing readers can hold admission before the exclusive view is obtained.
  publisher_view=group_windows(it,[k+'_view' for k in pub]);during=intersect(wait,publisher_view)
  service={};segments=[]
  for f,k in enumerate(['admission','lock','base','incr','refine','delta','versions','append','sync','publish_self','background']):
   if f in [0,1]:continue
   intervals=intersect([(a,c)],[(u,v) for typ,u,v in phases[i] if typ==f]);service[k]=length(intervals);segments+=intervals
  observed=union(segments+wait);assert length(observed)==sum(service.values())+length(wait)
  covered=union([v for span in matched.values() for v in span]);assert length(covered)<=length(wait)
  item=dict(tag=row['tag'],ratio=row['ratio'],op=op,kind=op[0],status=o['status'],tid=take[1],scheduled=s,api=a,completed=c,dispatch=dis,enqueue=q[0],take=take[0],worker_end=stop,queue_depth=q[2],free_slots=q[3],active=q[4],gate_ask=lock['ask'],gate_got=lock['gate'],view_ask=lock['view_ask'],view_got=lock['view'],unlock=lock['view_leave'],issued=sum(x[2] for x in metrics[i]),issued_B=sum(x[3] for x in metrics[i]),source=str(p/'probe.csv'))
  times=dict(e=c-s,pre=a-s,svc=c-a,dispatch_lag=dis-s,to_enqueue=q[0]-dis,queued=take[0]-q[0],prepare=a-take[0],gate_wait=length(gate),view_wait=length(view),wait=length(wait),owner_union=length(covered),wait_unmatched=length(wait)-length(covered),retry_direct=cover(gate,it['retry_gate']),publisher_X_overlap=length(during),other_service=c-a-length(observed),**service,**{'owner_'+name:length(interval) for name,interval in matched.items()})
  assert times['pre']==sum(times[k] for k in ['dispatch_lag','to_enqueue','queued','prepare']) and times['e']==times['pre']+times['svc']
  item.update({k+'_ms':v/1e6 for k,v in times.items()});detail[op]=item
  for name in ('retry','publish','capture','reader','writer'):it[name+'_blocked']+=matched[name]
  it['direct_blocked']+=intersect(gate,it['retry_gate'])
 active=0;prev=0
 for t,change in sorted(changes):
  if active==8:full.append((prev,t))
  active+=change;prev=t
 assert not active
 full=union(full);reasons={k:intersect(full,union(it[k+'_blocked'])) for k in ['direct','publish','capture','writer','reader']}
 for o in detail.values():
  q=[(o['enqueue'],o['take'])];f=cover(q,full);o['saturated_ms']=f/1e6;o['queue_unknown_ms']=(length(q)-f)/1e6
  o['earlier_union_ms']=cover(q,union([z for v in reasons.values() for z in v]))/1e6
  for k,v in reasons.items():o['earlier_'+k+'_ms']=cover(q,v)/1e6
  o['busy_at_enqueue']=':'.join(k for a,b,k,tid in workers if a<q[0][0]<b)
  o['held_during_queue']=':'.join(k for a,b,k,tid in workers if a<q[0][1] and q[0][0]<b and k!=o['op']) if length(q)>1000000 else ''
 stats=dict(tag=row['tag'],mode=row['mode'],arm=row['arm'],ratio=row['ratio'],events=n,threads=len(lanes),lost=0,ticks=len(ev['tick']),retry_n=len(it['retry_total']),retry_ok=sum(x['miss']*x['ok'] for x in polls),retry_timeout=sum(not x['ok'] and len(x['attempts'])>1 for x in polls),poll_skips=len(ev['skip']),saturated_ms=length(full)/1e6,cp=len(ev['cp']),merge=len(ev['merged']),cancelled=sum('generation' not in task for task in tasks),cpu_s=(ev['cpu'][-1][4]-ev['cpu'][0][4])/1e7,background_sample=ev['cpu'][-1][6],raw=str(p/'probe.csv'))
 for point in [1,2]:
  xs=[x for x in polls if x['point']==point];stats.update({f'p{point}_'+k:v for k,v in dict(n=len(xs),miss=sum(x['miss'] for x in xs),skips=sum(not x['ok'] for x in xs),gate_misses=sum('gate_fail' in x['attempts'][0] for x in xs),wait_ms=sum(x['wait'] for x in xs)/1e6).items()})
 for k in ['retry_total','retry_gate','retry_view','direct_blocked','publish_blocked','capture_view','cp_publish_gate','cp_publish_view','merge_publish_gate','merge_publish_view','stats_view','flush','recycle','writer_view','reader_view']:
  v=it[k];stats.update({k+'_ms':length(v)/1e6,k+'_n':len(v),k+'_max':max((z-y for y,z in v),default=0)/1e6})
 for k in ['cp','merged']:
  ts=[0]+sorted(x[0] for x in ev[k] if 0<=x[0]<W)+[W];stats[k+'_gap_ms']=max(b-a for a,b in zip(ts,ts[1:]))/1e6
 for task in tasks:
  task['tag']=row['tag'];task['ratio']=row['ratio'];task['source']=str(p/'probe.csv')
  tag='cp_publish' if task['kind']=='checkpoint' else 'merge_publish';task['exclusive_ms']=cover([(task['start'],task['task_end'])],it[tag+'_view'])/1e6
  task['gate_ms']=cover([(task['start'],task['task_end'])],it[tag+'_gate'])/1e6
  if 'generation' in task:assert task['publishing']<=task['manifest']<=task['replace']<=task['current']<=task['adopt']<=task.get('cp',task.get('merged'))<=task['task_end']
 for x in polls:
  x.update(tag=row['tag'],ratio=row['ratio']);a=x.pop('attempts');x['first_gate']=a[0].get('gate');x['first_view']=a[0].get('view')
  if len(a)>1:x.update({'retry_'+k:v for k,v in a[1].items()})
 return stats,detail,tasks,polls,locks

def attributed(tables):
 envelopes=[];details={};tasks=[];polls=[];locks=[]
 for row in tables['runs']:
  if row['group']!='diag' or row['status']=='not_run':continue
  st,ops,ts,ps,lk=parse(row);envelopes.append(st);details[row['tag'],row['ratio']]=ops;tasks+=ts;polls+=ps
  locks.extend(dict(tag=row['tag'],ratio=row['ratio'],**x) for x in lk)
 for x in tables['timeline']:
  if x['group']=='diag':
   op=details[next(r['tag'] for r in tables['runs'] if r['path']==x['path']),x['ratio']]
   x.update(op[x['op']])
 for x in tables['tails']:
  if x['group']!='diag':continue
  for key in ['path','other']:
   items=[v for v in tables['timeline'] if v['path']==x[key] and v['tail_arm']==x['arm'] and v['kind']==x['kind']]
   if not items:continue
   for k in items[0]:
    if k.endswith('_ms'):x[('self_' if key=='path' else 'peer_')+k]=mean(y[k] for y in items)
 tables['diagnostics']=envelopes
 return dict(operations=[x for z in details.values() for x in sorted(z.values(),key=lambda t:t['scheduled'])],tasks=tasks,polls=polls,locks=locks)
