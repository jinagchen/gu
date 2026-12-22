"""Read only. Reconstruct from source manifests, raw CLI, CTest and Job artifacts."""
import csv, io, math, statistics, collections, runpy, argparse
from run import P, h, sha, read, exe, check, rows, ET, inputs
from recover import inventory, ledger

if not __debug__:
    raise RuntimeError('do not disable assertions')
WINDOW = 8_000_000_000
TABLE, EVENTS, PROBES, SUITES = [], [], [], []
instances, folders = set(), set()

def frozen(p):
    assert sha(p) == p.with_suffix('.sha256').read_text().strip().lower(), p
    return read(p)

def ids(records):
    return {x['operation_id']: x for x in records}

def p99(x):
    return sorted(x)[math.ceil(.99 * len(x))-1]

def suite(r, expected, historical=False):
    discovered = read(r/'discovery.json')['tests']
    names = [x['name'] for x in discovered]
    assert names == expected and len(set(names)) == len(names)
    case, = [t for t in discovered if t['name']=='benchmark_mixed']
    assert {x['name']:x['value'] for x in case['properties']}['TIMEOUT']==120
    xml = ET.parse(r/'tests.xml').getroot()
    tests = xml.findall('testcase')
    code = int((r/'exit.txt').read_text())
    failed = historical and r.name=='check02-Debug-full'
    assert code == (8 if failed else 0)
    assert [x.get('name') for x in tests] == (names[:9] if failed else names)
    for t in tests:
        bad = failed and t.get('name')=='benchmark_mixed'
        assert (t.find('failure') is not None)==bad and t.find('skipped') is None
        assert t.get('status')==('fail' if bad else 'run')
    for file in ['console.log','ctest.log']:
        txt=(r/file).read_text(encoding='utf8',errors='replace')
        cmd, = [x for x in txt.splitlines() if x.startswith('9: Test command:')]
        assert all(x in cmd.replace('\\','/') for x in case['command'])
        assert ('Mixed run did not cross a checkpoint and compaction' in txt)==failed
    SUITES.append(dict(path=r,found=len(names),ran=len(tests),failed=int(failed),exit=code,seconds=xml.get('time')))
    return code,txt,case

def event(tag,ns,kind,op='',values=''):
    EVENTS.append(dict(run=tag,ns=ns,event=kind,operation=op,detail=values))

