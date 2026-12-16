# 验收判据（RoboData Rules）

这份表是质检引擎实际执行的判据，不是口头建议。每条明确写清楚判什么、默认阈值是多少、不通过时报告里怎么记录。
规则版本 `RULE_VERSION = 2.6.2`（共 **23 项内置单条质检规则** + **零代码声明式自定义厂规 `custom_team_rule`** + **第 3 层运动学成败初筛** + **第 4 层数据集级训练毒性诊断**）。阈值或判据语义变更会同步升级 `RULE_VERSION`，旧报告带各自版本号留档。

判据实现同源位置：`robodata/quality.py`、`robodata/studio/metrics.py`、`robodata/studio/visual_qc.py`、`robodata/studio/custom_rules.py`、`robodata/studio/outcome_triage.py` 与 `robodata/studio/dataset_toxicity.py`。`v2.4.0` 起 CLI `robodata check` 与 Studio 工作台共享同一套多格式规则引擎（覆盖 LeRobot v2.0/v2.1/v3.0、HDF5、ROS 2 `.mcap`、ROS 1 `.bag`、RLDS `.tfrecord`）。

---

## 默认基础阈值

| 参数 | 默认值 | 作用 |
|---|---|---|
| `interval_relative_tolerance` | `0.10` | 采样间隔相对容差，按期望间隔 `1/fps` 的 10% 计 |
| `timestamp_absolute_tolerance` | `1e-5` | 时间戳绝对容差（秒） |
| `video_timestamp_tolerance_frames` | `0.5` | 视频帧 PTS 与样本时间对齐容差（帧） |
| `static_min_frames` | `8` | 判定整段信号死锁静止的最小任务帧数 |
| `static_epsilon` | `1e-6` | 整段状态或动作全维度最大极差低于该值时判为静止死锁 |
| `spike_min_abs` | `2.5` | 单帧孤立毛刺回跳的最小幅度阈值 |
| `spike_ratio` | `15.0` | 单帧毛刺相对邻域跨桥值与常规步长的突跳倍数阈值 |
| `max_step_delta` | `0.0` | 可选相邻帧绝对跳变上限（`> 0` 时启用，可通过 `--max-step-delta` 指定） |

- 采样间隔合并容差：`期望间隔 × 0.10 + 1e-5` 秒。
- 视频时间对齐容差：`max(1e-5, 0.5 ÷ fps)` 秒。
- 标准必需字段：`episode_index`、`frame_index`、`timestamp`、`observation.state`、`action`。

---

## 一、表格与物理信号检查（10 条）

### `required_fields` 必需字段
判据：上述五个核心字段是否齐全。
不过时：`缺少必需字段`，证据附 `missing_fields` 数组。

### `row_count` 任务长度
判据：实际行数是否等于源元数据声明的 `expected_length`（行数为 0 单独报错）。
不过时：`任务实际长度与源元数据不一致`，证据 `{"expected": …, "actual": …}`。

### `episode_identity` 任务编号一致性
判据：任务内每一行的 `episode_index` 是否都等于当前任务编号。
不过时：`样本任务编号与当前任务不一致`。

### `vector_shape` 状态与动作维度
判据：`observation.state` 和 `action` 形状是否与源 `features` 声明的 `shape` 一致。
不过时：`字段维度与声明不一致`，证据附 `expected_shape` 与 `actual_shape`。

### `numeric_finite` 数值有限性
判据：必需字段每个数值均可转为有限浮点数（无 `NaN`、无 `Inf`）；`episode_index`、`frame_index`、`timestamp` 必须为标量。
不过时：`字段含非数值、非有限值或无效标量`，证据附字段名、行号与原值。

### `frame_index` 帧索引连续性
判据：任务内 `frame_index` 从 `0` 开始、步长严格为 `1`。
不过时：`帧索引不符合任务内连续序列`，证据 `{"expected": 行号, "actual": 实际值}`。

### `timestamp_monotonic` 时间单调性
判据：任务内时间值非负，且相邻样本严格递增（不重复、不倒退）。
不过时：`任务时间值为负` 或 `时间值重复或倒退`。

### `timestamp_interval` 采样时间间隔
判据：相邻样本间隔是否落在 `1/fps` 容差带内；源数据未提供有效 `fps` 时记为 `not_checked`，不伪造通过。
不过时：`相邻样本时间间隔超出容差`，证据 `{"expected_seconds", "actual_seconds", "tolerance_seconds"}`。

