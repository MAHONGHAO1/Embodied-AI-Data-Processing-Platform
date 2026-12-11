# RoboData v2.0.1 — 社区发帖宣传文案（可直接复制）

所有数字均来自本仓可复现云端实验（[BENCHMARKS_CLOUD.md](BENCHMARKS_CLOUD.md)）与公开集审计（[PUBLIC_STUDIO_AUDIT.md](PUBLIC_STUDIO_AUDIT.md)），不夸大、不藏边界。

**推荐统一配图：**
1. `docs/assets/aloha-3d-2x2-eval1042.gif` — **首图首选**（3D 双臂 ALOHA 同场景 4 格闭环动图，一眼看懂脏数据/盲删失败 vs 修好通关）
2. `docs/assets/aloha-3d-3seed-benchmark.png` — 3 种子统计曲线 + 柱状图
3. `docs/assets/studio-demo-v13.gif`（中文）/ `docs/assets/studio-demo-en.gif`（英文）— 软件 10 秒实际操作录屏
4. `docs/assets/pusht-2d-benchmark.png` & `docs/assets/so101-real-benchmark.png` — 深度帖补充图

---

## 1. 知乎 / 掘金（实打实的工程师复盘）

**备选标题：**
- 《训 ALOHA 之前，数据里有毛刺是“整条删”还是“修好留下来”？我跑了 3 个种子 2400 条闭环评测》
- 《为了不再训一整晚才发现脏数据，我开源了一个本地只读的机器人数据清洗工具 RoboData》

**配图顺序**：`aloha-3d-2x2-eval1042.gif` → `aloha-3d-3seed-benchmark.png` → `studio-demo-v13.gif` → `so101-real-benchmark.png`

**正文：**

> 做具身智能模仿学习（ACT / Diffusion Policy / VLA）的同学应该都踩过类似坑：辛辛苦苦遥操采了一批数据，直接丢进 `lerobot-train` 训完，真机一跑要么原地发呆、要么末端莫名抽一下，回头排查才发现混了几条相机冻帧、单帧编码器毛刺、头尾静止几十帧，或者多天数据合完直接报错 `FrameTimestampError`。
>
> 之前我自己写了一堆一次性脚本，后来干脆整理成一个本地开源小工具 **RoboData**（MIT，PyPI 直接 `pip install "robodata-workbench[all]"`）。它跑在自己机器上，只读打开 LeRobot v2/v3、HF 仓库、HDF5、RLDS（免装 TF）、ROS 2 `.mcap` 和 ROS 1 `.bag`（免装 ROS 1），绝不改原始文件。
>
> 这阵子趁手头有 Colab GPU，我把之前大家最常问的一个问题认真测了一遍：**遇到单帧毛刺、相机尾帧少几帧这种毛病，直接把整条轨迹删掉不行吗？干嘛还要做“插值/对齐挽救”？**
>
> 所以在 3D 双臂 ALOHA（`AlohaTransferCube-v0`，官方原版 LeRobot `ACTPolicy`，`480×640`）上，我加了一个公平删数据组 **Arm D**——和 RoboData 一样做头尾裁剪，但只要遇到毛刺、尾差或硬故障，一律整条删掉不修。4 组各跑了 **3 个独立随机种子（42 / 102 / 202）× 20,000 步**，每 `5k` 步测 `50` 个固定 3D 位姿（单节点 `150` 条、全流程每组 `600` 条评估），清洗全程不给任何真值标签（坏片检出 `100% F1`，`36.8 秒` 救回 14 条毛刺/尾差轨迹）：
>
> - **Arm A（原始脏数据，56 条）**：峰值 **`20.0% ± 3.5%`**（全 `5k–20k` 均值 `11.8%`）
> - **Arm D（有问题直接删，26 条）**：峰值 **`42.0% ± 10.0%`**（均值 `30.8%`）
> - **Arm B（RoboData 能修则修，40 条）**：峰值 **`48.0% ± 10.0%`**（均值 `39.2%`）
> - **Arm C（纯净上限，40 条）**：峰值 **`56.0% ± 12.0%`**（均值 `48.7%`）
>
> 几个比较实在的结论：
> 1. 脏数据直训真的会崩：Arm B 峰值是 Arm A 的 **2.4 倍**（`p = 9.61e-8`），全节点均值 **3.31 倍**（`p = 3.54e-28`）。
> 2. **盲删确实会吃亏**：三个独立种子上，Arm B 峰值**每一个都刚好比盲删高 `+6.0 pp`**（`48 vs 42`、`38 vs 32`、`58 vs 52`）；合看全部检查点（`N=600`）显著高 **`+8.3 pp`**（`p = 4.64e-4`），`10k` 步早期高 **`+13.3 pp`**（`p = 0.0039`）。真机遥操每一条数据都很贵，能修好的真没必要丢。
> 3. **顺手说一个真机 SO-101 上踩出来的反直觉点**：我在 `lerobot/svla_so101_pickplace`（10 条未见过的真机轨迹）上也跑了同样 4 组。RoboData 4 项指标全胜盲删，`RMSE` 和 `p99` 极端跳变也低于脏数据；但如果**只看开环均值 L1**，脏数据（`4.40°`）看起来居然和纯净数据（`4.32°`）差不多。原因很简单：L1 类似中位数，偶发尖峰会被大量正常帧稀释，可真放到闭环里滚动，误差马上就滚雪球了。
>
> 除此之外，工具最近也补齐了 v2.0.1 的常用功能：支持 6 种格式纯 Python 只读打开、多天数据防时间戳报错合并（`safe_sharded`）、LeRobot v3.0 / v2.1 / ALOHA HDF5 导出、改帧率/缩放/单位变换、3D 末端轨迹与深度伪彩，还能选配本地 Ollama / Qwen-VL / Gemini 拼四宫格做视觉复核（不配 Key 完全离线可用）。
>
> 想试试可以直接两行命令（内置了一个 2.16 MB 的真实 SO-101 双摄样本，离线可开）：
> ```bash
> pip install "robodata-workbench[all]"
> robodata open demo
> ```
>
> - GitHub（MIT）：https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform
> - 展示页 + 在线交互体验：https://mahonghao1.github.io/robodata/
> - 三个实验的 Colab Notebook 都放仓库 `notebooks/` 里了，有卡可以直接复现。欢迎提 Issue 吐槽你平时最头疼的数据坑。