def trace_probe(tag,a,t,w):
    import itertools
    head,*data=list(csv.reader((a/'probe.csv').read_text().splitlines()))
    zero,n,lost,size=map(int,head)
    assert zero>0 and len(data)==n and not lost and size<=1048576
    obs=read(a/'observation.json')
    assert obs['detail'] and obs['dropped']==0 and obs['bytes']==1212416
    assert not read(a/'compact.json')['effective']
    assert len(list(a.glob('observation-*.csv')))+len(list(a.glob('resources-*.csv')))+len(list(a.glob('demand-*.csv')))==obs['streams']
    by=collections.defaultdict(list); opids=ids(w); seq={}; slot={}; at={}; layer=set(); probes=[]
    for row in sorted(data,key=lambda z:int(z[0])):
        ns,tid,ordinal=map(int,row[:3]);k=row[3];val=list(map(int,row[4:]));by[k].append((ns,val))
        op=t[ordinal]['operation_id'] if ordinal<520 else ''
        if k in ('reserve','full','commit','slot'):
            assert op in opids and int(opids[op]['api_start_ns'])<=ns<=int(opids[op]['completed_ns'])
            if k=='reserve':
                assert op not in at;at[op]=val;layer.add(val[0]);assert val[1]==val[2]<=16==val[3]
            if k=='slot':
                assert op not in slot;slot[op]=val
                assert val[4]==at[op][0] and val[0]-val[1]==at[op][1]
                assert bool(val[5])==(opids[op]['status']=='error')==(at[op][1]==16)
            if k=='commit':seq[op]=val[0]
        if k in ('try','probe_result'):probes.append((k,ns,val))
        if k not in ('wait_gate','S_gate','S_lock','stats_wait','stats_lock'):
            event(tag,ns,k,op,':'.join(map(str,val)))
    assert len(layer)==1 and len(slot)==104 and seq=={x['operation_id']:int(x['sequence']) for x in w if x['status']=='ok'}
    assert by['options'][0][1]==[50,1,0,0,0,16]
    assert by['drained'][0][0]<=by['counters'][0][0]<by['stop'][0][0]<by['closed'][0][0]
    assert not by['expired'] and not by['miss_meet'] and len(by['held'])==len(by['released'])
    holds=[e[0]-s[0] for s,e in zip(by['held'],by['released'])]
    assert len(by['try'])==len(by['probe_result']) and all(k=='try' and l=='probe_result' for (k,_,_),(l,_,_) in itertools.batched(probes,2))
    waits=[end-start for (_,start,v),(_,end,u) in itertools.batched(probes,2) if not v[1] and u[0]]
    assert all(not v[1] for _,v in by['workspace']+by['budget'])
    tasks=[x for f in a.glob('observation-*.csv') for x in csv.reader(f.read_text().splitlines()) if x[0] in ('merge','checkpoint')]
    cancelled=[v for v in tasks if v[2]!='ok']
    assert len(cancelled)==sum(v[0] for _,v in by['return'])==int(tag=='D1')
    assert all(v[0]=='merge' and v[2]=='closed' and int(v[3])<by['stop'][0][0]<int(v[4]) for v in cancelled)
    assert len(tasks)==len(by['return'])==len(by['cp'])+len(by['schedule_merge'])
    assert len(by['read'])==len(by['merged'])+len(cancelled)==len(by['schedule_merge'])
    assert len(by['current'])==len(by['cp'])+len(by['merged'])
    assert len(by['full'])==len(w)-len(seq)
    if tag=='D2':
        assert by['full'][0][0]<by['cp'][1][0]<by['full'][-1][0]<by['read'][0][0]
        assert all(v[2:4]==[3,0] for v in list(slot.values()) if v[5] and v[1]==18)
    cpu=[list(map(int,x.split(','))) for f in a.glob('resources-*.csv') for x in f.read_text().splitlines()]
    ticks=[x for x,_ in by['tick']]
    PROBES.append(dict(run=tag,events=n,lost=lost,cancelled=len(cancelled),ticks=len(ticks),max_tick_gap_ns=max(y-x for x,y in zip(ticks,ticks[1:])),
        contacts=len(holds),max_contact_ns=max(holds,default=0),gate_miss=sum(not v[0] for _,v in by['try']),
        view_miss=sum(v[0] and not v[1] for _,v in by['try']),retrieved=len(waits),max_retry_ns=max(waits,default=0),
        **{f'skip{i}':len(by[f'skip{i}']) for i in range(6)},cp=len(by['cp']),merge=len(by['merged']),
        cpu_first=cpu[0][1],cpu_last=cpu[-1][1],start_cpu_ns=cpu[0][0],end_cpu_ns=cpu[-1][0],
        stop_ns=by['stop'][0][0],closed_ns=by['closed'][0][0],raw=a/'probe.csv'))

