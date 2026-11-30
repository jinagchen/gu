# 第八阶段真实数据验收

2026 年 11 月 30 日，使用已合并第 8 分支的 `main` 提交 `a378b1ff01a831b9a8ba191270f4000f1d1f8951`。按用户要求，本轮测试已停止，第八阶段正式验收待完成。合成矩阵、历史真实数据和本轮运行的提交与配置均已保留。[B 侧合成矩阵](stage8-b-completion.md) · [11 月 29 日真实数据补验](stages-1-7-acceptance-2026-11-29.md) · [验收矩阵](acceptance-matrix.md)

| 验收组 | 当前证据 | 后续判定所需证据 |
| --- | --- | --- |
| SIFT1M 静态 | 历史 73 MiB 档完成 60 秒预热、300 秒测量和 3,000 条查询。Recall@10 为 0.97350。完整 10,000 条公开查询的精确距离排名已独立核对 | 合并版本的 48、97 MiB 静态窗口及正式重复 |
| SIFT1M 动态 | 历史三档短时混合已独立计分并同限恢复。本轮 73 MiB 测量中止，原始日志已清理 | 73 MiB 三次正式重复逐次通过召回、预登记性能和同限恢复，再扩展两侧限额及读写配置 |
| Agent 对话 | 锁定 OASST1 和 BGE 的 1、2、3 MiB 比例限额测试均未进入计时。48 MiB 诊断组独立 Recall@10 为 0.990625，同限恢复与续写成功 | 在原比例上限和约定真实数据下完成计时、独立计分与同限恢复 |
| 消融和过载 | 11 月 29 日已完成全量 SIFT1M 短时对照，含读后端、CLOCK、预取、维护策略和投递速率 | 同条件重复、后台读配额对照、并发阶梯和稳态过载边界 |
| 成员复现 | 本机已做离线重建和客户端演示。复现命令见下文 | 另一位成员在独立 Windows 环境完成代表性跑次并登记复核 |

## SIFT1M 正式动态主组

本轮从 `D:/recallflow-stage8-formal-20261130/` 运行，生成的原始工件已移至回收站。环境为 Windows 11 26200 x64、Core i7-14650HX、24 个逻辑处理器、16,944,848,896 B 物理内存、NTFS 数据卷。使用 LF 检出、Visual Studio 2022 x64 Release、MSVC 19.43、Windows SDK 10.0.22621.0、Boost 1.78、Python 3.12.10 和 NumPy 2.2.6。

初始载荷为 1,000,000 条 128 维 float32 向量，共 512,000,000 B。沿用前一日核验的镜像压缩档，SHA-256 为 `92f1270c5e3a0cb46b89983e72b0511e4df065c31a9fa0276d8c9b1fca5bc81a`。实际限额由初始载荷的 15% 向下取整到 73 MiB（76,546,048 B）。8 个 worker，80:20，10 操作/秒，固定种子 20261128。读路径采用 IOCP、CLOCK、4 块预取和 64 个候选，固定每 96 条检查点，增量段阈值 4。首建使用 DiskANN 0.6.1 构图和 FORMAT-1 转换，独立 Job 计量。

性能线沿用 11 月 29 日原登记文件。查询至少 7.6 QPS，读写 P99 分别至多 750 和 400 ms，逻辑写放大至多 128 倍，拒绝率至多 1%，采样待写请求至多 16，排空至多 2,000 ms，采样合并积压至多 71,680 B。完整动态轮次还需达到 Recall@10 ≥ 0.85，30 分钟内至少完成三次合并，且观察到确认写入与查询调用区间重叠。恢复 Job 使用相同的 73 MiB 限额，逐个核对成功写入的最新版本并验证下一序号。[预登记原件](evidence/stage8-formal/sift1m-15-thresholds.json)

| 跑次 | 状态 | 证据 |
| --- | --- | --- |
| `sift1m-15-formal-1` | 首建失败 | DiskANN 在 3 GiB 首建 Job 中退出，退出码 `0xC0000005`。Job 报告的提交峰值为 3,302,236,160 B。在线进程未启动 |
| `sift1m-15-formal-retry-1` | 按要求中止，验收未完成 | 使用 4 GiB 独立首建限额完成构图和转换，用时分别为 88.453 s 和 13.344 s。在线进程在 73 MiB 限额下运行约 350 秒后停止。本轮未计分，未进入恢复环节 |

