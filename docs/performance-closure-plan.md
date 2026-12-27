# RecallFlow 本机复现与性能实验指南

本机复现入口、工具参数和历史诊断集中在本页。正式跑次已完成的档位和当前待验项目见[真实数据验收](real-data-acceptance.md)与[验收矩阵](acceptance-matrix.md)。第 1–4 节保留形成当前配置时的历史测量与诊断依据；新复现从第 5 节开始。

所有测试、基准、正式验收和发布复现均在当前 Windows 本机执行。第 5 节的跑批入口可复跑基线，也可在候选版上跑完整矩阵。

## 1. 历史结果与正式目标

SIFT1M 初始载荷为 100 万条 128 维 float32 向量，共 512,000,000 B。按初始原始向量载荷计算，10%、15%、20% 三档分别向下取整为 48、73、97 MiB。正式主组使用 73 MiB、8 个 worker、80:20 读写比、10 ops/s、固定种子 20261128。写入由 Insert 和 Upsert 各占一半。 [计量和实验口径](requirements.md#6-评测默认口径)

| 指标 | 历史 30 分钟长跑 | 修复后 240 秒试跑 | 73 MiB 主组通过线 |
| --- | ---: | ---: | ---: |
| Recall@10 | 97.57% | 97.51% | ≥85% |
| 查询 QPS | 7.999 | 约 8.00（1,920 条查询 / 240 秒） | ≥7.6 |
| 查询 P99 | 2,812.07 ms | 107.03 ms | ≤750 ms |
| 写入 P99 | 2,708.30 ms | 18.07 ms | ≤400 ms |
| 引擎逻辑写放大 | 764.51× | 15.69× | ≤128× |
| 拒绝率 | 0% | 0% | ≤1% |
| 排空时间 | 249.41 ms | 13.83 ms | ≤2,000 ms |

历史长跑触发了 868 次检查点和 854 次合并，其中 840 次检查点只刷了 1 或 2 条。修复后，合并只处理已落盘段，维护循环按行数和配置的停顿规则触发检查点。其后 240 秒试跑满足原登记性能线，完成一次合并，并在同一限额下恢复 480 条写入后续写。12 月 6 日长跑进一步发现维护预算超限的反复重试问题，修复后三次正式重复均无维护失败。[历史跑次和缺陷记录](real-data-acceptance.md#12-月-6-日正式动态主组) · [最新正式结果](real-data-acceptance.md#12-月-6-日正式动态主组)

主组还要求采样待写请求峰值 ≤16、采样合并积压峰值 ≤71,680 B。每个正式跑次至少测量 30 分钟，完成至少三次合并，观察到成功查询与确认写入的 API 调用区间重叠，并通过 73 MiB 同限恢复。Recall@10 门槛来自题面，其余数值和重复次数沿用团队预登记。最新三轮 Recall@10 为 96.855%–97.003%，查询 P99 为 100.17–116.99 ms，写入 P99 为 17.05–17.29 ms，查询 8 QPS，写放大 47.00×，各完成 32 次合并并通过同限恢复。[通过线原件](evidence/stage8-formal/sift1m-15-thresholds.json) · [正式动态主组](real-data-acceptance.md#12-月-6-日正式动态主组)

## 2. 实施顺序

```mermaid
flowchart TD
    A["本机 Release 回归与 240 秒试跑"] --> B["73 MiB 主组 30 分钟复测"]
    B --> C{"单轮指标、合并和恢复都通过？"}
    C -->|是| D["完成三次正式重复"]
    C -->|否| E["定位排队、锁、WAL、合并、读 I/O 或内存瓶颈"]
    E --> F["单项优化、回归和同条件短对照"]
    F --> B
    D --> G["扩展内存档、并发、消融与 Agent 组"]
    G --> H["归档证据，复现并冻结版本"]
```

数据准备和 Agent 语料盘点安排在正式计时窗口之外。单轮结果通过后，可用同一候选版本继续后两次。代码或有效配置改变时，重新归档基线和对照，正式通过以同一候选版本的重复结果为准。

## 3. 诊断与代码改造

### P0 观测排队和维护开销

复用原始请求记录中的 `scheduled_ns`、`api_start_ns` 和 `completed_ns`，分别计算排队时长、API 内耗时和端到端延迟。性能通过线沿用现有脚本的成功请求端到端 P99 口径，同时单列拒绝、超时和失败。按同一测量时钟关联请求和维护事件。 [评测协议](evaluation-protocol.md) · [计时与采样实现](../src/benchmark/runner.cpp)

| 路径 | 需要采集的指标 | 指标指向的下一步 |
| --- | --- | --- |
| 查询 | 视图锁等待、图遍历、版本查找、需求读排队与完成等待 | 判断先缩小锁范围、减少跨段查找，还是调读 I/O |
| 写入 | 准入、视图锁等待、版本查找、WAL 追加及同步、内存发布 | 判断等待来自排队、磁盘同步还是独占区 |
| 检查点 | 捕获记录数、去重后行数、构图、写盘、清单切换和重开 | 识别过碎的刷盘批次或过长的独占区 |
| 合并和回收 | 段 ID 与大小、输入输出行数和字节、构图耗时、待回收段、失败原因 | 识别重复重写、构图瓶颈及段槽耗尽 |
| 读调度和缓存 | 有效驻留字节、命中、淘汰、需求与后台槽等待、预取提交/消费/提前就绪 | 比较前台等待与后台进度，验证预取收益 |

先用现有工件拆分延迟，再按缺失项加计数。新增采样用固定容量或累计计数，在短对照中检查开销。保留原 `merge_backlog_bytes` 通过线用于同口径比较，同时单列等待整理的磁盘段和待回收字节。当前 `merge_backlog_bytes` 统计的是已确认但尚未落段的内存增量。 [引擎统计](../src/engine/engine.cpp)

跑批会生成 `diagnostics.json`，按操作和终态列出排队、API 内耗时和端到端 P50、P95、P99，以及每分钟的请求分布。候选版的资源采样附带段数、最近一次检查点和合并的输入输出行数、构建和落盘合计耗时、缓存及预取计数。待合并和待回收空间按已知图文件字节记录。可以从已有或中止跑次重建诊断，未完整写出的 JSONL 末行会单独标记。 [诊断入口](../tools/benchmark/performance_diagnostics.py)

### P0 控制增量合并写放大

当前正式主组采用每 96 条固定检查点和增量段阈值 4。配置入口见[竞赛驱动](../tools/benchmark/run-competition.py)，历史维护消融见[开发记录](development-record.md#维护与恢复对照)。

1. 对照 64、96、112 条的检查点阈值，每次只改一个参数。记录未刷盘记录峰值、查询扫描增量的成本、段数和确认写入速率。
2. 若较大的增量段反复重写，优先合并大小相近、可成组的增量段。按输入行数、估算输出字节、构图成本和工作区预算筛选候选。段槽将满时，挑选能释放槽位且符合预算的组。活动段、待回收段和合并输出共同受磁盘段预算约束。
3. 若积压持续上涨，区分预算不足、旧段被租约占用、后台额度不足和构图太慢。按积压和前台等待安排维护。资源持续不足时实施有界背压或显式拒绝，并记录原因。
4. 若构图占用主要 CPU 时间，再比较更小的有界合并组和可扩展构图。当前精确构图成本随组内行数平方增长，改变构图算法后需重测召回。

用相同轨迹比较逻辑写放大。分列 WAL、检查点及合并写字节，分母为确认写入的原始向量字节。同时报告段数、积压趋势、读写 P99 和合并次数。改造后核对跨合并查询的版本与快照，并在同限重启后读回每个成功写入 ID 的最新版本。 [合并与发布实现](../src/engine/engine.cpp) · [构图实现](../src/index/graph.cpp)

### P0 缩短读写共同持锁时间

查询持有共享视图锁执行图搜索和版本核对，写入在视图独占区执行版本查找、WAL 追加与同步。检查点和合并的构建已在视图独占区之外进行，发布和新视图采纳仍需独占。观测指向某一段时，优先缩小该段。 [查询、写入及维护入口](../src/engine/engine.cpp)

```mermaid
flowchart LR
    Q["查询捕获快照和文件租约"] --> R["释放视图锁后读取并检索"]
    W["串行写入协调"] --> S["追加 WAL 并持久化"]
    S --> P["在短临界区发布版本"]
    M["后台构建并验证新段"] --> P
    P --> N["后续查询捕获新视图"]
```

- 发布阶段耗时高时，先把新段准备、打开和可提前完成的校验移出视图锁。保留提交时的代次检查，按既有协议持久化清单并切换 `CURRENT`。
- 查询持锁时间主导时，查询捕获带引用的不可变视图、适配器和段文件后释放视图锁。为增量提供稳定的冻结页或分段租约。当前 `RetirePrefix` 会移动记录，需等旧查询释放引用再回收或复用，并把旧视图占用计入预算。
- WAL 同步主导且写请求有重叠时，再实现有界 Group Commit。限定批量行数和最长等待时间，按序分配序号并追加 WAL，持久化并发布后才返回成功收据。同步结果不确定时沿用 `may_have_applied` 和恢复流程。

回归覆盖多写者、确认后可见、同一 ID 重复更新、旧快照跨合并、清单发布失败和进程终止后的恢复续写。 [增量层实现](../src/index/delta.cpp) · [存储协议](storage-protocol.md)

### P1 优化读路径

| 测量信号 | 改动与对照 |
| --- | --- |
| 相同预算下有效驻留字节偏低 | 用有界对齐块池减少逐块分配与对齐开销。对照实际驻留、命中和需求读字节 |
| 扫描或预取挤出热点 | 对照 CLOCK 准入规则。后台扫描已避免淘汰查询缓存，优先测前台扫描和预取的影响 |
| 跨段版本查找占据较多耗时 | 比较段级 ID 范围或有界 Bloom Filter。仅跳过能够确定不存在该 ID 的段 |
| 下一跳预取的消费率或提前就绪率偏低 | 在相同缓存、候选预算、轨迹和维护策略下对照 0、2、4、8 块，比较读量和查询 P99 |
| 需求读与合并争用磁盘 | 在现有需求读预留与后台保留槽的基础上调整后台读并发，检查合并能否持续推进 |

读路径依次对照同步直读、同步加 CLOCK、IOCP 加 CLOCK 和启用有界预取。在相近召回下比较时延与 I/O。历史对照汇入[开发记录](development-record.md#读路径对照)，当前实现见[缓存和调度代码](../src/storage/optimized_block_reader.cpp)。

### P0 降低基准和引擎的内存开销

基线 CLI 的配置与流缓冲预约为 64 KiB 加配置文件大小的 8 倍，固定轨迹按每事件 512 B 预约。竞赛驱动把 Job 限额的约 80% 分给内部预算，工作区约占内部预算的 55%。73 MiB 档工作区约 32.12 MiB，基线的 30 分钟、40 ops/s 轨迹预约已超过该工作区。 [CLI 与轨迹加载](../tools/benchmark/main.cpp) · [竞赛预算分区](../tools/benchmark/run-competition.py)

| 30 分钟投递速率 | 请求数 | 基线轨迹预约 |
| ---: | ---: | ---: |
| 10 ops/s | 18,000 | 8.79 MiB |
| 20 ops/s | 36,000 | 17.58 MiB |
| 40 ops/s | 72,000 | 35.16 MiB |
| 120 ops/s | 216,000 | 105.47 MiB |

候选版在测量前核验轨迹并写入临时文件，每次供给 128 条。轨迹工作区预约为 256 KiB，任意操作 ID 的唯一性以磁盘归并核验。查询和写入向量直接读入最终缓冲。写入请求多于载荷池时，轨迹复用相同的向量行。请求池和结果池仍计入共享工作区，32、64 worker 使用能覆盖相应并发的结果池。用 `summary.json` 核对供给、到达延迟和分项预约，并用独立计分和同限恢复核对提交语义。 [轨迹校验](../tools/benchmark/config.cpp) · [请求执行](../src/benchmark/runner.cpp)

1. 将固定轨迹改为有界分块读取。测量前校验哈希、操作 ID 唯一性、到达顺序、负载行号和计数。对已有任意 ID 的轨迹，可用有界外排核验唯一性。
2. 测量时复用有界的请求、终态和结果缓冲。比较改造前后的请求顺序、定时精度、拒绝计数、写入收据和独立召回，并采集供给端等待。
3. 按查询并发、候选数和增量规模计算工作区需求，分列轨迹、查询、缓存、维护和队列的预约。上调并发前，先测剩余工作区及内存拒绝。
4. 基准、在线引擎和后台维护共享在线 Job。恢复使用相同实际字节限额，首建使用独立 Job 并单列峰值。记录 Job 峰值、私有提交、工作集和系统缓存观测范围。 [内存与恢复判定](acceptance-matrix.md)

## 4. Agent 真实数据组

原 OASST1 起始集有 11,153 条 384 维向量，载荷约 16.34 MiB，对应 1、2、3 MiB 三个实际限额。历史裸启动提交峰值约 2.57 MiB，3 MiB 实际负载在计时前报内存分配失败。48 MiB 诊断档的 Recall@10 为 99.06%，完成恢复和续写。原比例档保留失败记录，用于检验固定内存开销的后续改进。 [Agent 比例限额记录](real-data-acceptance.md#agent-比例限额)

| 初始数据 | 原始 float32 载荷 | 10% 实际限额 | 15% 实际限额 | 20% 实际限额 |
| --- | ---: | ---: | ---: | ---: |
| OASST1，11,153 条 × 384 维 | 17,131,008 B | 1 MiB | 2 MiB | 3 MiB |
| 建议扩展组，500,000 条 × 384 维 | 768,000,000 B | 73 MiB | 109 MiB | 146 MiB |

扩展组采用锁定的 WildChat-1M 快照，筛选至少两轮的英文会话。对话按内容哈希去重，并按会话划分初始记忆、写入与保留查询。目标为 500,000 条初始向量和各 2,048 条保留查询、写入向量。导入时核验 14 个 Parquet 分片的 SHA-256，沿用锁定的 BGE 编码和归一化。扩展组单独登记为团队实验，按同一限额比例、独立快照真值和恢复口径判定。 [数据和模型版本](third-party.md#评测数据与模型) · [Agent 数据准备代码](../tools/benchmark/prepare-data.py)

先将锁定的 WildChat 分片放入本地快照目录，在本机的编码环境安装 `pyarrow==20.0.0`。下面命令依次盘点语料、编码演练子集、准备全量输入。每次使用新输出目录。盘点会在 `selection.json` 记录各分区的已选会话和行数。

```powershell
$encoder = 'D:/recallflow/encoder-venv/Scripts/python.exe'
$prepare = 'D:/recallflow/candidate/tools/benchmark/prepare-data.py'
$wildchat = 'D:/datasets/WildChat-1M/f12f35c1a0a6084770f68fa40a6167d36b1984e1'
$model = 'D:/models/bge-small-en-v1.5/5c38ec7c405ec4b44b94cc5a9bb96e735b38267a'

& $encoder $prepare agent-wildchat --source $wildchat --inventory-only --output 'D:/recallflow/data/wildchat-inventory'
if ($LASTEXITCODE -ne 0) { throw 'WildChat 盘点未达到目标' }
& $encoder $prepare agent-wildchat --source $wildchat --model $model --rows 4096 --heldout-rows 128 --output 'D:/recallflow/data/wildchat-subset'
if ($LASTEXITCODE -ne 0) { throw 'WildChat 子集编码失败' }
& $encoder $prepare agent-wildchat --source $wildchat --model $model --output 'D:/recallflow/data/wildchat-full'
```

可用子集和 `run-competition.py --fixture-mib 48` 做正确性与首建演练。正式测试先测 15% 档以锁定吞吐和时延口径，再验证 10%、20%。轨迹覆盖多会话、热点迁移、突发写入和近期记忆回查。原始 OASST1 和扩展组各自报告指标。

<a id="5-本机复测命令"></a>

## 5. 本机复测命令

在本机 Windows 的 ASCII 路径下用 LF 检出目标版本。准备 Visual Studio 2022 x64、锁定的 Boost 1.78 头文件、DiskANN 0.6.1 原生构图程序及项目锁定的 Python 环境。评测依赖和 LangChain 示例依赖可使用各自的虚拟环境。各组依次运行，正式计时期间避免并行构建、编码或运行其他基准。[项目构建说明](../README.md#51-环境) · [历史环境记录](real-data-acceptance.md#历史复现环境)

本机默认 `py` 可能选择没有 NumPy 的解释器。可用 `py -3.12 -m venv D:/recallflow/venv` 创建评测环境，安装锁定依赖后使用下方的 `$python`。若 `Enter-VsDevShell` 因代理环境变量的名称仅大小写不同而报错，在临时构建终端先移除各拼写的 `HTTP_PROXY`、`HTTPS_PROXY` 再加载开发环境。使用下面的 Visual Studio CMake 生成器时，也可从普通终端直接运行随 Visual Studio 安装的 CMake。

将下面的路径换成本机实际位置。先用后面的手工命令准备已核验的 SIFT1M 输入。以候选目录中的跑批入口驱动独立的基线检出。默认的 `main` 先跑 Debug 和 Release 回归、240 秒试跑，再逐轮执行三次 30 分钟复测。首轮未通过时会保留状态和工件并结束主组。

```powershell
$runner = 'D:/recallflow/candidate/tools/benchmark/run-performance-closure.py'
$python = 'D:/recallflow/venv/Scripts/python.exe'
$commonArgs = @(
    '--boost', 'D:/deps/boost-1.78/include',
    '--diskann', 'D:/diskann/x64/Release/build_disk_index.exe',
    '--agent-python', 'D:/recallflow/agent-venv/Scripts/python.exe',
    '--sift', 'D:/recallflow/data/sift1m'
)
& $python $runner @commonArgs --suite main --source 'D:/recallflow/baseline' `
    --commit 0e095e5c2f358299a401941d89b423f5aa907c2f `
    --output 'D:/recallflow/results/baseline-0e095e5-01'
```

复现 `1203f21` 历史正式批次时，将 `--source` 指向该提交的干净检出，同时将 `--commit` 设置为完整提交号，使用新的输出目录。复现发布候选 `072ca19` 时同样指定该候选的干净检出和完整提交号。仅跑候选版试跑时追加 `--case pilot`。缺少 LangChain 环境时可先跑其余回归，完整回归需提供 `--agent-python`。终端找不到 CMake 或 CTest 时，使用 `--cmake` 和 `--ctest` 指定可执行文件。

扩展组使用下表的 `--suite`。用 `--list-cases` 查看组名，重复提供 `--case` 可选择多组。正式扩展组先将各组登记文件以 `<组名>.json` 放入 `--registrations` 指向的目录，字段沿用主组登记文件。每次指定新的 `--output`。

| `--suite` | 执行安排 |
| --- | --- |
| `memory` | 三档静态与 80:20 混合，以及 73 MiB 的 95:5 混合 |
| `capacity` | 1、8、32、64 worker × 10、20、40、80、120 ops/s。用 `--workers`、`--rate` 补测相邻档 |
| `ablation` | 同步直读、同步加 CLOCK、IOCP 加 CLOCK，以及 IOCP 下 2、4、8 块预取 |
| `agent` | OASST1 与 WildChat 各按 15%、10%、20% 执行。分别用 `--oasst`、`--wildchat` 指定输入 |
| `diagnose` | 固定配置下对照每 64、96、112 条检查点，各 240 秒 |

跑批根目录的 `batch.json` 会记录源码提交、二进制与工件哈希、每个阶段的命令、退出码和判定。诊断中的 `trace_body_sha256` 可在保持输入哈希一致时核对不同跑次的轨迹。接近容量边界时，按相邻实测档查看 `capacity_boundaries`，并用各轮的 Job、拒绝和恢复证据确认原因。 [跑批入口](../tools/benchmark/run-performance-closure.py) `batch.json` 的 `pass` 表示驱动检查通过，附加条件见[正式判定步骤](#正式判定步骤)。

手工逐轮执行时使用下列命令。SIFT1M 的源目录和压缩档使用同一套已核验的公开数据。每次重跑更新 `$batch`，为每个跑次使用新输出目录。

```powershell
$repo = 'D:/recallflow/source'
$build = 'D:/recallflow/build'
$bin = "$build/Release"
$boost = 'D:/deps/boost-1.78/include'
$diskann = 'D:/diskann/x64/Release/build_disk_index.exe'
$python = 'D:/recallflow/venv/Scripts/python.exe'
$agentPython = 'D:/recallflow/agent-venv/Scripts/python.exe'
$data = 'D:/recallflow/data/sift1m'
$batch = 'baseline-0e095e5-01'
$results = "D:/recallflow/results/$batch"
$registration = "$repo/docs/evidence/stage8-formal/sift1m-15-thresholds.json"

Set-Location -LiteralPath $repo
git rev-parse HEAD
cmake -S $repo -B $build -G 'Visual Studio 17 2022' -A x64 `
    "-DAGENT_IO_BOOST_INCLUDE=$boost" "-DAGENT_IO_TEST_PYTHON=$python" `
    "-DAGENT_IO_AGENT_TEST_PYTHON=$agentPython"
if ($LASTEXITCODE -ne 0) { throw 'CMake 配置失败' }

foreach ($configuration in @('Debug', 'Release')) {
    cmake --build $build --config $configuration
    if ($LASTEXITCODE -ne 0) { throw "$configuration 构建失败" }
    ctest --test-dir $build -C $configuration --output-on-failure
    if ($LASTEXITCODE -ne 0) { throw "$configuration 回归失败" }
}

if (-not (Test-Path -LiteralPath "$data/dataset.json" -PathType Leaf)) {
    & $python "$repo/tools/benchmark/prepare-data.py" sift1m `
        --source 'D:/datasets/sift' --archive 'D:/datasets/sift.tar.gz' --output $data
    if ($LASTEXITCODE -ne 0) { throw 'SIFT1M 准备失败' }
}

$common = @(
    '--dataset', $data, '--binaries', $bin, '--diskann', $diskann,
    '--percent', '15', '--workers', '8', '--read-percent', '80', '--rate', '10',
    '--seed', '20261128', '--backend', 'windows_iocp', '--cache', 'clock',
    '--prefetch', '4', '--candidates', '64', '--fixed-checkpoint',
    '--checkpoint-rows', '96', '--segment-budget', '4',
    '--build-mib', '4096', '--build-threads', '6',
    '--registration', $registration
)

& $python "$repo/tools/benchmark/run-competition.py" @common `
    --run "$results/pilot-001" --run-id pilot-001 --duration-ms 240000
if ($LASTEXITCODE -ne 0) { throw '短跑未通过，请分析跑次目录中的工件' }

foreach ($repeat in 1..3) {
    $runId = "formal-$repeat"
    & $python "$repo/tools/benchmark/run-competition.py" @common `
        --run "$results/$runId" --run-id $runId --duration-ms 1800000 --formal
    if ($LASTEXITCODE -ne 0) { throw "正式跑次 $runId 未通过" }
}
```

竞赛入口逐轮首建、在线测量、离线计算真值并在同限下重启核对。首建和离线计分在在线测量窗口之外执行。消融使用同一经校验的第 1 代索引时，为各组复制独立索引并记录源构建哈希。现有竞赛入口按上例会逐轮首建。 [竞赛驱动执行路径](../tools/benchmark/run-competition.py)

### 正式判定步骤

1. 保存每轮退出码及 `competition.json`。核对 `evaluation_verdict`、含失败和拒绝的正式召回、`threshold_failures` 与 `gate_failures`，确认动态轮次的读写重叠、合并次数和同限恢复。
2. 按**该批预登记文件**复核未由驱动自动判定的条件，包括有效配置、时长、完整终态、Job 限额和维护失败次数。逐项记录要求、实际值和证据路径。历史批次另有 `formal-gates.json` 时一并核对。
3. 保存独立结论。任何必需条件未过或缺少证据，都不能计入正式通过轮次。后续复跑另列，保留原轮判定。

例如，[48 MiB 原批次登记](evidence/stage8-formal/20261207-memory-formal/sift1m-10-thresholds.json)要求维护失败为零。第 2 轮的[驱动结果](evidence/stage8-formal/20261207-memory-formal/48mib-formal-002/competition.json)中两项失败列表均为空，但维护失败 1 次，[独立判定](evidence/stage8-formal/20261207-memory-formal/48mib-formal-002/formal-gates.json)为失败。

## 6. 扩展实验与通过条件

| 批次 | 实验 | 关闭条件 |
| --- | --- | --- |
| 回归 | Debug / Release，覆盖维护、动态、WAL、混合基准、HTTP 和 LangChain | 目标提交在本机通过，保存构建与测试日志 |
| 主组试跑 | SIFT1M，73 MiB，80:20，240 秒 | 达到原登记性能线，完成同限恢复，记录维护进度 |
| 主组正式 | 同配置 3 次，每次至少 30 分钟 | 每次达到全部登记门槛，有真实读写重叠、至少三次合并和同限恢复 |
| 内存对照 | 48、73、97 MiB，纯查询及混合，补代表性 95:5 组 | 静态采用 60 秒预热、300 秒测量。动态按正式配置复测，逐组核对峰值、召回与终态 |
| 并发与过载 | 1、8、32、64 worker，分开扫 10、20、40、80、120 ops/s，必要时加测相邻速率 | 找出最后满足预登记条件的可持续档和紧邻的首个过载档。保留吞吐、拒绝、超时、积压、排空和恢复结果 |
| 读写消融 | 同步直读、CLOCK、IOCP、预取，固定检查点、合并策略和后台读配额 | 固定环境、数据、负载及确认语义，在相近召回下比较读写收益，保留退化结果 |
| Agent | 10%、15%、20% 的真实会话工作集 | 在各实际 Job 限额内完成热点混跑、独立计分及同限恢复 |
| 发布复现 | 在本机用干净检出和新依赖环境构建候选版，运行离线演示并复核工件 | 已于 2026 年 12 月 9 日完成，见[候选复验](submission-guide.md#本机候选复验) |

各负载组开始正式测量前单独登记 QPS、P99、写放大、拒绝和排空目标。高并发长跑若先触及基准自身的轨迹或结果队列预算，记录具体资源瓶颈，修复后再测引擎容量。[正式实验口径](requirements.md#6-评测默认口径)

每轮记录目标提交和二进制哈希、系统与 SSD 环境、数据和轨迹哈希、有效配置、进程退出码、在线和恢复 Job 记录。保留请求日志、收据、资源采样、独立真值、`evaluation.json` 和 `competition.json`，包含失败或中止跑次已写出的工件。复核已有工件时在副本上运行 `python -m evaluation.check --run <跑次目录> --packed`。

### 当前覆盖状态

- [12 月 15 日短测复核](evidence/20261215-supplement/README.md)：`2a1be8f` 在 73 MiB、8 worker 下测到 24 ops/s，尚未找到过载档。确定持续吞吐还需要提高投递速率，对相邻通过档和过载档各做 3 轮 30 分钟验证。
- 20 ops/s 首轮缺少恢复输出，复跑通过。`d36224e` 已修复报告写入失败时误报成功的问题，原轮触发原因未确定。复验需从独立副本开始，先核对 WAL 是否已有续写记录。
- 预取 0/4 块各完成 3 轮 240 秒短测。复测时从同一只读首建快照分别复制干净工作目录，核对初始图、输入与轨迹哈希，分别登记两臂配置，交错执行并记录读写重叠和合并进度。

- SIFT1M 48、73、97 MiB 的正式 80:20 混合档均各有三轮通过并完成同限恢复；版本与结果见[正式验收表](real-data-acceptance.md)。
- `072ca19` 的本机候选复现、Release 和复建后 Debug 回归、HTTP/LangChain 演示已于 2026 年 12 月 9 日完成，见[候选复验记录](submission-guide.md#本机候选复验)。
- WildChat 4,096 条为短时子集演练，50 万条扩展组未测；OASST1 三个比例档均在计时前失败。
- 并发容量阶梯、95:5 正式组及重复长时 Agent 比例验收待补，详见[验收矩阵](acceptance-matrix.md#5-逐项证据索引)。
