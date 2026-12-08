# RecallFlow SIFT1M 五轮短测

2026 年 12 月 7 日北京时间 14:18:35 至 14:42:47。候选 `1203f21eeb94f73c944bca4d4a8867d346db8e93`。五轮串行，每轮独立建立第 1 代索引，在线计时 240 秒，零预热。

| 轮次 | 读 P99 ms | 写 P99 ms | Recall@10 | 查询 QPS | 写放大 | 73 MiB 参考线 |
|---|---:|---:|---:|---:|---:|---|
| 48 MiB 主组 | 86.959 | 16.869 | 96.82813% | 8.000 | 15.71× | 通过 |
| 97 MiB 主组 | 72.905 | 16.824 | 96.82813% | 8.000 | 15.71× | 通过 |
| 73 MiB 对照 | 86.211 | 17.113 | 96.82813% | 8.000 | 15.71× | 通过 |
| 73 MiB 关闭预取 | 80.187 | 16.866 | 96.82813% | 8.000 | 15.71× | 通过 |
| 73 MiB 停顿刷盘 | 118.724 | 17.812 | 96.82813% | 8.000 | 600.23× | 未达标（write_amplification_max） |

P99 为从计划到达到完成的端到端时延。每轮 1,920 次查询、240 次插入和 240 次 upsert 均在窗内成功，失败、拒绝、截止待处理均为零。Python 独立精确扫描评分每轮均通过。每轮另启同限 Job，查验 480 个最新值，将序列从 480 续写至 481。48 和 97 MiB 的登记文件仅提供这批短测的参考性能线。

| 轮次 | 引擎读请求数 | 引擎读 GiB | 逻辑写 MiB（WAL / 检查点 / 合并） | 末次样本检查点 | 最终合并 | 维护失败 | 峰值积压 / 结束积压 B | 预取提交 / 消费 / 需求到达时就绪 |
|---|---:|---:|---|---:|---:|---:|---:|---:|
| 48 MiB 主组 | 2,944,310 | 11.232 | 3.683（0.267 / 1.898 / 1.517） | 5 | 2 | 0 | 53,760 / 0 | 65 / 65 / 1 |
| 97 MiB 主组 | 2,750,566 | 10.493 | 3.683（0.267 / 1.898 / 1.517） | 5 | 2 | 0 | 53,760 / 0 | 69 / 69 / 5 |
| 73 MiB 对照 | 2,871,849 | 10.955 | 3.683（0.267 / 1.898 / 1.517） | 5 | 2 | 0 | 53,760 / 0 | 65 / 65 / 14 |
| 73 MiB 关闭预取 | 2,871,917 | 10.955 | 3.683（0.267 / 1.898 / 1.517） | 5 | 2 | 0 | 53,760 / 0 | 0 / 0 / 0 |
| 73 MiB 停顿刷盘 | 2,969,650 | 11.328 | 140.680（0.267 / 3.868 / 136.544） | 430 | 426 | 0 | 6,160 / 0 | 8424 / 8424 / 1582 |

97 MiB 相比 48 MiB，读 P99 下降 16.2%，引擎读取字节下降 6.6%。关闭预取相比 73 MiB 对照，读 P99 变化 -7.0%，读 P50 变化 +7.9%，读取字节变化 +0.002%。对照有 65 次预取消费，其中 14 次在需求到达时已就绪。顺序单次试验仅能描述这次的差异。

开启停顿刷盘后，逻辑写放大达到 600.23×（参考上限 128×），是对照的 38.2 倍。最终合并由 2 次升至 426 次，峰值积压由 53,760 B 降至 6,160 B。五轮峰值待写分别为 1、1、1、1、1，排空耗时分别为 22.071、3.560、14.421、3.369、6.291 ms。

| 轮次 | 在线 / 恢复 Job 峰值 MiB | 恢复打开 s | 转换 / 在线 / 恢复目录峰值 GiB | 在线索引峰值 GiB |
|---|---:|---:|---:|---:|
| 48 MiB 主组 | 17.66 / 9.95 | 3.047 | 4.336 / 4.343 / 4.344 | 3.847 |
| 97 MiB 主组 | 25.62 / 15.73 | 2.859 | 4.336 / 4.343 / 4.344 | 3.847 |
| 73 MiB 对照 | 22.17 / 12.91 | 2.854 | 4.336 / 4.343 / 4.344 | 3.847 |
| 73 MiB 关闭预取 | 22.30 / 12.96 | 3.053 | 4.336 / 4.343 / 4.344 | 3.847 |
| 73 MiB 停顿刷盘 | 23.24 / 13.46 | 3.097 | 4.336 / 4.345 / 4.346 | 3.849 |

D 盘可用空间从 172.16 GiB 降至 150.43 GiB，卷上净变化 21.73 GiB。目录峰值为 Job 期间采样的文件逻辑长度，含各自复制的输入，不含目录外共享的原始 DiskANN 图。引擎读写计数采用引擎口径。

