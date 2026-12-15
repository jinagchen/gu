# proj47 RecallFlow

面向 Agent 记忆的受限内存向量检索引擎。核心 Engine 用 C++20 实现，在 Windows x64 上提供用户态块缓存、IOCP 异步读取、拓扑感知有界预取、WAL 顺序追加与后台合并；Python 负责数据准备、评测编排和独立真值核验。

| 项目 | 内容 |
| --- | --- |
| 赛题编号 | proj47 |
| 赛题名称 | 面向 Agent 记忆的向量检索系统 I/O 优化 |
| 高校 / 队伍 | 中北大学 / T2026101109913134「页对齐」 |
| 主要语言 | C++20、Python |
| 目标平台 | Windows 11 x64 |
| 实测环境 | Intel Core i7-14650HX（24 逻辑处理器）、NVMe / NTFS |

## 1 解决的问题

题面要求在严格受限的内存下同时支撑高并发 Top-K 检索和实时插入、更新，并保证 Recall@10 ≥ 85%。图索引遍历产生的随机读会让操作系统默认的顺序预取和 Page Cache 失效，实时随机写则会放大写入成本。RecallFlow 的取舍如下：

| 压力 | 本项目的处理 |
| --- | --- |
| 工作集远超内存 | 在线与恢复进程运行在同一 Windows Job 提交内存限额内，Engine 内部按字节分区预算，超限明确拒绝而不是无界增长 |
| 图遍历的随机读 | 放弃 OS Page Cache，在用户态实现块缓存、CLOCK 替换和同块在途去重 |
| 读延迟被磁盘拖住 | Windows IOCP 异步读取，对已知候选邻居提交有界预取，需求读优先于推测读 |
| 随机写放大 | 写入先顺序追加 WAL 并同步，再进入内存增量层；固定阈值检查点生成增量段，后台合并后发布新代次并回收旧段 |
| 读写互相干扰 | 后台整理单独占用读配额和合并预算，构段在视图锁外执行，发布时短暂独占 |
| 更新后读到旧版本 | 查询持有快照序号，按每段的版本目录过滤旧版本，不返回旧版本补数 |

## 2 I/O 优化方案

### 2.1 读路径

- **用户态块缓存**：`src/storage/optimized_block_reader.cpp` 实现 CLOCK 替换、容量上限和同块在途共享，一次未命中只产生一次磁盘读取。
- **异步读取**：`ReadBackend` 隐藏 Windows HANDLE / OVERLAPPED 细节，提供同步直读与 IOCP 两条路径，读取失败和短读向上传播。
- **拓扑感知预取**：只对当前已取得的候选邻居提交预取，数量受 `prefetch_blocks` 和在途上限约束；预取块在需求读取前就绪的次数单独计数。
- **结果正确性**：候选经原向量精排，有效结果不足 `min(K, live_count)` 时在总候选预算内扩大搜索，仍不足则返回 `search_incomplete`。

### 2.2 写路径

```text
写入准入 → 独占视图锁 → 冲突检查与序号分配 → WAL 追加并同步
        → 推进已提交前缀与发布序号 → 增量槽写满后固定阈值检查点
        → 增量段 → 后台合并 → 发布 CURRENT → 回收旧代次
```

- 写入收据在 WAL 刷盘和版本发布之后返回，收据中的序号用于事后核对。
- 检查点、合并和回收由后台维护执行，段数、合并积压和待删段都设上限；预算不足时暂缓合并并记录原因，不静默丢弃。
- 关闭维护、仅刷盘、固定检查点和停顿刷盘四种策略可切换，用于对照写入成本与读尾延迟。

### 2.3 版本一致性与恢复

- 快照由 `(snapshot_sequence, view_generation)` 标识，查询从取得共享视图锁起持有到返回。
- 每个不可变磁盘段提供按 ID 定位版本的目录，比较增量与磁盘段中的序号得到快照可见的最高版本。
- 重启时回放 WAL，忽略不完整尾部，核对已确认写入的最新版本后可继续写入。

### 2.4 内存与计量

