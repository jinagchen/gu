# 第一阶段复现实验与证据索引

原始批次根目录为本机 `D:\rf-p1-1216-1549`，下文用 `$B` 指代。Windows x64，时间为北京时间。旧验收目录只提供数据和环境。不要在已运行的索引里重试或续写：包括恢复探针在内，成功续写会改变副本。原始大文件不入库。

| 相对 `$B` 的路径 | 内容 |
|---|---|
| `registration.json`、`registration.sha256.json` | 冻结时间、HEAD、修改文件、二进制、输入和命令摘要、登记线、停止条件与容量预检 |
| `source/`、`build/`、`meta/changes/` | ASCII 路径 LF 构建树、两种构型、登记时有改动的候选源码副本 |
| `meta/build.ps1`、`meta/{Debug-02,Release-01}-*` | 实际配置和构建脚本、构建日志、完整 CTest 日志和逐项 JUnit；Debug-01 保留失败 |
| `preflight/{240000,1800000}/` | 输入、轨迹、配置；无在线结果 |
| `seed/seed.json`、`seed/index/` | 首建证据和只读一代；摘要锁定原始图、输入和转换后的权威文件 |
| `integration01/` | 两个 5 秒诊断副本及专用于故障注入的第三个副本 |
| `meta/<轮次>.{start.json,log,exit.json}` | 带时间与剩余空间的完整 argv、控制台、进程退出码 |
| `runs/<轮次>/` | 真实副本、配置、逐请求日志、采样、独立评分、两个 Job 和恢复报告 |
| `evidence/<轮次>/` | 离线审计结论、首异常与全部问题、分分钟和分窗统计、维护事件及原始文件哈希 |
| `supplement/<轮次>/` | 并发积分、计划时间核对、收据与账本核对、详细模式下相同样本的阶段均值 |

## 执行入口

在项目根目录运行。需要原机的 VS 2022 Community、CMake、Boost、两个 Python 环境、数据镜像和 DiskANN（路径见 `run.ps1` 和 `tools/benchmark/phase1.py`）。新批次会重新首建一次，因此跨批不能默认同图；要复核本批结果用下文的只读重算。`run.ps1` 只为新批次创建独立的本地源码副本；`-Resume` 仅在上轮原始哈希清单已落盘且下一轮目录尚不存在时使用，先确认没有仍在运行的实例。不得用它继续操作中断的在线副本。

```powershell
$B = 'D:\rf-p1-1216-1549'
$Py = 'D:\rf-rc-20261210\evaluation-env\Scripts\python.exe'
$New = 'D:\rf-p1-' + (Get-Date -Format 'yyyyMMdd-HHmmss')
& .\docs\evidence\phase1\run.ps1 -Batch $New
# 仅在新批次的完整轮次边界需要续跑时：
# & .\docs\evidence\phase1\run.ps1 -Batch $New -Resume
```

本批 2026-12-16 的 Debug-01 编译失败，修正 CLI 工作线程字段后执行 `& "$B\meta\build.ps1" Debug 02` 和 `& "$B\meta\build.ps1" Release 01`。此前分别在 `preflight` 中以 `--prepare-only` 生成两个时长的输入。首建、集成、登记和跑批使用以下入口；`meta/*.start.json` 保存每轮实际展开参数，亦可用下面最后一条命令取出记录。这里列出历史过程，不能原地重跑。

```powershell
$env:OPENBLAS_NUM_THREADS = '1'
$env:TEMP = $env:TMP = "$B\temp"
& $Py -B tools/benchmark/phase1.py seed $B
& $Py -B tools/benchmark/check-phase1.py $B integration01
& $Py -B tools/benchmark/phase1.py register $B
& $Py -B tools/benchmark/phase1.py run $B
# 2026-12-17，完整 A2 后按登记校验继续：
& $Py -B docs/evidence/phase1/resume.py run $B
Get-ChildItem "$B\meta\*.start.json" | ForEach-Object {
    (Get-Content $_.FullName -Raw -Encoding UTF8 | ConvertFrom-Json).command
}
```

`meta/batch01.log` 中的 `FileExistsError` 是聚合 CSV 使用排他创建导致；A2 已有完整审计和哈希。`resume.py` 仅替换登记驱动聚合表的输出名称为 `summary-NN.csv`，不修改各轮审计、准入或执行参数；同名表存在时必须逐字节相同。原 `evidence/summary.csv` 只含 A1，严禁把它当总表。跨天间隔为潜在干扰项。

