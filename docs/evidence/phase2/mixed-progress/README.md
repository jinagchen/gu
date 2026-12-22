# P0 混合负载槽位耗尽｜2026-12-21

**候选未通过，不建议关闭。** `fix01` 在可控竞争中修复了一种丢失维护机会的机制，所有正确性检查通过；原版 7 轮也都全收，无法证明历史 65 次拒绝只有这一原因。候选慢请求及排空明显退化，现有分解不能排除维护排队的代价。按任务 §4、§6、§7，已用完 3 个诊断实验；无新因果证据，不盲试第二个候选。已从工作树撤回本轮 3 个文件的改动，保留补丁、旧版反例和全部工件，未暂存或提交。

| 本轮实测 | Debug | Release |
|---|---:|---:|
| 原版固定 CTest（每轮先 95 后 80） | 5/5 | 2/2 |
| 旧逻辑 + 相同回归 | 8 项中 1 失败 | 未执行 |
| fix01 直接回归 | 8/8 | 8/8 |
| 恢复专用 80（另计） | 104 确认，54 ID，续写 105 | 同左 |
| fix01 固定 CTest | 10/10 | 3/3 |
| fix01 全套首次，含八格和另一次混合 | 32/32，177.08 s | 32/32，131.88 s |

固定轮加全套共 30 场，排空后 13,650 查、1,950 写成功，零拒绝、缺失、重复、未完成和已报告维护错误；104 写为 52 插入 + 52 更新。R@10 最低 0.983806，成功 API 实际重叠至少 218 查。每次 80 都保留重复 ID 负例，两场都有检查点和合并写入。窗口内成功数另计。全套两份独立 `wal/` 的 16 个实例均经原 `wal-cross.py` 重新验算。

## 旧失败与本次证明

旧批 H=`D:\rf-wal-cross-20261220-192655`。三份登记、发现、argv、日志、JUnit、退出码及 `mixed-repeat-plan.json` 相符。`check02-Debug-full` 第 9 项首次失败，8 通过、1 失败、23 未跑；Job 退出 0，CTest 退出 8，直接触发 `check-mixed.py:149` 合并字节断言。`check02-Release-full`、`check03-Debug-full` 各 32/32，退出 0。下表秒数是采样开始，非发布时刻。

| H 的 mix-80 | 头两次采到 C | 成功/失败 | 末样本检查点/合并 | 检查点/合并 B | Job ms |
|---|---|---:|---:|---:|---:|
| Debug 首次 | 8@0.775，23@2.055 | 39/65 | 2/0 | 75294/0 | 8219 |
| Release | 7@0.653，15@1.277 | 104/0 | 11/5 | 344474/5812088 | 8187 |
| Debug 复跑 | 8@0.674，16@1.385 | 104/0 | 12/6 | 353448/7049872 | 8141 |

两个 Debug 首个相同切点是 8，首个不同切点是 23 对 16；复跑 1.663 s 已采到首合并及 266 次后台读。失败轮 8.037 s 仍 0 后台读，末代 3，C=23，Job 峰值 7,360,512 B，最大采样间隔 249.87 ms。无法区分当时未唤醒、未过准入、已调度但未读源或关闭时取消；没有当时的锁、CPU 及在途事件。不能以零字节否认启动，也没有把波动归因于机器。

- **首次拒绝。** `w-23` 收据 24 于 2.045229 s 完成，`w-24` 在 2.002195–2.117959 s 调用并失败。`q-125` 等看到第 2 代 S=24，`q-120` 等看到第 3 代 S=24。第 2 代覆盖 8，尚未退役的 16 行足以写满；第 3 代覆盖 23，留下 1 行尾部。Stats 在 2.054922 s 开始、采集耗时 116.871 ms，跨过首次失败。上述视图和串行写路径支持切换前已满的解释；历史预留、切换的精确时刻和现场变量未知，不能把采样起点当作 C=23 已生效的证明。
- **持续拒绝。** `w-25` 到 `w-39` 又确认 15 笔，末笔 3.499281 s，S=39、C=23，再无推进。`w-40` 到 `w-103` 连续 64 笔失败至 8.041746 s。共 65 条均为 `Delta slot capacity exhausted; checkpoint is required`、`resource_exhausted/none`，尝试与成功序号均空。收据连续 1–39；`w-22`/`w-21` 实际是序号 22/23。`ApplyWrite` 独占视图串行预留，先编码本地下一序号，预留失败在 WAL 之前；资源错误不等价于客户端拒绝。`RetirePrefix` 原层搬尾、同时扣减 reserved/committed，合并本身不清活动层。

## 仅诊断：Debug 80，非正式轮