- 在线与恢复使用同一 Job 提交内存限额，首次构建单独使用 4 GiB 限额并单列计量。
- 竞赛驱动把 Job 限额的约 80% 作为 Engine 内部预算，再分配缓存 15%、增量 10%、元数据 10%、预留 10%、工作区 55%。
- 查询计时在 C++ 进程内完成；Python 只做离线真值计算、结果判定和图表，不进入测量窗口。

## 3 实测结果

### 3.1 SIFT1M 正式动态实验

数据为 100 万条 128 维向量，初始原始载荷 512,000,000 B。负载为 8 worker、10 ops/s、80:20 读写、种子 20261128，读路径为 IOCP + CLOCK + 4 块预取 + 64 候选，写路径为固定 96 条检查点、增量段阈值 4、8 MiB 后台工作区。每轮计时 30 分钟，随后在同限 Job 内重启恢复。

| 内存档 | 受测版本 | 正式轮次 | Recall@10 | 读 / 写 P99 (ms) | 逻辑写放大 | 在线 / 恢复峰值 (MiB) |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| 48 MiB | `704ce65` | 3/3 通过 | 96.785% | 122.358–132.780 / 17.930–30.293 | 47.00× | 21.52–22.39 / 9.91–9.93 |
| 73 MiB | `190615a` 加维护补丁，后续提交为 `1203f21` | 3/3 通过 | 96.855%–97.003% | 100.17–116.99 / 17.05–17.29 | 47.00× | 26.15–27.48 / 13.28–13.33 |
| 97 MiB | `1203f21` | 3/3 通过 | 96.785% | 158.056–202.517 / 46.626–83.910 | 47.00× | 均在 97 MiB 内 |

每轮 14,400 次查询和 3,600 次写入最终全部成功，零拒绝，完成 32 次合并，零维护失败。同限恢复核对 3,597 个最新 ID，续写至序号 3601。97 MiB 前两轮各有 14,399 次查询在窗口内完成，剩余 1 次在排空时完成。第 3 轮采用 12 月 8 日补测结果。

