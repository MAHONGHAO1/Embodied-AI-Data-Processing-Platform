# RoboData v2.2.0 — 社区发帖与对外介绍文案（可直接复制）

所有数据均来自本仓可复现实验（[BENCHMARKS_CLOUD.md](BENCHMARKS_CLOUD.md)、[QC_BENCHMARK.md](QC_BENCHMARK.md)、[PUBLIC_STUDIO_AUDIT.md](PUBLIC_STUDIO_AUDIT.md)），不夸大、不藏边界。

**推荐配图顺序：**
1. `docs/assets/aloha-3d-2x2-eval1042.gif` — **首图首选**（3D 双臂 ALOHA 同场景 4 格闭环动图）
2. `docs/assets/studio-v220-overview.png` — **产品主角图**（v2.2.0 四维具身健康看板 + 工作空间 2D 覆盖热力图 + 23 项规则实时状态）
3. `docs/assets/robodata-studio-demo.gif` — 本地工作台 15 秒实操演示
4. `docs/assets/aloha-3d-3seed-benchmark.png` — 3 种子统计曲线与柱状图

---

## 1. 知乎 / 掘金（一线工程师深度复盘版）

**备选标题：**
- 《为什么训 VLA/ACT 前我不再盲删脏数据？开源一个懂机器人物理与训练毒性的本地质检工作台 RoboData v2.2》
- 《采回来的具身数据到底能不能训？我们把 23 项物理/视觉质检 + 多模态冲突体检做成了一键本地工具》

**正文：**

> 做具身智能模仿学习（ACT / Diffusion Policy / VLA）的团队，现在几乎都卡在同一件事上：**数据采集完 → 进模型训练前** 这最后一公里。
>
> 格式一地鸡毛（ROS 2 `.mcap`、老设备 ROS 1 `.bag`、开源 RLDS / HDF5、训练要 LeRobot v2/v3），更要命的是**好不容易采回来的真机轨迹，一遇到脏帧或异常，行业常规做法居然是“直接整条删”**；或者更惨——格式明明全通过，结果里面混着控制滞后、机械臂卡停、镜头糊片、甚至不同数采员在同一状态下往相反方向拉的多模态冲突，白烧几十小时 GPU 训完策略上真机发呆。
>
> 为此我们开源了 **RoboData (`v2.2.0`, MIT)**：一套 100% 跑在本地、绝不改动原始文件的具身智能数据质检与提纯工作台。单条隔离命令即装即用（不装 ROS 也不装 TensorFlow，绝不冲坏你现有的 PyTorch / ROS 2 环境）：
>
> ```bash
> uv tool install "robodata-workbench[all]"
> robodata open demo
> ```
>
> **三个最硬核的实测亮点：**
> 1. **用下游策略闭环证明“能修则修”确实胜过“发现就删”**：在 3D 双臂 ALOHA 官方 `ACTPolicy`（3 随机种子 × 20k 步、NVIDIA L4）上，零标注自动修复把峰值成功率从 **`20.0%` 拉到 `48.0%`**（`2.40×`），对比“有问题直接整条删”（`42.0%`），3 个种子每次峰值都稳高 **`+6.0 pp`**，全检查点均值高 **`+8.3 pp`**（`N = 600`，`p = 4.64e-4`）。
> 2. **v2.2.0 升级到四维具身专业质检内核（23 项单条规则 + 全局训练毒性诊断，零 OpenCV / 零 SciPy）**：
>    - **物理与控制**：自动区分绝对位置与 Delta 动作空间，检测 **State–Action 控制滞后**、**发指令卡停**、**零配置/按机型关节限位饱和**，并计算时长无关的 **SPARC / LDJ 平滑度**；
>    - **视觉可用性**：在黑屏/冻帧基础上新增 **模糊/失焦、过曝/欠曝、瞬间镜头遮挡/闪爆** 检测，并支持单条 **2 fps 深度视觉精扫**；
>    - **数据集级训练毒性**：检测同任务相近物理状态下的 **多模态动作冲突**（防 BC/ACT 取平均撞墙）、生成 **8×8 工作空间 2D 覆盖热力图**、以及按多样性保留高分代表的去重方案；
>    - **物理可逆一键治**：单帧毛刺按通道语义修（四元数 SLERP / 欧拉角解卷绕 / 离散夹爪保护）、控制滞后一键对齐、高频抖动一键几何保真平滑，支持 Before/After 波形叠图，**导出 LeRobot 时仍保留 ~0.2s 视频硬链接零拷贝通道**。
> 3. **实测检出精度与真机低误报**：6 类可控注入故障全部 **100.0% F1（0 误报）**，并在 8 套真实机器人数据（含原生双臂 ROS 2 MCAP、QuicCollect、真机 SO-101）上跑过误报审计（复现脚本 `scripts/bench_v220_qc_accuracy.py`）。
>
> 坦诚说边界：我们不做多人云端标注 SaaS，也不做采数硬件驱动，专注把单机/产线级「数据体检 → 物理提纯 → 多核转格式/安全合并」做到最顺手。
>
> - GitHub（MIT）：https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform
> - 欢迎直接提 Issue 或来 Discussions 贴你的真机格式/脏数据痛点！