def audit(a,tag,ver,m,code,source,binary,echo=False):
    key=a.name[4:];expected=BASE['inputs'][key];assert a not in folders; folders.add(a)
    for f in ['build.log','bench.log','summary.json','ground-truth.jsonl','environment.json','stdout.log']:
        assert (a/f).stat().st_size, a/f
    assert (a/'stderr.log').is_file()
    qn,wn,errors,cpb,mb=check(a,expected)
    assert (qn,wn+errors)==((494,26) if key=='95' else (416,104))
    cfg=read(a/'run-config.json');env=read(a/'environment.json');assert env['build_config']==m
    c=read(a/'counters.json');e=read(a/'evaluation.json');summary=read(a/'summary.json');maint=summary['maintenance']
    assert e['queries']['ok']==qn and e['writes']['acknowledged']==wn and not e['writes']['uncertain']
    assert int(maint['published_sequence'])==wn and not summary['exit_code'] and int(c['duration_ns'])==WINDOW
    job=read(a/'job.json');jb=read(a/'build-job.json');assert jb['exit_code']==0 and jb['kernel_peak_job_commit_bytes']<=jb['limit_commit_bytes']==512<<20
    pointer=read(a/'index/CURRENT');manifest=a/'index'/pointer['manifest'];assert sha(manifest)==pointer['sha256']
    idx=read(manifest);uid=idx['instance_id'];assert uid not in instances and uid==pointer['instance_id'];instances.add(uid)
    assert int(idx['generation'])>=int(maint['view_generation']) and 0<=wn-int(idx['checkpoint_sequence'])<=16
    q,w,t,s,ack,gt=[rows(a,n) for n in ('queries','writes','trace','samples','receipts','ground-truth')]
    tr=ids(t);answers=ids(gt);assert len(gt)==qn and answers.keys()==ids(q).keys()
    assert len(ack)==wn and sorted(int(x['sequence']) for x in ack)==list(range(1,wn+1))
    for x in q+w:
        y=tr[x['operation_id']]
        assert abs(int(x['scheduled_ns'])-int(y['arrival_index'])*1e9/65)<=1
        assert int(x['scheduled_ns'])<=int(x['api_start_ns'])<=int(x['completed_ns'])
        if y['kind']=='write':
            assert (x['operation'],x['id'],x['payload']['row'])==(y['operation'],y['id'],y['payload_row'])
            assert x['payload']['sha256']==cfg['dataset']['sha256']['updates']
        else:assert x['query_id']==y['query_id']
    versions=[{}]
    for x in sorted(ack,key=lambda x:int(x['sequence'])):
        versions.append({**versions[-1],x['id']:x['sequence']})
    total=0
    for x in q:
        truth=answers[x['operation_id']];assert x['snapshot_sequence']==truth['snapshot_sequence']
        current=versions[int(x['snapshot_sequence'])];neighbors=x['neighbors'];found={y['id'] for y in neighbors}
        assert len(found)==len(neighbors)==10 and all(current.get(y['id'],'0')==y['version'] for y in neighbors)
        total+=len(found.intersection(truth['top_k_ids']))
    recall=total/(10*qn);assert abs(recall-e['recall_at_k']['mean'])<1e-9
    def done(z):return [x for x in z if int(x['completed_ns'])<WINDOW]
    def latency(z):return p99([int(x['completed_ns'])-int(x['scheduled_ns']) for x in z])/1e6
    def overlap(x):return any(int(x['api_start_ns'])<int(y['completed_ns']) and int(y['api_start_ns'])<int(x['completed_ns']) for y in ack)
    times=[0]+sorted(int(x['completed_ns']) for x in done(ack))+[WINDOW]
    gap=max(y-x for x,y in zip(times,times[1:]))
    samples=[int(x['sampled_ns']) for x in s];last=s[-1]['engine'];bad=sorted([x for x in w if x['status']!='ok'],key=lambda x:int(x['completed_ns']))
    assert len(bad)==errors and int(c['drain_ns'])<=30_000_000_000
    success=not errors and cpb>0 and mb>0 and not code
    if ver=='fix01':assert success and not list(a.glob('observation*')) and not (a/'probe.csv').exists()
    TABLE.append(dict(version=ver,run=tag,mode=m,case=key,pass_all=success,exit=code,q_plan=qn,q_ok=len(q),w_plan=len(w),ack=wn,
        inserts=sum(x['operation']=='insert' for x in ack),updates=sum(x['operation']=='upsert' for x in ack),
        failed_slot_none=errors,other_errors=0,first_bad=bad[0]['operation_id'] if bad else '',last_bad=bad[-1]['operation_id'] if bad else '',
        first_bad_ns=bad[0]['completed_ns'] if bad else '',last_bad_ns=bad[-1]['completed_ns'] if bad else '',
        q_window=len(done(q)),w_window_ok=len(done(ack)),w_window_total=len(done(w)),q_open8=qn-len(done(q)),w_open8=len(w)-len(done(w)),
        q_api8=sum(int(x['api_start_ns'])<WINDOW<=int(x['completed_ns']) for x in q),w_api8=sum(int(x['api_start_ns'])<WINDOW<=int(x['completed_ns']) for x in w),
        pending_final=sum(map(int,c['pending_at_cutoff'].values())),drain_ms=int(c['drain_ns'])/1e6,q99_ms=latency(q),w99_ms=latency(ack),max_gap_ms=gap/1e6,
        recall=round(recall,8),overlap=sum(map(overlap,q)),cp_sample=last['checkpoints_completed'],merge_sample=last['compactions_completed'],C_sample=last['checkpoint_sequence'],
        C_end=maint['checkpoint_sequence'],S_end=wn,merge_end=summary['compactions_completed'],gen_end=maint['view_generation'],C_closed=idx['checkpoint_sequence'],gen_closed=idx['generation'],
        cp_bytes=cpb,merge_bytes=mb,bg_read_sample=last['background_reads_submitted'],read_bytes=c['engine_counters']['io_read_bytes_completed'],maintenance_errors=maint['maintenance_failures'],
        sample_gap_ms=max(y-x for x,y in zip(samples,samples[1:]))/1e6,stats_ms=max(int(x['engine']['stats_collection_ns']) for x in s)/1e6,
        job_ms=job['elapsed_ms'],peak=job['kernel_peak_job_commit_bytes'],source=source,bench=binary['vector_bench.exe'],builder=binary['vector_build.exe'],job_runner=binary['job_runner.exe'],
        config=expected['run-config.json'],trace=expected['trace.jsonl'],input_set=expected['inputs/updates.f32'],instance=uid,path=a))
    if echo:
        for x in w:
            op=x['operation_id'];event(tag,x['api_start_ns'],'api',op,x['scheduled_ns']);event(tag,x['completed_ns'],x['status'],op,x['sequence'] or x['error']['code'])
        for x in s:
            v=x['engine'];event(tag,x['sampled_ns'],'stats_begin','',':'.join(v[k] for k in ('stats_collection_ns','checkpoint_sequence','view_generation','wal_bytes_written','background_reads_submitted','active_disk_segments')))
        for x in q:
            if 1700000000<int(x['completed_ns'])<2350000000:event(tag,x['api_start_ns'],'query_begin',x['operation_id'],':'.join(x[k] for k in ('completed_ns','snapshot_sequence','view_generation')))
        event(tag,WINDOW,'end_window');event(tag,WINDOW+int(c['drain_ns']),'drain_end')
    if ver=='diag':trace_probe(tag,a,t,w)

