# proj47 RecallFlow

面向 Agent 记忆的向量检索系统 I/O 优化项目。系统使用 C++20 实现核心 Engine，使用 Python 负责数据准备、评测编排和独立结果核验，目标平台为 Windows x64。

| 项目 | 内容 |
| --- | --- |
| 赛题编号 | proj47 |
| 赛题名称 | 面向 Agent 记忆的向量检索系统 I/O 优化 |
| 高校 | 中北大学 |
| 队伍 ID | T2026101109913134 |
| 队伍名 | 页对齐 |
| 主要语言 | C++20、Python |
| 目标平台 | Windows 11 x64 |

## 项目概述

RecallFlow 面向受限内存下的 Agent 记忆检索场景，提供静态向量搜索和在线动态写入。Engine 支持插入、更新、WAL 恢复、检查点、版本发布、后台合并和旧版本回收。查询路径支持同步读取与 Windows IOCP，内部使用块缓存、CLOCK 缓存策略和可选预取。

项目同时提供固定轨迹评测器和独立真值计算器。评测器记录查询快照、写入收据、版本信息、资源数据和恢复结果，用于核对召回率、吞吐、尾延迟、写放大、拒绝、排空和重启后的写入可见性。

常驻 HTTP 服务持有一个可写 Engine。独立客户端和 LangChain `StructuredTool` 可以通过同一服务执行查询、插入、更新、停止和重启读回。

## 项目状态

SIFT1M 三档正式动态实验均已达到各自登记的验收线。48 MiB 档使用 `704ce65` 完成三轮复测，73 MiB 档使用 `190615a` 加维护修复完成三轮，97 MiB 档使用 `1203f21` 完成三轮。97 MiB 第三轮是 12 月 8 日补测；前一批次的第三轮按要求中止，不能计作通过。各轮证据和限制见[真实数据验收](docs/real-data-acceptance.md)。