独立副本 `--observe detail`，同一配置、输入和 Job，加有界事件数组 960,000 B，另预约 1 MiB；共预约观测 1,212,416 B。原观测按线程流记录，新增事件在关闭后落盘。`steady_clock` 减 `runner` 的测量原点；原始 `probe.csv` 首行=原点/事件数/溢出数/数组字节，后续为 ns、线程、arrival_index（9999 无请求）、事件、6 个参数。三个实验共 9333 条事件，无溢出。见 [分支计数](probes.csv)、[时间线](timeline.csv)。

1. D1 加观测，无握手。91 个周期，首次检查/检查点后分别跳过 34/9，仍确认 104。第 6 次合并 7.958165 s 开始，7.999763 s 读源，8.051114 s 排空，8.059658 s 请求停止，8.059929 s `closed`，8.060377 s 关闭。只完成 5 次。单次错过不是充分条件。
2. D2 同二进制。第一次检查点后至 6 s，维护探测与持有独占视图的真实写线程用条件变量会合，首次满后放开一个探测周期。每次会合上限 200 ms，写握手上限 20 ms，实际 73 次、最长 46.2 µs。未改写返回值或手动做检查点。第一次 settle 切到 C=2（发布时 S=3，留 1 行）。1.426652 s `w-18` 失败，预留处同一层 reserved=committed=capacity=16，S/C=18/2；1.507824 s 捕获 16 行，1.514569 s `w-19` 尚满。1.604967 s 发布 C=18，余 0；1.630339 s 复查失败，`w-20` 成功。此后三段超过软阈值 2，待删 0，3+2≤16，硬限制未触发。到 6 s 另 57 次唤醒全部跳过，未进入合并。`w-35` 于 2.746889 s 提交 34，`w-36` 至 `w-78` 以 34/18 满层再拒 43 笔。全部 45 次均为同层已提交占满，无并发预留、旧读者独占容量或客户端排队拒绝。仅确认 59，原评分仍通过，脚本退出 0。
3. 解除竞争后 D2 在 6.052743 s 捕获、6.149693 s 发布 C=34；6.179292 s 提交 35。6.264956 s 调度合并，6.264957 s 已取维护锁，6.300149 s 得共享视图，切到 rebuild 并预约 3,769,600 B，6.300488 s 读 278 行，6.338599 s 构图 273 行，3 次刷盘，6.389595 s 暂存完，6.424406 s 得独占视图，6.445571 s 已换 CURRENT，6.451491 s 发布第 5 代，6.455834 s 回收，6.455961 s 回 query。第二次合并也完成。8.027233 s 排空，8.034913 s 停止，8.035349 s 关闭。读源之前连续跳过调度已足以解释受控停顿，无预算失败、慢合并在途或计数漏记证据。
4. D3 同一握手规则，仅两个探测点在立即失败后等至多一个维护周期。实际会合 49 次，立即失败 65 次，61 次补取成功（最长 25.740 ms），4 次仍跳过；104 写成功，13 次检查点、6 次合并。8.100602 s 排空、8.110489 s 关闭。三个诊断的采样 CPU 增量约 8.66/8.16/8.72 核秒（100 ns tick），不能外推到 H。握手按运行状态触发，两臂碰撞次数不相等；证明的是可实现机制，不是自然概率或历史现场的唯一解释。

`skip0..5` 依次为维护锁忙、预算恢复失败、首探测忙、恢复保护/无增量层、检查点后仍 rebuild、后探测忙。`try` 参数为准入门/共享视图是否取得；`reserve` 为层地址、reserved、committed、容量，`slot` 为 S、C、段数、待删、层地址、是否失败，`cp` 为 S、C、尾行、代次、段数。`stats_begin` 为采集耗时、C、代次、WAL B、后台读、段数。`api` 附计划时刻，`ok` 附收据序号。原表保留全部读写；时间线摘录三组历史 80、两份首轮 Debug 80、三个诊断的写和采样及关键查询。计数来自排空后 Stats，早于 Close。

## 为什么没有放行

[固定轮逐笔汇总](results.csv) · [同批慢请求拆分](tails.csv) · [JUnit 对账](suites.csv)。固定轮中位数，毫秒，顺序为原版→候选。Q/W 是 8 秒内完成的成功数；`q_open8/w_open8` 包含尚未进入 API 的请求，`q_api8/w_api8` 是跨界调用。`pending_final` 是排空期限后的剩余数。P99 按计划至完成、成功样本 nearest rank；最长间隔含窗口两边。`pass_all` 同时要求父进程和该场通过；H 首次 95 本身成功。`source` 为清单哈希，H 程序为留存文件现算，不能证明首跑后从未变动。