def historical():
    global ORIGINAL
    compare=read(h/'meta/mixed-compare.json');rep=read(h/'meta/mixed-repeat-plan.json')
    assert list(compare)==[rep[k] for k in ('first','release','repeat')]
    hist=h/'meta/Debug-check02-source.json'
    assert sha(hist)==rep['source'].lower()=='e542a75f5c6cb05d844d386038c56d87e793d3ee7e5931b6182fa1fff1229bed'
    assert inventory(h/'source')==read(hist)
    ORIGINAL=read(h/'runs/check02-Debug-full/registration.json')['tests'];assert len(ORIGINAL)==32 and ORIGINAL[8]=='benchmark_mixed'
    for tag,x in compare.items():
        r=h/'runs'/tag;reg=frozen(r/'registration.json');m=reg['mode'];assert reg['tests']==ORIGINAL and sha(r/'discovery.json')==reg['discovery']
        code,txt,case=suite(r,ORIGINAL,True);a=P(x['folder']);assert str(a.parent/'mix-95') in txt
        assert [sha(a/q) for q in x['logs']]==list(x['logs'].values())
        for ratio in (95,80):
            audit(a.parent/f'mix-{ratio}',tag,'H',m,code,sha(hist),exe(h,m),ratio==80)
        assert TABLE[-1]['ack']==x['acks'] and TABLE[-1]['merge_bytes']==int(x['merge_B'])
    assert TABLE[1]['first_bad']=='w-24' and TABLE[1]['failed_slot_none']==65