历史中断跑次 `sift1m-15-compaction-formal-1` 保留在 `D:/recallflow-acceptance-98c2ecb177/`。仅完整的 JSONL 前缀就包含 12,559 条成功查询和 3,137 条成功写入，队列尾延迟在第 18、19 分钟显著升高。缺少 C++ 最终计数、Job 结束记录和独立判定，归为未完成。

## Agent 比例限额

固定数据有 11,153 条初始向量，每条为 384 维 float32，合计 17,131,008 B。Job 启动器以 MiB 为单位，三档依次为 1、2、3 MiB。独立的裸启动探针从 3 MiB 档才成功，裸启动提交峰值为 2,695,168 B。3 MiB 档的实际负载报 `bad allocation`。基准还需要 4 MiB 固定工作区预算。原始工件为历史目录中的 `agent-launch-{1,2,3}.json`、`agent-{10,15,20}/online-job.json` 和 `online.log`。

复核了固定 OASST1 压缩档与 `message-map.jsonl`。整份数据共有 10,364 棵树和 88,838 条消息，其中 41,305 条为英语。即使取每棵树英语消息最多的一条路径，并把查询、更新和所有过滤项都计入初始库，上限也只有 15,292 条。其 10% 理论上限约 2.24 MiB，仍低于裸启动提交峰值。修改该语料的切分无法解决 10% 档。48 MiB 诊断组的同限恢复核对了 24 个最新 ID，并续写到序号 25。残留问题的判定仍为比例限额失败。[原数据、模型版本及获取方式](third-party.md#评测数据与模型)

## 交叉复现

在 ASCII 路径检出上面的提交，配置 x64 Release 并按项目入口运行 CTest。正式运行时另备 DiskANN 0.6.1 的 `build_disk_index.exe`、已安装评测依赖的 Python、四份 SIFT1M 源文件和原始压缩档。将下列路径替换为本机路径，使用新的输出目录。三个重复在同一台机器依次运行，计时期间避免同机编译、构图和其他基准。

```powershell
$repo = 'D:/recallflow-stage8/source'
$binaries = 'D:/recallflow-stage8/build/Release'
$diskann = 'D:/diskann/x64/Release/build_disk_index.exe'
$python = 'D:/recallflow-stage8/venv/Scripts/python.exe'
$work = 'D:/recallflow-stage8/results'
$registration = 'D:/recallflow-stage8/sift1m-15-thresholds.json'
& $python "$repo/tools/benchmark/prepare-data.py" sift1m `
  --source 'D:/datasets/sift' --archive 'D:/datasets/sift.tar.gz' --output "$work/data"
if ($LASTEXITCODE -ne 0) { throw 'SIFT1M preparation failed' }

foreach ($repeat in 1..3) {
    $id = "sift1m-15-formal-retry-$repeat"
    & $python "$repo/tools/benchmark/run-competition.py" `
      --run "$work/$id" --run-id $id --dataset "$work/data" `
      --binaries $binaries --diskann $diskann --percent 15 --workers 8 `
      --read-percent 80 --rate 10 --duration-ms 1800000 --seed 20261128 `
      --backend windows_iocp --prefetch 4 --candidates 64 --fixed-checkpoint `
      --checkpoint-rows 96 --segment-budget 4 --build-mib 4096 --build-threads 6 `
      --formal --registration $registration
    if ($LASTEXITCODE -ne 0) { throw "Formal run failed: $id" }
}
```

使用预登记文件原件填入 `$registration`。每轮保留运行配置、轨迹、Job、原始查询和写入记录、收据、资源采样、独立真值、`competition.json` 和进程退出码。已有答案时可从相同提交用 `python -m evaluation.check --run <目录> --packed` 复核。成员复验应交回提交号、环境、工件清单及判定，失败和中止的跑次一并保留。[开发环境与 CTest 命令](../README.md#开发环境) · [实施与验收方案](implementation-plan-2026-11-28.md#4-实验矩阵与判定)
