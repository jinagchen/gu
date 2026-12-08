# 2026 年 12 月 8 日 WildChat 4,096 条本机演练

当前 Windows 本机完成一轮 48 MiB 诊断演练。候选为 `74ae6650b2db00f5f245371d52c158006c24b9d7`。复用从 `704ce65b7b93675afa783216fe7afd39c35ae4ed` 构建的 x64 Release 程序。两提交的差异限于文档和 `.gitattributes`，三个程序和 DiskANN 二进制的 SHA-256 与先前的构建记录一致。在线和恢复各使用 48 MiB Windows Job 提交限额，构图和转换使用各自的 1024 MiB Job。

14 个锁定的 WildChat Parquet 分片均通过 SHA-256 校验，共 3.129 GiB。原版 `--inventory-only` 在 35 分钟内从 837,987 行原始记录中选到目标数量，包含 500,000 条初始、2,048 条查询和 2,048 条写入。实际用锁定的 BGE 模型编码 4,352 条 384 维向量，耗时 18 分 48 秒。初始 4,096 条、查询 128 条、写入 128 条分别来自 447、15、15 个互不重叠的会话。初始向量载荷为 6 MiB，子集全部文件共 6.70 MiB。Windows 首次盘点因 Python 缺少 `tzdata` 中断，在独立编码依赖目录中补入 `tzdata==2026.6` 后使用原版入口完成。[输入清单](dataset.json) · [语料盘点](inventory-selection.json) · [来源校验](source-provenance.json)

| 检查项 | 本轮实测 |
| --- | --- |
| 首建 | DiskANN `0.6.1+4c31367` 构图，转换并发布 4,096 节点索引 |
| 查询 | 512/512 成功，其中 393 次在 16 秒测量窗口内完成 |
| 独立 Recall@10 | 100%，对 74 个查询快照按成功写入收据做 float64 精确扫描，512 次查询均命中精确 Top-10 |
| 写入 | 64/64 次插入、64/64 次更新成功。确认序号 1–128 连续，维护失败 0 |
| 重启 | 核对 128/128 个最新向量和版本，恢复到序号 128，续写取得 129 |
| Windows Job 提交峰值 | 构图 121.69 MiB，转换 3.09 MiB，在线 17.04 MiB，恢复 5.15 MiB |
| 耗时 | 整轮 38.45 秒，构图 8.66 秒，转换 0.20 秒，在线进程 20.48 秒，恢复进程 0.109 秒。重启打开索引 31.66 毫秒 |
| 磁盘逻辑用量 | 运行目录采样峰值 47.20 MiB，结束后 47.20 MiB。已发布索引子树采样峰值 16.91 MiB，结束后 16.65 MiB |

本轮使用固定种子 `20261128`、8 个 worker、40 op/s、80:20 读写、8 秒切换热点。测量窗口内完成 24.56 QPS，尾部排空用时 4.40 秒，读写端到端 P99 分别为 4.46 秒和 3.15 秒。这是一轮短时正确性演练，采用固定诊断限额。[运行结果](competition.json) · [证据复核](verification.json) · [恢复日志](recover.log)

复跑时，`$repo` 指向对应候选检出，`$python` 指向本机评测环境，`$dataset` 指向已有子集，`$bin` 和 `$diskann` 指向已核验的 Release 程序目录及 DiskANN 程序，`$output` 使用新目录。

```powershell
& $python "$repo/tools/benchmark/run-competition.py" `
  --run $output --run-id wildchat4096-48mib --dataset $dataset `
  --build-type Release --binaries $bin --diskann $diskann `
  --fixture-mib 48 --build-mib 1024 --duration-ms 16000 --rate 40 `
  --read-percent 80 --hotspot-seconds 8 --workers 8 --seed 20261128
```

本机批次目录 `D:/recallflow-wildchat-20261208/wildchat4096-48mib-local-001` 保留实际调用参数、机器与二进制核验、构图日志、可复核的原始分数、独立真值、完整收据和原始索引。[归档文件校验](sha256.json)
