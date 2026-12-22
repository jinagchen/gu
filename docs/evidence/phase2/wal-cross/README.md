# P0 WAL 交叉恢复补验

本机批次 `D:\rf-wal-cross-20261220-192655`，接手 `main@9bfa7526f2205314f601c0d7e40940a0aef54d9b` 加未提交树。`meta/status.txt`、`existing.patch`、`index.patch`、`before.json`、`before/` 记录接手时的实况。原批、供电补测和首代来源只读。此测试不改变 P99 判据、A3 或默认开关。

## 2026-12-21 验收结果

**WAL 交叉恢复补验通过。** [逐格结果](results.csv) 覆盖 16 次定向和 16 次全套；[运行摘要和逐项用时](summary.json) 另含独立 Debug F00 单格和全套首轮失败。只建议关闭 WAL 覆盖缺口；Debug 混合测试不稳定，单列跟踪。原有负载、阈值、超时和评分不变，未重跑 SIFT1M。

| 串行 CTest | Debug | Release |
|---|---|---|
| 单格 F00 | 1/1，0.83 s | 包含于矩阵 |
| 八格 | 8/8，6.25 s | 8/8，5.79 s |
| 原相关回归 | 6/6，118.25 s | 6/6，76.17 s |
| 全套 | 首轮第 9 项失败；完整复跑 32/32，171.92 s | 32/32，130.23 s |

每次目标同步命中一次，F 返回 29、无成功收据、探测写被拒；K 真实刷盘后终止，退出码 73。源 WAL 独立解析为 2、3；恢复后 X3=-100，Y2=99，Z4=-99，旧 X 不可见。每次 Search 均有 1 行非基段；关臂走 1 个原图段，开臂绑定并扫描 1 行 1 段，恢复开臂冷建 1 行。共 33 个不同实例，原件与副本共 825 个独立文件标识；原件 SHA-256 不变。详见本机 `meta/closure.json` 和 `runs/<run>/`；`results.csv` 的 run 指向该目录。核对源码差异见 `meta/scope-final.json`。

从仓库根目录只读复算原批（不会调用引擎，`--debug-repeat` 会核对失败 JUnit、原计数、复跑登记和相同测试版本，缺项即失败）：

```powershell
$B='D:\rf-wal-cross-20261220-192655'
$W='.\docs\evidence\phase2\wal-cross'
$P='D:\rf-rc-20261210\evaluation-env\Scripts\python.exe'
& $P -B "$W\verify.py" $B check02 --debug-repeat
& $P -B tests/index/wal-cross.py verify "$B\runs\check02-Release-matrix\K11" K11
py -3.12 -B "$B\meta\closure.py" $B check02
py -3.12 -B "$W\scope.py" $B
```

## 预期与证据口径

| 场景 | 关→关 | 关→开 | 开→关 | 开→开 | 成立条件 |
|---|---|---|---|---|---|
| F | F00 | F01 | F10 | F11 | 完整追加后，命中一次同步，返回 FALSE/29；子进程自行退出 0 |
| K | K00 | K01 | K10 | K11 | 真实同步成功后，钩子未返回前刷出标记并终止本格子进程，退出 73 |

每次 CTest 从独立 192×8 小索引开始，基段 ID `500+3i`，禁用自动维护。X=940001、Y=940002、Z=940003。写入均为 8 个相同的 float32：`X=100@1` 落到第 2 代检查点 1，`Y=99@2` 是已确认的 WAL 尾部，唯一目标是 `Upsert(X,-100)@3`。Y 与目标帧必须在同一文件同一写句柄；目标帧偏移 168，追加 104 B，文件变成 272 B。先挂透传钩子，确认前缀、查询及外部日志已完成，随后才武装。F 的 `io_error/may_have_applied/3` 不计确认；运行时仍读到 X1，探测 Z 被 `recovery_required/none` 拒绝，无尝试序号、无新增写，关闭保留原错误。K 只有同步完成标记，没有伪造回执或 API 错误。只测试进程中断，不模拟机器掉电。

