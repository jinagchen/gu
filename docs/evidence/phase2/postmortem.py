"""Incomplete DA: export observed intervals only; no substituted score or fabricated terminals."""
from pathlib import Path
import sys
from collections import Counter
from statistics import mean

b=Path(sys.argv[1]); out=Path(sys.argv[2]);run=b/'runs/da'
sys.path.insert(0,str(b/'source/tools/benchmark'))
from phase2 import read,require
from phase1_audit import observations,attribute,table,latency,terminals
from phase2_audit import read_lines,records,DEMAND,RESOURCES
from inspect_run import cohort

trace,q,w,samples=[list(read_lines(run/(k+'.jsonl'))) for k in ('trace','queries','writes','samples')]
missing=set(terminals(trace,q,w,read(run/'counters.json')))
events,calls=observations(run,trace)
require(not missing.intersection(calls) and len(missing)==26,'unexpected gap')
profiles=[]
for kind,raw in [('query',q),('write',w)]:
    good=[r for r in raw if r['status']=='ok']
    profiles.extend(dict(operation=kind,**row) for row in cohort(good,calls,1800))
table(out/'da-profiles.csv',profiles)
table(out/'da-pending.csv',[dict(op=t['operation_id'],kind=t.get('operation',t['kind']),
      scheduled_s=t['arrival_index']/24,api_record=t['operation_id'] in calls) for t in trace if t['operation_id'] in missing])
errors=[]
for x in q+w:
    if x['status']=='error':
        errors.append(dict(id=x['operation_id'],scheduled_s=int(x['scheduled_ns'])/1e9,
             start_s=int(x['api_start_ns'])/1e9,completed_s=int(x['completed_ns'])/1e9,**x['error']))
table(out/'da-errors.csv',errors)
windows=read(b/'evidence/da/windows.json')
d={x['ordinal']:x for x in records(run,'demand',DEMAND)}
resources={r['ns']:r for r in records(run,'resources',RESOURCES)}
minutes=[]
for group in windows.values():
    rec=group['metrics'];lo,hi=[int(rec[k]*1e9) for k in ['start_s','end_s']]
    for kind,raw in [('query',q),('write',w)]:
        planned=[r for r in raw if lo<=int(r['scheduled_ns'])<hi]
        good=[r for r in planned if r['status']=='ok']
        for code in ('error','rejected'):
            rec[kind+'_'+code]=sum(r['status']==code for r in planned)
        rec[kind+'_pending']=round((hi-lo)/1e9*(19.2 if kind=='query' else 4.8))-len(planned)
        if kind=='query':
            rec['avg_blocks']=mean(d[int(r['operation_id'][3:])]['blocks'] for r in good)
    minutes.append(rec)
table(out/'da-windows.csv',minutes)
for r in profiles:
    if r['start']==1200:print(r['operation'],r['cohort'],r['n'],*[round(r[k+'_ns']/1e6,2) for k in ['base','incremental','lock','sync','queue']])
