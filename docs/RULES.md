# 验收判据（RoboData Rules）

这份表是质检引擎实际执行的判据，不是建议。每条给出判什么、阈值是多少、不过时报告里怎么写。
规则版本 `RULE_VERSION = 2.2.0`（共 **23 项内置单条质检规则** + **第 3 层运动学成败初筛** + **第 4 层数据集级训练毒性诊断**）。阈值变动会改这个版本号，旧报告不会被新版本覆盖。

判据来源：`robodata/quality.py` 的 `RULES` 元组与 `DEFAULT_RULE_PARAMS`。这份文档与代码同源，以代码为准。

---

## 阈值

| 参数 | 默认值 | 作用 |
|---|---|---|
| `interval_relative_tolerance` | `0.10` | 采样间隔容差，按期望间隔的 10% 计 |
| `timestamp_absolute_tolerance` | `1e-5` | 时间绝对容差，秒 |
| `video_timestamp_tolerance_frames` | `0.5` | 视频帧与样本时间对齐容差，单位帧 |
| `static_min_frames` | `8` | 判定整段信号死锁的最小任务帧数 |
| `static_epsilon` | `1e-6` | 整段状态或动作最大极差低于该值时判为静止死锁 |
| `spike_min_abs` | `2.5` | 单帧孤立毛刺回跳的最小幅度阈值 |
| `spike_ratio` | `15.0` | 单帧毛刺相对邻域与常规步长的突跳倍数阈值 |
| `max_step_delta` | `0.0` | 可选相邻帧绝对跳变上限（`> 0` 时启用，可通过 `--max-step-delta` 指定） |

间隔容差合并计算：`期望间隔 × 0.10 + 1e-5` 秒。
视频对齐容差取两者较大：`max(1e-5, 0.5 ÷ fps)` 秒。

## 必需字段

```
episode_index  frame_index  timestamp  observation.state  action
```

---

## 一、表格与物理信号检查（10 条）

### `required_fields` 必需字段

判据：上面五个字段是否都在表里。
不过时：`缺少必需字段`，证据带 `missing_fields` 数组。

### `row_count` 任务长度

判据：实际行数是否等于源元数据声明的 `expected_length`。行数为 0 是另一种情况，单独报。
不过时：`任务实际长度与源元数据不一致`，证据 `{"expected": …, "actual": …}`。

### `episode_identity` 任务编号

判据：每一行的 `episode_index` 是否都等于当前任务编号。
不过时：`样本任务编号与当前任务不一致`。

### `vector_shape` 状态与动作维度

判据：`observation.state` 和 `action` 的形状是否等于源 `features` 声明的 `shape`。源没声明时按 6 维。
不过时：`字段维度与声明不一致`，证据带 `expected_shape` 与 `actual_shape`。

### `numeric_finite` 数值有效性

判据：必需字段的每个值能否转成浮点数且全部有限（无 NaN、无 Inf）；`episode_index`、`frame_index`、`timestamp` 还必须是标量，不能是数组。
不过时：`字段含非数值、非有限值或无效标量`，证据带字段名与原值。

### `frame_index` 帧索引连续性

判据：任务内每条的 `frame_index` 是否正好等于行号（从 0 开始、步长 1）。
不过时：`帧索引不符合任务内连续序列`，证据 `{"expected": 行号, "actual": 实际值}`。

### `timestamp_monotonic` 时间单调性

判据：时间值非负，且相邻样本严格递增（不重复、不倒退）。只在任务内比较。
不过时：`任务时间值为负，无法作为浏览时间` 或 `时间值重复或倒退`。

### `timestamp_interval` 采样时间间隔

判据：相邻样本的时间间隔是否落在 `1/fps` 的容差带内。来源没给有效 fps 时这条记为未检查，不算通过也不算失败。
不过时：`相邻样本时间间隔超出容差`，证据 `{"expected_seconds", "actual_seconds", "tolerance_seconds"}`。

### `signal_non_static` 状态与动作非死锁

判据：当任务帧数 `>= static_min_frames`（默认 8 帧）时，检查 `observation.state` 与 `action` 在整条任务内的全维度最大极差是否大于 `static_epsilon`（`1e-6`），拦截从臂掉线、编码器卡死或未开启遥操的废片。
不过时：`整条任务状态或动作信号完全静止（疑似编码器卡死或空录）`，证据带字段名、行数与实测极差。

