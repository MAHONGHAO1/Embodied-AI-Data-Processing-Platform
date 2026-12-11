# RoboData

开训前，先在本地把机器人遥操数据看一遍、修一修、裁干净再喂给模型。

[English](README.md) | **中文**

[![CI](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml/badge.svg)](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/robodata-workbench.svg)](https://pypi.org/project/robodata-workbench/)
[![Python 3.10–3.12](https://img.shields.io/badge/python-3.10--3.12-blue.svg)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![展示页](https://img.shields.io/badge/page-mahonghao1.github.io%2Frobodata-1677ff.svg)](https://mahonghao1.github.io/robodata/)

![RoboData Studio 打开真实 SO-101 双相机样本](docs/assets/studio-demo-v13.gif)

做 ACT、Diffusion Policy 或 VLA 的时候，最亏的事就是训了一整晚，才发现数据里混了几条相机冻帧、单帧编码器毛刺、头尾几十秒没动弹的废帧，或者多天数据合完一读就报 `FrameTimestampError`。

RoboData 跑在你自己电脑上，**只读打开** **LeRobot v2/v3**、**HuggingFace 仓库**、**HDF5**、**RLDS（`.tfrecord`）**、**ROS 2 `.mcap`** 和 **ROS 1 `.bag`**，绝不改原始文件。它先把有问题的轨迹揪出来置顶，能修好的尽量救回来（别一刀切全删），最后导出重算好统计值的 **LeRobot v3.0 / v2.1 / ALOHA HDF5**。

```text
原始数采 (LeRobot / HDF5 / RLDS / MCAP / ROS 1 .bag)  ──▶  RoboData (本地只读)  ──▶  干净导出 (v3.0 / v2.1 / HDF5)
```

---

## 半分钟试一下

```bash
pip install "robodata-workbench[all]"
robodata open demo             # 离线打开内置 2.16 MB 真实 SO-101 双摄样本
robodata open /path/to/data    # 只读打开你自己的目录，不动源文件
```

把不同天采的 LeRobot 数据安全合在一起（规避 `lerobot#5576`、`#3177` 时间戳报错）：

```bash
robodata merge ./day1_am ./day2_pm -o ./merged_v3 \
  --camera-remap 1:observation.images.cam_top=observation.images.cam_high \
  --min-frames 16 --val-ratio 0.1
```

<details>
<summary>精简安装与干净升级</summary>

- `pip install robodata-workbench` — 只装命令行质检
- `pip install "robodata-workbench[web]"` — 命令行 + 网页工作台（前端已预编译，不用装 Node.js）
- `pip install "robodata-workbench[formats]"` — 额外加上纯 Python `h5py`、`mcap`、`mcap-ros2-support`
- `pip install "robodata-workbench[all]"` — 全装上

干净升级（绝不动你 `exports/` 里导出过的数据，旧缓存会自动清掉）：

```bash
pip install --upgrade --force-reinstall --no-cache-dir "robodata-workbench[all]"
# 仓库也带了一键升级脚本：Windows 用 .\scripts\upgrade.ps1，macOS/Linux 用 bash scripts/upgrade.sh
```

</details>

---

## 到底值不值得开训前洗一遍？

光和“未清洗脏数据”比还不够说服人——真干活时大家更关心的是：**我直接把有毛刺、缺尾帧的轨迹全删了不行吗，干嘛费劲修？**

所以我们在云端 GPU 上加了一个**公平删数据对照组（Arm D）**：同样裁掉头尾静止帧，但凡遇到单帧毛刺、相机尾差或硬故障，一律直接删掉不挽救。所有策略都是 **HuggingFace 官方原版 LeRobot**（`ACTPolicy` / `DiffusionPolicy`），清洗过程**不给任何真值故障标签**（实验基于 `v1.6.1` 运行，对应 `17` 条规则与修复逻辑与 `v2.0.1` 一致）。

### 1. 3D 双臂 ALOHA — 3 随机种子实测（`ACTPolicy`，`480×640`，NVIDIA L4）

3 个独立种子（`42 / 102 / 202`）× 4 组 × `20,000` 步，每 `5k` 步在 **50 个固定 3D 初始位姿**上跑闭环（每组每节点 `150` 条、全 `5k–20k` 共 `600` 条评估）。零标注坏片检出 **`100% F1`**（`16/16`，`0` 误删），`36.8 秒` 救回 `8/8` 条毛刺和 `6/6` 条尾帧失配轨迹。

![3D 双臂 ALOHA 同种子 2×2 闭环对比（保留场景 #1042）](docs/assets/aloha-3d-2x2-eval1042.gif)

| 对照组 | 训练轨迹 | 峰值完整成功率 (`5k–20k`) | 三个种子明细 (`42 / 102 / 202`) | 全节点均值 (`N=600`) | 10k 步对比 | 动作抖动 RMS ↓ |
|---|---:|---:|:---:|---:|---:|---:|
| **A · 原始脏数据** | 56 条 | 20.0% ± 3.5% | `22% / 22% / 16%` | 11.8% | 12.0% | 45.1 rad/s² |
| **D · 有问题直接删** | 26 条 | 42.0% ± 10.0% | `42% / 32% / 52%` | 30.8% | 28.7% | 37.3 rad/s² |
| **B · RoboData（能修则修）** | **40 条** | **48.0% ± 10.0%** | **`48% / 38% / 58%`** | **39.2%** | **42.0%** | **37.9 rad/s²** |
| **C · 纯净上限** | 40 条 | 56.0% ± 12.0% | `56% / 44% / 68%` | 48.7% | 51.3% | 35.5 rad/s² |

- **对比脏数据（A）**：峰值成功率 **`2.40×`**（`+28.0 pp`，Wilcoxon `p = 9.61e-8`），全节点 `600` 条均值 **`3.31×`**（`p = 3.54e-28`）。
- **对比直接删（D）**：**3 个独立种子每一个都在峰值高出 `+6.0 pp`**（单看峰值 `N=150` 时 `p = 0.208`）；合看全部节点 `N=600` 显著高出 **`+8.3 pp`**（`p = 4.64e-4`），前期 `10k` 步高出 **`+13.3 pp`**（`p = 0.0039`）。把能修的 14 条真数据救回来，模型收敛更快、上限也更高。
- **对比纯净上限（C）**：恢复了 **`85.7%`** 的纯净峰值表现（峰值 `p = 0.077`，统计上已无显著差距）。

![3D 双臂 ALOHA 三种子学习曲线、峰值成功率与平滑度](docs/assets/aloha-3d-3seed-benchmark.png)

### 2. 2D PushT 闭环（官方 `DiffusionPolicy`，50 固定种子，T4）

同样的 4 组对照，`20k` 步（种子 `42`，`0` 误删，救回 `45` 条毛刺 + `24` 条尾差）。RoboData 的平均峰值覆盖率（IoU）在 `15k` 步达到 **69.3%**（`20k` 步 `67.8%`，恢复纯净上限 `88.4%`），动作也比脏数据和盲删更稳（`599.5` vs `616.3` / `660.5`）。

![2D PushT 4 组 DiffusionPolicy 对比图](docs/assets/pusht-2d-benchmark.png)

### 3. 真机 6-DoF SO-101（官方 `ACTPolicy`，`480×640` 双摄，10 条未见真机轨迹）

零标注检出 **`93.3% F1`**（`TP=14, FP=0, FN=2`），救回 `11` 条毛刺 + `6` 条尾差。训到 `8k` 步时，RoboData 在 **4 项真机指标上全部压过直接删（Arm D）**（`L1 4.59° vs 4.80°`、`RMSE 7.67° vs 8.09°`、`p99 29.17° vs 31.27°`、加速度 `492.6 vs 504.2 deg/s²`）；比起原始脏数据，真机最怕的极端跳变（`RMSE` / `p99`）也更低（`7.67° vs 7.81°`、`29.17° vs 30.58°`）。

> **说句实话：** 如果只看开环均值 `L1`，原始脏数据是 `4.40°`（看着离纯净组 `4.32°` 很近）。因为 `L1` 类似中位数，会被大量正常帧稀释掉偶发尖峰；但尖峰依然会暴露在 `RMSE` / `p99` 里，真放到闭环里滚动（比如上面的 ALOHA）就会一路歪掉。

![真机 SO-101 4 组 ACTPolicy 对比图](docs/assets/so101-real-benchmark.png)

### 4. 四种常见格式 `640×480` 导出速度（Colab L4）

| 输入格式 | 吞吐速度 | 耗时 | 最大 PTS 漂移 | 官方 `LeRobotDataset` 回读 |
|---|---:|---:|---:|:---:|
| ALOHA HDF5（双摄） | 58.6 img/s | 13.66 s | 0.000 s | 通过（`len=400`） |
| RLDS（`.tfrecord.gz`） | 50.3 img/s | 7.95 s | 0.000 s | 通过（`len=400`） |
| ROS 2 `.mcap` | 48.6 img/s | 8.22 s | 0.000 s | 通过（`len=400`） |
| ROS 1 `.bag`（`bz2`） | 62.1 img/s | 6.44 s | 0.000 s | 通过（`len=400`） |

**一键复现：** [完整实验统计与置信区间](docs/BENCHMARKS_CLOUD.md) · [![Open ALOHA Notebook](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/blob/main/notebooks/colab_01_aloha_and_export_bench.ipynb) · [PushT Notebook](https://colab.research.google.com/github/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/blob/main/notebooks/colab_02_pusht_diffusion.ipynb) · [SO-101 Notebook](https://colab.research.google.com/github/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/blob/main/notebooks/colab_03_so101_real_vla.ipynb)

---

## 平时拿它干什么

- **六种格式直接看，不用折腾环境**：原地只读打开 LeRobot v2/v3、HuggingFace 仓库、HDF5（单集或逐帧）、纯 Python RLDS（免装 TensorFlow）、纯 Python ROS 2 `.mcap`，以及纯 Python ROS 1 `.bag`（免装 ROS 1，录一半 `Ctrl+C` 崩掉的残包也能救）。
- **先体检、能修就修**：跑 `17` 项确定性与遥操检查，外加早停/抓空/终点偏离初筛。孤立单帧毛刺线性插值补平，相机和关节表尾帧差几帧直接按最短流对齐，头尾发呆段自动标出裁剪点；一次要删 `≥ 20%` 数据时会弹窗拦住，防手滑。
- **审片和剪辑顺手（中英双语）**：默认 4 步引导页，新手点几下就能出结果；随时切专业模式，有 `0.5x–5x` 原比例多摄同步播放、60fps `uPlot` 关节曲线、3D 末端/PCA 轨迹、深度伪彩显示，支持键盘流裁剪和按 `C` 键切子任务。
- **导出、变换与多天合并**：可导出 **LeRobot v3.0**、**LeRobot v2.1** 或 **ALOHA HDF5**，自动重算 `meta/stats.json`（含 `q01/q99` 与 RGB 统计）；顺带支持改帧率、缩放裁剪、角度↔弧度、绝对↔增量动作、多目录批量队列，以及防报错的 `safe_sharded` 合并。
- **可选的资产库与 VLM 帮手**：可以扫本地盘或 NAS 建索引，自动把“原始集 → 清洗后衍生集”的血缘串起来；想用大模型看图复核成败、给切段建议或中文搜片段，可以接本地 Ollama/vLLM 或云端 Qwen-VL/Gemini（每次拼 2×2 四宫格省 Token），不配 Key 也能照常离线用。

---

## 跟常见做法的对比

| | 自己写脚本 | LeRobot 原生 CLI | 商业云平台 | **RoboData（MIT）** |
|---|---|---|---|---|
| 数据放哪 | 本地 | 本地 | 要传云端 | **本地，绝不改源文件** |
| 支持格式 | 用一个写一个 | 仅 LeRobot | 看平台支持 | **LeRobot v2/v3、HF、HDF5、RLDS、MCAP、ROS 1 bag** |
| 看片与修复 | 人工抽查 | 基础校验 | 网页播放 | **17 项检查 + 毛刺/尾差挽救 + `0.5x–5x` 看片** |
| 多天合并 | 容易写歪 | 易踩 `#5576/#3177` | 平台导出 | **`safe_sharded` 分片合并 + 重算 `stats.json`** |

**先说清楚边界：** 它是单机本地工具，没有多人协作的云端后台（和队友同步可以传导出的 JSON 配方或数据集目录）。目前在 **Python 3.10–3.12** 下通过了 Windows、macOS（Apple Silicon）和 Ubuntu/SSH 验证。

---

<details>
<summary>内置的 17 项检查（<code>RULE_VERSION = 1.0.0</code>）</summary>

- **表格与时钟（8 项）**：`required_fields`、`row_count`、`episode_identity`、`vector_shape`、`numeric_finite`、`frame_index`、`timestamp_monotonic`、`timestamp_interval`
- **物理信号（2 项）**：`signal_non_static`、`signal_step_spike`
- **视频完整性（每路相机 3 项）**：`video_decode`、`video_frame_count`、`video_timestamp_mapping`
- **遥操质量（4 项）**：`head_tail_idle`、`high_action_jerk`、`gripper_chatter`、`camera_blackout_or_freeze`

阈值会按每条通道自己的 `p95–p05` 跨度和中位步长自动缩放，弧度、角度、米制都能直接跑；如果需要给某台机器卡死硬阈值，命令行直接覆盖：

```bash
robodata check --data-root ./my_robot_v3 --max-step-delta 0.5 --fail-on-incomplete --format sarif
```

</details>

<details>
<summary>打开速度与 9 个 HuggingFace 公开集抽检</summary>

- **9 个固定 SHA 的公开 LeRobot v3.0 数据集**（`389` 条 / `84,566` 帧）：零拷贝首屏全部 **`< 500 ms`**（最慢 `478 ms`）。其中 **21.3%**（`83/389` 条）带可裁剪的首尾发呆帧（官方 `lerobot/svla_so101_pickplace` 占 `13.8%`，某个社区 SO-101 集高达 `47.6%`），后台深检还抓出了真实相机冻帧和触觉毛刺。详见 [docs/PUBLIC_STUDIO_AUDIT.md](docs/PUBLIC_STUDIO_AUDIT.md)。
- **千条压测**（`1,000` 条 / `10 万` 帧）：加载 **`1.43 s`**，内存增量 **`+38.3 MB`** RSS，切集 **`0.12 ms`**。详见 [docs/UX_QA_REPORT_V120.md](docs/UX_QA_REPORT_V120.md)。

</details>

<details>
<summary>接进 GitHub Actions 当数据门禁</summary>

```yaml
- uses: MAHONGHAO1/Embodied-AI-Data-Processing-Platform@main
  with:
    data-root: datasets/my-lerobot-run
    source: so100
    format: sarif
    fail-on-incomplete: "true"
```

退出码：`0` 通过 · `2` 加载失败 · `3` 数据异常 · `4` 检查不完整（`--fail-on-incomplete`） · `1` 运行报错（支持 `--format junit|sarif`）。

</details>

---

## 更多文档

[完整云端实验报告](docs/BENCHMARKS_CLOUD.md) · [规则说明](docs/RULES.md) · [数据契约](docs/DATA_CONTRACT.md) · [适配器说明](docs/ADAPTER_CONTRACT.md) · [CI 门禁](docs/CI_INTEGRATION.md) · [Docker](docs/DOCKER.md) · [变更记录](CHANGELOG.md) · [MIT 协议](LICENSE)