---

## 2. 小红书 / 朋友圈 / 微信群（短平快版）

**首图放**：`aloha-3d-2x2-eval1042.gif`（4 格双臂同场对比最直观），后接 `aloha-3d-3seed-benchmark.png`、`studio-demo-v13.gif`。

> 跑具身智能的同学，遥操数据里混了毛刺和缺尾帧，你是直接删还是修？🤖
>
> 我拿官方 LeRobot ACT 在 3D 双臂 ALOHA 上连跑了 3 个种子（每组测了 600 条闭环）：
> - 脏数据硬训：峰值成功率 **20.0%**，全过程均值 **11.8%**
> - 有毛病整条删：峰值 **42.0%**（数据直接砍掉快一半）
> - 用我开源的 **RoboData** 自动修毛刺+对齐尾帧+裁发呆（零标注，36 秒搞定）：峰值 **48.0%**（三个种子每次都稳赢盲删 +6 个点，追回纯净上限 85.7%）
>
> 顺手也跑了 2D PushT（DiffusionPolicy）和真机 SO-101，3 份 Colab Notebook 全开源放仓库了。
>
> 工具本身纯本地只读，LeRobot / HDF5 / RLDS / ROS 2 MCAP / ROS 1 bag 都能直接开，不用装 ROS 也不用装 TensorFlow，两行命令就能离线跑内置 SO-101 样本：
> `pip install "robodata-workbench[all]" && robodata open demo`
>
> 觉得有用顺手点个 Star，平时遇到啥奇葩脏数据也欢迎评论区甩过来👇
> GitHub 搜：`MAHONGHAO1/Embodied-AI-Data-Processing-Platform`

---

## 3. English — HuggingFace LeRobot Discord (`#show-and-tell`)

**Attach**: `docs/assets/aloha-3d-2x2-eval1042.gif` + `docs/assets/aloha-3d-3seed-benchmark.png`

> Hey folks — quick update on **RoboData** (`v2.0.1`, MIT, local read-only inspector/cleaner/merger for LeRobot v2/v3, HF Hub, HDF5, RLDS, ROS 2 `.mcap`, and ROS 1 `.bag` — no ROS or TensorFlow install needed).
>
> People kept asking whether repairing noisy demos actually beats just dropping them, so I ran a **3-seed 4-arm ablation on 3D `AlohaTransferCube-v0`** using unmodified official LeRobot `ACTPolicy` (`480×640`, 20k steps/arm, 50 fixed eval poses → 150 rollouts/arm/ckpt, 600 across 5k–20k):
> - **Raw dirty (56 eps):** `20.0% ± 3.5%` peak (`11.8%` avg 5k–20k)
> - **Fair drop-only (26 eps, same idle trims, drops all faulty eps):** `42.0% ± 10.0%` peak (`30.8%` avg)
> - **RoboData zero-label auto-rescue (40 eps, `100%` F1, 36.8s):** **`48.0% ± 10.0%` peak** (`39.2%` avg) — beat drop-only by `+6.0 pp` on every seed (`48/38/58` vs `42/32/52`), `+8.3 pp` across all checkpoints (`p = 4.64e-4`), and `+13.3 pp` at 10k (`p = 0.0039`).
> - **Clean ceiling (40 eps):** `56.0% ± 12.0%` peak (`48.7%` avg)
>
> Also ran official `DiffusionPolicy` on 2D PushT (`69.3%` peak IoU vs `55.1%` raw / `61.4%` drop-only at 15k) and real dual-cam SO-101 (`ACTPolicy` — beats drop-only on all 4 metrics, lower RMSE & p99 than raw, though interestingly open-loop mean L1 hides sparse spikes). All 3 Colab notebooks are in `notebooks/`.
>
> Offline 30-second try (bundled 2.16 MB real SO-101 sample):
> ```bash
> pip install "robodata-workbench[all]"
> robodata open demo
> ```
> Repo: https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform
> Page + interactive check demo: https://mahonghao1.github.io/robodata/

---

## 4. English — Reddit (`r/robotics` / `r/MachineLearning` `[P]`)

**Title**: `[P] Repairing vs. dropping bad robot demos: 3-seed official LeRobot ACT ablation on 3D ALOHA (open-source local tool, MIT)`

**Attach**: `docs/assets/aloha-3d-2x2-eval1042.gif`, `docs/assets/aloha-3d-3seed-benchmark.png`, `docs/assets/studio-demo-en.gif`

> When teleop datasets contain encoder spikes, camera tail mismatches, or frozen recordings, the usual shortcut is deleting every suspect episode. Since real robot demos are slow to collect, I tested whether deterministic zero-label repair actually buys anything over a fair drop-only baseline.
>
> Using unmodified HuggingFace LeRobot `ACTPolicy` on `gym_aloha/AlohaTransferCube-v0` (`480×640`, 3 seeds `42/102/202`, 20k steps/arm, evaluated every 5k steps on 50 fixed cube poses = 600 rollouts/arm total):
> - **Arm A (raw dirty, 56 eps):** `20.0% ± 3.5%` peak | `11.8%` mean across 5k–20k
> - **Arm D (drop-only + same idle trims, 26 eps):** `42.0% ± 10.0%` peak | `30.8%` mean across 5k–20k
> - **Arm B (RoboData auto-rescue, 40 eps, 0 labels, `100%` F1):** **`48.0% ± 10.0%` peak** | **`39.2%` mean across 5k–20k** (`p = 9.61e-8` vs A at peak; `p = 4.64e-4` vs D across all checkpoints; `+13.3 pp` vs D at 10k)
> - **Arm C (clean ceiling, 40 eps):** `56.0% ± 12.0%` peak | `48.7%` mean across 5k–20k
>
> Also included in the repo: official `DiffusionPolicy` 4-arm results on 2D PushT (`69.3%` peak mean max IoU), real dual-cam 6-DoF SO-101 (`ACTPolicy` on 10 untouched held-out episodes — beats drop-only on all 4 metrics and cuts `RMSE`/`p99` vs raw, while showing why open-loop mean L1 is misleadingly blind to rare spikes), and 3 Colab notebooks to reproduce every run.
>
> The tool itself (**RoboData**, MIT) runs locally and strictly read-only on LeRobot v2/v3, HF Hub, HDF5, pure-Python RLDS, ROS 2 `.mcap`, and ROS 1 `.bag`, and exports LeRobot v3.0 / v2.1 / ALOHA HDF5 with recomputed `meta/stats.json`.
>
> - Code & notebooks: https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform
> - Overview & interactive 17-check sandbox: https://mahonghao1.github.io/robodata/
> - Try offline: `pip install "robodata-workbench[all]" && robodata open demo`
