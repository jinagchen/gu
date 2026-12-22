"""P0 integrity checks supplement, and never replace, the independent EVAL score."""
from bisect import bisect_right
from collections import defaultdict
import csv
import json
import math
from pathlib import Path
from statistics import mean
import sys

from initial_graph import read, require, digest
from phase1_audit import dump, observations, table, latency, attribute
from phase1_capacity import fingerprint

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'docs/evidence/phase1'))
from inspect_run import inspect, read_lines

DEMAND = 'ordinal blocks hits misses rows scanned scans fallback refine versions'.split()
RESOURCES = ('ns ticks accounted cache active resident peak old_peak built build_ns refused '
             'unsupported failed cancelled mismatch bound').split()


def records(run, name, fields):
    for file in run.glob(name+'-*.csv'):
        with file.open(newline='') as f:
            for row in csv.reader(f):
                yield dict(zip(fields,map(int,row),strict=True))


def demands(run, trace, queries, enabled):
    items = {}
    for d in records(run,'demand',DEMAND):
        require(0 <= d['ordinal'] < len(trace), 'bad ordinal')
        key = trace[d['ordinal']]['operation_id']
        require(key not in items and min(d.values()) >= 0 and d['blocks'] > 0 and
                d['hits'] + d['misses'] == d['blocks'] and d['refine']+d['versions'] <= d['blocks']
                and d['scanned'] <= d['rows'] and bool(d['scans']) == bool(d['scanned']) and
                bool(d['fallback']) == (d['rows'] > d['scanned']), 'invalid demand record')
        require(enabled or not d['scans'], 'off scanned rows')
        items[key] = d
    require(items.keys() == {q['operation_id'] for q in queries}, 'missing successful demand')
    return items


def check_switch(c, recovery, enabled):
    require(c['requested'] is enabled and c['effective'] is enabled and
            recovery['compact_requested'] is enabled and recovery['compact_effective'] is enabled,
            'compact switch mismatch')
    require(c['active'] == 286720 and max(c['peak'],recovery['peak']) <= 6123683-286720,
            'delta limit or active capacity')
    if not enabled:
        require(not any([c['built'],c['bound'],c['resident'],c['peak'],c['build_ns'],
                         recovery['peak'],recovery['bound'],recovery['build_ns']]), 'off rebuilt')