### `signal_step_spike` 单帧信号毛刺与突变

判据：在五点局部窗口内检查 `observation.state` 是否存在单帧大幅突跳并立即回跳到原轨迹的孤立毛刺（跳变幅度 `>= spike_min_abs` 且相对邻域跨桥值、侧翼步长及常规步长比值 `>= spike_ratio`），从而区分正常开关量阶跃（如吸盘 `0 -> 1` 保持）与真实通信错包/传感器瞬态毛刺；若显式传入 `max_step_delta > 0`，同时拦截超过物理步长上限的相邻帧跳变。
不过时：`状态通道出现单帧孤立毛刺回跳` 或 `相邻帧状态跳变超出物理上限`，证据带关节名、局部五帧波形与突跳倍数。

---

## 二、视频检查（3 条，逐相机）

多相机时逐路都查；任何一路没查完，对应规则整体记为未检查。

### `video_decode` 视频完整解码

判据：视频文件存在且能完整解码到末尾。
不过时：`读取相机视频失败`（单相机）或 `读取相机视频失败（相机名）`，归类 `load_failure`。这一类会让整个运行返回非 0。

### `video_frame_count` 视频帧数

判据：解码出的帧数是否等于表格行数。
不过时：`相机视频帧数与样本行数不一致`，证据 `{"video_frames", "table_rows"}`。

### `video_timestamp_mapping` 视频与样本时间对应

判据：每一帧的 pts 时间与同序号样本的 `timestamp` 差值是否在容差内，且样本时间落在视频可读取范围 `[首 pts − ε, 末 pts + ε]` 内，`ε = max(1e-5, 0.001 ÷ 视频fps)`。
不过时：`相机视频帧与样本时间差超出容差，或样本时间超出视频可读取范围`，证据 `reasons` 取值为 `same_index_time_error`（同序号时间差超容差）或 `outside_readable_video_range`（样本时间超出视频范围）。

---

## 三、Studio 物理控制与遥操质量检查（v2.2 新增至 7 条，Warning 不乱阻断）

### `head_tail_idle` 首尾静止死区
判据：检测轨迹开头与结尾持续静止区间并自动建议安全裁剪范围 `[suggested_trim_in, suggested_trim_out]`。

### `high_action_jerk` 动作高频抖动 + SPARC / LDJ
判据：衡量遥操持续高频反向抖动；同步计算时长无关的 **SPARC（频谱弧长，纯 `np.fft.rfft`）** 与 **LDJ（对数无量纲加加速度）**，消除长轨迹长度混淆。可配一键几何保真 Savitzky-Golay 平滑（`smooth_configs`）。

### `gripper_chatter` 夹爪反复犹豫抽搐
判据：基于迟滞阈值检测 2 秒滑动窗内的夹爪高频反复开合。

### `state_action_lag` 状态-动作控制滞后（v2.2）
判据：自动区分绝对位置空间与 Delta/速度动作空间；基于速度互相关与残差下降比（$\sqrt{1-r}$）检测 `≥3` 帧控制延迟（容忍正常 0–1 帧伺服跟随滞后与 Delta 空间）。支持一键非破坏性时间对齐（`lag_shifts`）。

### `action_tracking_stall` 指令发出但机械臂卡停（v2.2）
判据：仅在位置动作空间运行；当动作指令持续显著偏离当前状态（`≥0.45s`）且机械臂关节速度接近 0 时报警，定位碰撞、卡死或电机掉使能片段。

### `joint_limit_saturation` 关节限位饱和或超速（v2.2）
判据：默认零配置检测“边界削波贴平 + 动作指令向外推 `≥10%` 极差”；在设置中选择内置机型预设（`so101 / aloha_vx300s / piper / franka_panda`）或自定义本地 `.json` 后，额外校验精确软限位余量（`≤2%`）与角速度包络。

---

## 四、Studio 视觉感知可用性检查（4 条，纯 NumPy 零 OpenCV）

Stage-2 后台默认抽检 `12` 帧 `320×180` 灰度画面；同时支持对单条轨迹触发按需 **2 fps 深度视觉精扫**。

### `camera_blackout_or_freeze` 相机黑屏或画面冻结
判据：检测极低亮度/方差黑屏帧，以及机械臂显著运动期间连续抽检画面几乎静止（MAD `< 0.8`）的冻结区间。

