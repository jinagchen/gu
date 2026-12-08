import collections
import datetime as dt
import hashlib
import json
import pathlib
import subprocess

ROOT = pathlib.Path(__file__).parent
MIB = 1 << 20
GIB = 1 << 30

def read(path):
    return json.loads(path.read_text(encoding='utf-8'))

def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()

def rows(path):
    return [json.loads(line) for line in path.read_bytes().splitlines()]

def differences(left, right, prefix=''):
    if isinstance(left, dict) and isinstance(right, dict):
        for key in left.keys() | right.keys():
            yield from differences(left.get(key), right.get(key), prefix + '.' + key if prefix else key)
    elif left != right:
        yield prefix

batch = read(ROOT / 'short-batch.json')
prior = pathlib.Path(batch['prior_batch']).parent
pilot = prior / 'pilot-001'
prior_batch = read(prior / 'batch.json')
# The old batch records the outer closure driver; this batch records the competition driver.
prior_runner = pathlib.Path(prior_batch['source']) / 'tools/benchmark/run-performance-closure.py'
competition_runner = pathlib.Path(batch['runner'])
assert digest(prior_runner) == prior_batch['runner_sha256'] == batch['prior_recorded_runner_sha256']
assert digest(competition_runner) == batch['runner_sha256']
assert digest(pilot / 'build-report.json') == prior_batch['runs'][0]['evidence']['build-report.json']['sha256']
assert batch['graph_sha256'] == batch['graph_sha256_after']
assert len(batch['runs']) == 5 and 'end_utc' in batch
baseline = read(ROOT / '03-73mib/effective-config.json')
metadata = {'run_id', 'index.build_id', 'trace.sha256'}
results = []
for entry, limit in zip(batch['runs'], (48, 97, 73, 73, 73)):
    name = entry['run']
    run = ROOT / name
    def load(filename):
        return read(run / filename)
    cfg = load('effective-config.json')
    requested = load('run-config.json')
    diag = load('diagnostics.json')
    c = load('competition.json')
    perf = c['performance']
    io = perf['engine_io']
    maint = perf['maintenance']
    summary = load('summary.json')
    counters = load('counters.json')
    e = load('evaluation.json')
    reg = load('registration.json')
    build = load('build-report.json')
    recover = load('recover.log')
    onjob = load('online-job.json')
    rej = load('recover-job.json')
    env = load('environment.json')
    counts = {kind: collections.Counter(item['status'] for item in rows(run / filename)) for kind,filename in [('query','queries.jsonl'),('write','writes.jsonl')]}
    trace_ids = {item['operation_id'] for item in rows(run / 'trace.jsonl')}
    terminal = rows(run / 'queries.jsonl') + rows(run / 'writes.jsonl')
    assert counts == {'query': {'ok': 1920}, 'write': {'ok': 480}}
    assert len(trace_ids) == len(terminal) == 2400 and trace_ids == {item['operation_id'] for item in terminal}
    assert len(rows(run / 'ground-truth.jsonl')) == 1920 and len(rows(run / 'receipts.jsonl')) == 480
    assert counters['duration_ns'] == '240000000000' and not counters['run_incomplete'] and not counters['requires_review']
    assert all(int(v) == 0 for v in counters['pending_at_cutoff'].values()) and not e['requires_review'] and not e['run_incomplete']
    assert e['verdict'] == c['evaluation_verdict'] == 'pass' and not c['gate_failures']
    assert recover == c['recovery'] and not c['recovery_error']
    ledger = rows(run / 'latest-receipts.jsonl')
    assert len(ledger) == 481 and int(recover['checked_latest_ids']) == 480
    assert recover['latest_sequence'] == ledger[0]['latest_sequence'] == counters['measurement_end_sequence'] == '480'
    assert recover['continued_sequence'] == '481'
    assert entry['limit_mib'] == limit and not reg['formal'] and not reg['fixture_override']
    assert reg['thresholds'] == read(pathlib.Path(batch['registration']))
    for job in (onjob, rej):
        assert job['limit_commit_bytes'] == limit*MIB and job['kernel_peak_job_commit_bytes'] <= limit*MIB
        assert job['exit_code'] == 0 and not job['timed_out']
    assert int(env['job_limit_commit_bytes']) == int(e['resource_evidence']['job_limit_commit_bytes']) == limit*MIB
    assert onjob['kernel_peak_job_commit_bytes'] == int(e['resource_evidence']['kernel_peak_job_commit_bytes'])
    assert env['code_commit_at_configure'] == batch['build_base'] and env['code_dirty_at_configure'] == 'true'
    assert env['engine_options_applied'] and env['input_hashes_verified'] and env['index_manifest_generation'] == '1'
    assert build['source_diskann_sha256'] == batch['graph_sha256'] and build['published'] and pathlib.Path(build['manifest_file']).name == 'manifest-1.json'
    assert build['graph_sha256'] == read(pilot / 'build-report.json')['graph_sha256']
    assert diag['trace_events'] == 2400 and not diag['incomplete_artifacts']
    assert diag['trace_body_sha256'] == read(pilot / 'diagnostics.json')['trace_body_sha256']
    assert cfg['trace']['sha256'] == requested['trace']['sha256'] == digest(run / 'trace.jsonl')
    assert cfg['measurement']['duration_ms'] == '240000' and cfg['measurement']['warmup_ms'] == '0'
    assert cfg['workload']['workers'] == 8 and cfg['workload']['target_ops_per_second'] == 10 and cfg['workload']['seed'] == '20261128'
    assert (cfg['workload']['query_fraction'],cfg['workload']['insert_fraction'],cfg['workload']['upsert_fraction']) == (.8,.1,.1)
    assert cfg['search']['candidate_limit'] == 64 and cfg['engine']['checkpoint_trigger_vectors'] == 96 and cfg['engine']['max_delta_segments'] == 4
    assert cfg['engine']['resources']['background_workspace_bytes'] == str(8*MIB)
    assert (cfg['engine']['io_backend'],cfg['engine']['cache_policy'],cfg['engine']['direct_reads']) == ('windows_iocp','clock',True)
    assert cfg['search']['prefetch_blocks'] == cfg['engine']['max_prefetch_reads'] == entry['prefetch']
    assert cfg['engine']['maintenance_settle_flush'] == (not entry['fixed_checkpoint'])
    diffs = set(differences(baseline,cfg)) - metadata
    if limit != 73:
        assert len(diffs) == 12 and all(key.startswith(('engine.memory.','engine.rebuild_memory.')) for key in diffs)
    elif entry['prefetch'] == 0:
        assert diffs == {'search.prefetch_blocks','engine.max_prefetch_reads'}
    elif not entry['fixed_checkpoint']:
        assert diffs == {'engine.maintenance_settle_flush'}
    else:
        assert not diffs
    for filename, artifact in entry['evidence'].items():
        p = run / filename
        assert p.stat().st_size == artifact['bytes'] and digest(p) == artifact['sha256'], p
    result = {'run': name, 'phase_times': entry['steps'], 'short_reference_status': entry['status'], 'threshold_failures': c['threshold_failures'], 'effective_config_diff_vs_03_excluding_identity': sorted(diffs), 'terminal_counts': counts, 'trace_body_sha256': diag['trace_body_sha256'], 'query_qps': perf['query_qps'], 'recall_at_10': c['recall_at_10'], 'read_p50_ms': perf['read_latency']['p50_ms'], 'read_p99_ms': perf['read_latency']['p99_ms'], 'write_p99_ms': perf['write_latency']['p99_ms'], 'write_amplification': perf['write_amplification'], 'read_write_overlapping_queries': c['read_write_overlapping_queries'], 'engine_io': io, 'logical_write_bytes': sum(int(io[k]) for k in ('wal_bytes_written','checkpoint_bytes_written','merge_bytes_written')), 'confirmed_vector_bytes': perf['confirmed_vector_bytes'], 'checkpoint_count_last_sample': int(diag['minutes'][-1]['last_engine_sample']['checkpoints_completed']), 'merge_count_final': c['merge_count'], 'peak_merge_backlog_bytes': perf['sampled_peak_merge_backlog_bytes'], 'peak_pending_writes': perf['sampled_peak_pending_writes'], 'final_maintenance': maint, 'prefetch_ready_at_demand': int(perf['read_path']['prefetch_ready_at_demand']), 'drain_ms': perf['drain_ms'], 'evaluation_verdict': e['verdict'], 'recovery': recover, 'online_job': onjob, 'recovery_job': rej, 'disk': {stage:load(stage+'-disk.json') for stage in ('convert','online','recover')}}
    results.append(result)