**吞吐口径**：正式主组每秒投递 8 次查询和 2 次写入，实测查询 8.000 QPS。更高投递速率的短测见[第 3.5 节](#35-12-月-15-日混合读写补测)。

**写放大口径**：逻辑写放大 =（WAL + 检查点 + 合并写入字节）/ 确认向量字节。以发布候选一轮为例，86,627,648 / 1,843,200 = 47.00×，低于团队预登记的 128× 上限。该口径统计引擎 I/O，不等同于 SSD 内部 NAND 写放大。

### 3.2 发布候选复验

发布候选 `072ca1989aa625b4412bec986c7156883c9589f4` 于 2026 年 12 月 9 日在本机独立检出复验：

| 项目 | 结果 |
| --- | --- |
| CTest | Release 22/22 通过；新目录复建后 Debug 22/22 通过 |
| 正式跑次 | 73 MiB、30 分钟 SIFT1M 混跑一轮通过 |
| 请求 | 14,400 次查询、3,600 次写入全部成功，零拒绝 |
| Recall@10 | 96.9465% |
| 吞吐 | 查询 8.000 QPS，插入与更新各 1.000 次/秒 |
| 延迟 | 读 P99 102.943 ms，写 P99 17.045 ms |
| 维护 | 32 次合并，零维护失败 |
| 恢复 | 同限重启核对 3,597 个最新 ID，续写至序号 3601 |
| 演示 | HTTP 与 LangChain 检查通过，插入并更新后重启读回同一版本 |

该轮读路径共提交 37,748,003 次读取、完成 154,615,820,288 B；缓存命中 4,322,230 次、未命中 37,735,356 次（命中率 10.28%），缓存常驻 4,136,960 B；预取提交 2,612 次且全部被消费，其中 100 次在需求读取前就绪。

### 3.3 静态与读路径对照

73 MiB 静态窗口（60 秒预热、300 秒测量、3,000 条查询）Recall@10 为 97.350%，吞吐 10.00 QPS，P99 为 51.57 ms，零失败零拒绝；另用 10,000 条公开查询交叉核对了精确距离排名。

同一全量 SIFT1M 索引、73 MiB、40 秒窗口的读路径对照（各臂只测一次）：

| 构型 | Recall@10 | 查询 QPS | 读 / 写 P99 (ms) | 完成读取 (B) | 逻辑写放大 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 同步直读 | 0.97656 | 7.975 | 207.65 / 61.77 | 2,174,951,424 | 7.78× |
| 同步 + CLOCK | 0.97656 | 5.40 | 20,901.07 / 20,586.79 | 2,015,256,576 | 7.88× |
| IOCP + CLOCK | 0.97656 | 8.00 | 790.30 / 429.22 | 2,002,673,664 | 7.78× |
| IOCP + CLOCK + 预取上限 4 块 | 0.97656 | 8.00 | 385.95 / 299.31 | 1,983,012,864 | 7.78× |
| 同预取组，关闭维护 | 0.97656 | 8.00 | 79.47 / 18.14 | 1,946,738,688 | 1.14× |
| 同预取组，启用停顿刷盘 | 0.97656 | 8.00 | 1,996.14 / 1,884.25 | 2,019,274,752 | 83.94× |

**归因限制**：该窗口内预取组没有消费到预取块，P99 差异不能归因于预取；关闭维护组只写 WAL，1.14× 仅反映本窗口的写入成本；同步加 CLOCK 组的排空耗时 20.63 秒。维护策略对照另见[开发记录](docs/development-record.md#维护与恢复对照)。

历史 8 MiB 缓存档、相同图与查询的对照中，同步直读完成 26,310 次读取、查询 P99 为 39.166 ms；加 CLOCK 后完成读取降到 512 次，P99 为 17.564 ms（同步）与 19.270 ms（IOCP），再加预取为 20.888 ms。该批次的 47 次预取全部被消费，其中 7 次在首次需求读取前就绪，预取未显示稳定的 P99 收益。

### 3.4 Agent 数据

固定 WildChat-1M 与 BGE 快照的 4,096 条子集在 48 MiB 诊断档完成首建、独立评分、混合读写和同限恢复：512 次查询 Recall@10 为 100%，64 次插入和 64 次更新全部确认，同限重启核对 128 个最新 ID 并续写至序号 129。

12 月 8 日对 10、20、30、40 ops/s 各做一次 16 秒短测，四档 Recall@10 均为 100%，全部请求最终成功并通过同限恢复。测量窗口结束时四档尚未进入 API 的查询分别为 0、0、35、111 次。

### 3.5 12 月 15 日混合读写补测

受测版本 `2a1be8f`，Windows x64 Release。SIFT1M 在线和恢复均限 73 MiB，8 个工作线程按 80% 查询、10% 插入、10% 更新投递。每轮测量 240 秒，与第 3.1 节的正式批次分开统计。查询 QPS 按窗口内完成量计算，读写 P99 从计划到达计至请求完成。

| 投递 ops/s | 查询 QPS | Recall@10 | 读 P99 (ms) | 写 P99 (ms) | 同限恢复 |
| ---: | ---: | ---: | ---: | ---: | --- |
| 10 | 8.000 | 97.219% | 80.26 | 16.80 | 通过 |
| 12 | 9.596 | 96.845% | 73.56 | 16.77 | 通过 |
| 16 | 12.792 | 96.953% | 142.37 | 87.89 | 通过 |
| 20 首轮 | 15.996 | 96.805% | 190.03 | 106.99 | 缺少报告，失败 |
| 20 复跑 | 15.996 | 96.867% | 132.57 | 75.35 | 通过 |
| 24 | 19.196 | 96.762% | 139.12 | 85.63 | 通过 |

**容量与并发**：六轮均无拒绝。24 ops/s 档在窗口内完成 4,607 次查询和 1,152 次写入，717 次查询与写入在 API 内重叠。10 和 12 ops/s 两档未观察到读写重叠。

**恢复核验**：20 ops/s 首轮进程退出码为 0，但恢复日志为空，保留失败判定。原始 WAL 中序号 961 的续写记录校验通过。独立副本从检查点 960 恢复，核对了 960 个最新 ID 并成功续写。另行模拟报告写入失败时，旧程序误报成功，修复后的 `vector_bench` 返回退出码 4。原轮输出丢失的具体原因仍未确定。

**预取对照**：10 ops/s 下，关闭预取和预取 4 块各测三轮，查询端到端 P99 均值分别为 77.20 和 79.58 ms。251 次预取中仅 5 次提前就绪。六轮请求轨迹相同，但初始图不同，无法把延迟差异单独归因于预取。

**真实对话数据**：WildChat 4,096 条子集的原始载荷为 6 MiB，诊断限额为 48 MiB。以 40 ops/s 投递 16 秒，窗口内完成 420/512 次查询，另有 84 次尚未进入 API、8 次正在处理。排空后全部成功，Recall@10 为 100%。恢复核对 128 个最新 ID，续写至序号 129。

[补测复核与恢复排查](docs/evidence/20261215-supplement/README.md) · [13 轮计时指标](docs/evidence/20261215-supplement/all-metrics.json) · [含 3 轮启动失败的完整记录](docs/evidence/20261215-supplement/audit.json)

## 4 已知限制与待验项

- **Agent 比例限额档未通过**：OASST1 的 1、2、3 MiB 档均在计时前失败，3 MiB 档报 `bad allocation`。WildChat 50 万条扩展组未测。
- **预取收益未证实**：仍需固定同一张初始图，排除图结构差异对读取量和尾延迟的影响。
- **维护策略对照有限**：第 3.3 节的 40 秒对照各配置只测一次，尚未在召回率相近、维护进度一致的条件下重复长测。
- **两侧限额正式静态窗口待补**：48 MiB 与 97 MiB 的正式静态窗口、95:5 混合配置仍待验收。
- **最大持续吞吐未确定**：12 月 15 日的 24 ops/s 档仅测了 240 秒。[历史过载试验](docs/real-data-acceptance.md#读路径和过载)中，120 ops/s 档拒绝率为 53.58%，拒绝计零分后 Recall@10 为 0.44891。两批配置和时长不同，不能据此确定过载边界。
- **可移植性未验证**：全部构建、测试和评测在本机 Windows x64 完成，未验证其他机器、其他 CPU 架构或断网环境下的复现。
- **历史失败根因未知**：48 MiB 原批次的一次目录移动失败（`MoveFileExW`）已通过错误码上报和注入验证补齐可观测性，原始 Win32 错误码与触发原因仍未查明。

## 5 构建、测试与复现

### 5.1 环境

- Visual Studio 2022 C++ 工具链与 Windows SDK
- CMake 3.24 及以上
- Python 3.12
- Boost 1.78 头文件（`vector_bench`、`vector_tool`、`vector_service` 依赖 Boost.JSON）
- DiskANN 0.6.1 及其 `build_disk_index`（仅完整 SIFT1M 实验需要）

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r evaluation/requirements.lock.txt

python -m venv build/agent-demo-venv
$agentPython = 'build/agent-demo-venv/Scripts/python.exe'
& $agentPython -m pip install -r tools/agent/requirements.txt
```

`evaluation/requirements.lock.txt` 是评测依赖，`tools/agent/requirements.txt` 是 HTTP 与 LangChain 检查依赖，两者分开安装。

### 5.2 构建

```powershell
cmake -S . -B build/windows -G "Visual Studio 17 2022" -A x64 `
  '-DAGENT_IO_BOOST_INCLUDE=D:/deps/boost-1.78/include' `
  '-DAGENT_IO_TEST_PYTHON=C:/path/to/repo/.venv/Scripts/python.exe' `
  '-DAGENT_IO_AGENT_TEST_PYTHON=C:/path/to/repo/build/agent-demo-venv/Scripts/python.exe'
cmake --build build/windows --config Release
```

路径需要替换为本机实际位置。产物：

| 可执行文件 | 用途 | 依赖 Boost |
| --- | --- | --- |
| `vector_build` | 离线索引构建，`--config build.json [--report report.json]` | 否 |
| `vector_bench` | 静态与动态评测，`--config run.json --output <新目录>` | 是 |
| `vector_tool` | 单次命令行 Engine 检查，`vector_tool <索引目录>` | 是 |
| `vector_service` | 常驻 HTTP 服务，`vector_service <索引目录> <端口或 0> [workers=4] [queue=16]` | 是 |

### 5.3 测试

```powershell
ctest --test-dir build/windows -C Release --output-on-failure
```

已注册测试数量取决于配置阶段找到的解释器与依赖：

| 配置条件 | CTest 项数 |
| --- | ---: |
| 无 Boost、无 Python | 10 |
| 无 Boost，有评测 Python | 17 |
| 有 Boost 与评测 Python | 20 |
| 再加 LangChain Python | 22 |

重点回归可单独运行：

```powershell
ctest --test-dir build/windows -C Release -R "^(maintenance|dynamic_engine|benchmark_mixed)$" --output-on-failure
```

### 5.4 评测

配置示例位于 `configs/examples/`：`build-run.json`（离线构建）、`static-run.json`（静态查询）、`dynamic-run.json`（固定轨迹混合读写）、`benchmark-contract-test.json`（契约工件检查）。示例中的数据路径是契约样例路径，运行前需要替换为真实的向量、ID、构图结果和输出目录。

常规评测由 `vector_bench` 执行；竞赛口径的首建、在线测量、独立真值计算和同限恢复由 `tools/benchmark/run-competition.py` 编排。每次评测使用新的输出目录，并保存运行配置、输入哈希、轨迹、请求记录、写入收据、Job 记录、独立判定和恢复日志。

```powershell
python tools/benchmark/run-competition.py --help
python tools/benchmark/run-performance-closure.py --help
python -m evaluation.check --run <run-directory> --packed
```

完整 SIFT1M 与 Agent 数据复现需要准备锁定的数据快照、向量模型、DiskANN 构图工具和独立工作目录，命令见[本机复现与性能实验指南](docs/performance-closure-plan.md#5-本机复测命令)。

### 5.5 常驻服务

```powershell
.\build\windows\Release\vector_service.exe <索引目录> 0
```

端口设为 `0` 时由 Windows 分配，服务启动后打印实际监听地址。接口：

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| `GET` | `/v1/ready` | 检查服务状态 |
| `POST` | `/v1/search` | 向量检索 |
| `POST` | `/v1/get` | 读取指定 ID |
| `POST` | `/v1/insert` | 插入新 ID |
| `POST` | `/v1/upsert` | 插入或更新 ID |
| `POST` | `/v1/shutdown` | 安全停止服务 |

字段、错误语义、写入收据和重试处理见 [HTTP 与 LangChain 接口](docs/http-service.md)。运行项目自带的端到端检查：

```powershell
& $agentPython tools/agent/check-http.py `
  --binary build/windows/Release/vector_service.exe `
  --build build/windows/Release/vector_build.exe `
  --output-parent runs/http-demo `
  --langchain
```

### 5.6 排错

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| CMake 提示 `vector_bench, vector_tool and vector_service disabled` | 未找到 Boost 1.78 头文件 | 设置 `AGENT_IO_BOOST_INCLUDE` 后重新配置 |
| CTest 项数少于 22 项 | 配置阶段未找到 Boost、评测 Python 或 LangChain Python | 按 5.3 的配置条件补齐 `AGENT_IO_BOOST_INCLUDE`、`AGENT_IO_TEST_PYTHON`、`AGENT_IO_AGENT_TEST_PYTHON` 后重新配置 |
| 外部 DiskANN 构图工具报路径错误 | 工作目录含非 ASCII 字符，构图工具使用窄字符路径 | 在新的 ASCII 路径下检出并保持文本输入为 LF；原生 Engine 与 HTTP 服务本身支持 Unicode 路径 |
| `py` 启动的解释器缺少 NumPy | 本机默认 `py` 选中的解释器不是评测环境 | 用 `py -3.12 -m venv` 建环境后，一律使用该环境的绝对路径 |
| `Enter-VsDevShell` 因代理环境变量报错 | 环境变量名称仅大小写不同 | 在临时构建终端移除各拼写的 `HTTP_PROXY`、`HTTPS_PROXY` 后再加载开发环境 |
| 终端找不到 CMake 或 CTest | 未加载 Visual Studio 开发环境 | 直接调用随 Visual Studio 安装的 CMake，或用 `--cmake`、`--ctest` 指定可执行文件 |
| 评测报配置错误而非重采样 | `workload` 的三个读写分数与轨迹不一致 | 按轨迹实际条数修正配置；轨迹固定后不得重新采样 |
| `recover.log` 为空或报告写入失败 | 恢复程序可能已续写，但没有输出完整报告 | 保留原始索引、WAL 和收据，先核对序号，在独立副本上复验；不要直接在原索引上重放旧账本 |
| HTTP 返回 409 / 503 / 504 | 重复插入、过载或需要恢复、引擎期限耗尽 | 按 [HTTP 接口说明](docs/http-service.md) 的 `code` 与 `write_effect` 处理；响应丢失或返回 `may_have_applied` 时先核对实际版本和序号再决定是否重试 |

## 6 仓库结构

```text
include/agent_io/       C++ 公开接口（engine、index、storage、benchmark）
src/storage/            存储、WAL、块缓存、读取调度
src/index/              索引适配、磁盘段、版本目录与发布
src/engine/             查询、动态写入、恢复与后台维护
src/benchmark/          混合基准运行器
tools/build/            离线索引构建入口
tools/agent/            HTTP 服务、客户端与 LangChain 检查
tools/benchmark/        基准、竞赛驱动与性能闭环脚本
tools/contracts/        接口与工件契约检查
tools/environment/      Windows 环境探针、Job 启动器与 DiskANN 补丁
evaluation/             Python 评测、真值计算与结果检查
tests/                  存储、恢复、索引、维护与基准回归
configs/examples/       构建、静态与动态评测配置示例
docs/                   设计、接口、协议、实验与证据
```

代码规模：核心 C++（`src/` 39 个文件加 `include/` 7 个头文件）11,551 行，测试 7,353 行，工具与评测 14,561 行。

## 7 文档索引

| 主题 | 文档 |
| --- | --- |
| 需求与题目范围 | [赛题任务书](赛题任务书-面向Agent记忆的向量检索系统IO优化.md) · [需求基线](docs/requirements.md) · [验收矩阵](docs/acceptance-matrix.md) |
| 总体设计 | [架构设计](docs/architecture.md) · [接口契约](docs/interface-contract.md) |
| 存储与恢复 | [存储协议](docs/storage-protocol.md) |
| HTTP 与 LangChain | [HTTP 服务说明](docs/http-service.md) |
| 评测方法 | [评测协议](docs/evaluation-protocol.md) · [本机复现指南](docs/performance-closure-plan.md) |
| 验收结果 | [真实数据验收](docs/real-data-acceptance.md) · [12 月 15 日补测](docs/evidence/20261215-supplement/README.md) |
| 评审材料 | [README 评审版（Word）](proj47-RecallFlow-README-评审版.docx) |
| 开发记录 | [开发记录](docs/development-record.md) · [合成矩阵与重跑方法](docs/stage8-b-completion.md) |
| 候选复验与评分口径 | [候选复验记录](docs/submission-guide.md#本机候选复验) |
| 依赖与数据 | [第三方依赖和许可证](docs/third-party.md) |
| 提交与披露 | [AI 使用披露](docs/ai-disclosure.md) · [GitLab 提交核对](docs/submission/交付核对-20261214.md) |

## 8 许可证

团队自有源代码、脚本、构建配置和运行配置按 [Apache License 2.0](LICENSE) 发布。

本 README、`docs/` 中的团队原创文档、汇报幻灯片和作品解说视频按 [CC BY-SA 4.0](LICENSE-docs) 发布。赛题任务书整理件、第三方代码、外部数据集、模型和引用材料保留各自的权利和许可证，具体说明见 [第三方依赖和许可证](docs/third-party.md)。
