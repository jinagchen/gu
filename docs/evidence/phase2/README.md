# P0 同图实验入口

[最终报告](../../phase2-report.md) · [逐轮审计](final/tables/results.csv) · [逐对比较](final/tables/pairs.csv) · [稳定性与采用](final/tables/repeat.csv) · [正式轮逐分钟数据](final/tables/minutes.csv) · [原 DA 隔离现场](tables/da-windows.csv)

2026-12-20 18:09:31 +08 已结束。共 21 次在线尝试，20 轮有完整审计，原 DA 缺证隔离。B1/B2/B3 三轮过前三列，P99 中位降幅未超过 A 组相对极差。**保留默认关闭**。两批均已封存。下述新建、续跑示例仅供独立复现，查看本次结果请用末节只读命令。

原始批次 `D:\rf-p0-1219-172247`（下称 `$B`）。所有路径均为本机。历史首代来自 `D:\rf-p1-1216-1549\seed`，原始转换器在同批 `build\Release\vector_build.exe`，只核对来源，不运行该转换器。新候选同一个 `vector_bench.exe` 在在线与恢复中都显式传入 `--compact-delta off|on`。开关不进入严格 EVAL JSON。`compact.json` / `recover.log` 分别记录请求和引擎生效值。恢复成功会在本轮副本上追加一笔写。

## 环境与新批次

使用 Windows x64，VS 2022 Community、其 CMake、Python 3.12、NumPy、Matplotlib。评测环境和 LangChain 测试环境、离线 Boost 路径见 `build.ps1`；DiskANN、SIFT1M 镜像见历史 `meta/c14.start.json`。从本仓库根目录执行，禁止对已有批次使用 `new`。需先预留约 144 GB 十进制可用空间。测试与正式运行串行。

```powershell
$B='D:\rf-p0-1219-172247'
$P='D:\rf-rc-20261210\evaluation-env\Scripts\python.exe'
$E='.\docs\evidence\phase2'
$New='D:\rf-p0-'+(Get-Date -Format yyyyMMdd-HHmmss)
$env:OPENBLAS_NUM_THREADS='1'
$env:PYTHONUTF8='1'
# 一键新批次：顺序构建、完整串行回归、三档预检、登记、联调、三对短测、筛查与诊断。
& "$E\run.ps1" -Batch $New -Action new
```

手动分步（与一键二选一，首次建立独立批次）：

```powershell
New-Item -ItemType Directory -Path $New -ErrorAction Stop
foreach ($d in 'source','build','temp','preflight','meta','runs','evidence') {New-Item -ItemType Directory -Path "$New\$d"}
$env:TEMP=$env:TMP="$New\temp"
& "$E\build.ps1" -Batch $New -Tag full01 -Mode Debug
& "$E\build.ps1" -Batch $New -Tag full01 -Mode Release
& "$E\run.ps1" -Batch $New -Action freeze
& "$E\run.ps1" -Batch $New -Action primary -Case ia
& "$E\run.ps1" -Batch $New -Action primary -Case ib
& "$E\run.ps1" -Batch $New -Action primary -Case sa1
& "$E\run.ps1" -Batch $New -Action primary
```

## 停止与复核

`-Case` 只允许登记顺序的下一轮，不能跨过缺证据的轮次。自动检查前一轮收据、完整终态、快照/版本、限额、有效配置、恢复和副本计数。负载失败仍记失败。`primary` 到详细轮即止；稳定轮前必须另有 `meta/stability-freeze.json`（candidate、mechanism_ok、same_snapshot_loss）且 B0 必须通过。16 MiB 只接受另行登记且有证据的上限相关原因。批次保存完整 argv 与时间、二进制和输入清单。不要复用已有运行目录。

```powershell
# 正常停在下一边界：保留本轮排空、算分、恢复和验源
& "$E\run.ps1" -Batch $New -Action stop
# 确认没有孤儿进程、之前的审计完整，再移走停止标记并从下一个新目录继续
Rename-Item -LiteralPath "$New\STOP" -NewName ('STOP-'+(Get-Date -Format yyyyMMdd-HHmmss))
& "$E\run.ps1" -Batch $New -Action primary
# 不确定写、恢复、身份、预算或完整性故障：隔离现场，不在旧批次修补，修复后另起 new
```

本批 `ib` 联调写 P99 超线，按原判保留。5 笔超过 400 ms 的写全部发生于首个检查点之前，不能据此确认副本引发持续退化。`meta/ib-review.json` 保存全量慢写及时间线；`meta/reviewed.py` 只处理本批这次已复核的联调停点，复用冻结 `run_one` 和逐轮完整审计。`meta/after-ib.log` 记录后续控制台。`primary` 入口不将 `ib` 重新判为通过。

