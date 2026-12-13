# RoboData v2.4.2 — 社区发帖与对外介绍文案（可直接复制）

所有数字均来自本仓库公开可复现实验（[BENCHMARKS_CLOUD.md](BENCHMARKS_CLOUD.md)、[QC_BENCHMARK.md](QC_BENCHMARK.md)、[PUBLIC_STUDIO_AUDIT.md](PUBLIC_STUDIO_AUDIT.md)），实话实说，不夸大效果、不隐藏边界。

**推荐配图顺序：**
1. `docs/assets/aloha-3d-2x2-eval1042.gif` — **首图首选**（3D 双臂 ALOHA 同种子 4 组闭环对比动图）
2. `docs/assets/studio-v220-overview.png` — **工作台全貌图**（四维具身健康看板 + 工作空间 2D 覆盖热力图 + 23 项规则实时诊断）
3. `docs/assets/robodata-studio-demo.gif` — 本地工作台 15 秒实操动图
4. `docs/assets/aloha-3d-3seed-benchmark.png` — 3 种子统计曲线与柱状对比图

---

## 1. 知乎 / 掘金（一线工程师实测版）

**备选标题：**
- 《训 ACT/VLA 前别再盲删脏数据了：本地零拷贝机器人数据质检与清洗工作台 RoboData v2.4 开源》
- 《6 种采集格式直读 + 23 项物理/视觉质检 + 零命令行启动：我们把具身数据后处理做成了一键本地工具》

**正文：**

> 做具身智能模仿学习（ACT / Diffusion Policy / VLA）的团队，普遍卡在**数据采完到进训练前**这最后一公里：
>
> 现场采回来的格式五花八门（ROS 2 `.mcap`、老设备 ROS 1 `.bag`、开源 RLDS / HDF5、训练要 LeRobot v2/v3）；更头疼的是遇到一两帧编码器毛刺、尾部丢帧或首尾发呆死区，很多脚本只能**整条轨迹直接删掉**。反过来，有些格式完全合法的数据里混着控制滞后、机械臂卡停、镜头失焦，甚至不同采集员在同一状态下往相反方向推的多模态冲突，白烧几十小时 GPU 训完策略上真机发呆。
>
> 我们开源了 **RoboData (`v2.4.2`, MIT)**：一套跑在本地、对源数据 100% 只读的具身数据质检与提纯工作台。既支持Windows `.bat` / macOS `.command` **双击无黑框弹出独立桌面软件窗口**（关窗自动干净退出，零后台残留），也支持单条隔离命令即装即用（无需装 ROS 或 TensorFlow，不碰现有的 PyTorch 训练环境）：
>
> ```bash
> uv tool install "robodata-workbench[all]"
> robodata open demo
> ```
>
> **四个核心工程进展（至 `v2.4.2`）：**
> 1. **闭环策略实验验证“能修则修”优于“发现就删”**：在 3D 双臂 ALOHA 官方 `ACTPolicy`（3 随机种子 × 20k 步、NVIDIA L4）上，零标注自动修复把峰值成功率从 **`20.0%` 提升到 `48.0%`**（`2.40×`），相比“有问题直接整条删”（`42.0%`），3 个种子峰值均高出 **`+6.0 pp`**，全检查点均值高 **`+8.3 pp`**（`N = 600`，`p = 4.64e-4`）。在零注入原生真机 SO-101 3 种子实验上，同样显著降低了有效动作段 `RMSE`（`p = 0.045`）和加速度抖动（`p = 0.017`）。
> 2. **23 项物理/视觉规则 + 同批次伺服延迟自动标定 + 全局训练毒性体检**：
>    - **物理与控制**：自动区分位置与 Delta 动作空间，检测控制滞后、发指令卡停、按机型关节限位饱和与时长无关的 SPARC / LDJ 平滑度；**自动识别主从臂同批次一致的 `2–4` 帧固有伺服跟随延迟（标为 `info` 零误扣分，同时保留一键对齐）**；
>    - **视觉与多维波形**：纯 NumPy 检测黑屏/冻帧、运动模糊、过曝/欠曝与镜头遮挡，支持 `>6-DoF` 高自由度双臂/灵巧手关节分页波形（`J1–6 / J7–12 / ...`）与 Before/After 修复叠图；
>    - **训练集毒性**：检测同状态反方向动作的**多模态冲突**，生成 **8×8 工作空间 2D 覆盖热力图**与多样性去重建议。
> 3. **产线协作闭环（零代码 JSON 自定义厂规 + 团队 Recipe 交接）**：
>    - 支持用纯 JSON 声明产线专属厂规（时长上下限、帧数范围、必含相机、单通道数值上下限），零任意代码执行风险；
>    - 清洗动作保存为轻量 `robodata_recipe.json`，一键导出/导入给同事复核，无需来回拷几十 GB 原始视频；导出 LeRobot v3.0 时走 ~0.2s 硬链接零拷贝快速通道。
> 4. **五千条多机位大集 `< 2s` 秒开 & GitHub Marketplace 质检门禁**：针对多天合并后的大规模数据集，5,000 条双相机 14-DoF 轨迹（20 万帧）本地只读打开实测 **`1.94 s`**（提速 `25.8×`，内存数组仅 `22.9 MB`），前端虚拟化矩阵与自适应合并推送保持全程 60fps 不卡顿；`robodata check` 与网页端共用 6 格式引擎，并已上架 GitHub Marketplace（`RoboData quality gate`），可在 CI 里直接拦下坏数据。
>
> 坦诚说边界：我们不做多人云端标注 SaaS，也不绑定采数硬件驱动，专注把单机与产线级「多格式直读 → 物理质检与自定义厂规 → 非破坏提纯与导出」做扎实。
>
> - GitHub（MIT）：https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform
> - 欢迎提 Issue 或在 Discussions 贴出你的真机数据格式痛点。

