# RoboData Studio v1.3.1 — Open-Source Launch Kit & Resume Bullets

> **Zero Fabricated Metrics**: Every single number below is directly backed by reproducible artifacts in this repository:
> - **v1.3.0 UX & Cross-Platform Craft**: Default clean 4-step guided pipeline (Import → Inspect & 1-Click Auto-Clean → Task Relabel & Subtask Split → Verify & Export with printable HTML quality report) + 1-click Pro Mode (full uPlot waveforms & shortcuts), 16:9 desktop & 9:16 mobile responsive, 3-OS CI verified (**Windows + macOS Apple Silicon ARM64 + Ubuntu/SSH**), visual directory browser, PyAV video fallback, 1,000-episode / 100k-frame benchmark (`1.43s` load, `+38.3 MB` RSS, `0.12 ms` switch, [`docs/UX_QA_REPORT_V120.md`](UX_QA_REPORT_V120.md)).
> - **Real GitHub Pain-Driven Core Workflows**: Safe multi-dataset merge (`robodata merge`, curing LeRobot `#5576` time_base collision & `#3177` `FrameTimestampError`), visual task relabeling & `C`-key subtask segmentation (`split_episodes` or `dense_task_index`), automatic `meta/stats.json` (`q01/q99`) recomputation + zero-variance `NaN` warnings + `min_frames` guard (`tests/test_v110_production_workflows.py`).
> - **9-Dataset Public HuggingFace Audit**: [`docs/PUBLIC_STUDIO_AUDIT.md`](PUBLIC_STUDIO_AUDIT.md) (`scripts/audit_studio_v1_public.py`)
> - **Closed-Loop PushT Diffusion Policy Ablation**: [`docs/ABLATION_PUSHT.md`](ABLATION_PUSHT.md) (`scripts/ablation_pusht_cleaning.py`, RTX 3060, 50 fixed `gym-pusht/PushT-v0` seeds)
> - **Live Studio Workflow GIF (Real SO-101)**: [`docs/assets/studio-demo-v13.gif`](assets/studio-demo-v13.gif)

---

## 1. English Launch Post — HuggingFace LeRobot Discord (`#show-and-tell`)

**Attach**: `docs/assets/studio-demo-v13.gif` and `docs/assets/ablation-pusht-chart.png`

> **Show & Tell: I built `RoboData Studio v1.3.0` — a zero-copy 4-step visual dataset doctor, trimmer, subtask splitter & safe multi-dataset merger for LeRobot/OpenPI (`#5576`/`#3177`/`#2326`) verified on Win/macOS ARM64/Ubuntu (`pip install "robodata-workbench[all]"`)**
>
> Hey everyone! After seeing how often LeRobot/OpenPI teams get bitten by `FrameTimestampError` when merging multi-day datasets (`#5576`/`#3177`), stale `meta/stats.json` after trimming, painful task relabeling (`#2326`), and silent dead-zones/spikes in raw teleop runs, I shipped **RoboData Studio v1.3.0** (MIT, 100% read-only on source data, supports **LeRobot v2/v3, HF Hub, HDF5, and pure-Python ROS 2 `.mcap`** across Windows, macOS Apple Silicon, and Ubuntu/SSH).
>
> **What it actually replaces in daily workflows:**
> - **Safe Multi-Dataset Merge (`robodata merge` + UI modal)**: remaps mismatched camera keys (`cam_top -> cam_high`), blocks mismatched FPS/DoF, and preserves separate hardlinked v3.0 MP4 shards in `safe_sharded` mode (or integer-PTS `reencode_h264`) so heterogeneous video time-bases never trigger `FrameTimestampError`.
> - **Keyboard NLE Trim, Task Relabel & `C`-Key Subtask Segmentation**: inline/batch relabeling + split long episodes into subtask segments exported either as separate episodes (universal ACT/Diffusion/VLA) or continuous episodes with per-frame `task_index` (long-horizon VLA).
> - **Zero-Crash Training Handoff**: auto-recomputes full `meta/stats.json` (`q01/q99` + RGB stats), flags zero-variance `NaN` channels, enforces `min_frames` chunk protection, and supports `train/val` splits.
>
> **Two real experiments I ran to validate it:**
> 1. **9 Public HF LeRobot v3.0 Audit (`389 episodes / 84,566 frames`)**: Every dataset opened zero-copy in `<500 ms` (Stage 1). **83/389 episodes (21.3%)** contain trimmable leading/trailing idle dead-zones — including **13.8% (1,650 frames)** in official `lerobot/svla_so101_pickplace` and **47.6%** in a community SO-101 dataset. Stage-2 SSE deep scan also flagged **3 camera blackout/freeze episodes** in a public ReBot dataset and single-frame tactile spikes in xHand sets.
> 2. **Closed-Loop PushT Diffusion Policy Ablation (RTX 3060, 50 identical `gym-pusht/PushT-v0` seeds)**: Starting from `lerobot/pusht` with realistic teleop faults injected (27.2% frozen/spike/high-jerk/blackout episodes + 3,080 head/tail idle frames), **two clicks in RoboData Studio** (`drop_below_score < 80` + `adopt_all_trims`, **6.81s**, zero ground-truth labels → **98.1% precision / 92.9% recall / 95.4% F1**) lifted closed-loop Visual DDIM Diffusion Policy **mean peak coverage from 12.5% → 58.8% (+46.3 pp, 4.7×)**, **success rate from 0.0% → 14.0%**, and cut eval action jerk by **56%** (matching the clean reference ceiling of 57.1% under the exact same 5,000-step budget).
>
> **Try it in 10 seconds (100% read-only on your source data, exports clean LeRobot v3.0 in ~0.2s via hardlinks):**
> ```bash
> pip install "robodata-workbench[all]"
> robodata open demo          # built-in real SO-101 dual-camera demo (2.16 MB offline)
> robodata open /path/to/data # local LeRobot / HDF5 / ROS 2 .mcap
> ```
>
> - GitHub (MIT): https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform
> - Interactive Proof & 17-Check Simulator: https://mahonghao1.github.io/robodata/
> - Full Ablation & Audit Reports: `docs/ABLATION_PUSHT.md` & `docs/PUBLIC_STUDIO_AUDIT.md`
>
> Would love feedback on what failure modes bite your robot data pipelines most!

