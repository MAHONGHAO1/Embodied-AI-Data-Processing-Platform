<!-- Copywriting note: Lead with strengths and measured numbers. State scope once, in the closing 'Where it fits' section. Do not use self-labels like honest/candid/坦诚/老实/不宣称; keep non-significant or unfavorable results in docs/BENCHMARKS_CLOUD.md, not on the first screen. -->
# RoboData

**别等显卡跑了一整晚，才发现机器人数据里混了坏片。**

**简体中文（默认）** | [English](README.en.md)

[![CI](https://github.com/MAHONGHAO1/RoboData-Workbench/actions/workflows/tests.yml/badge.svg)](https://github.com/MAHONGHAO1/RoboData-Workbench/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/robodata-workbench.svg)](https://pypi.org/project/robodata-workbench/)
[![Python 3.10–3.12](https://img.shields.io/badge/python-3.10--3.12-blue.svg)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![互动展示页](https://img.shields.io/badge/interactive-mahonghao1.github.io%2Frobodata-c43c1c.svg)](https://mahonghao1.github.io/robodata/)

这是我被机器人遥操数据坑多了以后写的一个本地开源工具（当前版本 **`v2.6.2`**，新增 50Hz 双臂运动加权相位滞后检测与批次相对超额延迟对齐、上游 `meta/calibration.json` + `meta/sync_audit.jsonl` 只读解析与 Three.js 3D 标定相机视锥体）。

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

## 二、现在版本（`v2.6.2`）到底能帮你干什么？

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

为了弄清「修好留下来」到底值不值，我拿 **HuggingFace 官方原版 LeRobot**（`ACTPolicy` / `DiffusionPolicy`）在云端做了对照，专门设了一个公平的 **「有问题直接全删」对照组（Arm D）**——它和 RoboData 一样裁头尾发呆，只是遇上毛刺或尾差一律直接扔掉。清洗时**不给工具任何答案**。

### 1. 2D PushT · 修好留下来 vs 直接全删（官方 `DiffusionPolicy` · L4 `bf16` · 3 种子）

- 零标注找出故障 **`99.2% F1`**，`160` 条里救回 `159` 条有效轨迹（`v2.6.2` 批次相对超额延迟对齐精准平移 `24/24` 条滞后异常轨 `+4` 帧，保留正常轨迹固有伺服相位）。
- 训到 `@20k` 步 IoU **`77.0%`（`76.95% ± 4.47%`）**：比直接全删高 **`+19.9 pp`（95% CI `13.9–25.8`，`p = 2.3e-10`）**，比原始脏数据高 **`+12.5 pp`（`p = 1.5e-4`）**；把全部检查点（`N=600`）合起来看，比直接全删仍高 `+13.6 pp`（`p = 2.4e-16`）。
- 高精度推到位（IoU `≥95%`）的比例从直接全删的 `18.7%` 提到 **`50.7%`（`+32.0 pp`，`p = 1.2e-9`），略超全纯净数据训出来的 `48.7%`**；动作加速度抖动从 `v2.4.4` 的 `1,045.5` 压低 **`-46.3%` 至 `561.4`**。

### 2. 3D 双臂 ALOHA 抓方块 · `v2.4.4` 五组对照（官方 `ACTPolicy` · A100 `bf16` · 3 种子 × 2 万步）

把**镜头糊片+强光遮挡**、**电机卡停+关节顶限位**、**控制滞后**和**手部抖动**全混进 62 条训练集，并加了一组 **「旧版 17 规则基线」** 对照：

| 怎么处理这批数据 | 不可恢复故障 F1 | 留下轨迹 | 20k 步成功率（3 种子均值） | 三次分别（`42 / 102 / 202`） | 动作抖动 ↓ |
| :--- | ---: | ---: | ---: | :---: | ---: |
| **A · 原始脏数据** | — | 62 条 | 31.3% ± 4.2% | `36% / 30% / 28%` | 34.2 rad/s² |
| **D · 有问题直接全删** | 50.0% | 14 条 | 32.7% ± 8.3% | `30% / 42% / 26%` | 35.8 rad/s² |
| **V1 · 旧版 17 规则基线** | 50.0%（漏 12 条新故障） | 44 条 | 40.0% ± 10.0% | `30% / 50% / 40%` | 41.1 rad/s² |
| **B · RoboData `v2.4.4`（零标注）** | **100.0%（零漏检零误删）** | **40 条** | **40.7% ± 6.1%** | **`34% / 42% / 46%`** | **31.7 rad/s²** |
| **B++ · RoboData `v2.6.2`（50Hz 滞后+超额对齐）** | **100.0%（零漏检零误删）** | **40 条** | **46.7% ± 11.5%** | **`40% / 60% / 40%`** | **30.9 rad/s²** |
| **C · 全纯净数据（参考天花板）** | — | 40 条 | 52.0% ± 15.9% | `46% / 40% / 70%` | 29.4 rad/s² |

- **`22.3 秒`零标注揪出全部不可恢复故障（F1 `100.0%`）**，旧 17 规则漏掉 12 条模糊/遮挡/卡停废片（F1 `50.0%`）；40 条有效轨迹全部救回，留下的数据是直接全删的近 3 倍。
- **`v2.6.2` 把 50Hz 双臂控制滞后召回率从 `4/8` 拉满到 `8/8`（100%）**：`@20k` 步成功率达到 **`46.7%`**，比直接全删高 **`+14.0 pp`（95% CI `6.0–22.0`，`p = 0.0010`）**，比原始脏数据高 **`+15.3 pp`（`p = 0.0016`）**，同时动作抖动压到 **`30.9 rad/s²`**（比旧 17 规则稳 `24.8%`，贴近纯净上限 `29.4`）。
- 自适应零奈奎斯特平滑把导出轨迹最差加速度压低 **57 倍**（`0/40` 告警）。

![3D 双臂 ALOHA v2.4.4 五组三种子实测图](docs/assets/aloha-3d-3seed-benchmark.png)

### 3. 真机、触觉与导出吞吐

- **4 种格式 `640×480` 物理导出（`v2.4.4` 并行管线，T4 NVENC）**：HDF5 **`98.8 img/s`**、RLDS **`104.0 img/s`**、ROS 2 MCAP **`92.4 img/s`**、ROS 1 `.bag` **`111.9 img/s`**，比 `v1.6.1` 快 **`1.7×–2.1×`**，PTS 漂移全为 `0.000 s`，官方 `LeRobotDataset` 全通。
- **注噪真机 6-DoF SO-101 六组 3 种子（Blackwell RTX PRO 6000 `bf16`）**：`5.48 秒` 完成清洗，零标注揪出全部不可恢复故障（**`100.0% F1`**）；`v2.6.2` 批次相对超额延迟校准仅平移 `6/6` 条滞后异常轨（不再误移 26 条正常 Feetech 舵机伺服轨），把动作区 L1 误差从 `v2.4.4` 的 `5.21°` 压低至 **`4.68° ± 0.02°`**（较 `v2.4.4` 低 `0.52°`，`p = 0.00018`；较原始脏数据低 `0.27°`，`p = 0.024`；与全纯净真机上限 `4.65°` 统计无异，`p = 0.92`）。
- **零注噪原生真机 SO-101（`lerobot/svla_so101_pickplace`，Blackwell 3 种子）**：`4.84 秒` 体检完 40 条真实遥操轨迹并全部保留，均分 `89.8 → 100.0`；`v2.6.2` 关闭头尾空转裁剪（`No-Trim`）仅做毛刺与零奈奎斯特平滑时，消除了 `96%` 的开环起始静止边界偏移（整段 L1 **`4.51°`** vs 裁剪版 `5.07°`，贴平原盘 `4.49°`）。
- **零注噪真实触觉灵巧手 `TAPTIC`（Franka + 12-DoF xHand + 15 维触觉力，T4 3 种子）**：`27.7 秒` 零标注修掉 `22/24` 条里的 **`87` 处真实触觉力尖峰**（均分 **`53.9 → 88.1`**），`v2.6.2` 在不伤 10 Hz 灵巧手指捏合陡峭度的前提下，全 18 维测试集 L1 降至 **`0.0576`**（去毛刺状态集 **`0.0567`**，双双优于原盘 `0.0583 / 0.0572`）。

每组的完整配对统计（含各训练步数、各评测窗口）和按场景的参数建议（比如真机需要静止等指令时裁剪留几帧缓冲、灵巧手怎么开平滑），见 [完整云端实验](docs/BENCHMARKS_CLOUD.md)。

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
| **5 份可点开复现的 Colab** | [ALOHA](https://colab.research.google.com/github/MAHONGHAO1/RoboData-Workbench/blob/main/notebooks/colab_01_aloha_and_export_bench.ipynb) · [PushT](https://colab.research.google.com/github/MAHONGHAO1/RoboData-Workbench/blob/main/notebooks/colab_02_pusht_diffusion.ipynb) · [SO-101 注噪](https://colab.research.google.com/github/MAHONGHAO1/RoboData-Workbench/blob/main/notebooks/colab_03_so101_real_vla.ipynb) · [SO-101 零注噪](https://colab.research.google.com/github/MAHONGHAO1/RoboData-Workbench/blob/main/notebooks/colab_04_so101_native_real.ipynb) · [TAPTIC 触觉](https://colab.research.google.com/github/MAHONGHAO1/RoboData-Workbench/blob/main/notebooks/colab_05_taptic_native_real.ipynb) | [完整统计表](docs/BENCHMARKS_CLOUD.md) |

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
- uses: MAHONGHAO1/RoboData-Workbench@main
  with:
    data-root: datasets/my-lerobot-run
    source: so100
    format: sarif
    fail-on-incomplete: "true"
```

退出码：`0` 通过 · `2` 加载失败 · `3` 发现异常 · `4` 检查不完整（`--fail-on-incomplete`） · `1` 运行报错。

</details>

---

## 五、适用场景

- **适合谁**：做 ACT / Diffusion Policy / VLA 模仿学习，手里有几百到几千条真机或仿真轨迹，要在开训前体检、修片、合并、转格式的个人和团队。
- **怎么协作**：在单机或数采工作站本地运行，团队靠几 KB 的 `recipe.json`、HTML 报告或共享目录接力，不用账号、不用上云。
- **上下游搭配**：RoboData 管「录完之后 → 开训之前」；采集与边缘落盘交给上游姐妹项目 **[RoboCollect Station](https://github.com/MAHONGHAO1/RoboCollect-Station)**（原生输出 LeRobot v2.1，双 MCP 联动）。
- **运行环境**：Python `3.10–3.12`，CI 在 Windows、macOS（Apple Silicon）与 Ubuntu 三端全绿。

---

## 六、一起交流与共建

- **想让我免费帮你扫一份公开集，或者适配你们真机的 HDF5 / MCAP 结构？** 直接丢到 [Discussions #24](https://github.com/MAHONGHAO1/RoboData-Workbench/discussions/24) 或提 [Issue](https://github.com/MAHONGHAO1/RoboData-Workbench/issues)。
- **更多文档**：[互动展示页](https://mahonghao1.github.io/robodata/) · [English README](README.en.md) · [23 项规则明细](docs/RULES.md) · [完整云端实验](docs/BENCHMARKS_CLOUD.md) · [v2.2+ 真机精度审计](docs/QC_BENCHMARK.md) · [9 个公开集抽查](docs/PUBLIC_STUDIO_AUDIT.md) · [路线图](docs/ROADMAP.md) · [贡献指南](CONTRIBUTING.md) · [更新日志](CHANGELOG.md) · [MIT 协议](LICENSE)
- **国内同行交流（小红书「具身数据交流群」）**：欢迎打开小红书扫码进来吐槽真机数采、洗数据、LeRobot 合并踩过的坑（二维码有效期至 `2027-01-08`）：

<img src="docs/assets/community-xhs-group-qr.jpg" alt="小红书 具身数据交流群 二维码" width="220" />