---

## 2. 小红书 / 朋友圈 / 交流群（短平快版）

> 具身智能开训前，别再靠肉眼抽查或盲删脏数据了 🤖
>
> 我们把开源的本地机器人数据后处理工作台 **RoboData** 升到了 **v2.2.0**（MIT 开源，纯本地只读，绝不改原盘）：
> - ✅ **4 维体检看板 + 23 项专业规则**：不止查丢帧黑屏，还能抓 **状态-动作控制滞后、机械臂卡停、关节限位饱和、SPARC 平滑度、镜头模糊/过曝/遮挡**；
> - ✅ **训练集级“毒性”体检**：直接给你画出 **工作空间 2D 覆盖热力图**，还能定位同一状态下动作相反的 **多模态冲突轨迹**（防 BC/ACT 学傻）；
> - ✅ **能修不盲删**：四元数 SLERP 修毛刺 + 一键对齐控制滞后 + 几何保真平滑，ALOHA 3 种子官方 ACTPolicy 实测峰值 **`20% → 48%`**，比直接删坏条高 **`+6.0~+8.3 pp`**；
> - ✅ **6 格式免装 ROS/TF 直开 + 4ms 递归扫 OSS 总目录 + 16 核并行导出**。
>
> 两条命令离线体验内置 SO-101 真机样本（隔离装包，不碰你的训练环境）：
> `uv tool install "robodata-workbench[all]" && robodata open demo`
>
> GitHub 搜：`MAHONGHAO1/Embodied-AI-Data-Processing-Platform`

---

## 3. English — Reddit (`r/robotics` / `r/MachineLearning`) & HuggingFace LeRobot Discord

**Title**: `[P] RoboData v2.2 (MIT): Local read-only embodied dataset QC & refinery — 23 physics/vision checks, state-action conflict & lag alignment, 3-seed ALOHA ACT proof`

> Before burning GPU hours on ACT / Diffusion Policy / VLA training, most robotics teams still rely on ad-hoc scripts, visual-only players (Foxglove/Rerun), or deleting entire noisy episodes whenever 1–2 frames glitch.
>
> I just shipped **RoboData `v2.2.0`** (MIT, 100% local, strictly read-only on source files, pure Python — no ROS, TensorFlow, OpenCV, or SciPy required):
>
> - **Closed-loop policy proof (3-seed 3D ALOHA, unmodified official LeRobot `ACTPolicy`, NVIDIA L4):** Zero-label repair lifted peak transfer from **`20.0%` → `48.0%`** (`2.40×`, `p = 9.61e-8`) and beat a fair drop-only baseline (`42.0%`) by **`+6.0 pp` on every seed** at peak and **`+8.3 pp`** across all 5k–20k checkpoints (`N = 600`, `p = 4.64e-4`).
> - **New in `v2.2.0` — 4D Embodied QC Engine (23 built-in checks + dataset toxicity):**
>   - *Physics & Control*: Auto-detects position vs. delta action spaces; catches **state-action control lag**, **tracking stalls**, **zero-config / per-robot-profile joint limit saturation**, and duration-invariant **SPARC / LDJ smoothness**.
>   - *Visual Usability*: Adds pure-NumPy **motion blur/defocus, over/under-exposure, and occlusion/lighting shock** detection plus an on-demand **2 fps deep visual scan**.
>   - *Dataset-Level Training Toxicity*: Flags cross-episode **state-action multi-modal conflicts** (same phase & state, opposite actions), builds an **8×8 2D workspace coverage heatmap**, and recommends **diversity-guided deduplication**.
>   - *Physically Reversible Remedies*: Non-destructive Recipe v3 (`lag_shifts`, geometry-safe Savitzky-Golay smoothing preserving SO(3) unit quaternions & discrete grippers, SLERP spike repair) with Before/After waveform diff overlays and zero-copy hardlinked video export.
> - **Reproducible accuracy benchmark (`scripts/bench_v220_qc_accuracy.py`)**: `100.0%` F1 (`0` FP) across all 6 fault-injection tracks + real-robot false-positive audit on 8 field captures (native dual-arm ROS 2 `.mcap` & LeRobot v3.0).
>
> Try offline in 30 seconds (isolated install never touches your ROS 2 / PyTorch / `numpy 1.26` env):
> ```bash
> uv tool install "robodata-workbench[all]"
> robodata open demo
> ```
>
> Repo: https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform
