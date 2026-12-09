# 真实数据验收与复现

2026 年 12 月 6 日已完成 SIFT1M 73 MiB 动态主组三次 30 分钟正式重复及同限恢复。各批次的提交、配置和判定分别记录。

2026 年 12 月 8 日已在当前 Windows 本机完成 WildChat 4,096 条演练、SIFT1M 48 MiB 正式复测和 97 MiB 第三轮补测。后续复测和发布候选版的离线复验均在本机执行。[本机复测命令](performance-closure-plan.md#5-本机复测命令)

12 月 8 日登记的发布候选 `072ca19` 已于 12 月 9 日完成本机复验，包括构建、回归、离线演示和 73 MiB SIFT1M 正式跑次及同限恢复。复验结果和各档历史数据见[发布候选与实测结果表](release-candidate-20261208.md)。

[12 月 8 日 WildChat 4,096 条本机演练](#12-月-8-日-wildchat-4096-条本机演练) | [12 月 8 日 48 MiB 正式复测](#12-月-8-日-48-mib-正式复测) | [12 月 8 日 97 MiB 第三轮补测](#12-月-8-日-97-mib-第三轮补测) | [12 月 7 日两侧内存正式动态实验](#12-月-7-日两侧内存正式动态实验) | [12 月 7 日内存与读写消融短测](#12-月-7-日内存与读写消融短测) | [12 月 6 日正式动态主组](#12-月-6-日正式动态主组) | [11 月 30 日正式验收进度](#11-月-30-日正式验收进度) | [11 月 29 日真实数据补验](#11-月-29-日真实数据补验)

## 12 月 8 日 WildChat 4,096 条本机演练

固定 WildChat-1M 和 BGE 快照，编码 4,096 条初始向量、128 条保留查询和 128 条写入向量。48 MiB 诊断档通过首建和独立评分，512 次查询全部成功，Recall@10 为 100%。64 次插入、64 次更新全部确认。同限重启核对全部 128 个最新值和版本，续写序号为 129。在线和恢复 Job 提交峰值分别为 17.04 MiB 和 5.15 MiB。该结果登记为真实 Agent 子集演练。[本轮报告与证据](evidence/wildchat/20261208-subset-4096/README.md)

同日沿用原二进制与输入，对照 10、20、30 ops/s 和原 40 ops/s 基线。四档各测量一次 16 秒，Recall@10 均为 100%，全部请求最终成功并通过同限恢复。测量窗口结束时，四档尚未进入 API 的查询分别为 0、0、35、111 次。这些短测记录子集在各速率下的完成量和排队情况。Agent 比例档及持续负载另行验收。[速率对照报告与校验清单](evidence/wildchat/20261208-rate-comparison/README.md)

## 12 月 8 日 48 MiB 正式复测

诊断候选 `704ce65b7b93675afa783216fe7afd39c35ae4ed` 在原 SIFT1M 数据、原始 DiskANN 图和原门槛下完成三轮 1,800 秒正式动态测试。三轮均通过，Recall@10 为 96.78472%，查询吞吐为 8 QPS，各完成 32 次合并，维护失败均为 0。同限恢复每轮核对 3,597 个最新 ID 并续写至 3601。

本次代码改动补齐原始系统错误码上报。注入验证了目录移动失败后原代次和已确认写入的完整性，以及后续合并和重启恢复。历史失败的 Win32 根因仍未知。原候选 `1203f21` 的 48 MiB 判定为两过一败，两档三轮通过的 73 MiB 和 97 MiB 记录也属于原候选。[复测归档与排查记录](evidence/stage8-formal/20261208-memory-formal-48-retest/README.md)

## 12 月 8 日 97 MiB 第三轮补测

沿用 12 月 7 日预登记门槛、候选 `1203f21eeb94f73c944bca4d4a8867d346db8e93`、原始 DiskANN 图和一致的 18,000 条事件轨迹，重建独立起始索引并完成 1,800 秒计时。97 MiB 档三次完整正式重复均通过，48 MiB 档为两次通过、一次因维护失败未通过。73 MiB 档此前三次正式重复均通过。

| 跑次 | Recall@10 | 查询 QPS | 读 / 写 P99 (ms) | 写放大 | 维护失败 | 正式判定 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| [97 MiB #3 补测](evidence/stage8-formal/20261208-memory-formal-97-retry/97mib-formal-003-retry/competition.json) | 96.78472% | 8.000 | 169.190 / 59.980 | 47.00× | 0 | 通过 |

本轮 14,400 次查询和 3,600 次写入全部成功，共完成 32 次合并。在线和恢复 Job 峰值分别为 33.51 MiB 和 16.54 MiB，均处于 97 MiB 限额内。独立评分通过，重启核验 3,597 个最新 ID 并续写至 3601。引擎完成读取 152,943,964,160 B，逻辑写入 86,627,648 B，3,758 次预取全部被消费，采样积压峰值为 53,760 B。[完整补测归档](evidence/stage8-formal/20261208-memory-formal-97-retry/README.md)

## 12 月 7 日内存与读写消融短测

候选 `1203f21eeb94f73c944bca4d4a8867d346db8e93` 在相同 SIFT1M 原始图上完成五次独立 240 秒短测。各轮 1920 次查询、480 次写入全部成功，Recall@10 为 96.828%，查询吞吐 8 QPS，独立评分通过且同限恢复核对 480 个最新 ID 并续写至 481。前四轮达到 73 MiB 原参考性能线，停顿刷盘组写放大 600.23× 超过上限 128×。

| 跑次 | 读 P99 (ms) | 写 P99 (ms) | 写放大 | 合并 | 短测参考线 |
| --- | ---: | ---: | ---: | ---: | --- |
| [48 MiB](evidence/stage8-formal/20261207-short/01-48mib/competition.json) | 86.959 | 16.869 | 15.71× | 2 | 通过 |
| [97 MiB](evidence/stage8-formal/20261207-short/02-97mib/competition.json) | 72.905 | 16.824 | 15.71× | 2 | 通过 |
| [73 MiB 对照](evidence/stage8-formal/20261207-short/03-73mib/competition.json) | 86.211 | 17.113 | 15.71× | 2 | 通过 |
| [关闭预取](evidence/stage8-formal/20261207-short/04-73mib-prefetch0/competition.json) | 80.187 | 16.866 | 15.71× | 2 | 通过 |
| [停顿刷盘](evidence/stage8-formal/20261207-short/05-73mib-settle-flush/competition.json) | 118.724 | 17.812 | 600.23× | 426 | 写放大未达标 |

[完整短测归档](evidence/stage8-formal/20261207-short/README.md)记录配置、独立计分、恢复、Job、磁盘量级及诊断。两侧内存档在正式长跑前采用与 73 MiB 相同的性能通过线分别登记，见 [48 MiB](evidence/stage8-formal/20261207-memory-formal/sift1m-10-thresholds.json)、[97 MiB](evidence/stage8-formal/20261207-memory-formal/sift1m-20-thresholds.json) 及 [正式批次](evidence/stage8-formal/20261207-memory-formal/README.md)。

## 12 月 7 日两侧内存正式动态实验

在登记相同性能线以及零维护失败、独立评分和同限恢复条件后，48 MiB 首轮通过，继续串行复测。两档共完成五轮 1,800 秒计时，四轮达到全部登记条件。48 MiB 第 2 轮发生一次合并目录移动失败，按预登记的零维护失败条件判为未通过。97 MiB 第 3 轮按用户要求中止，最后完整资源采样为 242.199 秒。

| 跑次 | 读 P99 (ms) | 写 P99 (ms) | 维护失败 | 正式判定 |
| --- | ---: | ---: | ---: | --- |
| [48 MiB #1](evidence/stage8-formal/20261207-memory-formal/48mib-formal-001/competition.json) | 187.728 | 69.768 | 0 | 通过 |
| [48 MiB #2](evidence/stage8-formal/20261207-memory-formal/48mib-formal-002/competition.json) | 241.595 | 121.657 | 1 | 未通过 |
| [48 MiB #3](evidence/stage8-formal/20261207-memory-formal/48mib-formal-003/competition.json) | 177.762 | 67.159 | 0 | 通过 |
| [97 MiB #1](evidence/stage8-formal/20261207-memory-formal/97mib-formal-001/competition.json) | 158.056 | 46.626 | 0 | 通过 |
| [97 MiB #2](evidence/stage8-formal/20261207-memory-formal/97mib-formal-002/competition.json) | 202.517 | 83.910 | 0 | 通过 |
| [97 MiB #3](evidence/stage8-formal/20261207-memory-formal/97mib-formal-003/cancellation.json) | — | — | — | 用户中止 |

完成计时的五轮均为 14,400 次查询和 3,600 次写入成功、零拒绝和零操作失败，独立 Recall@10 为 96.78472%，写放大为 47.00×，各完成 32 次合并。同限恢复逐个核验 3,597 个最新 ID 并续写到 3601。详见[正式批次报告](evidence/stage8-formal/20261207-memory-formal/README.md)与[失败诊断](evidence/stage8-formal/20261207-memory-formal/48mib-formal-002/failure-diagnosis.md)。

## 12 月 6 日正式动态主组

本机 Windows 11 x64（26300）、Intel Core i7-14650HX、24 逻辑处理器、NVMe/NTFS。使用独立检出 `190615aed9b1ff00e09d341f6aa076a03b848911` 加维护修复补丁进行实测。12 月 7 日提交修复 `1203f21eeb94f73c944bca4d4a8867d346db8e93`，其中 `src/engine/engine.cpp`、`tests/index/maintenance-test.cpp` 的 Git blob 分别为 `2d681c5ec6a8897b3dc0e1da120576455e10edaa`、`6bc49b0df017ef6e78c3bdc9aa0957cf27b11a70`，与测试检出完全一致。批次记录保留实测时的 `commit=190615a…` 和 `dirty=true`，原补丁 SHA-256 为 `687d9c944e67a3e5e97c1bae4711d6a093d8be94907bba48c051700665ac24f0`。

修复前同构型长跑虽然达到原登记的性能线，但出现 8,762 次后台维护失败（`Maintenance output exceeds the configured workspace budget`），完成 24 次合并，读、写 P99 为 166.20、55.36 ms，逻辑写放大为 36.68×。修复优先合并最小的两个增量段，在软段数目标且预算不足时暂缓合并，并补充维护和恢复回归。修复后 Debug、Release 各通过 22/22 项 CTest，240 秒试跑（1,920 查询、480 写入）通过，Recall@10 为 96.828%，读、写 P99 为 99.01、16.84 ms，写放大为 15.71×，完成两次合并、零维护失败，同限恢复 480 个最新 ID 并续写至序号 481。

正式测试采用 SIFT1M 100 万条 128 维向量、512,000,000 B 初始原始载荷，在线、恢复均使用 73 MiB Job 限额，首建独立使用 4 GiB 限额。8 worker、10 ops/s、80:20、种子 20261128、IOCP/CLOCK、4 块预取、64 候选、固定 96 条检查点、增量段阈值 4、8 MiB 后台工作区。三轮的轨迹正文 SHA-256 一致（`3ab9275729646d3357cc42d98b2ee695f0e3fdeaada0cd809b45451c6b2f0d40`）。逐轮采用[原登记门槛](evidence/stage8-formal/sift1m-15-thresholds.json)判定。

| 跑次 | Recall@10 | 查询 P99 (ms) | 写入 P99 (ms) | 逻辑写放大 | 重叠查询 | 在线 / 恢复峰值 (MiB) | 排空 (ms) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [formal-001](evidence/stage8-formal/20261206/formal-001/competition.json) | 96.855% | 116.99 | 17.29 | 47.00× | 74 | 26.15 / 13.30 | 2.81 |
| [formal-002](evidence/stage8-formal/20261206/formal-002/competition.json) | 96.963% | 100.17 | 17.05 | 47.00× | 31 | 27.48 / 13.33 | 7.97 |
| [formal-003](evidence/stage8-formal/20261206/formal-003/competition.json) | 97.003% | 108.26 | 17.22 | 47.00× | 33 | 26.71 / 13.28 | 3.81 |

每轮测量 30 分钟，14,400 查询和 3,600 写入全部成功，查询为 8 QPS，插入和更新各为 1 次/秒，拒绝率为 0%，完成 32 次合并，零维护失败。采样待写请求峰值为 1，合并积压峰值为 53,760 B。同限恢复逐个核对 3,597 个最新 ID，续写序号为 3601。写放大较修复前对照增加，仍低于预登记 128× 上限。三轮各自通过全部登记门槛与恢复判定。

三轮在线引擎完成读取分别为 155,465,404,416、156,684,029,952、156,719,128,576 B，每轮 WAL、检查点与合并逻辑写入合计 86,627,648 B。该口径统计引擎 I/O，实际 SSD 设备读写量未测量。

归档范围及完整批次清单见[证据索引](evidence/stage8-formal/20261206/README.md)。两侧内存正式扩展结果见 12 月 7 日和 8 日记录。其他读写比例和并发、消融与过载、Agent 比例限额及独立 Windows 环境复现仍待补充证据。

## 11 月 30 日正式验收进度

2026 年 11 月 30 日，使用已合并第 8 分支的 `main` 提交 `a378b1ff01a831b9a8ba191270f4000f1d1f8951`。按用户要求，本轮测试已停止，第八阶段正式验收待完成。合成矩阵、历史真实数据和本轮运行的提交与配置均已保留。[B 侧合成矩阵](stage8-b-completion.md) · [11 月 29 日真实数据补验](#11-月-29-日真实数据补验) · [验收矩阵](acceptance-matrix.md)

| 验收组 | 当前证据 | 后续判定所需证据 |
| --- | --- | --- |
| SIFT1M 静态 | 历史 73 MiB 档完成 60 秒预热、300 秒测量和 3,000 条查询。Recall@10 为 0.97350。完整 10,000 条公开查询的精确距离排名已独立核对 | 合并版本的 48、97 MiB 静态窗口及正式重复 |
| SIFT1M 动态 | 历史三档短时混合已独立计分并同限恢复。本轮 73 MiB 测量中止，原始日志已清理 | 73 MiB 三次正式重复逐次通过召回、预登记性能和同限恢复，再扩展两侧限额及读写配置 |
| Agent 对话 | 锁定 OASST1 和 BGE 的 1、2、3 MiB 比例限额测试均未进入计时。48 MiB 诊断组独立 Recall@10 为 0.990625，同限恢复与续写成功 | 在原比例上限和约定真实数据下完成计时、独立计分与同限恢复 |
| 消融和过载 | 11 月 29 日已完成全量 SIFT1M 短时对照，含读后端、CLOCK、预取、维护策略和投递速率 | 同条件重复、后台读配额对照、并发阶梯和稳态过载边界 |
| 成员复现 | 本机已做离线重建和客户端演示。复现命令见下文 | 另一位成员在独立 Windows 环境完成代表性跑次并登记复核 |

### SIFT1M 正式动态主组

本轮从 `D:/recallflow-stage8-formal-20261130/` 运行，生成的原始工件已移至回收站。环境为 Windows 11 26200 x64、Core i7-14650HX、24 个逻辑处理器、16,944,848,896 B 物理内存、NTFS 数据卷。使用 LF 检出、Visual Studio 2022 x64 Release、MSVC 19.43、Windows SDK 10.0.22621.0、Boost 1.78、Python 3.12.10 和 NumPy 2.2.6。

初始载荷为 1,000,000 条 128 维 float32 向量，共 512,000,000 B。沿用前一日核验的镜像压缩档，SHA-256 为 `92f1270c5e3a0cb46b89983e72b0511e4df065c31a9fa0276d8c9b1fca5bc81a`。实际限额由初始载荷的 15% 向下取整到 73 MiB（76,546,048 B）。8 个 worker，80:20，10 操作/秒，固定种子 20261128。读路径采用 IOCP、CLOCK、4 块预取和 64 个候选，固定每 96 条检查点，增量段阈值 4。首建使用 DiskANN 0.6.1 构图和 FORMAT-1 转换，独立 Job 计量。

性能线沿用 11 月 29 日原登记文件。查询至少 7.6 QPS，读写 P99 分别至多 750 和 400 ms，逻辑写放大至多 128 倍，拒绝率至多 1%，采样待写请求至多 16，排空至多 2,000 ms，采样合并积压至多 71,680 B。完整动态轮次还需达到 Recall@10 ≥ 0.85，30 分钟内至少完成三次合并，且观察到确认写入与查询调用区间重叠。恢复 Job 使用相同的 73 MiB 限额，逐个核对成功写入的最新版本并验证下一序号。[预登记原件](evidence/stage8-formal/sift1m-15-thresholds.json)

| 跑次 | 状态 | 证据 |
| --- | --- | --- |
| `sift1m-15-formal-1` | 首建失败 | DiskANN 在 3 GiB 首建 Job 中退出，退出码 `0xC0000005`。Job 报告的提交峰值为 3,302,236,160 B。在线进程未启动 |
| `sift1m-15-formal-retry-1` | 按要求中止，验收未完成 | 使用 4 GiB 独立首建限额完成构图和转换，用时分别为 88.453 s 和 13.344 s。在线进程在 73 MiB 限额下运行约 350 秒后停止。本轮未计分，未进入恢复环节 |

历史中断跑次 `sift1m-15-compaction-formal-1` 保留在 `D:/recallflow-acceptance-98c2ecb177/`。仅完整的 JSONL 前缀就包含 12,559 条成功查询和 3,137 条成功写入，队列尾延迟在第 18、19 分钟显著升高。缺少 C++ 最终计数、Job 结束记录和独立判定，归为未完成。

### Agent 比例限额

固定数据有 11,153 条初始向量，每条为 384 维 float32，合计 17,131,008 B。Job 启动器以 MiB 为单位，三档依次为 1、2、3 MiB。独立的裸启动探针从 3 MiB 档才成功，裸启动提交峰值为 2,695,168 B。3 MiB 档的实际负载报 `bad allocation`。基准还需要 4 MiB 固定工作区预算。原始工件为历史目录中的 `agent-launch-{1,2,3}.json`、`agent-{10,15,20}/online-job.json` 和 `online.log`。

复核了固定 OASST1 压缩档与 `message-map.jsonl`。整份数据共有 10,364 棵树和 88,838 条消息，其中 41,305 条为英语。即使取每棵树英语消息最多的一条路径，并把查询、更新和所有过滤项都计入初始库，上限也只有 15,292 条。其 10% 理论上限约 2.24 MiB，仍低于裸启动提交峰值。修改该语料的切分无法解决 10% 档。48 MiB 诊断组的同限恢复核对了 24 个最新 ID，并续写到序号 25。残留问题的判定仍为比例限额失败。[原数据、模型版本及获取方式](third-party.md#评测数据与模型)

### 交叉复现

在 ASCII 路径检出上面的提交，配置 x64 Release 并按项目入口运行 CTest。正式运行时另备 DiskANN 0.6.1 的 `build_disk_index.exe`、已安装评测依赖的 Python、四份 SIFT1M 源文件和原始压缩档。将下列路径替换为本机路径，使用新的输出目录。三个重复在同一台机器依次运行，计时期间避免同机编译、构图和其他基准。

```powershell
$repo = 'D:/recallflow-stage8/source'
$binaries = 'D:/recallflow-stage8/build/Release'
$diskann = 'D:/diskann/x64/Release/build_disk_index.exe'
$python = 'D:/recallflow-stage8/venv/Scripts/python.exe'
$work = 'D:/recallflow-stage8/results'
$registration = 'D:/recallflow-stage8/sift1m-15-thresholds.json'
& $python "$repo/tools/benchmark/prepare-data.py" sift1m `
  --source 'D:/datasets/sift' --archive 'D:/datasets/sift.tar.gz' --output "$work/data"
if ($LASTEXITCODE -ne 0) { throw 'SIFT1M preparation failed' }

foreach ($repeat in 1..3) {
    $id = "sift1m-15-formal-retry-$repeat"
    & $python "$repo/tools/benchmark/run-competition.py" `
      --run "$work/$id" --run-id $id --dataset "$work/data" `
      --binaries $binaries --diskann $diskann --percent 15 --workers 8 `
      --read-percent 80 --rate 10 --duration-ms 1800000 --seed 20261128 `
      --backend windows_iocp --prefetch 4 --candidates 64 --fixed-checkpoint `
      --checkpoint-rows 96 --segment-budget 4 --build-mib 4096 --build-threads 6 `
      --formal --registration $registration
    if ($LASTEXITCODE -ne 0) { throw "Formal run failed: $id" }
}
```

使用预登记文件原件填入 `$registration`。每轮保留运行配置、轨迹、Job、原始查询和写入记录、收据、资源采样、独立真值、`competition.json` 和进程退出码。已有答案时可从相同提交用 `python -m evaluation.check --run <目录> --packed` 复核。成员复验应交回提交号、环境、工件清单及判定，失败和中止的跑次一并保留。[开发环境与 CTest 命令](../README.md#开发环境) · [实施与验收方案](implementation-plan-2026-11-28.md#4-实验矩阵与判定)

## 11 月 29 日真实数据补验

2026 年 11 月 29 日，基线为 `166d3ceb1fb0e577f5eaabcb5ed5c61c2aeebe06`。原始工件位于本机 `D:/recallflow-acceptance-98c2ecb177/`。测试使用 Windows 11 26200 x64、Core i7-14650HX（16 核 / 24 线程）、约 16 GiB 内存、UMIS RPJYJ1T24RLS1QWY NVMe 及 NTFS。代码在独立的 LF 检出构建，运行和临时目录均为 ASCII。

### 已通过的补验

Release 和 Debug 分别通过 21 项 CTest，覆盖真实混合基准、WAL 进程强杀与续写、注入故障、维护发布和回收、HTTP 与 LangChain。版本过滤和合并修复后的全量日志为 `ctest-compaction-{Release,Debug}.log`。版本修复的初版在 Debug 的定速写入回归中掉速，日志为 `ctest-version-Debug-with-contended-disk.log` 和 `ctest-version-Debug-sequential.log`。最终实现跳过候选所属段的重复版本读取，两种构型均按原测试条件通过。维护回归还复核了旧段引用释放后回收、待删段计入磁盘槽位、跨多次发布的并发查询及写者进展。查询持有共享视图锁，发布端等待在途查询释放该锁。存储回归覆盖阻塞 IOCP 回调期间的读缓冲寿命。长查询对发布等待的影响与旧代次延迟回收时的资源峰值待测。

WAL 历史探针恢复 1,024 个文件、8,192 帧，检查首尾版本。三个 Job 档使用同一份种子索引的副本。

| 提交限额 | 重开耗时 | Job 内核提交峰值 |
| --- | ---: | ---: |
| 48 MiB | 392.633 ms | 5,402,624 B |
| 73 MiB | 368.090 ms | 5,328,896 B |
| 97 MiB | 345.432 ms | 5,357,568 B |

`wal-history/job-{48,73,97}.json` 记录进程树提交内存，`recover-{48,73,97}.log` 记录版本读回。使用 `dynamic_engine_test.exe --prepare-recovery-study` 建索引，再以 `job_runner.exe <MiB> 60 <指标文件> dynamic_engine_test.exe --measure-recovery-study <索引>` 复跑。

### SIFT1M

初始载荷为全量 1,000,000 条 128 维 float32 向量，共 512,000,000 B。使用镜像 `fzliu/sift1m` 的压缩档，SHA-256 为 `92f1270c5e3a0cb46b89983e72b0511e4df065c31a9fa0276d8c9b1fca5bc81a`，与镜像 LFS 对象一致。压缩档前 4 KiB 与官方 FTP 返回一致，FTP 全档未下载完成。解包文件、转换文件、选择清单和公开真值的哈希记录于 `sift1m-mirror/dataset.json`。

三个混合校准组均为 Release、同步读加 CLOCK、8 个 worker、10 操作/秒、80:20 和 12 秒。每组的 96 条查询和 24 条写入全部成功。同档重开后逐一核对 24 个 ID 的最新版本并续写到序号 25。

| 工件目录 | Job 限额 | 在线 / 恢复提交峰值（B） | Recall@10 | 读 / 写 P99（ms） | 合并次数 | 引擎逻辑写放大 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `sift1m-mixed-10b` | 48 MiB | 20,025,344 / 10,334,208 | 0.97292 | 339.60 / 177.16 | 11 | 69.92× |
| `sift1m-15-calibration` | 73 MiB | 23,556,096 / 13,455,360 | 0.97604 | 374.85 / 199.46 | 9 | 62.47× |
| `sift1m-mixed-20b` | 97 MiB | 27,021,312 / 16,416,768 | 0.97292 | 300.88 / 130.96 | 11 | 70.65× |

73 MiB 校准组首建使用独立的 3 GiB Job，DiskANN R=32、L=64、T=6。构图用时 123.281 s，提交峰值 2,943,627,264 B，FORMAT-1 转换的峰值为 3,235,840 B。构图和转换阶段的已采样文件逻辑长度峰值分别为 1,910,528,736 B、5,907,626,494 B。采样间隔 50 ms，脚本只统计选定文件路径。全目录峰值、设备写量和系统缓存占用待测。48 和 97 MiB 跑次从同一未写入的第 1 代索引复制启动，源工件在 `sift1m-15-formal-1`，图文件 SHA-256 为 `0d18046d8a14bb60ce66f423bda8d9d45df1e62bb4d54ae1e6058f9d5b7a6b33`，复制来源及文件哈希见各跑次的 `reused-index.json`。

正式测试通过线在 15:14:30（UTC+8）登记，分别为查询 ≥7.6 QPS，读 / 写 P99 ≤750 / 400 ms，引擎逻辑写放大 ≤128×，拒绝 ≤1%，采样待写请求 ≤16，排空 ≤2,000 ms，采样合并积压 ≤71,680 B。测量基于 73 MiB 校准，登记保存在 `sift1m-15-thresholds.json`。

- `sift1m-15-formal-1`：启动失败。18,000 条事件的轨迹文件为 3,733,509 B，按文件长度八倍预约需 29,868,072 B，再加 CLI 固定预约 4,194,304 B，超出 33,680,264 B 的工作区。改按每条事件 512 B 计入事件、字符串及解析期间的去重集合后，预约为 9,216,000 B。
- `sift1m-15-postfix-1`：未完成。运行 911.250 秒后单个拒绝槽饱和，退出码 5。停止前查询成功 7,151 条，拒绝 1 条，7,248 条计划查询无终态。完成 415 次合并，写入 642,165,225 B 的合并逻辑字节。退出前尾延迟已越过预登记通过线。同机有数据准备、构建和其他复测活动。
- `sift1m-15-postfix-2`：主动停止沿用单拒绝槽的重复试验，保留部分原始日志。后续改用有界拒绝队列。定速写入的后续构型关闭间歇触发刷盘，每 96 条检查点一次，配置的段阈值为 4，沿用原登记的性能通过线。先跑 `sift1m-15-batched-pilot`，三次 30 分钟重复以各自的正式工件判定。

批量刷盘的 240 秒跑次完成了 1,920 条查询、480 条写入及一次合并，704 条查询与写入重叠。同限恢复核对了 480 个最新 ID，并续写到序号 481。Recall@10 为 0.97510，引擎逻辑写放大为 14.07×，在线和恢复的提交峰值为 26,406,912 B、13,443,072 B。读写 P99 分别为 1,895.34 ms 和 1,743.57 ms，高于原登记通过线。该跑次归为构型试验。

`sift1m-15-batched-1` 完成了 30 分钟和 14 次合并，73 MiB 限额下的 Job 峰值为 33,632,256 B。14,400 条查询中 10,088 条成功、4,310 条拒绝、2 条超时，写入确认 2,517 条。独立验算发现 `op-2676` 在快照 440、代次 7 返回 ID 908870 的版本 0，该 ID 的版本 381 已由 `op-2307` 确认。窗口内查询吞吐为 5.55 QPS，读写 P99 为 23.69 / 23.16 秒，总拒绝率 29.96%，排空 21.78 秒。这五项均未达登记值，见 `performance-independent.json`。随后停止使用同一二进制的第 2、3 轮并保留部分工件。

回归测试把同一 ID 的新向量移远，使它落段后排在每段候选上限之外。旧版在检查点后和重启后均返回旧向量，见 `stale-regression-before.log`。修复在查询返回前按同一快照检查其他可能持有更高版本的段，剔除被覆盖的候选。版本目录读取使用本次查询的截止时间。

`sift1m-15-version-iocp-pilot` 使用 73 MiB、8 个 worker、10 操作/秒、80:20、IOCP 加 CLOCK、预取上限 4 块、候选上限 64、每 32 条检查点及段阈值 3。60 秒内 480 条查询和 120 条写入全部成功。Recall@10 为 0.97792，查询 8.00 QPS，读写 P99 为 153.62 / 37.27 ms，写放大 14.26×，排空 7.45 ms。在线提交峰值 23,347,200 B。同限重开核对了 120 条最新记录并续写到序号 121。全跑次目录和其中索引目录的逻辑大小采样峰值分别为 5,339,518,567 B 和 4,128,815,342 B，见 `online-disk.json`。本轮只完成一次合并，作为正式实验的构型试跑。

`sift1m-15-version-formal-1` 使用 IOCP、每 96 条检查点和段阈值 4 运行 30 分钟。14,400 条查询和 3,600 条写入全部成功，Recall@10 为 0.97565。73 MiB 内重启核对了 3,597 个最新 ID 并续写到序号 3,601。在线和恢复 Job 峰值分别为 32,964,608 B 和 15,634,432 B。窗口内查询吞吐 7.999 QPS，排空 249.41 ms。读写 P99 为 2,812.07 / 2,708.30 ms，写放大 764.51×，三项超过登记值，因此该轮性能失败。

上述跑次完成 854 次合并。在线清单链显示 868 次检查点，其中 840 次仅刷入 1 或 2 条写入。后台合并主动执行了低于阈值的检查点，刚释放的段槽被下一批极小段重新占用。回归 `CompactionKeepsSubthresholdWalTail` 在旧实现下复现了阈值被跳过。修复后由维护循环依据行数与停顿规则触发检查点，合并只处理已落段的记录。满槽时先回收或合并，达到检查点条件后再刷盘。修复前的第二次长跑已停止并保留部分工件。

`sift1m-15-compaction-pilot` 用相同构型复测 240 秒，完成 1,920 次查询、480 次确认写入和一次合并。独立 Recall@10 为 0.97510，读写 P99 为 107.03 / 18.07 ms，写放大 15.69×，排空 13.83 ms，峰值采样积压 53,760 B。该轮达到所有原登记性能线。同限恢复核对了 480 个最新 ID 并续写到序号 481。

复跑完整首建和校准的命令如下，输出目录须新建。

```powershell
$acc = 'D:/recallflow-acceptance-98c2ecb177'
python tools/benchmark/run-competition.py --dataset "$acc/sift1m-mirror" `
  --binaries "$acc/build/Release" --diskann 'build/deps/DiskANN/x64/Release/build_disk_index.exe' `
  --run "$acc/sift1m-calibration-repro" --run-id sift1m-calibration-repro `
  --build-mib 3072 --build-threads 6 --percent 15 --workers 8 `
  --read-percent 80 --rate 10 --duration-ms 12000
```

正式入口使用 `--duration-ms 1800000 --formal --registration <通过线文件>`。重复批次使用工件目录的 `run-reuse.py` 复制第 1 代索引，并记录源构建哈希及每轮新进程的二进制哈希。每组以 `run-config.json`、`registration.json`、`competition.json`、`evaluation.json`、原始 JSONL 与各 Job 记录复核。

初次静态试跑因轨迹编号与真实静态 runner 的 `q-序号` 不同被校验拒绝。修正后，`sift1m-static-{10,15,20}-fixed` 每档 60 条查询全部成功，Recall@10 都是 0.96333。三档的 Job 峰值依次为 20,008,960 B、24,170,496 B 和 27,037,696 B。各档预热 2 秒、测量 6 秒。

`sift1m-15-version-static` 使用最终修复的 Release、73 MiB、8 个 worker、IOCP 加 CLOCK、10 查询/秒、候选上限 64。60 秒预热完成 600 条查询，300 秒测量完成 3,000 条查询，无失败或拒绝。Recall@10 为 0.97350，查询吞吐 10.00 QPS，P99 为 51.57 ms。在线 Job 峰值 23,195,648 B，跑次输出目录和索引目录的逻辑大小采样峰值分别为 5,342,001,751 B 和 4,128,003,999 B。窗口内 3,000 条查询的精确排名距离均与公开真值一致，其中 18 条同距异 ID。另用 `sift1m-public-check.json` 核对了全部 10,000 条公开查询的精确距离排名，其中 56 条同距异 ID。计时窗口和完整真值检查各有独立工件。

离线计分对满足精确整数范围的向量做分块距离计算。固定部分缓存 Top-K，实际快照逐个补回可能变化的 ID，保留 ID 并列规则。范围外的数据沿用浮点扫描。96 条 SIFT1M 校准查询的答案逐字节一致，见 `verify-fast-score.log` 和 `sift1m-fast-score-check/ground-truth.jsonl`。边界、并列和多个版本使用 `python -m unittest evaluation.test_packed_snapshot` 复核。

### 读路径和过载

固定的 65,536×128 合成夹具使用 48 MiB、8 个 worker、80:20、20 操作/秒、24 秒，各组均验证了 96 条已确认写入及同档恢复。

| 工件目录 | 读路径 | Recall@10 | 读 P99（ms） | 引擎完成读取（B） | 合并次数 |
| --- | --- | ---: | ---: | ---: | ---: |
| `reads-sync` | 同步直读 | 0.9729 | 587.35 | 1,848,102,912 | 7 |
| `resource-pilot` | 同步加 CLOCK | 0.9344 | 516.04 | 1,530,908,672 | 14 |
| `reads-iocp` | IOCP 加 CLOCK | 0.9479 | 609.74 | 1,567,760,384 | 36 |
| `reads-prefetch` | IOCP 加 CLOCK 及有界预取 | 0.9609 | 266.67 | 1,553,547,264 | 45 |

开预取组消费 614 次预取。各组只跑一次，合并次数和召回存在差异，尾延迟的收益归因仍待同条件重复核验。以 120 操作/秒投递、128 个增量槽的 `writes-overload` 记录 23 条查询成功、1 条拒绝和 6 条已确认写入。基准因拒绝记录槽仍被占用而提前停止，退出码 5，2,280 条计划查询及 570 条计划写入没有终态。

有界拒绝队列修复后，以同样 24 秒的 65,536 条夹具复跑 `writes-overload-fixed-{20,40,120}`。三个档都记录了全部计划请求的终态。40 和 120 档的召回包含拒绝零分，两档均低于 0.85。本轮存在同机活动，20 档零拒绝的结论限于本次短跑。

| 投递操作/秒 | 确认写入 | 拒绝比例 | Recall@10 | 读 / 写 P99（ms） | 排空（ms） |
| --- | ---: | ---: | ---: | ---: | ---: |
| 20 | 96 | 0% | 0.95078 | 1,543.30 / 1,249.91 | 659.07 |
| 40 | 132 | 34.06% | 0.61094 | 7,241.78 / 6,770.08 | 6,629.43 |
| 120 | 120 | 80.00% | 0.19401 | 8,268.69 / 7,972.76 | 6,498.02 |

最终版本在同一全量 SIFT1M 索引、73 MiB、8 个 worker、80:20 和 40 秒测量窗口顺序运行九组。前六组均投递 10 操作/秒，使用同一轨迹。各组全部请求都有终态，零失败和零拒绝。六组同限重开均核对 80 条最新写入并续写。工件目录使用 `sift1m-matrix-` 前缀。

| 工件后缀 | 构型 | Recall@10 | 查询 QPS | 读 / 写 P99（ms） | 完成读取（B） | 合并次数 | 逻辑写放大 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `sync-direct` | 同步直读 | 0.97656 | 7.975 | 207.65 / 61.77 | 2,174,951,424 | 0 | 7.78× |
| `sync-clock` | 同步加 CLOCK | 0.97656 | 5.40 | 20,901.07 / 20,586.79 | 2,015,256,576 | 0 | 7.88× |
| `iocp-clock` | IOCP 加 CLOCK | 0.97656 | 8.00 | 790.30 / 429.22 | 2,002,673,664 | 0 | 7.78× |
| `iocp-prefetch` | IOCP 加 CLOCK，预取上限 4 块 | 0.97656 | 8.00 | 385.95 / 299.31 | 1,983,012,864 | 0 | 7.78× |
| `no-maintenance` | 同预取组，关闭维护 | 0.97656 | 8.00 | 79.47 / 18.14 | 1,946,738,688 | 0 | 1.14× |
| `settle` | 同预取组，启用停顿刷盘 | 0.97656 | 8.00 | 1,996.14 / 1,884.25 | 2,019,274,752 | 10 | 83.94× |

前四组均使用固定检查点，段数尚未触发合并。启用预取的组没有消费到预取块，当前结果无法把 P99 差异归因于预取。同步加 CLOCK 的排空耗时 20.63 秒。关闭维护的组只写 WAL，积压保留在增量中，1.14× 只反映本窗口的写入成本。启用停顿刷盘组完成 10 次合并，写放大和尾延迟均高于固定检查点组。各臂只测一次。

20 和 40 操作/秒的固定检查点组分别确认 160 和 320 条写入，同限重启后全部读回并继续写入。两组零失败和零拒绝，查询吞吐为 15.975 和 31.575 QPS，Recall@10 为 0.97625 和 0.97563，读写 P99 分别为 1,418.75 / 1,354.43 ms 和 774.99 / 662.12 ms。两组尾延迟均高于 10 操作/秒组登记的目标。120 操作/秒组完成 6 次合并，应处理的 4,800 个请求全部有终态，拒绝率 53.58%。窗口内成功查询为 41.425 QPS，读写 P99 为 3,149.16 / 3,028.42 ms，排空 3,064.51 ms，拒绝计零分后的 Recall@10 为 0.44891。该档按召回条件判失败。同限恢复核对了 462 个最新 ID 并续写到序号 463。

### 创新贡献及对照证据

| 相关机制 | 团队实现 | 已有对照 | 尚缺证据 |
| --- | --- | --- | --- |
| DiskANN 的磁盘图 | 导入构图结果，按 FORMAT-1 的行布局读取，维护时保留基段、合并增量。参见 `tools/benchmark/run-competition.py` 与 `src/engine/engine.cpp`。 | 全量 SIFT1M 的同步读加 CLOCK 构型在三档提交内存内完成混合校准。规模及构建代价见本页。 | 与上游在同召回和确认语义下的对比。 |
| CLOCK 与 Windows IOCP | 缓存命中、同块在途共享、图邻居批读和有界预取共用资源预算。参见 `src/storage/optimized_block_reader.cpp`。 | 65,536 条夹具的四组读路径对照保留了读取字节、消费的预取和退化。 | 等召回且同维护进度的全量复测，测量需求等待。 |
| WAL 与分段合并 | 确认序号绑定 WAL 持久化和查询快照，发布后回收旧段，满槽时先合并已落段的前缀。参见 `src/engine/engine.cpp`。 | 进程强杀和 WAL 回放验证确认前缀，历史维护试验对照关闭维护、仅刷盘、交付策略和低配额。 | 大规模下的确认吞吐、尾延迟及设备级写量。见[维护消融](stage7-maintenance.md#多轮合并负载与策略消融)。 |
| 后台读配额与停顿刷盘 | 给前台需求读保留在途槽，后台整理单独限额。可切换停顿触发刷盘和固定阈值。 | 73 MiB 的 240 秒分批试验取得 14.07× 逻辑写放大，P99 高于原登记值。保留对应配置和失败记录。 | 同时控制负载、数据、时间和召回的重复对照。目前无法从不同长度的跑次归因性能差异。 |

### Agent、交付及外部条件

- Agent 使用锁定的 OASST1 和 BGE。会话切分得到初始 11,153、写入 1,401、查询 1,495 条。实际向量以 PyTorch 2.6.0+cpu、Transformers 4.55.4 和 NumPy 2.2.6 生成，见 `agent-vectors/dataset.json`，清单 SHA-256 为 `f21e14914bb847841926dc12362dd9395a6e525e9b0ba911d2876e2c96b3d22c`。原始载荷 17,131,008 B，三个比例向下取整为 1、2 和 3 MiB。真实负载的三个档均在计时前失败。1、2 MiB 档失败于 Windows 进程启动，3 MiB 档报 `bad allocation`。当前入口还需要 4 MiB 固定工作区预约。证据见 `agent-{10,15,20}/online-job.json` 和 `online.log`。
- Agent 48 MiB 诊断档使用相同全量数据，12 秒 80:20 轨迹包含 3 秒热点窗口和集中写入。96 条查询及 24 条写入均成功，Recall@10 为 0.990625，60 条查询与写入重叠，两次合并。同限恢复核对 24 个最新 ID 并续写到序号 25。在线和恢复提交峰值为 21,479,424 B 和 4,845,568 B。该档使用 `--fixture-mib 48`，比例验收保持失败。证据见 `agent-diagnostic-48/competition.json`。
- 本次验证使用的离线包 `offline-package-final/` 含 33 个固定 wheel，已于 2026 年 12 月 1 日移至本机回收站。构建当时的包清单 SHA-256 为 `ec5be46ad618190863d1aa211ecfc5af9a3584600d58da207bd4027a3ed1f73e`。`offline-check-final/` 的日志覆盖源码重建、全新 venv 通过 `pip --no-index` 安装、包内二进制和重建二进制分别通过 HTTP 与 LangChain 演示。独立 Windows 环境断网复验待执行。