### `signal_non_static` 状态与动作非死锁
判据：当任务帧数 `>= static_min_frames`（默认 8 帧）时，检查 `observation.state` 与 `action` 在整条任务内的全维度最大极差是否大于 `static_epsilon`（`1e-6`），拦截从臂掉线、编码器卡死或空录废片。
不过时：`整条任务状态或动作信号完全静止（疑似编码器卡死或空录）`。

### `signal_step_spike` 单帧信号毛刺与突变
判据：在五点局部窗口内检测单帧大幅突跳并立即回跳原轨迹的孤立毛刺（跳变幅度 `>= spike_min_abs` 且相对邻域跨桥值、侧翼步长及常规步长比值 `>= spike_ratio`），区分正常二值阶跃（如吸盘 `0 -> 1` 保持）与真实通信错包/编码器瞬态跳变；显式传入 `max_step_delta > 0` 时同步拦截超限步长。支持按通道语义非破坏修复（四元数 SLERP / 欧拉角解卷绕 / 离散夹爪保护）。
不过时：`状态通道出现单帧孤立毛刺回跳` 或 `相邻帧状态跳变超出物理上限`。

---

## 二、视频检查（3 条，逐相机）

多相机数据集逐路独立解码核验；任一路未执行完则对应规则整体标为未检查。

### `video_decode` 视频完整解码
判据：视频文件存在且能完整解码到末尾。
不过时：`读取相机视频失败（相机名）`，归类 `load_failure`（CLI 退出码 `2`）。

### `video_frame_count` 视频帧数对齐
判据：解码出的视频帧数是否等于样本行数。Studio 支持一键尾部帧对齐（`align_tail_mismatches`）。
不过时：`相机视频帧数与样本行数不一致`，证据 `{"video_frames", "table_rows"}`。

### `video_timestamp_mapping` 视频与样本时间对应
判据：每帧 PTS 时间与同序号样本 `timestamp` 差值在容差内，且样本时间落在视频可读范围 `[首 pts − ε, 末 pts + ε]` 内（`ε = max(1e-5, 0.001 ÷ 视频fps)`）。
不过时：`相机视频帧与样本时间差超出容差，或样本时间超出视频可读取范围`。

---

## 三、Studio 物理控制与遥操质量检查（6 条，Warning / Info 分级不盲目阻断）

### `head_tail_idle` 首尾静止死区
判据：检测轨迹开头发呆与结尾未及时停录的静止区间，自动给出安全裁剪建议 `[suggested_trim_in, suggested_trim_out]`。

### `high_action_jerk` 动作高频抖动 + SPARC / LDJ
判据：检测遥操持续高频反向抖动；同步计算时长无关的 **SPARC（频谱弧长，纯 `np.fft.rfft`）** 与 **LDJ（对数无量纲加加速度）**。`v2.4.5` 起一键几何保真平滑采用**自适应零奈奎斯特升级**（先尝试 `Savitzky-Golay (w=5, p=2)`，随后强制复跑 `_detect_action_jerk` 核验残余抖动；若仍超标则自动升档零奈奎斯特二项低通 `binomial w=5 → w=7` 精确归零 `H(π)=0`，保持单位四元数模长、欧拉角最短弧与离散夹爪跳变）；若平滑后仍未消除抖动则标记 `resolved=false` 且**不退还健康分扣分**。

### `gripper_chatter` 夹爪反复犹豫抽搐
判据：基于迟滞阈值检测 2 秒滑动窗内夹爪高频反复开合。

