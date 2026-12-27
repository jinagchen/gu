# C++ 接口约定

契约版本 API-1.2，日期 2026 年 11 月 11 日，对应 DESIGN-1.1 [总体设计](architecture.md)。1.1 确定 Windows IOCP；1.2 补充第三阶段 A 的 BlockReader、文件回收、预算模式、读取调度、WAL 编码与基准交接。接口是项目内部源代码契约，不承诺跨编译器 ABI 稳定。

`Engine` 支持静态检索、动态写入、检查点及后台整理。`Open` 持有独占 `LOCK`，校验索引并恢复 WAL。已验范围及规模限制见[验收矩阵](acceptance-matrix.md#5-逐项证据索引)。

## 1 类型和返回值

命名空间为 `agent_io`，公开声明见 [engine.hpp](../include/agent_io/engine.hpp)。

`VectorId`、`Sequence`、`Generation` 都是 uint64。JSON 和 JSONL 中这些值统一使用十进制字符串，避免其他语言解析大整数时丢精度；字节数、累计计数、数据条数和时间也采用十进制字符串。有界配置整数（维度、K、并发及队列条数等）使用 JSON 整数，逐字段规则见 [基准输出契约](evaluation-protocol.md#8-c-基准输出字段)。

`Result<T>` 是 `std::variant<T, Error>`，成功持有 T，失败持有 Error。公开 Engine 操作将分配异常转换为 `resource_exhausted`，将其他 C++ 异常转换为 `io_error`，并保留 `std::system_error` 的错误码。异常转换可能只返回错误码和系统错误码，消息可为空。若 WAL 或 `CURRENT` 的状态无法确认，错误码为 `recovery_required`，引擎停止接收写入直至重开恢复。

| 错误码 | 含义与调用方动作 |
| --- | --- |
| invalid_argument | 维度、非有限数、K、预算或参数非法；修正输入 |
| not_found | Get 的逻辑 ID 不存在；Open 的目录或必需文件不存在 |
| already_exists | insert 与现有 ID 冲突；不是 upsert 失败 |
| resource_exhausted | 准入、内存、段数或空间不足；说明是拒绝还是等待后失败 |
| deadline_exceeded | 查询、准入或发布前的维护期限已到。同步 I/O 可能需要先返回 |
| search_incomplete | 候选预算内不足应返回的有效数量；整次查询失败 |
| io_error | 读取、写入或同步错误，附系统错误 |
| corruption | 已存在文件不满足校验或格式一致性；不静默忽略 |
| unsupported | 格式、后端或目标环境不支持；不静默切换读取方式 |
| closed | 排空或关闭后新请求；不接受新任务 |
| recovery_required | 写入路径已进入不可继续状态，须关闭并恢复 |

write_effect 默认 none。只有写入可能进入 WAL 后的不可确定错误设 may_have_applied；此时禁止盲目将重试统计成一个独立成功操作。attempted_sequence 若已分配则返回，但不是成功收据。

## 2 Engine 操作

| 操作 | 输入与输出 | 主要约束 |
| --- | --- | --- |
| Open(directory, options) | Result<unique_ptr<Engine>> | 打开现有索引，读取维度和度量、独占写锁、恢复后才成功；不隐式创建空索引 |
| Search(query, options) | Result<SearchResult> | 同步调用，内部可以异步 I/O；输出 S、视图代次、版本及距离 |
| Get(id) | Result<StoredVector> | 当前快照的最高有效版本，用于精确探针和诊断，不做全量历史版本服务 |
| Insert(id, values, options) | Result<WriteReceipt> | 已存在返回冲突；成功已持久化并发布 |
| Upsert(id, values, options) | Result<WriteReceipt> | 不存在则插入，存在则产生新版本 |
| Checkpoint(timeout) | Result<CheckpointReceipt> | 捕获目标 T，成功表示持久化段覆盖至 T，可报告更高已完成切点 |
| Stats() | Result<EngineStats> | 有界计量快照；多计数非原子一致，不能代替查询视图 |
| QuiesceReads(deadline) | Result<Success> | 等待块读器的调用及挂起读取归零，使用 `steady_clock` 的绝对截止时间 |
| Close() | Result<Success> | 停止接收新请求并排空，重复调用返回同一个关闭结果 |

`Checkpoint(timeout)` 从进入 API 起用 `steady_clock` 计算一个截止时间，覆盖维护锁、视图锁、增量扫描、构段和发布准备。替换 `CURRENT` 前到期返回 `deadline_exceeded`，原视图和可恢复的 WAL 保留，未发布的段按暂存回收策略处理。同步 I/O 只能在返回后检查期限。一旦开始尝试替换 `CURRENT`，引擎继续核实发布结果并接管已发布的视图。如果无法确认活动代次或接管新视图，返回 `recovery_required`。

索引首次创建由 `vector_build` 负责，输入参数和独立 Job 限额见 [build-run.json](../configs/examples/build-run.json)。`Insert` 和 `Upsert` 确认前同步 WAL 并发布，`Checkpoint` 将已确认前缀落段并发布清单。没有删除、事务组和历史 Search API。

Get 返回的 `version` 是该向量最后修改序号，`snapshot_sequence` 是操作读取的整体快照，两者不必相同。Search 的每个版本不得大于 S，且不得存在同一 ID 的更高可见版本。

`QuiesceReads` 仍允许正常请求进入。需要在确定的测量边界排空读取时，调用方先停止派发新请求。截止前未排空时返回 `deadline_exceeded`，引擎已关闭时返回 `closed`。

## 3 参数和预算

MemoryBudget 各分区均以字节指定，总和必须等于 total_bytes。`total_bytes=0` 或缺必需分区不能通过 Open。`cache_bytes` 包含数据块、对齐余量、缓冲和 CLOCK 项的预约。实际数据驻留见 `cache_resident_bytes`。

API-1.2 新增 rebuild_memory（缺省 null）、ResourceLimits、ReadScheduling、WalOptions。查询和重建模式声明相同总限额。`rebuild_memory` 启用后台任务，缺省时仍可手动调用 `Checkpoint`。预算定义见本节及[资源配置示例](../configs/examples/resource-modes.json)。

配置了 `rebuild_memory` 时，手动检查点和自动维护都先切换同一个 governor，再按 rebuild 的 workspace 和 `background_workspace_bytes` 预约构段内存。仍驻留的增量槽、缓存、读租约和查询预约继续计费。资源装不下时返回 `resource_exhausted`，本次不创建暂存段。构段资源释放后尝试切回 query。如果仍有预约阻止恢复，继续按 rebuild 分区计费，并暂停新的维护。后台任务每个维护周期尝试恢复一次。`EngineStats.rebuild_budget_active` 表示当前生效的分区。

`block_bytes=4096` 是配置初值，不是平台对齐保证。direct_reads 在 Windows 映射为 FILE_FLAG_NO_BUFFERING；后端探测逻辑/物理扇区并检查地址、偏移和长度。无法满足时返回 unsupported 或 invalid_argument，调用方显式改配置后才允许 buffered 路线。io_backend 可取 synchronous 或 windows_iocp。

| 参数 | 校验和语义 |
| --- | --- |
| max_queries | >0。Search 与 Get 共用名额，已接管的 I/O 完成后才归还其持有的名额 |
| max_pending_writes | `Open` 要求 >0。限制已准入且尚未完成确认的写请求数 |
| max_inflight_reads | >0；所有优先级总上限 |
| max_prefetch_reads | ≤ 总在途量，必须为需求读和后台推进保留额度；为 0 时关闭推测 |
| max_delta_segments | `Open` 要求 >0。活动磁盘段总数超过此阈值时，自动维护尝试合并。磁盘段资源上限另由 `resources.max_disk_segments` 控制 |
| max_retained_generations | 兼容配置字段；Engine 当前不将其执行为代数硬上限，不能用它替代磁盘段或工作区预算 |
| preserve_base_on_merge | 可选布尔值，默认 `false`，沿用全量合并。设为 `true` 时保留基段，至少两个增量段才可合并，并可缩小相邻增量批次以匹配预算。竞赛运行脚本显式设为 `true`。 |
| checkpoint_trigger_vectors | 自动维护的记录数阈值。正值取配置值与可用槽容量的较小者；Engine 设为 0 时取容量的一半，至少 1 条。评测 JSON 若显式填写则必须为正整数。 |
| maintenance_settle_flush | 默认 `true`，允许写入停顿时提前刷出低于阈值的尾部。HTTP 服务设为 `false`，按固定阈值触发。 |
| group_commit_window | 保留的组提交参数。当前 Engine 逐条追加并同步，配置此字段不会改变确认节奏 |
| k | >0；结果工作区必须能容纳，超配置能力明确报错 |
| candidate_limit | ≥k；跨所有磁盘段的总候选上限，初版增量扫描另计行数和预算 |
| prefetch_blocks | 每查询允许推测的在途块数，不能超过全局或内存上限 |
| timeout | >0；从 Search 进入 API 起算，涵盖准入；不保证超时返回时内核已停止工作 |
| admission_timeout | >0；从写 API 进入起，限制可撤销准入阶段；进入 WAL 后等待实际结果 |

`Search` 按捕获视图的有效增量前缀和磁盘候选上限预约工作区，使用固定容量的数组按最新可见版本去重，再按距离和 ID 排序。`Get` 预约点读所需的解码和结果缓冲。名额或工作区不足时返回 `resource_exhausted`，块读取器按实际持有的租约独立计费。

单个查询和写入的维度、上限和乘法先做溢出检查，再预留资源。调用者需要保持传入的 span 在同步调用期间有效。写入在锁内将值复制进预算内的增量槽。

返回的 vector 由调用方持有。基准程序在同一受限域内，必须流式写结果并限制待写队列，不能在测量中累积全部结果逃出内存核算。查询日志的 I/O 开销需记录并在各组保持一致。

## 4 并发与关闭约定

Ready 状态支持多个线程并发 Search/Get/Insert/Upsert/Stats。Checkpoint 与自动维护共用一个执行名额，排队计入原来的截止时间。

Close 可以与普通调用重叠，关闭过程只执行一次。停止新准入后，尚未尝试替换 `CURRENT` 的维护在安全检查点退出，已经开始替换的维护完成结果核实和必要的接管。Close 等待后台线程、已准入调用和 I/O 结束。析构与任何成员调用不得并发，对象生命周期由调用方负责。

Close 按顺序关闭 WAL、排空读取并释放实例锁，某一步失败后仍尝试完成剩余清理。返回遇到的首个错误并保留错误码、消息和系统错误码。并发调用等待清理完成，之后与重复调用一样取得该次关闭的结果。

查询和写入等待视图锁时使用调用的原始截止时间。独占等待者进入视图锁准入后，后续查询要等该等待者取得锁。写入在此阶段到期返回 `deadline_exceeded`，无已尝试的 WAL 序号。

`Search` 和 `Get` 持共享视图锁完成查询。写入在独占视图锁和 `publication_mutex` 内查找版本、追加和同步 WAL，并发布记录。检查点和合并在两把锁外构段，在两把锁内切换 `CURRENT` 并接管新视图。内部读取完成回调另按下节限制。

## 5 底层读取与日志接口

内部契约声明见 [storage.hpp](../include/agent_io/storage.hpp)，这些接口供 Engine 内部模块使用，不作为上层稳定 API。

BlockKey 使用不复用的 FileId、对齐偏移和长度。FileId 由进程内文件注册表按每次打开递增分配，同一实际文件共享注册项；文件关闭后 ID 不再在本进程复用。跨进程缓存不存在，重启后重新分配即可。这样无需把“图代次”直接当成缓存唯一身份，也不会因 fd 被操作系统复用命中旧块。

ReadRequest 持有 FileLease 和 BufferLease，校验 `block.file_id == file.Id()`，偏移/长度无溢出，缓冲容量与对齐足够，读取范围不越文件。上层在提交后不得读写该缓冲，除非已收到成功完成。

| 操作 | 契约 |
| --- | --- |
| ReadBackend::Submit | 返回成功表示接管请求，完成回调恰好一次；返回错误则不回调、请求未接管 |
| ReadCallback | 可能在 Submit 返回前触发，允许乱序；不持有后端内部锁，必须 noexcept 地处理自己的业务，不递归等待 Drain |
| ReadCompletion | request_id 唯一标识在途请求；成功 bytes_completed 必须等于请求长度 |
| Drain | 调用者先停止新提交；排空已接管请求和全部回调，之后才可销毁后端 |
| WalWriter::Append | 仅写协调器调用；处理短写或报告错误，不等于持久化，不并发交错记录 |
| WalWriter::Sync | 同步所有此前追加的数据并返回状态；组提交由上层控制 |
| WalWriter::Rotate / Close | 组边界同步后轮换、关闭；错误后禁止通过轮换绕过恢复 |

`BlockReader::ReadBatch` 返回按输入排序的只读块租约，`TryPrefetch` 非阻塞准入。文件引用和存储资源由本契约及[公开头文件](../include/agent_io/storage.hpp)定义。真实动态混合基准已覆盖写入发布、快照读取及检查点和合并。查询按捕获时的 `live_count` 确定成功所需条数，候选不足返回 `search_incomplete`。

`EngineStats` 报告后台读提交数及在途峰值、维护失败次数和最近错误、按最小额度跳过合并数、成功预约的维护工作区峰值及待删除段数。工作区峰值按保守估算计入 governor 的 workspace 区，实际进程峰值和代次共存成本另行测量。暂存前还会检查目标卷可用空间和配置的剩余空间下限。

INDEX-B-1.1 的复审补充：ReadView/DeltaPin 为非所有权元数据，读取方法接收 ReadViewLease，由预先准备的生命周期对象固定段、增量和预算；未发布的最后预留槽可在 WAL 追加前 CancelLastSlot。Expand 显式接收 K，Refine 通过 RefinementRequest 接收租约、预算与同一查询期限；工作区包括两份重叠候选数组和导航上界。以上仅为声明，不是生命周期或并发实现验收。

同步后端允许在 Submit 内完成；IOCP 后端为每个请求保留独立 OVERLAPPED，完成线程通过 GetQueuedCompletionStatus 取得结果。ReadFile 返回 ERROR_IO_PENDING 表示已接管；立即成功也须遵守默认 IOCP 完成包规则，不重复通知。初版禁止设置跳过成功完成通知的模式。同步提交失败且未接管时不等待完成包；带非空 OVERLAPPED 的失败完成仍须归还在途资源。短读不能当作完整块，对齐模式下不盲目用未对齐尾缓冲重试。

取消查询仅解除等待者资格，ReadBackend 第一版不承诺内核取消。缓冲和文件在最终完成回调结束前仍被后端固定；共享缓存引用若仍有其他等待者，不能随单个查询超时撤销。

BufferLease 的可写入口只供后端或填充者使用，缓存发布后只读；同一缓冲不允许被多个在途写填充。缓冲池保证地址稳定与明确容量，不能将普通 vector 地址直接假定为无缓冲 I/O 合法地址。

## 6 契约演进

2026 年 11 月 17 日冻结组合：API-1.2 / STORAGE-A-1.1 / INDEX-B-1.2 / FORMAT-1 / EVAL-1.1，对应 DESIGN-1.1。早期契约和交付记录见[开发记录](development-record.md)。本节字段和语义以当前头文件实现为准。

公开类型或语义改变时修改 API 版本并更新头文件、文档、基准与调用示例。单纯新增计数不改变已存在字段含义。阶段二若证实依赖无法走该读接口，先记录决策并修改契约，不在实现中绕过后仍声称符合设计。

Windows 接口语义依据及持久化限制见 [Windows 平台约定](architecture.md#13-windows-平台约定)。平台类型保留在实现中，不将 windows.h 暴露到核心公开头文件；系统错误保存 GetLastError 的相应结果。
