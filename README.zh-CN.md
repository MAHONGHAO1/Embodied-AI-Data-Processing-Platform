# RoboData

跑在本地、绝不改原文件的**具身智能机器人数据质检、物理级修复与格式提纯工作台**——开训前先过一遍，不糟蹋采集费，不白烧 GPU。

[English (Default)](README.md) | **简体中文**

[![CI](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml/badge.svg)](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/robodata-workbench.svg)](https://pypi.org/project/robodata-workbench/)
[![Python 3.10–3.12](https://img.shields.io/badge/python-3.10--3.12-blue.svg)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![展示页](https://img.shields.io/badge/page-mahonghao1.github.io%2Frobodata-1677ff.svg)](https://mahonghao1.github.io/robodata/)

---

### 为什么做这个工具？

做具身智能模仿学习（ACT / Diffusion Policy / VLA）的团队，在**「数据采集完 → 进模型训练前」**这最后一公里，普遍被三个现实坑卡死：

1. **格式一地鸡毛、环境互相打架**：数采团队用 ROS 2 `.mcap`、老设备用 ROS 1 `.bag`、开源集是 RLDS / HDF5、训练框架要 LeRobot v2/v3。为了读一眼数据去装 TensorFlow 或 ROS 1，经常直接把训练机的 PyTorch / ROS 2 环境冲坏。
2. **数据贵得要死，遇脏帧却只能“整条删”**：一条真机遥操作轨迹都是人工带着设备一条条采出来的。行业常规做法是遇到 1~2 帧传感器跳变或尾帧缺帧就直接整条删掉——其实 98% 的帧都是好的，直接删等于白烧采集费。
3. **“垃圾进，垃圾出”，格式通过照样训崩**：文件能打开不代表能训——里面常混着**状态-动作控制滞后、机械臂卡停、关节顶限位、镜头模糊/遮挡、抓空失败轨迹，甚至同一状态下动作相反的多模态冲突**，花几十小时 GPU 训完上真机才发现发呆乱抓。

![RoboData Studio 15 秒实操工作流演示](docs/assets/robodata-studio-demo.gif)
*本地工作台 15 秒实操：只读秒开数据集 → 四维具身健康看板与 23 项规则体检 → 物理保真修复与前后波形叠图 → 零拷贝导出与四维验收报告。*

![3D 双臂 ALOHA 同场景 2×2 闭环对比（保留位姿 #1042）](docs/assets/aloha-3d-2x2-eval1042.gif)
*保留场景 `#1042` 同位姿闭环对比（官方 LeRobot `ACTPolicy`）：上排原始脏数据（Arm A）与有问题直接删（Arm D）双双失败；下排 RoboData 零标注自动修复（Arm B）与纯净上限（Arm C）顺利完成双臂交接。*

```bash
# 推荐：独立隔离安装（绝不干扰你现有的 ROS 2 / PyTorch / numpy 1.26 训练环境）
uv tool install "robodata-workbench[all]"   # 或：pipx install "robodata-workbench[all]"
robodata open demo                          # 离线打开内置 2.16 MB 真实 SO-101 双摄样本
robodata open /path/to/data                 # 只读打开你自己的目录，绝不改动源文件
robodata desktop-shortcut                   # 可选：在桌面生成双击启动图标（外包/标注员免敲命令直接用；也可直接双击 launchers/ 下的启动脚本）
```

<details>
<summary>pip 安装、多天安全合并命令、精简安装与干净升级</summary>

兼容 `numpy>=1.26,<3` 与 `pyarrow>=16,<26`（CI 覆盖 Python 3.10 + `numpy 1.26` 最低依赖矩阵）：

```bash
pip install "robodata-workbench[all]"
```

把不同天采的 LeRobot 数据合到一起（绕开 `lerobot#5576` / `#3177` 时间戳报错）：

```bash
robodata merge ./day1_am ./day2_pm -o ./merged_v3 \
  --camera-remap 1:observation.images.cam_top=observation.images.cam_high \
  --min-frames 16 --val-ratio 0.1
```

- `pip install robodata-workbench` — 仅装命令行质检
- `pip install "robodata-workbench[web]"` — 命令行 + 网页工作台（无需 Node.js）
- `pip install "robodata-workbench[formats]"` — 纯 Python `h5py`、`mcap`、`mcap-ros2-support`
- `pip install --upgrade --force-reinstall --no-cache-dir "robodata-workbench[all]"` — 干净升级（保留 `exports/`）

</details>

---

## 一、从杂乱原始数据到可训练数据集：完整 5 步能力（`v2.3.0`）

1. **多源零依赖导入 + 总目录毫秒级递归扫描（进得来）**
   - 纯 Python 只读直开 **LeRobot v2/v3、HuggingFace 仓库、HDF5（整条或单帧分片）、RLDS（免装 TensorFlow）、ROS 2 `.mcap`（含双臂多 Topic 嵌套录包 + 相机时钟自动对齐）、ROS 1 `.bag`（免装 ROS 1，能抢救 `Ctrl+C` 崩溃残包）**。
   - **「扫描总目录」**：面对从 OSS/网盘下载下来层层嵌套的混合目录，`4.1 ms` 自动归组认出全部子集，支持格式胶囊筛选和批量多选导入/合并/批处理入队。
2. **四维具身专业质检内核（23 项内置规则 + 成败分诊 + 训练集毒性，零 OpenCV/SciPy）（查得清）**
   - **格式与时序完整度（8 项）**：必需字段、行数、编号、维度、NaN/Inf、帧号连续、时间单调性、采样间隔。
   - **物理控制与平滑度（8 项 + 零代码自定义厂规）**：**State–Action 控制滞后**（自动区分绝对位置与 Delta 动作空间，并**智能识别全批一致的 `2~4` 帧机型固有微延迟为蓝标提示不误扣分**，仅对真延迟故障亮黄牌）、**发指令卡停**、**零配置/按机型预设（SO-101/ALOHA/Piper/Franka）关节限位饱和**、**网页填数字零代码自定义厂规**（时长/帧数/必含相机/关节上下限，纯 JSON 共享 `100%` 防木马）、时长无关 **SPARC / LDJ 平滑度**、首尾发呆死区、高频手抖、夹爪犹豫抽搐、死锁静止与单帧飞点。
   - **视觉感知可用性（每路相机 7 项）**：视频解码、音画帧对齐、PTS 映射、黑屏/冻帧，新增 **运动模糊/失焦、严重过曝/欠曝、瞬间镜头遮挡/闪爆** 检测，支持单条按需 **2 fps 深度视觉精扫**。
   - **数据集级训练毒性 + 第 3 层成败初筛**：检测同任务相似状态下的 **多模态动作冲突**（防 BC/ACT 取平均撞墙）、画出 **8×8 工作空间 2D 覆盖热力图**、提供 **多样性引导去重**，以及多峰 k-NN 疑似失败轨迹置顶复核（绝不偷偷删数据）。
3. **高速多摄审查与物理可逆一键修复（看得爽、修得准）**
   - 多路摄像头支持 **4× / 5× 倍速流畅播放**，配 60fps 波形图、3D 末端轨迹、深度伪彩、子任务切分、在线改指令与可选本地安全 VLM 助手。
   - 所有修复记在 `recipe.json`（原文件 100% 默认只读），支持顶栏**「保存/接力进度」**（一键下载几 KB 进度文件微信传同事，或主动存到数据文件夹旁拔硬盘换电脑接着标，撞车时自动弹出二选一防覆盖保护）以及 Before/After 波形叠图对比：**按通道语义修毛刺（四元数 SLERP + 欧拉角防卷绕 + 离散夹爪保护）**、**一键控制滞后对齐**、**几何保真 Savitzky-Golay 平滑**。
4. **多核并行转格式、多批次安全合并与批处理队列（出得快、合得稳）**
   - 逻辑硬链接导出 **约 `0.2s` 出盘**（且应用 Lag 对齐或几何平滑重写 Parquet 时**依然保留视频硬链接零拷贝**）。
   - 支持 **自动 / GPU / CPU 多进程 / 兼容单线程** 加速，导出 **LeRobot v3.0 / v2.1 / ALOHA HDF5 / Parquet**；内置算子工具箱（降帧/缩放/裁剪/单位/增量变换）、专治 `lerobot#5576/#3177` 的 **`safe_sharded` 多批次安全合并** 与批处理队列。
5. **验收交付与自动化门禁（管得住）**
   - 一键生成 **四维 HTML / Markdown / JSON 质量验收报告**，本地资产血缘管理，以及可直接卡在流水线里的 **GitHub Action CI 门禁（JUnit / SARIF）**。

---

## 二、跟常见工具怎么分工？（坦诚说边界）

| | Foxglove / Rerun | 自己写脚本 | LeRobot 原生 CLI | 商业云平台 | **RoboData（MIT）** |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **数据放哪** | 本地 | 本地 | 本地 | 几十 GB 传云端 | **100% 本地，绝不改原盘** |
| **支持格式** | 录包 / MCAP | 用一个写一个 | 仅 LeRobot | 平台绑定 | **LeRobot v2/v3、HF、HDF5、RLDS、MCAP、ROS 1 bag** |
| **专业质检** | 只管可视化回放 | 零散 `if-else` | 基础格式校验 | 基础网页播放 | **23 项物理/视觉规则 + 多模态冲突 + 2D 覆盖热力图** |
| **修复清洗** | 只看不修 | 遇错多半整条删 | 遇错整条删 | 人工重标 | **SLERP 飞点修复 + Lag 对齐 + 几何平滑 + k-NN 分诊** |
| **合并导出** | 不负责训练导出 | 容易写歪时间戳 | 易撞 `#5576/#3177` | 平台导出 | **`safe_sharded` 安全合并 + 多核 v3/v2.1/HDF5 + CI 门禁** |

**坦诚说我们不做什么**：RoboData 不是多人在线协同标注 SaaS，也不做真机遥操作硬件驱动；我们专注把单机/产线级的**「数据质检 → 物理提纯 → 多核转格式/安全合并」**做到最省心。团队之间靠可复现的 `recipe.json`、HTML 验收报告和标准导出包交接，没有任何平台锁定。

**为什么越来越多团队习惯开训前先过一遍它？**
- **直接省采集费、涨策略分**：把坏了 1~2 帧的昂贵真机轨迹救回来，不仅保留样本量，下文实测证明比“发现就删”策略分更高；
- **替 GPU 算力挡枪**：把控制滞后、镜头糊片、时间戳错位、动作冲突挡在几十小时训练之前；
- **统一交付验收尺子**：数采组、外包团队和算法组拿同一份四维 HTML 体检报告验收，不再扯皮；
- **装起来零心理负担**：独立工具链安装不碰训练环境，不改原文件，导出全是开源标准格式。

---

## 三、硬核实测证明

### 1. 下游策略闭环实证：「能修则修」真的胜过「发现就删」

基于 **HuggingFace 官方原版 LeRobot `ACTPolicy`** 在 3D 双臂 ALOHA（`480×640`，NVIDIA L4，3 个随机种子 `42/102/202` × `20,000` 步，每 5k 步测 50 个固定 3D 位姿 → 全流程每组 `N = 600` 条闭环评估，**零真值故障标签**；坏片检出 `100% F1`、`0` 误删，`36.8 秒` 救回 14 条可修轨迹）：

| 对照组 | 训练轨迹 | 峰值完整成功率 (`5k–20k`) | 三个种子明细 (`42 / 102 / 202`) | 全节点均值 (`N=600`) | 10k 步对比 | 动作抖动 RMS ↓ |
|---|---:|---:|:---:|---:|---:|---:|
| **A · 原始脏数据** | 56 条 | 20.0% ± 3.5% | `22% / 22% / 16%` | 11.8% | 12.0% | 45.1 rad/s² |
| **D · 有问题直接全删** | 26 条 | 42.0% ± 10.0% | `42% / 32% / 52%` | 30.8% | 28.7% | 37.3 rad/s² |
| **B · RoboData 自动修好留下来** | **40 条** | **48.0% ± 10.0%** | **`48% / 38% / 58%`** | **39.2%** | **42.0%** | **37.9 rad/s²** |
| **C · 全纯净数据（参考天花板）** | 40 条 | 56.0% ± 12.0% | `56% / 44% / 68%` | 48.7% | 51.3% | 35.5 rad/s² |

- **对比脏数据（A）**：峰值 **`2.40×`**（`+28.0 pp`，`p = 9.61e-8`），全节点均值 **`3.31×`**（`p = 3.54e-28`）。
- **对比直接删（D）**：3 个种子峰值**全部稳高 `+6.0 pp`**，全检查点均值显著领先 **`+8.3 pp`**（`p = 4.64e-4`），`10k` 步早期高 **`+13.3 pp`**（`p = 0.0039`）。
- **2D PushT（`DiffusionPolicy`）与真机 6-DoF SO-101（`ACTPolicy`）**：同样跑通 4 组对照，PushT 峰值覆盖率达 `69.3%`（追回纯净上限 `88.4%`），注噪真机 SO-101 4 项指标全胜盲删。
- **不人工注噪，直接洗官方真机 `lerobot/svla_so101_pickplace`（3 种子、`8k` 步、双 T4）**：保留全部 `40/40` 条轨迹，只修了 `3` 处原生单帧毛刺（`action[5]`），裁掉 `1,320` 帧头尾发呆（`-13.7%`，均分 `89.8 → 97.8`）。**看真正在干活的动作区间（`active_span`，`N=30`）**：3 颗种子全部压低了 `L1`（`4.67° → 4.58°`，`p=0.080`）、**`RMSE`（`7.43° → 7.31°`，`p=0.045`）**、全局 `p99`（`27.34° → 26.59°`）和**动作抖动（`-3.48%`，`p=0.017`）**。**也坦诚说另一面**：如果连着 ~13% 静止头尾一起算分（`full_span`），没裁剪的原始数据更贴合静止边界（`L1 4.36° vs 4.55°`，`p=0.0017`），但清洗组动作依然更稳（`-4.66%`，`p=0.0071`）。顺手只读扫了 30 条真实触觉 `TAPTIC` 数据，2.5 秒定位 `27/30` 条里的 `98` 处孤立单帧毛刺（均分 `55.0 → 80.7`，5 条连续多帧异常保守不动）。[完整双窗口统计与 4 份 Colab Notebook →](docs/BENCHMARKS_CLOUD.md)

![3D 双臂 ALOHA 三种子学习曲线、峰值成功率与平滑度](docs/assets/aloha-3d-3seed-benchmark.png)

<details>
<summary>展开：零注噪真机 SO-101 三种子双窗口对比图（NB-04）</summary>

![零注噪真机 SO-101 三种子双窗口对比图](docs/assets/so101-native-3seed-benchmark.png)

一键复现：[notebooks/colab_04_so101_native_real.ipynb](notebooks/colab_04_so101_native_real.ipynb)

</details>

### 2. `v2.2.0` 质检精确度、真机低误报与多核吞吐实测

本地 12 秒一键复现：`uv run --locked python scripts/bench_v220_qc_accuracy.py`（[完整真机审计报告 →](docs/QC_BENCHMARK.md)）

| 实测项 | 实测结果 | 说明 |
| :--- | :--- | :--- |
| **6 项 v2.2 新质检器**（滞后/卡停/限位/模糊/曝光/遮挡） | **100.0% 精确率 / 100.0% 召回率 / 100.0% F1（`0` 误报）** | 含正常 0–1 帧伺服与 Delta 动作负对照；`20/20` 滞后一键对齐回 `0` |
| **几何保真平滑（SPARC 改善）** | **`-3.151` → `-2.439`（`+0.713`）** | 四元数严格保持 `‖q‖ = 1.0 ± 1e-4`，二值夹爪逐字节无改动 |
| **8 套真实真机数据误报审计** | **健康双臂 MCAP 与 QuicCollect 全部 `0` 误报** | 准确揪出真机 SO-101 固有的 ~3 帧伺服滞后（仅黄牌提示不阻断） |
| **首屏加载与目录扫描** | **9 个公开 HF 集 `< 500 ms` · OSS 总目录扫描 `4.1 ms`** | `1,000` 条 / 10 万帧加载 `1.43 s`（内存增量 `+38.3 MB`） |
| **16 核多格式并行导出提速** | **ALOHA HDF5 `3.12×` · LeRobot v2.1 `2.22×` · 变换 v3.0 `1.78×`** | LeRobot v3.0 硬链接逻辑导出仅需 `~0.2 s` |

---

## 四、实际界面与底层工程取舍（`v2.2.0`）

**1. 四维具身数据健康看板 — 23 项实时规则、状态-动作多模态冲突与 8×8 工作空间 2D 覆盖热力图**
![RoboData v2.2.0 四维具身数据健康看板](docs/assets/studio-v220-overview.png)

**2. 专业模式 — 多摄 4×/5× 流畅同步、`uPlot` 波形前后修复叠图、3D PCA 轨迹与 Turbo 深度伪彩**
![RoboData 专业模式、3D PCA 轨迹与 Turbo 伪彩](docs/assets/studio-v201-pro-3d.png)

<details>
<summary>展开底层工程取舍表与 GitHub Action CI 门禁配置</summary>

| 工程难题 | 常见简单做法的坑 | RoboData 的做法 | 源码 |
| :--- | :--- | :--- | :--- |
| **SO(3) 与夹爪毛刺修复** | 标量硬拉直线破坏四元数单位模长、误伤 `±π` 欧拉角卷绕、凭空造出半开合 `0.5` 夹爪 | 先按通道语义分型：四元数走半球对齐 **SLERP**、欧拉角解卷绕、二值夹爪严格保护 | [channel_semantics.py](robodata/studio/channel_semantics.py) · [spike_repair.py](robodata/studio/spike_repair.py) |
| **控制滞后 vs. Delta 空间** | 直接拿位置互相关在平缓曲线上漏检，遇到 Delta 动作集又满屏误报 | 自动识别位置/Delta 空间；改用速度互相关 + 残差比 `√(1-r)`，天然容忍正常 0–1 帧伺服滞后 | [physics_qc.py](robodata/studio/physics_qc.py) |
| **多峰任务落点分诊** | 全局单一中位数 + MAD 会把合法的多工位/多箱放置任务误判为异常 | 升级为纯 NumPy **k-NN 局部近邻距离（`k=3`）**多峰共识，只置顶不自动删 | [outcome_triage.py](robodata/studio/outcome_triage.py) |
| **多天合并时间戳炸裂** | 粗暴拼接不同 `time_base` 的 MP4 触发 `lerobot#5576` / `#3177` 报错 | 默认 **`safe_sharded` 独立分片硬链接**、自动映射相机名（`#2326`）并重算 `meta/stats.json` | [merge.py](robodata/studio/merge.py) |
| **4×/5× 多摄冻帧卡死** | 高倍速频繁改 `<img src>` / `<video>.currentTime` 打满连接池锁死解码器 | 单通道离屏跳帧器（`LatestFrameImage`）+ `!seeking` 冷却同步 | [LatestFrameImage.tsx](frontend/src/studio/components/LatestFrameImage.tsx) · [useStudioPlayback.ts](frontend/src/studio/useStudioPlayback.ts) |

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

## 五、开源共建与交流

- **免费帮你跑数据集体检 / 提你的真机 HDF5 或 MCAP 适配**：直接来 [Discussions #24](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/discussions/24) 或提 [Issue](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/issues)。
- **参与路线图投票与共建**：[Discussions #25](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/discussions/25) · [完整路线图](docs/ROADMAP.md) · [贡献指南](CONTRIBUTING.md)
- **更多文档**：[English README](README.md) · [v2.2 质检精度与真机审计](docs/QC_BENCHMARK.md) · [完整云端策略实验](docs/BENCHMARKS_CLOUD.md) · [23 项规则明细](docs/RULES.md) · [公开集审计](docs/PUBLIC_STUDIO_AUDIT.md) · [对外宣传文案包](docs/LAUNCH_KIT.md) · [变更记录](CHANGELOG.md) · [MIT 协议](LICENSE)
- **国内同行交流（小红书「具身数据交流群」）**：欢迎打开 **小红书** 扫码入群交流真机数采、脏数据清洗与 `v2.2` 使用反馈（有效期至 `2027-01-08`）：

<img src="docs/assets/community-xhs-group-qr.jpg" alt="小红书 具身数据交流群 二维码" width="220" />