| 固定轮 | Q/W | 查 P99 | 写 P99 | 排空 | 最长无成功写 |
|---|---|---:|---:|---:|---:|
| Debug 80 | 413/103→410/103 | 138→207 | 92→158 | 68→66 | 136→148 |
| Release 80 | 414/104→414/104 | 95→117 | 59→76 | 19→17 | 120→136 |
| Debug 95 | 480/25→476.5/25 | 307→425 | 217→335 | 202→252 | 381→404 |
| Release 95 | 485.5/26→490/26 | 188→212 | 102→161 | 52→81 | 354→366 |

Debug 80 末代中位数 18→23，合并写入 5,836,664→8,129,960 B，慢 1% 查询的排队/服务各轮均值的中位数 7.1/134.3→25.0/211.3 ms。Debug 95 末代中位数均 25，但第 8 轮只完成 390 查和 21 写，排空 2282.243 ms；最慢写 2230.554 ms 中 2138.354 ms 在 API 前。该轮 80 也只完成 398 查和 100 写。原 30 s 排空期限内全部完成，不能说窗口内全收。更频繁地进入维护和排队积累是线索，无法仅凭分组串行数据把波动与策略代价分离。未用 SIFT1M 阈值否决本轮；未重跑 SIFT1M，A3 保留，原 P99 未通过、`compact_delta` 默认关闭不变。**唯一建议：** 下轮单独登记原版与该补丁同机交错配对，按同批慢请求对齐准入门持有者、检查点/合并独占发布和客户端积压，再决定是否保留等待。
## 交付索引与只读复算

以下命令已在主仓根目录用 PowerShell 执行；保留两个批次的原路径，不开索引，不调用 CTest。不使用 `-O`。第一条脚本核验 `raw.json` 固定摘要及各文件，从原始工件重建 5 张 CSV，逐表对照本目录；第二条在内存中模拟缺轮、缺日志、漏收据，3/3 均拒绝。结果为 55 场（H 6、原版 14、诊断 3、恢复 2、候选固定 26、全套 4），25 次 CTest（含 H 首败），16 个新 WAL 实例。

```powershell
Set-Location -LiteralPath 'C:\Users\将臣\Desktop\个人\操作系统比赛'
$B = 'D:\rf-mixed-20261221-175042'
$W = '.\docs\evidence\phase2\mixed-progress'
py -3.12 -B "$W\audit.py" $B
if ($LASTEXITCODE) { throw 'audit' }
py -3.12 -B "$W\negative.py" $B
if ($LASTEXITCODE) { throw 'negative' }
```

- H 首败：`D:\rf-wal-cross-20261220-192655\build\benchmark-mixed-Debug\mixed-7b967cc582794d5d8b9c0f6ff64048b5\mix-80`。另两份见 H 的 `meta/mixed-compare.json`。
- B 下 `base`、`fix01` 的 `meta/plan.json` 含完整参数、程序哈希、顺序和 argv；`runs/<构型>-<轮号或full>/` 含发现、启动、日志、JUnit、退出码、`binding.json`（唯一新目录）、分类。每场原件绝对路径见 [results.csv](results.csv) 的 `path`。诊断见 `diag/meta/plan.json`、`diag/runs/D1`、`diag/runs/D2` 和 `diag3/runs/D3` 下 `mixed-*/mix-80/probe.csv`。D3 首次编译因忽略返回值 C4858 失败，留存 `diag3/meta/v1-*`；显式丢弃返回值后仅运行 v2。
- [诊断插桩](instrument.patch) + [探针](probe.hpp) 与 [D3 差异](diag3.patch) 只用于独立副本。[旧逻辑回归](old-test.patch) 失败日志在 `reg-old/runs/direct-Debug/console.log`。[候选补丁](candidate.patch) 仅在维护循环的首次共享视图探测与检查点后复查失败时追加一次有界等待（维护周期与 50 ms 取小），不持维护锁，不重试写。另加两个测试事件，用信号量在真实写占有视图时触发探测，再立即释放，检查下次唤醒前是否进入检查点、随后合并和重开。沿用 `dynamic_engine` 注册；真实不足、准入超时、关闭分别复用 `TestDeltaCapacityIsEnforced`、`TestViewAdmissionHonorsDeadlines`、`TestWriteAdmissionTimeoutAndClose` 等。
- `fix01/runs/direct-*`、`recovery-*` 分别留存直接回归和恢复现场。原恢复入口会更新已有 ID，故以独立 [测试入口](recovery/latest.cpp) 链接候选库，仅在物理副本恢复。`reopen.log` 显示 Debug/Release 的 S/C=104/98、104/101，按实际收据核对 54 个最新版本及向量，插入 999997 得 105，再开仍为 105；原件 `before.json`、`after.json` 相同。
- 接手 `main@9bfa7526f2205314f601c0d7e40940a0aef54d9b`。`base/meta/` 留存 Git 差异、原字节 `before.json`、LF 清单及 `drift.json`。H 810 文件至原版 812 文件仅 `wal-cross/` 的 README、verify.py、results.csv 和 summary.json 不同。按 `rollback.json` 比对候选字节后只还原三份文件到接手原字节，812 份全匹配；见 [相对接手树清单](changes.csv)。补丁未应用到交付树。

