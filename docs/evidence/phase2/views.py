"""Rebuild every published view; reconcile logical coverage against actual query generations."""
from collections import Counter
from statistics import mean
from phase1_audit import latency, read, require
from phase2_audit import records, DEMAND, read_lines


def replay(run, events):
    sizes = []
    states = {1: sizes}
    for e in events:
        if not e['segments']:
            continue
        before = list(map(int, e['segments'].split(':')))
        require(before[0] == 1000000 and sorted(before[1:]) == sizes, 'incorrect segment history')
        if e['reason'] != 'ok' or not int(e['output']):
            continue
        if e['kind'] == 'merge':
            require(sum(sizes[:2]) == int(e['input']), 'merge mismatch')
            sizes = sizes[2:]
        sizes = sorted([*sizes, int(e['output'])])
        states[len(states)+1] = sizes
    require(len(states) == int(read(run/'summary.json')['maintenance']['view_generation']), 'missing view')
    return states


def inspect_views(run, events, minutes, periods, tables, result):
    name = run.name
    states = replay(run, events)
    demands = {r['ordinal']: r for r in records(run, 'demand', DEMAND)}
    counts = Counter()
    first = {}
    for typ, limit in [('queries',750),('writes',400)]:
        for r in read_lines(run/(typ+'.jsonl')):
            if r['status']=='ok' and typ=='queries':
                generation = int(r['view_generation'])
                sizes = states[generation]
                counts[generation] += 1
                d = demands[int(r['operation_id'][3:])]
                require(sum(sizes)==d['rows'] and len(sizes)==d['fallback']+d['scans'], 'coverage mismatch')
            if r['status']!='ok' or latency(r)>limit*10**6:
                key = (typ, r['status'])
                if key not in first or int(first[key]['scheduled_ns'])>int(r['scheduled_ns']):
                    first[key] = r
    for (typ,status),r in first.items():
        tables['anomalies'].append(dict(case=name,kind=typ,event='over_limit' if status=='ok' else status,
              op=r['operation_id'],scheduled_s=int(r['scheduled_ns'])/1e9,elapsed_ms=latency(r)/1e6))
    result['first_exceed_s'] = min((int(r['scheduled_ns'])/1e9 for r in first.values()),default=None)
    for g,sizes in states.items():
        tables['views'].append(dict(case=name,generation=g,segments=len(sizes),rows=sum(sizes),
            sizes=':'.join(map(str,sizes)),queries=counts[g]))
    samples = list(read_lines(run/'samples.jsonl'))
    stamps = [int(s['sampled_ns']) for s in samples]
    for w in minutes+periods:
        lo,hi = [int(float(w[k])*1e9) for k in ('start_s','end_s')]
        selected = [i for i,t in enumerate(stamps) if lo<=t<hi]
        a,z = selected[0],selected[-1]
        last = samples[z]['engine']
        g = int(last['view_generation'])
        sizes = states[g]
        require(int(last['active_disk_segments'])==1+len(sizes),'sample mismatch')
        gaps = [stamps[i]-stamps[i-1] for i in selected if i]
        w.update(sample_generation=g,individual_rows=':'.join(map(str,sizes)),disk_rows=sum(sizes),
            backlog_at_sample=last['merge_backlog_bytes'],first_gap_ms=(stamps[a]-lo)/1e6,
            last_gap_ms=(hi-stamps[z])/1e6,max_interval_ms=max(gaps,default=0)/1e6,
            mean_interval_ms=mean(gaps)/1e6 if gaps else None,
            over_200ms=sum(x>200000000 for x in gaps),
            completed_wps=int(w['write_window_ok'])/((hi-lo)/1e9))


def margins(r):
    # Positive means headroom. Empty means the test is not applicable.
    m = dict(case=r['name'],recall_pp=100*r['recall']-85,qps=r['qps']-18.24,
        read_ms=750-r['read99'],write_ms=400-r['write99'],wa=128-r['wa'],
        rejection_pp=1-100*r['rejected_fraction'],pending=16-r['pending'],drain_ms=2000-r['drain_ms'],
        backlog_B=71680-r['backlog'],online_B=76546048-r['online_peak'],recover_B=76546048-r['recovery_peak'],
        sprint_recall_pp=100*r['recall']-95,sprint_read_ms=150-r['read99'],
        sprint_write_ms=100-r['write99'],sprint_wa=64-r['wa'])
    for k,v in dict(queries=34560,acks=8640,window_acks=8554,merges=3,latest_ids=8630).items():
        m['long_'+k] = r[k]-v if r['seconds']==1800 else None
    return m
