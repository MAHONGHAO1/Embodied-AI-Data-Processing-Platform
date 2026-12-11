# RoboData

开训前，先在本地把机器人遥操数据看一遍、修一修、裁干净，再安全导出。

[English (Default)](README.md) | **简体中文**

[![CI](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml/badge.svg)](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/robodata-workbench.svg)](https://pypi.org/project/robodata-workbench/)
[![Python 3.10–3.12](https://img.shields.io/badge/python-3.10--3.12-blue.svg)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![展示页](https://img.shields.io/badge/page-mahonghao1.github.io%2Frobodata-1677ff.svg)](https://mahonghao1.github.io/robodata/)

- **策略收益（有公平删数据对照）**：3D 双臂 ALOHA 官方 `ACTPolicy` 3 随机种子实测，零标注自动修复把峰值成功率从 **`20.0%` 拉到 `48.0%`**（`2.40×`，`p = 9.61e-8`）；对比“有问题直接整条删”（`42.0%`），3 个种子**每次峰值都高 `+6.0 pp`**，全检查点均值高 **`+8.3 pp`**（`N = 600`，`p = 4.64e-4`）。
- **底层零依赖与性能**：不改原文件，纯 Python 读取 **LeRobot v2/v3、HuggingFace、HDF5、RLDS（免装 TF）、ROS 2 `.mcap`、ROS 1 `.bag`（免装 ROS 1 且可救残包）**；9 个公开 HF 集首屏全部 **`< 500 ms`**，`1,000` 条 / 10 万帧加载 `1.43 s`、`+38.3 MB` 内存。
- **开箱交付（`v2.1`）**：单条隔离命令即装即用，内置轻量化中英双语工作台（~890 KB 静态产物、流畅 4x/5x 多摄浏览、双臂多 Topic 原生 MCAP 自动对齐、毛刺修复前后波形叠图、多核并行导出、3D 末端轨迹与离线可选 VLM 助手）。

![RoboData Studio 15 秒实操工作流演示](docs/assets/robodata-studio-demo.gif)
*本地工作台 15 秒实操：只读秒开数据集 → 17 项体检与异常定位 → 一键几何保真修复与修复前后波形叠图对比 → 零拷贝清洗导出与交付报告。*

![3D 双臂 ALOHA 同场景 2×2 闭环对比（保留位姿 #1042）](docs/assets/aloha-3d-2x2-eval1042.gif)
*保留场景 `#1042` 同位姿闭环对比：上排原始脏数据（Arm A）与有问题直接删（Arm D）双双失败；下排 RoboData 自动修复（Arm B）与纯净上限（Arm C）顺利完成双臂交接。*

```bash
# 推荐：独立隔离工具安装（绝不干扰你现有的 ROS 2 / PyTorch / numpy 1.26 训练环境）
uv tool install "robodata-workbench[all]"   # 或：pipx install "robodata-workbench[all]"
robodata open demo                          # 离线打开内置 2.16 MB 真实 SO-101 双摄样本
robodata open /path/to/data                 # 只读打开你自己的目录，绝不改源文件
```

<details>
<summary>pip 安装、多天合并命令、精简安装与干净升级</summary>

若需用 `pip` 安装，建议在独立虚拟环境中执行（兼容 `numpy>=1.26,<3` 与 `pyarrow>=16,<26`）：

```bash
pip install "robodata-workbench[all]"
```

安全合并不同天采的 LeRobot 数据（规避 `lerobot#5576`、`#3177` 时间戳报错）：

```bash
robodata merge ./day1_am ./day2_pm -o ./merged_v3 \
  --camera-remap 1:observation.images.cam_top=observation.images.cam_high \
  --min-frames 16 --val-ratio 0.1
```

- `pip install robodata-workbench` — 只装命令行质检
- `pip install "robodata-workbench[web]"` — 命令行 + 网页工作台（无需 Node.js）
- `pip install "robodata-workbench[formats]"` — 额外加上纯 Python `h5py`、`mcap`、`mcap-ros2-support`
- `pip install --upgrade --force-reinstall --no-cache-dir "robodata-workbench[all]"` — 干净升级（自动清旧缓存，绝不动 `exports/`）

</details>

---

## 一、策略闭环实证：「能修则修」比「直接全删」强多少？

真干活时大家最常问的不是“洗数据有没有用”，而是：**把带毛刺、缺尾帧的轨迹直接删掉不省事吗，干嘛费劲修？**

为了正面回答这个问题，我们在云端加了**公平删数据对照组（Arm D）**——和 RoboData 一样裁掉头尾发呆帧，但凡遇到单帧毛刺、相机尾差或硬故障，一律整条删掉不挽救。所有策略均为 **HuggingFace 官方原版 LeRobot**（`ACTPolicy` / `DiffusionPolicy`），清洗过程**零真值故障标签**（以下 3 赛道基于 `v1.6.1` 跑完，对应 17 条规则与修复逻辑与 `v2.1.0` 一致）。

### 1. 3D 双臂 ALOHA — 3 随机种子（`ACTPolicy`，`480×640`，NVIDIA L4）

3 个独立种子（`42 / 102 / 202`）× 4 组 × `20,000` 步，每 `5k` 步在 **50 个固定 3D 位姿**上跑闭环（每组每节点 `150` 条、全 `5k–20k` 共 `600` 条评估）。零标注坏片检出 **`100% F1`**（`16/16`，`0` 误删），`36.8 秒` 救回 `8/8` 条毛刺和 `6/6` 条尾帧失配轨迹。

| 对照组 | 训练轨迹 | 峰值完整成功率 (`5k–20k`) | 三个种子明细 (`42 / 102 / 202`) | 全节点均值 (`N=600`) | 10k 步对比 | 动作抖动 RMS ↓ |
|---|---:|---:|:---:|---:|---:|---:|
| **A · 原始脏数据** | 56 条 | 20.0% ± 3.5% | `22% / 22% / 16%` | 11.8% | 12.0% | 45.1 rad/s² |
| **D · 有问题直接删** | 26 条 | 42.0% ± 10.0% | `42% / 32% / 52%` | 30.8% | 28.7% | 37.3 rad/s² |
| **B · RoboData（能修则修）** | **40 条** | **48.0% ± 10.0%** | **`48% / 38% / 58%`** | **39.2%** | **42.0%** | **37.9 rad/s²** |
| **C · 纯净上限** | 40 条 | 56.0% ± 12.0% | `56% / 44% / 68%` | 48.7% | 51.3% | 35.5 rad/s² |

- **vs 脏数据（A）**：峰值 **`2.40×`**（`+28.0 pp`，Wilcoxon `p = 9.61e-8`），全节点均值 **`3.31×`**（`p = 3.54e-28`）。
- **vs 直接删（D）**：3 个种子峰值**全部高出 `+6.0 pp`**（单看峰值 `N=150` 时 `p = 0.208`）；合看全部节点 `N=600` 显著领先 **`+8.3 pp`**（`p = 4.64e-4`），`10k` 步早期高 **`+13.3 pp`**（`p = 0.0039`）。
- **vs 纯净上限（C）**：恢复了 **`85.7%`** 的纯净峰值表现（峰值 `p = 0.077`，无统计显著差距）。

![3D 双臂 ALOHA 三种子学习曲线、峰值成功率与平滑度](docs/assets/aloha-3d-3seed-benchmark.png)

### 2. 2D PushT 与真机 6-DoF SO-101 补充验证

- **2D PushT（官方 `DiffusionPolicy`，50 固定种子，20k 步，T4）**：零误删（`FP = 0`），救回 `45` 条毛刺 + `24` 条尾差。平均峰值覆盖率（IoU）在 `15k` 步达 **`69.3%`**（`20k` 步 `67.8%`，恢复纯净上限 `88.4%`），对比原始脏数据 `55.1% / 60.7%` 与直接删 `61.4% / 59.2%`，动作抖动也更低（`599.5` vs `616.3 / 660.5`）。
- **真机 6-DoF SO-101（官方 `ACTPolicy`，`480×640` 双摄，8k 步，10 条未见真机轨迹）**：零标注 `93.3% F1`（`TP=14, FP=0, FN=2`），救回 `11` 条毛刺 + `6` 条尾差。在 **4 项真机指标上全胜直接删（Arm D）**（`L1 4.59° vs 4.80°`、`RMSE 7.67° vs 8.09°`、`p99 29.17° vs 31.27°`、加速度 `492.6 vs 504.2 deg/s²`）；比起脏数据，硬件最怕的极端跳变更低（`RMSE 7.67° vs 7.81°`、`p99 29.17° vs 30.58°`）。
  > **一个值得记住的真机反直觉点**：只看开环均值 `L1` 时，脏数据（`4.40°`）看着和纯净组（`4.32°`）差不多——因为 `L1` 类似中位数，偶发尖峰会被大量正常帧稀释；但尖峰仍会暴露在 `RMSE / p99` 里，真放到闭环滚动（上面的 ALOHA）就会一路歪掉。

<details>
<summary>展开 PushT 与真机 SO-101 三联统计图</summary>

![2D PushT 4 组 DiffusionPolicy 对比图](docs/assets/pusht-2d-benchmark.png)

![真机 SO-101 4 组 ACTPolicy 对比图](docs/assets/so101-real-benchmark.png)

</details>

> **关于“受控注噪 vs 真实原生脏数据”的口径说明**：官方仿真基准集发布前已被人工精挑干净（审计见下：`lerobot/pusht` 均分 `100.0`、`lerobot/aloha_sim_transfer_cube_human` 均分 `99.5`），所以闭环因果实验需要用受控故障注入；而官方真机集 `lerobot/svla_so101_pickplace`（均分 `90.2`）原生就带 `13.8%` 首尾发呆和 `3` 处单帧毛刺。相关对比追踪见 [docs/BENCHMARKS_CLOUD.md](docs/BENCHMARKS_CLOUD.md)。

### 3. 四种格式 `640×480` 导出吞吐（Colab L4）

| 输入格式 | 吞吐速度 | 耗时 | 最大 PTS 漂移 | 官方 `LeRobotDataset` 回读 |
|---|---:|---:|---:|:---:|
| ALOHA HDF5（双摄） | 58.6 img/s | 13.66 s | 0.000 s | 通过（`len=400`） |
| RLDS（`.tfrecord.gz`，免装 TF） | 50.3 img/s | 7.95 s | 0.000 s | 通过（`len=400`） |
| ROS 2 `.mcap`（纯 Python） | 48.6 img/s | 8.22 s | 0.000 s | 通过（`len=400`） |
| ROS 1 `.bag`（`bz2`，免装 ROS 1） | 62.1 img/s | 6.44 s | 0.000 s | 通过（`len=400`） |

**完整数据与一键复现：** [完整统计与置信区间](docs/BENCHMARKS_CLOUD.md) · [![Open ALOHA Notebook](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/blob/main/notebooks/colab_01_aloha_and_export_bench.ipynb) · [PushT Notebook](https://colab.research.google.com/github/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/blob/main/notebooks/colab_02_pusht_diffusion.ipynb) · [SO-101 Notebook](https://colab.research.google.com/github/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/blob/main/notebooks/colab_03_so101_real_vla.ipynb)

---

## 二、底层工程设计取舍：为什么这样写？

不做“为了支持一个格式就塞 2 GB 依赖”的堆料工具，核心链路分成快慢两阶段，所有读取严格只读不碰源文件：

```mermaid
flowchart LR
    IN["6 格式只读源: LeRobot / HF / HDF5 / RLDS / MCAP / ROS1 bag"]
    S1["Stage-1 列式扫描: PyArrow + NumPy, 首屏 < 500 ms"]
    S2["Stage-2 异步视频深检: 线程池 + PyAV + SSE 流式推送"]
    Q["4 层质检与无损修复: 17 项规则 / 成败初筛 / 单帧插值 / 尾差对齐"]
    OUT["安全交付: safe_sharded 合并 / LeRobot v3·v2.1·HDF5 / stats.json / 血缘"]
    IN --> S1 --> Q
    IN --> S2 --> Q
    Q --> OUT
```

| 工程问题 | 常见简单做法的坑 | RoboData 的做法与结果 | 源码 |
|---|---|---|---|
| **单帧编码器毛刺** | 拿全序列 `p95` 当阈值，短轨迹（如 8 帧）会被毛刺自己抬高基线导致漏检；长段硬插会捏造不存在的物理动作 | 先**遮蔽双边脉冲候选**再估每通道中位步长；**只对孤立单帧跳回**做邻域线性插值，连续异常段只标不插 | [spike_repair.py](robodata/studio/spike_repair.py) |
| **合法但“抓失败”** | 只查 NaN/丢帧会全放行；若让规则直接自动删，容易误杀合理的多模态动作 | 第 3 层同任务群体统计初筛（`<38%` 中位时长、`≥65%` 同类动夹爪而本条未动、尾段 `25%` 反复重抓、`>4 MAD` 终点偏离），**只置顶不自动删** | [outcome_triage.py](robodata/studio/outcome_triage.py) |
| **多天合并报错** | 粗暴拼接异构 `time_base`（`1/15360` vs `1/90000`）MP4 写歪接缝 PTS（`lerobot#5576`），叠加浮点 `from_timestamp` 触发 `FrameTimestampError`（`#3177`） | 默认 **`safe_sharded` 独立分片硬链接**（零拷贝不重编码），同步做跨源相机名映射（`#2326`）并重算完整 `meta/stats.json` | [merge.py](robodata/studio/merge.py) |
| **异构格式依赖爆炸** | 为看一眼数据给算法机装 2 GB TensorFlow 或整套 ROS 1 Noetic，把 CUDA 环境搅乱 | 纯 Python 直接解 TFRecord / `Example` 线协议与 `#ROSBAG V2.0` chunk 头，并支持顺序扫描抢救 `Ctrl+C` 未封尾的 `.bag` 残包 | [ros1_bag_loader.py](robodata/studio/ros1_bag_loader.py) · [rlds_loader.py](robodata/studio/rlds_loader.py) |
| **4x/5x 多摄冻帧卡死** | 每 16ms 直接改写 `<img src>` 掐断在途帧、盲目预加载打满 6 连接池；高倍速频繁写 `<video>.currentTime` 锁死解码器 | 单通道离屏加载器（`LatestFrameImage`）自动跳帧追赶 + 单帧 HDF5 同帧全相机共享缓存预热 + MP4 `!seeking` / `350 ms` 冷却保护 | [LatestFrameImage.tsx](frontend/src/studio/components/LatestFrameImage.tsx) · [useStudioPlayback.ts](frontend/src/studio/useStudioPlayback.ts) |
| **3D 预览与 VLM 成本** | 引入 Three.js / 各家重型 VLM SDK 体积膨胀；逐帧送图 Token 爆炸且断网废掉 | 离屏缓存 Canvas 3D 末端 / SVD-PCA 投影 + 纯 NumPy Turbo/Inferno 伪彩；VLM 走 OpenAI 兼容 REST（HTTPS + SSRF 校验），4 关键帧拼 `640×480` 四宫格省约 75% Token，无 Key 自动降级离线规则 | [spatial_viz.py](robodata/studio/spatial_viz.py) · [vlm_engine.py](robodata/studio/vlm_engine.py) |

---

## 三、实际界面与交付边界（`v2.1.0`）

以下界面截图取自本地工作台打开内置 2.16 MB 真实 SO-101 样本（`v2.1.0` 进一步将顶栏收拢为统一「工具箱」下拉菜单、设置精简为「常用设置 / 高级与集成」两级，并净瘦身 `12,000+` 行旧代码、全仓引入 `C901 <= 20` / `Vulture` / `Knip` / 真实后端 E2E 门禁）：

**1. 专业模式：双摄同步 + `uPlot` 6 轴波形 + 3D PCA 轨迹 + Turbo 深度伪彩（顶栏实测首屏 `113 ms`）**
![RoboData 专业模式、3D PCA 轨迹与 Turbo 伪彩](docs/assets/studio-v201-pro-3d.png)

**2. 4 步引导体检总览：默认勾选「裁剪发呆 + 修复飞点」、不勾选「剔除异常」，防手滑误删**
![RoboData 体检总览与 17 项规则实时状态](docs/assets/studio-v201-overview.png)

**3. 可插拔 VLM 助手：支持接 Ollama / vLLM / Qwen-VL / Gemini，不配 API Key 时自动退回离线运动学复核与语义检索**
![RoboData VLM 助手离线运动学降级模式](docs/assets/studio-v201-vlm-triage.png)

<details>
<summary>查看 10 秒操作动态录屏 GIF</summary>

![RoboData Studio 操作录屏](docs/assets/studio-demo-v13.gif)

</details>

### 跟常见做法的对比

| | 自己写脚本 | LeRobot 原生 CLI | 商业云平台 | **RoboData（MIT）** |
|---|---|---|---|---|
| 数据放哪 | 本地 | 本地 | 要传云端 | **本地，绝不改源文件** |
| 支持格式 | 用一个写一个 | 仅 LeRobot | 看平台支持 | **LeRobot v2/v3、HF、HDF5、RLDS、MCAP、ROS 1 bag** |
| 看片与修复 | 人工抽查 | 基础校验 | 网页播放 | **17 项规则 + 毛刺/尾差挽救 + 3D 轨迹 + 可选 VLM** |
| 导出与合并 | 容易写歪 | 易踩 `#5576/#3177` | 平台导出 | **`safe_sharded` 合并 + v3.0 / v2.1 / ALOHA HDF5 + 变换队列** |

**坦诚说边界**：定位是单机本地工具，没有多人协作的云端后台（团队同步通过 `recipe.json` 配方、本地/NAS 资产库目录或导出包交接）；支持 **Python 3.10–3.12**，CI 覆盖 Windows、macOS（Apple Silicon）和 Ubuntu。

---

## 四、开源路线图与共创社区

我们正在把 RoboData 打造成具身智能领域中立、本地优先的 **数据资产中枢与模型数据飞轮**（从 `v2.1` 洗片工作台 → `v2.2` Python SDK 与 HuggingFace 质量徽章 → `v2.3–v2.4` 多源声明式混配与 `robodata watch` 数采哨兵 → `v3.0` Eval-to-Data 真机失败反查）：

- **查看完整路线图**：[docs/ROADMAP.md](docs/ROADMAP.md)
- **免费数据集体检 / 提你的真机格式适配**：欢迎直接在 [GitHub Discussions](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/discussions) 或 [Issues](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/issues) 贴出你正在用的公开数据集或私有 HDF5/MCAP 结构，我们会协助跑体检与适配预设。
- **参与共建**：查看 [CONTRIBUTING.md](CONTRIBUTING.md)（5 分钟贡献机器人格式预设或自定义质检规则）。
- **永久讨论入口**：[Discussions #24 免费数据集体检 & 征集真机格式预设](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/discussions/24) · [Discussions #25 v2.2 路线图投票](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/discussions/25)
- **国内同行交流（小红书「具身数据交流群」）**：欢迎打开 **小红书** 扫码入群，一起交流真机数采、脏数据清洗、LeRobot 合并避坑与 `v2.2` 共创需求（二维码有效期至 `2027-01-08`，若过期请直接走上方永久 Discussions 入口或留言更新）：

<img src="docs/assets/community-xhs-group-qr.jpg" alt="小红书 具身数据交流群 二维码" width="220" />

---

<details>
<summary>内置的 17 项检查（<code>RULE_VERSION = 1.0.0</code>）、9 公开集审计与 CI 门禁</summary>

- **表格与时钟（8 项）**：`required_fields`、`row_count`、`episode_identity`、`vector_shape`、`numeric_finite`、`frame_index`、`timestamp_monotonic`、`timestamp_interval`
- **物理信号（2 项）**：`signal_non_static`、`signal_step_spike`
- **视频完整性（每路相机 3 项）**：`video_decode`、`video_frame_count`、`video_timestamp_mapping`
- **遥操质量（4 项）**：`head_tail_idle`、`high_action_jerk`、`gripper_chatter`、`camera_blackout_or_freeze`
- **9 个固定 SHA 公开集**（`389` 条 / `84,566` 帧）：Stage-1 首屏全部 `< 500 ms`，**21.3%**（`83/389`）含可裁剪首尾发呆帧。详见 [docs/PUBLIC_STUDIO_AUDIT.md](docs/PUBLIC_STUDIO_AUDIT.md)。

```yaml
- uses: MAHONGHAO1/Embodied-AI-Data-Processing-Platform@main
  with:
    data-root: datasets/my-lerobot-run
    source: so100
    format: sarif
    fail-on-incomplete: "true"
```

退出码：`0` 通过 · `2` 加载失败 · `3` 数据异常 · `4` 检查不完整（`--fail-on-incomplete`） · `1` 运行报错。

</details>

---

## 更多文档

[English README](README.md) · [开源路线图](docs/ROADMAP.md) · [贡献指南](CONTRIBUTING.md) · [完整云端实验报告](docs/BENCHMARKS_CLOUD.md) · [公开集审计](docs/PUBLIC_STUDIO_AUDIT.md) · [规则说明](docs/RULES.md) · [数据契约](docs/DATA_CONTRACT.md) · [CI 门禁](docs/CI_INTEGRATION.md) · [变更记录](CHANGELOG.md) · [MIT 协议](LICENSE)