共同参数为 8 workers、10 ops/s、80:20、种子 20261128、IOCP/CLOCK、候选 64、96 条检查点、段阈值 4 和 8 MiB 后台工作区。与第 3 轮比较，第 4 轮仅变更两处对应预取的配置字段，第 5 轮仅变更 `engine.maintenance_settle_flush`。第 1、2 轮的实际配置差异仅为引擎内存和重建内存。

五轮轨迹去掉 `run_id` 后的正文 SHA-256 均为 `6b44a424ad30c1d7e76a95e13d64b9ec1bc18fc4b52ca2d301540bccb646b5ef`，与 12 月 6 日 pilot 相同。只读共享图 SHA-256 `dd1de14116483d8807cf6a923c10831a13e5e1d11ccf745e1652b0e29580f870` 与 pilot 报告一致，批前批后哈希一致。五份转换报告的原生图哈希也与 pilot 相同。

12 月 6 日基准提交为 `190615aed9b1ff00e09d341f6aa076a03b848911`，构建目录的 `src/engine/engine.cpp` 和 `tests/index/maintenance-test.cpp` 两处工作树改动已包含在候选中，构建目录对候选提交的跟踪文件差异为空。三个 Release 程序的哈希与可信清单一致。批处理调用候选树里的 `run-competition.py` 的 `setup`、`launch` 和 `finish`，另调用原诊断脚本。12 月 6 日清单的 `runner_sha256` 由 `run-performance-closure.py` 第 177 行对自身取 SHA-256，实算为 `da3c786ebdde7bd4be585c63a6b6f0453590312b59cc3151f7ddb26d33100454`。本批 `runner_sha256` 记录的是 `run-competition.py`，实算为 `10668fc92f667e6d2cd1f8deedc398d43c20ae5a32e9c485ea5cd1fe24b9bcb3`。两个字段对应不同脚本文件，均与各自记录一致。候选树与归档后的当前 main 使用同一份驱动。首次批脚本因 Python 用 GBK 读取 UTF-8 清单退出，改用 UTF-8 模式后开始第 1 轮。该次退出发生在创建轮次前，留在批次日志中。

[批次清单与逐文件哈希](batch.json) · [复核数据](verification.json) · [运行日志](short-batch.log) · [批次执行脚本](run-short-batch.py)

| 轮次 | 有效配置 | 综合结果 | 独立评分 | 恢复 | Job | 诊断 |
|---|---|---|---|---|---|---|
| 48 MiB 主组 | [配置](01-48mib/effective-config.json) | [结果](01-48mib/competition.json) | [评分](01-48mib/evaluation-summary.json) | [恢复](01-48mib/recover.log) | [在线](01-48mib/online-job.json) / [重启](01-48mib/recover-job.json) | [诊断](01-48mib/diagnostics.json) |
| 97 MiB 主组 | [配置](02-97mib/effective-config.json) | [结果](02-97mib/competition.json) | [评分](02-97mib/evaluation-summary.json) | [恢复](02-97mib/recover.log) | [在线](02-97mib/online-job.json) / [重启](02-97mib/recover-job.json) | [诊断](02-97mib/diagnostics.json) |
| 73 MiB 对照 | [配置](03-73mib/effective-config.json) | [结果](03-73mib/competition.json) | [评分](03-73mib/evaluation-summary.json) | [恢复](03-73mib/recover.log) | [在线](03-73mib/online-job.json) / [重启](03-73mib/recover-job.json) | [诊断](03-73mib/diagnostics.json) |
| 73 MiB 关闭预取 | [配置](04-73mib-prefetch0/effective-config.json) | [结果](04-73mib-prefetch0/competition.json) | [评分](04-73mib-prefetch0/evaluation-summary.json) | [恢复](04-73mib-prefetch0/recover.log) | [在线](04-73mib-prefetch0/online-job.json) / [重启](04-73mib-prefetch0/recover-job.json) | [诊断](04-73mib-prefetch0/diagnostics.json) |
| 73 MiB 停顿刷盘 | [配置](05-73mib-settle-flush/effective-config.json) | [结果](05-73mib-settle-flush/competition.json) | [评分](05-73mib-settle-flush/evaluation-summary.json) | [恢复](05-73mib-settle-flush/recover.log) | [在线](05-73mib-settle-flush/online-job.json) / [重启](05-73mib-settle-flush/recover-job.json) | [诊断](05-73mib-settle-flush/diagnostics.json) |

归档范围：逐轮配置、结果、评分摘要、Job、诊断和恢复。完整原始轨迹、查询、写入、收据、真值、评分和索引在 `D:/recallflow-sift-short-20261207/batch-141643369/`。`evaluation-summary.json` 为派生摘要，原报告哈希见 `source_sha256`。批次清单的用户路径按既有归档约定处理。原清单 SHA-256 为 `21a49d922a665705b702b5ecce8c225e61bed8b65368ce0ac1688849ef311a93`。