WildChat 固定子集的 48 MiB 诊断演练完成首建、独立评分、混合读写和同限恢复。不同投递速率各进行了一次 16 秒短测；Agent 比例档及持续负载仍待验收。[Agent 数据与速率对照](docs/real-data-acceptance.md#agent-数据)

发布候选 `072ca19` 的本机复验记录于 2026 年 12 月 9 日完成，结果对应该历史候选，不代表当前提交已重新构建或测试。[候选复验记录](docs/submission-guide.md#本机候选复验)

## 主要能力

- 静态 Top-K 向量检索
- 插入和更新写入
- WAL 持久化与进程重启恢复
- 检查点、增量段、后台合并和代次回收
- 同步 I/O 与 Windows IOCP 读取路径
- 块缓存、CLOCK 替换策略和预取
- Windows Job 内存限制下的运行与资源记录
- 固定轨迹混合读写评测
- 独立精确真值计算和结果判定
- HTTP/JSON 常驻服务
- LangChain 工具适配

## 架构概览

```text
vector_bench / vector_tool / HTTP 客户端 / LangChain
                         |
                         v
                       Engine
          查询、写入、快照、WAL、恢复、发布
                         |
        +----------------+----------------+
        |                                 |
        v                                 v
  Storage 与读取调度                 Index 与版本目录
  IOCP、缓存、预取、WAL              DiskANN 图、增量段、CURRENT
                         |
                         v
                Python 评测与独立验算
```

## 仓库结构

```text
include/agent_io/       C++ 公开接口
src/storage/            存储、WAL、缓存、读取调度
src/index/              索引、磁盘段和版本目录
src/engine/             查询、动态写入、恢复和后台维护
src/benchmark/          混合基准运行器
tools/build/             离线索引构建入口
tools/agent/             HTTP 服务、客户端和 LangChain 检查
tools/benchmark/         基准、竞赛驱动和性能闭环脚本
tools/contracts/         接口和工件契约检查
evaluation/              Python 评测、真值计算和结果检查
tests/                   存储、恢复、索引、维护和基准回归
configs/examples/        构建、静态和动态评测配置示例
docs/                    设计、接口、协议、实验和提交资料
```

## 开发环境

完整构建和评测在 Windows x64 上执行，需要以下环境：

- Visual Studio 2022 C++ 工具链
- Windows SDK
- CMake
- Python 3.12
- Boost 1.78 头文件
- DiskANN 0.6.1 及其构图工具，用于完整 SIFT1M 实验

项目使用的 Python 依赖分为两组。基础评测依赖位于 `evaluation/requirements.lock.txt`，HTTP 和 LangChain 检查依赖位于 `tools/agent/requirements.txt`。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r evaluation/requirements.lock.txt
```

若运行 HTTP 和 LangChain 检查，另外创建演示环境：

```powershell
python -m venv build/agent-demo-venv
$agentPython = 'build/agent-demo-venv/Scripts/python.exe'
& $agentPython -m pip install -r tools/agent/requirements.txt
```

如果工作目录含有非 ASCII 字符，外部 DiskANN 构图工具可能无法处理窄字符路径。完整数据准备和构图建议使用新的 ASCII 路径，并保持文本输入为 LF。项目中的原生 Engine 和 HTTP 服务支持 Windows Unicode 路径，外部构图工具的路径限制仍然适用。

## 配置与构建

先准备 Boost 1.78 头文件目录。下面的路径需要替换为本机实际路径。

```powershell
cmake -S . -B build/windows -G "Visual Studio 17 2022" -A x64 `
  '-DAGENT_IO_BOOST_INCLUDE=D:/deps/boost-1.78/include'
cmake --build build/windows --config Release
```

设置 `AGENT_IO_BOOST_INCLUDE` 后，CMake 会构建完整工具，包括：

- `vector_build`，离线索引构建
- `vector_bench`，静态和动态评测
- `vector_tool`，单次命令行 Engine 检查
- `vector_service`，常驻 HTTP 服务

`vector_build` 不依赖 Boost。未设置 Boost 路径时，`vector_bench`、`vector_tool` 和 `vector_service` 不会生成；设置 Boost 路径后，CMake 才会加入这些依赖 Boost.JSON 的工具。

查看工具参数：

```powershell
.\build\windows\Release\vector_build.exe --help
.\build\windows\Release\vector_bench.exe --help
```

`vector_service` 的命令形式为 `vector_service <index-directory> <port|0> [workers=4] [queue=16]`。

`vector_build` 的基本形式如下：

```text
vector_build --config build.json [--report report.json]
```

`configs/examples/build-run.json` 是构建配置格式示例。示例中的数据路径是契约样例路径，运行前需要替换为真实的向量、ID、构图结果和输出目录。

## 测试

构建完成后运行 CTest：

```powershell
ctest --test-dir build/windows -C Release --output-on-failure
```

查看已注册测试：

```powershell
ctest --test-dir build/windows -N
```

重点回归可以单独运行：

```powershell
ctest --test-dir build/windows -C Release -R "^(maintenance|dynamic_engine|benchmark_mixed)$" --output-on-failure
```

完整 CTest 是否包含 Python、HTTP 和 LangChain 测试，取决于配置时是否找到对应解释器和依赖。需要运行 LangChain 测试时，在配置阶段设置 `AGENT_IO_AGENT_TEST_PYTHON`：

```powershell
cmake -S . -B build/windows -G "Visual Studio 17 2022" -A x64 `
  '-DAGENT_IO_BOOST_INCLUDE=D:/deps/boost-1.78/include' `
  '-DAGENT_IO_AGENT_TEST_PYTHON=C:/path/to/agent-demo-venv/Scripts/python.exe'
```

## 常驻服务与 LangChain

启动服务：

```powershell
.\build\windows\Release\vector_service.exe <index-directory> 0
```

端口设为 `0` 时由 Windows 分配。服务启动后会输出实际监听地址。

服务支持以下接口：

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| `GET` | `/v1/ready` | 检查服务状态 |
| `POST` | `/v1/search` | 向量检索 |
| `POST` | `/v1/get` | 读取指定 ID |
| `POST` | `/v1/insert` | 插入新 ID |
| `POST` | `/v1/upsert` | 插入或更新 ID |
| `POST` | `/v1/shutdown` | 安全停止服务 |

接口字段、错误语义、写入收据和重试处理见 [HTTP 与 LangChain 接口](docs/http-service.md)。

运行项目自带的 HTTP 和 LangChain 检查：

```powershell
cmake --build build/windows --config Release --target vector_service vector_build
& $agentPython tools/agent/check-http.py `
  --binary build/windows/Release/vector_service.exe `
  --build build/windows/Release/vector_build.exe `
  --output-parent runs/http-demo `
  --langchain
```

## 评测入口

静态和动态配置示例位于 `configs/examples/`：

- `static-run.json`，静态查询
- `dynamic-run.json`，固定轨迹混合读写
- `build-run.json`，离线构建
- `benchmark-contract-test.json`，契约工件检查

直接查看评测器参数：

```powershell
.\build\windows\Release\vector_bench.exe --help
python tools/benchmark/run-competition.py --help
python tools/benchmark/run-performance-closure.py --help
```

常规评测由 `vector_bench` 执行，竞赛口径的首建、在线测量、独立真值计算和同限恢复由 `tools/benchmark/run-competition.py` 统一编排。每次评测应使用新的输出目录，并保存运行配置、输入哈希、轨迹、请求记录、写入收据、Job 记录、独立判定和恢复日志。

已有工件可以使用以下命令复核：

```powershell
python -m evaluation.check --run <run-directory> --packed
```

完整的 SIFT1M 和 Agent 数据复现需要准备锁定的数据快照、向量模型、DiskANN 构图工具和独立工作目录。具体命令见 [本机复现与性能实验指南](docs/performance-closure-plan.md)。

## 已登记验证结果

结果对应各自文档记录的受测版本。实验结果不能直接替代当前工作树的重新构建和测试。

### SIFT1M 正式动态实验

| 内存档位 | 受测版本 | 正式轮次 | Recall@10 |
| --- | --- | --- | --- |
| 48 MiB | `704ce65` | 3/3 通过 | 96.785% |
| 73 MiB | `190615a` 加维护补丁，后续提交为 `1203f21` | 3/3 通过 | 96.855%–97.003% |
| 97 MiB | `1203f21` | 3/3 通过 | 96.785% |

正式主组每轮包含 14,400 次查询和 3,600 次写入，并执行同限重启恢复、最新版本核对和续写。完整配置、门槛和原始证据见 [真实数据验收](docs/real-data-acceptance.md)。

### 发布候选复验

发布候选 `072ca1989aa625b4412bec986c7156883c9589f4` 于 2026 年 12 月 9 日完成本机复验：

- Release 通过 22/22 项 CTest
- 新目录复建后的 Debug 通过 22/22 项 CTest
- HTTP 和 LangChain 演示通过
- 73 MiB、30 分钟 SIFT1M 混跑通过一轮
- 14,400 次查询和 3,600 次写入全部成功
- Recall@10 为 96.9465%
- 查询吞吐为 8.000 QPS
- 读 / 写 P99 为 102.943 / 17.045 ms
- 完成 32 次合并，零维护失败和零拒绝
- 同限重启核对 3,597 个最新 ID，并续写至序号 3601

对应证据入口见 [初赛提交与发布核对](docs/submission-guide.md#本机候选复验)。

### Agent 数据

固定 WildChat-1M 快照的 4,096 条子集演练完成首建、独立评分、混合读写和同限恢复，512 次查询 Recall@10 为 100%，64 次插入和 64 次更新全部确认。

OASST1 比例限额档在计时前失败，Agent 比例长测仍待完成。这部分结果按诊断演练和待验项目分别记录，详见 [真实数据验收](docs/real-data-acceptance.md#agent-数据)。

## 文档索引

| 主题 | 文档 |
| --- | --- |
| 需求与题目范围 | [赛题任务书](赛题任务书-面向Agent记忆的向量检索系统IO优化.md) · [需求基线](docs/requirements.md) |
| 总体设计 | [架构设计](docs/architecture.md) · [接口契约](docs/interface-contract.md) |
| 存储与恢复 | [存储协议](docs/storage-protocol.md) |
| HTTP 与 LangChain | [HTTP 服务说明](docs/http-service.md) |
| 评测方法 | [评测协议](docs/evaluation-protocol.md) · [本机复现指南](docs/performance-closure-plan.md) |
| 验收结果 | [真实数据验收](docs/real-data-acceptance.md) · [验收矩阵](docs/acceptance-matrix.md) |
| 开发记录 | [开发记录](docs/development-record.md) |
| 提交材料 | [初赛提交与发布核对](docs/submission-guide.md) |
| 依赖与数据 | [第三方依赖和许可证](docs/third-party.md) |

## 初赛提交

提交材料应对应同一最终版本，至少包括：

- 完整工程源码
- 构建和运行辅助文件
- 设计实现文档和过程资料
- 汇报 PPT
- 作品解说视频
- 依赖、数据和许可证说明
- 构建、测试和关键实验的复现入口

延期后的提交时间、提交入口和发布版本核对见 [初赛提交与发布核对](docs/submission-guide.md)。提交前应完成 Release 构建与 CTest，确认 PPT 和视频可以打开，并保留提交回执和材料哈希。

汇报 PPT 位于 `docs/submission/proj47-RecallFlow-初赛答辩/`。作品解说视频应在提交前放入最终材料包，并与 PPT、源码和实验记录对应到同一版本。

## 许可证

团队自有源代码、脚本、构建配置和运行配置按 [Apache License 2.0](LICENSE) 发布。

本 README、`docs/` 中的团队原创文档、汇报幻灯片和作品解说视频按 [CC BY-SA 4.0](LICENSE-docs) 发布。赛题任务书整理件、第三方代码、外部数据集、模型和引用材料保留各自的权利和许可证，具体说明见 [第三方依赖和许可证](docs/third-party.md)。
