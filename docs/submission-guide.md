# 初赛提交与发布核对

当前由一人完成工程、测试、材料与提交。构建、评测和发布复现均在本机 Windows 执行。[候选复验记录](#本机候选复验)

## 赛程与材料

[仓库 README](../README.md#35-12-月-15-日混合读写补测)与 [Word 评审版](../proj47-RecallFlow-README-评审版.docx)的第 3.5 节收录 12 月 15 日补测。核对时区分 `2a1be8f` 的短测、`d36224e` 的恢复报告修复和下文 `072ca19` 的正式复验。[逐轮数据与恢复排查](evidence/20261215-supplement/README.md)

初赛作品提交截至 **2026 年 12 月 15 日 23:59（北京时间）**，依据 2026 年 12 月 12 日核对的[希冀赛题窗口](https://course.educg.net/pages/contest/contest.jsp?contestCID=0&contestID=0lrg4Bx0dd0&doVisit=true&my=false)（所列提交时间 10 月 15 日 09:15 至 12 月 15 日 23:59）。

**12 月 15 日本地复核**：答辩 PPTX 未纳入 Git 跟踪，仓库中未找到作品解说视频。赛事平台最终提交版本及回执尚未核实。[交付核对记录](submission/交付核对-20261214.md)

**12 月 27 日仓库复核**：当前 Git 已跟踪 [34 页答辩稿](submission/proj47-RecallFlow-初赛答辩/proj47-RecallFlow-初赛答辩.pptx)。以下初赛候选结果对应当时版本；后续文档修订和仓库文件状态不能证明赛事平台收到的版本或材料清单。

**计划交付与核对事项**

- 在希冀赛事仓库交付完整工程、构建辅助文件、设计实现文档、过程资料、进展汇报幻灯片和作品解说视频。核对入口、仓库访问权限及上传结果，保留提交记录。[赛区技术方案](https://gitlab.eduxiji.net/csc1/csc-os/os2026-regional/os2026north-china-region/-/blob/main/2026年操作系统设计赛华北区域赛技术方案.pdf)
- 将工程、报告、幻灯片和视频对应到同一提交，保留构建配置、依赖清单及 SHA-256。报告中的历史跑次标注各自的受测版本。[本机候选复验](#本机候选复验) · [正式实验结果](real-data-acceptance.md)
- 按赛区技术方案披露 AI 工具、模型和使用场景，核对相关提交、开发设计文档与答辩材料的记录。[AI 使用披露](ai-disclosure.md) · [依赖与许可证](third-party.md) · [赛区技术方案](https://gitlab.eduxiji.net/csc1/csc-os/os2026-regional/os2026north-china-region/-/blob/main/2026年操作系统设计赛华北区域赛技术方案.pdf)
- 演示同一服务上的查询、插入、更新、重启读回与续写。说明正式实测的 Job 范围、首建限额、受测配置和限制。缓存、I/O 和合并图表各自对应原始工件。[HTTP 与 LangChain](http-service.md) · [实测与限制](real-data-acceptance.md)

候选 `072ca19` 已完成本机复验。发布标签、最终材料包和希冀提交回执需按实际产出登记。

## 本机候选复验

2026 年 12 月 9 日，在本机 Windows 的 `D:/recallflow-rc-20261208/src` 独立检出 `072ca1989aa625b4412bec986c7156883c9589f4`。Git 树为 `cb2f47566df3dd24ff3a84074c59e564d4cc2854`，工作区干净，评测轨迹在索引与工作区中均为 LF。

Release 一次通过 22/22 项 CTest。Debug 首轮通过 20/22，`benchmark_mixed` 和 `maintenance` 失败，同一提交在新目录复建后通过 22/22。离线包从随包源码重建服务，只从随包 wheel 安装 Python 依赖。HTTP 与 LangChain 演示通过，插入并更新后重启读回同一版本，随后续写成功。

候选按原登记配置通过一轮 73 MiB、30 分钟 SIFT1M 混跑。14,400 次查询和 3,600 次写入均成功，独立 Recall@10 为 96.9465%，查询吞吐为 8.000 QPS，读 / 写 P99 为 102.943 / 17.045 ms。完成 32 次合并，零维护失败、零拒绝。同限重启核对 3,597 个最新 ID 并续写至 3601。[正式判定](evidence/release-candidate/20261209/competition.json) · [在线 Job](evidence/release-candidate/20261209/online-job.json) · [恢复 Job](evidence/release-candidate/20261209/recover-job.json) · [恢复日志](evidence/release-candidate/20261209/recover.log)

完整工件在 `D:/recallflow-rc-20261208/reproduction-20261209-145505/`，Debug 复测日志在同级 `debug-retry-155637/`。[本机复测命令](performance-closure-plan.md#5-本机复测命令)

## 评分口径

以下口径来自 2026 年 11 月 29 日的公开材料核对。赛区技术方案核查版本为 `2f848d3`，发布于 2026 年 10 月 10 日。[官方赛题库](https://os.xtnl.org.cn/#/sList?TYPE=26OS_HBF) · [赛区技术方案](https://gitlab.eduxiji.net/csc1/csc-os/os2026-regional/os2026north-china-region/-/blob/main/2026年操作系统设计赛华北区域赛技术方案.pdf)

| 范围 | 公布口径 |
| --- | --- |
| proj47 题面 | 严格受限内存、Recall@10 ≥ 85%、高并发 Top-K、实时插入及更新。10%–20% 为题面举例 |
| proj47 评审 | 混合读写性能、创新性、代码质量和文档完整性各占 25% |
| 华北功能挑战赛道 | 初赛占总成绩 20%，决赛占 80%。初赛执行展示和文档展示各占 50%。决赛代码占 30%、文档占 20%、视频与答辩占 50% |

正式实验的 QPS、P99、逻辑写放大、拒绝和排空门槛由团队在运行前登记。[评测口径](requirements.md#6-评测默认口径) · [主组登记原件](evidence/stage8-formal/sift1m-15-thresholds.json)