每格 `fixture/index/` 只由故障子进程打开。父进程等其退出后核验 CURRENT、清单及两段、版本目录和 WAL 头与帧的 CRC32C、序号、ID、操作、载荷、补齐。独立全量复制到 `copy/` 后逐项比对大小、SHA-256 和文件身份，恢复只打开副本，不重发 X。预期 C=1、S=3，X3=-100、Y2=99。旧值附近首位应从 X1 变到 Y2，不允许 X1 泄漏；新值附近 X3 应为零距离首位。两次查询都要求 10 个唯一、排序正确、版本匹配且距离经原始向量复算的结果。续写 Z4=-99，随后重读 X/Y/Z，复查副本帧 2/3/4、源现场不变。开臂最多等待 5 秒观察冷建绑定；关臂必须读非基段原图。子进程各限 10 秒，单格 CTest 30 秒，原测试限时不变。

`runs/<标签>-<构型>-<阶段>/` 保留 `discovery.json`、`registration.json` 及其摘要、CTest 控制台、完整日志、JUnit、退出码。逐格子目录内的 `fault.log`、`recover.log` 按实际顺序列收据、检查点、Get、Stats、查询及命中事件。`stats` 字段依次是请求、生效、S、C、代次、磁盘段数、构建、绑定、冷建行、驻留字节、存活数；`search` 为查询分量、快照、代次、非基段行、扫描行、扫描段、原图非基段数、逻辑需求块。`before/copied/after.json` 对比原件与副本；`source.json`、`continued.json` 独立解码 WAL。结果表 left/right 顺序为请求:生效:构建:绑定:冷建行:非基段行:扫描行:扫描段:原图段。

## 原始停点

`runs/first-Debug-single/F00/`：第一次 Debug F00 的子进程退出 2、CTest 退出 8，错误是 `Maintenance would exceed the available staging disk budget`。第 1 代，已拿 X@1 收据，唯一 104 B WAL 帧 CRC32C 正确；未发布检查点，未武装或命中目标，未尝试恢复。现场 7 文件摘要见 `failure-inventory.json`。`meta/low-disk.json` 记录 D 盘剩余 38,623,617,024 B，低于默认预留 42,949,672,960 B 加本次 2,101,280 B。未修改阈值。提前单跑的 `runs/pre-{Debug,Release}-storage/` 仅各 2 项存储回归，不计矩阵或完整回归。

## 失败与独立复验

2026-12-21 恢复可用空间后执行 `check01-Debug-single`，F00 命中，子进程按预期退出；旧校验器误把持久清单代次当作进程内视图代次，CTest 退出 8。`src/engine/engine.cpp` 的 Open 初始化视图为 1，发布检查点时自增。`check02` 对 Stats 和两条 Search 逐一要求故障进程视图 2、恢复进程视图 1；原件和副本磁盘清单均严格为第 2 代。旧源码和两个程序见 `meta/check01-retained/`，失败未计通过。`check02` 双构型构建均退出 0，LF 源清单 SHA-256 为 `e542a75f5c6cb05d844d386038c56d87e793d3ee7e5931b6182fa1fff1229bed`。与 check01 的构建树相比只有测试父进程和补验文档变化。离线复核脚本后续增加了失败重验对账，不参与 CTest。

`runs/check02-Debug-full` 首次全套耗时 43.55 s，在第 9 项 `benchmark_mixed` 停止（前 8 项通过、1 项失败、余 23 项未运行，CTest 退出 8）。其中 mix-80 首次错误为 w-24。全部 65 次错误为 `resource_exhausted`、无写入效果、未分配序号；39 份成功收据与写记录逐项相等，序号 1–39 连续。检查点到 23，已发布到 39，16 个槽耗尽。未达到合并断言，不能计为通过。该项在 WAL 八格开始前失败。

原样保留 `build/benchmark-mixed-Debug/mixed-7b967cc582794d5d8b9c0f6ff64048b5/mix-80/`。在 Release 全套之前，用 `meta/mixed-repeat-plan.json` 登记只复跑一次完整 Debug，不重新编译、不调负载、内存、评分或超时。三次 mix-80 `run-config.json` 和 `trace.jsonl` 分别逐字节相同。`meta/mixed-compare.json` 记录路径、哈希与核对值。此处数据仅用于解释原回归失败，不作为 P0 性能数据。

