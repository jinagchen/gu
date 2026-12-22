"""Small publication tables. Original event stream is retained in each batch directory."""
from collections import Counter, defaultdict
from statistics import mean, median


def standardize(reports):
    """Compare bucket means with the same weights; not a same-snapshot estimate."""
    cohorts = defaultdict(lambda: defaultdict(dict))
    for r in reports['common']:
        key = tuple(int(r[k]) for k in ('writes','segments','rows512'))
        cohorts[r['pair']][key][r['arm']] = r
    for pair, buckets in cohorts.items():
        weights = {k:min(int(v[a]['n']) for a in ('A','B')) for k,v in buckets.items()}
        total = sum(weights.values())
        if not total:
            continue
        metrics = ['avg_blocks']
        if pair=='da/db':
            metrics += ['queue_ns','e2e_ns','base_ns','incremental_ns','incremental_issued',
                        'incremental_bytes','incremental_shared','incremental_hits','refine_ns',
                        'versions_ns','lock_ns','delta_ns']
        for metric in metrics:
            means = {}
            for arm in ('A','B'):
                means[arm] = sum(weights[k]*float(v[arm][metric]) for k,v in buckets.items())/total
            reports['standardized'].append(dict(pair=pair,metric=metric,buckets=len(buckets),
                weight=total,**means,gain=1-means['B']/means['A'] if means['A'] else None,
                higher_B=sum(float(v['B'][metric])>float(v['A'][metric]) for v in buckets.values())))


def summarize(events, reports):
    by_case = defaultdict(list)
    for event in events:
        by_case[event['case']].append(event)
    for name, sequence in by_case.items():
        # The same pair may be tested every tick while waiting for a new
        # checkpoint. Keep the exact first/last times and counts per state.
        deferred = {}
        for event in sequence:
            if event['reason'] != 'soft_defer':
                reports['publications'].append(event)
                continue
            key = (event['checkpoint'],event['segments'],event['input'],event['requested'])
            if key not in deferred:
                deferred[key] = dict(case=name,checkpoint=key[0],segments=key[1],input=key[2],requested=key[3],
                    first_ns=event['start'],first_seq=event['seq'],count=0)
            deferred[key].update(last_ns=event['end'],last_seq=event['seq'],count=deferred[key]['count']+1)
        reports['deferred'].extend(deferred.values())
        for kind in ('checkpoint','merge'):
            group = [e for e in sequence if e['kind']==kind]
            done = [e for e in group if e['reason']=='ok']
            elapsed = [(int(e['end'])-int(e['start']))/1e6 for e in done]
            reports['costs'].append(dict(case=name,kind=kind,n=len(done),
                soft_defer=sum(e['reason']=='soft_defer' for e in group),closed=sum(e['reason']=='closed' for e in group),
                done_ms=sum(elapsed),mean_ms=mean(elapsed) if elapsed else None,
                stage_ms=sum(int(e['stage']) for e in done)/1e6,
                input_rows=sum(int(e['input']) for e in done),output_rows=sum(int(e['output']) for e in done)))


def decision(reports):
    pairs = {r['pair']:r for r in reports['pairs']}
    for group,names in [('short',['sa1/sb1','sa2/sb2','sa3/sb3']),('stable',['a1/b1','a2/b2','a3/b3'])]:
        if any(name not in pairs for name in names):
            continue
        for key,threshold in [('blocks',.2),('p99',.1)]:
            control = [pairs[name]['A_'+key] for name in names]
            gains = [pairs[name][key+'_improvement'] for name in names]
            if None in gains or None in control:
                continue
            spread = (max(control)-min(control))/median(control)
            reports['repeat'].append(dict(group=group,metric=key,median_gain=median(gains),
                worst_gain=min(gains),control_range=spread,threshold=threshold,
                negative_pairs=';'.join(n for n,g in zip(names,gains) if g<0),
                passes=median(gains)>=threshold and median(gains)>spread if group=='stable' else None))
