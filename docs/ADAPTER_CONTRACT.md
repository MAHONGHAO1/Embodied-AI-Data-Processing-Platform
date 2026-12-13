# 数据源探测与格式适配契约（v2.4.0）

本文档说明 RoboData `v2.4.0` 中“支持一种机器人数据格式”的确切工程边界：包括 **Studio / `robodata check` 的零拷贝六格式原生直读层**，以及 **`robodata adapters` 的可测试数据源探测契约（Contract v1.0）**。所有源数据读取均严格只读，**零强制拷贝**，不改动用户原始数据目录中的任何字节。

- 契约版本：`1.0`（`ADAPTER_CONTRACT_VERSION = "1.0"`）
- 零拷贝多格式直读实现：`robodata/studio/formats.py`（含 `hdf5_loader.py`、`hdf5_per_frame.py`、`mcap_loader.py`、`ros1_bag_loader.py`、`rlds_loader.py`）
- 适配器契约与注册表：`robodata/adapters/contract.py`、`robodata/adapters/registry.py`、`robodata/adapters/schema/adapter.schema.json`
- CLI 入口：`robodata adapters list|detect|inspect`、`robodata check`、`robodata open`、`robodata doctor`

> 兼容性原则：**声明支持的格式与版本均有回归测试覆盖；无法识别或结构损坏的输入明确报出原因并拒绝，绝不静默猜测或伪造字段。**

---

## 1. 六种原生零拷贝支持格式（`v2.4.0`）

`robodata open`、`robodata check` 与 Studio 网页工作台通过 `detect_local_format()` 和按需 `FrameProvider` 原生识别并原地检查以下 **6 种主流具身智能数据格式**（无需安装 ROS 1/2 或 TensorFlow 运行时）：

| 格式类别 | 识别特征 | 原生能力（Studio & `robodata check`） | 依赖要求 |
| --- | --- | --- | --- |
| **LeRobot v3.0** | `meta/info.json`（`codebase_version: "v3.0"`）+ 分片 Parquet + MP4 | 毫秒级列式直读、23 项物理/视觉质检、非破坏配方清洗、~0.2s 硬链接零拷贝导出、多批次安全合并 | 核心依赖即可 |
| **LeRobot v2.0 / v2.1** | `meta/info.json`（`v2.0` / `v2.1`）+ `episodes.jsonl` / `episodes_stats.jsonl` + 逐条 Parquet/MP4 | 原地零拷贝打开与完整质检，支持一键物理导出升级为标准 LeRobot v3.0 | 核心依赖即可 |
| **HDF5（单条 / 多条 / 逐帧目录）** | `.hdf5` / `.h5`（ALOHA 单集、`robomimic` `data/demo_*` 多集、或数字子目录逐帧 `.hdf5`） | 自动嗅探 `qpos` / `action` / 多路相机数据集树，支持映射向导缓存与并行转码导出 LeRobot v3.0 | `h5py`（包含于 `[formats]` / `[all]`） |
| **ROS 2 MCAP** | `.mcap` 单文件或包含多个 `.mcap` 的采集目录 | 纯 Python CDR 反序列化 `JointState`、`CompressedImage`、裸 `Image`、`PoseStamped` 与浮点数组，自动按高频相机时间轴最近邻对齐并支持质检与导出 | `mcap` + `mcap-ros2-support`（包含于 `[formats]` / `[all]`） |
| **ROS 1 Bag** | `#ROSBAG V2.0` `.bag` 单文件或目录（支持 `none` 与 `bz2` chunk 压缩） | 纯 Python 解析连接头与消息块（零 `rosbag` / `rospy` 依赖），支持多话题预览、质检与导出 LeRobot v3.0 | 核心依赖即可 |
| **RLDS / OXE TFRecord** | `dataset_info.json` + 分片 `.tfrecord` / `.tfrecord.gz` | 纯 Python Protobuf wire-format 流式解析 `steps/*` 嵌套特征与图像帧（零 TensorFlow 依赖），支持质检与导出 LeRobot v3.0 | 核心依赖即可 |

---

## 2. `robodata adapters` 契约接口（Contract v1.0）

除 Studio 多格式直读引擎外，`robodata/adapters/` 提供标准化的 `SourceAdapter` 探测与预检注册表，供 CLI 脚本、第三方插件（通过 `robodata.adapters` Python entry point）和 `robodata doctor` 进行确定性格式核验。