### `visual_blur` 画面运动模糊或失焦（v2.2）
判据：纯 NumPy 离散拉普拉斯方差（排除黑屏与纯色平墙），拦截持续低锐度失焦或相对本段 p75 锐度暴跌 `>78%` 的模糊帧。

### `visual_exposure` 画面严重过曝或欠曝（v2.2）
判据：统计高光溢出（`≥248`）与暗部死黑（`≤10`）像素占比，识别持续反光过曝或严重欠曝。

### `visual_occlusion_or_flash` 镜头遮挡或光照骤变（v2.2）
判据：捕捉相邻采样帧间亮度突变（`≥55`）或边缘锐度与纹理方差同步骤降（典型手/机械臂挡住腕部相机或灯光频闪）。

---

## 五、第 3 层成败初筛与第 4 层数据集级训练毒性诊断

- **第 3 层成败初筛（`outcome_triage.py`）**：同任务组内识别早停（`<38%` 中位时长）、未动夹爪抓空、尾段反复重抓、多峰 k-NN 终点偏离（只置顶复核，绝不自动删）。
- **第 4 层训练集毒性诊断（`dataset_toxicity.py` + `insights.py`）**：
  - **状态–动作多模态冲突（`action_conflicts`）**：同任务相近阶段与物理状态下检测相反动作指令，预防 BC/ACT 取平均撞障；
  - **8×8 工作空间 2D 覆盖热力图（`workspace_coverage`）**：支持命名末端 XY 或 SVD-PCA 投影，计算覆盖率、空间香农熵与热点集中度；
  - **多样性引导去重（`diversity_selection`）**：在近似重复簇内保留最高质量代表样本。

---

## 六、状态与结论口径

每条规则的覆盖状态：

| 取值 | 含义 |
|---|---|
| `performed` | 真的执行了 |
| `unavailable` | 执行不了（缺字段、缺 fps、没开视频检查等） |

任务状态：

| 取值 | 含义 |
|---|---|
| `passed` | 无 issue 且 13 条全部 `performed` |
| `issues` | 有 issue |
| `incomplete` | 有规则没执行到，结论不完整 |

issue 的 `severity` 与 `category`：

| severity | 含义 |
|---|---|
| `error` | 判据不通过 |
| `info` | 只是记录，不代表失败 |

| category | 含义 | 退出码影响 |
|---|---|---|
| `data_issue` | 数据本身不合规 | 计入质量失败 |
| `load_failure` | 文件读不出、视频解不开 | 返回 2 |
| `not_checked` | 该项没检查 | 不计失败，但会让状态变 `incomplete` |

`summary` 里的四个计数：`data_issue_count`、`load_failure_count`、`not_checked_count`、`passed_episode_count`。

---

## 四、明确不判的

下面这些不在判据内，报告的 `limitations` 字段会原样写出来：

- 只检查记录与文件内视频的时间对应，不代表硬件同步或双相机同步。
- 不判断动作的控制含义、物理安全性、任务成功率或训练适用性。
- 完整性比对只针对本地下载清单，没有重新做在线来源校验。

另有两项由运行方式决定，不进判据：`--skip-video` 时三条视频规则整体记为 `unavailable`；`--execution-demo video_timeout` 是明确标注的人为等待演示，不代表真实超时行为。

---

## 五、失败样本集

`fixtures/known-bad/` 收了一组故意做坏的包，每个附 `EXPECTED.md` 写明应该报哪条规则。它们用来验证判据本身有没有在工作，也能拿去测你自己的检查器。

| 目录 | 注入了什么 | 应当命中 |
|---|---|---|
| `missing-camera/` | 缺一路相机视频 | `video_decode` |
| `frame-gap/` | 帧索引跳号 | `frame_index` |
| `nan-joint/` | 关节值出现 NaN | `numeric_finite` |
| `length-mismatch/` | 表格行数与元数据不符 | `row_count` |
| `timestamp-jump/` | 时间戳跳了一段 | `timestamp_interval` |
| `video-length/` | 视频帧数与行数不符 | `video_frame_count` |
| `frozen-joint/` | 整条任务关节状态死锁静止 | `signal_non_static` |
| `joint-step-spike/` | 单帧状态瞬态毛刺跳变 | `signal_step_spike` |
