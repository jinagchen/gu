# 第四阶段静态检索与基准

记录同步存储和静态基准的交付，以及真实 Engine 的静态检索闭环。

[A 侧同步存储](#a-侧同步存储) | [A 侧并发基准](#a-侧并发基准) | [B 侧静态检索与独立评测](#b-侧静态检索与独立评测)

## A 侧同步存储

日期：2026 年 11 月 12 日。本记录保留同步存储首批交付范围；当时静态 Engine 未接通。沿用 API-1.2，在 [synchronous_storage.hpp](../include/agent_io/synchronous_storage.hpp) 添加工厂，不修改 B 的索引与动态接口。

### 已实现

- `CreateResourceGovernor`：验证预算和溢出；非阻塞预约；引用共享计费；查询/重建模式原子切换及失败保持原模式；预约令牌可晚于 governor 释放。
- `CreateSynchronousFileRegistry`：只打开既有不可变文件；Windows 文件身份及硬链接去重；进程单调 FileId；有限注册数；缺失文件、退休文件和系统错误处理。
- `AllocateReadBuffer`：稳定对齐内存；分配前计费；先释放内存再释放预约；支持 workspace/cache 分区。
- `CreateSynchronousReadBackend`：同步 `ReadFile`、地址/范围/长度验证、文件级指针串行化、在途 ID/重叠缓冲拒绝、容量上限、锁外恰好一次完成回调、排空及关闭准入。
- `CreateSynchronousBlockReader`：按输入顺序返回只读租约；批内重复复用；并发同块共享在途读取；失败整批返回；整批载荷先预约；等待者超时；租约固定文件、缓冲和计费。返回块固定输出数组的保守计费直到最后引用释放。
- 实例累计后端读取提交数、完成字节和错误数。完成字节包括失败请求实际传输的字节，不冒充设备物理读取量。
- DiskANN 探针使用本次存储库，持有块租约再复制到依赖缓冲，不再借用依赖缓冲给后端填充。

缓存、预取关闭，合法预取返回 dropped；后台读取返回 unsupported，避免把尚未实现的维护公平调度描述为通过。同步内核调用不能抢占，执行读取的线程在系统调用返回后检查期限；共享等待者可按期限提前返回。Drain 停止准入并等待回调结束，不等待外部块租约释放；一个 BlockReader 应独占其后端的排空责任。

退休文件在仍有引用时保留；无外部引用后 `CollectRetired` 返回 unsupported 并保留文件。根据 STORAGE-A-1，Windows 发布/恢复故障验收前不启用自动删除。注册表受容量上限约束，退休条目继续占用额度；应由 Engine 长期持有一个注册表，不能通过重建注册表绕开退休约束。

内部计费包括保守的对象、控制块、容器节点和对齐开销，不是分配器实测上界或官方物理内存合规证明。依赖 PQ、scratch 和进程其余分配仍须由 B 计量并结合外部 Job 约束。本次未接入完整 Engine 的查询/重建准入。

### 验证

MSVC C++20，`/W4 /WX /permissive- /EHsc`。Release 全部构建及 Debug 存储/声明/环境目标构建通过；两种配置 CTest 各 4/4。Python 第三阶段契约检查通过，23 个正反例通过。

[C++ 存储测试](../tests/storage/synchronous-storage-test.cpp)覆盖预算耗尽与释放、模式切换失败及回退、文件身份别名、正常 buffered/direct 读取、范围/长度/对齐错误、并发偏移安全、回调计数、重叠缓冲、在途容量、排空、退休后的旧引用、真实 ReadFile 错误、批次顺序/重复、共享等待者超时和短完成不发布。短完成由测试后端注入；真实系统调用失败使用只读页作为目标，验证错误及原生错误码传播。

[集成检查脚本](../tools/storage/check-synchronous-storage.py)复用阶段二的 4096 条、32 维、128 查询数据，但直接从原始向量以 float64 距离独立计算答案。两次新进程加载 Recall@10=1.0，结果一致，与原探针结果一致；适配器故障注入正确退出失败。每轮使用 128 MiB Job 提交限额，实际计量及哈希见[证据](evidence/stage4-a-storage/summary.json)。这不是正式规模化召回或内存比例验收。

最终原始结果、日志和计量保存在 `runs/stage4-a-storage-final-20261112`，阶段二原始工件保持原样。证据记录本次最终实现、测试及检查脚本的源码哈希。

```powershell
$cmakeExe = 'C:\Program Files\Microsoft Visual Studio\2022\Community\Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin\cmake.exe'
$ctestExe = Join-Path (Split-Path $cmakeExe) 'ctest.exe'
& $cmakeExe --build build/windows --config Release
& $cmakeExe --build build/windows --config Debug --target synchronous_storage_test agent_io_contracts windows_environment_probe job_runner
& $ctestExe --test-dir build/windows -C Release --output-on-failure
& $ctestExe --test-dir build/windows -C Debug --output-on-failure
.\.venv\Scripts\python.exe tools/storage/check-synchronous-storage.py `
  --fixture D:\agent-io-stage2\20261110 --output runs/stage4-a-storage-repeat
```

集成脚本要求新输出目录，防止覆盖已有证据；需已有固定 DiskANN 依赖及小数据索引。没有这些工件时仍可独立构建并运行 C++ 存储测试。

### B 交接和剩余工作

B 可使用 `ReadBatch` 的只读块租约对接 IndexAdapter，先明确原生节点映射、读取批次与 scratch 上界；不能保存脱离租约的裸 span。新接口由 `agent_io_storage` 导出，使用 CMake `target_link_libraries(... PRIVATE agent_io_storage)`。

后续已接通[静态基准生产端](#a-侧并发基准)、[首建与真实静态 Engine](#b-侧静态检索与独立评测)，并加入[缓存、IOCP 与预取](stage5-read-path.md#a-侧读路径优化)。当时的 DiskANN 探针仍是独立验证，不是当前 Engine 的构建后端。WAL 已交付到底层，动态恢复仍待接入。

## A 侧并发基准

日期：2026 年 11 月 15 日。协议 EVAL-1.1，公开 Engine API-1.2 不变。

### 交付范围

本次历史交付新增 `agent_io_benchmark` 静态库、`vector_bench` 和显式 `contract-test` 目标。该目标用于合成输出验证，不提供检索或召回证据。真实 Engine 于 2026 年 11 月 21 日接通静态查询，随后支持 `Insert`、`Upsert` 和混合轨迹。实测见[静态闭环](#b-侧静态检索与独立评测)及[混合基准复测](stages-1-7-issue-register.md#本轮修订证据)。

- [benchmark_runner.hpp](../include/agent_io/benchmark_runner.hpp)：运行参数、查询目标和日志接收接口、内存规划与运行报告。
- [runner.cpp](../src/benchmark/runner.cpp)：开放式到达、并发执行、结果槽、日志线程、资源采样和排空。
- [命令行实现](../tools/benchmark/main.cpp)、[配置解析](../tools/benchmark/config.cpp)：配置校验、工件输出及退出码。
- [C++ 检查](../tests/benchmark/benchmark-runner-test.cpp)、[命令行集成检查](../tools/benchmark/check-benchmark.py)：验证真实生成的工件，复用已有 EVAL-1.1 校验器。

默认 `--target engine` 调用真实引擎，按配置运行静态查询或混合轨迹。合成目标仅在显式指定 `--target contract-test` 且配置为静态 `contract_example` 时运行。

### 调度、内存和计时

预定到达为 `floor(ordinal * 1e9 / target_ops_per_second)` 纳秒，从 0 开始，严格取 scheduled < duration 的请求。到达计划不随查询完成或日志速度推迟。当前查询行选择为 `(seed % query_count + ordinal % query_count) % query_count`；这是确定性的轮转，不宣称随机负载。速率支持 (0, 1e9]，每阶段连同排空上限不超过 24 小时。

客户端环形队列同时受配置条数和字节上限约束。请求仅保存借用输入的行号，目标的输入载荷必须另行计费。结果池预分配 JSON 缓冲和 K 个 Neighbor，每个槽包含保守的对象/分配开销；实际槽数取条数上限与字节上限可容纳数的较小值，报告在 summary.resources，不能把配置中的 128 条当成已经获得 128 个最大记录槽。

工作线程在进入 Search 前取得结果槽，保留到日志写入结束。客户端队列满时，调度线程在有界拒绝队列中记录请求及拒绝时间。日志线程复用一个专用结果槽生成记录，`api_start_ns` 为 `null`。拒绝队列与请求队列合计计入客户端字节预算，专用槽计入结果预算。拒绝队列也满时，整轮标为不完整并退出 5，未记录的计划请求保留在 `pending`。

运行器在分配队列/结果池前通过 ResourceGovernor 预约 workspace，最后一个阶段和全部线程结束后释放。CLI 对保留的配置、流缓冲和汇总额外预约 4 MiB。控制结构和分配器开销采用保守估算；线程栈、CRT、目标输入、依赖 scratch 等仍须分别声明并接受外部 Job 观测，不能把内部计费当成完整物理内存证明。

索引/目标构造、预热、正式窗口分开记录。预热按同一负载运行并排空，其请求数保存在 summary.warmup_query，不进入正式 JSONL、查询计数或引擎计数差值。真实目标的加载由调用者在运行器外完成。

每条记录保留 scheduled_ns、api_start_ns、completed_ns。completed 在 API 返回并验证结果后捕获，不包含后续 JSON 序列化和日志落盘。端到端、排队、执行时延可从原始行精确计算；C++ 同时输出按状态分开的固定大小二次幂直方图、最小值和最大值，没有累积全部延迟样本。API 超时还单独输出计数和三种延迟分布，错误按 ErrorCode 分类，客户端拒绝保持独立。summary 中分别给出窗口成功吞吐和排空成功吞吐。

客户端、日志（包括 Flush）和底层 I/O 排空使用同一总截止时间。超时停止发布新结果，保留 pending，退出 4；随后请求协作取消并 join 全部线程，不留下引用已释放输入的后台线程。freeze 后的清理耗时另记 cleanup_ns。C++ 无法安全强杀不响应取消的线程，生产目标必须尊重查询超时和 Drain 截止时间，外层 Job 还需设进程超时。

Query target 错误记为 error，不伪装客户端拒绝；Search 异常转换为请求错误。重复 ID、非法距离/顺序/版本、静态快照错误会形成 corruption 记录。记录超限、非法 UTF-8、日志/采样写入失败或拒绝日志拥塞返回 5；最终文件关闭失败也使 run_incomplete=true。

### 输出与依赖

输出目录必须不存在，父目录须已存在：

```text
effective-config.json   解析绝对路径后的 EVAL 配置
environment.json        实际目标、构建信息、Job 限额、线程及日志设备
queries.jsonl           正式窗口请求的结果与时间
writes.jsonl            静态运行为空文件
samples.jsonl           进程 private/working set 和当前 Job 内核峰值
counters.json           EVAL-1.1 守恒计数和八项引擎计数差值
summary.json            吞吐、延迟直方图、槽数、日志字节与阶段耗时
stdout.log / stderr.log 本程序的汇总与诊断
```

资源采样由日志线程执行，拥塞可延迟采样，记录实际采样时间，不补造固定间隔样本。采样缺失值是 null 并有原因。当前 Job 内核峰值与本进程采样值分列；外部 Job 启动器的最终工件由 `--job-metrics` 引用并保留原样。

合成目标不读取配置里的示例向量和索引路径，也不验证这些文件的内容哈希。environment 明确记录 input_content_used=false、input_hashes_verified=false、engine_options_applied=false、formal_engine_measurement=false 和实际无 I/O 后端；配置中的 engine 参数仅保留为协议请求，不能将其视作实际已启用的存储设置。

核心库及 C++ 测试只依赖已有存储库和 Windows SDK。CLI 使用已锁定的 Boost 1.78.0 JSON 源头文件，以单独翻译单元编译，不联网下载新依赖。CMake 自动查找阶段二安装路径，也可设置 `AGENT_IO_BOOST_INCLUDE`；缺少头文件时仅禁用 CLI。Boost.JSON 使用其自有默认资源，关闭未使用的 Container 自动链接；没有引入额外二进制包。

### C++ 基准复现

在已有工具链环境中：

```powershell
cmake --build build/windows --config Release
ctest --test-dir build/windows -C Release --output-on-failure
cmake --build build/windows --config Debug --target vector_bench benchmark_runner_test synchronous_storage_test agent_io_contracts windows_environment_probe job_runner
ctest --test-dir build/windows -C Debug --output-on-failure

.\build\windows\Release\vector_bench.exe `
  --config configs/examples/benchmark-contract-test.json `
  --output runs/benchmark-producer-demo --target contract-test

.\.venv\Scripts\python.exe tools/benchmark/check-benchmark.py `
  --output runs/benchmark-producer-check
```

示例配置运行约 250 ms 加排空；目标为合成调用。CLI 集成脚本为各子运行施加 128 MiB Job 提交限额和 15 秒进程超时，检查正常/重复、API 错误、客户端拒绝、排空超时、目标限制、配置反例及不覆盖既有结果。它验证生产端，不接管 B 的 evaluation.check 或独立向量答案。

C++ 检查覆盖三线程真实重叠、预热与 Stats 隔离、错误转义、非法目标结果、拒绝、日志阻塞、采样失败、协作取消、计数回退及预约失败/释放。Release 和 Debug 的 CTest 同时包含现有存储与环境检查。

### 本次验证结果

MSVC C++20 自有代码以 `/W4 /WX /permissive- /EHsc` 编译通过。Release 全部目标及上列 Debug 目标构建通过；两种配置 CTest 各 6/6，CLI 集成各 20 个场景通过，包含单列 API 超时的场景。原有第三阶段契约检查及 23 个正反例继续通过。

源码哈希与最终检查工件逐项匹配。证据为 [Release 汇总](evidence/stage4-a-benchmark/Release-summary.json)、[Debug 汇总](evidence/stage4-a-benchmark/Debug-summary.json)、[Release CTest 日志](evidence/stage4-a-benchmark/ctest-Release.log) 和 [Debug CTest 日志](evidence/stage4-a-benchmark/ctest-Debug.log)。每种配置的汇总均记录原始运行目录、各场景结果、源码及二进制哈希。该证据只证明静态生产端行为，不证明真实磁盘查询、召回或官方内存比例合规。

### B 侧接入

下列是交付时的 B 侧接入清单；静态部分后来已实现，保留供查阅。动态生产端的复测见[混合基准证据](stages-1-7-issue-register.md#本轮修订证据)。

1. 加载真实索引和查询，验证维度、有限数、唯一 ID、大小和实际 SHA256，输入及依赖 scratch 纳入预算。
2. QueryId(row) 返回真实查询 ID；Search(row, options, output, stop) 使用稳定输入，向借用的预分配 span 写 Neighbor 并返回真实快照、代次和数量；不得保存该 span。
3. Stats 返回实例累计计数；Drain 只等待该目标的在途 I/O，不关闭后续准入，预热后还要继续查询。停止/超时必须真正释放对应工作区和 I/O 引用。
4. 新增真实目标的 CLI 分支，把 load_ns、哈希、版本、依赖和实际存储参数写入 environment；移除当前该分支的 unsupported 返回，不能让 contract-test 接受 measurement。
5. 由 Python 在测量外独立计算精确答案，验证相同输入下的召回、资源和重复运行，再验收完整静态基线。

本次没有实现 Engine、IndexAdapter、首次构建、动态输入、WAL 或第五阶段缓存/IOCP/预取。

## B 侧静态检索与独立评测

日期：2026 年 11 月 21 日。协议 EVAL-1.1 / INDEX-B-1.2 / FORMAT-1，公开 Engine API 不变。

### 静态检索结论

B 侧第四阶段的六项产出全部落地并在本机跑通：真实 IndexAdapter、首次构建程序、Engine 静态查询、真实基准目标、评测闭环、交付文档。2026 年 11 月 21 日交付时，`ctest` 11/11 通过（其中 `index_engine` 147 条断言、`build_contract` 28 个用例）；新增 WAL 测试后的复核见[11 月 23 日静态复测](#2026-年-11-月-23-日静态复测)。在 Job 提交限额下产出的静态基线 `runs/stage4-static-001` 由 `evaluation.check` 判定 `verdict=pass`，10 项协议检查全部 pass、Recall@10 = 1.000；同一命令重复运行 25 项状态严格相同、0 项分歧。

有两处必须一并说明，否则数字会被误读：召回 1.000 是在 512 个 16 维向量的小夹具上取得的，每个查询实际读取约 438 行（接近全图），因此它证明的是链路与协议正确，不是检索效率；内存只验证了 Job 提交限额内可运行，`memory_acceptance` 仍为 `not_evaluated`，不构成 REQ-1.0 的内存比例结论。

### 交付物

#### 索引层 `src/index/`

- [json.hpp](../src/index/json.hpp) / [json.cpp](../src/index/json.cpp)：有界 JSON 读写。严格语法、拒绝重复键、深度/元素/字符串上限、UTF-8 校验、紧凑输出且不带 BOM 与尾换行，使工件字节可复算。
- [digest.hpp](../src/index/digest.hpp) / [digest.cpp](../src/index/digest.cpp)：BCrypt SHA256 文件摘要、UUID 生成与解析、ASCII 路径检查。
- [format.hpp](../src/index/format.hpp) / [format.cpp](../src/index/format.cpp)：FORMAT-1 二进制编解码，含 `CURRENT` 记录、段元数据、32 字节版本记录（`id/version/node/保留零`）与节点行布局校验。
- [manifest.cpp](../src/index/manifest.cpp)：清单编解码与全字段校验。段路径必须是 `segments/<uuid>/segment.json`、`wal_replay_after` 必须等于 `checkpoint_sequence`、`live_count ≤ Σ node_count`、无段时两者必须同时为 0。
- [scratch.cpp](../src/index/scratch.cpp)：`ComputeScratchPlan` 按契约公式推导影子表、候选数组、refine、PQ scratch、导航与 IO 缓冲上界，装不下即 `resource_exhausted`。
- [reader.hpp](../src/index/reader.hpp) / [adapter.cpp](../src/index/adapter.cpp)：打开索引目录（校验 `CURRENT` → 清单 → `segment.json` → 每个文件哈希）、分页版本目录（稀疏首页索引加块读二分）、`GraphAdapter` 的 `Geometry/Locate/Expand/Refine`。
- [builder.hpp](../src/index/builder.hpp) / [builder.cpp](../src/index/builder.cpp)：`RunFirstBuild`。输入校验 → 精确 kNN 构图加反向边与确定性长程边 → staging 写 `graph.bin`/`versions.bin`/`segment.json` 并逐个 `FlushFileBuffers` → `MoveFileExW` 移入段目录 → 写清单刷盘改名 → `CURRENT` 替换。

#### 引擎与命令行

- [engine.cpp](../src/engine/engine.cpp)：`Open/Search/Get/Insert/Upsert/Checkpoint/Stats/Close`。`LOCK` 独占打开；`Search` 为视图捕获 → `ComputeScratchPlan` → `TryReserve` → `Expand` → `Refine`，排序用压缩距离而返回距离按原向量 float64 重算。在 2026 年 11 月 21 日的静态交付中，写路径显式返回 `unsupported`。
- [vector_build](../tools/build/main.cpp)：首建 CLI，解析 build.json、核对当前 Job 限额、发布索引并输出报告。退出码 2 为请求自相矛盾（解析期拒绝，未触碰文件），4 为请求自洽但数据或环境不符。
- [engine-target.hpp](../tools/benchmark/engine-target.hpp) / [engine-target.cpp](../tools/benchmark/engine-target.cpp)：真实基准目标，校验四个输入的 SHA256、读查询与 ID、按配置预约 workspace 后调用 `Engine::Open` 与真实 `Search`。

#### 评测与驱动

- [static_fixture.py](../evaluation/static_fixture.py)：确定性夹具生成器。向量、ID、查询、精确答案、首建配置、运行配置与轨迹一次生成，写盘强制 `\n`。
- [run-static-baseline.py](../tools/contracts/run-static-baseline.py)：端到端驱动。夹具 → Job 内首建 → Job 内测量 → `evaluation.check` → 汇总 `evaluation.json`。只启动进程，不重写任何已发出工件。
- [compare-runs.py](../tools/contracts/compare-runs.py)：重复运行对比。把状态分成「必须逐字节相同」「内容摘要必须相同但文件名可不同」「允许变动」三类，并把每个允许变动的项连同容差一起报告。
- [check-build.py](../tools/contracts/check-build.py)：首建独立复核。不读 `build-report.json` 的结论，而是自己重算哈希、从 `CURRENT` 走到清单再走到 `segment.json`，并走完拒绝矩阵。

### 真实静态基线

命令：

```text
python tools/contracts/run-static-baseline.py --run-id stage4-static-001
```

在 Job 提交限额 384 MiB 下执行，产物在 `runs/stage4-static-001/`。

| 项目 | 值 |
|---|---|
| 向量 / 维度 / k | 512 / 16 / 10 |
| 段文件 | `graph.bin` 2 097 152 字节（512 行 × 4096），`versions.bin` 16 384 字节 |
| 构图 | 精确 kNN，度数 32，含反向边与 XOR 长程边 |
| 到达速率 | 10 ops/s，单 worker，开放式 |
| 查询 | 60 全部成功，失败 0，拒绝 0 |
| Recall@10 | 1.000（60/60 查询各命中 10） |
| 窗口吞吐 | 10.0 ops/s |
| 引擎计数 | 提交读 26 310 次 / 完成 107 765 760 字节 / 读错误 0 |
| Job 峰值提交 | 4 820 992 字节（限额 402 653 184），单次观测 |
| 未计费元数据 | 20 045 字节，配置与 `environment.json` 一致 |
| `evaluation.check` | `verdict=pass`，10 项检查全 pass，距离最大绝对误差 0.0 |

`unbudgeted_metadata_bytes` 为 20 045，是 `DescribeIndex` 对索引格式元数据的估算，不是进程镜像、CRT、依赖库及分配器开销的实测总和。进程级峰值看独立 Job 工件。

每个查询 26 310/60 ≈ 438 次 4 KiB 无缓冲读（`direct_reads=true`），约 1.71 MiB；`graph.bin` 的物理大小恰好 2 MiB，故单查询读放大达 50.9 倍。这解释了为什么召回是 1.000：候选预算远大于夹具规模，搜索几乎遍历了全部节点。**这个基线不能用来评价检索效率，也不能外推到真实规模。**

### 2026 年 11 月 23 日静态复测

使用干净的 LF 检出与 ASCII 源码、构建、临时和运行目录。环境为 Windows x64、MSVC 19.43.34810.0、Windows SDK 10.0.22621.0、Python 3.12.10（NumPy 2.2.6、Matplotlib 3.10.3）及 Boost 1.78。Release 和 Debug 各通过 12 项 CTest，覆盖索引、首建、基准、协议、存储、WAL 和 Windows Job。

512 条 16 维向量的静态基线有 60 条查询成功，Recall@10 为 1.000，独立校验为 `pass`。同步直读提交 26,310 次，完成 107,765,760 字节。在 384 MiB Job 限额内，独立跑次 `static-001` 的内核峰值提交为 4,022,272 字节（3.84 MiB），`memory_acceptance=not_evaluated`。第五阶段十组缓存与预取对照另行计量。

原始工件未入库，内存计量取自 `D:/agent-io-doc-audit-20261123-135324/runs/static-001/job.json` 的 `kernel_peak_job_commit_bytes`。同批次十组读路径对照见[第五阶段 A 交付](stage5-read-path.md#验证与复现)。

### 重复运行可解释

```text
python tools/contracts/compare-runs.py --left runs/stage4-static-001 --right runs/stage4-static-002
```

结果：25 项严格相同、1 项派生一致、6 项允许变动、0 项分歧，`verdict=pass`。

严格相同的是输入计划和语义输出：`trace.jsonl` 的到达序、`operation_id`、`query_id`、`query_row` 序列；每个查询的命中数与返回数；快照序列；`by_type` 的 scheduled/succeeded/failed/rejected；`engine_counters` 全部字段；`evaluation.checks` 与 `verdict`。

派生一致的一项最值得记：两次首建的 `graph.bin` 与 `versions.bin` **逐字节相同**（`eca9ee28…`、`c4d67667…`），但 `segment.json` 与目录名不同，因为每次首建铸造新的段 UUID。所以判定依据是清单钉住的内容摘要，不是外层文件哈希。第一次跑对比时我按外层哈希判等，误报成"索引不确定"；这正是把判据写进脚本而不是靠眼睛看的原因。

允许变动的六项都附了容差：窗口吞吐 10.0 → 10.0（相对偏差 0，容差 10%）、三个延迟直方图的众数 bin 未移动（容差 1 个 bin）、排空时长 1.43 ms → 0.84 ms（仅记录）。

排空时长这一项暴露过一个真实设计错误，已修：夹具原先按 50 ops/s 到达，而单次查询服务时间约 40 ms，单 worker 根本跟不上，运行处于饱和态。此时 `drained_qps` 由排空耗时决定，两次跑出 19.5 与 16.4（漂移 15.8%），看起来像"系统不稳定"，实际是配置超出了服务能力。修法是把到达速率降到 10 ops/s 并改用 `window_completed_qps` 作为可比量，同时给 `compare-runs.py` 加了饱和护栏：任一运行的窗口吞吐低于配置速率的 90% 直接判为分歧，因为饱和运行时测不出索引的性质。

### 首建拒绝矩阵

```text
python tools/contracts/check-build.py --output build/build-contract
```

28 个用例。核心不是"进程非零退出"，而是**被拒绝的首建不得改变已发布的索引**：每个用例都重新校验 `CURRENT` 的哈希与内容未变、没有发布新 `CURRENT`、没有留下 staging 目录。

- 配置期拒绝（退出 2，未触碰文件）：未知字段、缺字段、`schema_version` 与 `protocol_version` 不符、非法 purpose、非规范十进制（`"064"`）、布尔冒充整数、非法 metric/format、`build_beam > max_degree`、`generation ≠ 1`、`checkpoint_sequence ≠ 0`、`publish_current=false`、`job_object=false`、`reuse_allowed=true`、`native.version` 与 `native.native_version` 不一致。
- 数据期拒绝（退出 4）：向量或 ID 哈希不符、向量文件缺失。
- 请求自相矛盾（退出 2）：`vector_count` 与文件长度不符、`dimension` 不符。
- 重复首建：向已有索引再建一次被拒，`CURRENT` 与清单 `instance_id` 均未变。
- 畸形 JSON：重复键、尾随内容、`NaN`、截断，全部退出 2。

独立复核部分自己重算而不采信报告：`CURRENT.sha256` 覆盖清单字节、清单与 `CURRENT` 的 `instance_id` 一致、`live_count` 等于唯一段的 `node_count`、`segment.json` 的摘要与清单一致且路径为相对路径、`graph.bin`/`versions.bin` 的摘要与大小和 `segment.json` 相符、`physical_bytes` 块对齐且不小于 `logical_bytes`、版本目录按外部 ID 严格升序且 node 列是 `0..n-1` 的排列、保留字节为零、padding 为零。

一个用例的正确行为与其他不同，单独列出：自我声明的峰值上限 `max_peak_commit_bytes` 只能在进程跑完后才知道，所以无法阻止发布。`check-build.py` 把它单独立为 `peak-overrun-after-publish`，要求退出 4、`CURRENT` 存在、报告 `published=true` 且如实给出实测峰值。把它混进"拒绝"矩阵会变成一句谎话。

### 本阶段修正的缺陷

这些不是收尾润色，是会让结论失效的问题，按根因记录：

1. **图不连通导致召回 0.58**。`BuildGraph` 在反向边之后按距离裁到 `max_degree`，其后的长程边填充永远没有空位可用，是死代码。紧簇数据上精确 kNN 图不连通，单入口 best-first 上升不到其他簇。改为按度数预算分配，最近邻占 `max_degree - long_range`，余下用 XOR 幂次长程边。
2. **单入口仍会困在入口簇**。簇内距离远小于跨簇距离，结果表被入口簇填满后所有跨簇跳点都被剪枝。改为 16 个确定性入口种子，召回回到 1.000。
3. **`trace.jsonl` 哈希与配置记录不符**，导致 `stage3_b_contracts`/`stage3_b_regressions` 全挂。根因是 `Path.write_text` 在 Windows 默认转 CRLF，而夹具哈希按 LF 计算。改为显式 `newline="\n"`。
4. **配置解析把相对路径改写成绝对路径**。这让 `check.py` 的"工件必须留在运行目录内"永远无法满足，真实运行目录无法被消费。
5. **`job_runner` 与基准的输出目录约定互斥**。前者必须在子进程启动前创建指标文件，后者拒绝已存在的输出目录，EVAL-1.1 要求的"Job 证据在运行目录内"因此无法同时成立。改为基准只在自己将要写入时创建目录，且失败不留空目录。
6. **`environment.json` 记录绝对路径**。改为运行目录相对路径，使证据可随目录搬迁。
7. **清单 `adapter.native_version` 写的是适配器版本**。配置里 `native.native_version` 被要求存在却从未被读取，清单与报告都写成了 `1.0.0`，而实际底座是 DiskANN `0.6.1+4c31367`。为 `FirstBuildRequest` 增加 `native_version` 并贯通到清单与报告，同时校验两个字段不得矛盾。
8. **`code_commit_at_configure` 为空字符串**。CMake 在使用无 Git 元数据的源码快照时补 `unavailable-no-git-metadata`，正常 Git 检出记录配置时的提交。
9. **基准 CLI 仍期望 `--target engine` 返回 3**。真实目标接通后过期的断言，改为配置不完整时退出 2、索引打不开时退出 2 且不创建输出目录。

### 已知限制

- **夹具规模小**。512 × 16 只够验证协议，不足以支撑任何性能或内存比例结论。召回 1.000 来自近乎全图扫描。
- **本次静态基线的范围**。交付时 `Insert`、`Upsert`、`Checkpoint` 返回 `unsupported`，该静态跑次的 `writes.jsonl` 为空。后续[阶段六](stage6-write-recovery.md#b-侧动态写入与引擎恢复)接通写入和 WAL 重放，[阶段七](stage7-maintenance.md#b-侧检查点合并与回收)接通检查点和后台合并。
- **内存只验证了限额**。`memory_acceptance=not_evaluated`，Job 提交限额是调度限额，不是物理内存测量。
- **该基线为单 worker**。后续[第五阶段](stage5-read-path.md#a-侧读路径优化)做了两个 worker 的静态读侧对照，规模化并发与混合读写仍待验证。
- **`code_dirty_at_configure` 当前输出 `"true"` 或 `"false"` 字符串**。若 `code_commit_at_configure` 是 `unavailable-no-git-metadata`，不能从 `"false"` 推断源码没有修改。
- **`build-report.json` 的 `adapter` 字段是硬编码常量**，与清单内容重复，未与 `FirstBuildRequest.adapter_name` 联动。

### 静态检索复现

```powershell
cmake -S . -B build/windows -G "Visual Studio 17 2022" -A x64
cmake --build build/windows --config Release
ctest --test-dir build/windows -C Release --output-on-failure

.\.venv\Scripts\python.exe tools/contracts/run-static-baseline.py --root D:/agent-io-runs --run-id stage4-static-001
.\.venv\Scripts\python.exe tools/contracts/run-static-baseline.py --root D:/agent-io-runs --run-id stage4-static-002
.\.venv\Scripts\python.exe tools/contracts/compare-runs.py --left D:/agent-io-runs/stage4-static-001 --right D:/agent-io-runs/stage4-static-002
```

`vector_bench` 需要固定 Boost 1.78 头文件；首建和引擎库不依赖 Boost。完整回归的 LF、ASCII 路径和临时目录设置见 [README](../README.md#开发环境)。

### 未完成

小规模静态闭环已经验收。静态检索效率与严格内存比例仍需正式规模数据验证；动态运行、增量段、恢复与后台合并按第六、七阶段验收。后续规模化构建和静态检索的结果见[第八阶段真实数据验收](real-data-acceptance.md#11-月-30-日正式验收进度)。