## 只读复算与诊断

```powershell
$Out='D:\rf-p0-report-'+(Get-Date -Format yyyyMMdd-HHmmss)
$env:TEMP=$env:TMP="$B\temp"
& "$E\run.ps1" -Batch $B -Action audit -Case sb1 -Out "$Out\recheck-sb1"
& $P -B "$E\export.py" $B "$Out\tables"
py -3.12 -B "$E\figures.py" "$Out\tables"
# 仅在没有其他重负载、b0 完整审计后；需要另备两份诊断图的空间。
& $P -B "$E\quality.py" $B b0 "$Out\quality"
```

`audit` 从原始请求、计数、评分和恢复结果重新核验并导出，不再执行写请求。`quality.py` 只在新目录复制 CURRENT 所指的检查点文件，不含 WAL 及续写；使用同一冻结 Release 引擎库、各 73 MiB Job，开关两臂各取前 512 个查询。通过独立载荷和收据按检查点截止序号更新整个基集，以 float64 全量平方距离、ID 打破并列，核对每个返回 ID 的版本。等待副本就绪只用于这项固定快照质量诊断，不能作在线速度证据。

| 路径（相对批次） | 内容 |
|---|---|
| `meta/before/`、`meta/changes.patch` | 接手时含未跟踪文件的原始树与 Git 差异 |
| `meta/baseline.json`、`meta/ledger.md` | 旧登记复核、轨迹摘要、静态容量、空间和并存账本 |
| `source/`、`build/`、`meta/*full*-*` | LF 构建树、两种构型、配置与编译输出、CTest 日志和 JUnit |
| `registration.json`、`registration.sha256.json`、`meta/frozen.json` | 预登记、摘要、候选及运行依赖指纹 |
| `preflight/{40000,240000,1800000}` | 只生成输入与配置，未在线运行 |
| `meta/轮名.start.json`、`.log`、`.exit.json` | 逐轮时间、剩余空间、完整 argv、输出和退出码 |
| `runs/轮名/` | 索引、输入、逐请求工件、独立评分、同限 Job 和恢复账本 |
| `evidence/轮名/` | 一阶段审计、额外审计、原始 SHA-256、分窗、慢请求、共同桶输入和异常 |

本批 `sb2` 再因 P99 失败而停车。`startup.py` 仅对通过正确性、零失败且只超读写 P99 的短轮，逐条核对所有超线请求是否在首个检查点之前**完成**，检查第一代、零增量行、尚无副本。`meta/sb2-startup.json` 保存慢请求。`meta/after-sb2.log` 到三对短测结束。`advance.py` 仅匹配本批登记指纹；`meta/short-review.json` 保存全部八轮及原判。每轮复用冻结的 `run_one`；若有拒绝，只有所有问题均为未进 API 的客户端队列满，且收据、版本、双 Job、终态、恢复和评分协议全过，才留下 `meta/<轮名>-queue.json` 后继续诊断。筛查或详细轮不计作稳定轮。历史复核文件、登记及各次日志不能拷到新批次充当放行凭据。

原批人工复核的历史入口为 `meta/advance.py screen`，实际记录在 `meta/screen01.log/.err`，止于原 DA；禁止对该现场继续。

`views.py` 在离线导出时回放发布事件，以每次维护前的段表和终局代次双向校验；再以每条成功查询的代次校验可见总行数和段次数。`minutes.csv` / `periods.csv` 的 `individual_rows` 是最后样本的非基段行数，按升序排列；`rows` 是成功查询所见行数之和。`completed_wps` 按半开窗口实际完成计算。`threads` 对成功 API 区间与窗口的交集求和除以窗长；`L` 为按计划到达归属的成功 API 均时乘目标速率。两者均非 CPU 核数。`cpu_s` 是进程内核态和用户态时间之和的相邻采样差，边界见 `cpu_from_ns` / `cpu_to_ns`；首样前、尾样后及排空 CPU 没有该口径。目标采样间隔 100 ms，实际最大间隔含跨窗间隔，边缘盲区另列。样本无法排除间隙内瞬时峰值。`margins.csv` 正数为余量、负数为缺口，空单元格为不适用或无样本。`first.csv` 记录维护和失败终态，`anomalies.csv` 区分单个成功请求超时延线与真正失败，个别慢请求本身不等于整轮 P99 失败。

## 2026-12-20 隔离与独立诊断

