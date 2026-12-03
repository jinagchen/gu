# 第三阶段设计冻结与模块契约

[冻结范围](#1-冻结范围) | [交接结论](#2-五处交接关闭) | [验证与复现](#4-验证证据) | [A 侧存储与基准契约](#a-侧存储与基准契约) | [B 侧索引与动态评测契约](#b-侧索引与动态评测契约)

日期：2026 年 11 月 17 日。状态：第三阶段设计退出条件通过，DESIGN-1.1 冻结。

本次按用户“完成双方联合复核、设计冻结”的指示，由 Codex 对 A/B 两侧交付进行跨模块核对、修订及本机验证。A/B 是模块责任标识；此记录不表示两名团队成员已分别签字。用户本次指示授权完成该项工程复核，不再把另行收集成员签字作为阶段退出条件。

## 1 冻结范围

| 基线 | 冻结内容 |
| --- | --- |
| DESIGN-1.1 | 本机 Windows、模块边界、快照、资源生命周期、更新/恢复及维护时序 |
| API-1.2 | Engine、存储与 WAL 抽象接口；公开 API 不变 |
| STORAGE-A-1.1 | Retire 前置条件、目录/缓冲计费、离线构建与在线维护的 Job 边界 |
| INDEX-B-1.2 | 增量前缀、ReadViewLease、候选预算、逻辑读取指标及完整 Manifest 内存类型 |
| FORMAT-1 | WAL 与版本目录原字节布局、清单 UTF-8 JSON schema、发布和恢复规则 |
| EVAL-1.1 | C++ 生产端与 Python 消费端的身份、时钟、版本、守恒及输出字段 |

依据：[总体设计](architecture.md)、[公开接口](interface-contract.md)、[A 契约](#a-侧存储与基准契约)、[B 契约](#b-侧索引与动态评测契约)、[存储协议](storage-protocol.md)、[评测协议](evaluation-protocol.md)。冻结的是实现遵循的协议；完整 Engine、真实索引与故障恢复不作为本阶段交付。

## 2 五处交接关闭

| 项 | 联合结论与修订 | 实现阶段验证 |
| --- | --- | --- |
| 旧文件退休与删除 | B 在新清单发布、旧发布者/ReadViewLease 释放及恢复安全成立后，锁外请求 Retire；A 继续保留独立块租约与在途读，最后引用释放后才能删除。自动删除仍受 Windows 发布/恢复故障验收门槛约束 | 长查询跨代次、超时尾部与失败删除重试 |
| 目录与缓冲计费 | 目录对象、稀疏定位、视图控制块占 metadata；缓存块及已驱逐固定块占 cache，禁用缓存或需求回退占 workspace；适配器复制与 scratch 另占 workspace。同一分配不重复计费，所有存活分配持续预约 | 驱逐压力、第三方 scratch 与新旧代资源峰值 |
| 构建 Job 归属 | 离线首次构建独立 Job；在线维护子进程加入引擎同一 Job，并由后台 workspace 预约覆盖。挂起创建、先加入再恢复；加入失败不得启动构建。现有 job_runner 提供进程树机制，不冒充在线维护实现 | 真实维护子进程、超限/加入失败与清理 |
| 读取和预取计数 | 删除查询侧“真实 I/O”歧义：ExpansionResult 使用 logical_blocks_read/logical_bytes_read；prefetch_admitted 与 prefetched_keys_used 是本次 Expand 诊断。全局接管、完成字节及每驻留周期首次消费只取 A 的 EngineStats；禁止并发 Stats 差值分摊或把查询指标相加冒充全局消费 | 同键共享、跨查询消费、驱逐后重取与失败 |
| Manifest 编码与恢复引用 | 原声明缺 adapter、格式/回放字段与 segment.json 路径/哈希，现已补齐定长类型、段 UUID 和文件引用；FORMAT-1 第 2.1 节固定完整 schema、64 KiB 上限、容量不足不写、错误分类及 Open 的内容哈希校验职责 | C++ 编解码、损坏工件、真实发布与恢复回滚 |

本次还修正：B 首建流程须先把段移到正式位置再发布清单；离线构建与在线合并使用不同的计量边界；CURRENT 替换失败不能假定自动回滚；节点行可跨多个对齐块，编译断言说明不再假定一行只能占一块。

## 3 阶段退出推演

| 必验场景 | 核对结论 |
| --- | --- |
| 更新与查询重叠 | Q1 固定 S=7 及 DeltaPin；后续序号 8 不进入它的前缀。Q1 可用旧导航节点但只能返回最高可见版本≤7；同步发布后的新查询看到 8。取消未发布尾槽只允许 WAL 追加前，追加后失败进入 recovery_required |
| 合并时查询旧图 | 切点 C=10 的新段发布时拼回>10 的尾部，S 不回退。Q1 的旧 ReadViewLease 继续固定旧资源；B 等旧视图释放后请求 Retire，A 再等独立块/在途引用；两代都计费，不能靠删旧文件避开预算 |
| WAL 写到一半退出 | 最新日志真实 EOF 的 need_more 可丢弃未完成尾，不确认该条；历史封闭日志缺尾或完整帧 CRC 错误报 corruption。完整同步后未响应的写可在恢复出现，不能补成“未生效” |
| 设备读取失败 | Q1/Q2 共享读取时，Q1 超时只解除自身等待；缓冲/文件/预算等到最终完成。完成失败传给仍等待的 Q2，半块不发布；结果以错误计数，不能补旧版本维持成功 |

追加核对：预算模式切换失败保持原模式；Sync 失败停止 writer 与后续成功发布；Checkpoint 发布失败保留旧文件与 WAL，并核查 CURRENT 实际状态。上述为设计推演，运行时故障注入在对应实现阶段验收。

## 4 验证证据

本机 Windows/MSVC C++20，沿用现有 Visual Studio 2022 构建目录。

| 检查 | 结果与边界 |
| --- | --- |
| Release/Debug 全目标构建 | 均通过，包括两侧接口编译断言；不包含完整 Engine 链接 |
| A 契约自检与回归 | 自检通过，23/23 回归 |
| B 契约自检与回归 | 自检通过，30 个损坏反例按预期拒绝，87/87 回归 |
| Manifest 契约检查 | 22/22；覆盖字段缺失/未知、身份、越界、布局、路径、长度、哈希字段与合法多块行；只验证 schema 示例，不是 C++ codec 实现 |
| Release/Debug CTest | 各 9/9 通过；包含存储、基准、进程树与提交拒绝探针及新增清单检查 |

重跑命令：

```powershell
$stage3Cmake = 'C:\Program Files\Microsoft Visual Studio\2022\Community\Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin\cmake.exe'
$stage3Ctest = Join-Path (Split-Path $stage3Cmake) 'ctest.exe'
& $stage3Cmake --build build/windows --config Release
& $stage3Cmake --build build/windows --config Debug
& $stage3Ctest --test-dir build/windows -C Release --output-on-failure
& $stage3Ctest --test-dir build/windows -C Debug --output-on-failure
.\.venv\Scripts\python.exe tools/contracts/check-stage3-a.py
.\.venv\Scripts\python.exe tools/contracts/test-stage3-a.py
.\.venv\Scripts\python.exe tools/contracts/check-stage3-b.py
.\.venv\Scripts\python.exe tools/contracts/test-stage3-b.py
.\.venv\Scripts\python.exe tools/contracts/test-stage3-freeze.py
```

证据：[验证汇总及源码哈希](evidence/stage3-freeze/summary.json)、[Release CTest](evidence/stage3-freeze/ctest-Release.log)、[Debug CTest](evidence/stage3-freeze/ctest-Debug.log)。现有构建目录 Release 出现 MSB8028 中间目录共享警告，构建成功；该目录历史状态不作为协议正确性证据。

证据中的文件名和 SHA-256 对应冻结时的原文。冻结评审原文见 Git 提交 `e0d5284`，A/B 契约和存储协议原文见 `20bdf25`。核对 B 侧契约的历史哈希时使用 CRLF，其余三份文档使用 LF。

## 5 冻结后的变更与交接

修改公开 API、内部字段语义或磁盘 schema 时，先升级对应版本，再同时更新头文件、协议、配置/夹具、生产端与消费端及检查。INDEX-B-1.1 内部字段不继续当作新实现入口；INDEX-B-1.2 的逻辑统计与完整清单类型为实现依据，公开 API-1.2 和 EVAL-1.1 的运行输出字段未变。FORMAT-1 清单此前没有实现，本次固定其完整 schema；WAL/版本目录的字节布局不变。

阶段三验收覆盖设计与契约。后续阶段接通了静态检索、动态恢复和段合并，并完成小规模回归。后续进展见 [README](../README.md#项目状态)。官方内存分母、正式数据/负载等继续在[待确认事项](implementation-plan-2026-11-28.md#8-赛程评分与团队决策)跟进。

## 6 A/B 交付与复核

### 6.1 A 侧存储与基准

2026 年 11 月 11 日，A 交付 STORAGE-A-1、API-1.2 与 EVAL-1.1，固定块租约、文件退休、预算与读取配额、WAL 编解码声明及基准工件。初次 CTest 为两种配置各 3/3，另有 23 个 A 侧回归；冻结后的结果与重跑命令见第 4 节。样例包括[静态配置](../configs/examples/static-run.json)、[资源模式](../configs/examples/resource-modes.json)、[正常轮次](../evaluation/examples/stage3-a/normal/counters.json)和[不可确定写入轮次](../evaluation/examples/stage3-a/uncertain/counters.json)。这些样例和声明不证明缓存、IOCP 或恢复已实现。

### 6.2 B 侧动态夹具与复核

2026 年 11 月 16 日，B 交付索引与增量声明、[首建配置](../configs/examples/build-run.json)、[动态运行配置](../configs/examples/dynamic-run.json)、[轨迹生成器](../evaluation/trace.py)及[独立校验器](../evaluation/check.py)。[动态夹具](../evaluation/examples/stage3-b)含 24 条 4 维初始向量、10 次写、6 次查询和三个查询快照（S=5、8、10）。独立目录的重新生成与校验中，除重新写出的 `evaluation.json` 外，14 个工件的 SHA256 与仓库样例一致；样例邻居由精确扫描生成，Recall@10=1.0 不是 Engine 或近似算法结果。

| 复核中发现的问题 | 修正与回归范围 |
| --- | --- |
| 初版写操作数、负载比例及 `run_id` 与轨迹不符 | 写操作数改为 10（共 16 行），比例按 6 查、4 插、6 更新，统一运行身份；固定轨迹不按比例重新抽样 |
| 输入到达数被误当成提交前缀，跨运行结果和错序可通过 | 轨迹不预设提交序号或查询快照，按实际成功收据和查询 S 重建；验证 operation_id 唯一、轨迹/工件一一关联、写序连续、快照前移和回退，以及不确定写入后的序号边界 |
| upsert、短成功结果、非零起点和 pending 漏判 | 新 ID 可 upsert；成功结果数检查 `min(K, live_count)`；非零起点校验基线版本来源、唯一性和最大序号；按请求种类核对 pending、窗口和守恒计数 |
| 结果与输入证据不完整 | 验证输入与轨迹哈希、查询 ID 和载荷映射、查询数、邻居距离及旧版本；不完整轮次也做结构检查，不计分并退出 2；无效工件覆盖旧评测文件并退出 1 |
| Job 字段缺失、峰值回退或配置与实际不符 | 校验 Job 限额、峰值、退出状态、采样和 `direct_reads`；累计峰值跨不可用采样仍不得回退。内核高水位超限保留原值并标记 `requires_review`，不据此给出内存合规结论 |
| 只复制 ReadView/DeltaPin 不固定资源；精排和导航 scratch 上界不清；缺版本目录可能静默丢数据 | 引入租约、全局写序号、稳定前缀及 WAL 前可撤销尾槽；将段数、候选、复制块、精排与导航纳入预算；区分未适配、目录损坏和读取失败 |
| 夹具生成可能覆盖既有目录，小种子配置可能无法覆盖设定快照 | 参数预校验、排他创建目录，按工作负载规模选择可实现的快照覆盖；默认夹具保持可复现 |

B 侧原有 54 项动态回归先增至 78 项，再增至 87 项。另有 30 个契约反例；新增检查覆盖合法并发、等时刻、失败、拒绝及非零起点等对照，避免把所有输入一概拒绝。以上是协议、夹具和消费端的复核记录，真实并发发布、WAL 重放与多代次切换仍须运行验收。

## A 侧存储与基准契约

日期：2026 年 11 月 17 日冻结修订，版本 STORAGE-A-1.1，对应 API-1.2、EVAL-1.1 和 DESIGN-1.1；FORMAT-1 的 WAL 字节布局保持不变。本文件定义 A 的交付，供 B 对接。交接关闭情况见[冻结记录](stage3-freeze.md)；后续实现见[第五阶段读优化](stage5-read-path.md#a-侧读路径优化)和[第六阶段 WAL 底层](stage6-write-recovery.md#a-侧-wal-底层)。

### 1 A 侧范围与交接

| 边界 | A 提供 | B 提供或继续确认 |
| --- | --- | --- |
| 图读取 | FileRegistry、BlockReader、ReadBackend、只读块租约 | 原生节点定位、逻辑 ID/版本映射、IndexAdapter 与候选扩展 |
| 增量与工作区 | 预算分区、资源预约及模式切换约束 | DeltaStore 的稳定槽与前缀、RequiredScratch 的实际大小 |
| WAL | FORMAT-1 编解码、完整追加、同步、轮换和失败语义 | 序号分配、冲突判断、业务发布、日志恢复编排 |
| 后台任务 | 资源和 I/O 配额、文件延迟回收支持 | 合并切点、清单持久发布依据、新视图及尾部拼接 |
| 基准工件 | C++ 到达/计时/有界输出契约、成功与失败样例 | 输入动态轨迹、首次构建配置、独立答案与最终评测 |

首次构建仍由 B 定义 vector_build 输入、参数及工件。A 的交接要求是：构建单独放入受限 Job，所有依赖子进程不得逃逸；记录输入/输出哈希、峰值和独立构建限额；在 staging 使用唯一目录，文件关闭/同步后按存储协议发布；失败不覆盖可用 CURRENT；明确从原生节点到逻辑 ID 的映射及版本 0；窄字符依赖数据路径继续限制为 ASCII。大规模后台构建没有资源上界证据时返回 unsupported，不放宽运行限额。

### 2 文件与只读块

声明位于 [storage.hpp](../include/agent_io/storage.hpp)。FileLease::SizeBytes 表示允许读取的实际物理文件长度，自有尾部填充的逻辑长度由 B 的段元数据约束。

- FileRegistry::Open 只注册已存在的不可变文件，探测对齐并持有句柄。同一实际文件的别名共享 FileId；实现用文件身份去重，不能仅比较路径字符串。注册信息与句柄也占元数据预算，溢出返回 resource_exhausted。
- BlockLocation 同时携带 BlockKey 与 FileLease。必须核对文件身份、正长度、偏移加长度无溢出、读取不越界及对齐。FILE_FLAG_NO_BUFFERING 不满足时明确返回错误，不偷偷改成缓冲读取。
- BlockLease::Bytes 长度恰为 key.byte_count，只有成功填充后才公开。租约同时固定文件、稳定只读缓冲及预算预约；调用方可以拷贝 shared_ptr，最后一个引用释放后才允许回池。不得保存租约之外的裸 span。
- 缓存驻留块及被调用方固定的已驱逐块均占 cache 分区；已驱逐但仍被固定的块不能算成已回收。启用缓存时，未命中缓冲在分配前先尝试 cache 预约，成功后连同在途填充都占 cache；不能预约时可用 workspace 作不入缓存的需求读取。禁用缓存时完成块与在途缓冲都占 workspace。分区归属在分配至释放期间固定，不进行没有接口保证的跨分区转移。预取仅使用 cache，不能借 workspace 挤占需求读。

#### 2.1 批读取与在途去重

ReadBatch 是同步等待边界，可以由 IOCP 后端在内部并行提交：

1. options.deadline 为当前进程 steady_clock 的绝对期限，包含准入、排队和读取；demand 或 background 合法，prefetch 必须使用 TryPrefetch。
2. 空批返回空数组；非空批最多 max_inflight_reads 项（重复项也占输出槽），超出返回 invalid_argument，B 必须分批。整个输出数组、等待者及其所固定的数据必须先能预约，不能靠分批循环累积无限块。
3. 成功返回与输入等长、同序的非空租约，重复键可共享同一租约。失败返回一个 Error，不向调用方返回半批或半块。
4. 相同完整 BlockKey 的并发未命中共享一个后端提交，缓冲区只允许一个填充者。失败扇出给全部仍等待者，不入缓存。重试是新请求，只有原请求完成后才能重用缓冲。
5. 超时只解除当前等待者，已接管 I/O 仍持有 FileLease、BufferLease、预算和在途槽直到最终回调。其他等待者继续；最后等待者离开也不能提前释放内核在用的缓冲。超时查询的排空尾部继续占原查询准入槽及所需工作区；最后相关请求完成后才归还，防止反复超时绕开 max_queries。
6. 需求读命中在途预取时提升等待优先级、增加逻辑需求计数，不重复提交。调用方输出槽和工作区引用必须存活到等待者解除，回调不能访问已返回调用的栈变量。
7. BlockReader::Drain 的调用者先阻止所有新 ReadBatch/TryPrefetch，等待已接管 I/O、回调及内部等待者处理完毕；不等待外部只读租约释放。租约的池/计费状态必须能独立存活到最后释放，随后才允许销毁资源拥有者。

第二阶段 ProbeReader 借用 DiskANN 缓冲并在 Submit 内完成，只证明同步适配可行，不能直接用于 IOCP。正式 B 适配器先持有 ReadBatch 返回的租约再复制到上游缓冲；若要与计算重叠，由 B 将上游批读取拆分为可调度批次并保留租约，不能把同步返回接口描述为已实现计算/读取重叠。

TryPrefetch 不等待容量。合法请求返回 admitted（新在途）、already_present（缓存或在途已有）、dropped（关闭推测、期限到、配额/预算不足）。非法块返回 invalid_argument，关闭后返回 closed；admitted 只表示已接管，不保证最终读成功。后续异步错误计入 I/O 错误，需求等待者会得到同一错误。

#### 2.2 延迟回收

B 仅在新清单持久发布、旧发布者与所有旧 ReadViewLease 已释放且恢复协议允许回收后，锁外调用 Retire(file_id)。视图计数归零由 B 确认；此时独立 BlockLease/在途读仍可能持有文件。A 标记退休、从缓存和注册表移除强驻留引用、禁止其重新入缓存；已有 FileLease/BlockLease/在途读继续可用。重复 Retire 同一已知 ID 幂等，未知 ID 返回 not_found。

退休文件在本进程结束前不得再次 Open；新代次使用新路径、新身份。CollectRetired 是非阻塞回收尝试：仍有外部引用时保留待回收条目并成功返回；全部引用释放后才关闭句柄并删除文件。删除失败返回带系统错误的 io_error，保留待回收记录与磁盘计量以供重试。FileRegistry 必须活到这些租约结束，不因 Engine 对象先销毁而提前删文件。

块引用、旧查询固定的完整段集合和回收待办都计入保留资源。段目录及 CURRENT/WAL 的删除决定由 B 作出；A 不依据缓存为空自行推断数据已可删除。Windows 发布/恢复故障验收通过前，自动删除仍关闭。

### 3 资源预约、模式和背压

ResourceGovernor::TryReserve 是非阻塞操作，bytes 必须大于 0；不能满足时返回 resource_exhausted。每一实际分配由相同生命周期的 BudgetReservation 固定，shared_ptr 的拷贝不重复计费；pool 保留的空闲分配仍计费。内存释放之后才能释放预约，所有权转移时不能出现未计费间隙。

MemoryRegion 分为 cache、delta、metadata、workspace；reserve 是不可供普通分配消费的峰值余量，不提供对应枚举。TrySwitchMode 是原子改变分区上限，不是增加总额度。它允许先驱逐无引用缓存，但不得等待资源或持 publication_mutex；若任一实际占用仍超目标分区，返回 resource_exhausted，生效模式不变。调用方串行协调模式切换与维护任务，不能并发启动多个重建。

以下参数来自 [阶段二容量输入](../configs/stage2-capacity.json)，作为后续百万条、768 维的配置候选：

| 分区 | query 字节 | rebuild 字节 | 包含内容 |
| --- | --- | --- | --- |
| cache | 245760000 | 100663296 | 块、缓存索引/替换信息、已驱逐但仍固定的缓存分配 |
| delta | 122880000 | 67108864 | 活跃、冻结及旧查询固定的稳定槽 |
| metadata | 122880000 | 167772160 | PQ、新旧代次目录、文件注册表、控制结构与预算预约自身开销 |
| workspace | 92160000 | 245301248 | 查询 scratch/影子表/候选、I/O、写队列/WAL 编码、基准队列、后台构建 |
| reserve | 30720000 | 33554432 | 未归属开销及峰值余量 |
| 总额 | 614400000 | 614400000 | 外部 Job 与内部计费分别记录 |

rebuild_memory 缺省为 null：允许静态读，需构建新段的 Checkpoint/自动维护返回 unsupported。提供时两个模式 total_bytes 必须相等，各分区和必须等于总额；metadata/workspace/reserve 必须为正，cache 可为 0，delta 必须能容纳配置的稳定槽。关闭缓存不自动增加其他分区。

维护状态机：

```text
query -> preparing -> rebuild -> releasing -> query
            |                        |
       准入失败退回            旧引用未释放时保持 rebuild
```

1. B 提供候选输出大小、PQ/目录、临时工作区及切点 C；A 检查段数/代次/空间，压缩未固定缓存，并 TrySwitchMode(rebuild)。准备阶段停止新增高开销查询/写入预约以防无限饥饿，已有调用继续。
2. 模式切换后先预约后台工作区，候选上限为 209715200 字节，剩余 workspace 为 35586048 字节；前台已预约/新准入及日志、I/O 必须共同装入剩余额度。不满足时不启动任务，尝试退回 query。
3. 新旧 PQ 同时驻留也必须预约 metadata。最多一个维护任务；构建子进程纳入同一个 Job，不能只记 IPC 缓冲而遗漏其实际内存。无法有界预约第三方分配时拒绝任务并报告 unsupported。
4. B 完成清单/视图切换后释放构建工作区；旧代次仍固定的内存、文件和增量继续收费。TrySwitchMode(query) 只有各占用已装入 query 上限时才成功，失败时保持 rebuild 并对新任务背压。
5. 失败回退同样等已接管 I/O 和构建进程退出后释放资源，staging 残留计磁盘占用，不报告发布成功。

首次离线构建独立运行，使用 build-run.json 的独立 Job 限额；在线维护子进程必须加入引擎所在的同一受限 Job，不能新建平行计量域而遗漏其占用。若叠加更小的嵌套限额，它也必须仍受父 Job 总额限制。在线子进程实际内存同时由父 Job 约束与后台 workspace 预约覆盖，不与进程内构建工作区重复预约同一分配；IPC 等额外分配另计。受限关系必须在挂起创建后、恢复线程前建立，加入失败即终止任务且不执行构建；只设置 workspace 数字不等于完成 Job 归属。阶段二 job_process_tree 仅证明启动器的进程树机制，真实在线维护集成留实现验证。

ResourceLimits 及 ReadScheduling 对应 [engine.hpp](../include/agent_io/engine.hpp)：

| 参数 | 本版初值 | 强制条件 |
| --- | --- | --- |
| max_disk_segments | 16 | >0；当前、正在构建、旧查询固定及退休待删段的去重并集 |
| max_retained_generations | 2 | ≥2；当前/候选新代次/仍固定旧代次的去重并集，发布不额外重复计数 |
| max_retained_delta_vectors | 12288 | >0；活跃/冻结/旧引用槽总和，另检查真实分配字节 |
| max_delta_segments | 4 | >0；所有仍占资源的增量段，包括旧引用，不是磁盘段数 |
| min_free_disk_bytes | 42949672960 | 准备维护时 free ≥ max(该门槛, 新输出+临时文件+WAL 增长预约)；实际分配仍需错误处理 |
| demand_reserve | 8 | >0；低优先级不能占用这部分在途能力 |
| background_reserve | 1 | >0；维护活跃时需求读不能挤占这部分在途能力 |
| max_background_reads | 8 | ≥background_reserve，≤总在途-demand_reserve |
| demand_burst_before_background | 8 | >0；后台有待办且槽/预算可用时，最多连续提交这么多需求读后须服务一个后台请求 |

每个引擎请求总上限仍为 max_inflight_reads，预取还受 max_prefetch_reads 与查询 prefetch_blocks 限制。预取上限不得大于总量减两个 reserve；所有加减先检查上下界。后台不活跃时可将其保留槽借给需求，活跃时停止新增借用并等已借用请求排空，之后保证后台保留槽。需求读不抢占已提交 I/O，WAL Sync 是独立写路径，不能放进可丢弃预取队列。

准入按实际容量计算：向量载荷 dimension×4；64 条写请求还包含 FORMAT-1 帧和队列开销；64 个 4 KiB I/O 至少 262144 字节；8 查询影子表候选为 8×12288×32=3145728 字节；每查询 PQ scratch 约 3 MiB 只是阶段二估算，B 必须按参数给出实际上界；候选、精排、结果租约、池空闲和分配器开销另计。不能用上述载荷乘法冒充完整分配上界。

### 4 WAL 编码与提交交接

字节定义仍以 [FORMAT-1](storage-protocol.md) 为准。本阶段只提供下列声明与实现约束：

| 入口 | A 的保证 |
| --- | --- |
| WalFrameBytes | 正维度、溢出检查后返回 align_up(64+dimension×4+4,8) |
| EncodeWalFileHeader / DecodeWalFileHeader | 输入/输出头恰为 64 字节，校验 magic、格式、UUID、start_sequence>0、保留位和 CRC32C |
| EncodeWalFrame | span 载荷仅同步借用；输入有限 float32、合法操作、sequence>0；输出容量不足不写；成功返回帧长度，尾部补零 |
| DecodeWalFrame | expected_dimension>0；max_frame_bytes 足够；输入可包含后续帧，只解析首帧，成功 consumed_bytes=frame_bytes |
| CreateWalWriter | 独占创建唯一日志文件，写完整文件头并同步成功后返回；不打开未知旧尾继续追加 |
| Append | 只接受一个合法完整帧，序号符合当前文件连续性；处理短写，不等于持久化 |
| Sync | 同步此前完整追加，成功后由 B 发布并确认 |
| Rotate | 仅在已完成同步和发布的组之间调用；旧文件同步成功后关闭，next 的实例相同、序号为下一条；创建并同步新头后才成功 |
| Close | 幂等关闭并报告此前错误，不代替提交 Sync，不隐式确认业务；异常析构只尽力关闭 |

DecodeWalFrame 对不足 64 字节的合法头前缀或已校验头之后的不足帧返回 need_more，consumed_bytes=0，payload 为空，其余业务字段置零/不得使用；已经足够判断非法 magic/版本/保留位/长度的输入直接 corruption。完整帧 CRC 错误永远是 corruption。只有 B 的恢复器可以依据“最新日志且真实 EOF”决定 need_more 是否允许丢弃；非 EOF 继续取数据，历史封闭日志缺尾报 corruption。

解码 payload 是借用原输入的字节 span，不是本机 float 指针；B 必须按小端读取，不能 reinterpret_cast 未对齐数据。编码函数在写输出前完成参数与容量校验；CRC 范围只含头和载荷，头 CRC/帧 CRC 不混用。

WalOptions 默认值为 rotation_bytes=67108864，max_frame_bytes=1048576。两者须满足 64+max_frame_bytes≤rotation_bytes≤4294967296，当前维度的帧≤max_frame_bytes。达到文件阈值前 B 在组边界轮换，单帧/提交组不跨文件；组装组时不得超出当前文件剩余量，必要时先轮换。无记录的新文件不推进序号。

Append 一旦已尝试系统写入后失败，即使无法判断落盘长度，也按 may_have_applied 返回并永久停止本 writer 的后续追加；完全未开始写入的校验/准入错误为 none。Sync 失败使此前未确认组都不可确定。B 将状态切到 recovery_required，未开始追加的队列项返回 none；不能轮换新文件后继续报告成功。原生系统错误应立即保存。

B 对已同步组的发布必须不再分配；operation_id 只用于基准关联，不改变 FORMAT-1。恢复、CURRENT 替换和 WAL 删除由 B 编排，A 不自行推断 checkpoint 已覆盖哪些记录。

### 5 C++ 基准的生产端

值类型见 [benchmark.hpp](../include/agent_io/benchmark.hpp)，字段见 [基准输出协议](evaluation-protocol.md#8-c-基准输出字段)。阶段三的夹具覆盖静态运行。当前真实 Engine 基准支持静态和混合读写。见[第四阶段基准交付](stage4-static.md#a-侧并发基准)与[混合读写复测](stages-1-7-issue-register.md#本轮修订证据)。

- 所有预定到达先在 C++ 计数，operation_id 在本轮唯一，重试必须使用新标识并另存关联，不能悄悄替换失败记录。
- 有界客户端队列同时受条数和字节限制。请求借用的输入/复制的写载荷、worker、结果队列与日志线程同属 Job；队列分配和保留容量占 workspace，不在引擎预算外另开无限缓冲。
- 每个已进入 API 的请求在开始前预约一个有界结果槽，完成时必须能无分配记录结果。调度者至少保留一个独立的有界拒绝记录槽，通过日志线程流式输出，不在调度线程执行阻塞文件写；该槽同样计入队列条数与字节总额。日志拥塞不能暂停到达时钟，若连拒绝记录也无法完整投递，整轮以工件不完整失败退出。
- logger 没有无限回退列表。结果队列条数/字节、max_record_bytes 在运行前检查能容纳最大 K、错误消息与载荷定位；记录过大/磁盘写满使 run_incomplete=true，退出码 5。
- completed_ns 在 API 返回、结果形成时捕获，不包含之后日志落盘时间；队列/日志争用造成的实际调用延迟保留。序列化/日志 I/O 与物理设备、总日志字节另行报告。
- 有限窗口结束后排空 API、结果队列和引擎 I/O；排空期限内仍未完成者计 pending，不能删掉。没有运行前后静默点时不从非原子 Stats 拼出请求守恒。

BenchmarkLimits 初值 workers=1、client_queue_capacity=128、client_queue_bytes=1048576、result_queue_capacity=128、result_queue_bytes=1048576、max_record_bytes=65536。workers/capacity/record 均>0，两个 byte cap 各≥max_record_bytes，初始化分配失败直接报错；实际多槽预留按记录大小核算，不能把 capacity×max_record_bytes 当作已经分配的隐含额度。

### 6 具体交错推演

| 输入与交错 | A 的处理与资源释放 | B 的处理与结果 |
| --- | --- | --- |
| Q1 固定 S=7、文件 F1，随后 id=42 更新到 8 | Q1 的 F1 与块租约保留；不通过可变缓存条目覆盖旧字节 | Q1 只用≤7 的版本；写入 8 同步且发布后，新 Q2 可以看到 8 |
| 合并切点 C=10，新图 F2 发布时 Q1 仍固定 F1 | F1 与两代资源继续计费；收到 Retire 后只排退休，独立块/在途引用释放后 CollectRetired 才删除 | B 发布时拼回>10 的尾部，等旧发布者/Q1 视图释放且清单及恢复安全成立后，锁外请求 Retire |
| sequence=11 的 WAL 只写入半帧后进程退出 | Append 无法成功完成，不能被视为已同步；重启解码最新 EOF 返回 need_more | B 丢弃未完成尾，不确认 11；完整帧 CRC 错误则 Open 失败 |
| Q1/Q2 共享 F1 的同一块，Q1 超时，随后 IOCP 读失败 | Q1 脱离，缓冲与槽仍保留；失败传给 Q2；回调结束后归还；不缓存半块 | Q1 记录 deadline_exceeded，Q2 记录 io_error；均失败计数，结果不补旧版本 |
| 切 rebuild 时旧查询固定缓存 120 MB，目标 cache 100663296 | TrySwitchMode 返回 resource_exhausted，mode 仍 query，不能暂借 reserve | B 等引用释放或让维护准入失败；不启动第三方全量构建 |
| 序号 12 Append 完整、Sync 报错，后面仍有两条排队写 | 12 返回 may_have_applied；停止 writer；后两条未追加为 none | B recovery_required；工件标 requires_review，恢复前不宣称动态正确 |

以上是设计推演；缓存并发、模式切换、WAL 和进程恢复仍须在对应实现阶段做故障测试。

## B 侧索引与动态评测契约

日期：2026 年 11 月 17 日。冻结版本 INDEX-B-1.2，对应 API-1.2、EVAL-1.1、STORAGE-A-1.1 与 DESIGN-1.1；FORMAT-1 的 WAL 字节布局不变。1.1 补齐全局序号、捕获前缀和工作区参数；1.2 补齐清单类型及逻辑读取/预取诊断。旧轨迹不再接受 `sequence` 或 `committed_prefix_at_arrival`，须重新生成。布局与接口见 [index.hpp](../include/agent_io/index.hpp) 及[冻结记录](stage3-freeze.md)。

实现补记：静态 IndexAdapter、首次构建、版本目录与清单已在[第四阶段](stage4-static.md#b-侧静态检索与独立评测)实现；静态基线采用自有 FORMAT-1 图，DiskANN 是当时的选型，不是现有首建后端。动态 `DeltaStore`、跨段版本融合与合并仍是本契约规定的目标。

### 1 B 侧范围与交接

| 边界 | B 提供 | 依赖 A 的保证 |
| --- | --- | --- |
| 图读取 | 原生节点定位、逻辑 ID/版本映射、IndexAdapter 与候选扩展 | BlockReader 只读租约、在途去重、预取准入 |
| 增量与工作区 | 稳定槽、已提交前缀、冻结、RequiredScratch 上界 | 预算分区、ResourceGovernor 预约、模式切换 |
| 首次构建 | vector_build 输入、参数、受限域、staging 与发布编排 | Job 内子进程不逃逸、文件发布与回收支持 |
| 清单与目录 | 清单字段、版本目录布局、工件与哈希 | 清单刷盘/替换原语、恢复时不自动选旧清单 |
| 动态评测 | 输入轨迹、独立精确答案、召回与守恒检查 | 查询/写入工件字段与有界输出 |

B 不重新发明磁盘图算法。底层构图与原生格式沿用已固定的 DiskANN 0.6.1（提交 `4c31367` 加两处补丁），B 只负责适配、版本语义、增量层与评测。任何绕过 BlockReader 的读取必须按第 9 节披露，不得声称读路径已替换。

### 2 原生节点定位与逻辑 ID/版本映射

四类标识互不替代：

| 标识 | 类型 | 含义 |
| --- | --- | --- |
| VectorId | uint64 | 对外逻辑 ID，同 ID 不重复出现在结果中 |
| NativeNodeId | uint32 | 段内图节点编号，仅由适配器解释 |
| SegmentId | uint64 | 不可变段身份，与清单条目一一对应 |
| Sequence | uint64 | 提交序号，0 为首次构建版本，其后严格递增 |

- `IndexAdapter::Locate(segment, node, lease)` 只接受传入 `ReadViewLease.view` 内的段；租约为空、与实例或段集合不匹配时拒绝调用，未知段返回 `not_found`，节点编号越界或推导的字节范围超出段长返回 `invalid_argument`，已注册但布局不符返回 `corruption`。偏移计算为 block_index × block_bytes + offset_in_block，并检查乘加溢出。引用不存在节点的边不是错误源，适配器按截断处理并计入候选统计之外。
- `NodeLocation` 的 `block_index` 与 `offset_in_block` 由段布局和 `block_bytes` 推导，不接受调用方算术；读取字节数固定为 `layout.row_bytes`。B 不把行号直接当块号使用。
- `SegmentDescriptor::layout` 每段固定，Open 时校验 `row_bytes` 覆盖三个偏移与最大字段、且按 `block_bytes` 对齐向上取整不溢出；不一致直接报 `corruption`，不做兼容性重解释。
- 段内一个逻辑 ID 只保存该段覆盖范围内（`covered_sequence` 及以下）的最高版本；跨段允许重复 ID。版本 0 表示初始数据，未更新的数据在合并后仍保留版本 0，不能把合并切点当作新业务版本。
- 快照内某 ID 的可见版本，是该 ID 在增量前缀影子表与各段版本目录中 `version ≤ snapshot_sequence` 的最大值；不存在则不可见。不查询任何"全局最新版本"映射。
- 版本过滤只影响结果资格，不影响图导航：旧版本节点仍可作为入口与邻居参与扩展。删除入口或导航边会让召回不可比，禁止实现为"过滤即剪枝"。
- 合并产生的新段覆盖 `covered_sequence = C`，切点以上更新不进该段；旧段在视图仍引用时保持可定位。

### 3 候选与总预算

- `Candidate.compressed_distance` 只用于排序探索，**永远不得作为返回距离**。返回距离必须来自原向量、相同度量的 float64 累加，写入 `exact_distance`；未精排的候选该字段为空。
- `CandidateBudget::total_limit` 默认 128，是跨段合并后的候选上限；`per_segment_limit` 默认 64，在各段内部先截断再合并，防止单一大段饿死其他段；`delta_row_limit` 默认等于 `max_retained_delta_vectors`（12288）；`workspace_bytes` 是调用方提供的每查询可预约额度，`ComputeScratchPlan` 独立推导需求并与之比较，适配器不得自行放宽。
- 合并顺序：按 `(exact_distance 或 compressed_distance, VectorId)` 升序；同 ID 只保留快照内最高可见版本；合并后超过 `total_limit` 时截断并置 `candidate_limit_reached = true`。
- `ExpansionState` 语义固定：`exhausted` 表示图遍历自然结束；`more_available` 表示上游仍有未展开节点，因期限或预算停止；`budget_exhausted` 表示 `total_limit` 或 `per_segment_limit` 用尽。三者都可能是成功返回。
- 扩大候选预算即重新调用 `Expand`：初版不提供可恢复游标，必须从入口点重新开始；`ExpansionResult` 只报本次调用计数，不累加上一次。可恢复游标属后续替换项，不能在文档中提前宣称。
- 计数口径：`logical_blocks_read`/`logical_bytes_read` 只累计本次 Expand 成功需求读取返回的块条数及 key.byte_count 之和；重复输入、缓存命中和共享在途仍各计一次，失败整批不计成功获取，Refine 的读取不混入 Expand。两者不是后端提交/完成量。`prefetch_admitted` 只数本次 TryPrefetch 返回 admitted 的次数，不含 already_present/dropped；`prefetched_keys_used` 是本次 Expand 曾 admitted 且后来被本次成功需求获取的不同完整 BlockKey 数，单次 Expand 每键最多一次。它只是本查询的使用诊断，其他查询消费、同键多次驻留和失败均会使它不同于引擎计数；不得求和后冒充 EngineStats.prefetch_consumed。
- 后端真实接管、完成字节和预取首次消费，以 A 的 EngineStats 和 EVAL-1.1 engine_counters 为唯一来源，不以并发前后 Stats 差值分摊到查询。全局 `prefetch_consumed` 在需求首次合入预取在途或命中其驻留块时计一次，即使后续读取失败也不撤销；淘汰后新接管预取才开始下一周期。需求接管的同键 I/O 不因后续 TryPrefetch.already_present 改成预取。所有内部计数检查 uint64 溢出。
- 计算 prefetched_keys_used 所需键集合由候选/预取上限推导容量并计入 navigation_bytes；不能为诊断指标另开不受预算约束的容器。
- `ExpansionRequest.k` 为本次查询 K，必须满足 0<k≤budget.total_limit；`deadline` 是当前进程 `steady_clock` 的绝对期限。到期限时若已获得不少于 min(K, live_count) 的有效候选，可成功返回并置 `more_available`；否则返回 `deadline_exceeded`，不得返回半批候选让上层误当成完整结果。最终查询仍须完成原向量精排。
- `Refine(const RefinementRequest&)` 显式接收候选、查询向量、`ReadViewLease`、CandidateBudget 和同一查询期限；只对传入候选精排并再次过滤非当前可见版本，不得引入新候选。候选数超过 `budget.total_limit` 返回 `invalid_argument`；精排在期限内未完成则整个查询失败，不能重新起算超时。Expand/Refine 产生的 vector 容量均由调用方持有的查询预约覆盖，直到这些 vector 销毁，不在方法返回时提前释放预算。

### 4 DeltaStore 稳定槽与前缀

```text
ReserveSlot -> WriteSlot -> PublishPrefix（publication_mutex 下）
     |              |
     +-> CancelLastSlot（仅 WAL 追加前，按尾部逆序撤销）
                                 |
                              Freeze -> 协调器切换新活跃段
```

- `ReserveSlot` 只分配不发布，容量用尽返回 `resource_exhausted`；已分配未发布的槽对任何查询不可见。槽在 `retired` 且所有视图释放后才归还，`DeltaSegmentInfo::bytes_reserved` 覆盖活跃、冻结与旧引用槽。
- 单写协调器串行调用 ReserveSlot/WriteSlot/CancelLastSlot。冲突、校验和其他可失败的准入尽量先于预留；WAL 追加前失败时，`CancelLastSlot(slot)` 撤销 active 段最后一个未发布槽（可已填好），清除记录并回退预留尾部，多槽按逆序撤销。非尾槽、已发布槽和 frozen 段返回 `invalid_argument`；仅这种从未发布的尾部可以重用。开始 WAL 追加后禁止撤销，失败按不可确定写入进入恢复。否则一次 insert 冲突就可能留下永远不能发布的空洞。
- `WriteSlot(slot, id, sequence, values)` 接收写协调器分配的全局 sequence>0，同时保存 `DeltaSlot.sequence = DeltaSlot.version = sequence`。WAL 恢复传入原始序号；轮换不从局部槽号重新编号。要求槽已经 ReserveSlot 且尚未填充或发布，维度与数值合法；不合法返回 `invalid_argument`。每次预留只填充一次，不能在 WAL 编码后改写槽内容；成功不改变可见性。
- `PublishPrefix` 只在 active 段前进不后退，`new_prefix ≤ slot_capacity`，新增覆盖槽必须全部写完，槽内全局序号严格递增；缺槽、未写槽或乱序拒绝发布。协调器在追加 WAL 前验证新增组恰接上全局连续前缀，跨段轮换也不能跳号；WAL 同步成功后持有 `publication_mutex` 一次性发布槽前缀与全局 S。成功发布路径不分配，不因正常预算不足失败。前缀以内槽位不再改写，冻结后不得推进 frozen_prefix。
- `Freeze` 仅在提交组之间、没有未发布预留槽时执行；否则返回 `invalid_argument`，不能丢弃已准备或已追加 WAL 的槽。它在 `publication_mutex` 下把当时 `committed_prefix` 记为 `frozen_prefix`，返回 `state = frozen`；此后该段不再接受 ReserveSlot/WriteSlot/CancelLastSlot/推进前缀。协调器负责在冻结后切换到已预留的新活跃段，冻结前缀不变。
- `CapturePin()` 在 `publication_mutex` 下返回 `DeltaPin{segment, committed_prefix}`，不分配、不抛异常；捕获视图保存该值。查询只读 `< committed_prefix` 的槽，前缀外即使随后发布也不进入该视图。适配器不得缓存跨视图的槽指针或容器长度。
- `SlotRecord(slot, pin)` / `SlotValues(slot, pin)` 验证 pin.segment 与本段一致，前缀不超过已发布或冻结前缀；越界前缀返回 `invalid_argument`，未知段或 `slot >= pin.committed_prefix` 返回 `not_found`。这些范围检查不能证明 pin 确实来自旧快照：调用方只能使用同一 ReadViewLease 中的原始 pin，不得手工扩大前缀。SegmentId 在实例内不复用，避免旧 pin 命中新段。调用方通过 lease.lifetime 同时持有 DeltaStore，返回的只读 span 不能超出租约；DeltaPin 本身不是所有权句柄。
- `SlotId` 是槽位序号，不是逻辑 ID。`DeltaSlot` 固定 32 字节（4 字节槽号 + 4 字节对齐 + 8 字节序号 + 8 字节 ID + 8 字节版本），与 A 侧影子表 `8 × 12288 × 32 = 3145728` 的估算口径一致。
- 冻结段转成磁盘段时，发布把"冻结内存段"替换为等价磁盘段，`snapshot_sequence` 不回退；旧查询继续持有自己的内存段引用。

### 5 快照内部类型

`ReadView` 对应 [architecture.md](architecture.md) 第 4 节的内部结构，可拷贝、定长、捕获时不分配：

| 字段 | 约束 |
| --- | --- |
| instance_id | 与当前实例一致；不一致按 `closed` 或 `not_found` 处理，不当作新实例 |
| view_generation | 单调递增，仅用于事后关联工件，不参与结果正确性 |
| snapshot_sequence S | 捕获时已发布序号；视图只反映 ≤ S 的增量记录 |
| manifest_generation | 视图对应的清单代次，用于核对段集合与工件 |
| segments[16] / segment_count | 条数 ≤ `kMaxSegmentRefs`，与 `max_disk_segments = 16` 一致 |
| deltas[4] / delta_count | 条数 ≤ `kMaxDeltaPins`，与 `max_delta_segments = 4` 一致 |
| live_count | 视图内有效去重 ID 数，用于判断 `min(K, live_count)` |

- 字段在 Open/发布时已校验，捕获路径只做断言式检查；捕获不应返回 `resource_exhausted`——若捕获会分配，说明结构设计已偏离本契约。
- `ReadView` 是无所有权的定长元数据；复制它或 DeltaPin 不延长任何资源生命周期。适配器 Locate/Expand/Refine 必须接收 `ReadViewLease{view,lifetime}`，不能只凭裸 ReadView 发起读取。B 的 ReadViewLifetime 具体对象固定该 view 全部磁盘注册、DeltaStore 和预算预约；不得把来自不同发布状态的 view 与 lifetime 拼接。
- 生命周期对象及 shared_ptr 控制块在发布前、锁外准备并计入 metadata；同一资源集合的多次前缀发布可复用该对象。捕获在 publication_mutex 下复制元数据和已有 shared_ptr，不分配；旧发布者和所有查询租约均释放后，才允许锁外安排 Retire，不能在最后引用的析构中持发布锁做 I/O。两代资源及其空闲保留池持续计费。
- 查询返回前释放自己的 lease 和可释放工作区，不得跨请求缓存。已接管 I/O 的文件、缓冲、预约及查询准入槽按 A 的规则保留到完成；不能因超时返回而提前回收仍在使用的工作区。
- 对外不提供历史快照句柄：`snapshot_sequence` 只用于评测关联，不能据此重新 Search。

### 6 RequiredScratch 计量

`ComputeScratchPlan(const ScratchRequest&)` 的全部字段必须由参数推导，不接受小数据实测估算。输入显式携带 dimension、CandidateBudget（含 total_limit/per_segment_limit/workspace_bytes）、delta_slots、segment_count、max_degree、copy_buffer_blocks、block_bytes、上游 pq_scratch_bytes 和 navigation_scratch_bytes：

| 字段 | 推导 |
| --- | --- |
| shadow_table_bytes | delta_slots × 32（槽记录表）；若实现额外存哈希桶，按实际结构另加并说明 |
| candidate_array_bytes | (2 × budget.total_limit + segment_count × budget.per_segment_limit) × sizeof(Candidate)，覆盖 Expand 输出与 Refine 输出重叠存活；增量扫描复用有界总候选堆，不另攒 delta_slots 个候选 |
| refine_bytes | budget.total_limit × dimension × 4（原向量精排缓冲，一次性读取） |
| pq_scratch_bytes | 上游按实际压缩参数推导的字节上界，显式传入 optional 值；缺失返回 unsupported，0 仅表示已经证明无需该分配 |
| navigation_bytes | navigation_scratch_bytes，调用方按已打开索引的节点数/布局推导 visited、遍历队列、影子表额外哈希桶及其余控制/分配器开销的上界；缺失返回 unsupported，不能仅凭 max_degree 假定 visited 有界 |
| io_buffer_bytes | copy_buffer_blocks × block_bytes，覆盖需求读与预取的适配器复制缓冲；禁用预取不自动令需求复制缓冲归零，A 的块租约与在途缓冲另计 |
| total_bytes | 上述之和按 64 字节对齐累加 |

- `total_bytes` 是每查询上界，必须能装入 `workspace_bytes`；装不下时在准入阶段返回 `resource_exhausted`，不临时改用无限堆内存。
- 输入约束：segment_count≤16、delta_slots≤budget.delta_row_limit；预算和维度合法；所有乘加及对齐检查 uint64 溢出。额外导航、visited 表或第三方缓冲必须纳入已声明分配上界，否则返回 unsupported，不能只报告表内的部分分配。
- 实际峰值不得超过 `total_bytes`。实现若在某字段上界不足，返回 `unsupported` 并拒绝该查询，允许暂时降低 `prefetch_blocks` 或 `candidate_limit` 后重试。
- 维护模式（rebuild）下前台、I/O、写入/WAL 和基准队列共享 [STORAGE-A-1 第 3 节](#3-资源预约模式和背压)的剩余 35586048 字节；不是每查询各有这笔额度。调用方持有覆盖实际分配的 ResourceGovernor 预约，所有并发查询上界之和与其他占用共同装入剩余额度，模式切换不能释放旧查询仍持有的预约。
- 影子表只对已捕获增量前缀建立，大小随 `delta_slots` 而非全局 ID 数增长；不得退化为全量版本表。

### 7 首次构建受限域与 staging 发布

`vector_build --config <build.json>` 的字段以 [build-run.json](../configs/examples/build-run.json) 为准；下表用 JSON 路径书写，避免与嵌套结构不一致。

| 字段 | 约束 |
| --- | --- |
| `dataset.format` | 固定 `raw-f32le-v1`；`dataset.metric` 首版固定 `squared_l2` |
| `dataset.vectors` / `dataset.ids` | 无头行优先 float32 小端 + 对应 uint64 小端；路径必须为纯 ASCII |
| `dataset.vector_count` / `dataset.dimension` | 条数为十进制字符串，维度为有界整数；文件长度必须精确匹配，多一字节或少一字节都按 `invalid_argument` |
| `dataset.sha256.vectors` / `dataset.sha256.ids` | 正式运行必填真实哈希；示例可空但须标 `purpose = contract_example` |
| `native.max_degree` / `native.build_beam` / `native.pq_bytes` | 上游构图参数，原样传给依赖并原样记录；`build_beam ≤ max_degree` |
| `native.parameters` | 上游参数字符串，原样保存，事后不重新推导 |
| `native.version` / `native.native_version` | 依赖版本标识；`native_version` 是依赖自报的实际版本，未知写 null 并注明原因 |
| `limits.memory_limit_bytes` | 独立 Job Object 提交内存限额，覆盖构建进程及其子进程 |
| `limits.min_free_disk_bytes` | 默认 42949672960；准备阶段检查 `free ≥ max(该值, 输出+临时+WAL 预约)` |
| `limits.job_object` / `limits.measurement_scope` | 必须为 true / `build_process_tree`，否则峰值不可比 |
| `limits.max_peak_commit_bytes` | 声明的峰值上界，不得超过 `memory_limit_bytes`；超限按 `resource_exhausted` |
| `staging.directory` | 唯一目录、同卷、ASCII；`staging.reuse_allowed` 必须为 false，不复用上一次残留 |
| `output.directory` | 索引根目录，发布写入 `CURRENT`、`manifests/`、段文件；不得与 staging 相同或互相包含 |
| `output.checkpoint_sequence` / `output.generation` / `output.publish_current` | 首次构建固定 `"0"` / `"1"` / true |

构建流程：

1. 校验输入哈希、维度、文件长度精确匹配与 ID 唯一；失败返回 `invalid_argument`，不创建 staging。
2. 离线首次构建创建独立 Job 并设提交内存限额，在恢复构建进程线程前加入 Job；失败即终止、不开始构建。在线维护使用引擎同一 Job 及后台 workspace 预约，不能复用离线独立计量域绕开总额，详见 A 契约第 3 节。
3. 在 staging 生成段文件与版本目录，逐个 `FlushFileBuffers` 后关闭句柄。
4. 计算内容 SHA256、记录 `node_count`、`file_bytes`、`peak_commit_bytes`。
5. 按 FORMAT-1 第 5 节将段同卷移到 segments 的唯一正式目录后，写清单临时文件并刷盘，再发布为 `manifest-<generation>.json`；禁止清单引用仍在 staging 的文件。
6. 写 `CURRENT` 临时文件并刷盘，按 FORMAT-1 第 5 节替换；失败时保留旧 `CURRENT` 并进入需诊断状态。
7. 新清单持久发布后才切换视图；首次构建 `checkpoint_sequence = 0`。

失败语义：`published = false`，发布前的构建失败保留已有可用 `CURRENT`；CURRENT 替换报错时按 FORMAT-1 核查实际状态，不能假定系统自动回滚。staging 残留计入磁盘占用，不报告成功；构建内存超限按 `resource_exhausted`，输入损坏按 `corruption`，依赖不具备有界分配能力按 `unsupported`。离线首次构建与查询分开计量；在线合并必须和查询共用引擎受限域，其干扰属于动态评测成本。

`native_version` 记录依赖的实际版本标识。构建产物是本项目自有格式，不等于 DiskANN 原生索引可直接加载；两者关系须在交付文档中写明。

### 8 清单与版本目录工件

`Manifest` 定长可拷贝，`kMaxManifestSegments = 16`：

- `generation` 单调递增；`checkpoint_sequence` 为清单覆盖的最大提交序号；`live_count` 为清单内有效去重 ID 数。
- `segments[]` 每项包含段 ID/UUID、代次、种类、覆盖序号、条数、主图字节/哈希，以及 segment.json 的路径、逻辑/物理字节和哈希；`segment_count ≤ 16`，越界即 `corruption`。adapter、格式版本与 wal_replay_after 均在 Manifest 内显式提供，定长 ManifestText 不在发布时分配。
- 发布顺序固定为：段与目录已刷盘 → 清单临时文件刷盘并改名 → `CURRENT` 刷盘替换。任何一步失败禁止删除旧文件与日志。
- `ManifestBytes` / `EncodeManifest` / `DecodeManifest` 为声明，完整字段、64 KiB 上限、容量、错误与 UTF-8 JSON 规则唯一以 [FORMAT-1 第 2.1 节](storage-protocol.md#21-清单-json-与内存类型)为准。Decode 只核查哈希字段格式，Open 另外验证 CURRENT、segment.json 及其全部文件内容哈希，不能让纯 span 解码接口声称检查了磁盘。

版本目录：

- 自有格式沿用 FORMAT-1 的固定 32 字节小端记录，按逻辑 ID 升序：`id(8) + version(8) + node(8) + 8 字节保留零`。NativeNodeId 当前为 uint32，因此解码 node 时还要检查高 32 位为零，不能截断。禁止直接 dump C++ 结构体。
- 目录文件长度必须是 32 的整数倍；`EntryCount` 由清单与文件长度共同确定，两者不符即 `corruption`。
- `Find` 按页二分或稀疏定位，页读取必须经 BlockReader；目录对象和稀疏定位索引占 metadata，块缓冲按 STORAGE-A-1 固定占 cache 或 workspace，不重复改记 metadata。不得整体常驻，也不得在查询路径上一次性读入全部目录。
- `Find` 只返回该段内最高版本，不跨段合并；跨段可见性由查询的影子表逻辑决定。
- 本版所有可查询段都必须具备版本目录。`has_version_directory = false` 只用于描述尚未完成适配的产物，Open/发布查询视图时返回 `unsupported`，不得把段内 ID 判为不可见后继续查询。已声明具备目录但文件缺失或内容损坏时返回 `corruption`；目录读取失败按 `io_error` 使查询失败，不能降级为“无此 ID”。

### 9 PQ 与元数据绕行披露

- `IndexGeometry::pq_bytes_per_vector` 是上游实际为每条向量分配的压缩码字节数，不是参数声明值。取不到时返回 `unsupported`，不填估算。
- `unbudgeted_metadata_bytes` 非零即表示存在绕行：PQ 码表、原生加载期结构、依赖内部一次性缓冲等未纳入 `metadata` 预算的常驻字节。该值必须写入 `environment.json` 与 `effective-config.json`，并在内存占比结论中单独列出。
- 绕行存在时禁止声称"读路径已完全替换"或"内存占比已按引擎预算验证"；只能表述为"引擎内预算 X 字节，另有 Y 字节依赖分配未计入"。
- 若依赖只支持一次性全批读取，先调整适配设计（拆批、复制到自有对齐缓冲），不能假定已有重叠能力。适配器内复制必须计入 `io_buffer_bytes`。
- 压缩距离只用于候选探索；结果距离一律原向量 float64 重算。依赖无法提供原向量时必须保留原始数据文件或等价存储，不得用压缩距离近似返回。

### 10 动态输入与轨迹

动态运行的输入字段以 [dynamic-run.json](../configs/examples/dynamic-run.json) 为准，轨迹格式由 [trace.jsonl](../evaluation/examples/stage3-b/trace.jsonl) 与 [trace.py](../evaluation/trace.py) 共同定义。

轨迹逐行一个事件，按 `arrival_index` 从 0 稠密递增，`kind` 取 `write` 或 `query`：

| 字段 | 适用 | 约束 |
| --- | --- | --- |
| `operation_id` | 两者 | 本 run 唯一，与 `writes.jsonl` / `queries.jsonl` 按此关联；重试必须换新标识 |
| `arrival_index` | 两者 | 稠密递增，顺序即到达顺序；不表示发布顺序 |
| `kind` | 两者 | `write` / `query`，其他值按 `invalid_argument` |
| `operation` / `id` / `payload_row` | write | 请求类型、目标逻辑 ID 与 updates 文件行号；不预测 WriteReceipt.sequence |
| `query_id` / `query_row` | query | 输入查询 ID 与查询向量行号；query.ids.u64 对应行必须等于 query_id，不预测 snapshot_sequence |

- 轨迹行须带 `schema_version`、`protocol_version`、`purpose`、`run_id`；与运行工件不一致按工件不完整处理，不能靠"大概是同一轮"口头认定。
- operation_id 跨查询、写入及轨迹分别唯一，终结记录必须与轨迹一一对应，不能通过字典覆盖重复键。比对 operation、id、payload_row、query_id 和查询行号映射；重复查询 ID 可用于不同 operation_id。不同到达顺序不限制 worker 的 API 进入与完成顺序。
- 轨迹文件必须位于运行目录内，用相对路径引用，不允许 `..` 或绝对路径；`trace.sha256` 非空时由消费者校验内容。
- `trace.operations` 是**写操作条数**，不含查询；`trace.queries` 是查询请求条数。两者之和等于轨迹行数，终结记录与 pending 按类型共同守恒；dataset.query_count 则是源查询文件的行数，不是请求数。
- 轨迹驱动模式不重新抽样：`workload.query_fraction` / `insert_fraction` / `upsert_fraction` 必须与轨迹实际构成一致（容差 1e-9），冲突时以轨迹为准并拒绝运行，不能悄悄按比例重生成。
- `trace.sha256` 正式运行必填；示例可空但须标 `purpose = contract_example`。`seed` 只用于可复现地生成轨迹，不参与查询语义。
- `evaluation.trace` 的 CLI 和直接函数调用都只创建新目录，不覆盖已有运行；计数须为正整数，K 不超过初始向量数。一个写请求与一个查询也可生成；当写和查询各至少两个时保证至少两个不同快照，默认种子的既有轨迹保持不变。
- `snapshot_policy.mode = committed_prefix`：每个查询在实际进入 API 并捕获 ReadView 时确定已发布前缀。输入到达时不能预知排队和并发发布结果；失败/拒绝查询的快照为 null 并按零分计分。min_distinct_snapshots/max_queries_per_snapshot 是夹具生成端的覆盖目标，不能强制真实引擎命中输入预设快照。
- 答案由独立精确扫描生成（`answers.method = exact_scan_float64`），与引擎输出隔离；答案文件缺失或与查询集不匹配按工件不完整处理，不用近似结果顶替。
- 消费端校验所有输入文件哈希、载荷登记与每条结果的类型；成功邻居数必须等于 min(K,live_count)。measurement_start/end 限定测量期间的成功收据前缀，响应顺序不必按序号排列；窗口完成数与逐行时间重算一致。
- 非零测量起点必须提供 baseline={sequence,versions,sha256}：dataset.vectors/ids 是该起点的完整有效快照，versions 为对应行的 raw uint64 小端版本文件，各版本≤sequence；sequence 等于 measurement_start_sequence。预热写入包含在基线，不能再次混进测量日志；缺少基线不猜测版本。
- 本版没有删除且每条成功写只修改一个 ID，因此 baseline 的非零版本不能重复，最大版本必须等于起点（起点 0 时全为 0）；版本来源的真实性仍依赖受控基线导出与内容哈希。
- 消费端按严格 `completed_ns < api_start_ns` 检查写→写、写→查、查→写、查→查的发布前缀先后关系；重叠调用及时间刻度相等不推断先后。不可确定写之后不能再开始成功写入，已知 attempted_sequence 时更高或相同成功序号也不合法。此检查不代替真实并发压力测试。
- incomplete/requires_review 仍逐项检查邻居的结构、类型、版本≤S、去重与排序；只跳过依赖完整提交记录的状态重建与评分。终结记录不能借用另一请求类型的 operation_id 冒充 pending。独立答案必须关联轨迹中的查询；完整运行恰好覆盖成功查询，失败查询不保留伪快照答案。不完整运行允许缺终结记录的 pending 查询保留答案，但不计分。
- effective-config 中出现 workload/measurement 或 trace.snapshot_policy 时按完整字段校验，不忽略未知字段；比例对照轨迹，配置窗口对照 counters。coverage 目标仍不强制引擎命中预设快照。
- environment.json 与 answers.file 必须存在；measurement 还要求真实后端、输入校验、Job 限额及指标文件、线程与日志设备记录。当前校验不构成正式内存比例或性能验收。
- measurement 的 external_job_metrics 使用仓库 job_runner 原始 JSON 整数格式，核对字段、类型、限额与 environment 一致、非零内核峰值，以及完整轮次的退出码/超时状态。实际 `io_backend` 和布尔 `direct_reads` 必须与 engine 配置一致。samples.jsonl 必须存在并检查运行身份、资源类型、时钟；累计 Job 峰值不得回退（中间不可用采样也不重置已知峰值），且不得超过最终原始峰值。environment/effective-config 都必须披露一致的 unbudgeted_metadata_bytes。
- 内核原始高水位可能在分配被拒后超过 Job 限额，见[Windows 内存计量](architecture.md#3-内存计量)；不得将这种证据判为格式损坏或截断原值。消费端在 evaluation.json 的 `resource_evidence` 保留限额、原始峰值、`kernel_peak_exceeds_limit` 与 `memory_acceptance = not_evaluated`；超过限额时派生 `requires_review = true`，不计分并退出 2，待核查拒绝分配等原因。契约样例的 resource_evidence 为 null。消费端校验的是证据内部一致性，不能凭文件自述证明真实 Engine、设备或代码实际参与了运行，也不据此给出资源合规结论。
- evaluation.check 返回 0 表示工件完整且已计分，1 表示工件无效，2 表示 incomplete/requires_review、尚未计分。后两类不输出成功召回结论；invalid 会替换旧 evaluation.json，避免残留 pass。Recall 是否达标仍单独判断。

### 11 具体交错推演

| 输入与交错 | B 的处理与结果 | A 的处理与资源释放 |
| --- | --- | --- |
| Q1 固定 S=7，随后 id=42 upsert 到序号 8 | 影子表 42→8 被 `> S` 过滤；结果若含 42，版本只允许 ≤7 | 块租约按视图保留，不用可变缓存条目覆盖旧字节 |
| DeltaStore 已发布前缀 1000，Q1 早先捕获 900 | Q1 只读 <900 的槽；901 至 1000 对它不存在 | 前缀内槽不可改写，旧查询不因新发布失效 |
| 合并切点 C=10，Q1 仍固定增量前缀 6 | 发布时把 >10 的尾部拼入新视图，S 不回退；新段 `covered_sequence = 10` | 两代资源都计费，旧段待视图计数归零后才 Retire |
| 构建申请超过 `memory_limit_bytes` | 构建返回 `resource_exhausted`，`published = false`，`CURRENT` 不变 | Job 拒绝分配，staging 残留计磁盘，不删旧文件 |
| 版本目录页被缓存驱逐后 Q2 查同一 ID | `Find` 重新读取；稀疏索引占 metadata，块按 A 分区计费；读取失败使整个查询 `io_error`，不降级为"无此 ID" | 需求读优先于预取，失败扇出给全部等待者 |
| PQ 码表 12 MiB 未纳入预算 | 披露 `unbudgeted_metadata_bytes = 12582912`，内存结论单列，不并入引擎占比 | 该分配不经 BlockReader，按绕行登记，不重复计 cache |
| 本次 Expand admitted 8 个不同键，成功需求获取其中 3 个后结束，另一个查询也消费其中 1 个 | `prefetch_admitted = 8`、`prefetched_keys_used = 3`；不据此推断全局消费为 3 | 无其他交错时全局 submitted=8、consumed=4；已接管 I/O 持有租约至完成，不重复计两查询共享的首次消费 |

以上为设计推演。DeltaStore 并发发布、跨段版本合并、构建失败回滚与目录换页仍须在实现阶段做专项故障测试。

### 12 待验证事项

| 事项 | 状态 | 检查方式 |
| --- | --- | --- |
| 头文件语法与类型约束 | 已通过 | `header-smoke-b.cpp` 在 MSVC `/W4 /WX` 下编译 |
| ScratchPlan 上界是否真能装入 workspace | 未验证 | 大维度与 8 查询并发实测峰值 |
| 稳定槽前缀与视图一致性 | 未验证 | 并发发布 + 长查询压测 |
| 首次构建受限域 | 小夹具已验证，规模化未验 | Job 限额下记录大规模构建峰值提交 |
| 版本目录读取预算 | 未验证 | 驱逐压力下统计 metadata 驻留 |
| PQ/元数据绕行实际字节 | 未验证 | 依赖参数与进程实际分配对照 |

小规模首建和静态图适配不等于动态索引验收；后续依本契约验证增量、快照和跨代次资源。