| mix-80 | 收据/计划 | 无效果失败 | 检查点/合并次数（末次采样） | 检查点/合并写入字节 |
|---|---:|---:|---:|---:|
| Debug 首次 | 39/104 | 65 | 2/0 | 75294/0 |
| Release | 104/104 | 0 | 11/5 | 344474/5812088 |
| Debug 复跑 | 104/104 | 0 | 12/6 | 353448/7049872 |

复现该项：在完成下方两个构建的新批次中，将 `TEMP`、`TMP` 设为 `$B\temp`，执行 `ctest --test-dir "$B\build" -C Debug -j 1 -V -R '^benchmark_mixed$'`。保留 `benchmark-mixed-Debug/mixed-*/mix-80` 的 `writes.jsonl`、`receipts.jsonl`、`samples.jsonl` 与 `counters.json`。8 秒窗口内未观测到合并的根因未定；不能据复跑通过声称已修复或保证每次复现。

## 本机执行（仓库根目录，PowerShell 7）

沿用上级 `build.ps1` 的 VS 2022 Community、CMake、x64/C++20、Boost、Python 3.12 评测和 agent 环境。请使用有足够可用空间的 D 盘，推荐开工前至少 46 GiB 可用（含原 40 GiB 预留、构建和临时夹具）。脚本只用 `-BuildOnly` 构建，随后明确选择 CTest。`-Tag` 须为新标识，运行目录已存在时拒绝覆盖；任一阶段失败即停。不要调用性能入口。

```powershell
$W='.\docs\evidence\phase2\wal-cross'
$B='D:\rf-wal-cross-'+(Get-Date -Format yyyyMMdd-HHmmss)
$P='D:\rf-rc-20261210\evaluation-env\Scripts\python.exe'
$Tag='check02'
foreach ($M in 'Debug','Release') {
    & "$W\run.ps1" -Batch $B -Mode $M -Stage build -Tag $Tag
}
# 单格示例，另用独立目录。可替换为任一登记格号。
& "$W\run.ps1" -Batch $B -Mode Debug -Stage single -Cell F00 -Tag $Tag
foreach ($Stage in 'matrix','related','full') {
    foreach ($M in 'Debug','Release') {
        & "$W\run.ps1" -Batch $B -Mode $M -Stage $Stage -Tag $Tag
    }
}
# 只读：从同一版本的六个成功目录复核，表格写到 stdout。--out 只接受新文件。
& $P -B "$W\verify.py" $B $Tag
& $P -B tests/index/wal-cross.py verify "$B\runs\$Tag-Release-matrix\K11" K11
```

`matrix` 只跑 8 格，`related` 跑 dynamic_engine、compact_segments、compact_barrier、maintenance、synchronous_storage、wal，`full` 按 `ctest -j 1` 运行全部 32 项。定向与全套各用全新夹具。复核脚本校验计划、二进制、JUnit、日志、原始现场、逐格结果和 32 个不同实例。原批次的接手树比对另执行 `py -3.12 -B docs/evidence/phase2/wal-cross/scope.py D:\rf-wal-cross-20261220-192655`。所有只读复核均不调用 Engine。

## 首次环境阻塞记录

[首次逐格状态](blocked-01.csv) · [构建、发现、原存储回归与首个失败](preflight.json)。截至首次停点，Debug F00 在故障前阻塞，其余 15 格未执行。两套 `check01` 已构建且各发现 32 项；`meta/plan01-{Debug,Release}` 仅预登记，不能算运行。只读检查首个失败可执行：

```powershell
$F='D:\rf-wal-cross-20261220-192655\runs\first-Debug-single'
Get-Content "$F\F00\fault.log","$F\F00\fault.err","$F\F00\fault.exit.json","$F\exit.txt"
py -3.12 -B -c "import runpy,sys,pathlib; c=runpy.run_path('tests/index/wal-cross.py'); p=pathlib.Path(sys.argv[1]); c['require'](c['inventory'](p/'fixture/index')==c['read'](p/'failure-inventory.json'),'changed'); print('intact')" "$F\F00"
```
