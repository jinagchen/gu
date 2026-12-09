# RecallFlow 发布候选与实测结果（2026 年 12 月 8 日）

发布候选为 `072ca1989aa625b4412bec986c7156883c9589f4`。已在本机 Windows 的 `D:/recallflow-rc-20261208/src` 独立检出该提交。检出后的 Git 树为 `cb2f47566df3dd24ff3a84074c59e564d4cc2854`，工作区干净，测试轨迹 `evaluation/examples/stage3-b/trace.jsonl` 在索引与工作区中均为 LF。

## 12 月 9 日本机复验

`072ca19` 的 Release 回归一次通过（22/22）。Debug 首轮通过 20/22，`benchmark_mixed` 和 `maintenance` 失败；使用同一提交在新目录复建后，Debug 回归通过 22/22。离线包从随包源码构建服务，只从随包 wheel 安装 Python 依赖，HTTP 和 LangChain 演示通过；插入并更新后，服务重启读回同一版本，随后续写成功。

候选版另按原登记配置完成一轮 73 MiB、30 分钟 SIFT1M 混合负载。14,400 次查询和 3,600 次写入均成功，独立 Recall@10 为 96.9465%，窗口内查询吞吐为 8.000 QPS，读 / 写 P99 为 102.943 / 17.045 ms。完成 32 次合并，零维护失败、零拒绝；在同一限额下重启，核对 3,597 个最新 ID 并续写至序号 3601。[正式判定](evidence/release-candidate/20261209/competition.json) · [在线 Job](evidence/release-candidate/20261209/online-job.json) · [恢复 Job](evidence/release-candidate/20261209/recover-job.json) · [恢复日志](evidence/release-candidate/20261209/recover.log)

本机完整工件与复验报告在 `D:/recallflow-rc-20261208/reproduction-20261209-145505/`，Debug 复测日志在同级 `debug-retry-155637/`。下表为此前在各自候选上完成的实验。[本机复测命令](performance-closure-plan.md#5-本机复测命令) · [73 MiB 主组门槛](evidence/stage8-formal/sift1m-15-thresholds.json)

## 报告用实测结果

SIFT1M 使用 100 万条初始向量，各完整轮计时 30 分钟。WildChat 使用 4,096 条初始记忆，各档计时 16 秒。两组的 MiB 数均指在线与重启恢复的 Windows Job 提交内存限额。QPS 只计测量窗口内完成的查询，ops/s 表示查询与写入合计的计划到达速率。多轮数据给出各轮实测范围。

| 实验 | 受测版本 | 轮次与判定 | Recall@10 | 查询 QPS | 同限恢复或性能观察 | 证据 |
| --- | --- | --- | ---: | ---: | --- | --- |
| SIFT1M · 73 MiB 主组 | `190615a` 加维护补丁，后提交为 `1203f21` | 3/3 通过 | 96.855%–97.003% | 8.000 | 每轮核对 3,597 个 ID，续写至 3601，维护失败 0 次 | [三轮记录与源码对应关系](evidence/stage8-formal/20261206/README.md) |
| SIFT1M · 48 MiB 原批次 | `1203f21` | 2/3 通过 | 96.785% | 8.000 | 三轮均恢复成功。第 2 轮合并目录移动失败 1 次，未达零维护失败门槛 | [三轮记录](evidence/stage8-formal/20261207-memory-formal/README.md) · [失败诊断](evidence/stage8-formal/20261207-memory-formal/48mib-formal-002/failure-diagnosis.md) |
| SIFT1M · 48 MiB 复测 | `704ce65` | 3/3 通过 | 96.785% | 8.000 | 每轮核对 3,597 个 ID，续写至 3601，维护失败 0 次 | [三轮复测](evidence/stage8-formal/20261208-memory-formal-48-retest/README.md) |
| SIFT1M · 97 MiB | `1203f21` | 3 个完整轮通过，另有 1 次中止 | 96.785% | 7.999–8.000 | 第 3 轮首次在约 242 秒中止。补测跑满 30 分钟，核对 3,597 个 ID 并续写至 3601 | [原批次](evidence/stage8-formal/20261207-memory-formal/README.md) · [补测](evidence/stage8-formal/20261208-memory-formal-97-retry/README.md) |
| WildChat · 48 MiB · 10 ops/s | `74ae665`¹ | 1 轮短测，评分与恢复通过 | 100% | 8.00 | 窗口结束时 0 个查询等待进入 API，恢复核对 32 个 ID | [10 档](evidence/wildchat/20261208-rate-comparison/10-ops/competition.json) |
| WildChat · 48 MiB · 20 ops/s | `74ae665`¹ | 1 轮短测，评分与恢复通过 | 100% | 15.56 | 0 个等待进入 API，另有 7 个正在执行，恢复核对 64 个 ID | [20 档](evidence/wildchat/20261208-rate-comparison/20-ops/competition.json) |
| WildChat · 48 MiB · 30 ops/s | `74ae665`¹ | 1 轮短测，评分与恢复通过 | 100% | 21.31 | 35 个等待进入 API，恢复核对 96 个 ID | [30 档](evidence/wildchat/20261208-rate-comparison/30-ops/competition.json) |
| WildChat · 48 MiB · 40 ops/s | `74ae665`¹ | 1 轮短测，评分与恢复通过 | 100% | 24.56 | 111 个等待进入 API，恢复核对 128 个 ID | [40 档基线](evidence/wildchat/20261208-subset-4096/README.md) |

SIFT1M 各完整轮均完成 14,400 次查询和 3,600 次写入。73 MiB 主组各轮读 P99 为 100.17–116.99 ms，写 P99 为 17.05–17.29 ms。48 MiB 复测沿用原门槛，三轮均未再次观察到目录移动失败，原失败的 Win32 错误码仍未知。[73 MiB 逐轮指标](real-data-acceptance.md#12-月-6-日正式动态主组) · [48 MiB 诊断与复测](evidence/stage8-formal/20261208-memory-formal-48-retest/README.md)

¹ WildChat 四档使用 `74ae665` 的运行入口和 `704ce65` 构建的 Release 程序，二进制 SHA-256 已核对。四次短测中所有请求最终成功。表中的等待数取自各轮第 16 秒截点，反映这四次运行的排队情况。已筛选出用于编码 50 万条初始向量的语料，全量编码与比例限额长测仍待执行。[二进制来源](evidence/wildchat/20261208-subset-4096/binary-provenance.json) · [四档排队与恢复记录](evidence/wildchat/20261208-rate-comparison/README.md) · [语料盘点](evidence/wildchat/20261208-subset-4096/inventory-selection.json)
