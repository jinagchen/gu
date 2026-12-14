# 第三方依赖与许可证记录

建立日期：2026 年 11 月 10 日；2026 年 11 月 23 日同步实际运行依赖边界。准确版本见 [依赖锁定](../configs/dependencies.lock.json) 和 [Python 锁定](../evaluation/requirements.lock.txt)。发布前按 Q-09 逐项核对分发许可和离线复现包。

## 项目许可与第三方材料

2026 年 11 月 17 日确定：团队自有软件内容采用 [Apache-2.0](../LICENSE)，原创项目文档采用 [CC-BY-SA-4.0](../LICENSE-docs)，具体范围见 [README](../README.md#8-许可证)。

上述许可不替代第三方依赖自身的许可。使用或分发 DiskANN、其依赖及本地补丁涉及的上游代码时，保留相应原始版权和许可声明；补丁的修改范围见下文。赛题任务书原文、文档中的外部引用和外部数据集也不因收录进本项目而被重新授权。

## 依赖记录

| 依赖 | 固定版本或提交 | 本地许可证来源 |
| --- | --- | --- |
| DiskANN | 0.6.1 / `4c31367b6c3df5395bf8b786299988a5d001ec5a` | MIT；`build/deps/DiskANN/LICENSE` |
| gperftools | `fe85bbdf4cb891a67a8e2109c1c22a33aa958c7e` | BSD 三条款声明；`build/deps/DiskANN/gperftools/COPYING` |
| Tessil robin-map / robin-set | 随上述 DiskANN 提交固定 | MIT；`build/deps/DiskANN/include/tsl/robin_map.h` 等头文件开头 |
| Boost、program_options、unit_test_framework | 1.78.0，vc143 | Boost Software License 1.0；随包头文件声明，NuGet 原包保留在 `build/diskann/packages` |
| Intel MKL static win-x64 | 2022.0.3.171 | Intel Simplified Software License，August 2021；对应包根目录 `license.txt` |
| Intel OpenMP devel / redist win | 2022.0.3.3747 | Intel Simplified Software License，August 2021；两个包根目录各自的 `license.txt` |
| NumPy | 2.2.6 | 安装包 `numpy-2.2.6.dist-info/LICENSE.txt`，含其捆绑组件声明 |
| Matplotlib | 3.10.3 | 安装包 `matplotlib-3.10.3.dist-info/LICENSE` 及随附声明 |
| LangChain Core（可选 Agent 示例） | 1.8.5，传递依赖锁定于 [Agent 示例依赖](../tools/agent/requirements.txt) | MIT，安装包 `langchain_core-1.8.5.dist-info/licenses/LICENSE` |

Python 其余包已全部固定版本；原始 wheel 和安装包中的许可证及捆绑组件声明应随正式发布包一并审查、保留，阶段二不宣称已完成最终分发审查。MSVC、Windows SDK 使用本机既有安装，不纳入项目源码或二进制分发。

上游图构建和检索算法归 DiskANN。团队本次新增的是环境探针、Job Object 启动与计量、同步 `ReadBackend` 验证适配、小数据评测与构建脚本。两处上游修正保存在 [本地补丁](../tools/environment/diskann-0.6.1.patch)：

1. 删除 `use_medoids_data_as_centroids` 中的重复 scratch 借用，避免单线程加载死锁。
2. 将 `SSDQueryScratch` 对单个 `new PQScratch` 的释放改为 `delete`。

上述补丁没有修改上游图构建、邻居选择和搜索算法。比赛驱动用固定的 DiskANN 0.6.1 `build_disk_index` 构建浮点图。团队实现负责格式转换、ID 映射、Engine 检索、内存计量和增量维护。`vector_build` 和 Engine 使用项目自有 FORMAT-1 及存储后端，无需链接 DiskANN、MKL 或 OpenMP。`vector_bench` 使用 Boost.JSON，`vector_service` 使用 Boost.JSON、Asio 和 Beast。

首次运行上游引导脚本需要从 GitHub、NuGet 和 Python 包源下载。若要离线重建 DiskANN，预先保留固定源码及子模块、`build/diskann/packages`、NuGet 工具及对应许可。核心交付包单独提供 Boost 头文件和许可，以及 33 个固定 Python wheel。打包会提取各 wheel 自带的许可与声明，生成带 SHA-256 的清单。完整评测 wheel 可单独加入，公开数据、模型和上游构图可执行文件由评测方按固定版本准备。

2026 年 11 月 28 日的清单修订使用 Codex 辅助修改引擎、补回归和整理文档。发布候选需汇总团队其他批次的使用记录及最终分发包内的许可证。

## 评测数据与模型

| 资源 | 选定版本与用途 | 授权记录 |
| --- | --- | --- |
| [TEXMEX SIFT1M](http://corpus-texmex.irisa.fr/) | 使用原站列出的 `sift.tar.gz`，评测工件记录下载包及解包文件的 SHA-256 | 用于团队公开数据对照。再分发前核对上游条款，仓库提供获取与复现说明 |
| [OpenAssistant/oasst1](https://huggingface.co/datasets/OpenAssistant/oasst1/tree/fdf72ae0827c1cda404aff25b6603abec9e3399b) | `fdf72ae0827c1cda404aff25b6603abec9e3399b`，使用 `2023-04-12_oasst_ready.trees.jsonl.gz` 生成 Agent 对话轨迹 | 上游数据集卡标为 Apache-2.0 |
| [AllenAI WildChat-1M](https://huggingface.co/datasets/allenai/WildChat-1M/tree/f12f35c1a0a6084770f68fa40a6167d36b1984e1) | `f12f35c1a0a6084770f68fa40a6167d36b1984e1`，用于团队 Agent 扩展实验。分片见[快照锁定清单](../tools/benchmark/wildchat-1m.lock.json) | 上游数据库标为 [ODC-BY 1.0](https://opendatacommons.org/licenses/by/1-0/)。原始分片在测试机准备 |
| [BAAI/bge-small-en-v1.5](https://huggingface.co/BAAI/bge-small-en-v1.5/tree/5c38ec7c405ec4b44b94cc5a9bb96e735b38267a) | `5c38ec7c405ec4b44b94cc5a9bb96e735b38267a`，离线编码 384 维文本向量 | 上游模型卡标为 MIT |