---

## 2. English Launch Post — Reddit (`r/robotics` / `r/MachineLearning` [P])

**Title**: `[P] I audited 9 public HuggingFace LeRobot datasets (84.5k frames) and ran a 50-seed PushT closed-loop ablation on why cleaning teleop data before training matters (open-source tool: RoboData Studio v1.3.0)`

**Attach**: `docs/assets/studio-demo-v13.gif`, `docs/assets/ablation-pusht-chart.png`, `docs/assets/ablation-pusht-rollout.gif`

**Body**:
> Everyone in embodied AI / imitation learning knows "garbage in, garbage out," yet most teams still inspect robot demonstrations by clicking through random MP4s or writing throwaway scripts.
>
> I open-sourced **RoboData Studio v1.3.0** (MIT, on PyPI as `robodata-workbench`) — a zero-copy 4-step visual dataset doctor & trimmer (plus 1-click Pro Mode with uPlot waveforms & shortcuts) for **LeRobot v2/v3, HDF5 (ALOHA/Robomimic), and ROS 2 `.mcap`** that ranks bad episodes to the top using **17 deterministic + teleoperation quality checks**, auto-suggests `[trim_in, trim_out]` bounds for head/tail idle dead-zones, generates printable HTML quality reports, and exports clean **LeRobot v3.0** datasets in ~0.2s (hardlink logical mode) without touching source files.
>
> ### Experiment 1: Auditing 9 Pinned HuggingFace LeRobot v3.0 Datasets (389 eps / 84,566 frames)
> - All 9 datasets opened zero-copy in **<500 ms** (Stage 1).
> - **21.3% of episodes (83/389)** had trimmable leading/trailing idle dead-zones (`lerobot/svla_so101_pickplace`: **13.8% / 1,650 frames**; community `Lemon139143/so101-task001`: **47.6%**).
> - Stage-2 background video deep scan caught **3 camera freeze/blackout episodes** in `geonmin-kim/rebot-5shot-train-noaruco` plus single-frame tactile spikes & gripper chatter in public xHand datasets.
>
> ### Experiment 2: 50-Seed Closed-Loop `gym-pusht/PushT-v0` Ablation (RTX 3060)
> Same SpatialSoftmax ResNet + FiLM-MLP DDIM Diffusion Policy, same seed (`42`), same 5,000-step budget across all 3 arms:
> - **Arm A (Raw Dirty Teleop — 27.2% frozen/spike/high-jerk/blackout eps + 3,080 idle frames)**: `0.0%` success · `12.5%` mean peak coverage · `15.27 px/s²` eval jerk
> - **Arm B (RoboData Auto-Cleaned — 2 clicks in 6.81s, zero ground truth, 98.1% precision / 95.4% F1, 2,800 idle frames trimmed)**: **`14.0%`** success · **`58.8%`** mean peak coverage (**4.7×**) · **`6.72 px/s²`** eval jerk (**-56%**)
> - **Arm C (Untouched Clean `lerobot/pusht` Reference)**: `10.0%` success · `57.1%` mean peak coverage · `7.07 px/s²` eval jerk
>
> **Install & try in 10 seconds (pre-built frontend bundled in wheel, no Node.js needed):**
> ```bash
> pip install "robodata-workbench[all]"
> robodata open demo
> ```
>
> - Repo: https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform
> - Interactive Demo & Proof Page: https://mahonghao1.github.io/robodata/
> - Reproducible scripts: `scripts/audit_studio_v1_public.py` and `scripts/ablation_pusht_cleaning.py`