C16 的正式召回低于 85%，`meta/batch02.err` 保留自动停止。随后各轮都先检查独立评分、收据、终态、写入效果、内存限制、种子和恢复，记录在 `meta/review-before-{c14,d8,e14}.json`。C16/C14 是队列拒绝造成的召回不合格，D8 是确定的槽满错误。三个全新副本分别执行 `& $Py -B docs/evidence/phase1/reviewed.py $B c14`、同命令末参数 `d8`、`e14`；见 `meta/batch03` 至 `batch05` 的 `.log` 和 `.err`。全部使用预登记 argv，前一轮失败判定不变。`reviewed.py` 和 `resume.py` 仅用于本批历史复核，不能拿来绕过新批次的停止检查。

## 只读重算

已有输出目录会被拒绝。`phase1_audit.py` 非零也可能是实验未通过，请读 `summary.json`。`export.py` 从已有逐轮证据导出轻量表；对原始哈希清单交叉核对部分关键工件，不代表每次都重新读完全部图。需要在具备 Matplotlib 的 Python 环境下绘图。本机使用 `py -3.12`。下列命令不会再启动压测：

```powershell
$Out = 'D:\rf-recheck-' + (Get-Date -Format 'yyyyMMdd-HHmmss')
& $Py -B tools/benchmark/phase1_audit.py "$B\runs\c16" "$Out\audit"
& $Py -B docs/evidence/phase1/inspect_run.py "$B\runs\c16" "$Out\extra"
& $Py -B docs/evidence/phase1/export.py $B "$Out\tables"
py -3.12 -B docs/evidence/phase1/figures.py $B "$Out\figures"
```

## 改动与开关

| 路径 | 职责 |
|---|---|
| `tools/benchmark/run-competition.py` | 保留默认全量首建；`--export-seed` 只在新建转换后封存，`--reuse-seed` 配合 `--seed-sha256` 才复用；`--preflight` 锁定输入，`--negative-control` 明示容量不足。 |
| `tools/benchmark/initial_graph.py` | 逐层校验种子、文件清单、实例、版本和副本独立性。拒绝写在 `seed-rejection.json`。 |
| `tools/benchmark/phase1_capacity.py` | 轨迹及向量解析摘要、容量上界和贪心模拟。 |
| `tools/benchmark/phase1.py`、`phase1_audit.py` | 顺序、登记、运行、逐轮审计和快照。登记只纳入候选及输入，离线整理工具单独留存。 |
| `tools/benchmark/check-phase1.py` | 新图集成与负例，必须指向独立批次和全新测试名。 |
| `src/benchmark/observation.hpp`、`tools/benchmark/main.cpp` | CLI 独立有界流和内存预约。省略 `--observe` 关闭；`events` 只记维护，`detail` 另记 API 全量。 |
| `src/benchmark/runner.cpp` | 统一时钟和轨迹序号。按 ordinal 查 trace 得 operation_id，未入 API 的拒绝不生成调用记录。 |
| `src/engine/engine.cpp` | 查询、写入、检查点和合并阶段计时，记录捕获段、预约量和回收。 |
| `src/index/adapter.cpp` | 将当前遍历区分为基段与磁盘增量段。 |
| `src/storage/optimized_block_reader.cpp`、`synchronous_storage.cpp` | 对同步调用汇总 Dispatch 和键来源，记录申请时可用工作区。 |

上述开关不变更 EVAL JSON 或评分器。要去掉全部编译期观测，在独立目录检出登记 HEAD 的原代码重新构建，不要覆盖当前工作树。完整历史候选可从该 HEAD 叠加 `meta/changes` 中的文件复核。C++ 以 LF 源树构建；源码文件字节摘要和登记副本见 `registration.json`。

`meta/final-freeze.json` 记录 E14 结束后的 55 项比对和 13 个修改文件副本比对。之后仅在 `phase1.py` 修复新批次的汇总快照，`check-phase1.py` 增加对应回归，见 `report-fix01/check.json`。这是实验结束后的报告工具修复，未用其生成已登记的在线结果。新批次以 `evidence/summary-NN.csv` 中最大已完成前缀为准。

D8 独立补充核查实际命令：`& $Py -B docs/evidence/phase1/probe.py $B D:\rf-p1-1217-get02`。首次 `D:\rf-p1-1217-get01\build.log` 保留缺 `engine-target.obj` 的链接失败。再次复核必须指定全新目的目录。`probe.cmd` 链接冻结构建的 Release 库和配置对象，`verify_latest.cpp` 只做 Get 比对；对副本的 Engine::Open/Close 仍可能有恢复或维护动作。依据为该独立目录的 `registration.json`、`job.json`、`check.log`，不是原 D8 的恢复成功凭证。
