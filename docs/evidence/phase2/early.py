"""Account for early tail events, without trimming them from any score."""
import csv
import json
from pathlib import Path
import sys
from collections import Counter
from statistics import mean

sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'tools/benchmark'))
from phase2_audit import records, DEMAND, RESOURCES, read_lines
from phase1_audit import latency, table, read


def diagnose(b, names):
    for case in names:
        run = b/'runs'/case
        if not (b/'evidence'/case/'review.json').exists():
            continue
        with (b/'evidence'/case/'maintenance.csv').open(encoding='utf-8-sig') as f:
            first = min(int(x['start']) for x in csv.DictReader(f))
        data = {d['ordinal']:d for d in records(run,'demand',DEMAND)}
        samples = list(records(run,'resources',RESOURCES))
        for kind,threshold in [('queries',750),('writes',400)]:
            rows = [x for x in read_lines(run/(kind+'.jsonl')) if x['status']=='ok']
            for a,z in [(0,1),(1,2),(2,4),(4,10),(10,first/1e9),(first/1e9,float('inf'))]:
                cohort = [x for x in rows if a*1e9 <= int(x['scheduled_ns']) < z*1e9]
                if not cohort:
                    continue
                subset = [x for x in samples if a*1e9 <= x['ns'] < z*1e9]
                slow = [r for r in cohort if latency(r)>threshold*1e6]
                cpu = (subset[-1]['ticks']-subset[0]['ticks'])/1e7 if len(subset)>1 else None
                yield dict(case=case,kind=kind,start=a,until=z if z!=float('inf') else 'end',
                    n=len(cohort),over=len(slow),max_ms=max(map(latency,cohort))/1e6,
                    queue_ms=mean(int(x['api_start_ns'])-int(x['scheduled_ns']) for x in cohort)/1e6,
                    api_ms=mean(int(x['completed_ns'])-int(x['api_start_ns']) for x in cohort)/1e6,
                    cpu_interval_s=cpu,resources_n=len(subset),
                    blocks=mean(data[int(x['operation_id'][3:])]['blocks'] for x in cohort) if kind=='queries' else None,
                    scanned=sum(data[int(x['operation_id'][3:])]['scanned'] for x in cohort) if kind=='queries' else None)


if __name__=='__main__':
    b = Path(sys.argv[1])
    table(Path(sys.argv[2]),list(diagnose(b,read(b/'registration.json')['commands'])))