---

## 2. 小红书 / 朋友圈 / 交流群（精简版）

> 具身智能开训前，别再靠肉眼抽查或盲删真机轨迹了。
>
> 本地开源机器人数据质检与清洗工作台 **RoboData** 更新到 **v2.4.2**（MIT 协议，纯本地只读，不改动原始文件）：
> - **无黑框独立软件窗口 + 五千条秒开**：双击桌面图标直接弹出无地址栏的独立软件窗口（关掉窗口后台自动退出，0 MB 安装包膨胀），5,000 条双摄 14-DoF 大数据集实测 **`1.94 秒`**只读秒开，前端虚拟化全程不卡顿；
> - **6 种格式统一体检**：CLI `robodata check` 与网页端统一直读 LeRobot v2/v3、HDF5、ROS 2 `.mcap`、ROS 1 `.bag`、RLDS，免装 ROS / TensorFlow，支持 >6-DoF 双臂与灵巧手通道分页；
> - **23 项物理/视觉质检 + 零代码 JSON 厂规**：查控制滞后（自动标定主从臂固有伺服延迟不乱扣分）、卡停、限位饱和、镜头模糊/遮挡、多模态动作冲突与 2D 空间覆盖热力图，还能自定义时长/相机/关节上下限；
> - **能修不盲删 + 团队配方交接**：四元数 SLERP 修毛刺、一键对齐滞后与裁死区，轻量 JSON 配方一键传给训练同学；3D 双臂 ALOHA 3 种子实测峰值成功率 **`20% → 48%`**。
>
> 终端两条命令离线体验内置真机 SO-101 样本：
> `uv tool install "robodata-workbench[all]"`
> `robodata open demo`
>
> GitHub：`MAHONGHAO1/Embodied-AI-Data-Processing-Platform`

---

## 3. English — Reddit (`r/robotics` / `r/MachineLearning`) & HuggingFace LeRobot Discord

**Title**: `[P] RoboData v2.4.2 (MIT): Local zero-copy embodied dataset doctor & refinery — chromeless desktop app mode, 5,000-episode <2s open, unified 6-format QC & 3-seed ALOHA proof`

> Before spending GPU hours on ACT / Diffusion Policy / VLA training, robotics teams often stitch together ad-hoc scripts or drop entire demonstrations whenever a single frame spikes or camera timestamps drift.
>
> **RoboData `v2.4.2`** is an MIT-licensed, 100% local, read-only dataset inspection and curation workbench for embodied AI (pure Python — no ROS, TensorFlow, OpenCV, or SciPy runtime required):
>
> - **Closed-loop policy proof (3-seed 3D ALOHA, unmodified official LeRobot `ACTPolicy`, NVIDIA L4):** Zero-label repair lifted peak cube transfer from **`20.0%` → `48.0%`** (`2.40×`, `p = 9.61e-8`) and beat a fair drop-only baseline (`42.0%`) by **`+6.0 pp` on every seed** at peak and **`+8.3 pp`** across all 5k–20k checkpoints (`N = 600`, `p = 4.64e-4`). On zero-injection native real SO-101 hardware (`3` seeds), cleaning reduced active-motion `RMSE` (`p = 0.045`) and acceleration jitter (`p = 0.017`) across `3/3` seeds.
> - **5,000-Episode Multi-Camera Scale & Unified 6-Format Engine (`v2.4.1`)**: Opens 5,000 dual-camera 14-DoF episodes (200k frames) in **`1.94 s`** (`25.8×` faster, `22.9 MB` zero-copy `float32` views, batched SSE streaming, and virtualized UI keeping mounted DOM nodes `<= 168`). `robodata check` (also available on GitHub Marketplace as `RoboData quality gate`) and the Studio UI natively inspect **LeRobot v2.0/v2.1/v3.0, HDF5, ROS 2 `.mcap`, ROS 1 `.bag`, and RLDS `.tfrecord`** in place with >6-DoF waveform bank switching (`J1–6`, `J7–12`, ...) and full bilingual (`en`/`zh`) diagnostics.
> - **23 Physics/Vision Checks + Cohort Servo-Lag Auto-Calibration**: Catches state-action lag (automatically calibrating uniform `2–4` frame leader-follower hardware servo delay as non-penalizing `info` while keeping 1-click lag alignment available), tracking stalls, joint limit saturation, SPARC/LDJ smoothness, motion blur, exposure/occlusion shocks, cross-episode multi-modal action conflicts, and 8×8 workspace coverage heatmaps.
> - **Production Workflow (`v2.3–v2.4.2`)**: Zero-console chromeless desktop app mode (`robodata open --app`) with single-instance reuse & 15s idle auto-shutdown on Windows/macOS/Linux, 1-click portable `robodata_recipe.json` team handoff, **zero-code declarative JSON custom rules** (duration, frame count, required cameras, per-channel `[min, max]` bounds), and ~0.2 s zero-copy hardlinked LeRobot v3.0 export.
>
> Try offline in 30 seconds (isolated install leaves your PyTorch / ROS environment untouched):
> ```bash
> uv tool install "robodata-workbench[all]"
> robodata open demo
> ```
>
> Repo (MIT): https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform
