<!-- Copywriting note: Keep plain first-person voice, real evidence, and honest boundaries. Avoid marketing buzzwords on future updates. -->
# RoboData

**别等显卡跑了一整晚，才发现机器人数据里混了坏片。**

**简体中文（默认）** | [English](README.en.md)

[![CI](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml/badge.svg)](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/robodata-workbench.svg)](https://pypi.org/project/robodata-workbench/)
[![Python 3.10–3.12](https://img.shields.io/badge/python-3.10--3.12-blue.svg)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![互动展示页](https://img.shields.io/badge/interactive-mahonghao1.github.io%2Frobodata-c43c1c.svg)](https://mahonghao1.github.io/robodata/)

这是我被机器人遥操数据坑多了以后写的一个本地开源工具（当前版本 **`v2.6.1`**，新增上游 `meta/calibration.json` + `meta/sync_audit.jsonl` 只读解析、Three.js 3D 标定相机视锥体与导出透传）。

平时录完几百条真机轨迹，最怕里面偷偷混着几条相机冻帧、镜头糊片、传感器突然抽一下、状态和动作对不齐、或者开头结尾几十秒没动弹的废片；也怕把不同天采的 LeRobot 数据合到一起，一进训练就报时间戳错误。

RoboData 跑在你自己电脑上，**默认只读、绝不动源文件**——先把有毛病的轨迹顶到最前面，能修好的按物理规矩尽量救回来，顺手多机位 4×/5× 回放、掐头去尾、零拷贝导出干净训练集。不想装软件，也可以先去 [互动展示页](https://mahonghao1.github.io/robodata/) 直接点波形体验。

![RoboData Studio v2.6.0 暗黑工作站与 3D 轨迹实操演示](docs/assets/robodata-studio-demo.gif)
*12 秒实录：暗黑工作站 4 步向导秒开真机 SO-101 样本 → 23 项体检置顶坏片 → 一键切换可拖拽三栏 Pro 工作台 → Three.js WebGL2 3D 空间轨迹点击绯红异常球体直跳 `#101` 飞点帧 → 多摄波形联动回放并采纳裁剪。*

![3D 双臂 ALOHA 同场景 2×2 闭环对比（v2.4.4 保留位姿 #1034）](docs/assets/aloha-3d-2x2-v244.gif)
*同一个保留场景（`#1034`，官方 `ACTPolicy` 2 万步）四组同台对比：上面两格，脏数据硬训和「旧版 17 规则」都没把方块交接过去（`r=1` 失败）；下面两格，RoboData `v2.4.4` 零标注自动洗完的模型和全纯净上限一样，稳稳完成了双臂交接（`r=4`）。*

```bash
# 推荐：独立隔离安装，绝不碰你机器上娇贵的 ROS 2 / PyTorch / numpy 1.26 训练环境
uv tool install "robodata-workbench[all]"   # 或者：pipx install "robodata-workbench[all]"
robodata open demo                          # 断网打开内置 2.16 MB 真实 SO-101 双摄小样本
robodata open /path/to/data                 # 只读打开你自己的目录，绝不改原文件
robodata mcp                                # 可选：启动官方 MCP Server（stdio），供 Claude Desktop / Cursor / Antigravity 等 AI Agent 直接调用
robodata desktop-shortcut                   # 可选：在桌面生成无黑框快捷图标，双击即弹独立软件窗口（关窗自动退出）
```

<details>
<summary>展开：AI Agent 接入（MCP 配置）、pip 安装、多天数据合并命令、Windows/macOS 双击脚本与干净升级</summary>

在 Claude Desktop / Cursor / Antigravity 中直接挂载 `robodata mcp`（暴露 12 个领域工具：6 格式探测、23+1 质检与毒性洞察、单集诊断、无损修片、自定义厂规、VLM 语义打标/检索、3D 轨迹/资产库、确认后导出与合并；所有写盘操作强制 `confirm=true`）：

```json
{
  "mcpServers": {
    "robodata": { "command": "robodata", "args": ["mcp"] }
  }
}
```

兼容 `numpy>=1.26,<3` 与 `pyarrow>=16,<26`（CI 覆盖 Python 3.10 + `numpy 1.26` 最低依赖矩阵）：

```bash
pip install "robodata-workbench[all]"
```

把不同天采的 LeRobot 数据安全合到一起（绕开 `lerobot#5576` / `#3177` 时间戳报错）：

```bash
robodata merge ./day1_am ./day2_pm -o ./merged_v3 \
  --camera-remap 1:observation.images.cam_top=observation.images.cam_high \
  --min-frames 16 --val-ratio 0.1
```

- `pip install robodata-workbench` — 只要命令行质检
- `pip install "robodata-workbench[web]"` — 命令行 + 浏览器工作台（不用装 Node.js）
- `pip install "robodata-workbench[formats]"` — 加上纯 Python `h5py`、`mcap`、`mcap-ros2-support`
- `launchers/` 目录里放了 Windows（`.bat`）和 macOS（`.command`）的双击启动脚本：首次双击保留可见进度装好环境后，后续双击直接无黑框弹出独立桌面软件窗口、关窗自动干净停机（终端也可随时跑 `robodata open --app`）
- `pip install --upgrade --force-reinstall --no-cache-dir "robodata-workbench[all]"` — 干净升级（保留 `exports/`）

</details>

---

## 一、为什么自己写脚本或用现成工具总差一口气？

做具身模仿学习（ACT / Diffusion Policy / VLA）的人，大概都自己写过几段检查脚本，或者试过可视化工具和云平台。真到天天洗数据的时候，总会撞上这四个绕不开的麻烦：

1. **为了瞄一眼数据，不想把训练环境装炸**：手头混着 LeRobot v2/v3、HuggingFace、HDF5、RLDS、ROS 2 `.mcap`、老设备的 ROS 1 `.bag`。为了读一下包去硬装 TensorFlow 或 ROS 1，经常直接冲坏机器上配好的 CUDA / PyTorch 环境。
2. **真机轨迹太贵，遇 1 帧坏点就整条删太肉疼**：一条遥操作轨迹是人戴着设备实打实采出来的。常规做法看到单帧飞点或相机尾帧少 2 帧就整条扔掉——其实 98% 的帧都是好的，一刀切删下来一半数据没了。
3. **文件格式完全合法，照样把模型训废**：能打开不代表能训——里面常藏着状态-动作控制滞后、发了指令机械臂没动、镜头运动模糊/遮挡、抓空失败轨迹，甚至同一个画面里人手往相反方向拉的多模态冲突，训完上真机才发现发呆乱抓。
4. **不同天的数据一合并，进训练就炸 `FrameTimestampError`**：周一和周二录的 MP4 时间刻度常常差那么一点点，硬拼成一个大视频，接缝处直接报错。

| 平时怎么选 | Foxglove / Rerun | 自己写零散脚本 | LeRobot 原生 CLI | 商业云平台 | **RoboData（MIT）** |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **数据放哪** | 本地 | 本地 | 本地 | 几十 GB 传云端 | **100% 本地，默认只读不动原盘** |
| **能直接读什么** | 录包 / MCAP | 来一种写一种 | 仅 LeRobot | 平台绑定 | **LeRobot v2/v3、HF、HDF5、RLDS、MCAP、ROS 1 bag** |
| **查出隐形毛病** | 只管可视化回放 | 零散阈值判断 | 基础格式校验 | 基础网页播放 | **23 项物理/视觉检查 + 动作冲突 + 2D 覆盖热力图** |
| **遇坏帧怎么办** | 只看不修 | 多半整条删 | 遇错整条删 | 人工重录/重标 | **SLERP 修毛刺 + Lag 对齐 + 几何平滑 + k-NN 失败置顶** |
| **多天合并与导出** | 不负责训练导出 | 容易写歪时间戳 | 易撞 `#5576/#3177` | 平台导出 | **硬链接分片合并 + 多核导出 v3/v2.1/HDF5 + CI 门禁** |

---

## 二、现在版本（`v2.6.0`）到底能帮你干什么？

不堆大词，按你平时打开数据到导出的顺序讲清 5 件实事：

1. **6 种格式纯 Python 直接打开，五千条大集 `1.94 s` 秒开**
   - 不装 TensorFlow 读 RLDS，不装 ROS 1 读 `.bag`（录一半按 `Ctrl+C` 崩掉的残包也能按流抢救），双臂多 Topic 的 ROS 2 `.mcap` 自动按主相机时钟对齐。
   - 从 OSS/网盘拉下来层层嵌套的混合总目录，点「扫描总目录」`4.1 ms` 自动归组认出所有子集；9 个 HuggingFace 公开集首屏全在半秒内打开，5,000 条双相机 14-DoF / 20 万帧大集加载实测 `1.94 s`（零拷贝内存数组仅 `22.9 MB`）。
2. **23 项物理与视觉体检 + 零代码网页写自己的“厂规”**
   - 除了常规格式/时间戳/黑屏冻帧，内置 **State–Action 控制滞后**（自动区分绝对位置和 Delta 动作空间；如果整批数据天生都带 `2~4` 帧机型固有微延迟，会标成蓝标提示，不冤枉扣分）、**发指令卡停**、**关节顶限位**（自带 SO-101/ALOHA/Piper/Franka 预设）、**SPARC/LDJ 平滑度**、**镜头模糊/过曝/瞬间遮挡**，以及训练集级别的**多模态动作冲突**和 **8×8 工作空间覆盖热力图**。
   - 不懂代码也能直接在网页里填数字定自己的验收规矩（最短时长、必含相机、关节上下限），导成纯 JSON 发给团队共用，绝不执行来路不明的脚本。
   - 同类轨迹比对（k-NN 近邻）会把疑似抓空、中途放弃、末尾疯狂重抓的轨迹顶到最前面——**只置顶让你花 2 秒拍板，绝不偷偷帮你删。**
3. **可逆修片 + 波形叠图对比 + 团队轻量接力**
   - 所有裁剪和修复只记在几 KB 的 `recipe.json` 里，原文件一字节不动。修单帧毛刺会先看通道语义：四元数走半球对齐 SLERP、欧拉角走最短弧防卷绕、开关型夹爪绝不瞎插出“半开合 `0.5`”，曲线上能一键叠出修前修后对比。
   - 支持一键控制滞后对齐、几何保真平滑、4×/5× 不卡顿双摄回放、可拖拽三栏 Pro 工作台 + **Three.js WebGL2 交互式 3D 空间轨迹**（支持拖拽旋转、落地投影与点击绯红异常球体直跳突变帧）、可选 VLM 视觉助手（不填任何 API Key 断网照常用），并与上游开源采集工作台 **[RoboCollect Station v0.4.0](https://github.com/MAHONGHAO1/RoboCollect-Station)** 共享统一暗黑视觉体系与双 MCP 串联。
   - 顶栏点一下就能把当前筛选进度保存下来微信发给同事，或者存到数据盘旁边拔硬盘换电脑接着标；两份进度撞车时会弹出二选一保护，防止手滑覆盖。
4. **硬链接 `0.2 s` 导出 + 绕开 LeRobot 合并时间戳报错**
   - 逻辑硬链接导出 LeRobot v3.0 约 `0.2 s` 出盘（就算应用了 Lag 对齐或平滑重写了 Parquet，视频依然保持硬链接零拷贝）。
   - 支持多核并行导出 **LeRobot v3.0 / v2.1 / ALOHA HDF5 / Parquet**（16 核上 ALOHA HDF5 提速 `3.12×`，LeRobot v2.1 `2.22×`）；`robodata merge` 默认走 `safe_sharded` 独立分片硬链接，顺带映射改名相机并重算 `meta/stats.json`。
5. **验收报告与 GitHub Action CI 门禁**
   - 一键导出一份给数采组、外包团队和算法组共同看懂的 **HTML / Markdown / JSON 体检报告**，也能直接挂进 CI 做自动卡口。

---

## 三、真有用吗？拿官方原版策略跑出来的实测数字

我一开始也图省事，看到有毛刺、缺尾帧的轨迹就整条扔掉。为了弄清「修好留下来」到底值不值，我拿 **HuggingFace 官方原版 LeRobot**（`ACTPolicy` / `DiffusionPolicy`）在云端做了对照，专门设了一个公平的 **「有问题直接全删」对照组（Arm D）**——它和 RoboData 一样裁头尾发呆，只是遇上毛刺或尾差一律直接扔掉。清洗时**不给工具任何答案**。

### 1. 3D 双臂 ALOHA 抓方块 · `v2.4.4` 五组对照（官方 `ACTPolicy` · A100 `bf16` · 3 种子 × 2 万步）

这次把 `v2.2–v2.4.4` 新抓的**镜头糊片+强光遮挡**、**电机卡停+关节顶限位**、**控制滞后**和**手部抖动**全混进了 62 条训练集，并专门加了一组 **「旧版 17 规则基线」** 对照：

| 怎么处理这批数据 | 不可恢复故障 F1 | 留下轨迹 | 20k 步成功率（3 种子均值） | 三次分别（`42 / 102 / 202`） | 动作抖动 ↓ |
| :--- | ---: | ---: | ---: | :---: | ---: |
| **A · 原始脏数据** | — | 62 条 | 31.3% ± 4.2% | `36% / 30% / 28%` | 34.2 rad/s² |
| **D · 有问题直接全删** | 50.0% | 14 条 | 32.7% ± 8.3% | `30% / 42% / 26%` | 35.8 rad/s² |
| **V1 · 旧版 17 规则基线** | 50.0%（漏 12 条新故障） | 44 条 | 40.0% ± 10.0% | `30% / 50% / 40%` | 41.1 rad/s² |
| **B · RoboData `v2.4.4`（零标注）** | **100.0%（零漏检零误删）** | **40 条** | **40.7% ± 6.1%** | **`34% / 42% / 46%`** | **31.7 rad/s²** |
| **C · 全纯净数据（参考天花板）** | — | 40 条 | 52.0% ± 15.9% | `46% / 40% / 70%` | 29.4 rad/s² |

说实在话，结果里既有亮眼的地方，也暴露出一个值得立刻改的真问题：
- **赢在哪**：`v2.4.4` 花 **`22.3 秒`** 做到不可恢复故障 **`100.0% F1`**（旧 17 规则漏掉全部 12 条模糊/遮挡/卡停废片，F1 只有 `50.0%`），把 40 条有效轨迹全救回来；下游 `@20k` 全转移比脏数据高 **`+9.3 pp`**（`p=0.076`）、比直接全删高 **`+8.0 pp`**，而且**动作抖动降到 `31.7 rad/s²`，比旧 17 规则稳了 `22.8%`**（已经贴近纯净上限 `29.4`）。
- **坦诚说那 `-11.3 pp` 差距从哪来，以及 `v2.4.5` 单变量复测证明了什么**：抽检 `v2.4.4` 导出的 Parquet 发现，8 条极端逐帧反相震荡轨在默认 `Savitzky-Golay (w=5, p=2)` 下留有 `37.1%` 残余抖动（`max_acc=0.185`）。**`v2.4.5` 升级自适应零奈奎斯特二项式平滑 + 平滑后残余复核后，ALOHA 的 Parquet 最差加速度暴降 57 倍至 `0.00324`（`0/40` 告警）**，早期收敛更快（`@5k: 40.7%`，`@10k: 39.3%`，全程 600 次均值 `40.8%` 显著胜脏数据 `p=0.035`），`@20k` 与 `v2.4.4` 统计打平（`40.0%`）——这正好做实了单变量消融：在 `ACTPolicy`（100 步动作块）上剩余差距主要来自 `4/8` 未对齐控制滞后，而同一套 `v2.4.5` 修复在下方 **2D PushT 扩散策略上直接打出了立竿见影的大幅反转**。

![3D 双臂 ALOHA v2.4.4 五组三种子实测图](docs/assets/aloha-3d-3seed-benchmark.png)

### 2. 另外 5 组云端实测（`v2.4.5` 2D PushT 单变量大反转、导出吞吐、真机 SO-101 与触觉灵巧手 `TAPTIC`）

- **2D PushT 5 组 × 3 种子 + `v2.4.5` 消融（`DiffusionPolicy`，L4 `bf16`）**：`v2.4.4` 虽零标注做到 **`99.2% F1`**（`159/160` 有效轨）且大胜脏数据/全删，但 `@20k` 抖动因 `SG(w=5,p=2)` 残留偏高（`1,046`，IoU `71.5%`）。**`v2.4.5` 单变量换上自适应零奈奎斯特平滑后（同硬件 L4 补跑 3 种子，对照组沿用 `v2.4.4` 确定性基线）**：Parquet 残余告警清零（`0/159`），**`@20k` 较 `v2.4.4` IoU 显著涨 `+4.9 pp` 到 `76.4%`（`p = 0.0251`）**（较脏数据 **`+11.9 pp, p = 3.8e-5`**、较全删 **`+19.3 pp, p = 1.5e-7`**），`≥80%` 升至 **`64.7%`**（反超旧 17 规则 `62.0%`），**`≥95%` 达 `48.7%` 精确追平 Clean 上限（`48.7%`, `p = 1.00`）**，动作抖动从 `1,046` 暴降 **`-47.8%` 至 `546.1`（全场最稳，比 Clean `590.6` 还稳 7.5%！）**。
- **4 种格式 `640×480` 物理导出（`v2.4.4` 并行管线，T4 NVENC）**：HDF5 **`98.8 img/s`**、RLDS **`104.0 img/s`**、ROS 2 MCAP **`92.4 img/s`**、ROS 1 `.bag` **`111.9 img/s`**，比 `v1.6.1` 快 **`1.7×–2.1×`**，PTS 漂移全为 `0.000 s`，官方 `LeRobotDataset` 全通。
- **注噪真机 6-DoF SO-101 五组 3 种子（Blackwell RTX PRO 6000 `bf16`）**：`5.48 秒` 完成清洗（均分 `55.3 → 97.8`，不可恢复故障 **`100.0% F1`**）；全段误差 `full_span` 下 **`v2.4.4`（`5.23°`，抖动 `2,710`）明显赢过旧 17 规则（`5.74°`，`3,130`，`-0.52°` / 平稳 `+13.4%`）和直接全删（`5.35°`，`3,106`）**。注：开启全批 `adopt_lag_alignments` 会把训练集动作相对未对齐的离线测试标签前移 ~3 帧（真机 Feetech 舵机固有硬件延迟），所以 `v2.3+` 默认对整批均匀微延迟只挂蓝标提示、不强制移位。
- **零注噪原生真机 SO-101（`lerobot/svla_so101_pickplace`，Blackwell 3 种子，`v2.4.4` 同批次标定模式）**：`4.84 秒` 把 40 条全保留并从 `89.8` 修到 `100.0`（修 3 处真实毛刺、裁 `-13.7%` 头尾空转）。有效动作段 `@4k` 步提前收敛且**抖动显著降低 `12.3%`（`1,912 vs 2,179°/s²`，`p = 0.0020`）**、`p99` 降 `1.5°`；训到 `@8k` 步原盘追平微胜（`4.55° vs 4.70°`，`p=0.37` NS），且包含静止头尾的全段评测原盘更贴静止边界（`4.49° vs 5.07°`）——如果真机需要静止等指令，裁剪时留 ~5 帧缓冲边。
- **零注噪真实触觉灵巧手 `TAPTIC`（Franka + 12-DoF xHand + 15 维触觉力，T4 3 种子）**：`27.7 秒` 零标注找出并修掉 `22/24` 条里的 **`87` 处真实触觉力尖峰**（均分 **`53.9 → 88.1`**，硬错 `22 → 4`）。`@6k` 步 3 种子均值统计持平（6 轴机械臂末端完全持平 `0.0287 vs 0.0286`，18 维总误差 `0.0581 vs 0.0572`，Seed 202 `v2.4.4` 反超）——说明修尖峰零副作用，但在 10 Hz 高频捏合灵巧手上批量平滑会把指尖快动作轻微磨圆，更适合在工作台里按条开关。

<details>
<summary>展开：2D PushT / 真机 SO-101 / 触觉灵巧手 TAPTIC 实测图 & 本地 12 秒自复现质检精度表</summary>

![2D PushT v2.4.5 自适应平滑消融实测图](docs/assets/pusht-2d-benchmark.png)

![注噪真机 SO-101 v2.4.4 五组三种子对比图](docs/assets/so101-mixed-3seed-benchmark.png)

![零注噪原生真机 SO-101 v2.4.4 三种子双窗口对比图](docs/assets/so101-native-3seed-benchmark.png)

![零注噪真机触觉灵巧手 TAPTIC v2.4.4 三种子实测图](docs/assets/taptic-native-3seed-benchmark.png)

本地 12 秒自测 6 项 `v2.2+` 新质检器：`uv run --locked python scripts/bench_v220_qc_accuracy.py`（[详细真机审计](docs/QC_BENCHMARK.md)）

| 实测项 | 实测结果 | 备注 |
| :--- | :--- | :--- |
| **6 项新质检器**（滞后/卡停/限位/模糊/曝光/遮挡） | **`100.0%` 精确率 / 召回率 / F1（`0` 误报）** | 含正常 0–1 帧伺服与 Delta 负对照；`20/20` 滞后一键对齐回 `0` |
| **几何保真平滑（SPARC 改善）** | **`-3.151` → `-2.439`（`+0.713`）** | 四元数模长严格保持 `1.0 ± 1e-4`，二值夹爪逐字节不动 |
| **8 套真实真机数据误报审计** | **健康双臂 MCAP 与实采样本 `0` 误报** | 准确区分真机 SO-101 固有的 ~3 帧伺服滞后 |
| **5 份可点开复现的 Colab** | [ALOHA](https://colab.research.google.com/github/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/blob/main/notebooks/colab_01_aloha_and_export_bench.ipynb) · [PushT](https://colab.research.google.com/github/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/blob/main/notebooks/colab_02_pusht_diffusion.ipynb) · [SO-101 注噪](https://colab.research.google.com/github/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/blob/main/notebooks/colab_03_so101_real_vla.ipynb) · [SO-101 零注噪](https://colab.research.google.com/github/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/blob/main/notebooks/colab_04_so101_native_real.ipynb) · [TAPTIC 触觉](https://colab.research.google.com/github/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/blob/main/notebooks/colab_05_taptic_native_real.ipynb) | [完整统计表](docs/BENCHMARKS_CLOUD.md) |

</details>

---

## 四、打开软件实际长这样

**1. 4 步向导体检总览（默认入口）— 暗黑工作站视觉、23 项实时规则、多模态动作冲突与 8×8 工作空间覆盖**
![RoboData v2.6.0 四维体检总览看板](docs/assets/studio-v260-overview.png)

**2. 可拖拽三栏 Pro 工作台 — 多摄同步回放、60 fps 波形对比与 Three.js WebGL2 交互式 3D 轨迹（点击红球直跳突变帧）**
![RoboData v2.6.0 Pro 三栏工作台与 Three.js 3D 轨迹](docs/assets/studio-v260-pro-3d.png)

<details>
<summary>展开：底层 5 个关键工程取舍源码索引 & GitHub Action CI 配置</summary>

| 遇到的真坑 | 简单写法为什么翻车 | RoboData 怎么解 | 源码 |
| :--- | :--- | :--- | :--- |
| **四元数与夹爪修毛刺** | 线性硬插破坏四元数单位模长、误伤 `±π` 卷绕、造出半开合 `0.5` 夹爪 | 先辨认通道语义：四元数走半球对齐 SLERP、欧拉角走最短弧、开关夹爪严格保护 | [channel_semantics.py](robodata/studio/channel_semantics.py) · [spike_repair.py](robodata/studio/spike_repair.py) |
| **控制滞后 vs. Delta 动作** | 拿位置互相关在平缓段漏检，遇到 Delta 空间又满屏误报 | 自动识别位置/Delta 空间，改用速度互相关 + 残差比 `√(1-r)`，且全批固有 2~4 帧微延迟只标蓝不扣分 | [physics_qc.py](robodata/studio/physics_qc.py) |
| **多工位任务落点分诊** | 全局单一中位数会把合法的多箱/多工位任务当异常误报 | 纯 NumPy `k-NN`（`k=3`）局部近邻共识，只置顶不自动删 | [outcome_triage.py](robodata/studio/outcome_triage.py) |
| **两天数据合并炸时间戳** | 粗暴拼接不同 `time_base` 的 MP4 触发 `lerobot#5576/#3177` | `safe_sharded` 独立分片硬链接 + 相机名映射 + 重算 `meta/stats.json` | [merge.py](robodata/studio/merge.py) |
| **4×/5× 多摄播放冻死** | 高频改 `<img src>` / `<video>.currentTime` 堵死连接池和解码器 | 单通道离屏跳帧器 `LatestFrameImage` + `!seeking` 冷却同步 | [LatestFrameImage.tsx](frontend/src/studio/components/LatestFrameImage.tsx) · [useStudioPlayback.ts](frontend/src/studio/useStudioPlayback.ts) |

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

## 五、坦诚说清：什么时候别用它

- **如果你要多人在线协同标注的云端 SaaS**：这不是它的定位。它就是个跑在单机或数采工作站上的本地工具，团队之间靠 `recipe.json` 配方、HTML 报告或共享目录交接，不建账号体系、不收云端月费。
- **如果你要硬件遥操作录制驱动**：它只管「录完之后 → 开训之前」的体检、修片、合并和转格式；需要边缘隔离落盘与 MuJoCo 多臂仿真采集，请配合我的上游开源姐妹项目 **[RoboCollect Station](https://github.com/MAHONGHAO1/RoboCollect-Station)**（原生输出 LeRobot v2.1 并支持双 MCP 联动）。
- **运行要求**：Python `3.10–3.12`，CI 在 Windows、macOS（Apple Silicon）与 Ubuntu 三端全绿验证。

---

## 六、一起交流与共建

- **想让我免费帮你扫一份公开集，或者适配你们真机的 HDF5 / MCAP 结构？** 直接丢到 [Discussions #24](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/discussions/24) 或提 [Issue](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/issues)。
- **更多文档**：[互动展示页](https://mahonghao1.github.io/robodata/) · [English README](README.en.md) · [23 项规则明细](docs/RULES.md) · [完整云端实验](docs/BENCHMARKS_CLOUD.md) · [v2.2+ 真机精度审计](docs/QC_BENCHMARK.md) · [9 个公开集抽查](docs/PUBLIC_STUDIO_AUDIT.md) · [路线图](docs/ROADMAP.md) · [贡献指南](CONTRIBUTING.md) · [更新日志](CHANGELOG.md) · [MIT 协议](LICENSE)
- **国内同行交流（小红书「具身数据交流群」）**：欢迎打开小红书扫码进来吐槽真机数采、洗数据、LeRobot 合并踩过的坑（二维码有效期至 `2027-01-08`）：

<img src="docs/assets/community-xhs-group-qr.jpg" alt="小红书 具身数据交流群 二维码" width="220" />
