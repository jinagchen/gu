"""Lightweight tables from reconciled immutable runs. No online actions."""
import csv
import json
import math
from pathlib import Path
import sys
from statistics import median, mean
from collections import defaultdict

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parents[2]/'tools/benchmark'))
from phase1_audit import table, read, require
from views import inspect_views, margins
from aggregate import summarize, decision, standardize
from lineage import sources


def csv_rows(path):
    with path.open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def rank99(values):
    return sorted(values)[math.ceil(len(values)*.99)-1] if values else None


def improvement(a,b):
    return 1-b/a if a and b else None


def compare(b, a, c, results, common):
    pair = a+'/'+c
    cohorts = []
    for name in (a,c):
        folder = b/'evidence'/name
        tail = {r['id']:r for r in csv_rows(folder/'tail-queries.csv')}
        buckets = {(r['writes'],r['segments'],r['rows512']): r for r in csv_rows(folder/'buckets.csv')}
        cohorts.append((tail,buckets))
    same = cohorts[0][0].keys() & cohorts[1][0].keys()
    joint = cohorts[0][1].keys() & cohorts[1][1].keys()
    row = dict(pair=pair,common_ids=len(same),common_buckets=len(joint),
               recall_loss_pp=100*(results[a]['recall']-results[c]['recall']))
    for arm,(tail,buckets) in zip(('A','B'),cohorts):
        for flag,ids in [('',tail),('matched_',same)]:
            prefix = flag+arm+'_'
            row[prefix+'n'] = len(ids)
            row[prefix+'blocks'] = mean(int(tail[k]['blocks']) for k in ids) if ids else None
            row[prefix+'p99'] = rank99([int(tail[k]['latency'])/1e6 for k in ids])
        row[arm+'_failure'] = 1-len(tail)/(min(results[a]['seconds'],600)*19.2)
        row[arm+'_joint_fraction'] = sum(int(buckets[k]['n']) for k in joint)/results[a if arm=='A' else c]['n']
        for k in sorted(joint):
            common.append(dict(pair=pair,arm=arm,**buckets[k]))
    for flag in ('','matched_'):
        for k in ('blocks','p99'):
            row[flag+k+'_improvement'] = improvement(row[flag+'A_'+k], row[flag+'B_'+k])
    return row


def export(b,out):
    out.mkdir(parents=True)
    parent, roots = sources(b)
    regs = {key:read(key/'registration.json') for key in {parent,b}}
    results = {}
    tables = defaultdict(list)
    for name, root in roots.items():
        reg = regs[root]
        folder = root/'evidence'/name
        if not (folder/'hashes.json').exists() or not (folder/'review.json').exists():
            continue
        r = read(folder/'review.json')
        results[name] = r
        run = root/'runs'/name
        require(r['run'] == root.name+'-'+name and r['integrity'], 'wrong run '+name)
        c = read(run/'compact.json')
        rec = read(run/'recover.log')
        r.update({'compact_'+k:v for k,v in c.items()})
        r.update({'recover_'+k:v for k,v in rec.items()})
        r.update({'job_'+k+'_ms':read(run/(k+'-job.json'))['elapsed_ms'] for k in ('online','recover')})
        r['first_bad_s'] = min((int(row['scheduled_ns'])/1e9
                    for row in read(folder/'issues.json')['failures']),default=None)
        for source,target in [('resources','minutes'),('periods','periods'),('extra/profiles','profiles'),
                              ('first','first'),('maintenance','maintenance')]:
            path = folder/(source+'.csv')
            if path.exists():
                tables[target].extend(dict(case=name,**x) for x in csv_rows(path))
        def subset(k):
            return [x for x in tables[k] if x['case']==name]
        inspect_views(run, subset('maintenance'), subset('minutes'), subset('periods'), tables, r)
        tables['margins'].append(margins(r))
        tail = read(folder/'tail.json')
        tables['drain'].append(dict(case=name, duration_ms=r['drain_ms'], queries=r['drain_queries'],
            acks=r['drain_acks'], **tail['final'], **{'sample_'+k:v for k,v in tail['last_sample'].items()}))
        tables['commands'].append(dict(case=name,argv=json.dumps(reg['commands'][name],ensure_ascii=False)))
    pairs = [('ia','ib')]+[('sa'+n,'sb'+n) for n in '123']+[('a0','b0'),('da','db')]
    pairs += [('a'+n,'b'+n) for n in '123']+[('xa','xb')]
    for a,c in pairs:
        if a in results and c in results:
            require(roots[a]==roots[c], 'cannot pair runs across batches')
            tables['pairs'].append(compare(roots[a],a,c,results,tables['common']))
    summarize(tables.pop('maintenance'),tables)
    standardize(tables)
    decision(tables)
    tables['results'] = list(results.values())
    for name,rows in tables.items():
        if rows:
            table(out/(name+'.csv'),rows)


if __name__=='__main__':
    export(Path(sys.argv[1]),Path(sys.argv[2]))
