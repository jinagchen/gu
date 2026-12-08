# C++ 基准与 Python 评测协议

[命令与配置](#1-进程和命令边界) | [请求与轨迹](#3-请求和动态轨迹) | [工件与验算](#5-输出目录和证据) | [8 C++ 基准输出字段](#8-c-基准输出字段)

协议版本 EVAL-1.1，日期 2026 年 11 月 11 日。对应 DESIGN-1.1、API-1.2 与 REQ-1.0，当前执行平台为本机 Windows。2026 年 11 月 15 日已实现 A 的静态基准 CLI 和运行器，显式合成目标用于生产端验证，见[交付记录](stage4-static.md#a-侧并发基准)；2026 年 11 月 21 日 B 接通真实 Engine 目标并跑通静态基线闭环，见[第四阶段 B 交付](stage4-static.md#b-侧静态检索与独立评测)。A 生产端的字段、守恒、错误和有界输出约束见 [基准输出字段契约](#8-c-基准输出字段)；2026 年 11 月 16 日 B 补齐构建配置、动态输入轨迹、独立答案与 `evaluation.check`，见 [B 侧契约](stage3-freeze.md#b-侧索引与动态评测契约)。

原协议示例是用于检查字段与逻辑的手工合成数据，不是测得的吞吐、召回或延迟。新增 vector_bench 的 contract-test 会生成实际计时的合成调用记录，仍不作为磁盘检索或正式性能实验。

## 1 进程和命令边界

Python 负责数据、配置、启动和离线分析；C++ 进程负责请求发出、引擎调用、计时与有界日志输出。

```text
vector_build --config <build.json>
vector_bench --config <run.json> --output <new-run-directory>
python -m evaluation.check --run <run-directory>
```

vector_bench 的 `--target engine` 已链接真实引擎并产出 measured 工件；`--target contract-test` 仍保留为生产端自检，且拒绝 measurement。`evaluation.check` 可对运行目录做协议校验并计算召回；`vector_build` 已实现首建与发布，配置不完整退出 2，数据或环境不符退出 4。A 规定的构建受限域、发布与资源交接要求见 [A 侧契约](stage3-freeze.md#a-侧存储与基准契约)。输出目录必须是新目录，已有结果不默认覆盖；被拒绝的运行不留下空目录。

基准程序退出码约定：0 表示请求执行完成并写出完整协议工件，2 为无效配置或目标参数（含静态目标在测量期间改变可见序号或记录写入），3 为合成目标不支持所请求的用法，4 为其他运行错误，5 为工件不完整。退出 0 不代表 Recall 达标，召回与资源验收由 Python 检查给结论；有失败请求时结果必须显式标记。

## 2 配置

[静态配置示例](../configs/examples/static-run.json) 中的 memory 是引擎内部预算。正式内存约束仍须由外部受限域覆盖 C++、后台工作与日志缓冲，并保存计量范围和峰值；该 JSON 不能替代真实限制。

示例使用 10 条二维向量和 256 MiB 内部预算，仅演示字段，不是超内存工作集实验，也不满足任何已测的内存比例结论。可直接运行的静态配置由 `evaluation/static_fixture.py` 按参数生成，不手工维护。

数据采用首版自有 raw-f32le-v1：向量文件为无头行优先 float32 小端，条数和维度显式给出；ID 文件为对应行的 uint64 小端，查询 ID 单独给出。大小必须精确匹配，ID 唯一、数值有限；SIFT 等原格式由 Python 转换并保存原始与转换后校验值。

全局 JSON 规则：

- schema_version 为整数 1，protocol_version 为 EVAL-1.1；ID、序号、代次、字节数、累计计数、数据条数、纳秒和持续毫秒为十进制字符串。
- dimension、block_bytes、k、candidate_limit、prefetch_blocks、并发/队列条数、资源条数和调度次数为有界 JSON 整数，不能使用布尔代替。WalOptions 的 max_frame_bytes 虽在 C++ 为 uint32，JSON 仍按字节字符串编码；完整字段表见 [输出契约](#8-c-基准输出字段)。
- 布尔类型不能以字符串替代；距离为有限 JSON 数值，不允许 NaN 或 Infinity。
- 路径相对配置文件解析并记录最终绝对路径，结果工件之间采用运行目录内相对路径。
- 所有输入文件须有内容校验。示例的 sha256=null 必须配合 purpose=contract_example；正式运行不允许 null，运行前由数据准备填入真实哈希。
- 未知字段报配置错误，不能默默忽略拼写错误。

运行参数分成 engine、search、workload 和 measurement；不得把客户端到达速率、搜索候选预算与内核队列深度混成一个并发参数。

io_backend 当前取 synchronous 或 windows_iocp。Windows 内存约束和观测须记录 Job Object 提交内存限额、峰值提交量、工作集及计量范围；不能将提交限额称为包含系统文件缓存的物理内存限额。详见 [Windows 平台约定](architecture.md#13-windows-平台约定)。

## 3 请求和动态轨迹

负载逻辑区分 query、insert、upsert。查询记录 query_id 和查询文件行号；写入记录 operation_id、逻辑 ID、值文件及行号。固定输入轨迹只决定请求与期望到达顺序，真实发布顺序由 C++ 写协调器记录。

动态基准必须保存：

1. 所有成功写入的操作标识、ID、载荷位置与 WriteReceipt.sequence。
2. may_have_applied 错误的操作与序号，整轮标记需核查，不直接算成完全正确的运行。
3. 每个查询实际捕获的 snapshot_sequence，以及返回 ID、版本和距离。

公开 API 不提供指定历史序号搜索。离线 Python 从初始数据加完整写入日志重建每个被测 S 的状态；相同 S 的精确答案可以复用。离线计算不在引擎测量同时占用同一设备或资源。

有限时长运行还须输出停止后的最终写入清单，确保包含“先发布、查询已经看见、响应稍后到达”的组成员；记录不完整时不能继续计算一个看似精确的动态召回。

2026 年 11 月 17 日修订为 INDEX-B-1.1：输入轨迹只定义请求与到达顺序，不携带预测的 sequence 或 committed_prefix_at_arrival。写入的全局序号来自实际 WriteReceipt，查询快照来自进入 Search 后捕获的 ReadView；它们不能从输入到达数推出。失败/拒绝查询的 null 快照与零分合法，失败/拒绝写入不占用成功收据序号。

`evaluation.check` 核对各工件的运行身份、跨查询和写入的 operation_id 唯一性、轨迹与终结记录一一关联、写入操作/ID/载荷行，以及 query.ids.u64 的 ID/行号映射。trace.operations/queries 是请求数，终结记录加 pending 必须与之守恒；dataset.query_count 是源查询向量和 ID 文件行数，允许不同请求复用同一查询。所有输入文件和轨迹的哈希均校验，路径解析后也须留在运行目录内。旧 INDEX-B-1 输入轨迹须重新生成。

测量成功收据必须覆盖 (measurement_start_sequence, measurement_end_sequence]，按序号重建而不要求响应顺序递增；查询 S 在该区间边界内，并按严格时钟先后验证已确认写可见性。非零起点要求显式 baseline 及逐行版本文件，详见 [B 侧契约](stage3-freeze.md#b-侧索引与动态评测契约)第 10 节。upsert 对新 ID 插入，成功查询必须返回 min(K,live_count) 个邻居。

复审补充：时钟检查覆盖全部成功读写的发布前缀，禁止非重叠写收据倒序、后续查询快照回退或已观察前缀之后发布较低序号；重叠调用与相等刻度允许不同顺序。不完整轮次仍校验邻居类型、范围与排序。无删除模型的基线非零版本唯一、最大版本等于起点；答案不接受轨迹外操作或多余快照。正式测量还逐项检查外部 Job 指标、资源采样和预算外元数据披露的一致性；这些文件校验不能证明自述证据的来源真实性，不代表资源或性能验收。

正式测量的实际 direct_reads 必须为布尔值并与配置一致，资源采样中的累计 Job 峰值不得回退。分配被拒后原始内核高水位可能超过 Job 限额，不能据此抹掉或改写证据；evaluation.json 的 resource_evidence 保留原值，标记 memory_acceptance=not_evaluated，超限时转为 requires_review、不计分并退出 2，待资源核查。该状态也不直接证明成功提交量或物理内存超限，详见[Windows 平台约定](architecture.md#13-windows-平台约定)第 3 节。

答案文件和 environment.json 是必需工件。evaluation.check 的退出码 0 表示完整工件已计分，1 表示工件无效，2 表示 incomplete/requires_review 且不计分；输出保留标志，invalid 会替换旧评估结论。退出 0 和合成 Recall=1.0 均不能单独当作正式召回、内存或性能验收通过。

## 4 到达、计时与结束

使用 C++ steady_clock 单调时钟，三个时间均相对测量起点：

```text
scheduled_ns <= api_start_ns <= completed_ns
end_to_end_ns = completed_ns - scheduled_ns
queue_ns      = api_start_ns - scheduled_ns
service_ns    = completed_ns - api_start_ns
```

开放式固定速率下，调度器产生预定到达时间，有界客户端队列承接；队列满时记录拒绝，不推迟下一个预定时间以隐藏过载。引擎内部准入和背压在 API 调用内，因此 service_ns 包含内部等待。闭环模式可另测，但结果中明确模式，不能与开放式尾延迟直接混合。

预热和测量数据分开。只有预定到达时间位于测量窗口内的请求进入调度。排空截止后停止派发，已派发的调用继续归档其实际返回结果。报告两种速率：

- `window_completed_qps` = `by_type.query.window_succeeded` / 测量窗口秒数。`window_completed` 单独记录窗口内所有终结状态，含失败和拒绝。
- drained_qps：窗口内预定且最终成功的查询数量 / 从窗口起点到清理结束的秒数。

写入速率同理另列；并给出窗口投递数、窗口完成数、排空后成功/失败/拒绝数。尾延迟统计纳入这些测量请求的最终结果，不只看窗口内已经完成者。超时和拒绝单独分布与计数。

排空期限内未完成派发、调用、日志或 I/O 排空的轮次标记 run_incomplete 并返回运行失败，即使清理后已收齐全部结果。Logger 等待已派发调用交回结果并写完队列，运行器随后执行最终 flush 和目标 I/O 排空。

## 5 输出目录和证据

```text
run-<id>/
  effective-config.json
  environment.json
  counters.json
  queries.jsonl
  writes.jsonl
  receipts.jsonl（混合轮次）
  samples.jsonl
  stdout.log
  stderr.log
  evaluation.json
```

environment 保存代码提交、本地修改状态、编译模式与参数、依赖提交、操作系统、CPU/配额、内存、存储/文件系统/虚拟化、I/O 后端和已验证对齐。尚未测得字段用 null 和原因，不能写成已验证。

effective-config 保存解析后的路径、哈希、实际参数与协议版本。示例配置允许空哈希仅用于契约校验，正式运行必须拒绝。

queries/writes 在同一受限域内有界流式输出。基准主计时在查询结果形成时结束，但持久日志线程造成的资源消耗仍存在；各组保持同策略，报告日志字节量和落盘设备，不宣称没有观测开销。

EngineStats 计数是实例累计值，基准从测量起止差值得到窗口统计。在途去重的一个真实读取只记一次后端提交；共享需求次数记在 logical_block_demands。预取被消费按每次预取驻留周期最多一次计，不把多个等待者当成多次预取成功。

引擎写放大分子是 WAL、checkpoint、merge 逻辑写入字节之和，分母是接受的更新载荷字节。恢复或构建若在测量外，单独披露，不冒充设备 NAND 写放大。

## 6 查询与答案工件

[查询示例](../evaluation/examples/queries.jsonl) 与 [精确答案示例](../evaluation/examples/ground-truth.jsonl) 使用同一 `run_id`，按 `(operation_id, query_id, snapshot_sequence)` 连接。这两份静态示例演示行结构。完整校验使用[运行目录夹具](../evaluation/examples/stage3-b)或由生成器创建的运行目录。每条查询保存状态、快照和计时；未进入引擎的拒绝请求使用 snapshot_sequence/view_generation/api_start_ns=null，计失败，不计算伪造答案。已调用 API 但失败时现有 Error 无快照，snapshot_sequence/view_generation 同样为 null，api_start_ns 保留真实值。

本次合成示例使用 S=0、10 条有效数据、K=10，并列规则为距离后 ID。返回 ID 0 至 9，版本全为 0；答案给出同一组 ID，独立计算应得到 Recall@10=1。距离仅用于示例协议检查，不是从真实向量测得。

正式精确答案使用原始向量和完整的测量期成功写入收据重建查询所记录的快照。正式 Recall@10 使用 K=10，每个评测快照至少有 10 条有效向量。单次召回为有效去重 ID 与精确 Top-10 的交集大小除以 10。对完整轮次的约定查询集取 `recall_at_k.mean`，失败（含 `search_incomplete`）和拒绝计零分。`mean_ok_only` 用于诊断。工件无效、不完整或需复核时不计分。完整轮次仍需按 A-002 核查召回门槛。

并列先按距离、再按 ID 统一规则；如果选定近似算法无法稳定处理边界等距集合，必须在正式实验前登记兼容的并列计分办法与原始规则结果，不能事后只选有利答案。

## 7 校验清单

Python 在执行离线召回前检查协议版本、ID/序号类型、配置与哈希、结果唯一性、版本≤快照、时间单调、请求数守恒和写入序号连续性。检查动态最高版本需要真实初始数据和写入日志，本次示例不替代该测试。

比较性能时要求数据哈希、有效内存上限、持久化语义、目标机、运行模式与实测召回可比。结果不同源或字段缺失时拒绝自动生成“提升百分比”。

`vector_bench --target engine` 支持真实静态及固定轨迹混合轮次。静态轮次的 `writes.jsonl` 为空。当前混合生产端从刚构建的第 1 代、序号 0 开始，测量期间由基准独占写入，输出实际终态、查询快照和成功收据。`benchmark_mixed` 测后按收据重建快照真值并运行独立校验。非零起点的生产端和正式规模实验待补。[复测证据](stages-1-7-issue-register.md#本轮修订证据)

## 8 C++ 基准输出字段

日期：2026 年 11 月 11 日，协议 EVAL-1.1，A 生产端交付。schema_version 保持 1，新增 protocol_version="EVAL-1.1" 区分字段修订，旧 EVAL-1 示例一并升级。本文件与 [评测协议](evaluation-protocol.md)、[A 侧契约](stage3-freeze.md#a-侧存储与基准契约)共同使用。

A 侧示例均为 purpose="contract_example" 的手工协议样例，不对应真实向量文件或运行结果。B 已于 2026 年 11 月 16 日交付动态输入轨迹、精确答案生成端和 evaluation.json 消费端（见 [B 侧动态夹具与复核](stage3-freeze.md#62-b-侧动态夹具与复核)），其样例有小型真实输入文件，但结果由精确参考生成，同样标为 contract_example，不构成引擎运行结论。

### 1 类型规则

对象禁止未知字段、重复键、NaN 和 Infinity。必需字段不能省略；允许缺失的数据显式写 null，并满足下表的状态规则。

run_id、operation_id 各最多 128 个 UTF-8 字节，error.message 最多 4096 字节，载荷相对路径最多 1024 字节，必须在生产端截断诊断文字前保留完整错误码。距离序列化需能保留 double 往返精度。运行前按 `16384 + 6×4096 + 128×K` 字节保守检查单条结果上界（包括 JSON 转义和字段开销）；实际记录仍须≤max_record_bytes，不能靠截断邻居列表满足容量。

| 类型 | 字段 |
| --- | --- |
| JSON 整数，0 至 2³²−1，布尔不合法 | schema_version；dimension、block_bytes、k、candidate_limit、prefetch_blocks；max_queries、max_pending_writes、max_inflight_reads、max_prefetch_reads、max_delta_segments；ResourceLimits 的三个 max_* 条数；ReadScheduling 四字段；workers、两种 queue_capacity、max_record_bytes |
| JSON 有限数值 | 距离≥0、target_ops_per_second>0、各 fraction∈[0,1] |
| 无符号 64 位十进制字符串 | ID、序号、代次、输入行号、数据条数、累计计数、所有字节数、纳秒/毫秒、seed |
| JSON 字符串 | run_id、operation_id、枚举、路径、协议版本、错误消息、非空不可用原因 |
| JSON 布尔 | direct_reads、run_incomplete、requires_review |
| JSON 有符号 32 位整数 | error.system_error，与 C++ Error::system_error 一致 |

十进制字符串仅接受 "0" 或不以 0 开头的正数字串，最大 18446744073709551615，禁止负号、空白、指数及小数。正值参数还须>0。计数规则指数据条数/累计结果，不包含上表明确列出的有界配置整数。

MemoryBudget 的六个字段全为字节字符串。rebuild_memory 为同构对象或 null。WalOptions 的 rotation_bytes、max_frame_bytes 在 JSON 中都是字节字符串，后者还必须≤2³²−1。文件 SHA256 为 64 个小写十六进制字符；只有 contract_example 可为 null，measurement 必须真实校验，不能仅检查字符串格式。

### 2 查询与写入的共同字段

queries.jsonl / writes.jsonl 每行都包含：

| 字段 | 约束 |
| --- | --- |
| schema_version / protocol_version / purpose | 1 / EVAL-1.1 / contract_example 或 measurement |
| run_id / operation_id | 非空字符串；operation_id 跨查询和写入唯一 |
| status | ok、error、rejected |
| scheduled_ns | 相对测量起点的预定到达 |
| api_start_ns | 进入 Engine API 的时间，未调用时 null |
| completed_ns | API 返回后结果形成时间；拒绝为拒绝判定时间 |
| error | ok 时 null，其他状态为下述完整对象 |

error 必有 code、message、system_error、write_effect、attempted_sequence。code 与 API-1.2 ErrorCode 同名；write_effect 为 none 或 may_have_applied，attempted_sequence 为十进制字符串或 null。

ok/error 必须 api_start_ns 非 null 且 scheduled≤api_start≤completed。rejected 必须 api_start_ns=null、scheduled≤completed、code=resource_exhausted、write_effect=none、attempted_sequence=null。引擎内部准入失败已经进入 API，应记录 error，不能写成 rejected。

对于 rejected，端到端延迟仍有定义，queue_ns/service_ns 均为 null，不能将它伪造为一次耗时为 0 的 API 调用。到达后排队但尚未进 API 就达到客户端排空截止时保留为 pending，并在不完整轮次中披露缺失记录。

### 3 queries.jsonl

除共同字段外，必需 query_id、snapshot_sequence、view_generation、k、neighbors。

- query_id 为输入查询 ID 的十进制字符串；同一 query_id 可用于多个 operation_id。
- ok 时 snapshot_sequence 非 null，view_generation>0，neighbors 含≤k 个完整结果；实际数量是否等于 min(k,live_count) 由 B 根据相应快照独立核对。
- neighbor 恰有 id、version、squared_distance，ID 去重、version≤snapshot_sequence，按距离及数值 ID 升序。
- error/rejected 时 neighbors=[]、snapshot_sequence/view_generation=null。现有 Search 的 Error 不携带快照，A 不编造失败时的 S；失败仍计召回零分。未来增加失败诊断快照必须修订 API 和协议。
- 查询错误的 write_effect 只能为 none，attempted_sequence 必须为 null。

### 4 writes.jsonl

除共同字段外，必需 operation、id、payload、sequence。

operation 为 insert 或 upsert。payload 恰有 file、row、dimension、sha256；file 为运行目录内相对路径，正式运行通过 effective-config 登记源文件及哈希，row 为输入载荷行号。示例不要求实体文件存在；正式运行必须核对文件大小、行号和内容哈希。拒绝与失败也保留原始载荷定位。

| 状态 | sequence | error.write_effect / attempted_sequence |
| --- | --- | --- |
| ok | >0，成功 WriteReceipt 的序号 | error=null |
| error，明确未生效 | null | none；若只分配未追加，可保留候选序号>0，但不是成功收据 |
| error，可能已生效 | null | may_have_applied，已知时保留>0 的尝试序号；整轮 requires_review=true |
| rejected | null | none / null |

writes.jsonl 按 Logger 接收顺序流式输出。混合轮次的 receipts.jsonl 包含同一份成功行，每个 operation_id 和 sequence 各出现一次。已确认响应即使在排空截止之后返回，也保留实际 completed_ns 并写入两个文件。未响应和不可确定的写入按其实际状态披露。B 遇到 requires_review 必须先恢复核查再评价动态结果。

### 5 counters.json

必需字段：

| 字段 | 类型与含义 |
| --- | --- |
| schema_version / protocol_version / purpose / run_id | 同上 |
| duration_ns / drain_ns | 配置窗口及窗口结束后的排空耗时，drain_ns 至多为配置的排空期限 |
| cleanup_ns | 超出排空期限后到归档、flush 和目标 I/O 排空调用返回的时间，非零时 run_incomplete=true |
| pending_at_cutoff | 按 query、insert、upsert 列出排空截止时尚无终态的数量，按最终归档记录的完成时间还原 |
| run_incomplete / requires_review | 未完全排空或工件不完整 / 存在不可确定写入 |
| measurement_start_sequence / measurement_end_sequence | 预热排空后的基线 / 测量排空后的发布序号；不能将预热成功写入算进本轮 |
| by_type | 恰有 query、insert、upsert，各为 RequestCounts |
| engine_counters | 下述八个累计计数的起止差值 |

RequestCounts 恰含 scheduled、succeeded、failed、rejected、pending、window_completed、window_succeeded，全部十进制字符串：

```text
scheduled = succeeded + failed + rejected + pending
window_succeeded <= window_completed <= succeeded + failed + rejected
window_succeeded <= succeeded
```

window_completed 统计窗口内终结的所有状态，window_succeeded 只统计窗口内成功响应。边界使用 scheduled<duration，completed<duration；completed==duration 归入排空阶段。

by_type 使用最终归档时的计数，pending 是最终缺少终态记录的请求数。每类 pending_at_cutoff 等于最终 pending 加上 completed_ns 晚于 duration_ns+drain_ns 的记录数。最终记录不得晚于 duration_ns+drain_ns+cleanup_ns。完整轮次两种 pending 均为 0。历史 EVAL-1.1 工件允许同时省略 cleanup_ns 和 pending_at_cutoff，此时终态必须在 drain_ns 所界定的时间内。工件写出失败仍退出 5。

engine_counters 恰有 io_reads_submitted、io_read_bytes_completed、io_read_errors、prefetch_submitted、prefetch_consumed、wal_bytes_written、checkpoint_bytes_written、merge_bytes_written，均为十进制字符串。采用测量开始至排空完成的累计差值，测量外首次构建单独披露。Stats 的瞬时量如驻留字节和 backlog 不能作差当吞吐，记录在资源采样/环境工件中。

计量规则：

- cache_hits/cache_misses：每个需求块查找记一次；miss 后加入共享在途仍为 miss；预取不增加需求命中数。
- logical_block_demands：每个需求块一次，同块多等待者各自计数；实际 reads_submitted 按后端接管次数计，失败的未接管 Submit 不计接管，另记错误。
- prefetch_submitted：实际由推测新建的后端接管次数；prefetch_consumed 每次预取驻留周期最多计一次，需求合入在途时即算消费。
- io_read_errors：后端提交失败或完成失败各请求至多一次，短读计错误；错误读取的实际完成字节仍可加入 io_read_bytes_completed，但数据不发布。
- WAL/checkpoint/merge：各自实际完成的逻辑文件写字节，包含头和填充，重试造成的实际重复写也计；不包含设备 NAND 的内部写。

2026 年 11 月 17 日冻结对齐：INDEX-B-1.2 的 logical_blocks_read/logical_bytes_read、prefetch_admitted/prefetched_keys_used 是单次 Expand 逻辑诊断，包含命中与共享读取的行为，不能当作上述 engine_counters 或用查询之和替代全局消费。预取首次被需求合入后即使随后读取失败也不撤销 consumed；同键被淘汰后再新建预取才开始下一驻留周期。生产端字段保持 EVAL-1.1 不变。

查询 window_completed_qps 使用 by_type.query.window_succeeded / 窗口秒数。drained_qps 使用最终 succeeded / ((duration_ns+drain_ns+cleanup_ns)/10⁹)。写入分别对 insert/upsert 报同样口径。失败和拒绝单列。

完整且无不可确定写入时，成功写入序号集合必须恰覆盖 (measurement_start_sequence, measurement_end_sequence]，检查按序号排序后的集合，不能要求日志响应顺序递增。查询 S 必须在这两个序号之间。出现不可确定写入、并行外部写入或写入记录缺失时禁止给出动态正确性通过；本协议只允许基准进程控制全部写调用。

用计时交叉检查可见性时，仅对 write.completed_ns<query.api_start_ns 强制该写入序号≤S；write.api_start_ns>query.completed_ns 则其序号必须>S。时钟刻度相等不能证明跨线程先后，不额外推断；版本最高性仍由 B 根据初始数据和写入记录独立验证。

### 6 samples.jsonl 与受限域

资源采样行必需共同版本字段、run_id、sampled_ns、private_bytes、working_set_bytes、kernel_peak_job_commit_bytes、unavailable_reason。前三个资源字节数为十进制字符串或 null；有任一 null 必须提供非空 unavailable_reason，全部可用时该字段必须 null。采样时间单调，采样值是观测，不作为分配器准入凭据。

真实引擎测量可附带 `engine` 对象。对象中的指标用无符号十进制字符串表示，包括检查点和合并进度、已知图文件字节数、缓存和预取计数。采样时间与请求记录共用测量时钟，`stats_collection_ns` 记录读取引擎统计的耗时。这些附加指标用于诊断，独立计分和原有通过线沿用原口径。

`engine.last_maintenance_system_error` 是采样时最近一次维护失败的原始系统错误码，`"0"` 表示没有可用的系统错误码。`summary.json` 的 `maintenance` 对象同时给出最近一次失败的 `last_error` 消息和 `last_system_error` 整数，后者缺失时为 `null`。

environment.json 须记录 job_limit_commit_bytes、sample_interval_ms、测量域、参与进程、线程/依赖配置及日志设备；无法观测的系统缓存不得填 0。外部 Job 启动器的最终 JSON 原样保留并在环境中引用，不能把进程采样峰值改名为整个 Job 的内核峰值。多进程采样由启动器求和，不能只记录主进程以漏掉重建子进程。

### 7 可执行自检与 B 的后续工作

2026 年 11 月 15 日已新增静态 C++ 生产端和实际输出检查，见[基准交付记录](stage4-static.md#a-侧并发基准)。运行 `tools/benchmark/check-benchmark.py --output <new-directory>` 会调用 C++ CLI 并验证生成工件；合成目标不代表真实 Engine 或召回验收。下面两条命令继续检查原始协议样例。

从仓库根目录执行：

```powershell
.\.venv\Scripts\python.exe tools/contracts/check-stage3-a.py
.\.venv\Scripts\python.exe tools/contracts/test-stage3-a.py
```

校验器检查固定配置及示例的类型、字段、顺序、守恒、序号关联和模式预算。`vector_bench --target engine` 支持静态和固定轨迹混合测量，独立验证使用 `evaluation.check`。混合轮次另输出 `receipts.jsonl`，与 `writes.jsonl` 中状态为 `ok` 的写入按操作 ID 和确认序号对应。读优化的附加诊断进入 `summary.json`。[评测协议](evaluation-protocol.md)
