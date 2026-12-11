# proj47-RecallFlow

| 参赛信息 | 内容 |
| --- | --- |
| 高校名称 | 中北大学 |
| 队伍 ID | T2026101109913134 |
| 队伍名 | 页对齐 |
| 赛题编号 | proj47 |
| 赛题名称 | 面向 Agent 记忆的向量检索系统 I/O 优化 |

技术路线为 C++20 核心加 Python 评测，当前平台为原生 Windows x64。Engine 支持静态检索、插入、更新、WAL 恢复、检查点和后台合并。常驻 HTTP 服务让独立客户端和 LangChain 共用一个可写 Engine。比赛驱动在 Windows Job 限额内执行固定轨迹，离线计算精确答案，再以同一限额核对重启后的写入收据。

赛区材料、发布版本核对和已登记的初赛截止时间见[初赛提交指南](docs/submission-guide.md)。

## 许可证

Copyright 2026 proj47-RecallFlow contributors.

除另有标注或属于下述第三方材料外，本项目按内容类型分别授权：

| 内容 | 许可证 | 适用范围 |
| --- | --- | --- |
| 团队自有源代码、脚本及构建和运行配置 | [Apache License 2.0](LICENSE)（Apache-2.0） | `include/`、`src/`、`tests/`、`tools/`、`evaluation/`、`configs/` 中的自有软件内容及 `CMakeLists.txt` |
| 团队原创项目文档 | [知识共享署名-相同方式共享 4.0 国际许可协议](LICENSE-docs)（CC-BY-SA-4.0） | 本 README、`docs/` 中的原创文档及其导出版本 |

文档署名为 proj47-RecallFlow（页对齐团队）及项目贡献者；单独分享或导出文档时，应保留署名、许可声明和许可文本或链接，修改时注明变更。

[赛题任务书](赛题任务书-面向Agent记忆的向量检索系统IO优化.md)为外部原文整理件，其原文不纳入团队原创文档的授权范围。第三方代码、补丁中的上游内容、引用材料和外部数据集保留各自原有权利及许可条件，详见[第三方依赖与许可证记录](docs/third-party.md)。

## 项目状态

