# RoboData

**面向具身智能 / VLA 团队的全格式零拷贝数据体检仪、可视化掐头去尾剪辑台与 LeRobot v3.0 洗练工作台（原生支持 LeRobot、HDF5、ROS 2 MCAP）。**

[English](README.md) | **中文**

[![CI](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml/badge.svg)](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/robodata-workbench.svg)](https://pypi.org/project/robodata-workbench/)
[![Python 3.10–3.12](https://img.shields.io/badge/python-3.10--3.12-blue.svg)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![在线演示](https://img.shields.io/badge/demo-mahonghao1.github.io%2Frobodata-1677ff.svg)](https://mahonghao1.github.io/robodata/)

`robodata` 专注解决「真机遥操作采完数据 → 开训 VLA 之前」的脏数据清洗痛点：原地零拷贝秒开 **LeRobot v2/v3**、**HuggingFace 仓库**、**ALOHA/Robomimic/自定义 `.hdf5`** 与 **ROS 2 `.mcap`**（原目录 100% 只读零修改），自动执行 **17 项具身遥操作体检**并把烂片排到最前，用剪映式快捷键极速剔除废片、掐头去尾裁掉发呆死区，一键导出干净的标准 **LeRobot v3.0** 训练集。

![RoboData Studio v1.0 单屏导播台](docs/assets/studio-v1.0.0.png)

> **RoboData Studio v1.0** —— 基于 `Tailwind CSS + shadcn/ui + TanStack Query/Virtual + uPlot` 重构：百条数据集首屏 `<800 ms` 零拷贝秒开、切集 `<50 ms` 零白屏、后台常驻线程池 SSE 流式视频深检、60fps 多视角视频与波形联动，并附带清洗前后对比战报卡。

---

## 快速上手

从 PyPI 按需安装（发版 Wheel 已内置编译好的 Studio 前端，无需安装 Node.js）：

```bash
# 1. 全家桶安装：CLI + Studio 网页工作台 + HDF5 / ROS 2 MCAP 支持（推荐）
pip install "robodata-workbench[all]"

# 2. 一键秒开内置 12 条多相机坏片演示集，3 秒体验坏片置顶与快捷键裁剪
robodata open demo

# 3. 零拷贝秒开本地 LeRobot v2/v3 目录、ALOHA/Robomimic .hdf5 或 ROS 2 .mcap
robodata open /path/to/dataset_or_mcap

# 4. 或直接拉取 HuggingFace 数据集进入工作台 / 跑命令行体检
robodata open --hf-repo lerobot/aloha_static_coffee
robodata check --hf-repo lerobot/svla_so101_pickplace --max-episodes 5
```

轻量依赖分层：
- `pip install robodata-workbench` — 极简 CLI 质检核（仅 `numpy`、`pandas`、`pyarrow`、`av`、`requests`、`pillow`）
- `pip install "robodata-workbench[web]"` — CLI + Studio 本地网页工作台
- `pip install "robodata-workbench[formats]"` — 补充纯 Python `h5py` + `mcap` + `mcap-ros2-support`（免装系统 ROS 2）
- `pip install "robodata-workbench[all]"` — 全部功能

`robodata check` CI 退出码：`0` 通过 · `2` 加载失败 · `3` 数据异常 · `4` 检查不完整（加 `--fail-on-incomplete`）· `1` 运行失败（支持 `--format junit|sarif`）。

---

## 17 项具身数据体检与自动裁剪建议（`RULE_VERSION = 1.0.0`）

每条轨迹输出确定性 **0～100 综合质量分**（坏片自动置顶），覆盖 **13 条硬完整性规则**（[docs/RULES.md](docs/RULES.md)）与 **4 项真机遥操作软指标**：

| 类别 | 规则 | 捕获的问题 |
| --- | --- | --- |
| **表格与时钟（8 条）** | `required_fields`, `row_count`, `episode_identity`, `vector_shape`, `numeric_finite`, `frame_index`, `timestamp_monotonic`, `timestamp_interval` | 缺必需列、行数不符、维度异常、`NaN`/`Inf`、帧号断档、时间倒退/重复、`1/fps` 间隔漂移 |
| **真机物理信号（2 条）** | `signal_non_static`, `signal_step_spike` | 编码器卡死/死锁空录、通信错包或触觉/关节单帧孤立毛刺回跳（支持 `--max-step-delta`） |
| **视频完整性（每路 3 条）** | `video_decode`, `video_frame_count`, `video_timestamp_mapping` | 视频损坏/缺失、帧数与 Parquet 不符、PTS 漂移超 `max(1e-5, 0.5 / fps)` 秒 |
| **遥操作软质量与自动裁剪（4 条）** | `head_tail_idle`, `high_action_jerk`, `gripper_chatter`, `camera_blackout_or_freeze` | 首尾静止发呆死区（自动计算 `[suggested_trim_in, suggested_trim_out]`）、高频手抖 Jerk、夹爪反复开合犹豫、机械臂运动期间相机黑屏或 USB 冻帧 |

### 键盘流极速洗片与双模式无损导出

- **审片快捷键**：`↑ / ↓` 或 `W / S` 切集 · `Space` 播停 · `← / →` 逐帧步进 · `1 / 2 / 4` 倍速（`0.5x–4x`）
- **裁剪与决策**：`[` / `]` 设入出点 · `A` 一键采纳首尾死区裁剪 · `K` 保留并跳下一条 · `X` 剔除并跳下一条 · `Ctrl+Z` 撤销
- **源目录 100% 只读 + 统一导出标准 LeRobot v3.0**：
  - **极速逻辑导出（LeRobot 源默认，~0.2s）**：硬链接源 MP4 零重编码损耗，精准收紧 v3.0 起止时间戳与干净 Parquet；
  - **物理瘦身 / 异构统一转码导出**：将 LeRobot、HDF5 或 ROS 2 `.mcap` 的保留与裁剪帧统一封装为干净的 **LeRobot v3.0** 目录，附带 `QUALITY_REPORT.json/.md` 与可复制的 `lerobot-edit-dataset` 命令。

---

## 实测性能与公开集审计

- **Studio 百条性能基准（Windows 11 / Python 3.12）**：Stage 1 首屏零拷贝秒开 **`< 800 ms`**，切集响应 **`< 50 ms`**（0 白屏），100 条后台 SSE 视频深检 **`< 6 s`**。
- **HuggingFace LeRobot v3.0 公开集审计**（**9 个数据集 / 389 条轨迹 / 84,566 帧**，详见 [docs/CASE_STUDY.md](docs/CASE_STUDY.md)）：官方集 306/306 全部通过；在社区灵巧手数据集中精准抓出 **3 条真实单帧触觉毛刺**（`0 → -15 → 0`），全部 329 条机械臂轨迹保持 **0 误报**。

---

## 文档导航

| 文档 | 内容 |
| --- | --- |
| [spec.md](spec.md) | RoboData v1.0 Studio 产品与架构方案定稿 |
| [docs/RULES.md](docs/RULES.md) | 确定性判据公式与容差 |
| [docs/CASE_STUDY.md](docs/CASE_STUDY.md) | HuggingFace 公开 LeRobot v3.0 实测审计报告 |
| [docs/DATA_CONTRACT.md](docs/DATA_CONTRACT.md) | `QUALITY_REPORT.json` / `.md` 交付契约结构 |
| [docs/ADAPTER_CONTRACT.md](docs/ADAPTER_CONTRACT.md) | 数据源适配器接口契约 |
| [docs/CI_INTEGRATION.md](docs/CI_INTEGRATION.md) | CI 退出码、JUnit/SARIF 输出与 GitHub Action 接入 |
| [docs/PROCESS_PLAN.md](docs/PROCESS_PLAN.md) | 无界面 `robodata process --plan` 流水线 |
| [docs/TRAIN_HANDOFF.md](docs/TRAIN_HANDOFF.md) | 训练前独立验包与交接说明 |
| [CHANGELOG.md](CHANGELOG.md) | 版本变更记录（`v0.1.0` → `v1.0.0`） |

## 许可证

MIT — 见 [LICENSE](LICENSE)。