def filelink(name, target):
    return f'[{name}]({target})'

def local(time):
    return dt.datetime.fromisoformat(time).astimezone(dt.timezone(dt.timedelta(hours=8))).strftime('%H:%M:%S')

def percent(a, b):
    return (a/b-1)*100

report = ['# RecallFlow SIFT1M 五轮短测', '', f'2026 年 12 月 7 日北京时间 {local(batch["created_utc"])} 至 {local(batch["end_utc"])}。候选 `{batch["candidate"]}`。五轮串行，每轮独立建立第 1 代索引，在线计时 240 秒，零预热。', '']
report += ['| 轮次 | 读 P99 ms | 写 P99 ms | Recall@10 | 查询 QPS | 写放大 | 73 MiB 参考线 |', '|---|---:|---:|---:|---:|---:|---|']
labels = ['48 MiB 主组','97 MiB 主组','73 MiB 对照','73 MiB 关闭预取','73 MiB 停顿刷盘']
for label, r in zip(labels,results):
    failures = r['threshold_failures']
    verdict = '通过' if not failures else '未达标（' + '、'.join(failures) + '）'
    report.append(f'| {label} | {r["read_p99_ms"]:.3f} | {r["write_p99_ms"]:.3f} | {r["recall_at_10"]:.5%} | {r["query_qps"]:.3f} | {r["write_amplification"]:.2f}× | {verdict} |')
