# ![RecallFlow · proj47](docs/assets/recallflow.svg)

**面向 Agent 记忆的向量检索系统 I/O 优化**　·　中北大学「页对齐」　·　`T2026101109913134`

RecallFlow 是 Windows x64 上的 C++20 磁盘向量引擎，支持并发检索、实时更新和重启恢复。

> **48 MiB 内存上限，100 万条向量。** 在 [SIFT1M 三轮混合读写复测](docs/real-data-acceptance.md#12-月-8-日-48-mib-正式复测)中，每轮持续 30 分钟，每秒投递 8 次查询和 2 次写入。Recall@10 均为 **96.785%**，超过题面要求的 **85%**。三轮均在相同内存上限下完成重启核验。

## 文档索引

**[设计报告与比赛总结](docs/submission/设计报告.md)**　·　[实测结果](#3-实测结果)　·　[构建与测试](#5-构建测试与复现)　·　[HTTP 演示](#52-构建)　·　[源码导航](#6-仓库结构)

| 主题 | 阅读入口 |
| :--- | :--- |
| 赛题与评审 | [赛题任务书](赛题任务书-面向Agent记忆的向量检索系统IO优化.md) · [需求基线](docs/requirements.md) · [验收矩阵](docs/acceptance-matrix.md) · [评审版 README（Word）](proj47-RecallFlow-README-评审版.docx) |
| 引擎设计 | [系统架构](docs/architecture.md) · [接口契约](docs/interface-contract.md) · [存储与恢复](docs/storage-protocol.md) · [HTTP 与 LangChain](docs/http-service.md) |
| 测试与复现 | [评测协议](docs/evaluation-protocol.md) · [本机复现指南](docs/performance-closure-plan.md) · [真实数据验收](docs/real-data-acceptance.md) · [12 月 15 日补测](docs/evidence/20261215-supplement/README.md) |
| 持续写入与恢复 | [第一阶段：24 ops/s 长测](docs/phase1-report.md) · [第二阶段：紧凑读对照](docs/phase2-report.md) · [WAL 交叉恢复](docs/evidence/phase2/wal-cross/README.md) · [混合负载回归](docs/evidence/phase2/mixed-paired/README.md) |
| 开发与复验 | [开发记录](docs/development-record.md) · [合成实验矩阵](docs/stage8-b-completion.md) · [候选复验与评分口径](docs/submission-guide.md#本机候选复验) |
| 依赖与交付 | [第三方依赖和许可证](docs/third-party.md) · [AI 使用披露](docs/ai-disclosure.md) · [GitLab 提交核对](docs/submission/交付核对-20261214.md) |

## 1 解决的问题

假设 Agent 把一条记忆从“周二开会”改成“周五开会”。旧向量可能仍在磁盘上，甚至比新向量更接近用户的查询。只对搜索命中的 ID 去重，仍然可能把“周二”当成有效答案。

RecallFlow 在查询开始时固定一个快照。即使新向量没有进入候选集，引擎也会查版本目录，剔除快照中已经失效的旧向量。同一机制还要应对三个成本：图遍历产生的随机读、更新产生的随机写，以及后台整理与前台请求争用内存和磁盘。

## 2 I/O 优化方案

![查询按快照筛选候选，写入在 WAL 同步和版本发布后返回收据，恢复时从清单加载索引并重放日志。](docs/assets/engine-paths.svg)

**读路径：让并发请求共享一次读取。** [块读取器](src/storage/optimized_block_reader.cpp)用 CLOCK 淘汰缓存块。多个请求同时等待同一块时，后来的请求共享已经发出的读取。引擎支持同步直读和 Windows IOCP 异步读取，只为已发现的候选邻居提交有界预取，优先处理实际需求。过滤旧版本后若结果不足，引擎会在预算内扩大搜索，仍不足则返回 `search_incomplete`。

**写路径：把随机更新变成日志追加。** [引擎](src/engine/engine.cpp)在独占视图锁内检查冲突、分配序号，等待[预写日志（WAL）](src/storage/wal_writer.cpp)同步，再发布内存增量。后台按阈值将增量刷成不可变段，在视图锁外构建合并结果，发布 `CURRENT` 后回收旧段。后台读取有单独配额；工作区不足时，维护任务记录原因并暂缓合并。

**恢复路径：用收据验证写入。** [恢复程序](src/index/recovery.cpp)从已发布清单打开索引，重放检查点之后的有效日志，忽略未写完的日志残尾。评测端根据写入收据重建每个 ID 的最新值，重启后逐项核对向量与版本，最后再写入一条记录。

<details>
<summary>内存如何分配，查询如何计时？</summary>

Windows Job 对在线和恢复进程施加相同的提交内存上限，离线首建单独限 4 GiB。[竞赛驱动](tools/benchmark/run-competition.py)将 Job 上限的约 80% 分给引擎，再按下表划分引擎预算。

| 块缓存 | 内存增量 | 元数据 | 预留 | 工作区 |
| ---: | ---: | ---: | ---: | ---: |
| 15% | 10% | 10% | 10% | 55% |

C++ 基准程序负责发请求和计时。查询在共享视图锁下记录 `(snapshot_sequence, view_generation)`。Python 在测量窗口外按快照计算精确近邻、检查版本和独立评分。详见[评测协议](docs/evaluation-protocol.md)。

</details>

## 3 实测结果

测试平台为 Windows 11 x64、Intel Core i7-14650HX（24 逻辑处理器）、NVMe SSD 与 NTFS。以下区分正式长测、独立检出复验和短时对照。[题面](赛题任务书-面向Agent记忆的向量检索系统IO优化.md)规定 Recall@10 ≥ 85%；吞吐、P99、写放大和拒绝率等通过线由团队[在实验前登记](docs/evidence/stage8-formal/sift1m-15-thresholds.json)。

### 3.1 SIFT1M 正式动态实验

100 万条 128 维 float32 向量的原始载荷约为 **488.3 MiB**。每轮运行 30 分钟，8 个工作线程按每秒 8 次查询、1 次插入、1 次更新投递。表中的内存上限同时适用于在线服务和重启恢复，点击各档可查看对应批次。

| 内存上限 | 正式轮次 | Recall@10 | 查询 P99（ms） | 写入 P99（ms） |
| :--- | :---: | ---: | ---: | ---: |
| [48 MiB](docs/real-data-acceptance.md#12-月-8-日-48-mib-正式复测) | 3/3 通过 | 96.785% | 122.36–132.78 | 17.93–30.29 |
| [73 MiB](docs/real-data-acceptance.md#12-月-6-日正式动态主组) | 3/3 通过 | 96.855%–97.003% | 100.17–116.99 | 17.05–17.29 |
| [97 MiB](docs/real-data-acceptance.md#97-mib-正式动态验收) | 3/3 通过 | 96.785% | 158.06–202.52 | 46.63–83.91 |

每轮最终完成 **14,400 次查询、3,600 次写入**，无拒绝。后台完成 32 次合并，维护失败为零。重启后逐项核对 3,597 个最新 ID，续写序号为 3601。查询吞吐约 8 QPS，受投递速率限制。

48 MiB 采用 `704ce65` 复测结果；73 MiB 使用 `190615a` 加维护补丁，补丁随后提交为 `1203f21`；97 MiB 使用 `1203f21`。各档对应不同批次，不能仅凭表中差异判断内存大小对延迟的影响。

<details>
<summary>展开实验参数、内存峰值与写放大计算</summary>

- **轨迹与索引**：种子 `20261128`，IOCP + CLOCK，最多预取 4 块，64 个候选。每 96 条写入触发固定检查点，增量段阈值为 4，后台工作区 8 MiB。
- **提交内存峰值**：48 MiB 档在线 21.52–22.39 MiB、恢复 9.91–9.93 MiB；73 MiB 档在线 26.15–27.48 MiB、恢复 13.28–13.33 MiB。97 MiB 档在线与恢复均在限额内。
- **窗口计数**：97 MiB 前两轮各有 14,399 次查询在窗口内完成，剩余 1 次在排空时完成。第 3 轮采用 12 月 8 日补测结果。
- **逻辑写放大**：三档均为 47.00×。以候选复验为例，WAL、检查点和合并共写入 86,627,648 B，除以已确认向量的 1,843,200 B，低于团队预登记的 128× 上限。这个指标只统计引擎写入，未测量 SSD 内部 NAND 写放大。

</details>

### 3.2 发布候选复验

2026 年 12 月 9 日，本机独立检出 `072ca19`，单独完成一轮 73 MiB、30 分钟混跑。**Recall@10 为 96.9465%**，查询吞吐 8.000 QPS，读写 P99 分别为 102.943 和 17.045 ms。18,000 次请求全部成功，重启后核对全部 3,597 个最新 ID 并成功续写。

Release 的 22 项 CTest 一次通过，Debug 在新目录复建后通过 22 项。HTTP 和 LangChain 演示均通过。[候选复验记录](docs/submission-guide.md#本机候选复验) · [判定原件](docs/evidence/release-candidate/20261209/competition.json) · [恢复日志](docs/evidence/release-candidate/20261209/recover.log)

<details>
<summary>展开候选版本的缓存与预取计数</summary>

该轮读路径共提交 37,748,003 次读取、完成 154,615,820,288 B；缓存命中 4,322,230 次、未命中 37,735,356 次（命中率 10.28%），缓存常驻 4,136,960 B；预取提交 2,612 次且全部被消费，其中 100 次在需求读取前就绪。

</details>

### 3.3 静态与读路径对照

**缓存减少了多少读取？** 在同一张图、同一批查询的 [8 MiB 缓存对照](docs/development-record.md#读路径对照)中，同步直读完成 26,310 次读取。加入 CLOCK 后降至 512 次，查询 P99 从 39.166 ms 降至 17.564 ms。这个结果只描述该组小规模实验。

**预取能否缩短等待？** 12 月 15 日的[六轮对照](docs/evidence/20261215-supplement/README.md#预取对照)中，251 次预取仅 5 次提前就绪。关闭与开启 4 块预取的查询 P99 均值分别为 77.20 和 79.58 ms。各轮初始图不同，现有证据无法证明预取稳定降低尾延迟。

<details>
<summary>展开 SIFT1M 静态基线与 40 秒读写对照</summary>

73 MiB 静态窗口（60 秒预热、300 秒测量、3,000 条查询）Recall@10 为 97.350%，吞吐 10.00 QPS，P99 为 51.57 ms，零失败零拒绝；另用 10,000 条公开查询交叉核对了精确距离排名。

同一全量 SIFT1M 索引、73 MiB、40 秒窗口的读路径对照（各臂只测一次）：

| 构型 | Recall@10 | 查询 QPS | 读 / 写 P99 (ms) | 完成读取 (B) | 逻辑写放大 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 同步直读 | 97.656% | 7.975 | 207.65 / 61.77 | 2,174,951,424 | 7.78× |
| 同步 + CLOCK | 97.656% | 5.40 | 20,901.07 / 20,586.79 | 2,015,256,576 | 7.88× |
| IOCP + CLOCK | 97.656% | 8.00 | 790.30 / 429.22 | 2,002,673,664 | 7.78× |
| IOCP + CLOCK + 预取上限 4 块 | 97.656% | 8.00 | 385.95 / 299.31 | 1,983,012,864 | 7.78× |
| 同预取组，关闭维护 | 97.656% | 8.00 | 79.47 / 18.14 | 1,946,738,688 | 1.14× |
| 同预取组，启用停顿刷盘 | 97.656% | 8.00 | 1,996.14 / 1,884.25 | 2,019,274,752 | 83.94× |

**归因限制**：该窗口内预取组没有消费到预取块，P99 差异不能归因于预取；关闭维护组只写 WAL，1.14× 仅反映本窗口的写入成本；同步加 CLOCK 组的排空耗时 20.63 秒。维护策略对照另见[开发记录](docs/development-record.md#维护与恢复对照)。

</details>

### 3.4 Agent 数据

[WildChat 子集演练](docs/evidence/wildchat/20261208-subset-4096/README.md)使用 4,096 条对话向量，原始载荷为 6 MiB，诊断限额为 48 MiB。512 次查询的 Recall@10 为 100%，64 次插入和 64 次更新全部确认。重启后核对 128 个最新 ID 并续写至序号 129。该子集能放入内存，不能代表大规模 Agent 记忆的受限内存表现。

<details>
<summary>展开 WildChat 速率对照与排队情况</summary>

12 月 8 日对 10、20、30、40 ops/s [各测 16 秒](docs/evidence/wildchat/20261208-rate-comparison/README.md)。四档 Recall@10 均为 100%，全部请求最终成功并通过同限恢复。窗口结束时，分别有 0、0、35、111 次查询尚未进入 API。

12 月 15 日另测 40 ops/s，窗口内完成 420/512 次查询，另有 84 次尚未进入 API、8 次正在处理。排空后全部成功，Recall@10 为 100%，重启核验通过。

</details>

### 3.5 12 月 15 日混合读写补测

在 `2a1be8f` 上将投递速率提高到 **24 ops/s** 时，240 秒内完成 4,607 次查询和 1,152 次写入，窗口查询吞吐为 **19.196 QPS**。其中 717 次查询与写入在 API 内重叠。六轮短测均无拒绝，五轮通过同限恢复；20 ops/s 首轮缺少恢复报告，按失败计。

<details>
<summary>展开六轮容量测试和恢复报告排查</summary>

Windows x64 Release，SIFT1M，在线与恢复均限 73 MiB。8 个工作线程按 80% 查询、10% 插入、10% 更新投递。QPS 只计窗口内完成的查询，读写 P99 分别对最终成功的请求计算，从计划到达计至完成，包含排空期成功样本。10 和 12 ops/s 两档未观察到读写重叠。

| 投递 ops/s | 查询 QPS | Recall@10 | 读 P99 (ms) | 写 P99 (ms) | 同限恢复 |
| ---: | ---: | ---: | ---: | ---: | --- |
| 10 | 8.000 | 97.219% | 80.26 | 16.80 | 通过 |
| 12 | 9.596 | 96.845% | 73.56 | 16.77 | 通过 |
| 16 | 12.792 | 96.953% | 142.37 | 87.89 | 通过 |
| 20 首轮 | 15.996 | 96.805% | 190.03 | 106.99 | 缺少报告，失败 |
| 20 复跑 | 15.996 | 96.867% | 132.57 | 75.35 | 通过 |
| 24 | 19.196 | 96.762% | 139.12 | 85.63 | 通过 |

**恢复核验**：20 ops/s 首轮进程退出码为 0，但恢复日志为空，保留失败判定。原始 WAL 中序号 961 的续写记录校验通过。独立副本从检查点 960 恢复，核对了 960 个最新 ID 并成功续写。另行模拟报告写入失败时，旧程序误报成功，修复后的 `vector_bench` 返回退出码 4。原轮输出丢失的具体原因仍未确定。

</details>

[补测复核与恢复排查](docs/evidence/20261215-supplement/README.md) · [13 轮计时指标](docs/evidence/20261215-supplement/all-metrics.json) · [含 3 轮启动失败的完整记录](docs/evidence/20261215-supplement/audit.json)

### 3.6 24 ops/s 持续写入实验

后续实验将测量窗口延长到 **30 分钟**。SIFT1M 在线和恢复各限 73 MiB，8 个工作线程每秒投递 19.2 次查询和 4.8 次写入。以下为各阶段冻结版本的结果，与 3.5 节的短测分开统计。

- [第一阶段](docs/phase1-report.md)：原图读取 C14、C16 出现排队拒绝。失败和拒绝计零分后，Recall@10 分别为 76.98%、78.81%，均低于 85%。
- [第二阶段](docs/phase2-report.md)：在 73 MiB 限额内，后台工作区上限为 14 MiB。紧凑读候选 B1–B3 每轮均完成 34,560 次查询和 8,640 次写入，Recall@10 均为 97.0324%，同限恢复通过。原图对照 A3 过载，查询 P99 的改善未通过预登记的采用条件，紧凑读仍默认关闭（`--compact-delta off`）。

## 4 已知限制与待验项

| 范围 | 目前的证据边界 |
| :--- | :--- |
| 真实 Agent 数据 | OASST1 的 1、2、3 MiB 档均在计时前失败，3 MiB 档报告 `bad allocation`。WildChat 50 万条比例档未测。 |
| 持续吞吐 | [24 ops/s 长测](#36-24-opss-持续写入实验)的结果随读取方式和轮次变化。[历史过载实验](docs/real-data-acceptance.md#读路径和过载)中，120 ops/s 的拒绝率为 53.58%，拒绝计零分后 Recall@10 为 44.891%。各批条件不同，持续吞吐上限待测。 |
| 对照与覆盖 | 预取对照还需固定初始图；40 秒维护对照各测一次。48、97 MiB 正式静态窗口及 95:5 混合负载仍待验收。 |
| 混合回归 | [历史配对实验](docs/evidence/phase2/mixed-paired/README.md)出现增量槽满和尾延迟波动。实验补丁未获采用，旧版测试通过记录不能代替当前提交的完整回归。 |
| 故障与平台 | 48 MiB [原批次](docs/real-data-acceptance.md#12-月-7-日-48-mib-原批次)曾发生目录移动失败。已补错误码和故障注入，原始原因仍未知。验证范围限本机 Windows x64，跨机器、跨架构及完全断网复现待验证。 |

## 5 构建、测试与复现

### 5.1 环境

第一次运行可以直接做 **48 条向量的 HTTP 演示**。示例会生成输入、构建索引、启动服务并核验重启后的数据，无需下载 SIFT1M 或构建外部 DiskANN。

- **工具链**：Windows x64、Visual Studio 2022 C++ 工具链及 Windows SDK、CMake 3.24+、Python 3.12。
- **Boost 1.78**：准备包含 `boost/json/src.hpp` 的头文件根目录。若已按项目环境脚本安装，CMake 会查找 `build/diskann/packages/boost/lib/native/include`。
- **磁盘**：示例构建配置要求输出盘在预留索引空间后仍有 **40 GiB** 可用。下文以 `D:/RecallFlow/runs` 为例，可替换为其他满足条件的路径。

### 5.2 构建

在仓库根目录打开 PowerShell。把 `$boost` 改成实际目录，然后构建示例需要的两个程序：

```powershell
$boost = 'D:/deps/boost-1.78/include'
cmake -S . -B build/windows -G 'Visual Studio 17 2022' -A x64 `
  "-DAGENT_IO_BOOST_INCLUDE=$boost"
cmake --build build/windows --config Release --target vector_build vector_service
```

运行[双客户端演示](tools/agent/check-http.py)：

```powershell
py -3.12 tools/agent/check-http.py `
  --binary build/windows/Release/vector_service.exe `
  --build build/windows/Release/vector_build.exe `
  --output-parent D:/RecallFlow/runs/http-demo
```

成功时会看到 `published=true nodes=48` 和 `HTTP and Engine timing (ns)`。打开 `evidence=` 所指目录中的 `service-receipts.jsonl`，可以看到同一 ID 的四条写入收据，序号从 `1` 连续到 `4`。脚本分别在正常关闭和强制结束进程后重启服务，核对上一次写入的内容与版本。

<details>
<summary>查看完整构建生成的四个命令行程序</summary>

| 可执行文件 | 用途 | 依赖 Boost |
| --- | --- | --- |
| `vector_build` | 离线索引构建，`--config build.json [--report report.json]` | 否 |
| `vector_bench` | 静态与动态评测，`--config run.json --output <新目录>` | 是 |
| `vector_tool` | 单次命令行 Engine 检查，`vector_tool <索引目录>` | 是 |
| `vector_service` | 常驻 HTTP 服务，`vector_service <索引目录> <端口或 0> [workers=4] [queue=16]` | 是 |

</details>

### 5.3 测试

完整回归使用两个独立的 Python 环境。先安装[评测依赖](evaluation/requirements.lock.txt)和 [LangChain 依赖](tools/agent/requirements.txt)，再让 CMake 注册对应测试。以下命令接续上一步的构建目录。

```powershell
py -3.12 -m venv .venv
py -3.12 -m venv build/agent-demo-venv
$evalPython = (Resolve-Path .venv/Scripts/python.exe).Path
$agentPython = (Resolve-Path build/agent-demo-venv/Scripts/python.exe).Path
& $evalPython -m pip install -r evaluation/requirements.lock.txt
& $agentPython -m pip install -r tools/agent/requirements.txt

cmake -S . -B build/windows `
  "-DAGENT_IO_TEST_PYTHON:FILEPATH=$evalPython" `
  "-DAGENT_IO_AGENT_TEST_PYTHON:FILEPATH=$agentPython"
cmake --build build/windows --config Release
ctest --test-dir build/windows -C Release --output-on-failure
```

<details>
<summary>核对 CTest 注册项数，或只运行维护、动态引擎和混合基准回归</summary>

下表是当前源码的**注册项数**。用 `ctest --test-dir build/windows -C Release -N` 查看清单；注册不代表运行通过。第 3.2 节的 22 项是历史候选 `072ca19` 的记录。

| 配置条件 | CTest 项数 |
| --- | ---: |
| 无 Boost、无 Python | 12 |
| 无 Boost，有评测 Python | 27 |
| 有 Boost 与评测 Python | 31 |
| 再加 LangChain Python | 33 |

重点回归可单独运行：

```powershell
ctest --test-dir build/windows -C Release -R "^(maintenance|dynamic_engine|benchmark_mixed)$" --output-on-failure
```

</details>

### 5.4 评测

[示例配置](configs/examples/)涵盖离线构建、静态查询、混合读写和工件检查。运行前替换向量、ID、图和输出目录的样例路径。完整 SIFT1M 实验还需 DiskANN 0.6.1 的 `build_disk_index`。数据快照、模型与逐步命令见[本机复现指南](docs/performance-closure-plan.md#5-本机复测命令)。

<details>
<summary>查看竞赛驱动、实验编排与独立评分命令</summary>

`vector_bench` 执行常规评测。竞赛驱动依次完成首建、在线测量、独立真值计算和同限恢复。每次使用新的输出目录，保留输入哈希、配置、轨迹、请求、收据、Job 记录与判定结果。 脚本成功后，还需按该批登记核对附加验收条件，见[正式判定步骤](docs/performance-closure-plan.md#正式判定步骤)。

```powershell
& $evalPython tools/benchmark/run-competition.py --help
& $evalPython tools/benchmark/run-performance-closure.py --help
# 将目录改为已经完成的评测目录
& $evalPython -m evaluation.check --run 'D:/RecallFlow/runs/example' --packed
```

</details>

### 5.5 常驻服务

要在演示脚本退出后继续使用索引，将 `$index` 设为上文 `evidence=` 目录下的 `index` 子目录。端口 `0` 让 Windows 自动分配端口，启动成功后终端会显示实际监听地址。

```powershell
$index = 'D:/RecallFlow/runs/http-demo/service-替换为实际编号/index'
.\build\windows\Release\vector_service.exe $index 0
```

[HTTP 接口说明](docs/http-service.md)列出了请求字段、写入收据和错误码。搜索用 `POST /v1/search`，点读用 `POST /v1/get`，插入或更新用 `POST /v1/upsert`。在启动终端按 `Ctrl+C` 可停止服务。要通过 HTTP 关闭，需在启动前设置 `RECALLFLOW_STOP_TOKEN`。

<details>
<summary>查看全部端点和 LangChain 演示</summary>

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| `GET` | `/v1/ready` | 检查服务状态 |
| `GET` | `/v1/stats` | 查看发布与检查点序号、增量积压、合并次数和维护失败次数 |
| `POST` | `/v1/search` | 向量检索 |
| `POST` | `/v1/get` | 读取指定 ID |
| `POST` | `/v1/insert` | 插入新 ID |
| `POST` | `/v1/upsert` | 插入或更新 ID |
| `POST` | `/v1/shutdown` | 安全停止服务 |

完成第 5.3 节的依赖安装后，可用 LangChain 适配器执行相同的写入与恢复检查：

```powershell
& $agentPython tools/agent/check-http.py `
  --binary build/windows/Release/vector_service.exe `
  --build build/windows/Release/vector_build.exe `
  --output-parent D:/RecallFlow/runs/langchain-demo `
  --langchain
```

</details>

### 5.6 排错

<details>
<summary>按错误信息查找解决方法：磁盘空间、构建、测试、评测与 HTTP</summary>

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| `Not enough free disk for the build` | 输出盘未满足构建配置的空间预留 | 将 `--output-parent` 指向空闲空间超过 40 GiB 且足以容纳新索引的分区 |
| CMake 提示 `vector_bench, vector_tool and vector_service disabled` | 未找到 Boost 1.78 头文件 | 设置 `AGENT_IO_BOOST_INCLUDE` 后重新配置 |
| CTest 项数少于 5.3 节对应配置的预期值 | 配置阶段未找到 Boost、评测 Python 或 LangChain Python | 按 5.3 的配置条件补齐 `AGENT_IO_BOOST_INCLUDE`、`AGENT_IO_TEST_PYTHON`、`AGENT_IO_AGENT_TEST_PYTHON` 后重新配置 |
| 外部 DiskANN 构图工具报路径错误 | 工作目录含非 ASCII 字符，构图工具使用窄字符路径 | 在新的 ASCII 路径下检出并保持文本输入为 LF；原生 Engine 与 HTTP 服务本身支持 Unicode 路径 |
| `py` 启动的解释器缺少 NumPy | 本机默认 `py` 选中的解释器不是评测环境 | 用 `py -3.12 -m venv` 建环境后，一律使用该环境的绝对路径 |
| `Enter-VsDevShell` 因代理环境变量报错 | 环境变量名称仅大小写不同 | 在临时构建终端移除各拼写的 `HTTP_PROXY`、`HTTPS_PROXY` 后再加载开发环境 |
| 终端找不到 CMake 或 CTest | 未加载 Visual Studio 开发环境 | 直接调用随 Visual Studio 安装的 CMake，或用 `--cmake`、`--ctest` 指定可执行文件 |
| 评测报配置错误而非重采样 | `workload` 的三个读写分数与轨迹不一致 | 按轨迹实际条数修正配置；轨迹固定后不得重新采样 |
| `recover.log` 为空或报告写入失败 | 恢复程序可能已续写，但没有输出完整报告 | 保留原始索引、WAL 和收据，先核对序号，在独立副本上复验；不要直接在原索引上重放旧账本 |
| HTTP 返回 409 / 503 / 504 | 重复插入、过载或需要恢复、引擎期限耗尽 | 按 [HTTP 接口说明](docs/http-service.md) 的 `code` 与 `write_effect` 处理；响应丢失或返回 `may_have_applied` 时先核对实际版本和序号再决定是否重试 |

</details>

## 6 仓库结构

| 想了解的内容 | 源码与工具 |
| :--- | :--- |
| API 如何进入引擎 | [公开头文件](include/agent_io/) · [Engine 接口](include/agent_io/engine.hpp) · [查询与维护实现](src/engine/) |
| 从磁盘检索并找回最新版本 | [图索引与版本目录](src/index/) · [块缓存和 WAL](src/storage/) · [离线构建](tools/build/) |
| 连接 Agent | [HTTP 服务、客户端和 LangChain 适配器](tools/agent/) |
| 执行实验与独立评分 | [C++ 基准](src/benchmark/) · [实验驱动](tools/benchmark/) · [Python 评分](evaluation/) · [配置样例](configs/examples/) |
| 追溯实现和验证 | [回归用例](tests/) · [契约检查](tools/contracts/) · [Windows 环境与 DiskANN 补丁](tools/environment/) · [实验工件](docs/evidence/) |

## 7 许可证

团队自有源代码、脚本、构建配置和运行配置按 [Apache License 2.0](LICENSE) 发布。

本 README、`docs/` 中的团队原创文档、汇报幻灯片和作品解说视频按 [CC BY-SA 4.0](LICENSE-docs) 发布。赛题任务书整理件、第三方代码、外部数据集、模型和引用材料保留各自的权利和许可证，具体说明见 [第三方依赖和许可证](docs/third-party.md)。

[返回文档索引 ↑](#文档索引)