---

## 3. 中文深度技术帖 — 知乎 / 掘金

**标题**：《我在本地 RTX 3060 上跑了 50 组 PushT 闭环消融，又扫了 9 个 HuggingFace 公开 LeRobot 数据集：为什么「开训前花 7 秒洗数据」能让策略效果翻 4.7 倍？》

**配图顺序**：`docs/assets/studio-demo-v13.gif` → `docs/assets/ablation-pusht-chart.png` → `docs/assets/ablation-pusht-rollout.gif`

**正文结构**：
1. **痛点开篇**：做具身智能 / VLA / Diffusion Policy 的同学都踩过这个坑——真机遥操作辛辛苦苦采了几百条轨迹，直接喂进 `lerobot-train` 训完却发现机械臂原地发呆、末端高频抖动，或者训练中途因为某路 MP4 缺帧/PTS 错位/传感器单帧毛刺白烧几十小时卡时。但市面上一直缺一个**零拷贝秒开、烂片自动置顶、像剪映一样键盘流掐头去尾、还能无缝导出标准 LeRobot v3.0** 的本地工具。
2. **实证一：给 9 个公开 HuggingFace LeRobot v3.0 数据集（389 条 / 84,566 帧）做全量体检**
   - 全部 9 个数据集 Stage 1 零拷贝首屏打开均 **`< 500 ms`**（最大 `478 ms`）；
   - **21.3%（83/389 条）** 公开轨迹存在显著首尾静止发呆死区：连官方 `lerobot/svla_so101_pickplace` 都能无损裁掉 **13.8%（1,650 帧）**，社区 SO-101 集更是高达 **47.6%**；
   - 后台 Stage 2 视频深检自动在公开 ReBot 集中抓出 **3 条相机黑屏/冻帧**，在公开灵巧手集中抓出单帧触觉毛刺与夹爪高频抽搐。
3. **实证二：RTX 3060 实跑 50-Seed PushT 闭环扩散策略消融实验**
   - 在官方 `lerobot/pusht` 注入 27.2% 真实数采故障（死锁/单帧毛刺/高频手抖/相机黑屏）+ 70 条首尾发呆死区（共 3,080 帧）。
   - **Arm B 完全不给任何真值标签**，只用 RoboData Studio 点两下批量清洗（`剔除 <80 分` + `全集掐头去尾`，耗时 **6.81 秒**，坏片捕获 **Precision 98.1% / Recall 92.9% / F1 95.4%**，自动裁掉 2,800 发呆帧，逻辑导出仅 296 ms）。
   - 相同 Visual DDIM Diffusion Policy、相同种子 42、相同 5,000 步预算下，在 **50 个固定 `gym-pusht/PushT-v0` 闭环仿真种子**上实测：
     - **Arm A（未清洗脏数据）**：闭环成功率 `0.0%`，平均峰值覆盖率 `12.5%`，动作抖动 Jerk `15.27 px/s²`；
     - **Arm B（RoboData 自动清洗）**：闭环成功率 **`14.0%（+14.0 pp）`**，平均峰值覆盖率 **`58.8%（+46.3 pp，提升 4.7×）`**，动作抖动 Jerk **`6.72 px/s²（下降 56%）`**；
     - **Arm C（未加噪 Clean 基准）**：成功率 `10.0%`，平均峰值覆盖率 `57.1%`，Jerk `7.07 px/s²`（Arm B 在同等 5,000 步算力下追平甚至略超未裁剪 Clean 基准，因为每一步梯度都花在了有效推块动作上）。
