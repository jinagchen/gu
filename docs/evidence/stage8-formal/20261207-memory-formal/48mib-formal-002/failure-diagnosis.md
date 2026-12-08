# 48 MiB 正式第 2 轮未达标诊断

本轮 1,800 秒正常结束，独立评分通过，同限恢复核对 3,597 个最新 ID 并续写至 3601。全部原性能门槛通过。按本批预先登记的零维护失败条件判为未通过，原因是一次 `Cannot move the merged segment into place`。

- `samples.jsonl` 中首次观测到维护失败计数由 0 变为 1 的时间为 671.9788522 秒，上一采样为 671.8709966 秒。此时完成 14 次检查点、10 次合并，5 个活动磁盘段，检查点序列 1344。
- 测量结束共完成 32 次合并，维护失败仍为 1。结束积压 26,880 B，采样峰值 53,760 B。恢复成功，说明本轮该错误后仍能继续运行并验证写入。
- `src/engine/engine.cpp:1183–1186` 在将合并暂存目录移入正式段目录时调用 `SegmentRename()`，使用 `MOVEFILE_WRITE_THROUGH`。失败后保存 `GetLastError()` 到 `Error` 并清理暂存目录，尚未发布合并代次。`RecordMaintenanceFailure()` 在 626–630 行仅累计次数并保存错误消息，未把 Win32 错误码写入最终维护统计。
- 现有证据定位为目录移动失败。具体 Win32 原因缺失，无法证实是共享冲突、访问拒绝还是其他文件系统错误。并行磁盘量级采样通过 `os.walk` 枚举运行目录，应纳入后续复现时的观察范围。

本批原始配置和候选保持固定，后续独立跑次沿用相同登记门槛。原始证据在 `D:/recallflow-sift-formal-20261207/memory-batch-01/48mib-formal-002/`，包括 `samples.jsonl`、`summary.json`、`formal-gates.json` 与 `recover.log`。