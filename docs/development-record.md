# 开发过程与历史证据

按阶段记录工程取舍、发现的问题及对应工件。当前行为以[总体设计](architecture.md)、[接口](interface-contract.md)和[存储协议](storage-protocol.md)为准。真实数据结论见[验收报告](real-data-acceptance.md)。

| 阶段 | 交付与验证 | 原始工件 |
| --- | --- | --- |
| 1 需求 | 建立 R-001 至 R-022 及对应验收编号。选定 C++20、Python 和本机原生 Windows，区分题面召回要求与团队性能通过线 | [需求](requirements.md) · [验收矩阵](acceptance-matrix.md) |
| 2 环境 | 在 NTFS 上验证同步读、IOCP、对齐和注错。固定 DiskANN 0.6.1 及 Windows 补丁，完成小数据构建与查询、Job 限额与新旧索引共存探针 | [环境证据](evidence/stage2/) · [环境引导脚本](../tools/environment/bootstrap-stage2.ps1) |
| 3 契约 | 2026 年 11 月 17 日冻结 DESIGN-1.1、API-1.2、STORAGE-A-1.1、INDEX-B-1.2、FORMAT-1 和 EVAL-1.1。复核读租约、预算、WAL、版本目录及动态评测交接 | [冻结检查与哈希](evidence/stage3-freeze/summary.json) |
| 4 静态检索 | FORMAT-1 首建、分页版本目录、图检索和独立评分接通。512×16 夹具 Recall@10 为 100%，两轮 25 项状态一致，首建拒绝矩阵 28 例通过。合成协议目标与真实 Engine 目标分别验证 | [同步存储](evidence/stage4-a-storage/) · [并发基准](evidence/stage4-a-benchmark/) · [静态基准入口](../tools/contracts/run-static-baseline.py) |
| 5 读路径 | 接通 CLOCK、在途同块去重、IOCP、有界预取，验证预算、缓冲租约、短读及错误传播 | [交付批次](evidence/stage5-a/) · [规模复核](evidence/stage5-b/) |
| 6 写入与恢复 | 完成 WAL 编解码、同步与轮换，接通 Insert、Upsert 和重放。修复最新 WAL 残尾、空日志接管和文件头发布。16 维小夹具测得单条 WAL 为 136 B | [恢复回归及写入扫档](evidence/stage6-b/) · [恢复测试](../tests/index/dynamic-engine-test.cpp) |
| 7 后台维护 | 恢复与发布路径接通检查点、合并、回收、后台读配额。历史小夹具维护测试 415 条断言通过，后续修复合并调度、关闭竞态、跨段 Get 定位、满段恢复及旧段删除重试 | [维护回归和环境](evidence/stage7-b/) · [维护测试](../tests/index/maintenance-test.cpp) |
| 8 系统实测 | 历史合成矩阵 19 组各三轮，16 组达到召回线，3 组低缓存退化对照低于召回线。发现大幅移动的更新落段后仍可能返回旧版本，修复后补检查点和重开回归。随后完成 SIFT1M 三档正式混跑及同限恢复 | [合成矩阵与重跑方法](stage8-b-completion.md) · [真实数据](real-data-acceptance.md) |
| 9 候选复验 | 2026 年 12 月 9 日在本机新检出重建 `072ca19`，完成双构型回归、离线演示和一轮 73 MiB 正式复验 | [本机候选复验](submission-guide.md#本机候选复验) |
| 12 月 15 日补测 | `2a1be8f` 完成 6 轮容量短测、6 轮预取对照和 1 轮 WildChat 诊断。OASST1 三档未进入计时。随后在 `d36224e` 修复恢复报告写入失败时返回成功的问题 | [补测记录与故障注入](evidence/20261215-supplement/README.md) |

早期记录源自 A/B 分工。当前开发、测试、资料和提交由一人负责，评测与发布复现均在本机执行。需要追溯旧报告全文时，可运行 `git show b5b992a:docs/<原文件名>`。原文件名为 `stage2-completion.md`、`stage3-freeze.md`、`stage4-static.md`、`stage5-read-path.md`、`stage6-write-recovery.md`、`stage7-maintenance.md`、`stages-1-7-issue-register.md` 和 `implementation-plan-2026-11-28.md`。阶段三验证登记中的文件哈希对应冻结快照 `e0d52847254fe249608c694230390f62235af0d5`，可用 `git show e0d5284:docs/stage3-freeze.md` 查看当时正文。

## 读路径对照

历史 8 MiB 缓存档、相同图和查询的读路径对照如下。读取次数为引擎完成计数，P99 单位为 ms。

| 构型 | 完成读取 | 查询 P99 |
| --- | ---: | ---: |
| 同步直读 | 26,310 | 39.166 |
| 同步 + CLOCK | 512 | 17.564 |
| IOCP 直读 | 26,310 | 40.505 |
| IOCP + CLOCK | 512 | 19.270 |
| IOCP + CLOCK + 预取 | 512 | 20.888 |

CLOCK 对照须成对使用相同后端。历史批次的 47 次预取均被消费，其中 7 次在首次需求读取前已就绪。预取未显示稳定的 P99 收益。16 MiB 档数据驻留约为标称缓存预算的 45.07%，预算还计入对齐缓冲、对象和管理结构。全量数据对照见[真实数据结果](real-data-acceptance.md#读路径和过载)。

## 维护与恢复对照

历史小夹具固定 384 条基段、8 轮各 10 条写入和 96 MiB 内存。关闭维护时积压 6,400 B。只刷盘或启用合并都把积压压到 800 B，记录中的最终段目录数分别为 10 和 3，启用合并额外写入 3,548,684 B。把最小合并额度增至 6 MiB 后本轮未合并，段目录终值升至 12。停顿触发可以刷出小于固定触发阈值的尾部。另测每档三秒的定速负载，400 写/秒的试验只完成计划量的约 49%–65%，仅用于定位该夹具下的排队和积压边界。[原始日志](evidence/stage7-b/maintenance-test.log)

在 48、73、97 MiB 限额下复测了 1,024 个 WAL 文件与 8,192 帧，重开及首尾版本核对均通过，重开用时 345.432–392.633 ms。正式三档同限恢复另核对了每轮的 3,597 个最新 ID。[真实数据验收](real-data-acceptance.md)
