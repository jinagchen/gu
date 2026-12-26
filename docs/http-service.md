# RecallFlow-HTTP/1

`vector_service.exe <index-directory> <port|0> [workers=4] [queue=16]` 在打开可写 Engine 后打印 `http://127.0.0.1:<port>`。端口 `0` 由 Windows 分配。服务独占该索引的写打开，应用可同时派发多个独立调用。

| 方法与路径 | JSON 请求 | HTTP 200 响应字段 |
| --- | --- | --- |
| `GET /v1/ready` | 无请求体 | `status`、`protocol` |
| `GET /v1/stats` | 无请求体 | `status`、`published_sequence`、`checkpoint_sequence`、`delta_records`、`compactions_completed`、`maintenance_failures` |
| `POST /v1/search` | `vector`、可选整数 `k` | `status`、`snapshot_sequence`、`view_generation`、`engine_elapsed_ns`、`neighbors`（每项含 `id`、`version`、`squared_distance`） |
| `POST /v1/get` | `id` | `status`、`id`、`version`、`snapshot_sequence`、`vector` |
| `POST /v1/insert` | `id`、`vector` | `status`、`id`、`sequence` |
| `POST /v1/upsert` | `id`、`vector` | `status`、`id`、`sequence` |
| `POST /v1/shutdown` | 字面值 `{}`，请求头 `X-RecallFlow-Stop-Token` 需匹配服务启动时的 `RECALLFLOW_STOP_TOKEN` | `status`、`state=draining` |

ID 为正十进制 uint64 字符串。版本、快照序号、代次和纳秒耗时也以十进制字符串返回。向量必须与索引维度相同，坐标为有限 float32。插入要求 ID 尚不存在，更新可覆盖或创建。写入收据在 WAL 刷盘和版本发布后返回。客户端收到收据后新发起的点读可以核对向量和版本。

使用 HTTP/1.1 和服务打印的 `Host`，POST 需要一个值为 `application/json` 的 `Content-Type`。请求不带 `Origin` 或 `Expect`，请求体与请求头上限分别是 256 KiB 和 8 KiB，每连接处理一个请求。`workers` 可取 1–32，`queue` 可取 0–128。服务最多接纳两者之和的在途连接。满额时一次只处理一个 503 拒绝响应，该拒绝处理结束前到达的额外连接会直接关闭。

失败响应含 `status=error`、`code`、`message`、`write_effect`、`attempted_sequence`。常见 HTTP 状态包括 400（请求非法）、404（未找到）、409（重复插入）、413（请求体过大）、431（请求头过大）、503（过载或需要恢复）、504（引擎期限耗尽）、500（引擎内部错误）。准入拒绝的 `write_effect` 为 `none`。若响应丢失或返回 `may_have_applied`，应先核对实际版本和序号再决定是否重试。正常停止会关闭监听并处理已接纳的请求，随后关闭 Engine。

后台维护与前台共用 96 MiB 总预算，包含 8 MiB delta 和 64 MiB 工作区，单次维护最多申请 56 MiB 工作区。每积累 1,024 条写入（若容量更小则以容量为准）触发检查点；低于阈值的尾部保留在 WAL。合并保留初始基段，优先合并较小的增量段。维护受 16 个磁盘段、构图工作量及暂存后至少 40 GiB 可用磁盘空间等约束。若写入快于维护，可能暂时收到 `503 resource_exhausted`，仅对 `write_effect=none` 有界退避重试。

`stats` 数值均为十进制字符串。`delta_records` 为已发布序号减去检查点序号，重复写同一 ID 也计数；合并和维护失败次数从本次启动起累计。若检查点长期未推进且失败次数增长，请检查索引所在卷的可用空间和资源限制，重启本身不会清空未落段记录。

运行示例见 [README](../README.md#55-常驻服务)。HTTP 端到端计时包含客户端、网络栈和排队费用，搜索结果中的 `engine_elapsed_ns` 单列引擎时间。
