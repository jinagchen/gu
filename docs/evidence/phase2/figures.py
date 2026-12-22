"""Render measured windows only. Empty and unmeasured periods are never interpolated."""
import csv
from pathlib import Path
import sys
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

plt.rcParams.update({'font.family':'Microsoft YaHei','axes.spines.top':False,
                     'axes.spines.right':False,'axes.unicode_minus':False,'font.size':10})


def load(folder,name):
    with (folder/(name+'.csv')).open(encoding='utf-8-sig',newline='') as stream:
        return list(csv.DictReader(stream))


def plot(folder, group, names, title, panels):
    results = {r['name']:r for r in load(folder,'results') if r['name'] in names}
    if not results:
        return
    minutes = load(folder,'minutes')
    fig,axes = plt.subplots(3,2,figsize=(13,10))
    fig.subplots_adjust(left=.09,right=.97,top=.82,bottom=.11,wspace=.27,hspace=.41)
    fig.text(.09,.948,title,fontsize=18,weight='bold',color='#152f43')
    fig.text(.09,.91,'SIFT1M   /   73 MiB   /   8 worker   /   24 ops/s   /   80:10:10',color='#42637a')
    for i,(name,r) in enumerate(results.items()):
        group_rows = [x for x in minutes if x['case']==name]
        color = ('#006a72','#2693ac','#7cc6cd')[i//2%3] if 'a' in name else ('#be4228','#df8243','#efb86a')[i//2%3]
        x = np.array([float(y['end_s'])/60 for y in group_rows])
        for ax,(key,label,limit) in zip(axes.flat,panels):
            y = [float(row[key]) if row[key] else np.nan for row in group_rows]
            legend = f"{name.upper()}  查 {r['queries']} / 写 {r['acks']}，排空 {float(r['drain_ms'])/1000:.2f}s"
            ax.plot(x,y,'o-',ms=3.5,lw=1.65,color=color,label=legend)
            if r['first_exceed_s']:
                ax.axvline(float(r['first_exceed_s'])/60,lw=1,ls='-.',color=color)
            if r['first_bad_s']:
                ax.axvline(float(r['first_bad_s'])/60,lw=1,ls=':',color=color)
            if not i:
                if limit is not None:
                    ax.axhline(limit,ls='--',color='#768492',lw=1)
                ax.set_title(label,loc='left',fontsize=11,weight='bold')
                ax.grid(axis='y',alpha=.2)
                ax.set_xlim(0,float(r['seconds'])/60+.15)
                ax.tick_params(colors='#42637a')
    axes.flat[0].legend(loc='upper left',bbox_to_anchor=(.085,.898),bbox_transform=fig.transFigure,
                        ncol=3 if len(results)>2 else 2,frameon=False,fontsize=9)
    fig.text(.09,.033,'横轴：窗口结束分钟。延迟按计划到达分组；点划竖线为首次异常，点线为首次失败，横虚线为门槛。空值断线。逐分钟样本数见 minutes.csv。',fontsize=9)
    fig.savefig(folder.parent/(group+'.png'),dpi=155)
    plt.close(fig)


def mechanism(folder):
    path = folder/'profiles.csv'
    if not path.is_file():
        return
    rows = load(folder,'profiles')
    if not all(any(x['case']==case for x in rows) for case in ['da','db']):
        return
    fig, axes = plt.subplots(2,2,figsize=(13,8))
    fig.subplots_adjust(left=.08,right=.97,top=.81,bottom=.13,wspace=.25,hspace=.39)
    fig.text(.08,.945,'末 600 秒  /  同一批请求的耗时拆解',fontsize=18,weight='bold',color='#152f43')
    fig.text(.08,.90,'14 MiB  ·  DA 原图与 DB 紧凑读  ·  详细诊断，单位 ms  ·  各阶段独立列示',color='#42637a')
    fields = {'query': [('queue','排队'),('lock','等锁'),('base','基段'),('incremental','增量'),
                        ('refine','精排'),('delta','活动层'),('versions','版本')],
              'write': [('queue','排队'),('admission','准入'),('lock','等锁'),('append','追加'),
                        ('sync','同步'),('publish','发布')]}
    for i,(op,items) in enumerate(fields.items()):
        x = np.arange(len(items))
        for j,cohort in enumerate(['all','slow']):
            ax = axes[i,j]
            for case,offset,color in [('da',-.19,'#006a72'),('db',.19,'#be4228')]:
                r, = [r for r in rows if r['case']==case and r['operation']==op and
                      r['cohort']==cohort and int(r['start'])==1200 and int(r['end'])==1800]
                values = [float(r[k+'_ns'])/1e6 for k,_ in items]
                bars = ax.bar(x+offset,values,width=.36,color=color,label=f"{case.upper()}  n={r['n']}")
                ax.bar_label(bars,labels=[f'{v:.2f}' if v>=.01 else '<.01' for v in values],fontsize=7,padding=2)
            ax.set_xticks(x,labels=[label for _,label in items])
            ax.margins(y=.27)
            ax.legend(loc='upper right',ncol=2,fontsize=8,frameon=False)
            ax.set_title(('查询','写入')[i]+'  /  '+('全部成功','端到端最慢 1%')[j],loc='left',weight='bold')
    fig.text(.08,.045,'按计划到达分窗，最慢组取各臂成功样本按端到端延迟排序的前 ceil(n/100) 条。Dispatch 已含在遍历中。图中为均值，未做分位数相减。',fontsize=9)
    fig.savefig(folder.parent/'mechanism.png',dpi=155)
    plt.close(fig)


if __name__ == '__main__':
    root = Path(sys.argv[1])
    mechanism(root)
    latency = [('query_e2e_p99_ms','查询 P99（ms）',750),('write_e2e_p99_ms','写入 P99（ms）',400),
               ('query_rejected','查询拒绝（次）',None),('write_rejected','写入拒绝（次）',None),
               ('avg_blocks','成功查询平均逻辑需求块',None),('coverage','扫描覆盖率（0–1）',None)]
    capacity = [('write_cumulative_ok','窗口累计完成写入',None),('checkpoint_sequence','检查点序号',None),
                ('compactions_completed','完成合并（次）',None),('peak_merge_backlog_bytes','采样未落段峰值（B）',71680),
                ('threads','成功 API 实占线程',8),('L','投影线程需求 L',8)]
    for names,label,title in [('sa1 sb1 sa2 sb2 sa3 sb3','short','240 秒筛查'),('a0 b0','screen','30 分钟单轮'),
                              ('da db','detail','详细诊断'),('a1 b1 a2 b2 a3 b3','stable','独立复验'),('xa xb','sensitivity','16 MiB 条件复核')]:
        plot(root,label,names.split(),title+'  /  延迟、拒绝与读取',latency)
        plot(root,label+'-capacity',names.split(),title+'  /  写入进度与服务成本',capacity)
