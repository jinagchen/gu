"""Additional checks computed from independently reconstructed intervals."""
from collections import Counter,defaultdict
from itertools import pairwise
def run(tab,name,spans,waits,cc,events,times,ops,common,merge,unique,M):
 windows=[(a,min(b,8000*M)) for a,b in cc['I'] if a<8000*M]
 view_readers=merge((v['start'],v['end']) for v in spans if v['role']=='front' and v['res']=='view' and v['mode']=='S')
 writer_gates={v['op']:(v['start'],v['end']) for v in spans if v['role']=='front' and v['res']=='gate' and v['mode']=='X'}
 inner={v['op']:(v['start'],v['end']) for v in waits if v['role']=='front' and v['res']=='view' and v['mode']=='X'}
 value=0;direct=0;pub=0;affected=set();owner=Counter()
 gate_wait=[w for w in waits if w['role']=='front']
 for w in gate_wait:
  u=w['start'];v=w['end']
  if w['res']=='gate':
   for op,(a,b) in writer_gates.items():
    x=max(a,u);y=min(b,v)
    if x>=y:continue
    direct+=common(windows,x,y)
    l,r=inner[op]
    for p,q in windows:
     z=common(view_readers,max(x,p,l),min(y,q,r))
     if z:affected.add(w['op'])
     value+=z
  relevant=defaultdict(list)
  for h in spans:
   if h['res']!=w['res'] or w['res']=='view' and w['mode']==h['mode']=='S':continue
   if h['start']>=v or h['end']<=u:continue
   role=h['role'] if h['role']!='front' else 'writer' if h['mode']=='X' else 'reader'
   relevant[role].append((max(u,h['start']),min(v,h['end'])))
  for k,ls in relevant.items():owner[k]+=sum(common(windows,a,b) for a,b in merge(ls))
 path=unique(tab('path_summary'))
 assert (value,direct,len(affected))==tuple(int(path[k]) for k in ['writer_gate_reader','writer_gate','requests'])
 per=defaultdict(list)
 for t,tid,i,k,*v in events:
  if k=='phase' and i<520 and times[i][3]<=t<=times[i][6]:per[i].append((t,v[0]))
 total=Counter()
 for i,data in enumerate(times):
  start,stop=data[4:6];total['prepare']+=common(windows,data[3],start);total['post']+=common(windows,stop,data[6])
  for (x,k),(y,_) in pairwise(per[i]):
   if k>=2:total['admission lock base incremental refine delta versions append sync publish_self background'.split()[k]]+=common(windows,max(start,x),min(stop,y))
 for w in gate_wait:total[w['res']]+=common(windows,w['start'],w['end'])
 out=unique(x for x in tab('worker_breakdown') if x['window']=='run' and x['kind']=='all')
 for k,v in total.items():assert int(out[k] or 0)==v,(name,k,out[k],v)
 if name.endswith('B'):
  load={x['category']:x for x in tab('queue_breakdown') if x['window']=='run'}
  assert all(max(('II','III','solo','double'),key=lambda k:int(load[k][stat]))=='solo' and max(('I','II','III'),key=lambda k:int(load[k][stat]))=='I' for stat in ('area','wall'))
  assert max(owner,key=owner.get)=='writer' and value>0 and total['incremental']>total['refine'] and total['incremental']>total['base']
  print(name,'foreground',direct,value,len(affected),dict(owner))
