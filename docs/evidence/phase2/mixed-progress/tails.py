from audit import *

def tails(a):
    data=[]
    for row in a:
        if row['version'] not in ('fix01','base') or not row['run'][-2:].isdigit():continue
        p=P(row['path']);q,w,s=[rows(p,n) for n in ('queries','writes','samples')]
        for kind,z in [('q',q),('w',w)]:
            ts=lambda x,k:int(x[k+'_ns'])/1e6
            end=lambda x:ts(x,'completed')-ts(x,'scheduled')
            queue=lambda x:ts(x,'api_start')-ts(x,'scheduled')
            api=lambda x:ts(x,'completed')-ts(x,'api_start')
            tail=sorted(z,key=end,reverse=True)[:math.ceil(len(z)*.01)]
            avg=lambda f,z:round(statistics.mean(map(f,z)),3)
            data.append(dict(run=row['run'],version=row['version'],case=row['case'],mode=row['mode'],kind=kind,
                mean_api=avg(api,z),mean_queue=avg(queue,z),n=len(tail),tail_mean=avg(end,tail),tail_queue=avg(queue,tail),tail_api=avg(api,tail),
                ids=':'.join(x['operation_id'] for x in tail),tail_times=':'.join(str(round(ts(x,'scheduled'),1)) for x in tail),
                final_second_queue=avg(queue,[x for x in z if ts(x,'scheduled')>=7000]),final_second_api=avg(api,[x for x in z if ts(x,'scheduled')>=7000]),
                mean_stats=avg(lambda x:int(x['engine']['stats_collection_ns'])/1e6,s),max_stage=max(int(x['engine']['last_merge_stage_ns']) for x in s)/1e6,
                **{k:row[k] for k in ['cp_sample','merge_sample','gen_end','merge_bytes','drain_ms']}))
    return data
