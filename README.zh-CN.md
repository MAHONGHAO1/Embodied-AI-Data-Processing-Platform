# RoboData

**别等显卡跑了一整晚，才发现数据里混了坏片。**

[English (Default)](README.md) | **简体中文**

[![CI](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml/badge.svg)](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/robodata-workbench.svg)](https://pypi.org/project/robodata-workbench/)
[![Python 3.10–3.12](https://img.shields.io/badge/python-3.10--3.12-blue.svg)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![展示页](https://img.shields.io/badge/page-mahonghao1.github.io%2Frobodata-1677ff.svg)](https://mahonghao1.github.io/robodata/)

这是我被机器人遥操数据坑多了以后写的一个本地小工具。

平时录完几百条轨迹，最怕里面偷偷混着几条相机冻帧、传感器突然抽一下、开头结尾几十秒没动弹的废片；或者把两天录的 LeRobot 数据合到一起，一进训练就报时间戳错误。RoboData 跑在你自己电脑上，**绝不动原文件**——先把可疑轨迹排到最前面，能修好的尽量救回来，顺手还能 4×/5× 多机位回放、掐头去尾再导出。

- **真测过，能修比全删强**：在 3D 双臂 ALOHA 上用官方 `ACTPolicy` 换 3 个种子重训，脏数据硬训最好只有 **`20.0%`**，把有问题的一律删掉能到 `42.0%`，而让 RoboData 自动修好留下来，能拉到 **`48.0%`**（三次实验每次都刚好高 6 个百分点，全程平均 `39.2%` vs `30.8%`）。
- **不折腾你的训练环境**：纯 Python 直接读 **LeRobot v2/v3、HuggingFace、HDF5、RLDS（不用装 TensorFlow）、ROS 2 `.mcap`（支持双臂多 Topic 自动对齐）、ROS 1 `.bag`（不用装 ROS 1，录崩的残包也能救）**。9 个公开数据集都在**半秒内**打开，1,000 条轨迹也就 `1.43 秒`、多占 `38 MB` 内存。
- **一行命令直接用（`v2.1`）**：独立隔离安装，不碰你机器上的 ROS 2 / PyTorch / `numpy 1.26`。自带轻量化中英双语界面（~890 KB 前端产物），支持 4×/5× 不卡顿播放、毛刺修复前后波形叠图、多核并行导出、轻量 3D 轨迹，以及断网也能退回规则跑的可选 VLM 助手。

![RoboData Studio 15 秒实操工作流演示](docs/assets/robodata-studio-demo.gif)
*15 秒实录：只读秒开数据 → 自动体检排序 → 一键修毛刺并叠出前后波形对比 → 零拷贝导出。*

![3D 双臂 ALOHA 同场景 2×2 闭环对比（保留位姿 #1042）](docs/assets/aloha-3d-2x2-eval1042.gif)
*同一个测试场景（`#1042`）四组同台对比：上面两格，脏数据硬训和「有问题直接删」都没把方块交接过去；下面两格，RoboData 修好救回来的模型和全纯净数据一样，稳稳完成了交接。*

```bash
# 推荐：独立隔离安装（不干扰你现有的 ROS 2 / PyTorch / numpy 1.26 环境）
uv tool install "robodata-workbench[all]"   # 或者：pipx install "robodata-workbench[all]"
robodata open demo                          # 断网打开内置 2.16 MB 真实 SO-101 双摄小样本
robodata open /path/to/data                 # 只读打开你自己的目录，绝不改源文件
```

<details>
<summary>pip 安装、两天数据合并命令、按需精简安装与升级</summary>

如果想用 `pip`，建议放在独立虚拟环境里（兼容 `numpy>=1.26,<3` 和 `pyarrow>=16,<26`）：

```bash
pip install "robodata-workbench[all]"
```

把不同天采的 LeRobot 数据合到一起（绕开 `lerobot#5576` / `#3177` 时间戳报错）：

```bash
robodata merge ./day1_am ./day2_pm -o ./merged_v3 \
  --camera-remap 1:observation.images.cam_top=observation.images.cam_high \
  --min-frames 16 --val-ratio 0.1
```

- `pip install robodata-workbench` — 只要命令行质检
- `pip install "robodata-workbench[web]"` — 命令行 + 浏览器界面（不用装 Node.js）
- `pip install "robodata-workbench[formats]"` — 加上纯 Python `h5py`、`mcap`、`mcap-ros2-support`
- `pip install --upgrade --force-reinstall --no-cache-dir "robodata-workbench[all]"` — 干净升级（自动清旧缓存，绝不动 `exports/`）

</details>

---

## 一、遇上有毛病的数据，干嘛不直接全删了？

我一开始也图省事，看到有毛刺、缺尾帧的轨迹就整条扔掉。可真机遥操每一条都是人戴着设备一点点采出来的，一刀切删下来，动不动半天白干。

为了搞清楚「修好留下来」到底值不值，我拿 **HuggingFace 官方原版 LeRobot**（`ACTPolicy` / `DiffusionPolicy`）在云端认真比了一轮，特意加了个公平的 **「有问题直接全删」对照组（Arm D）**——它和 RoboData 一样会裁掉头尾发呆，只是遇到单帧毛刺、相机尾差或硬故障，一律直接扔掉不挽救。清洗时**不给工具任何答案**。

### 1. 双臂抓方块：3D ALOHA（换 3 个随机种子重训）

| 怎么处理这批数据 | 留下的轨迹 | 最好成功率 | 三次分别（`42 / 102 / 202`） | 全程平均 | 训到一半（`10k`） | 抖动（越低越稳） |
|---|---:|---:|:---:|---:|---:|---:|
| **A · 原始脏数据** | 56 条 | 20.0% ± 3.5% | `22% / 22% / 16%` | 11.8% | 12.0% | 45.1 rad/s² |
| **D · 有问题直接全删** | 26 条 | 42.0% ± 10.0% | `42% / 32% / 52%` | 30.8% | 28.7% | 37.3 rad/s² |
| **B · RoboData 自动修好留下来** | **40 条** | **48.0% ± 10.0%** | **`48% / 38% / 58%`** | **39.2%** | **42.0%** | **37.9 rad/s²** |
| **C · 全纯净数据（参考天花板）** | 40 条 | 56.0% ± 12.0% | `56% / 44% / 68%` | 48.7% | 51.3% | 35.5 rad/s² |

说白了就是：脏数据直接硬训基本废了（全程平均才 `11.8%`）；全删掉能好一大截，但因为一口气扔掉了 14 条本来能修的轨迹，手里只剩 26 条，学得慢、上限也矮。RoboData 花 **`36.8 秒`** 把 8 处单帧毛刺和 6 处尾帧缺帧修好留下来（坏片零漏检、零误删），三次重训里**每一次最好成绩都刚好比「直接删」高 6 个百分点**，追回了纯净上限的 **`85.7%`**。

> <sub>复核口径：官方 `ACTPolicy`（`480×640`，L4 `bf16`，每组训 `20,000` 步，每 `5k` 步测 50 个固定场景，`N = 150`/节点，`5k–20k` 合计 `600` 次；以下 3 赛道基于 `v1.6.1` 跑完，核心 17 条规则与 `v2.1` 一致）。零答案坏片检出 `100% F1`（`16/16, FP=0`）。双侧 Wilcoxon 检验：vs 脏数据峰值 `p = 9.61e-8`、全节点 `p = 3.54e-28`；vs 直接删峰值 `p = 0.208`、全节点 `+8.3 pp (p = 4.64e-4)`、`10k` 步 `+13.3 pp (p = 0.0039)`；vs 纯净上限峰值 `p = 0.077`。</sub>

![3D 双臂 ALOHA 三种子学习曲线、峰值成功率与平滑度](docs/assets/aloha-3d-3seed-benchmark.png)

### 2. 推 T 块（2D PushT）和真机抓取（SO-101）

- **2D PushT（`DiffusionPolicy`，50 个固定场景，20k 步，T4）**：没误删一条好数据（`FP = 0`），救回 `45` 条毛刺和 `24` 条尾差。推块重合度最高到 **`69.3%`**（15k 步；20k 步 `67.8%`，追回纯净上限 `88.4%`），高于脏数据（`55.1% / 60.7%`）和直接删（`61.4% / 59.2%`），动作也更稳（抖动 `599.5` vs `616.3 / 660.5`）。
- **真机 6-DoF SO-101（`ACTPolicy`，双摄 `480×640`，8k 步，10 条没见过的真机轨迹）**：零答案检出 `93.3% F1`（`TP=14, FP=0, FN=2`），救回 `11` 条毛刺和 `6` 条尾差。对比**直接删（Arm D）**，4 项误差指标全赢（`L1 4.59° vs 4.80°`、`RMSE 7.67° vs 8.09°`、`最差 1% 跳变 29.17° vs 31.27°`、抖动 `492.6 vs 504.2 deg/s²`）；比起脏数据，真机最怕的极端大跳变更低（`RMSE 7.67° vs 7.81°`、`p99 29.17° vs 30.58°`）。
  > **有个挺坑人的发现**：只看平均误差（`L1`）时，脏数据（`4.40°`）看着居然和纯净数据（`4.32°`）差不多——就好像平时考 90 分、偶尔交一次白卷，看中位数根本看不出来。但一看 `RMSE` 和最差 1%（`p99`），毛刺立刻露馅；真放到闭环里连着动，抽那么一下整条任务就废了。

<details>
<summary>展开 PushT 与真机 SO-101 对比图</summary>

![2D PushT 4 组 DiffusionPolicy 对比图](docs/assets/pusht-2d-benchmark.png)

![真机 SO-101 4 组 ACTPolicy 对比图](docs/assets/so101-real-benchmark.png)

</details>

> **坦诚说一句口径**：官方仿真集发布前已经人工挑得很干净（`lerobot/pusht` 扫出来 `100.0` 分，`aloha_sim` `99.5` 分），所以闭环对照只能用受控注噪；至于真实数据集里的原生毛病（比如官方真机 `lerobot/svla_so101_pickplace` 本身就有 `13.8%` 头尾发呆和 `3` 处单帧毛刺），零注噪的实测追踪放在 [docs/BENCHMARKS_CLOUD.md](docs/BENCHMARKS_CLOUD.md)。

### 3. 四种格式转成 LeRobot v3.0 有多快？（`640×480`，Colab L4）

| 原始格式 | 转换速度 | 用时 | 时间漂移 | 官方 `LeRobotDataset` 回读 |
|---|---:|---:|---:|:---:|
| ALOHA HDF5（双摄） | 58.6 img/s | 13.66 s | 0.000 s | 通过（`400` 帧） |
| RLDS（`.tfrecord.gz`，不用装 TF） | 50.3 img/s | 7.95 s | 0.000 s | 通过（`400` 帧） |
| ROS 2 `.mcap`（纯 Python） | 48.6 img/s | 8.22 s | 0.000 s | 通过（`400` 帧） |
| ROS 1 `.bag`（`bz2`，不用装 ROS 1） | 62.1 img/s | 6.44 s | 0.000 s | 通过（`400` 帧） |

*注：`v2.1.2` 之后本地又补了多核并行导出，16 核机器上 ALOHA HDF5 可再提速 `3.12×`，LeRobot v2.1 `2.22×`，带缩放/降帧的 v3.0 `1.78×`。*

**自己复现：** [完整统计与置信区间](docs/BENCHMARKS_CLOUD.md) · [![Open ALOHA Notebook](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/blob/main/notebooks/colab_01_aloha_and_export_bench.ipynb) · [PushT Notebook](https://colab.research.google.com/github/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/blob/main/notebooks/colab_02_pusht_diffusion.ipynb) · [SO-101 Notebook](https://colab.research.google.com/github/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/blob/main/notebooks/colab_03_so101_real_vla.ipynb)

---

## 二、写这个工具时，我踩过的 6 个坑

很多地方一开始我也图快写了最简单的版本，结果拿真机数据一跑就翻车。整个流程分成「先读表格秒开」和「后台异步扫视频」两条线，绝不动源文件：

```mermaid
flowchart LR
    IN["6 种只读源: LeRobot / HF / HDF5 / RLDS / MCAP / ROS1 bag"]
    S1["第一步 秒开表格: PyArrow + NumPy, 首屏不到半秒"]
    S2["第二步 后台扫视频: 解码 / 黑屏 / 冻帧, 扫完一条刷一条"]
    Q["排查与修复: 17 项检查 / 同类比对 / 单帧毛刺修复 / 尾差对齐"]
    OUT["安全导出: 硬链接分片合并 / LeRobot v3·v2.1·HDF5 / 新 stats.json"]
    IN --> S1 --> Q
    IN --> S2 --> Q
    Q --> OUT
```

1. **传感器突然抽一下，不能直接拿 95% 分位一刀切**（[spike_repair.py](robodata/studio/spike_repair.py) · [channel_semantics.py](robodata/studio/channel_semantics.py)）
   遇到短轨迹（比如只有 8 帧），大毛刺自己就能把 95% 门槛抬飞，直接漏检。现在会先把「上一帧正常、这一帧窜飞、下一帧又乖乖回来」的点挪开，再算正常手速；而且只敢修孤立的单帧跳点，连续乱跳的直接标红留给你看。`v2.1` 还按通道语义分开处理：四元数走 SLERP 球面插值、欧拉角先绕回最短弧、开关型夹爪绝不瞎算「半开合」，时间轴上还能一键叠出修复前后的曲线对比。

2. **文件一点没坏，但机械臂压根没抓到**（[outcome_triage.py](robodata/studio/outcome_triage.py)）
   画面清晰、帧率齐整，不代表这条能拿去训——中途放弃、抓空了、滑掉后反复重抓，纯查文件坏没坏根本看不出来。我把同一个任务的轨迹放一块儿比：特别短的、别人夹爪都合上了它全程没动的、快结束时一直反复重抓的、终点离附近同类太远的（`v2.1.1` 改成看 k-NN 近邻，多工位任务也不会误伤正常副工位），全顶到最前面。**只置顶，绝不偷偷替你删。**

3. **两天录的数据合一起，一训就报 `FrameTimestampError`**（[merge.py](robodata/studio/merge.py)）
   周一和周二录的 MP4，底层时间刻度经常对不上（`lerobot#5576` / `#3177`），硬拼成一个大视频，接缝处时间戳就歪了。干脆不硬拼——默认用 `safe_sharded` 硬链接分片分开存，不重编码也不占双倍硬盘，顺带把改名的相机（比如 `cam_top` → `cam_high`）对齐，重算干净的 `meta/stats.json`。

4. **为了看一眼数据，别把训练环境搞炸**（[ros1_bag_loader.py](robodata/studio/ros1_bag_loader.py) · [rlds_loader.py](robodata/studio/rlds_loader.py) · [mcap_mapping.py](robodata/studio/mcap_mapping.py)）
   算法机上的 CUDA 和 Python 都很娇贵，如果瞄一眼 `.bag` 或 `.tfrecord` 还得硬装 ROS 1 或 2 GB TensorFlow，换我自己都懒得用。所以用纯 Python 直接把 RLDS 和 ROS 1 包读了出来，还顺手加了顺序扫描——录一半按 `Ctrl+C` 崩掉、没写完尾巴的 `.bag` 残包也能救。`v2.1.3` 又补了嵌套目录自动扫描与双臂多 Topic 的 ROS 2 `.mcap` 对齐，200 Hz 关节能直接按 15 Hz 主相机时钟对齐，不再把同一张图重复十几遍。

5. **4 倍 / 5 倍速多机位回放，以前动不动冻死**（[LatestFrameImage.tsx](frontend/src/studio/components/LatestFrameImage.tsx) · [useStudioPlayback.ts](frontend/src/studio/useStudioPlayback.ts)）
   每 16 毫秒硬改 `<img src>` 会把还在路上的请求全掐断，顺手堵死浏览器的 6 个并发连接；狂改 `<video>.currentTime` 还会把硬件解码器锁死。`v2.1.0` 给逐帧图加了单通道离屏加载（自动跳过过期中间帧直追最新帧）、同帧 HDF5 多路相机共享预热，再给 MP4 加上 `!seeking` 和冷却保护，高倍速拖拽终于顺手了。

6. **想看 3D 轨迹和用 AI 帮忙，但不逼你装大包、也不逼你充 Key**（[spatial_viz.py](robodata/studio/spatial_viz.py) · [vlm_engine.py](robodata/studio/vlm_engine.py)）
   懒得为了小视口塞进整个 Three.js，就自己用离屏缓存 Canvas 画了 3D 轨迹，配上 NumPy 深度伪彩。AI 助手走通用的 OpenAI 兼容 REST 接口（本地 Ollama / vLLM、云端 Qwen-VL / Gemini 都能接），每条轨迹挑 4 个关键帧拼成一张四宫格发过去，省大约四分之三 Token。不填任何 Key？自动退回本地规则搜索与复核，断网照常用。

---

## 三、打开软件实际长这样

下面三张图是本地打开内置 2.16 MB 真实 SO-101 样本截的（中英文可在界面里一键切换；静态图截自 `v2.0.1`，`v2.1` 进一步把顶栏收拢进「工具箱」下拉菜单、删了 `12,000+` 行旧代码，前端打包瘦身到 ~890 KB）：

**1. 专业模式：左边按毛病排序，中间双摄同步，底下红线直接指着第 101 帧毛刺，右边能拖 3D 轨迹和深度伪彩（首屏打开 `113 ms`）**
![RoboData 专业模式、3D PCA 轨迹与 Turbo 伪彩](docs/assets/studio-v201-pro-3d.png)

**2. 体检总览（新手默认页）：默认只勾上「裁剪发呆」和「修复飞点」，「剔除异常」故意空着，怕手滑删掉好数据**
![RoboData 体检总览与 17 项规则实时状态](docs/assets/studio-v201-overview.png)

**3. 可选 AI 助手：能接本地或云端视觉模型；不填 API Key 时直接离线按规则搜「毛刺」「发呆」**
![RoboData VLM 助手离线运动学降级模式](docs/assets/studio-v201-vlm-triage.png)

<details>
<summary>再看一版 10 秒旧版操作录屏</summary>

![RoboData Studio 操作录屏](docs/assets/studio-demo-v13.gif)

</details>

### 跟平时常见做法比一下

| | 自己写零散脚本 | LeRobot 原生 CLI | 商业云平台 | **RoboData（MIT）** |
|---|---|---|---|---|
| 数据放哪 | 本地 | 本地 | 要传云端 | **本地，绝不动源文件** |
| 支持格式 | 来一个写一个 | 仅 LeRobot | 看平台 | **LeRobot v2/v3、HF、HDF5、RLDS、MCAP、ROS 1 bag** |
| 看片和修片 | 人工抽几条 | 基础校验 | 网页播放 | **17 项检查 + 毛刺/尾差挽救 + 3D 轨迹 + 可选 VLM** |
| 合并和导出 | 容易写歪 | 易踩 `#5576/#3177` | 平台导出 | **硬链接分片合并 + v3.0 / v2.1 / HDF5 + 并行导出** |

**坦诚说边界**：它就是个顺手的单机本地工具，没有多人协作的云端后台（团队交接可以传 `recipe.json` 配方、共享 NAS 目录或直接交导出包）。支持 **Python 3.10–3.12**，CI 跑在 Windows、macOS（Apple Silicon）和 Ubuntu 上。

---

## 四、接下来打算做什么 & 一起交流

接下来会继续把这套本地工具往顺手和省心方向补齐：`v2.2` 做 **Python SDK 和 HuggingFace 质量徽章**，`v2.3–v2.4` 做 **多源数据混配和 `robodata watch` 边采边检**，`v3.0` 往 **真机评测失败反查训练数据** 走。

- **完整路线图**：[docs/ROADMAP.md](docs/ROADMAP.md)
- **想让我免费帮你扫一份公开数据集，或者适配你们机器人的 HDF5 / MCAP 结构？** 直接丢到 [Discussions #24](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/discussions/24) 或提 [Issue](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/issues)，看到就会帮着配。
- **v2.2 需求投票**：[Discussions #25](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/discussions/25)
- **想顺手提个格式预设或检查规则**：看 [CONTRIBUTING.md](CONTRIBUTING.md)。
- **小红书「具身数据交流群」**：欢迎打开小红书扫码进来聊天，吐槽真机数采、洗数据、LeRobot 合并踩过的坑（二维码有效期至 `2027-01-08`，过期了直接走上面的 Discussions 喊我更新）：

<img src="docs/assets/community-xhs-group-qr.jpg" alt="小红书 具身数据交流群 二维码" width="220" />

---

<details>
<summary>展开看：17 项内置检查明细、9 个公开集抽查结果、GitHub Action 配置</summary>

- **表格与时间（8 项）**：`required_fields`、`row_count`、`episode_identity`、`vector_shape`、`numeric_finite`、`frame_index`、`timestamp_monotonic`、`timestamp_interval`
- **物理信号（2 项）**：`signal_non_static`、`signal_step_spike`
- **视频画面（每路相机 3 项）**：`video_decode`、`video_frame_count`、`video_timestamp_mapping`
- **遥操质量（4 项）**：`head_tail_idle`、`high_action_jerk`、`gripper_chatter`、`camera_blackout_or_freeze`
- **9 个固定 SHA 公开集抽查**（`389` 条 / `84,566` 帧）：全部在 `< 500 ms` 内打开，**21.3%**（`83/389`）带着能裁掉的头尾发呆帧（官方 `lerobot/svla_so101_pickplace` 占 `13.8%`，有个社区 SO-101 集甚至占了 `47.6%`）。明细见 [docs/PUBLIC_STUDIO_AUDIT.md](docs/PUBLIC_STUDIO_AUDIT.md)。

```yaml
- uses: MAHONGHAO1/Embodied-AI-Data-Processing-Platform@main
  with:
    data-root: datasets/my-lerobot-run
    source: so100
    format: sarif
    fail-on-incomplete: "true"
```

退出码：`0` 通过 · `2` 加载失败 · `3` 发现异常 · `4` 检查不完整（`--fail-on-incomplete`） · `1` 运行报错。

</details>

---

## 其他文档

[English README](README.md) · [路线图](docs/ROADMAP.md) · [贡献指南](CONTRIBUTING.md) · [完整云端实验报告](docs/BENCHMARKS_CLOUD.md) · [公开集抽查](docs/PUBLIC_STUDIO_AUDIT.md) · [规则说明](docs/RULES.md) · [数据契约](docs/DATA_CONTRACT.md) · [CI 门禁](docs/CI_INTEGRATION.md) · [更新日志](CHANGELOG.md) · [MIT 协议](LICENSE)
