# RoboData

**开训前，把脏遥操作数据洗干净：面向具身智能 / VLA 团队的本地零拷贝数据体检、洗片与 LeRobot v3.0 精炼工作台。**

[English](README.md) | **中文**

[![CI](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml/badge.svg)](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/robodata-workbench.svg)](https://pypi.org/project/robodata-workbench/)
[![Python 3.10–3.12](https://img.shields.io/badge/python-3.10--3.12-blue.svg)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![在线演示](https://img.shields.io/badge/demo-mahonghao1.github.io%2Frobodata-1677ff.svg)](https://mahonghao1.github.io/robodata/)

![RoboData Studio 真实 SO-101 机械臂 10 秒全流程实录](docs/assets/studio-demo-v13.gif)

*原地零拷贝秒开 **LeRobot v2/v3**、**HuggingFace 仓库**、**ALOHA/Robomimic `.hdf5`** 与 **ROS 2 `.mcap`**（原文件 100% 只读），用 **17 项体检**把坏片自动浮到最前，支持最高 `5x` 多相机同步审片与一键洗片，直接导出零崩溃开训的 **LeRobot v3.0** —— 无需上传云端、无需安装 Node.js、告别一次性清洗脚本。*

---

## 为什么做 RoboData？补齐具身数据“采完到开训”的缺失一环

大多数模仿学习 / VLA 训崩的锅，其实在开训之前就埋下了——藏在原始遥操作数据里。**RoboData** 卡在「真机数采」与「模型训练」之间，把原本靠肉眼抽看和临时脚本凑合的脏活，变成一套本地秒开的确定性精炼台：

```text
   真机遥操数采                         开训前数据体检与精炼                         策略 / VLA 训练
 ┌─────────────────────────┐       ┌──────────────────────────────┐         ┌────────────────────────────┐
 │ LeRobot v2/v3 · HF Hub  │       │           RoboData           │         │  lerobot-train · OpenPI    │
 │ ALOHA / Robomimic HDF5  │ ────▶ │ 17 项体检 · 一键洗片 · 剪死区 │ ──────▶ │  ACT · Diffusion Policy    │
 │ ROS 2 .mcap · 自定义格式 │       │ 改指令 · 切子任务 · 安全合并  │         │  π0 / GR00T / 自研 VLA     │
 └─────────────────────────┘       └──────────────────────────────┘         └────────────────────────────┘
       原目录 100% 只读                   本地零拷贝 · MIT 开源                干净 LeRobot v3.0 + 完整统计
```

### 一线算法与数采工程师最常踩的 4 个坑

| 具身团队日常最耗时的真实痛点 | RoboData 怎么一步解决 |
| :--- | :--- |
| **烧了一夜 GPU，机械臂还是原地发呆或狂抖** —— 原始遥操里混着 15%～45% 首尾发呆死区、编码器死锁、单帧毛刺或相机黑屏，直接把策略梯度带偏。 | 自动跑完 **17 项硬完整性 + 遥操质量体检**，0–100 坏片自动置顶，自动算出建议裁剪区间 `[trim_in, trim_out]`，点一下全集洗干净。 |
| **合并多天 / 多机数据，训练直接炸 `FrameTimestampError`** —— 不同批次视频 `time_base` 异构、相机命名不统一或 FPS 混杂（LeRobot `#5576`、`#3177`）。 | `robodata merge` 支持跨源相机名映射（`cam_top → cam_high`），写盘前严格拦截 FPS/关节维度冲突，默认用独立分片硬链接（`safe_sharded`）从根上消灭时间戳漂移。 |
| **团队数据格式五花八门，光写转换脚本就浪费两天** —— 同事交过来的既有 LeRobot v2/v3，又有 ALOHA HDF5 和 ROS 2 MCAP。 | 全部**原地零拷贝秒开**（纯 Python 解析，免装系统 ROS 2）。标准格式免配置直开，自定义字段弹 3 秒下拉映射即可进入工作台。 |
| **手动删减/裁剪完，一喂进训练就报错或出 NaN** —— 忘记重算 `meta/stats.json`、混进零方差常量通道，或者剪出过短片段把 `chunk_size` 炸飞。 | 导出时自动重算完整 `meta/stats.json`（含 `q01/q99` 与 RGB 统计）、标红零方差防 NaN 通道、强制执行 `min_frames` 保护并复检导出视频 PTS 容差。 |

---

## 30 秒上手

PyPI 安装包已内置编译好的前端工作台（无需安装 Node.js），并自带一套 **2.16 MB 开源真实 SO-101 双相机演示集**（源自 `lerobot/svla_so101_pickplace`，Apache-2.0，断网也能秒开体验）：

```bash
# 1. 全家桶安装（CLI + Studio 网页工作台 + HDF5 & ROS 2 MCAP 解析）
pip install "robodata-workbench[all]"

# 2. 离线秒开内置真实 SO-101 双相机演示集，10 秒体验体检、5x 速览与一键洗片
robodata open demo

# 3. 零拷贝只读打开本地 LeRobot v2/v3 目录、.hdf5 或 ROS 2 .mcap
robodata open /path/to/dataset_or_mcap

# 4. 多天 / 多机 LeRobot 数据安全合并（根治 FrameTimestampError #5576/#3177）
robodata merge ./day1_am ./day2_pm -o ./merged_v3 \
  --camera-remap 1:observation.images.cam_top=observation.images.cam_high \
  --min-frames 16 --val-ratio 0.1

# 5. 或直接打开 HuggingFace 公开集审片 / 命令行体检
robodata open --hf-repo lerobot/aloha_static_coffee
robodata check --hf-repo lerobot/svla_so101_pickplace --max-episodes 5
```

<details>
<summary>按需精简安装（轻量依赖分层）</summary>

- `pip install robodata-workbench` — 极简 CLI 质检门禁（仅 `numpy`、`pandas`、`pyarrow`、`av`、`requests`、`pillow`）
- `pip install "robodata-workbench[web]"` — CLI + Studio 本地网页工作台
- `pip install "robodata-workbench[formats]"` — 补充纯 Python `h5py` + `mcap` + `mcap-ros2-support`（免装系统 ROS 2）
- `pip install "robodata-workbench[all]"` — 全部功能

</details>

---

## 核心工作流一览

1. **全格式原地零拷贝打开**：支持 LeRobot v2/v3、HuggingFace、ALOHA/Robomimic/自定义 `.hdf5` 与 ROS 2 `.mcap`，源目录 100% 只读零修改，Stage-1 元数据与表格体检 `<500 ms` 出结果。
2. **4 步极简引导 + 一键专业模式**：默认 4 步流畅洗片（导入对齐 → 体检洗片 → 任务指令与子任务切段 → 终检导出），支持 `4:3 / 16:9 / 3:4` 相机原生比例无黑边同步播放、`0.5x–5x` 变速、单路一键放大与故障直达彩色进度条；右上角随时一键切换**专业模式**，展开 60fps `uPlot` 多轨关节/动作波形与剪映式快捷键（`↑/↓`、`Space`、`←/→`、`1/2/4/5`、`[`/`]`、`A`、`C`、`K`、`X`、`Ctrl+Z`）。
3. **可视化改指令 & `C` 键切子任务**：支持行内改指令与批量查找替换；播放头按 `C` 键一刀把长程轨迹切成多个子任务段，导出可选**拆成独立子轨迹**（通用 ACT/Diffusion）或**保留连续长轨迹按帧写 `task_index`**（长程 VLA）。
4. **多批次安全合并 & 零崩溃 LeRobot v3.0 交付**：支持 `~0.2s` 硬链接极速逻辑导出与物理重切/转码导出，可选 `train/val` 自动切分，并一键导出可打印的独立 HTML 体检报告留档。

---

## 为什么选 RoboData？（行业方案客观对比）

| 维度 | 团队手写 Python 脚本 | LeRobot 原生 CLI | 重型商业云数据平台 | **RoboData（MIT 本地开源）** |
| :--- | :---: | :---: | :---: | :---: |
| **接入成本** | 反复造轮子，维护成本高 | 免费 | 采购周期长 / 需部署上传 | **MIT 免费，`pip install` 30 秒上手** |
| **数据安全与速度** | 本地 | 本地 | 几百 GB 原视频上传耗时且外泄风险 | **100% 本地零拷贝只读，原文件零改动** |
| **多格式支持** | 换个机器重写一套 | 仅 LeRobot | 依赖平台适配 | **LeRobot v2/v3、HF、HDF5、ROS 2 MCAP** |
| **自动质检与排障** | 抽查难发现隐性脏帧 | 基础格式校验 | 需定制规则 | **17 项硬规则 + 遥操软指标（0–100 置顶）** |
| **多摄审片与掐头去尾** | 无 / matplotlib 极慢 | 无 | 网页播放（受网速限制） | **原生比例多摄同步（`0.5x–5x`）+ 自动裁剪 + `uPlot`** |
| **多批次安全合并** | 简单拼接易错位 | 易触发 `#5576/#3177` | 绑定平台生态 | **跨源相机映射 + `safe_sharded` 零漂移合并** |
| **开训交付保障** | 易漏重算 `stats.json` | 需人工串联多步 | 平台导出 | **自动重算 `meta/stats.json`（`q01/q99`）+ `min_frames` + PTS 自检** |

---

## 硬核实证（全部数据可一键复现）

### 1. PushT 闭环扩散策略清洗消融实验（[docs/ABLATION_PUSHT.md](docs/ABLATION_PUSHT.md)）

在 HuggingFace 官方 `lerobot/pusht` 注入真实遥操作故障（27.2% 死锁/单帧毛刺/高频抖动/黑屏脏轨迹 + 70 条首尾发呆死区），在**零真值标签**下仅用 RoboData 两键自动洗片（`剔除 <80 分` + `全集掐头去尾`，耗时 **6.81 秒**，坏片捕获 **Precision 98.1% / Recall 92.9% / F1 95.4%**）。三组用完全相同的 **Visual DDIM Diffusion Policy**、相同种子 `42` 与 RTX 3060 `5,000` 步预算，在 **50 个固定 `gym-pusht/PushT-v0` 闭环仿真种子**上实测：

| 实验组 | 训练轨迹 / 帧数 | 50-Seed 闭环成功率 | 平均峰值覆盖率 | 评估动作抖动 Jerk |
| :--- | ---: | ---: | ---: | ---: |
| **Arm A — 未清洗脏遥操作数据** | 206 / 28,730 | 0.0% | 12.5% | 15.27 px/s² |
| **Arm B — RoboData 两键自动清洗** | 153 / 19,484 | **14.0%（+14.0 pp）** | **58.8%（+46.3 pp，提升 4.7×）** | **6.72 px/s²（-56%）** |
| **Arm C — Clean `lerobot/pusht` 基准** | 206 / 25,650 | 10.0% | 57.1% | 7.07 px/s² |

![PushT 闭环清洗消融实验对比图](docs/assets/ablation-pusht-chart.png)

<details>
<summary>展开查看同种子（Seed #1039）闭环仿真对比动图：Arm A 未清洗 vs Arm B RoboData 自动清洗</summary>

![Arm A 未清洗 vs Arm B RoboData 自动清洗同种子对比](docs/assets/ablation-pusht-rollout.gif)

</details>

### 2. 公开数据集审计与千条压测（[docs/PUBLIC_STUDIO_AUDIT.md](docs/PUBLIC_STUDIO_AUDIT.md)）

- **9 个 HuggingFace 公开 LeRobot v3.0 集（389 条 / 84,566 帧）**：全部 Stage-1 零拷贝首屏打开 **`< 500 ms`**（最大 `478 ms`）；**21.3%（83/389 条）**含可无损裁减的首尾发呆帧（官方 `lerobot/svla_so101_pickplace` 可省 **13.8% / 1,650 帧**，社区 `Lemon139143/so101-task001` 高达 **47.6%**）；后台视频深检还实抓出公开 ReBot 集 **3 条相机黑屏/冻帧** 与灵巧手单帧触觉毛刺。
- **千条轨迹压测与三端验证（[docs/UX_QA_REPORT_V120.md](docs/UX_QA_REPORT_V120.md)）**：`1,000 条轨迹 / 10 万帧` 全量加载耗时 **`1.43 s`**、内存增量 **`+38.3 MB` RSS**、切集耗时 **`0.12 ms`**，CI 覆盖 **Windows、macOS Apple Silicon (ARM64) 与 Ubuntu**。

---

## 我们是怎么做到的？（系统架构 & 17 项质检拆解）

### 整体架构

```mermaid
flowchart LR
    subgraph Inputs["1. 只读多格式数据源"]
        S1["LeRobot v2 / v3 · HF Hub"]
        S2["ALOHA / Robomimic .hdf5"]
        S3["ROS 2 .mcap (纯 Python)"]
    end

    subgraph Engine["2. 本地零拷贝引擎 (Python · FastAPI)"]
        E1["格式自动嗅探与字段映射"]
        E2["Stage-1 列式向量体检 (PyArrow + NumPy, <500ms)"]
        E3["Stage-2 异步视频深检 (线程池 + PyAV + SSE)"]
        E4["清洗配方引擎 (剔除 / 裁剪 / 改指令 / 切段 / 合并)"]
        E1 --> E2 --> E4
        E1 --> E3 --> E4
    end

    subgraph Studio["3. 内置网页工作台 (React 19 · Vite · Tailwind v4)"]
        U1["4 步极简引导 (健康环 · 17 项看板 · 智能进度条)"]
        U2["一键专业模式 (uPlot 60fps 波形 · 虚拟列表 · 快捷键)"]
        U3["原生比例多摄播放器 (HTML5 Video + PyAV 帧流兜底)"]
    end

    subgraph Outputs["4. 校验通过的交付物"]
        O1["标准 LeRobot v3.0 (硬链接逻辑导出 / 物理重切)"]
        O2["重算 meta/stats.json (q01/q99) + PTS 容差自检"]
        O3["独立 HTML 体检报告 · JUnit / SARIF CI 门禁"]
    end

    Inputs --> Engine
    Engine <-->|"REST + SSE + HTTP Range 视频流"| Studio
    Engine --> Outputs
```

- **后端引擎（`Python 3.10–3.12` · `FastAPI` · `PyArrow` · `NumPy` · `PyAV` · `h5py` · `mcap`）**：
  - **两阶段零拷贝扫描**：Stage-1 基于 `PyArrow` 列式向量化扫完元数据、时钟与关节信号，实现 `<500 ms` 秒开；Stage-2 放到后台线程池跑全量视频解码、PTS 对齐与黑屏/冻帧检测，结果通过 **SSE** 实时推送到前端，全程不卡界面。
  - **解码兼容与远端无头兜底**：MP4 默认走 HTTP Range 流式播放，遇到浏览器不支持的编码或无头 SSH 环境自动无缝切换 **PyAV** 按需抽帧 JPEG 流。
  - **零漂移导出与安全合并**：逻辑导出通过文件系统硬链接（跨盘自动回退拷贝）实现 `~0.2s` 落盘；`robodata merge` 默认独立分片模式（`safe_sharded`），彻底避免异构 `time_base` 拼接导致的 `FrameTimestampError`。
- **前端工作台（`React 19` · `TypeScript` · `Vite 6` · `Tailwind CSS v4` · `Radix UI` · `TanStack Virtual` · `uPlot`）**：
  - **预编译打进 Wheel**：静态产物直接随 `robodata/_frontend_dist/` 分发，Python 用户装完即开，完全不需要配 Node.js 环境。
  - **面向真实千条数据与多相机**：`TanStack Virtual` 虚拟滚动列表 + Canvas 级 `uPlot` 波形保证千条数据切集丝滑；多相机播放器按每路相机的真实分辨率比例（`4:3 / 16:9 / 3:4`）自适应平铺，通过 `requestAnimationFrame` 统一时钟驱动 `0.5x–5x` 同步播放。

### 17 项具身数据质检规则总览（`RULE_VERSION = 1.0.0`）

每条轨迹输出确定性 **0～100 综合质量分**，涵盖 **13 条硬完整性规则**（公式与容差详见 [docs/RULES.md](docs/RULES.md)）与 **4 项真机遥操作质量指标**：

| 类别 | 规则项 | 捕获的真实问题 |
| :--- | :--- | :--- |
| **表格与时钟（8 条）** | `required_fields`, `row_count`, `episode_identity`, `vector_shape`, `numeric_finite`, `frame_index`, `timestamp_monotonic`, `timestamp_interval` | 缺必需列、行数与 `meta/` 不符、维度异常、`NaN`/`Inf`、帧号断档、时间倒退/重复、`1/fps` 采样漂移 |
| **物理信号（2 条）** | `signal_non_static`, `signal_step_spike` | 编码器卡死/死锁空录、通信错包或触觉/关节单帧孤立毛刺回跳（支持 `--max-step-delta`） |
| **视频完整性（每路 3 条）** | `video_decode`, `video_frame_count`, `video_timestamp_mapping` | 视频损坏/缺失、帧数与 Parquet 行数不符、PTS 漂移超过 `max(1e-5, 0.5 / fps)` 秒 |
| **遥操质量与自动裁剪（4 条）** | `head_tail_idle`, `high_action_jerk`, `gripper_chatter`, `camera_blackout_or_freeze` | 首尾静止发呆死区（自动计算 `[suggested_trim_in, suggested_trim_out]`）、高频手抖 Jerk、夹爪反复开合犹豫、机械臂运动期间相机黑屏或 USB 冻帧 |

### 跨机型自适应标定与可调参数（无需为每台机器重调阈值）

RoboData **不把阈值写死在某一款机械臂或单一单位制上**：
- **量纲与自由度自适应**：`head_tail_idle` 按每个活跃通道自身的稳健跨度（`p95–p05`）归一化（弧度 / 角度 / 米制，以及 2DoF、6DoF 单臂、14DoF 双臂或灵巧手通用）；`signal_step_spike` 先屏蔽双边脉冲候选再估计每通道干净中位步长基线；`video_timestamp_mapping` 按数据集声明的 `fps` 自动缩放 PTS 容差（`max(1e-5, 0.5 / fps)` 秒）。
- **支持按机型显式覆盖硬门禁参数**：
  ```bash
  # 为弧度制机械臂强制指定单帧绝对跳变上限（如 0.5 rad/帧）并接入 CI 严格阻断
  robodata check --data-root ./my_robot_v3 --max-step-delta 0.5 --fail-on-incomplete --format sarif

  # 合并/导出时按训练框架 chunk_size 指定最短轨迹帧数、验证集比例与合并编码策略
  robodata merge ./day1 ./day2 -o ./merged_v3 --min-frames 32 --val-ratio 0.1 --video-mode safe_sharded
  ```

### 支持格式、已验证机型与当前能力边界

| 维度 | 状态 | 说明 |
| :--- | :--- | :--- |
| **支持格式** | ✅ 已支持 | **LeRobot v2.0 / v2.1 / v3.0**（本地目录 & HF 仓库）、**HDF5 / `.h5`**（ALOHA、Robomimic 及自定义结构 3 秒下拉映射）、**ROS 2 `.mcap`**（纯 Python 解析，免装系统 ROS 2） |
| **已验证构型** | ✅ 已实测 | SO-100 / SO-101（6DoF 单臂）、ALOHA（14DoF 双臂）、Franka/Panda（Robomimic）、xHand 触觉灵巧手、PushT，以及 `4:3 / 16:9 / 3:4` 混排多相机 |
| **规模与系统** | ✅ 已验证 | `1,000 条 / 10 万帧` 加载 `1.43s`（`+38.3 MB` RSS）；CI 三端全绿（**Windows / macOS Apple Silicon / Ubuntu 含无头 SSH**） |
| **当前边界与路线图** | 🗺️ 规划中 | 暂不原生读取 **ROS 1 `.bag` 与 RLDS/TFRecord**（需先转 HDF5/LeRobot）；定位为**单机本地精炼工具**（不含多人云端派单后台，团队可通过 `recipe.json` 或导出的 v3.0 快照协作）；Studio 网页端目前为中文优先（CLI 与文档双语，网页端一键英文切换规划在 `v1.4`）。 |

---

## CI 门禁与无界面自动化

可直接接入 GitHub Actions，在数据入库或触发训练前自动拦住脏批次（详见 [docs/CI_INTEGRATION.md](docs/CI_INTEGRATION.md)）：

```yaml
- uses: MAHONGHAO1/Embodied-AI-Data-Processing-Platform@main
  with:
    data-root: datasets/my-lerobot-run
    source: so100
    format: sarif
    fail-on-incomplete: "true"
```

`robodata check` 退出码约定：`0` 通过 · `2` 加载失败 · `3` 数据异常 · `4` 检查不完整（加 `--fail-on-incomplete`）· `1` 运行失败（支持 `--format junit|sarif`）。

---

## 文档导航

| 文档 | 内容 |
| :--- | :--- |
| [docs/RULES.md](docs/RULES.md) | 确定性判据公式与容差定义 |
| [docs/ABLATION_PUSHT.md](docs/ABLATION_PUSHT.md) | PushT 扩散策略闭环清洗消融实验报告（RTX 3060，50-seed） |
| [docs/PUBLIC_STUDIO_AUDIT.md](docs/PUBLIC_STUDIO_AUDIT.md) | 9 个公开 HuggingFace LeRobot v3.0 集的 17 项实测审计 |
| [docs/UX_QA_REPORT_V120.md](docs/UX_QA_REPORT_V120.md) | 千条轨迹性能压测与三端跨平台 QA 报告 |
| [docs/CI_INTEGRATION.md](docs/CI_INTEGRATION.md) | CI 退出码、JUnit/SARIF 输出与 GitHub Action 接入 |
| [docs/PROCESS_PLAN.md](docs/PROCESS_PLAN.md) | 无界面 `robodata process --plan` 批处理流水线 |
| [docs/DATA_CONTRACT.md](docs/DATA_CONTRACT.md) | `QUALITY_REPORT.json` / `.md` 交付契约结构 |
| [docs/ADAPTER_CONTRACT.md](docs/ADAPTER_CONTRACT.md) | 自定义数据源适配器接口规范（`detect`, `preflight`, `prepare`） |
| [docs/TRAIN_HANDOFF.md](docs/TRAIN_HANDOFF.md) | 训练前独立验包与交接说明 |
| [CHANGELOG.md](CHANGELOG.md) | 完整版本变更记录（`v0.1.0` → `v1.3.1`） |

## 许可证

MIT — 见 [LICENSE](LICENSE)。