## 冻结与执行记录

Windows x64，i7-14650HX 16C/24T，接手 CPU 9%、交流电平衡 99%、D 盘可用 53.07 GiB（40 GiB 预留）；PowerShell 7.6.9，VS 2022 x64 MSVC 19.43.34810 C++20，CMake/CTest 3.30.5，Python 3.12.10。依赖根 `D:\rf-rc-20261210` 下 `evaluation-env`、`agent-env`、`offline-package/vendor/boost`。每版独立 LF 快照、TEMP/TMP，混合测试 `PYTHONUTF8=1`、`PYTHONDONTWRITEBYTECODE=1`、`OPENBLAS_NUM_THREADS=1`。详见 `base/meta/environment.txt`、各版缓存与构建日志。

正式轮 256×16，8 s、65 ops/s、8 workers、同步 direct、无缓存和预取，候选 128、k=10、待处理 64；活动槽 16、触发 8、settle 开、段软限 2/磁盘上限 16、merge_min_bytes=0、不保留基段、compact_delta=false、采样与维护均 50 ms。预算 256 MiB，query/rebuild 同配置，后台 8 MiB，构建/在线 Job 512/384 MiB，CTest 120 s，排空 30 s。80 正式配置/轨迹 SHA-256 分别为 `245ddf47e5a815d41c70434b5b8011d7ffe5555b827d6fbafabb8141b8cdd3d7`、`5122a0ea94afd2f71be52ba30132ade2de923c8671558f5229177fdbcdee7799`，两场输入逐件对 H。

| 版本 | LF 清单 SHA-256 | plan.json SHA-256 |
|---|---|---|
| base | `21ce02fa0ac363d8b690bd13553c75c5908234c8c50af8fb770feac0a1fdcb35` | `1c101b040a04a6d6a7376102c551abf204aa518c3187c4bc108e4bbb42248b5c` |
| fix01 | `b5829e2b858a6c558a8f90e8f53978996c64a105a96b5e62f10e85e7e8c2a01f` | `fbabd466f5d22ec96e9a2f7e6292f235f01fd64c39d2b54fb9f3bb34801f6063` |

以下是运行记录（各阶段检查后才进入下一阶段），**不要在已登记批次原地重跑**。`build.ps1` 从当时工作树用 `-BuildOnly` 生成快照；现已回退，复现应在新 ASCII 批次复制对应冻结 `source` 和清单，按保留的配置参数重新构建。最小竞争对照只需 `reg-old` 与 `fix01` 的 `dynamic_engine_test.exe --maintenance-view`，旧版预期退出 1，新版退出 0。`run.py` 记录完整 CTest 参数和环境，`base/meta/run.py` 是基线当时的副本。

```powershell
foreach ($m in 'Debug','Release') {
  & .\docs\evidence\phase2\build.ps1 -Batch "$B\base" -Mode $m -Tag orig -BuildOnly
}
py -3.12 -B "$B\run.py" "$B\base" plan
py -3.12 -B "$B\run.py" "$B\base" run
py -3.12 -B "$B\diag_plan.py"
py -3.12 -B "$B\instrument.py" D1
& "$B\diagbuild.ps1" diag v1
py -3.12 -B "$B\diagnose.py" D1
py -3.12 -B "$B\diagnose.py" D2
py -3.12 -B "$B\instrument.py" D3
& "$B\diagbuild.ps1" diag3 v2
py -3.12 -B "$B\diagnose.py" D3
py -3.12 -B "$B\old.py"
& "$B\oldbuild.ps1" reg-old v1
py -3.12 -B "$B\direct.py" reg-old
# 以下为当时三文件已改为 candidate.patch 对应版本时的命令
& "$B\build.ps1" fix01
& "$B\recoverbuild.ps1" fix01 recovery1
py -3.12 -B "$B\run.py" "$B\fix01" plan
py -3.12 -B "$B\direct.py" fix01
py -3.12 -B "$B\recover.py" "$B\fix01"
py -3.12 -B "$B\run.py" "$B\fix01" run
```