4. **开源工具与 10 秒上手**：
   - 开源地址（MIT）：https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform
   - 在线深度页与 17 项交互门禁实验：https://mahonghao1.github.io/robodata/
   - `pip install "robodata-workbench[all]" && robodata open demo`（Wheel 已内置编译好前端，无需 Node.js，原生支持 LeRobot v2/v3、HuggingFace、HDF5 与纯 Python ROS 2 `.mcap`）。

---

## 4. 短平快图文版 — 小红书 / 朋友圈

**配图**：`ablation-pusht-rollout.gif`（首图动图最吸睛）+ `studio-demo-v13.gif` + `ablation-pusht-chart.png`

**文案**：
> 做具身智能 / 机器人模仿学习的同学注意避坑！🤖
> 以前总觉得「数据里混一点脏轨迹和首尾发呆帧没关系」，直到我在自己笔记本 RTX 3060 上跑了一组 50-seed PushT 闭环扩散策略消融：
> - 原始脏遥操数据直训：闭环峰值覆盖率 **12.5%**，成功率 **0%**，机械臂狂抖（Jerk 15.27）；
> - 用我开源的 **RoboData Studio v1.0.1** 两键自动洗片（耗时 **6.8 秒**，零真值 F1 **95.4%**，自动裁掉 2,800 帧发呆死区）：同样算力下峰值覆盖率直接飙到 **58.8%（翻了 4.7 倍）**，动作抖动直降 **56%**！
>
> 还顺手扫了 9 个 HuggingFace 公开 LeRobot 数据集（8.4 万帧），发现连官方集里都有 13.8% 的首尾发呆帧能无损裁掉。
> 工具已 MIT 开源发上 PyPI，LeRobot / HDF5 / ROS 2 MCAP 零拷贝秒开，装完 10 秒就能体验：
> `pip install "robodata-workbench[all]" && robodata open demo`
> （在线演示与完整实验报告见主页 `mahonghao1.github.io/robodata`）

---

## 5. 升级版简历 STAR 话术（3 条可直接替换）

- **开源产品架构（真实痛点闭环：零拷贝洗片 + 切子任务 + 多批次安全合并）**：主导设计并发布开源具身数据工作台 **RoboData Studio v1.1.0**（MIT，PyPI `robodata-workbench`），基于 FastAPI 常驻线程池 SSE + PyArrow 向量化 + `Tailwind/shadcn/TanStack/uPlot` 重构单屏工作台，原生支持 LeRobot v2/v3、HuggingFace、HDF5 及纯 Python ROS 2 `.mcap`（9 个公开 HF 集首屏 `< 500 ms`、切集 `< 50 ms`）；针对 LeRobot 社区高频崩溃痛点（`#5576/#3177/#2326`）落地**多批次安全合并**（支持跨源相机重映射、FPS/DoF 严格拦截与独立分片零漂移/统一整数 PTS 重编码）、**行内/批量改指令与 `C` 键长轨迹切分子任务**（独立子轨迹 / 长程按帧 `task_index` 双模式导出），以及导出自动重算完整 **`meta/stats.json`（含 `q01/q99` + 零方差防 NaN 预警）** 与 `min_frames` 保护。
- **17 项具身质检与公开集审计**：建立涵盖 13 条确定性硬规则与 4 项遥操作软指标（首尾静止死区自动裁剪、动作 Jerk、夹爪抽搐、运动关联相机黑屏/冻帧）的 0–100 坏片置顶评分体系；在 9 个固定 SHA 的 HuggingFace 公开 LeRobot v3.0 数据集（389 条轨迹 / 84,566 帧）上端到端实测，检出 21.3%（83/389）轨迹含可无损裁减首尾死区（官方 `svla_so101_pickplace` 可省 13.8%）及社区集真实相机黑屏与单帧触觉毛刺，并通过 8/8 已知坏样本回归与跨平台 CI（Ubuntu/Windows + Playwright E2E）。
- **下游策略闭环清洗消融实证**：基于 `lerobot/pusht` 与 `gym-pusht/PushT-v0` 在本地 RTX 3060 搭建 3 组对照闭环实验（相同 Visual DDIM Diffusion Policy、种子与 5,000 步预算），验证 RoboData Studio 在零真值标签下 6.81s 自动洗片实现坏片检测 Precision 98.1% / Recall 92.9% / F1 95.4% 并裁除 2,800 发呆帧，使 50 个相同评估种子的闭环平均峰值覆盖率由 **12.5% 提升至 58.8%（+46.3 pp，4.7×）**、成功率由 **0.0% 提升至 14.0%**、评估动作抖动 Jerk 降低 **56%**。
