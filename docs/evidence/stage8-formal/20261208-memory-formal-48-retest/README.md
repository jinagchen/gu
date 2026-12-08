# SIFT1M 48 MiB 正式复测（2026-12-08）

候选 `704ce65b7b93675afa783216fe7afd39c35ae4ed`。沿用 12 月 7 日的 [48 MiB 预登记条件](../20261207-memory-formal/sift1m-10-thresholds.json)，复测前锁定[同一套门槛和新候选](sift1m-10-thresholds.json)。每轮独立转换第 1 代索引，使用同一份 SIFT1M 数据和原始 DiskANN 图，跑满 1,800 秒后独立评分并在 48 MiB Job 内重启恢复。运行前逐轮对比配置和轨迹正文，排除 `run_id`、构建 ID 及受运行 ID 影响的完整轨迹哈希。北京时间 10:30:29 至 12:08:41。

原始工件在 `D:/recallflow-merge-diagnostics-20261208/48mib-formal-retest/`。原始批次清单的 SHA-256 为 `83cd8584d8f1dccfc3c6c4df8feaaa6cc92d564a46f06e9eb54f22bf00400306`。归档[批次清单](batch.json)记录候选、Release 程序、原始图、数据、驱动与逐轮证据的哈希，完整请求日志、采样、逐查询评分和索引留在 D 盘。

## 目录移动失败的排查

[原失败轮](../20261207-memory-formal/48mib-formal-002/failure-diagnosis.md)首次在 671.9788522 秒采样到维护失败计数变为 1，上一采样为 671.8709966 秒。当时采样中的查询视图为第 25 代，检查点序列 1344，有 5 个活动磁盘段，完成 14 次检查点与 10 次合并。该版本在 `MoveFileExW` 返回失败后立即读取 `GetLastError()`，但上报只保留错误消息。历史 Win32 错误码及触发原因仍未知。在这次失败对应的北京时间约 16:29:41 前后各 30 秒内，未找到 Windows System 事件。

诊断版本把最近一次维护失败的系统错误码同失败次数、消息一起保留。在 `samples.jsonl` 可按计数变化定位最近一次系统错误码，`summary.json` 和综合结果保留最后一条消息及错误码。合并发布与后续调度仍由原机制处理。

定向注入覆盖 `ERROR_SHARING_VIOLATION`（32）和 `ERROR_ACCESS_DENIED`（5）。65 项检查通过，覆盖原 `CURRENT` 与活动段保留、检查点和合并计数一致性、持久化的 WAL 尾部及版本和内容保留。32 的用例解除注入后验证同进程合并且保留此前错误，5 的用例从尚未合并的状态重启。两组都继续写入并完成检查点。[注入记录](merge-rename-test.log)

第一版采样输出与 EVAL-1.1 的数字格式不兼容，混合负载集成测试发现后已纠正。修正后的 `benchmark_runner`、`benchmark_cli`、`benchmark_mixed` 通过，维护测试通过。[集成复验](targeted-ctest-retry.log)

## 正式结果

| 跑次 | 判定 | Recall@10 | 查询 QPS | 读 / 写 P99 (ms) | 写放大 | 合并 | 读写重叠查询 | 维护失败 | 同限恢复 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| [48mib-formal-001-retest](48mib-formal-001-retest/competition.json) | 通过 | 96.78472% | 8.000 | 129.027 / 22.479 | 47.00× | 32 | 133 | 0 | 3597 个 ID，续写至 3601 |
| [48mib-formal-002-retest](48mib-formal-002-retest/competition.json) | 通过 | 96.78472% | 8.000 | 132.780 / 30.293 | 47.00× | 32 | 145 | 0 | 3597 个 ID，续写至 3601 |
| [48mib-formal-003-retest](48mib-formal-003-retest/competition.json) | 通过 | 96.78472% | 8.000 | 122.358 / 17.930 | 47.00× | 32 | 98 | 0 | 3597 个 ID，续写至 3601 |

| 跑次 | 在线 / 恢复 Job 峰值 | 预登记门槛 |
| --- | ---: | --- |
| 48mib-formal-001-retest | 22.39 / 9.92 MiB | [通过](48mib-formal-001-retest/formal-gates.json) |
| 48mib-formal-002-retest | 21.89 / 9.93 MiB | [通过](48mib-formal-002-retest/formal-gates.json) |
| 48mib-formal-003-retest | 21.52 / 9.91 MiB | [通过](48mib-formal-003-retest/formal-gates.json) |

新候选三轮均达到 48 MiB 原登记条件，未观察到历史目录移动失败。历史候选的 48 MiB 维持两过一败，73 MiB 与 97 MiB 各三轮通过。
