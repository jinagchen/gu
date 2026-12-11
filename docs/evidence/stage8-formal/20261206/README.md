# SIFT1M 73 MiB 正式主组证据（2026-12-06）

- 实测源码为 `190615aed9b1ff00e09d341f6aa076a03b848911` 加维护补丁，修复提交 `1203f21eeb94f73c944bca4d4a8867d346db8e93` 与实测修改的 Git blob 一致。测试时 HEAD、未提交文件、命令、数据和二进制哈希保留在 [batch.json](batch.json)。
- 回归通过记录：[Debug](ctest-Debug.log)、[Release](ctest-Release.log)，各 22/22。构建日志和 [hardware.log](hardware.log) 同目录。
- 240 秒试跑与三轮 30 分钟实测判定：[pilot-001](pilot-001/competition.json)、[formal-001](formal-001/competition.json)、[formal-002](formal-002/competition.json)、[formal-003](formal-003/competition.json)。
- 每个跑次保留配置、预登记、环境、计数、延迟分布、独立判定、诊断报告、首建及在线与恢复的 Job 和磁盘量级采样、恢复日志。输入数据的来源与哈希见 [dataset.json](dataset.json)。
- 修复前对照使用 `190615a` 加编译回归的测试修改，Engine 未修复，原判定通过，但后台维护失败 8,762 次。保留[对照配置与命令](baseline-190615a/formal-metadata.json)、[判定](baseline-190615a/competition.json)、[Release 回归失败日志](baseline-190615a/ctest-Release.log)和诊断、计数及 Job 报告。

完整原始工件在本机 `D:/recallflow-maintenance-20261206/main-batch/`（修复后）和 `D:/recallflow-local-20261206-190615a/formal-001/`（修复前）。原补丁位于 `D:/recallflow-maintenance-20261206/candidate.patch`。为了控制仓库体积，本目录提供结果与可审查的元数据，索引、输入向量、轨迹、逐条查询、写入、收据、资源采样、独立真值和完整 `evaluation.json` 留在原始工件目录。

修复后各跑次的原文件大小和 SHA-256 记录在 `batch.json` 的 `runs[].evidence`。对于已归档的文件，复制时已逐一核对清单中的大小和 SHA-256，保留原始字节。需要独立重算时，将原始跑次目录复制到独立工作目录，按照[真实数据验收](../../../real-data-acceptance.md#12-月-6-日正式动态主组)及[本机复现指南](../../../performance-closure-plan.md#5-本机复测命令)核验或从修复提交重新运行。

批次清单及修复前对照的命令、二进制位置中，Windows 用户名以 `<USER>` 表示；跑次证据与哈希保持原始字节。