report += ['', 'P99 为从计划到达到完成的端到端时延。每轮 1,920 次查询、240 次插入和 240 次 upsert 均在窗内成功，失败、拒绝、截止待处理均为零。Python 独立精确扫描评分每轮均通过。每轮另启同限 Job，查验 480 个最新值，将序列从 480 续写至 481。48 和 97 MiB 的登记文件仅提供这批短测的参考性能线。', '']
report += ['| 轮次 | 引擎读请求数 | 引擎读 GiB | 逻辑写 MiB（WAL / 检查点 / 合并） | 末次样本检查点 | 最终合并 | 维护失败 | 峰值积压 / 结束积压 B | 预取提交 / 消费 / 需求到达时就绪 |', '|---|---:|---:|---|---:|---:|---:|---:|---:|']
for label,r in zip(labels,results):
    io, m = r['engine_io'],r['final_maintenance']
    write = ' / '.join(f'{int(io[k])/MIB:.3f}' for k in ('wal_bytes_written','checkpoint_bytes_written','merge_bytes_written'))
    report.append(f'| {label} | {int(io["io_reads_submitted"]):,} | {int(io["io_read_bytes_completed"])/GIB:.3f} | {r["logical_write_bytes"]/MIB:.3f}（{write}） | {r["checkpoint_count_last_sample"]} | {r["merge_count_final"]} | {m["maintenance_failures"]} | {r["peak_merge_backlog_bytes"]:,} / {int(m["merge_backlog_bytes"]):,} | {io["prefetch_submitted"]} / {io["prefetch_consumed"]} / {r["prefetch_ready_at_demand"]} |')
a,b,c,d,e = results
report += ['', f'97 MiB 相比 48 MiB，读 P99 下降 {-percent(b["read_p99_ms"],a["read_p99_ms"]):.1f}%，引擎读取字节下降 {-percent(int(b["engine_io"]["io_read_bytes_completed"]),int(a["engine_io"]["io_read_bytes_completed"])):.1f}%。关闭预取相比 73 MiB 对照，读 P99 变化 {percent(d["read_p99_ms"],c["read_p99_ms"]):+.1f}%，读 P50 变化 {percent(d["read_p50_ms"],c["read_p50_ms"]):+.1f}%，读取字节变化 {percent(int(d["engine_io"]["io_read_bytes_completed"]),int(c["engine_io"]["io_read_bytes_completed"])):+.3f}%。对照有 {c["engine_io"]["prefetch_consumed"]} 次预取消费，其中 {c["prefetch_ready_at_demand"]} 次在需求到达时已就绪。顺序单次试验仅能描述这次的差异。', '', f'开启停顿刷盘后，逻辑写放大达到 {e["write_amplification"]:.2f}×（参考上限 128×），是对照的 {e["write_amplification"]/c["write_amplification"]:.1f} 倍。最终合并由 {c["merge_count_final"]} 次升至 {e["merge_count_final"]} 次，峰值积压由 {c["peak_merge_backlog_bytes"]:,} B 降至 {e["peak_merge_backlog_bytes"]:,} B。五轮峰值待写分别为 ' + '、'.join(str(r['peak_pending_writes']) for r in results) + '，排空耗时分别为 ' + '、'.join(f'{r["drain_ms"]:.3f}' for r in results) + ' ms。']
report += ['', '| 轮次 | 在线 / 恢复 Job 峰值 MiB | 恢复打开 s | 转换 / 在线 / 恢复目录峰值 GiB | 在线索引峰值 GiB |', '|---|---:|---:|---:|---:|']
for label,r in zip(labels,results):
    disk=' / '.join(f'{r["disk"][stage]["peak_observed_logical_bytes"]/GIB:.3f}' for stage in ('convert','online','recover'))
    report.append(f'| {label} | {r["online_job"]["kernel_peak_job_commit_bytes"]/MIB:.2f} / {r["recovery_job"]["kernel_peak_job_commit_bytes"]/MIB:.2f} | {int(r["recovery"]["open_ns"])/1e9:.3f} | {disk} | {r["disk"]["online"]["peak_observed_index_logical_bytes"]/GIB:.3f} |')
