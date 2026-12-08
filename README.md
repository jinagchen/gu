# proj47-RecallFlow

| 参赛信息 | 内容 |
| --- | --- |
| 高校名称 | 中北大学 |
| 队伍 ID | T2026101109913134 |
| 队伍名 | 页对齐 |
| 赛题编号 | proj47 |
| 赛题名称 | 面向 Agent 记忆的向量检索系统 I/O 优化 |

技术路线为 C++20 核心加 Python 评测，当前平台为原生 Windows x64。Engine 支持静态检索、插入、更新、WAL 恢复、检查点和后台合并。常驻 HTTP 服务让独立客户端和 LangChain 共用一个可写 Engine。比赛驱动在 Windows Job 限额内执行固定轨迹，离线计算精确答案，再以同一限额核对重启后的写入收据。

**初赛作品提交截止：2026 年 12 月 11 日 23:59**（希冀赛题窗口）。准备完整工程、设计实现文档、过程资料、进展汇报幻灯片和仓库内解说视频。[赛程与提交清单](docs/implementation-plan-2026-11-28.md#已核实的赛程与提交信息)

## 许可证

Copyright 2026 proj47-RecallFlow contributors.

除另有标注或属于下述第三方材料外，本项目按内容类型分别授权：

| 内容 | 许可证 | 适用范围 |
| --- | --- | --- |
| 团队自有源代码、脚本及构建和运行配置 | [Apache License 2.0](LICENSE)（Apache-2.0） | `include/`、`src/`、`tests/`、`tools/`、`evaluation/`、`configs/` 中的自有软件内容及 `CMakeLists.txt` |
| 团队原创项目文档 | [知识共享署名-相同方式共享 4.0 国际许可协议](LICENSE-docs)（CC-BY-SA-4.0） | 本 README、`docs/` 中的原创文档、[参赛技术方案](参赛技术方案.md)及其导出版本 |

文档署名为 proj47-RecallFlow（页对齐团队）及项目贡献者；单独分享或导出文档时，应保留署名、许可声明和许可文本或链接，修改时注明变更。

[赛题任务书](赛题任务书-面向Agent记忆的向量检索系统IO优化.md)为外部原文整理件，其原文不纳入团队原创文档的授权范围。第三方代码、补丁中的上游内容、引用材料和外部数据集保留各自原有权利及许可条件，详见[第三方依赖与许可证记录](docs/third-party.md)。

## 项目状态

- 已跑通小数据精确首建和 DiskANN 0.6.1 图导入。全量 SIFT1M 已完成三档短时混合校准和同限重启核对。73 MiB 静态组的 Recall@10 为 0.97350。[真实数据补验](docs/real-data-acceptance.md#11-月-29-日真实数据补验)
- 动态写入支持确认后可见、WAL 重放、检查点、后台合并和旧段回收。读路径支持 CLOCK、同块在途去重、IOCP 和有界预取。HTTP、LangChain、本机离线重建和演示已验证。[验收矩阵](docs/acceptance-matrix.md#5-逐项证据索引)
- SIFT1M 73 MiB 动态主组三轮 30 分钟正式测试及同限恢复均通过，Recall@10 为 96.855%–97.003%，各轮零拒绝、零维护失败。48、97 MiB 两档的结果按候选版本分别归档。[真实数据验收](docs/real-data-acceptance.md)
- 所有测试、基准、正式验收和发布复现均在本机 Windows 上执行。发布复现使用本机的干净检出和新依赖环境。[本机复测命令](docs/performance-closure-plan.md#5-本机复测命令) · [发布与答辩清单](docs/implementation-plan-2026-11-28.md#7-发布与答辩清单)

## 总体设计与接口

引擎由 C++20 实现，Python 负责准备数据、运行评测并独立计算召回。公开声明位于 [engine.hpp](include/agent_io/engine.hpp)、[storage.hpp](include/agent_io/storage.hpp) 和 [index.hpp](include/agent_io/index.hpp)。设计、磁盘格式和评测字段从[项目文档](#项目文档)进入。

`vector_bench --target engine` 可测静态查询，也可按固定轨迹运行查询、插入和更新。评测器以写入收据和查询快照重建精确答案。`--target contract-test` 生成合成协议工件，仅用于检查输出。

## 两人分工

- A 主抓 C++ 存储、缓存、异步 I/O、WAL 底层与基准计时。
- B 主抓 C++ 动态索引与合并，以及 Python 正确性和性能评测。
- 两人共同完成协议设计、故障验证、文档、集成和答辩。高级联合控制等增强项在基础范围稳定后推进。

任务归属、交付物、交接和复核已定稿，见[分工与交接](docs/implementation-plan-2026-11-28.md#分工与交接)。成员姓名及每周工时不作为阶段一完成条件。

## 仓库目录

下列目录均已存在。`vector_bench` 需要锁定的 Boost 1.78 头文件；核心库、`vector_build` 与 WAL 测试不依赖 DiskANN 二进制。

```text
CMakeLists.txt
include/agent_io/     核心公开接口
src/storage/          同步与 Windows IOCP 读取、块缓存、预取和 WAL
src/index/            清单与版本目录、首建与图适配
src/engine/           查询、动态写入、WAL 恢复与后台维护
src/benchmark/        静态及固定轨迹混合并发基准运行器
tools/                环境探针、基准与首建 CLI、契约自检与基线驱动
tests/                静态检索、并发读和 WAL 底层故障测试
evaluation/           Python 数据处理、实验编排和结果分析
configs/              可复现实验配置
docs/                 设计、实验方法和相关工作
```

## 开发环境

用户已确定使用当前本机 Windows 11，服务器不承担当前开发及实验任务；已有租用实例保留为历史资源记录。无需 WSL 或 Linux。官方评测平台仍待主办方材料确认，本机选择不代表官方环境已经确认。

核心采用 MSVC、CMake、Windows SDK、同步 ReadFile 和 Overlapped I/O + IOCP。无缓冲读取使用 FILE_FLAG_NO_BUFFERING，WAL 刷盘使用 FlushFileBuffers。详细设计见 [Windows 平台约定](docs/architecture.md#13-windows-平台约定)，本机配置与实测范围见[阶段二环境与验收](docs/stage2-completion.md)。

### 完整测试的前置条件

- **路径。** 原生 `vector_build` 和 HTTP 服务接受 Windows Unicode 路径。外部 DiskANN 0.6.1 构图程序使用窄字符参数，比赛驱动在运行目录内为它传入相对 ASCII 文件名。单独运行旧探针时建议使用 ASCII 路径。
- **使用 LF 检出。** `.gitattributes` 默认以 LF 检出文本，标记为 `-text` 的历史工件和补丁保留原始字节。已有工作副本可用 `git ls-files --eol -- evaluation/examples/stage3-b/trace.jsonl` 检查是否为 `w/lf`；如果看到 `w/crlf` 或测试报 `Checksum mismatch: trace.jsonl`，请将包含此规则的版本重新检出到新的 ASCII 目录，保留原工作副本中的未提交改动。

在已加载 Visual Studio 工具环境的 PowerShell 中运行：

```powershell
cmake -S . -B build/windows -G "Visual Studio 17 2022" -A x64
cmake --build build/windows --config Release
ctest --test-dir build/windows -C Release -V
```

如 `vector_bench` 未生成，配置时设置 `AGENT_IO_BOOST_INCLUDE` 指向固定 Boost 的 `include` 目录。完整 CTest 还需要 `AGENT_IO_TEST_PYTHON` 指向已安装锁定依赖的解释器；默认是仓库 `.venv/Scripts/python.exe`。普通终端找不到 `cmake` 时，使用[随附工具路径](docs/stage2-completion.md#61-独立环境探针)。

以下命令运行维护回归及混合基准。`benchmark_mixed` 在 Windows Job 下首建小索引并运行固定轨迹，将写入收据、实际查询快照和 Python 独立验算保存到 `build/windows/benchmark-mixed-Release/`。

```powershell
cmake --build build/windows --config Release
ctest --test-dir build/windows -C Release -R '^(maintenance|dynamic_engine|benchmark_mixed)$' -V
```

各阶段的脚本参数和历史结果见[项目文档](#项目文档)。协议示例在 `configs/examples` 和 `evaluation/examples`。单独运行 `evaluation.check` 会重写目标目录的 `evaluation.json`，复查仓库示例前先复制到临时目录。退出 0 表示工件完整并已计分，是否达标请查看 `verdict`。退出 1 表示工件无效，退出 2 表示轮次不完整或需要人工核查。

完整阶段二验证使用 `.\tools\environment\bootstrap-stage2.ps1`，包括固定依赖、Release/Debug 检查、Python 隔离依赖、小数据查询、故障注入及新旧索引共存资源演练。默认数据目录为 `D:\agent-io-stage2\20261110`。依赖与许可证见[第三方记录](docs/third-party.md)，结果、容量估算和限制见[阶段二验收](docs/stage2-completion.md)。

### 常驻服务与 LangChain

`vector_service` 在 Windows 本机回环地址持有一个可写 Engine。独立客户端与 LangChain `StructuredTool` 共享同一服务地址。下面的检查自建小索引，演示两个客户端交叠读写、确认后读回、重复插入、过载、退出和重启。[HTTP 接口](docs/http-service.md)

```powershell
.\.venv\Scripts\python.exe -m venv build/agent-demo-venv
$agentPython = 'build/agent-demo-venv/Scripts/python.exe'
& $agentPython -m pip install -r tools/agent/requirements.txt
cmake --build build/windows --config Release --target vector_service vector_build
& $agentPython tools/agent/check-http.py --binary build/windows/Release/vector_service.exe `
  --build build/windows/Release/vector_build.exe --output-parent runs/http-demo --langchain
```

启动已有索引时运行 `vector_service.exe <索引目录> 0`，并使用标准输出的地址。独立客户端运行 `python tools/agent/http_client.py <地址> ready`。LangChain 应用调用 `create_http_tools(address)`。既有 `vector_tool` 和 `create_tools(binary, index)` 继续提供每次调用打开索引的 CLI 适配。设置 `AGENT_IO_AGENT_TEST_PYTHON` 为示例虚拟环境解释器的绝对路径可注册两种 LangChain CTest。

比赛数据与负载、内存计量、离线交付和验收条件见[初赛实施与验收方案](docs/implementation-plan-2026-11-28.md)。

完整架构、内存预算、实验矩阵和排期见同目录参赛技术方案。

## 项目文档

| 要找什么 | 文档 |
| --- | --- |
| 题目和团队范围 | [赛题任务书](赛题任务书-面向Agent记忆的向量检索系统IO优化.md) · [需求基线](docs/requirements.md) · [参赛技术方案](参赛技术方案.md) |
| 赛程、分工与发布 | [初赛实施与验收方案](docs/implementation-plan-2026-11-28.md) |
| 设计、接口与依赖 | [总体设计及 Windows 约定](docs/architecture.md) · [C++ 接口](docs/interface-contract.md) · [存储协议](docs/storage-protocol.md) · [HTTP 接口](docs/http-service.md) · [第三方依赖](docs/third-party.md) |
| 环境与设计冻结 | [阶段二环境与验收](docs/stage2-completion.md) · [阶段三设计冻结与 A/B 契约](docs/stage3-freeze.md) |
| 阶段交付与复现 | [静态检索](docs/stage4-static.md) · [读路径优化](docs/stage5-read-path.md) · [动态写入与恢复](docs/stage6-write-recovery.md) · [后台维护](docs/stage7-maintenance.md) |
| 评测和验收证据 | [评测协议与输出字段](docs/evaluation-protocol.md) · [验收矩阵](docs/acceptance-matrix.md) · [问题清单](docs/stages-1-7-issue-register.md) · [合成负载](docs/stage8-b-completion.md) · [真实数据](docs/real-data-acceptance.md) · [性能闭环与本机跑批](docs/performance-closure-plan.md) |
