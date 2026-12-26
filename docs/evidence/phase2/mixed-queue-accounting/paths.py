from analyze import *
def report(n):
 d=n/'tables';rows=[];chains=[];out=[];w100=[]
 def table(k):
  with (d/(k+'.csv')).open(encoding='utf8') as f:
   return [{k:int(v) if v.isdigit() else v for k,v in z.items()} for z in csv.DictReader(f)]
 tables={k:table(k) for k in 'queue_breakdown requests intersections locks phases segments worker_breakdown case_workers owners'.split()}
 for name in names:
  group=lambda k:[x for x in tables[k] if x['run']==name]
  ops={o['op']:o for o in group('requests')}
  locks={l['op']:l for l in group('locks') if l['op']}
  span=union((x['start'],min(x['end'],W8)) for x in group('segments') if x['category']=='I')
  ix=group('intersections');writer=defaultdict(list);total=defaultdict(list);reader=defaultdict(list)
  for x in ix:
   if x['owner']=='reader' and x['resource']=='view' and x['waiter']=='writer':reader[x['op']].append(x)
  for x in ix:
   if x['owner']!='writer' or x['resource']!='gate' or not x['op']:continue
   w=x['owner_op'];op=x['op'];o=ops[op];a=x['start'];b=x['end']
   total[op].append((a,b))
   for y in reader[w]:
    u=max(y['start'],a);v=min(y['end'],b)
    if v<=u:continue
    writer[op].append((u,v))
    amt=hit(span,u,v)
    follower=min((z for z in ops.values() if z['take']>=o['release']),key=lambda z:z['take'],default={})
    chains.append(dict(run=name,waiter=op,tid=o['tid'],writer=w,reader=y['owner_op'],gate_line=x['owner_line'],reader_line=y['owner_line'],wait_line=x['ask_line'],start=u,end=v,busy_overlap=amt,release=o['release'],next=follower.get('op'),next_tid=follower.get('tid'),enqueued=follower.get('enqueue'),taken=follower.get('take')))
  for tid,events in itertools.groupby(sorted((x for x in group('case_workers') if x['case']=='w100'),key=lambda x:x['tid']),key=lambda x:x['tid']):
   events=list(events);counts=Counter()
   for x in events:counts[x['phase']]+=x['I']
   w100.append(dict(run=name,tid=tid,ops=join(dict.fromkeys(x['op'] for x in events)),total=sum(counts.values()),**counts))
  assert all(r['total']==ops['w-100']['I'] for r in w100 if r['run']==name)
  thr=lambda v:sum(length(inter(union(segments),span)) for segments in v.values())
  active_count=sum(bool(inter(union(z),span)) for z in writer.values())
  owners=one(x for x in group('owners') if x['window']=='run')
  work=one(x for x in group('worker_breakdown') if x['window']=='run' and x['kind']=='all')
  result=dict(run=name,full=work['total'],waits=work['gate']+work['view'],writer_gate=thr(total),writer_gate_reader=thr(writer),requests=active_count,writer=owners['writer'],reader=owners['reader'],publish=owners['publish'],incremental=work['incremental'],unmatched=owners['unknown'])
  for w in ['run','drain','all']:
   z={x['category']:x for x in group('queue_breakdown') if x['window']==w}
   for val in ['area','wall']:
    for classes in [('I','II','III'),('solo','double','II','III')]:
     result[w+'_'+val+str(len(classes))]=join(sorted(classes,key=lambda k:-z[k][val])) if z['I']['total_wall'] else 'NA'
  rows.append(result)
 def lead(x):
  return (all(x['run_'+v+'3'].startswith('I;') and x['run_'+v+'4'].startswith('solo;') for v in ('area','wall')) and x['writer']>x['publish'] and x['writer']>x['reader'] and x['writer_gate_reader']>0 and x['incremental']>0)
 decision='foreground' if all(lead(x) for x in rows[1:3]) else 'insufficient'
 for f,z in [('path_summary',rows),('reader_chains',chains),('w100_threads',w100)]:savecsv(d/(f+'.csv'),z)
 seal(n/'meta/paths.json',dict(decision=decision,pair='insufficient' if len(table('pairs'))<4 else 'review',tables={k:sha(d/k) for k in ['path_summary.csv','reader_chains.csv','w100_threads.csv']}))
 print(decision,rows[1:3])
if __name__=='__main__':report(Path(sys.argv[1]).resolve())