def diag(b):
    seed=frozen(b/'diag/meta/plan.json');assert seed['order']==['D1','D2','D3'] and seed['anchor']==sha(b/'base/meta/plan.json')
    for tag in seed['order']:
        d=b/('diag3' if tag=='D3' else 'diag');r=d/'runs'/tag;reg=frozen(r/'registration.json')
        assert reg['binary']==exe(d,'Debug') and reg['meet']==(tag!='D1')
        assert reg['source']==sha(d/'meta/source.json') and inventory(d/'source')==read(d/'meta/source.json')
        assert reg['plan']==sha(b/'diag/meta/plan.json') and int((r/'exit.txt').read_text())==0
        a,=r.glob('mixed-*/mix-80');assert str(a) in (r/'console.log').read_text()
        audit(a,tag,'diag','Debug',0,reg['source'],reg['binary'],True)
    assert [x['ack'] for x in TABLE[-3:]]==[104,59,104]
    left,right=[read(b/n/'meta/source.json') for n in ('diag','diag3')]
    assert [n for n in left.keys()|right.keys() if left.get(n)!=right.get(n)]==['src/engine/engine.cpp']

def direct(b):
    for v,m in [('reg-old','Debug'),('fix01','Debug'),('fix01','Release')]:
        d=b/v;r=d/'runs'/('direct-'+m);reg=frozen(r/'registration.json');old=v=='reg-old'
        assert sha(P(reg['argv'][0]))==reg['exe'] and int((r/'exit.txt').read_text())==int(old)
        out=(r/'console.log').read_text();assert f'8 checks, {int(old)} failures' in out and ('must not lose' in out)==old
        if old:
            assert inventory(d/'source')==read(d/'meta/source.json');continue
        r=d/'runs'/('recovery-'+m);reg=frozen(r/'registration.json');assert reg['exe']==sha(P(reg['verify'][-1]))
        a,=r.glob('mixed-*/mix-80');assert str(a) in (r/'console.log').read_text() and int((r/'exit.txt').read_text())==0
        assert inventory(a)==read(r/'before.json')==read(r/'after.json')
        assert (r/'copy/latest.txt').read_text().splitlines()==ledger(a)
        out=(r/'reopen.log').read_text().splitlines();assert out[0].startswith('prefix 104 ')
        assert out[1:-2]==['verified '+x for x in ledger(a)[1:]] and out[-2:]==['insert 999997 105','reopened 105']
        j=read(r/'job.json');assert not int((r/'reopen.exit').read_text()) and j['exit_code']==0 and j['kernel_peak_job_commit_bytes']<=j['limit_commit_bytes']==384<<20
        audit(a,r.name,v,m,0,sha(d/'meta/Debug-orig-source.json'),exe(d,m))