- SIFT1M 48、73、97 MiB 各有三轮 30 分钟正式混跑及同限恢复通过，受测版本见报告。73 MiB 历史静态组 Recall@10 为 97.350%。[真实数据验收](docs/real-data-acceptance.md)
- WildChat 4,096 条子集在 48 MiB 诊断档完成四档短测及同限恢复。OASST1 比例档在计时前失败，Agent 比例长测仍待验证。[Agent 数据](docs/real-data-acceptance.md#agent-数据)
- 2026 年 12 月 9 日在本机独立检出复验 `072ca19`。Release 和新目录复建后的 Debug 均通过 22 项 CTest，离线 HTTP/LangChain 演示及 73 MiB 正式混跑与恢复通过。[本机候选复验](docs/submission-guide.md#本机候选复验)

## 总体设计与接口

引擎由 C++20 实现，Python 负责准备数据、运行评测并独立计算召回。公开声明位于 [engine.hpp](include/agent_io/engine.hpp)、[storage.hpp](include/agent_io/storage.hpp) 和 [index.hpp](include/agent_io/index.hpp)。设计、磁盘格式和评测字段从[项目文档](#项目文档)进入。

`vector_bench --target engine` 可测静态查询，也可按固定轨迹运行查询、插入和更新。评测器以写入收据和查询快照重建精确答案。`--target contract-test` 生成合成协议工件，仅用于检查输出。

## 仓库目录

`vector_bench`、`vector_tool` 和 `vector_service` 需要锁定的 Boost 1.78 头文件。全量 SIFT1M 首建使用独立的 DiskANN 0.6.1 构图程序。[第三方依赖](docs/third-party.md)

```text
CMakeLists.txt
include/agent_io/     核心公开接口
src/storage/          同步与 Windows IOCP 读取、块缓存、预取和 WAL
src/index/            清单与版本目录、首建与图适配
src/engine/           查询、动态写入、WAL 恢复与后台维护
src/benchmark/        静态及固定轨迹混合并发基准运行器
tools/                环境探针、基准与首建 CLI、契约自检与基线驱动
tests/                存储、恢复、维护、检索与混合基准回归
evaluation/           Python 数据处理、实验编排和结果分析
configs/              可复现实验配置
docs/                 设计、实验方法和相关工作
```

## 开发环境

在本机原生 Windows 11 x64 上开发、构建、测试和复验。需要 Visual Studio 2022 C++ 工具链、Windows SDK、CMake、Python 3.12 和锁定依赖。平台行为见[Windows 平台约定](docs/architecture.md#13-windows-平台约定)。

### 完整测试的前置条件

- **路径。** 原生 `vector_build` 和 HTTP 服务接受 Windows Unicode 路径。外部 DiskANN 0.6.1 构图程序使用窄字符参数，比赛驱动在运行目录内为它传入相对 ASCII 文件名。单独运行旧探针时建议使用 ASCII 路径。
- **使用 LF 检出。** `.gitattributes` 默认以 LF 检出文本，标记为 `-text` 的历史工件和补丁保留原始字节。已有工作副本可用 `git ls-files --eol -- evaluation/examples/stage3-b/trace.jsonl` 检查是否为 `w/lf`；如果看到 `w/crlf` 或测试报 `Checksum mismatch: trace.jsonl`，请将包含此规则的版本重新检出到新的 ASCII 目录，保留原工作副本中的未提交改动。

在已加载 Visual Studio 工具环境的 PowerShell 中运行：

```powershell
cmake -S . -B build/windows -G "Visual Studio 17 2022" -A x64 `
  '-DAGENT_IO_BOOST_INCLUDE=D:/deps/boost-1.78/include'
cmake --build build/windows --config Release
ctest --test-dir build/windows -C Release -V
```

将 Boost 路径换成实际目录。完整 CTest 需安装 `evaluation/requirements.lock.txt`，并用 `AGENT_IO_TEST_PYTHON` 指定解释器，默认使用仓库 `.venv/Scripts/python.exe`。LangChain 测试还需设置 `AGENT_IO_AGENT_TEST_PYTHON`。普通终端找不到 `cmake` 时，可使用 Visual Studio 自带的 CMake。[本机复现指南](docs/performance-closure-plan.md)

以下命令运行维护回归及混合基准。`benchmark_mixed` 在 Windows Job 下首建小索引并运行固定轨迹，将写入收据、实际查询快照和 Python 独立验算保存到 `build/windows/benchmark-mixed-Release/`。

```powershell
cmake --build build/windows --config Release
ctest --test-dir build/windows -C Release -R '^(maintenance|dynamic_engine|benchmark_mixed)$' -V
```

各阶段的脚本参数和历史结果见[项目文档](#项目文档)。协议示例在 `configs/examples` 和 `evaluation/examples`。单独运行 `evaluation.check` 会重写目标目录的 `evaluation.json`，复查仓库示例前先复制到临时目录。退出 0 表示工件完整并已计分，是否达标请查看 `verdict`。退出 1 表示工件无效，退出 2 表示轮次不完整或需要人工核查。

依赖引导与环境探针入口为 `tools/environment/bootstrap-stage2.ps1`。[环境验证记录](docs/development-record.md)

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

## 项目文档

| 要找什么 | 文档 |
| --- | --- |
| 题目与范围 | [赛题任务书](赛题任务书-面向Agent记忆的向量检索系统IO优化.md) · [需求基线](docs/requirements.md) |
| 设计与使用 | [总体设计](docs/architecture.md) · [C++ 接口](docs/interface-contract.md) · [存储协议](docs/storage-protocol.md) · [HTTP 与 LangChain](docs/http-service.md) · [第三方依赖](docs/third-party.md) |
| 评测与结果 | [本机复现](docs/performance-closure-plan.md) · [评测协议](docs/evaluation-protocol.md) · [真实数据结果](docs/real-data-acceptance.md) · [验收矩阵](docs/acceptance-matrix.md) |
| 开发与提交 | [过程记录](docs/development-record.md) · [初赛提交与候选复验](docs/submission-guide.md) |