### 契约方法职责

| 阶段 | 方法 | 职责 | 红线约束 |
| --- | --- | --- | --- |
| **探测** | `detect(path, test_label=...)` | 判断输入是否匹配本适配器，返回 `supported`、置信度、`detected_version` 与拒绝原因 | 绝不抛未捕获异常、不复制、不下载、不改动源目录 |
| **结构预检** | `preflight(path, test_label=...)` | 快速读取元数据摘要（Episode 数、总帧数、相机列表、检测版本与提示） | 不修改源数据，不做重型全量转码 |
| **描述符校验** | `descriptor` (`AdapterDescriptor`) | 声明 `adapter_id`、`source_kind`、`input_kind`（`file` / `directory`）及 `supported_versions` | `adapter_id` 必须与 `source_kind` 严格一致，符合 `adapter.schema.json` |

### `detect` 返回结果口径

`robodata adapters detect --input <路径>` 会遍历全部已注册适配器并按匹配度排序输出：

- **`supported=true`**：结构与声明版本匹配，可继续调用 `robodata adapters inspect --input <路径>` 输出结构预检摘要；
- **`supported=true` + `inspection_only=true`**：支持结构探测与只读预检摘要；
- **`supported=false` + `detected_version`**：识别出格式家族但版本或来源约束不满足，明确给出原因；
- **`supported=false` + `unsupported_reason`**：未发现对应格式特征，逐个列出不匹配原因，不盲猜。

### 已注册内置契约适配器（`robodata adapters list`）

| `adapter_id` | `input_kind` | 声明 `supported_versions` | 说明 |
| --- | --- | --- | --- |
| `aloha` | `directory` | `lerobot-v3.0-aloha-coffee-pinned` | 固定来源 ALOHA 双臂 LeRobot v3.0 样本探测与预检 |
| `hdf5` | `file` | `robomimic-hdf5-pinned`、`hdf5-test-copy` | `robomimic` 多轨迹 `.hdf5` 文件（故障测试副本需显式传 `--test-label`） |
| `lerobot_v21` | `directory` | `lerobot-v2.1-generic` | 通用 LeRobot v2.1 本地数据目录（校验 `meta/info.json` 与 `episodes_stats.jsonl`） |
| `matching_cable` | `directory` | `matching_cable_frames_v1` | 逐帧 `.hdf5` Episode 子目录结构（`<root>/<episode_idx>/<frame>.hdf5`） |
| `mcap` | `file` | `mcap-inspection-v0` | 本地 ROS 2 `.mcap` 文件话题、消息类型、计数与时间跨度预检 |
| `so100` | `directory` | `lerobot-v3.0-so100-pinned`、`lerobot-v3.0-so100-test-copy` | 固定来源 SO-100 真机 LeRobot v3.0 样本探测与预检 |

> **提示**：`robodata adapters` 用于按契约精确核验特定适配器与固定测试资产；日常对任意本地数据集做全量 23 项规则体检或可视化清洗时，直接使用 `robodata check --data-root <路径>` 或 `robodata open <路径>` 即可自动识别全部 6 种格式。

---

## 3. 扩展第三方适配器步骤

1. 实现 `robodata.adapters.contract.SourceAdapter` 接口，确保 `descriptor.adapter_id == descriptor.source_kind`。
2. 在第三方包的 `pyproject.toml` 中声明 `[project.entry-points."robodata.adapters"]`，或在内置模块中注册到 `robodata/adapters/registry.py` 的 `_BUILTIN_MODULES`。
3. 补齐三类契约测试（正样本 `detect + preflight`、缺字段坏样本拒绝、未知版本明确拒绝），无需修改核心质检或 Studio 代码。

## 4. 常用核验命令

```bash
uv run --locked --extra all robodata adapters list
uv run --locked --extra all robodata adapters detect --input <本地文件或目录>
uv run --locked --extra all robodata adapters inspect --input <本地文件或目录>
uv run --locked --extra all robodata doctor
uv run --locked --extra all python -m pytest tests/test_adapters.py -q
```

相关文档：[验收判据](RULES.md)、[数据契约](DATA_CONTRACT.md)、[CI 集成指南](CI_INTEGRATION.md)。