**正常边界续跑不适用于本批。** 本批 DA 缺终态，`STOP` 永久保留，不调用本批 `advance.py`、`primary` 或 `conditional.ps1` 继续实验。`screen01.log/.err` 记录主控制器停止，`diagnosis01.err` 和 `conditional01.err` 记录下游拒绝。`isolation01/{power105.xml,power.json,faults.json,verified.json}` 保存供电事件、缺终态明细、恢复及源复验；副本 `isolation01/recovery-copy/` 已续写，不再使用。`meta/p0-frozen.patch` 相对接手实际树，冻结后补充的报告与离线脚本单独保存。原工作目录和所有原始运行目录不得复用。

本机 12:29 确认交流供电，启动独立批次 `D:\rf-p0-20261220-122930`（下称 `$New`）。登记 SHA-256 `c3b664eabec5c599c1a453b877b2a66db1238d115c232cf6c5444f7117a023e5`。`resume.py` 在放电时的拒绝分支已验证。新批复验原 `source`、复制 Release 和预检输入，重新核对复制品摘要。`lineage.py` 将联调至 B0 固定在原批，将 DA/DB 及有条件的后续轮次固定到新批，不跨批配对。未移动原 STOP，不以补测替掉原 DA。若再次发生非队列错误或缺失审计，隔离新批，不能重复抽样。

```powershell
$B='D:\rf-p0-1219-172247'
$P='D:\rf-rc-20261210\evaluation-env\Scripts\python.exe'
$E='.\docs\evidence\phase2'
$env:TEMP=$env:TMP="$B\temp"
$env:OPENBLAS_NUM_THREADS='1'
$env:PYTHONUTF8='1'
$New='D:\rf-p0-'+(Get-Date -Format yyyyMMdd-HHmmss)
& $P -B "$E\resume.py" $New
if ($LASTEXITCODE) {throw '保留现场，先处理电源、空间或审计异常'}
& "$E\continue-ac.ps1" -Batch $New -Diagnosis "$New\diagnosis01"
```

以上为新建补测时的等效命令，**不要再次启动现有补测**。实际首次用 `-AfterProcess 31152`，外部控制进程退出时等待脚本未能确认成功退出码，保护停止（`meta/continue01.err`）。人工复查 `da.exit.json`、`db.exit.json` 退出码均为 0，审计与哈希齐全、控制台有完成记录且无残留进程，才用上述不带等待参数的命令继续（`meta/continue02.log/.err`）。后为可选等待路径加上预持进程句柄，用独立 Python 子进程测试退出 0 和 7；该修改未参与已完成的详细轮。`continue_ac.py` 每阶段校验交流供电及系统事件 105，检查审计完整性。`diagnosis01/tables` 复算，`faults` 追加审计负例，`quality` 以 B0 同一检查点独立检索。`stability.py` 复核共同桶、增量遍历、写等锁、正式筛查及同快照检索质量，再写 `meta/stability-freeze.json`。三对顺序 A1/B1、B2/A2、A3/B3，单次 B 失败不补位。`register16.py` 在原始维护事件中校验最小段对和预算公式，登记后才能测 XA/XB。`continue-ac.ps1 -Stage resume` 仅用于负例和同快照均已完成、已有运行均通过完整审计且人为暂停已解除的安全边界，沿用相同 `-Batch`、`-Diagnosis`。候选改变则另开完整批次。

只读复算失败记录或在**另一完整副本**复现事后恢复（第二条需要额外空间，仅供需要复查时执行）：

```powershell
$Post='D:\rf-p0-post-'+(Get-Date -Format yyyyMMdd-HHmmss)
New-Item -ItemType Directory -Path "$Post\tables" -ErrorAction Stop
& $P -B "$E\postmortem.py" $B "$Post\tables"
& $P -B "$E\isolate.py" $B "$Post\isolated"
```

## 最终批次：只读复算

本机新开 PowerShell，在仓库根目录运行。只创建新的复算输出，原批和补测运行目录均只读。复算会锁定原批串行锁，不启动在线程序。不要在本机正在跑另一组性能实验时执行。`export.py` 汇总已完成审计，原始记录核验应先用 `recheck.py`，不必重新构建、重新评分或写入索引。

```powershell
$N='D:\rf-p0-20261220-122930'
$P='D:\rf-rc-20261210\evaluation-env\Scripts\python.exe'
$E='.\docs\evidence\phase2'
$Out='D:\rf-p0-review-'+(Get-Date -Format yyyyMMdd-HHmmss)
New-Item -ItemType Directory -Path $Out -ErrorAction Stop
$env:TEMP=$env:TMP="$N\temp"
$env:OPENBLAS_NUM_THREADS='1'
$env:PYTHONUTF8='1'
foreach ($case in 'db','b1','a3','xb') {
    & $P -B "$E\recheck.py" $N $case "$Out\recheck-$case"
    if ($LASTEXITCODE) {throw "复算不符：$case"}
}
& $P -B "$E\export.py" $N "$Out\tables"
if ($LASTEXITCODE) {throw '表格导出失败'}
py -3.12 -B "$E\figures.py" "$Out\tables"
Import-Csv "$Out\tables\repeat.csv"
```

