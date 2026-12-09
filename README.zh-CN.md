# RoboData

面向具身智能与 VLA 团队的本地零拷贝数据质检、裁剪与 LeRobot v3.0 导出工具。

[English](README.md) | **中文**

[![CI](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml/badge.svg)](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/robodata-workbench.svg)](https://pypi.org/project/robodata-workbench/)
[![Python 3.10–3.12](https://img.shields.io/badge/python-3.10--3.12-blue.svg)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![在线演示](https://img.shields.io/badge/demo-mahonghao1.github.io%2Frobodata-1677ff.svg)](https://mahonghao1.github.io/robodata/)

![RoboData Studio 真实 SO-101 10 秒工作流](docs/assets/studio-demo-v13.gif)

RoboData 位于遥操作数采与策略训练之间：本地只读打开 **LeRobot v2/v3**、**HuggingFace 仓库**、**HDF5**、**RLDS（Open X-Embodiment `.tfrecord`）**、**ROS 2 `.mcap`** 与 **ROS 1 `.bag`**，自动执行 **17 项质检 + 第 3 层任务成败语义初筛**，提供最高 `5x` 多相机同步审片与无损挽救裁剪，并导出重算完统计信息的标准 **LeRobot v3.0** 数据集。

```text
  数采 (LeRobot / HDF5 / RLDS / MCAP / ROS1 .bag) ──▶ RoboData (质检 · 无损挽救 · 裁剪 · 切段 · 合并) ──▶ 训练 (LeRobot / OpenPI / ACT / Diffusion)
```

---

## 核心能力

- **六大主流格式本地只读秒开**：原地打开 LeRobot v2/v3 目录、HuggingFace 仓库、单集或逐帧 `.hdf5` 大目录、纯 Python 解析的 **RLDS（`.tfrecord` / `.tfrecord.gz`，免装 TensorFlow）**、纯 Python **ROS 2 `.mcap`** 与 **ROS 1 `.bag`（免装系统 ROS 1，支持恢复 `Ctrl+C` 未封尾残包）**，不修改源目录任何文件。
- **17 项自动体检、第 3 层成败初筛与无损飞点/尾差挽救**：输出 `0–100` 确定性评分、**第 3 层任务成败语义初筛**（早停中断、未触发夹爪抓空、尾段重抓补救、终点落点严重偏离）与第 4 层全集分布洞察；支持孤立单帧编码器飞点线性插值、相机/关节表尾帧缺失一键按最短流安全截齐，以及防误删安全闸。
- **中英双语（`中文 / EN`）4 步引导 + 一键专业模式**：按浏览器语言自动识别首屏界面（支持 `?lang=zh|en`），前端预编译打入 Python Wheel（无需 Node.js）。支持 `4:3 / 16:9 / 3:4` 相机原生比例多路同步播放（`0.5x–5x` 倍速与单路放大）；随时切入专业模式查看 60fps `uPlot` 关节/动作波形并使用剪辑快捷键（`↑/↓`、`Space`、`←/→`、`1/2/4/5`、`[`/`]`、`A`、`C`、`K`、`X`、`Ctrl+Z`）。
- **指令修订与子任务切段**：支持行内与批量替换任务指令；在播放头按 `C` 键切分长程轨迹，导出可选拆为独立子轨迹或保留连续轨迹按帧写入 `task_index`。
- **多批次安全合并（`robodata merge`）**：支持跨源相机名映射，写盘前校验 FPS 与关节维度一致，默认以 `safe_sharded` 独立硬链接分片规避 `FrameTimestampError`（`lerobot#5576`、`#3177`）。
- **多格式导出、后处理变换工具箱与跨硬件自适应加速（`v1.6.2–v1.8.0`）**：自动重算 `meta/stats.json`（含 `q01/q99` 与在线 RGB 统计）并校验 PTS 容差；支持一键导出 **LeRobot v3.0 / LeRobot v2.1 / ALOHA HDF5**，内置帧率重采样、分辨率缩放/居中裁剪、角度↔弧度换算与绝对↔增量动作变换；内置全局设置中心（硬件自检卡 + 4 档 GPU/多进程/兼容加速 + 缓存清理 + HF 镜像凭证）以及带共享 JSON 模板的多目录**批处理队列流水线**。
- **3D 空间轨迹、深度伪彩、资产库血缘与可插拔 VLM AI 助手（`v1.9.0–v2.0.0`）**：轻量 Canvas 3D 末端/PCA 轨迹联动播放与纯 NumPy Turbo/Inferno 深度伪彩透视；本地/NAS **多数据集资产库**自动解析 `QUALITY_REPORT.json` 构建原始→清洗血缘图谱；**可插拔 VLM 助手**兼容本地 Ollama / vLLM 与云端 Qwen-VL / Gemini，通过 2×2 关键帧拼图低成本完成视觉成败复核、可撤销自动切分子任务与中英自然语言语义检索（无 Key 时优雅降级离线模式）。

---

## 快速上手

```bash
# 安装完整版（CLI + Studio 网页工作台 + HDF5 / ROS 2 MCAP 支持）
pip install "robodata-workbench[all]"

# 离线秒开内置开源真实 SO-101 双相机样本（2.16 MB，Apache-2.0）
robodata open demo

# 只读打开本地 LeRobot v2/v3 目录、.hdf5 或 ROS 2 .mcap
robodata open /path/to/dataset_or_mcap

# 安全合并多批次 LeRobot 数据（规避 FrameTimestampError #5576 / #3177）
robodata merge ./day1_am ./day2_pm -o ./merged_v3 \
  --camera-remap 1:observation.images.cam_top=observation.images.cam_high \
  --min-frames 16 --val-ratio 0.1

# 直接打开或命令行校验 HuggingFace 数据集
robodata open --hf-repo lerobot/aloha_static_coffee
robodata check --hf-repo lerobot/svla_so101_pickplace --max-episodes 5
```

<details>
<summary>按需精简安装与干净升级（不留旧版本残留）</summary>

- `pip install robodata-workbench` — 仅 CLI 质检门禁（`numpy`、`pandas`、`pyarrow`、`av`、`requests`、`pillow`）
- `pip install "robodata-workbench[web]"` — CLI + Studio 网页工作台
- `pip install "robodata-workbench[formats]"` — 增加纯 Python `h5py`、`mcap` 与 `mcap-ros2-support`
- `pip install "robodata-workbench[all]"` — 全部依赖

**一键干净升级（推荐，免 Node.js，自动清旧不留残留）：**

```bash
pip install --upgrade --force-reinstall --no-cache-dir "robodata-workbench[all]"
# 或运行仓库自带跨平台升级脚本（自动停旧进程 → 卸载重装最新版）：
# Windows PowerShell: .\scripts\upgrade.ps1
# macOS / Linux:      bash scripts/upgrade.sh
```

`pip` 会先完整移除旧程序包再安装新版 Wheel（内置最新前端），且 RoboData 检测到版本号升级时会自动清空旧版运行时缓存（`studio_mappings/`、`studio_recipes/`、`hdf5_index/`、`studio_recent.json`），**绝不动 `exports/` 里的已导出数据集**。

如果此前是通过 `git clone` 源码目录启动的旧版本，建议把旧目录中的 `work/exports/` 备份出来后改用 PyPI 安装；若继续用源码模式，拉完代码后请同步重编译前端（`git pull && uv sync --locked --all-extras && (cd frontend && npm ci && npm run build)`）。

</details>

---

## 实测数据

### 1. 3D 双臂 ALOHA（MuJoCo 闭环）与真机 SO-101 清洗消融实验（[docs/ABLATION_3D_ALOHA_SO101.md](docs/ABLATION_3D_ALOHA_SO101.md)）

在零真值标签下执行 RoboData 无损自救清洗流水线（`repair_all_spikes` → `align_tail_mismatches` → `adopt_all_trims` → `drop_below_score < 76`，**不可恢复坏片检出 F1 均达 100.0%，全部 25 条单帧飞点与相机尾差真机/双臂轨迹 100% 无损挽救保留**），使用完全一致的 `SpatialSoftmax ConvResNet + Transformer ACT-Chunking` 策略（种子 `42`，RTX 3060）实测：

- **3D 14-DoF 双臂 ALOHA 闭环仿真（`gym_aloha/AlohaTransferCube-v0`，50 个固定 3D 方块初始位姿种子）**：

| 实验组 | 训练轨迹 / 帧数 | 3D 抓取抬起率 | 双臂空中交接率 | 完整转移成功率 | 评估关节加速度 RMS |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **Arm A — 未清洗 3D 脏数据** | 56 / 24,000 | 16.0% | 10.0% | 0.0% | 31.52 rad/s² |
| **Arm B — RoboData v1.6 自动清洗** | **40 / 16,024** | **42.0%（+26.0 pp，2.6×）** | **36.0%（+26.0 pp，3.6×）** | **2.0%（+2.0 pp）** | **7.81 rad/s²（-75%）** |
| **Arm C — 未裁剪纯净基准** | 40 / 16,000 | 30.0% | 28.0% | 10.0% | 8.12 rad/s² |

- **真实物理 6-DoF SO-101 双机位机械臂（`lerobot/svla_so101_pickplace`，10 条跨桌面五分区留出真机测试集）**：动作块平均 L1 误差从 **`4.301°` 降至 `3.709°`（-13.8%）**，`p99` 极端关节误差从 **`31.424°` 降至 `27.097°`（-4.33°）**，预测轨迹抖动加速度降低 **`51.9%`**（`2,814.1 → 1,354.9 deg/s²`）。

![3D 双臂 ALOHA 与真机 SO-101 消融对比图](docs/assets/ablation-3d-aloha-chart.png)

<details>
<summary>同种子 3D MuJoCo 双臂闭环仿真对比（Seed #1003：Arm A 未清洗 vs Arm B 自动清洗）</summary>

![Arm A 未清洗 vs Arm B 自动清洗 3D 双臂对比](docs/assets/ablation-3d-aloha-rollout.gif)

</details>

### 2. 2D PushT Diffusion Policy 闭环清洗消融实验（[docs/ABLATION_PUSHT.md](docs/ABLATION_PUSHT.md)）

在 `lerobot/pusht` 注入遥操作故障（27.2% 死锁/单帧毛刺/高频抖动/黑屏轨迹 + 70 条首尾静止死区），在零真值标签下执行两步自动清洗（`drop_below_score < 80` + `adopt_all_trims`，耗时 **6.81 s**，坏片检出 **Precision 98.1% / Recall 92.9% / F1 95.4%**）。三组数据使用相同的 **Visual DDIM Diffusion Policy**（种子 `42`、RTX 3060 `5,000` 步），在 **50 个固定 `gym-pusht/PushT-v0` 种子**上评估：

| 实验组 | 训练轨迹 / 帧数 | 闭环成功率（50 seeds） | 平均峰值覆盖率 | 评估动作抖动 Jerk |
| :--- | ---: | ---: | ---: | ---: |
| **Arm A — 未清洗脏数据** | 206 / 28,730 | 0.0% | 12.5% | 15.27 px/s² |
| **Arm B — RoboData 自动清洗** | 153 / 19,484 | **14.0%（+14.0 pp）** | **58.8%（+46.3 pp，4.7×）** | **6.72 px/s²（-56%）** |
| **Arm C — Clean `lerobot/pusht` 基准** | 206 / 25,650 | 10.0% | 57.1% | 7.07 px/s² |

![PushT 闭环消融对比图](docs/assets/ablation-pusht-chart.png)

<details>
<summary>同种子闭环仿真对比（Seed #1039：Arm A 未清洗 vs Arm B 自动清洗）</summary>

![Arm A 未清洗 vs Arm B 自动清洗对比](docs/assets/ablation-pusht-rollout.gif)

</details>

### 规模压测与公开集审计

- **9 个 HuggingFace 公开 LeRobot v3.0 集（[docs/PUBLIC_STUDIO_AUDIT.md](docs/PUBLIC_STUDIO_AUDIT.md)）**：`389 条 / 84,566 帧` 全部零拷贝首屏打开 **`< 500 ms`**（最大 `478 ms`）；**21.3%（83/389 条）** 含可裁剪首尾静止帧（官方 `lerobot/svla_so101_pickplace` 占 `13.8%`，社区 SO-101 集达 `47.6%`），后台深检同时检出真实相机黑屏/冻帧与单帧触觉毛刺。
- **千条轨迹压测（[docs/UX_QA_REPORT_V120.md](docs/UX_QA_REPORT_V120.md)）**：`1,000 条 / 10 万帧` 加载耗时 **`1.43 s`**，内存增量 **`+38.3 MB` RSS**，切集耗时 **`0.12 ms`**；CI 覆盖 **Windows、macOS Apple Silicon (ARM64) 与 Ubuntu**。

---

## 系统架构与 17 项质检

```mermaid
flowchart LR
    subgraph Sources["只读数据源"]
        S1["LeRobot v2/v3 · HF Hub"]
        S2["HDF5 · RLDS (.tfrecord)"]
        S3["ROS 2 .mcap · ROS 1 .bag"]
    end

    subgraph Backend["本地引擎 (Python · FastAPI)"]
        B1["格式识别与字段映射"]
        B2["Stage-1 列式扫描 (PyArrow + NumPy)"]
        B3["Stage-2 异步视频深检 (线程池 + PyAV + SSE)"]
        B4["清洗、合并与统计引擎"]
        B1 --> B2 --> B4
        B1 --> B3 --> B4
    end

    subgraph Frontend["内置工作台 (React 19 · Vite · Tailwind v4)"]
        F1["4 步引导与 17 项规则看板"]
        F2["专业模式 (uPlot · 虚拟列表 · 快捷键)"]
        F3["原生比例多摄播放器 (+ PyAV 帧流兜底)"]
    end

    subgraph Outputs["交付产物"]
        O1["LeRobot v3.0 (硬链接逻辑 / 物理导出)"]
        O2["重算 meta/stats.json + PTS 校验"]
        O3["HTML 报告 · JUnit / SARIF 门禁"]
    end

    Sources --> Backend
    Backend <-->|"REST · SSE · HTTP Range"| Frontend
    Backend --> Outputs
```

- **后端（`Python 3.10–3.12`、`FastAPI`、`PyArrow`、`NumPy`、`PyAV`、`h5py`、`mcap`）**：Stage-1 基于 PyArrow 列式扫描元数据与表格实现 `<500 ms` 打开；Stage-2 在后台线程池执行视频解封装、PTS 对齐与黑屏/冻帧检测并通过 SSE 推送。视频流走 HTTP Range，并在编码不兼容或无头 SSH 环境下自动回退为 PyAV 按需抽帧 JPEG。逻辑导出使用硬链接（`~0.2s`，跨盘自动回退拷贝）。
- **前端（`React 19`、`TypeScript`、`Vite 6`、`Tailwind v4`、`Radix UI`、`TanStack Virtual`、`uPlot`）**：预编译打包于 Wheel 内的 `robodata/_frontend_dist/`。虚拟列表与 Canvas 波形支持千条轨迹流畅切换；多摄播放器按各相机原始分辨率比例排布，由 `0.5x–5x` `requestAnimationFrame` 时钟同步驱动。

### 17 项质检规则（`RULE_VERSION = 1.0.0`）

| 类别 | 规则 | 检出问题 |
| :--- | :--- | :--- |
| **表格与时钟（8 条）** | `required_fields`, `row_count`, `episode_identity`, `vector_shape`, `numeric_finite`, `frame_index`, `timestamp_monotonic`, `timestamp_interval` | 缺列、行数不符、维度异常、`NaN`/`Inf`、帧号断档、时间倒退/重复、`1/fps` 漂移 |
| **物理信号（2 条）** | `signal_non_static`, `signal_step_spike` | 编码器卡死/空录、关节或触觉单帧孤立毛刺 |
| **视频完整性（每路 3 条）** | `video_decode`, `video_frame_count`, `video_timestamp_mapping` | 视频损坏/缺失、帧数与 Parquet 不符、PTS 漂移超 `max(1e-5, 0.5 / fps)` 秒 |
| **遥操质量（4 条）** | `head_tail_idle`, `high_action_jerk`, `gripper_chatter`, `camera_blackout_or_freeze` | 首尾静止死区（自动计算 `[trim_in, trim_out]`）、高频抖动、夹爪犹豫、运动期间黑屏或冻帧 |

**跨机型自适应与显式覆盖**：`head_tail_idle` 按各活跃通道自身 `p95–p05` 跨度归一化，`signal_step_spike` 先遮蔽脉冲候选再算每通道中位步长基线，天然兼容弧度/角度/米制、2–14+ 自由度与不同帧率。需要按具体机型指定硬阈值时可通过 CLI 显式覆盖：

```bash
robodata check --data-root ./my_robot_v3 --max-step-delta 0.5 --fail-on-incomplete --format sarif
robodata merge ./day1 ./day2 -o ./merged_v3 --min-frames 32 --val-ratio 0.1 --video-mode safe_sharded
```

---

## 方案对比与适用边界

| 维度 | 自写脚本 | LeRobot 原生 CLI | 商业云数据平台 | **RoboData（MIT）** |
| :--- | :--- | :--- | :--- | :--- |
| **部署与隐私** | 本地，维护成本高 | 本地，免费 | 需上传云端 / 商业采购 | **本地只读零拷贝，`pip install` 即用** |
| **输入格式** | 按格式重写 | 仅 LeRobot | 依赖平台适配 | **LeRobot v2/v3、HF、HDF5、ROS 2 MCAP** |
| **质检与审片** | 人工抽查 | 基础格式检查 | 网页播放 | **17 项规则 + `0.5x–5x` 多摄同步 + `uPlot`** |
| **合并与导出** | 易错位 | 易触发 `#5576/#3177` | 平台绑定 | **`safe_sharded` 合并 + `stats.json` + PTS 校验** |

- **已验证格式与构型**：LeRobot v2.0/v2.1/v3.0、HDF5/h5（ALOHA、Robomimic 或 3 秒自定义映射）、ROS 2 `.mcap`（纯 Python）。已实测 SO-100/SO-101、ALOHA、Franka/Panda、xHand、PushT 及 `4:3 / 16:9 / 3:4` 混排多相机。
- **当前边界**：暂不原生读取 ROS 1 `.bag` 与 RLDS/TFRecord（需先转 HDF5/LeRobot）。定位为单机本地工具（不含多人云端协同后台，团队可通过 `recipe.json` 或导出快照交接）。Studio 网页界面目前为中文优先（CLI、报告与文档双语，网页端英文切换规划在 `v1.4`）。

---

## CI 门禁与文档

```yaml
- uses: MAHONGHAO1/Embodied-AI-Data-Processing-Platform@main
  with:
    data-root: datasets/my-lerobot-run
    source: so100
    format: sarif
    fail-on-incomplete: "true"
```

`robodata check` 退出码：`0` 通过 · `2` 加载失败 · `3` 数据异常 · `4` 检查不完整（`--fail-on-incomplete`）· `1` 运行错误（支持 `--format junit|sarif`）。

- **规范与契约**：[docs/RULES.md](docs/RULES.md) · [docs/DATA_CONTRACT.md](docs/DATA_CONTRACT.md) · [docs/ADAPTER_CONTRACT.md](docs/ADAPTER_CONTRACT.md) · [docs/TRAIN_HANDOFF.md](docs/TRAIN_HANDOFF.md)
- **自动化集成**：[docs/CI_INTEGRATION.md](docs/CI_INTEGRATION.md) · [docs/PROCESS_PLAN.md](docs/PROCESS_PLAN.md)
- **实验与变更**：[docs/ABLATION_PUSHT.md](docs/ABLATION_PUSHT.md) · [docs/PUBLIC_STUDIO_AUDIT.md](docs/PUBLIC_STUDIO_AUDIT.md) · [docs/UX_QA_REPORT_V120.md](docs/UX_QA_REPORT_V120.md) · [CHANGELOG.md](CHANGELOG.md)

## 许可证

MIT — 见 [LICENSE](LICENSE)。