### `state_action_lag` 状态-动作控制滞后（含 `v2.3+` 同批次硬件伺服延迟自动标定与 `v2.6.2` 双臂超额延迟校准）
判据：自动区分绝对位置空间与 Delta/速度动作空间；基于运动关节有效行程加权速度互相关（`>=40 Hz` 下先经零相移 `[1, 2, 1] / 4` 二项预滤波并自动排除平行夹爪接触柔顺干扰）与残差下降比检测 `>=3` 帧控制延迟（容忍正常 `0–1` 帧跟随滞后与 Delta 空间），支持一键非破坏时间对齐（`lag_shifts`）。
- **同批次伺服延迟自动标定与超额延迟对齐（`calibrate_cohort_servo_lag`）**：真实主从遥操硬件或位置伺服（如 Feetech/Dynamixel 主从臂 SO-101 固有 `~3` 帧、50 Hz 双臂 ALOHA PD 伺服固有 `2` 帧）普遍存在全批次一致的 `2–4` 帧物理马达跟随延迟。当同一批次有效活动轨迹中有 `>=60%`（3 条时 100%、4 条时 75%）呈现一致的 `2–4` 帧延迟（距批次中位数 `<=1` 帧）时，引擎自动将其识别为**机型固有硬件特征**（`lag_is_hardware_characteristic = true`），将严重度从 `warning` 降级为蓝色 `info`（**0 健康分误扣**）；若同批次混有重度滞后离群故障（如 `>=6` 帧卡顿工位），自动按**超额滞后量 `ep_lag - cohort_servo_lag`** 计算补偿帧数且批处理仅对齐离群故障，避免误剥离正常轨迹的物理 PD 伺服前馈提前量。

### `action_tracking_stall` 指令发出但机械臂卡停
判据：仅在绝对位置动作空间启用；当动作指令持续显著偏离当前关节状态（`>=0.45 s`）且机械臂实际速度接近 0 时报警，定位碰撞顶死、堵转或电机掉使能区间。

### `joint_limit_saturation` 关节限位饱和或超速
判据：零配置下自动检测“边界削波贴平 + 动作指令继续向外推 `>=10%` 极差”；在设置中选择内置机型预设（`so101 / aloha_vx300s / piper / franka_panda`）或自定义机型规格后，额外核验软限位余量（`<=2%`）与最大角速度包络。

---

## 四、Studio 视觉感知可用性检查（4 条，纯 NumPy 零 OpenCV）

后台默认抽检 `12` 帧 `320×180` 灰度画面；同时支持对单条轨迹按需执行 **2 fps 深度视觉精扫**。

### `camera_blackout_or_freeze` 相机黑屏或画面冻结
判据：检测极低亮度/方差黑屏帧，以及机械臂显著运动期间连续画面几乎无变化（MAD `< 0.8`）的卡帧冻结区间。

### `visual_blur` 画面运动模糊或失焦
判据：纯 NumPy 离散拉普拉斯方差（自动排除黑屏与无纹理纯色背景），拦截持续失焦或相对本段 `p75` 锐度骤降 `>78%` 的模糊帧。

### `visual_exposure` 画面严重过曝或欠曝
判据：统计高光溢出（`>=248`）与暗部死黑（`<=10`）像素占比，区分镜头反光过曝、严重欠曝与纯黑掉线。

### `visual_occlusion_or_flash` 镜头遮挡或光照骤变
判据：捕捉相邻采样帧间亮度剧变（`>=55`）或边缘锐度与纹理方差同步骤降（典型腕部相机被夹爪/手部近距遮挡或灯光频闪）。

---

## 五、零代码声明式自定义厂规（`custom_team_rule`）

为满足不同产线和客户的交付验收标准，同时杜绝执行任意外部 Python 插件代码带来的安全风险，RoboData 提供**纯数据 JSON 声明式自定义厂规**（`robodata/studio/custom_rules.py`，可在工作台设置页配置或随团队 Recipe 共享）：

```json
{
  "enabled": true,
  "min_duration_s": 3.0,
  "max_duration_s": 45.0,
  "min_frames": 90,
  "max_frames": 1500,
  "required_cameras": ["up", "wrist"],
  "channel_bounds": [
    { "channel": "shoulder_lift", "min": -90.0, "max": 90.0, "target": "both" },
    { "channel": "#5", "min": 0.0, "max": 100.0, "target": "action" }
  ]
}
```

支持的四类零代码约束：
1. **轨迹时长上下限**（`min_duration_s` / `max_duration_s`，单位秒）；
2. **轨迹总帧数上下限**（`min_frames` / `max_frames`，整数帧）；
3. **必含相机列表**（`required_cameras`，支持完整相机键名或末尾短名如 `wrist`，最多 16 路）；
4. **通道数值上下限**（`channel_bounds`，按通道名、子串或 `#索引` 对 `state` / `action` / `both` 校验 `[min, max]`，最多 32 项，自动定位首个越界帧号与时间戳）。

