from check_queue import *
from register import schedule
from statistics import median,mean,quantiles
import math,csv,io,collections,itertools

def values(x):
 s,a,c=[ns(x,k) for k in ('scheduled','api_start','completed')];return c-s,a-s,c-a

def percent(z):
 return {f'{key}{label}':sorted(a)[(p*len(z)-1)//100]/1e6 for key,a in zip(['e','pre','svc'],zip(*map(values,z))) for label,p in [('50',50),('95',95),('99',99),('max',100)]}

def truth(p,q,ack):
 import numpy as np
 ds=read(p/'run-config.json')['dataset']
 def load(k):
  f=p/ds[k];assert sha(f)==ds['sha256'][k]
  if k.endswith('ids'):return list(map(int,np.fromfile(f,dtype='<u8')))
  return np.fromfile(f,dtype='<f4').reshape(-1,16).astype('float64')
 state={i:(0,v) for i,v in zip(load('ids'),load('vectors'),strict=True)};queries=dict(zip(load('query_ids'),load('queries'),strict=True));updates=load('updates');assert len(state)==256 and len(queries)==520
 ordered=sorted(ack,key=lambda x:int(x['sequence']));gt=byid(rows(p,'ground-truth'));hit=at=0;cached=-1
 for x in sorted(q,key=lambda x:int(x['snapshot_sequence'])):
  snap=int(x['snapshot_sequence']);a=ns(x,'api_start');c=ns(x,'completed')
  assert all((int(w['sequence'])<=snap or ns(w,'completed')>=a) and (int(w['sequence'])>snap or ns(w,'api_start')<=c) for w in ack),x
  while at<snap:
   w=ordered[at];at+=1;i=int(w['id']);assert int(w['sequence'])==at and (w['operation']!='insert' or i not in state);state[i]=(at,updates[int(w['payload']['row'])])
  if at!=cached:
   ids=np.array(sorted(state));vec=np.stack([state[i][1] for i in ids]);cached=at
  dist=((vec-queries[int(x['query_id'])])**2).sum(axis=1);best=ids[np.lexsort((ids,dist))[:10]].tolist();g=gt[x['operation_id']]
  assert g['query_id']==x['query_id'] and int(g['snapshot_sequence'])==snap and int(g['live_vectors'])==len(state) and list(map(int,g['top_k_ids']))==best,(p,x,g)
  found=set()
  for nb in x['neighbors']:
   i=int(nb['id']);assert i not in found and state[i][0]==int(nb['version']) and math.isclose(nb['squared_distance'],dist[np.searchsorted(ids,i)],rel_tol=1e-8,abs_tol=1e-12),(p,x)
   found.add(i)
  assert len(found)==10;hit+=len(found.intersection(best))
 score=read(p/'evaluation.json')['recall_at_k'];recall=hit/(10*int(read(p/'run-config.json')['trace']['queries']));assert abs(recall-score['mean'])<1e-9 and abs(hit/(10*len(q))-score['mean_ok_only'])<1e-9 and recall>=.85;return recall

def labels(x,i):return dict(**{k:x[k] for k in ('group','block','cell','mode','pair','order')},ratio=i)
def scene(p,x,i,v):
 q,w,s,ack=[rows(p,k) for k in ['queries','writes','samples','receipts']];c=read(p/'counters.json');su=read(p/'summary.json');mt=su['maintenance'];last=s[-1]['engine'];idx=read(p/'index'/read(p/'index/CURRENT')['manifest']);j=read(p/'job.json');bad=sorted([z for z in w if z['status']!='ok'],key=lambda z:ns(z,'completed'))
 t=[0]+sorted(ns(z,'completed') for z in ack if inside(z))+[W];sample=[0]+[ns(z,'sampled') for z in s];merge=int(su['compactions_completed']);gen=int(mt['view_generation']);blind=max(0,W+int(c['drain_ns'])-sample[-1])
 okq=[x for x in q if x['status']=='ok'];client=[x for x in q+w if x['status']=='rejected']
 row=dict(**v,recall=truth(p,okq,ack),recall_ok=read(p/'evaluation.json')['recall_at_k']['mean_ok_only'],q_plan=len(q),w_plan=len(w),other_errors=0,unresolved=0,timeouts=0,client_rejections=len(client),client_ids=':'.join(z['operation_id'] for z in client),first_bad=bad[0]['operation_id'] if bad else '',last_bad=bad[-1]['operation_id'] if bad else '',first_bad_ns=bad[0]['completed_ns'] if bad else '',last_bad_ns=bad[-1]['completed_ns'] if bad else '',gap=max(b-a for a,b in zip(t,t[1:]))/1e6,drain=int(c['drain_ns'])/1e6,job_peak=j['kernel_peak_job_commit_bytes'],build_peak=read(p/'build-job.json')['kernel_peak_job_commit_bytes'],job_ms=j['elapsed_ms'],merge_end=merge,cp_inferred=gen-1-merge,gen_end=gen,C_end=mt['checkpoint_sequence'],S_end=mt['published_sequence'],gen_closed=idx['generation'],C_closed=idx['checkpoint_sequence'],sample_ns=sample[-1],sample_gap=max(b-a for a,b in zip(sample,sample[1:]))/1e6,last_to_drain=blind/1e6,stats_max=max(int(z['engine']['stats_collection_ns']) for z in s)/1e6,io_B=c['engine_counters']['io_read_bytes_completed'],maintenance_errors=mt['maintenance_failures'],**{k+'_sample':last[k] for k in ('compactions_completed','checkpoints_completed','view_generation','checkpoint_sequence','background_reads_submitted','checkpoint_bytes_written','merge_bytes_written')})
 row.setdefault('q_client',0);row.setdefault('w_client',0)
 row.update(all_received=len(okq)==len(q) and len(ack)==len(w),w_all=len(ack)==len(w),case_checks=v['cp']>0 and v['merge']>0)
 row.update(client_first_ns=min((ns(o,'completed') for o in client),default=''),client_last_ns=max((ns(o,'completed') for o in client),default=''))
 for kind,z,ok in [('q',q,okq),('w',w,ack)]:
  row.update({kind+'_'+k:y for k,y in dict(n=len(ok),in8=sum(map(inside,ok)),done8=sum(map(inside,z)),pre8=sum(ns(o,'api_start')>=W for o in z if o['api_start_ns'] is not None),cross8=sum(ns(o,'api_start')<W<=ns(o,'completed') for o in z if o['api_start_ns'] is not None),**percent(ok)).items()})
 return row,{'q':byid(okq),'w':byid(ack)}

def check_schedule(plan):
 pairs='DAB RBA DAB RBA DBA RAB RAB DBA RBA DAB DBA RAB DAB RBA RBA DAB RAB DBA DAB RAB DBA RBA RBA DBA RAB DAB'.split()
 if plan['stage']=='diag':pairs='DAB RBA DBA RAB'.split()
 if plan['one']:pairs=['DAB']
 seq=plan['sequence'];assert len(seq)==2*len(pairs)
 for i,cell in enumerate(pairs):
  for pos,arm in enumerate(cell[1:]):
   x=seq[2*i+pos];assert x['mode'][0]==cell[0] and x['arm']==arm and x['order']==cell[1:] and x['group']==('single' if plan['one'] else 'diag' if plan['stage']=='diag' else 'warm' if i<2 else 'formal')
 assert seq==list(schedule(P(plan['batch']),plan['stage'],plan['one']))

def table(b,stage):
 meta=b/'meta';diag=stage=='diag';pp=meta/('diagnostic.json' if diag else 'plan.json');d=frozen(pp);assert d['batch']==str(b) and stage==d['stage'];check_schedule(d)
 assert d['inputs']==read(old['A']/'meta/plan.json')['inputs']==read(old['B']/'meta/plan.json')['inputs']
 for name,digest in d['scripts'].items():assert sha(b/'scripts'/name)==digest
 for name,digest in d['tools'].items():assert sha(P(name))==digest
 if (meta/'queue-review.json').exists():
  fix=frozen(meta/'queue-review.json');assert fix['plan']==sha(meta/'plan.json') and all(sha(b/'scripts'/k)==v for k,v in fix['files'].items())
 if diag:assert d['parent']==sha(meta/'plan.json') and d['seal']==sha(meta/'formal-seal.json') and d['decomposition']==sha(meta/'decomposition.json')
 for a in 'AB':
  arm=b/stage/a;info=d['arms'][a];assert tree(arm/'source')==frozen(arm/'meta/source.json') and info['evidence']==tree(arm/'meta') and info['source']==sha(arm/'meta/source.json')
  if not diag:assert frozen(arm/'meta/source.json')==read(old[a]/'meta/Debug-orig-source.json')
  for m,v in info['modes'].items():
   test,=read(arm/f'meta/{m}-discover.log')['tests'];assert v['test']==test and test['name']=='benchmark_mixed' and {z['name']:z['value'] for z in test['properties']}['TIMEOUT']==120
   assert test['command']==[s.replace(old[a].as_posix(),arm.as_posix()) for s in read(old[a]/'meta/plan.json')['tests'][m]['command']]
   assert {t:sha(arm/'build'/m/(t+'.exe')) for t in targets}==v['programs']
 seal=frozen(meta/(stage+'-seal.json'));assert list(seal)==[x['tag'] for x in d['sequence']]
 runs=[];data={};used=set();dirs=collections.defaultdict(set);prev=None
 for x in d['sequence']:
  tag=x['tag'];r=b/'runs'/tag;out=P(x['out']);arm=x['arm'];m=x['mode'];v=d['arms'][arm]['modes'][m]
  assert seal[tag]==sha(r/'end.json')==frozen(meta/(x['pair']+'.json'))[tag]
  start=read(r/'start.json');bind=read(r/'binding.json');end=read(r/'end.json');assert {k:sha(r/k) for k in end['evidence']}==end['evidence']
  assert start['item']==x and start['plan']==sha(pp) and start['programs']==v['programs'] and start['env']==dict(TEMP=x['temp'],TMP=x['temp'],PYTHONUTF8='1',PYTHONDONTWRITEBYTECODE='1',OPENBLAS_NUM_THREADS='1')
  assert start['host']['free']>=41<<30 and start['start_ns']<bind['ended_ns']==end['ended_ns']<end['verified_ns'] and d['at']<start['at']
  if prev:assert start['start_ns']-prev>=3_000_000_000
  prev=end['verified_ns'];folder,=map(P,bind['added']);assert folder.parent==out and sorted(dirs[out])==start['existing'] and str(folder) not in dirs[out];dirs[out].add(str(folder))
  assert end['raw']==tree(folder),folder
  rc=read(r/'exit.txt');assert rc==bind['code'];logs(r,v['test'],m,folder,rc,diag)
  for i in ['95','80']:
   p=folder/('mix-'+i);base=dict(**labels(x,i),arm=arm,tag=tag,exit=rc,path=str(p),program=v['programs']['vector_bench'],start=start['at'],cpu=start['host']['cpu_pct'],ac=start['host']['ac'],free=start['host']['free'],gap_s=start['previous_end_gap_s'],after_check_s=start['after_verify_s'])
   if not p.exists():
    assert rc and i=='80' and not end['cases']['95']['merge'];runs.append(dict(**base,status='not_run',valid=False));continue
   c=check(p,d['inputs'][i],m,diag);assert c==end['cases'][i] and c['instance'] not in used;used.add(c['instance'])
   stats,ops=scene(p,x,i,c);ok=not c.get('q_client') and not c.get('w_client') and not c['slots'] and c['cp']>0 and c['merge']>0 and not rc
   runs.append(dict(**base,status='ok' if ok else 'retained',valid=ok,**stats));data[tag,i]=ops
 for out,folders in dirs.items():assert set(map(str,out.glob('mixed-*')))==folders
 return runs,data

def compare(runs,data):
 pairs=[];tails=[];events=[]
 for (pair,i),group in itertools.groupby(sorted(runs,key=lambda x:(x['pair'],x['ratio'])),key=lambda x:(x['pair'],x['ratio'])):
  a,b=sorted(group,key=lambda x:x['arm']);assert a['arm']=='A' and b['arm']=='B'
  base=labels(a,i);z=dict(**base,valid=a['valid'] and b['valid'],A=a['path'],B=b['path'],A_status=a['status'],B_status=b['status'])
  pairs.append(z)
  if 'not_run' in [a['status'],b['status']]:continue
  for metric in ['ack','slots','client_rejections','gap','cp','merge','cp_inferred','merge_end','drain','gen_end','q_in8','w_in8','io_B','background_reads_submitted_sample','recall']+[f'{k}_{v}{r}' for k in 'qw' for v in ['e','pre','svc'] for r in ('50','95','99','max')]:
   u,v=map(float,(a[metric],b[metric]));z.update({metric+'_A':u,metric+'_B':v,metric+'_diff':v-u,metric+'_pct':100*(v/u-1) if u else ''})
  z['B_win_ack']=int(b['ack']>a['ack'])-int(b['ack']<a['ack'])
  for k in 'qw':
   l,r=[data[x['tag'],i][k] for x in [a,b]];both=l.keys()&r.keys();n=a[k+'_plan'];z[k+'_common']=len(both);z[k+'_coverage']=len(both)/n
   if k=='q':
    z['snapshot_seq_diff']=sum(l[t]['snapshot_sequence']!=r[t]['snapshot_sequence'] for t in both)
    def states(j):
     out=[{}]
     for o in sorted(data[j['tag'],i]['w'].values(),key=lambda o:int(o['sequence'])):out.append({**out[-1],o['id']:o['operation_id']})
     return out
    sa,sb=states(a),states(b);z['snapshot_content_diff']=sum(sa[int(l[t]['snapshot_sequence'])]!=sb[int(r[t]['snapshot_sequence'])] for t in both)
   for j,d in zip('AB',[l,r]):z.update({k+'_common_'+j+'_'+f:v for f,v in percent([d[t] for t in both]).items()})
   for f in percent([l[t] for t in both]):
    u,v=[z[k+'_common_'+j+'_'+f] for j in 'AB'];z[k+'_common_diff_'+f]=v-u;z[k+'_common_pct_'+f]=100*(v/u-1) if u else ''
   for own,other,L,R in [(a,b,l,r),(b,a,r,l)]:
    order={t['operation_id']:int(t['arrival_index']) for t in rows(P(own['path']),'trace')}
    ids=sorted(L,key=lambda t:(-values(L[t])[0],order[t]))[:math.ceil(.01*len(L))];shared=[t for t in ids if t in R]
    def avg(d,selected,prefix):
     if not selected:return {}
     e,pre,svc=map(mean,zip(*(values(d[t]) for t in selected)));assert abs(e-pre-svc)<1e-4
     return {prefix+f:v/1e6 for f,v in zip(['e','pre','svc'],[e,pre,svc])}
    tails.append(dict(**base,kind=k,arm=own['arm'],n=len(L),count=len(ids),ids=':'.join(ids),match_n=len(shared),matched=':'.join(shared),**avg(L,ids,''),**avg(L,shared,'matched_'),**avg(R,shared,'opposite_'),path=own['path'],other=other['path']))
    for t in ids:
     for ref,D in [(own,L),(other,R)]:
      if t not in D:continue
      o=D[t];e,pre,sv=values(o);events.append(dict(**base,tail_arm=own['arm'],kind=k,arm=ref['arm'],op=t,ordinal=order[t],scheduled=ns(o,'scheduled'),api=ns(o,'api_start'),completed=ns(o,'completed'),e=e/1e6,pre=pre/1e6,svc=sv/1e6,snapshot=o.get('snapshot_sequence'),seq=o.get('sequence'),path=ref['path']))
 return pairs,tails,events

def summaries(pairs):
 for m in modes:
  for i in ('80','95'):
   scene=[x for x in pairs if x['group']=='formal' and x['mode']==m and x['ratio']==i]
   for metric in ['q_e99','w_e99','q_pre99','w_pre99','q_svc99','w_svc99','gap','merge','cp_inferred','merge_end','drain','q_in8','w_in8','gen_end','background_reads_submitted_sample','io_B','ack']:
    def get(order=None):return [x[metric+'_pct'] for x in scene if x.get(metric+'_pct','')!='' and (order is None or x['order']==order)]
    allv=get();ab=get('AB');ba=get('BA');n=sum(x['valid'] for x in scene)
    if not allv:continue
    med=lambda a:median(a) if a else None
    plus=lambda a:sum(x>0 for x in a);minus=lambda a:sum(x<0 for x in a)
    effect='below';direction='opposite' if ab and ba and med(ab)*med(ba)<0 else 'not_opposite'
    if n!=12 or len(allv)!=12:effect='descriptive'
    elif med(allv)>=10 and plus(allv)>=9 and min(plus(ab),plus(ba))>=4 and min(med(ab),med(ba))>0:effect='cost'
    elif med(allv)<=-10 and minus(allv)>=9 and min(minus(ab),minus(ba))>=4 and max(med(ab),med(ba))<0:effect='decrease'
    quart=quantiles(allv,n=4,method='inclusive') if len(allv)>1 else [None]*3
    yield dict(mode=m,ratio=i,metric=metric,planned=12,observed=len(allv),eligible=n,median_pct=med(allv),q1=quart[0],q3=quart[2],low=min(allv),high=max(allv),up=plus(allv),down=minus(allv),flat=allv.count(0),ab=med(ab),ba=med(ba),ab_up=plus(ab),ba_up=plus(ba),ab_down=minus(ab),ba_down=minus(ba),direction=direction,effect=effect,**{'block'+str(k):med([x[metric+'_pct'] for x in scene if x['block']==k and x.get(metric+'_pct','')!='']) for k in range(1,7)})

def render(z):
 buf=io.StringIO();w=csv.DictWriter(buf,fieldnames=list(dict.fromkeys(k for x in z for k in x)),lineterminator='\n');w.writeheader();w.writerows(z);return buf.getvalue()

def rawtables(runs,data):
 pairs,tails,timeline=compare(runs,data);return dict(runs=runs,pairs=pairs,tails=tails,timeline=timeline,summary=list(summaries(pairs)))

def decompose(b):
 m=b/'meta';assert not (m/'diagnostic.json').exists();results=rawtables(*table(b,'formal'))
 base=b/'tables/formal';base.mkdir()
 for name,z in results.items():
  with (base/(name+'.csv')).open('x',encoding='utf8',newline='') as f:f.write(render(z))
 freeze(m/'decomposition.json',dict(at=now(),seal=sha(m/'formal-seal.json'),script=sha(P(__file__)),tables=tree(base)))
 for z in results['summary']:
  if z['metric'] in ['q_e99','w_e99']:print(z)
if __name__=='__main__':decompose(P(sys.argv[1]).resolve())