def review(run, out, s, argv, reg):
    from phase2 import verify_inputs, SEED
    require('error' not in s, str(s.get('error')))
    enabled = argv[argv.index('--compact-delta')+1] == 'on'
    require(read(run/'registration.json')['thresholds'] == reg, 'registration mismatch')
    seeded = read(run/'seed-copy.json')
    original = Path(argv[argv.index('--reuse-seed')+1])/'seed.json'
    require(seeded.pop('source') == str(original.parent) and seeded.pop('sha256') == SEED and
            digest(original) == SEED and seeded == read(original), 'wrong graph provenance')
    ms = argv[argv.index('--duration-ms')+1]
    template = Path(argv[argv.index('--preflight')+1])/ms
    verify_inputs(run, template)
    cfg = read(run/'effective-config.json')
    require(cfg['index']['manifest_generation'] == '1' and cfg['index']['build_id'] == seeded['build_id']
            and s['formal'] == (ms == '1800000') and s['detail'] == ('detail' in argv) and
            s['seconds'] == int(ms)/1000 and s['background'] == int(argv[argv.index('--background-mib')+1]),
            'generation or settings drift')
    c, recovery = read(run/'compact.json'), read(run/'recover.log')
    check_switch(c, recovery, enabled)
    inspect(run, out/'extra')
    trace, reads, writes, samples = [list(read_lines(run/(k+'.jsonl'))) for k in
                                    ('trace','queries','writes','samples')]
    queries = [r for r in reads if r['status']=='ok']
    acks = [r for r in writes if r['status']=='ok']
    d = demands(run, trace, queries, enabled)
    resources = {r['ns']:r for r in records(run,'resources',RESOURCES)}
    require(resources and len(resources) == len(samples) and
            all(int(r['sampled_ns']) in resources for r in samples), 'resource sampling loss')
    events, calls = observations(run, trace)
    issues = [r for r in reads+writes if r['status']!='ok']
    queue_only = all(r['status']=='rejected' and r['api_start_ns'] is None and
                     r['error']['message']=='Client queue is full' for r in issues)
    require(queue_only and not any(s[k] for k in ('missing','uncertain','review','incomplete','dropped',
            'io_errors','maintenance_errors','timeouts')) and s['score']=='pass' and s['overlap_ns']>0,
            'unsafe failure: inspect raw issues')
    require(all(e['reason'] in ('ok','soft_defer','closed') for e in events), 'maintenance failure')
    # Reconstruct latest version visible at each actual snapshot, including
    # updates whose new vector never made the candidate window.
    versions = {}
    ordered = iter(sorted(acks, key=lambda w:int(w['sequence'])))
    w = next(ordered, None)
    for q in sorted(queries,key=lambda x:int(x['snapshot_sequence'])):
        snap = int(q['snapshot_sequence'])
        require(0 <= snap <= len(acks), 'impossible snapshot')
        while w and int(w['sequence']) <= snap:
            versions[w['id']] = int(w['sequence'])
            w = next(ordered, None)
        ids = {v['id'] for v in q['neighbors']}
        require(len(ids)==len(q['neighbors'])==10 and all(
            (1 <= int(v['id']) <= 1000000 or v['id'] in versions) and
            versions.get(v['id'],0)==int(v['version']) for v in q['neighbors']), 'stale/duplicate ID')
    score = read(run/'evaluation.json')['recall_at_k']
    require(math.isclose(score['mean'],score['mean_ok_only']*len(queries)/len(reads),abs_tol=1e-9),
            'formal score mismatch')
    windows = read(out/'windows.json')
    periods, minutes, buckets, tail = [], [], defaultdict(list), []
    sec = int(s['seconds'])
    for q in queries:
        key = q['operation_id']
        item = d[key]
        if s['detail']:
            call = calls[key]
            acquired = sum(call[p+'_'+f] for p in ['base','incremental','refine','versions']
                           for f in ['hits','shared','issued'])
            require(acquired == item['blocks'], 'phase counts disagree')
        group = (int(q['snapshot_sequence'])//480,item['scans']+item['fallback'],item['rows']//512)
        buckets[group].append(q)
        if int(q['scheduled_ns']) >= (sec-min(sec,600))*10**9:
            tail.append(dict(id=key,blocks=item['blocks'],latency=latency(q)))
    table(out/'tail-queries.csv',tail)
    def stats(qq):
        data = [d[r['operation_id']] for r in qq]
        x = {k:sum(r[k] for r in data) for k in DEMAND[1:]}
        x.update(n=len(data), avg_blocks=x['blocks']/len(data) if data else None,
                 coverage=x['scanned']/x['rows'] if x['rows'] else None)
        return x
    grouped = []
    for (w,n,r), cohort in sorted(buckets.items()):
        metrics = stats(cohort)
        metrics.update(attribute(cohort, calls).get('all', {}))
        grouped.append(dict(writes=w, segments=n, rows512=r, **metrics))
    table(out/'buckets.csv', grouped)
    prior = min(resources)
    for group in sorted(windows.values(),key=lambda g:g['metrics']['start_s']):
        record = group['metrics']
        lo, hi = [int(record[k]*10**9) for k in ('start_s','end_s')]
        avg = []
        busy = 0
        for prefix, rows in [('query',reads),('write',writes)]:
            planned = [r for r in rows if lo <= int(r['scheduled_ns']) < hi]
            good = [r for r in planned if r['status']=='ok']
            for status in ['rejected','error']:
                record[prefix+'_'+status] = sum(r['status']==status for r in planned)
            record[prefix+'_pending'] = 0  # full terminal reconciliation above
            avg.append(mean(int(r['completed_ns'])-int(r['api_start_ns']) for r in good)/1e9 if good else None)
            busy += sum(max(0,min(hi,int(r['completed_ns']))-max(lo,int(r['api_start_ns'])))
                        for r in rows if r['status']=='ok')
            if prefix=='query':
                record.update(stats(good))
        record.update(threads=busy/(hi-lo), L=19.2*avg[0]+4.8*avg[1] if None not in avg else None,
                      q_api_s=avg[0],w_api_s=avg[1])
        sample = [r for r in samples if lo <= int(r['sampled_ns']) < hi]
        require(sample, 'empty resource window')
        left = resources[max((t for t in resources if t < lo),default=prior)]
        right = resources[int(sample[-1]['sampled_ns'])]
        record.update(cpu_s=(right['ticks']-left['ticks'])/1e7, cpu_from_ns=left['ns'],
            cpu_to_ns=right['ns'], job_peak=int(sample[-1]['kernel_peak_job_commit_bytes']),
            **{k:right[k] for k in RESOURCES[2:]})
        engine = sample[-1]['engine']
        parts = {k:int(engine[k+'_bytes_written']) for k in ('wal','checkpoint','merge')}
        count = record['write_cumulative_ok']
        record.update(**parts, cumulative_wa=sum(parts.values())/(count*512) if count else None)
        (minutes if hi-lo <= 60*10**9 else periods).append(record)
    table(out/'resources.csv', minutes)
    table(out/'periods.csv',periods)
    overall = stats(queries)
    require(overall['rows'] and (not enabled or overall['scanned']), 'no exercise of requested path')
    require(not enabled or (not overall['fallback'] and not any(c[k] or recovery[k]
            for k in ('failed','mismatch','refused'))), 'unexpected fallback')
    return dict(name=run.name, integrity=True, queue_only=bool(issues),
                mean_ok_only=score['mean_ok_only'], **s, **overall)