def registered(b,v,full):
    d=b/v;plan=frozen(d/'meta/plan.json');seq=plan['sequence'];fixed=v=='fix01'
    labels=[f'{m}-{i+1:02}' for m,n in zip(['Debug','Release'],[10,3] if fixed else [5,2]) for i in range(n)]
    if fixed:labels+=['Debug-full','Release-full']
    assert [x['label'] for x in seq]==labels and plan['inputs']==BASE['inputs']
    assert inventory(d/'source')==read(d/'meta/Debug-orig-source.json')
    for m in ('Debug','Release'):
        assert sha(d/f'meta/{m}-orig-source.json')==plan['source']
        assert exe(d,m)==plan['programs'][m]
        assert [x['name'] for x in read(d/f'meta/{m}-all.json')['tests']]==ORIGINAL
        for f in ['orig-build.log','orig-conf.log','cache.txt']:assert (d/f'meta/{m}-{f}').stat().st_size
        assert int((d/f'meta/{m}-build.exit').read_text())==0
    for x in seq:
        if x['full']!=full:continue
        r=P(x['dir']);m=x['mode'];assert r==d/'runs'/x['label']
        start=read(r/'start.json');binding=read(r/'binding.json');assert start['argv']==x['argv'] and start['plan']==sha(d/'meta/plan.json')
        code,txt,case=suite(r,ORIGINAL if full else ['benchmark_mixed'])
        assert code==binding['code'] and case['command']==plan['tests'][m]['command']
        a=P(binding['folder']);assert str(a) not in start['existing'] and a.parent==d/'build'/('benchmark-mixed-'+m)
        assert 0<txt.index(str(a/'mix-95'))<txt.index(str(a/'mix-80'))
        for ratio in (95,80):
            audit(a/f'mix-{ratio}',v+'-'+r.name,v,m,code,plan['source'],plan['programs'][m],ratio==80 and r.name=='Debug-01')
        assert read(r/'classified.json')['pass']==all(row['pass_all'] for row in TABLE[-2:])
        if full:
            assert len(WAL['CELLS'])==8
            for cell in WAL['CELLS']:
                k=r/'wal'/cell;result=WAL['verify'](cell,k);assert result==read(k/'result.json') and result['config']==m
                assert result['instance'] not in instances and read(k/'case.json')['sha256']==plan['programs'][m]['dynamic_engine_test.exe']
                instances.add(result['instance'])

def summarize():
    for k in ['95','80']:
        for m in ['Debug','Release']:
            for v in ['base','fix01']:
                z=[x for x in TABLE if x['version']==v and x['case']==k and x['mode']==m and x['run'][-2:].isdigit()]
                print(k,m,v,len(z),*[f'{n}={statistics.median(float(x[n]) for x in z):.3f}' for n in ['q_window','w_window_ok','q99_ms','w99_ms','drain_ms','max_gap_ms','merge_bytes','job_ms','read_bytes']])

def render(rows):
    buf=io.StringIO();w=csv.DictWriter(buf,fieldnames=list(rows[0]),lineterminator='\n');w.writeheader();w.writerows(rows);return buf.getvalue()

def main(b,out):
    global BASE,WAL
    assert sha(b/'raw.json')=='f90c437d6b87108ce41c07cf6b06f467fb5b5dd728744e89fc9e6ee3073d8583'
    for name,digest in read(b/'raw.json').items():
        assert sha(P(name))==digest, name
    BASE=frozen(b/'base/meta/plan.json');WAL=runpy.run_path(str(b/'fix01/source/tests/index/wal-cross.py'))
    historical();registered(b,'base',False);diag(b);direct(b);registered(b,'fix01',False);registered(b,'fix01',True)
    assert len(TABLE)==55 and len(SUITES)==25 and len(PROBES)==3
    from tails import tails
    summarize();print('OK:',len(TABLE),'scenarios,',len(SUITES),'suites including historical failure, 16 WAL cells')
    if out:out.mkdir()
    for filename,data in [('results',TABLE),('timeline',sorted(EVENTS,key=lambda r:(r['run'],int(r['ns'])))),('probes',PROBES),('suites',SUITES),('tails',tails(TABLE))]:
        path=(out or P(__file__).parent)/(filename+'.csv');text=render(data)
        if out:
            with path.open('x',encoding='utf-8',newline='') as f:f.write(text)
        else:assert path.read_text(encoding='utf-8')==text,path

if __name__=='__main__':
    args=argparse.ArgumentParser();args.add_argument('batch',type=P);args.add_argument('--out',type=P)
    opts=args.parse_args();main(opts.batch.resolve(),opts.out)
