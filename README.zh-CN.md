# RoboData

**面向具身智能 / VLA 团队的全格式零拷贝数据体检仪、可视化掐头去尾剪辑台与 LeRobot v3.0 洗练工作台（原生支持 LeRobot、HDF5、ROS 2 MCAP）。**

[English](README.md) | **中文**

[![CI](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml/badge.svg)](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/robodata-workbench.svg)](https://pypi.org/project/robodata-workbench/)
[![Python 3.10–3.12](https://img.shields.io/badge/python-3.10--3.12-blue.svg)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![在线演示](https://img.shields.io/badge/demo-mahonghao1.github.io%2Frobodata-1677ff.svg)](https://mahonghao1.github.io/robodata/)

`robodata` 专注解决「真机遥操作采完数据 → 开训 VLA 之前」的脏数据清洗痛点：原地零拷贝秒开 **LeRobot v2/v3**、**HuggingFace 仓库**、**ALOHA/Robomimic/自定义 `.hdf5`** 与 **ROS 2 `.mcap`**（原目录 100% 只读零修改），自动执行 **17 项具身遥操作体检**并把烂片排到最前，用剪映式快捷键极速剔除废片、掐头去尾裁掉发呆死区，一键导出干净的标准 **LeRobot v3.0** 训练集。

![RoboData Studio v1.3.1 真实 SO-101 机械臂 10 秒全流程录屏演示](docs/assets/studio-demo-v13.gif)

> **RoboData Studio v1.3.1** —— 内置 **2.16 MB 开源真实 SO-101 双相机机械臂演示集**（源自 `lerobot/svla_so101_pickplace`，Apache-2.0，离线秒开）；支持原生相机比例自适应平铺（`4:3 / 16:9 / 3:4` 零黑边、单路一键放大）与全站 **`0.5x–5x`** 播放倍速；默认清爽科技蓝灰 **4 步极简流水线**（导入对齐 → 体检洗片 → 任务指令与子任务切段 → 终检导出，适配 16:9 宽屏与 9:16 竖屏），右上角一键切换**专业模式**（完整 uPlot 多轨波形与快捷键）。**Windows / macOS Apple Silicon / Ubuntu（含无头 SSH）三端全绿**，支持 **17 项质检实时看板与分数柱状图**、可视化目录浏览、PyAV 视频兜底解码、**多批次安全合并（`robodata merge`）**、**可打印 HTML 体检报告**与重算完整 `meta/stats.json` 的标准 LeRobot v3.0 导出。

---

## 快速上手

从 PyPI 按需安装（发版 Wheel 已内置编译好的 Studio 前端，无需安装 Node.js）：

```bash
# 1. 全家桶安装：CLI + Studio 网页工作台 + HDF5 / ROS 2 MCAP 支持（推荐）
pip install "robodata-workbench[all]"

# 2. 一键秒开内置开源真实 SO-101 双相机演示集（离线 2.16 MB），10 秒体验体检、5x 速览与一键洗片
robodata open demo

# 3. 零拷贝秒开本地 LeRobot v2/v3 目录、ALOHA/Robomimic .hdf5 或 ROS 2 .mcap
robodata open /path/to/dataset_or_mcap

# 4. 多天 / 多机 LeRobot 数据安全合并（带相机名重映射，根治 FrameTimestampError #5576/#3177）
robodata merge ./day1_am ./day2_pm -o ./merged_v3 \
  --camera-remap 1:observation.images.cam_top=observation.images.cam_high \
  --min-frames 16 --val-ratio 0.1

# 5. 或直接拉取 HuggingFace 数据集进入工作台 / 跑命令行体检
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

### 键盘流极速洗片、切子任务与多批次安全合并

- **审片快捷键**：`↑ / ↓` 或 `W / S` 切集 · `Space` 播停 · `← / →` 逐帧步进 · `1 / 2 / 4 / 5` 倍速（`0.5x–5x`）
- **裁剪、改指令与切子任务**：`[` / `]` 设入出点 · `A` 一键采纳首尾死区裁剪 · **`C` 键在当前播放头一刀切分子任务** · 行内与批量查找替换任务指令 · `K` 保留 · `X` 剔除 · `Ctrl+Z` 撤销
- **多批次安全合并（`robodata merge` 与 Studio「合并批次」弹窗）**：支持跨源相机名映射对齐（如 `cam_top → cam_high`），严格拦截 FPS / 关节维度不一致；默认 **`safe_sharded` 独立分片硬链接零拼接** 从根上消灭异构 `time_base` 与 `FrameTimestampError`（#5576 / #3177），也可选 `reencode_h264` 统一编码与分辨率。
- **零崩溃开训导出（原目录 100% 只读）**：
  - 自动重算完整 **`meta/stats.json`**（含 `q01/q99` 与相机 RGB 统计）并标红**零方差常量通道防 NaN**；支持 **`min_frames` 防 `chunk_size` 崩溃保护**、可选 `train/val` 切分、子任务双模式导出（拆成独立子轨迹 / 长程按帧 `task_index`），并自动校验导出视频时间戳容差。
  - 支持 **极速逻辑导出（~0.2s 硬链接零重编码）** 与 **物理瘦身 / HDF5 / MCAP 统一转码导出标准 LeRobot v3.0**。

---

## 硬核实证：闭环策略训练消融实验 & 9 个公开集 17 项审计

### 1. PushT 闭环扩散策略清洗消融实验（[docs/ABLATION_PUSHT.md](docs/ABLATION_PUSHT.md)）

在 HuggingFace 官方 `lerobot/pusht` 注入真实数采故障（27.2% 死锁/单帧毛刺/高频抖动/黑屏脏轨迹 + 70 条首尾发呆死区），在**完全不给任何真值标签**的前提下，用 **RoboData Studio v1.0.1 两键自动洗片**（`剔除 <80 分` + `全集掐头去尾`，耗时 **6.81 秒**，坏片捕获 **Precision 98.1% / Recall 92.9% / F1 95.4%**）。三组数据用**完全相同的 Visual DDIM Diffusion Policy、随机种子与 RTX 3060 5,000 步算力预算**训练，在 **50 个固定 `gym-pusht/PushT-v0` 闭环仿真种子**上实测：

| 实验组 | 训练轨迹 / 帧数 | 50-Seed 闭环成功率 | 平均峰值覆盖率 | 评估动作抖动 Jerk |
| --- | ---: | ---: | ---: | ---: |
| **Arm A — 未清洗脏遥操作数据** | 206 / 28,730 | 0.0% | 12.5% | 15.27 px/s² |
| **Arm B — RoboData Studio 两键自动清洗** | 153 / 19,484 | **14.0%（+14.0 pp）** | **58.8%（+46.3 pp，提升 4.7×）** | **6.72 px/s²（-56%）** |
| **Arm C — Clean `lerobot/pusht` 基准上限** | 206 / 25,650 | 10.0% | 57.1% | 7.07 px/s² |

![PushT 闭环清洗消融实验对比图](docs/assets/ablation-pusht-chart.png)

<details>
<summary>展开查看同种子（Seed #1039）闭环仿真对比动图：Arm A 未清洗 vs Arm B RoboData 自动清洗</summary>

![Arm A 未清洗 vs Arm B RoboData 自动清洗同种子对比](docs/assets/ablation-pusht-rollout.gif)

</details>

### 2. 9 个公开 HuggingFace LeRobot v3.0 数据集 17 项实测（[docs/PUBLIC_STUDIO_AUDIT.md](docs/PUBLIC_STUDIO_AUDIT.md)）

- **389 条轨迹 / 84,566 帧**全量体检：全部 9 个公开集 Stage 1 零拷贝秒开耗时均 **`< 500 ms`**（最大 `478 ms`）。
- **首尾静止死区普遍浪费算力**：**83/389 条轨迹（21.3%）**存在显著首尾发呆帧——其中官方 `lerobot/svla_so101_pickplace` 可无损裁掉 **13.8%（1,650 帧）**，社区 `Lemon139143/so101-task001` 高达 **47.6%**。
- **真实坏片自动浮出**：后台 Stage 2 深检在 `geonmin-kim/rebot-5shot-train-noaruco` 检出 **3 条相机黑屏/冻帧轨迹**，并在 `TAPTIC` / `NOHAPTIC` 灵巧手数据集中检出单帧触觉毛刺与夹爪抽搐（历史硬门禁详报见 [docs/CASE_STUDY.md](docs/CASE_STUDY.md)）。

---

## 文档导航

| 文档 | 内容 |
| --- | --- |
| [spec.md](spec.md) | RoboData v1.0 Studio 产品与架构方案定稿 |
| [docs/RULES.md](docs/RULES.md) | 确定性判据公式与容差 |
| [docs/ABLATION_PUSHT.md](docs/ABLATION_PUSHT.md) | PushT 扩散策略闭环清洗消融实验报告（RTX 3060，50-seed） |
| [docs/PUBLIC_STUDIO_AUDIT.md](docs/PUBLIC_STUDIO_AUDIT.md) | Studio v1.0.1 对 9 个公开 HuggingFace LeRobot v3.0 集的 17 项实测审计 |
| [docs/CASE_STUDY.md](docs/CASE_STUDY.md) | 命令行硬门禁公开集实测报告（`RULE_VERSION 0.4.0`） |
| [docs/DATA_CONTRACT.md](docs/DATA_CONTRACT.md) | `QUALITY_REPORT.json` / `.md` 交付契约结构 |
| [docs/ADAPTER_CONTRACT.md](docs/ADAPTER_CONTRACT.md) | 数据源适配器接口契约 |
| [docs/CI_INTEGRATION.md](docs/CI_INTEGRATION.md) | CI 退出码、JUnit/SARIF 输出与 GitHub Action 接入 |
| [docs/PROCESS_PLAN.md](docs/PROCESS_PLAN.md) | 无界面 `robodata process --plan` 流水线 |
| [docs/TRAIN_HANDOFF.md](docs/TRAIN_HANDOFF.md) | 训练前独立验包与交接说明 |
| [CHANGELOG.md](CHANGELOG.md) | 版本变更记录（`v0.1.0` → `v1.0.0`） |

## 许可证

MIT — 见 [LICENSE](LICENSE)。