实际额外复算在 `$N\recheck-{db,b1,a3,xb}`，四轮的原始清单和逐轮 `review.json` 均复现。`lineage.py` 按登记绑定来源；`recheck.py $N da ...` 指向补测 DA，不能复原隔离 DA 的缺失终态。另直接从补测六个稳定轮和两轮条件复核的 `queries.jsonl` 按计划时间筛选 `[1200,1800)` 成功请求，以 `completed_ns−scheduled_ns` 排序，并按 `op-序号` 连接 `demand-*.csv` 第 3、4 列；重算出的两项主指标和 A 组极差均与表相符。

### 文件对应关系

- 原批 `$B`：`meta/p0-frozen.patch`、`meta/p0-frozen.json` 是相对接手树的 23 个冻结变动文件；源树以 `meta/frozen.json` 内 699 项为准。`meta/negatives.json` 有 8 个拒绝负例及维护失败、仅看成功样本两项判定。`tables/` 和本目录根图保留初次导出，`tables/da-*` 属于隔离现场。
- 补测 `$N`：引用原批冻结 `source/`，复制 `build/Release` 与 `preflight`，双重登记，候选清单摘要 `9cc0f991d0d9a6acb466cbf0eb1d9dd73f78d17d5d5ceefef17ee91f2b3a6b1d`，包含补测路径。`diagnosis01/dependencies.json` 是构建后的补充核对，含 1,478 个 Boost 头和评测环境依赖，不把事后核对写作事前登记。`diagnosis01/faults/result.json` 另有 4 个拒绝负例。`resumed/` 对应稳定冻结时的诊断；`final/` 对应 `diagnosis01/final-tables`、`completed.json` 和 `meta/16-registration.json`，记录完成时间与供电复核。
- `meta/{a3,xa}-queue.json` 保留负载失败及继续依据；`meta/*-reviewed.json` 固定审计和原始清单的摘要。`final/tables/commands.csv` 可查看每轮完整 argv，**不要原地执行其中路径**。审计过的 20 轮共 386 个分钟窗（含两个 40 秒联调窗），分组表 54 行，含全窗及各长轮三个 600 秒窗。首次异常见 `anomalies.csv`、`first.csv`，维护成功、关停和软暂缓见 `publications.csv`、`deferred.csv`、`costs.csv`。`profiles.csv` 仅详测，`views.csv` 记录每代非基段规模。`repeat.csv` 的相对极差是比值，31.6039 即 3,160.39%。

### 全新单批在所有前置均满足时的后半程

仅用于没有隔离、完整跑完 primary 且通过人工复核的**全新批次**，接上文 `$New`。如果存在未复核的队列失败、B 未通过或候选漂移，停止。补测走独立入口，不执行本段。写入目标都应是新目录或新文件。

```powershell
$Dg="$New\diagnosis01"
& "$E\diagnose.ps1" -Batch $New -Out $Dg
& $P -B "$E\audit_faults.py" $New "$Dg\faults"
if ($LASTEXITCODE) {throw '审计负例失败'}
& $P -B "$E\dependencies.py" $New "$Dg\dependencies.json"
if ($LASTEXITCODE) {throw '依赖核验失败'}
& $P -B "$E\stability.py" $New $Dg
if ($LASTEXITCODE) {throw '不进入稳定轮'}
foreach ($c in 'a1','b1','b2','a2','a3','b3') {
    & "$E\run.ps1" -Batch $New -Action stable -Case $c
    $r=Get-Content -Raw -Encoding UTF8 "$New\evidence\$c\review.json" | ConvertFrom-Json
    if (!$r.integrity -or $r.failures -or ($c.StartsWith('b') -and $r.long -ne 'pass')) {throw "停止并复核 $c"}
}
& $P -B "$E\register16.py" $New
if ($LASTEXITCODE) {throw '不得进入条件轮'}
& "$E\run.ps1" -Batch $New -Action sensitivity -Case xa
# 核对 XA 审计和终态，若有失败先按任务书逐项复核并保存依据；只有允许继续才单独执行 XB。
```

```powershell
& "$E\run.ps1" -Batch $New -Action sensitivity -Case xb
& $P -B "$E\export.py" $New "$Dg\final-tables"
```