report += ['', f'D 盘可用空间从 {batch["start_free_bytes"]/GIB:.2f} GiB 降至 {batch["end_free_bytes"]/GIB:.2f} GiB，卷上净变化 {(batch["start_free_bytes"]-batch["end_free_bytes"])/GIB:.2f} GiB。目录峰值为 Job 期间采样的文件逻辑长度，含各自复制的输入，不含目录外共享的原始 DiskANN 图。引擎读写计数采用引擎口径。', '', '共同参数为 8 workers、10 ops/s、80:20、种子 20261128、IOCP/CLOCK、候选 64、96 条检查点、段阈值 4 和 8 MiB 后台工作区。与第 3 轮比较，第 4 轮仅变更两处对应预取的配置字段，第 5 轮仅变更 `engine.maintenance_settle_flush`。第 1、2 轮的实际配置差异仅为引擎内存和重建内存。', '', f'五轮轨迹去掉 `run_id` 后的正文 SHA-256 均为 `{c["trace_body_sha256"]}`，与 12 月 6 日 pilot 相同。只读共享图 SHA-256 `{batch["graph_sha256"]}` 与 pilot 报告一致，批前批后哈希一致。五份转换报告的原生图哈希也与 pilot 相同。', '', f'12 月 6 日基准提交为 `{batch["build_base"]}`，构建目录的 `src/engine/engine.cpp` 和 `tests/index/maintenance-test.cpp` 两处工作树改动已包含在候选中，构建目录对候选提交的跟踪文件差异为空。三个 Release 程序的哈希与可信清单一致。批处理调用候选树里的 `run-competition.py` 的 `setup`、`launch` 和 `finish`，另调用原诊断脚本。12 月 6 日清单的 `runner_sha256` 由 `run-performance-closure.py` 第 177 行对自身取 SHA-256，实算为 `{batch["prior_recorded_runner_sha256"]}`。本批 `runner_sha256` 记录的是 `run-competition.py`，实算为 `{batch["runner_sha256"]}`。两个字段对应不同脚本文件，均与各自记录一致。候选树与归档后的当前 main 使用同一份驱动。首次批脚本因 Python 用 GBK 读取 UTF-8 清单退出，改用 UTF-8 模式后开始第 1 轮。该次退出发生在创建轮次前，留在批次日志中。', '', '[批次清单与逐文件哈希](short-batch.json) · [复核数据](verification.json) · [运行日志](short-batch.log) · [批次执行脚本](run-short-batch.py)', '', '| 轮次 | 有效配置 | 综合结果 | 独立评分 | 恢复 | Job | 诊断 |', '|---|---|---|---|---|---|---|']
for label,r in zip(labels,results):
    name = r['run']
    links = [filelink(text,f'{name}/{p}') for text,p in [('配置','effective-config.json'),('结果','competition.json'),('评分','evaluation.json'),('恢复','recover.log'),('在线','online-job.json'),('重启','recover-job.json'),('诊断','diagnostics.json')]]
    report.append(f'| {label} | '+ ' | '.join(links[:4] + [' / '.join(links[4:6]),links[6]]) +' |')
(ROOT / 'verification.json').write_text(json.dumps(results,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
(ROOT / 'report.md').write_text('\n'.join(report)+'\n',encoding='utf-8')
for r in results:
    print(r['run'],r['short_reference_status'],r['read_p99_ms'],r['write_p99_ms'],r['write_amplification'],r['merge_count_final'],r['threshold_failures'])