任一约束未通过时，产出 `rule = "custom_team_rule"`（`severity = "warning"`），在双语诊断消息与 `evidence.reasons` 中列出全部具体违规项。

---

## 六、第 3 层成败初筛与第 4 层数据集级训练毒性诊断

- **第 3 层运动学成败初筛（`outcome_triage.py`）**：同任务组内识别异常早停（`<38%` 中位时长）、全程未动夹爪疑似抓空、尾段反复重抓、多峰 k-NN 终点姿态偏离（仅置顶提示人工优先复核，绝不静默自动丢弃）。
- **第 4 层数据集级训练毒性诊断（`dataset_toxicity.py` + `insights.py`）**：
  - **状态–动作多模态冲突（`action_conflicts`）**：检测同任务相近阶段与物理状态下方向相反的动作指令，预防 BC / ACT 策略学习平均动作撞障；
  - **8×8 工作空间 2D 覆盖热力图（`workspace_coverage`）**：支持命名末端 XY 通道或自动 SVD-PCA 主平面投影，输出网格覆盖率、空间香农熵与热点集中度；
  - **多样性引导去重（`diversity_selection`）**：在近似重复轨迹簇内优先保留高健康分代表样本。

---

## 七、状态、严重度与结论口径

每条核心规则的执行覆盖状态：

| 取值 | 含义 |
|---|---|
| `performed` | 已实际执行 |
| `unavailable` | 因前置条件缺失未执行（如缺字段、源未声明 `fps`、显式传 `--skip-video` 等） |

单条任务与批次状态：

| 取值 | 含义 |
|---|---|
| `passed` | 无阻断性 issue 且核心规则全部 `performed` |
| `issues` | 命中数据或加载问题 |
| `incomplete` | 存在 `unavailable` 未执行判据（传 `--fail-on-incomplete` 时 CLI 返回退出码 `4`） |

`severity` 与 `category` 口径：

| 字段 | 取值 | 含义 |
|---|---|---|
| `severity` | `error` | 硬性结构、解码或数值/毛刺判据不通过 |
| `severity` | `warning` | 遥操物理质量、视觉可用性或自定义厂规告警（扣减健康分并提示修复/裁剪） |
| `severity` | `info` | 补充记录或已标定机型硬件固有延迟特征（不扣健康分、不阻断门禁） |
| `category` | `data_issue` | 数据本身不合规（CLI 退出码 `3`） |
| `category` | `load_failure` | 文件缺失、损坏或视频无法解码（CLI 退出码 `2`） |
| `category` | `not_checked` | 显式记录未检查项，让状态变为 `incomplete` |

---

## 八、能力边界与已知坏样本回归集

### 明确不判的边界（原样写入报告 `limitations`）

- 只检查数据记录与容器内视频流的时间戳对应关系，**不证明物理相机硬件触发同步或多机位硬件同步**。
- 物理与毒性诊断衡量的是信号平滑度、控制一致性与空间覆盖度，**不能替代真机安全围栏或闭环任务成功率评测**。
- 本地完整性比对仅针对本地文件与下载清单，默认不自动联网重验远端仓库。

### 已知坏样本回归集（`fixtures/known-bad/`）

仓库自带 8 个最小可复现坏样本（每个目录含 `EXPECTED.md` 声明应当命中的判据），通过 `robodata verify-fixtures` 一键做 `8/8` 反例回归，也可直接拿去测试你自己的质检脚本：

| 目录 | 注入故障 | 应当命中判据 |
|---|---|---|
| `missing-camera/` | 缺失一路相机视频文件 | `video_decode` |
| `frame-gap/` | `frame_index` 出现断号 | `frame_index` |
| `nan-joint/` | 关节数组含 `NaN` | `numeric_finite` |
| `length-mismatch/` | 表格行数与元数据声明不符 | `row_count` |
| `timestamp-jump/` | 相邻帧时间戳间隔跳变超容差 | `timestamp_interval` |
| `video-length/` | 视频帧数与表格行数不一致 | `video_frame_count` |
| `frozen-joint/` | 整条任务关节信号完全静止死锁 | `signal_non_static` |
| `joint-step-spike/` | 单帧孤立瞬态编码器毛刺跳变 | `signal_step_spike` |
