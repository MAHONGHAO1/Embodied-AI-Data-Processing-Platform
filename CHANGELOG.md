# 变更记录

## v2.6.2（2026-12-16）· 50Hz 双臂运动加权相位滞后检测与批次相对超额延迟对齐

- **50Hz 高频双臂遥操控制滞后召回率校准（`physics_qc.py`）**：
  - 针对 50Hz 双臂交接任务（如 14-DoF ALOHA）中单臂等待关节编码器量化噪声稀释全关节平均速度互相关、以及平行夹爪接触刚体抓握柔顺滞后偏移峰值的问题：在 `>=40 Hz` 采样率下引入零相移三抽头二项预滤波 `[1, 2, 1] / 4`（抑制 62.5% 白噪声方差且零群延迟畸变），自动剔除平行夹爪通道干扰，并按各运动关节 `P95 - P5` 有效行程（`2.5 × P75` 封顶防跨量纲劫持）加权互相关；
  - 3D 双臂 ALOHA 混合故障集 5 帧控制滞后召回率由 **`4/8 (50.0%)` 提升至 `8/8 (100.0%)`**，同时在 40 条纯净 ALOHA 轨迹及全部 8 套开源真机审核数据集上保持 **`0` 新增误报**，合成基准测试全规则维持 `100.0%` F1。
- **批次相对超额延迟补偿（`custom_rules.py` / `mutations.py`）**：
  - `calibrate_cohort_servo_lag` 计算同批次固有 PD 伺服前馈基线（如 MuJoCo ALOHA `2` 帧 / Feetech SO-101 `3` 帧）时自动剔除死锁静止与硬错误坏片分母干扰；
  - 对检出重度滞后的离群异常轨迹，按**超额滞后量 `excess_shift = ep_lag - cohort_servo_lag`** 对齐（完整保留机型固有 PD 位置伺服前馈相位），且在混有真实滞后故障的批次中 `adopt_lag_alignments` 仅移位异常离群轨迹，不误剥离正常轨迹的伺服提前量（全批次均匀固有延迟场景继续保留一键全量对齐）。
- **下游实证（3D 双臂 ALOHA，官方 `ACTPolicy` A100 `bf16` 3 种子 × 20k 步）**：`@20k` 全转移成功率达到 **`46.7% ± 11.5%`**，相比直接全删（`32.7%`）显著提升 **`+14.0 pp`（95% CI `6.0–22.0`，`p = 0.0010`）**，相比原始脏数据（`31.3%`）显著提升 **`+15.3 pp`（`p = 0.0016`）**，同时动作抖动压至 `30.93 rad/s²`（贴近纯净上限 `29.37`）。

## v2.6.1（2026-12-16）· 多流时间同步审计、手眼标定只读解析、Three.js 3D 相机视锥体与导出透传

- **与上游 `RoboCollect Station v0.4.1` 标定/同步副文件零侵入无缝贯通（默认只读，绝不改动源数据与既有 23 项规则得分）**：
  - 自动解析源数据集中的 `meta/calibration.json`（相机内参 $K$、畸变系数、Eye-to-Hand $T_{\text{base\_cam}}$ 与 Eye-in-Hand $T_{\text{ee\_cam}}$）与 `meta/sync_audit.jsonl`（每条轨迹的多流软对齐时间偏差 `max_skew_ms`、`degraded_frames` / `stale_frames`）；无副文件的数据集安全降级零开销；
  - **Three.js WebGL2 3D 空间轨迹新增标定相机视锥体**：在 `SpatialTrajectory3D` 视口中自动叠加渲染真实相机视锥体线框（天蓝 `eye_to_hand` / 琥珀 `eye_in_hand`），支持一键显隐切换并展示当前剧集标定来源与同步偏差摘要条；
  - **全格式导出完整透传**：导出 LeRobot v3.0（逻辑硬链 / 物理转码 / 变换重采样）与 LeRobot v2.1 时自动透传 `meta/calibration.json`，并按保留/重编号后的剧集映射同步重排 `meta/sync_audit.jsonl`（保留 `source_episode_index` 溯源）；
  - **官方 MCP 同步透出**：`run_quality_check` 与 `spatial_and_catalog(action="trajectory3d")` 同步返回 `calibration_sync`、`camera_frustums` 与 `episode_sync_audit`。

## v2.6.0（2026-12-16）· 统一旗舰暗黑工作站 UI、可拖拽三栏 Pro 工作台与 Three.js WebGL2 3D 空间轨迹

- **全栈设计体系升级（对齐 Rerun.io `re_ui` + Foxglove Studio + Linear）**：
  - 全站切换至默认 Obsidian 暗黑工作站色板（`#0b0d10` 画布、`#111419` 面板、1px 细线边框与 `#38bdf8` 电光青强调色，一键仍可切回浅色主题），与上游采集端 `RoboCollect Station v0.4.0` 共享同一套视觉语法；
  - 保留 4 步向导（导入对齐 → 体检洗片 → 标注切段 → 终检导出）作为新手默认首屏入口，并修复 Tailwind v4 类控暗黑模式在状态标签与健康矩阵上的对比度细节。
- **Pro 专业工作台可拖拽三栏停靠（`react-resizable-panels`）与 Three.js WebGL2 交互式 3D 轨迹**：
  - 专业模式升级为可自由拖动宽度的三栏停靠工作台（左轨迹列表 / 中多摄视频与 uPlot 波形 / 右检查器）；
  - 原 2D Canvas 伪 3D 轨迹全面升级为真正的 **Three.js WebGL2 交互式 3D 空间轨迹**（支持 OrbitControls 拖拽旋转/滚轮缩放、感知色带渐变、实时联动视频播放头与落地投影线、以及**可点击高亮的绯红异常球体**一键跳转到突变帧），并在检查器中默认展开；
  - 新增跨平台 CI 路径与固定单摄样本修复（修复非 Windows 上 `W:\` 映射盘路径校验与 `fetch-sample` 单摄清单校验）。

## v2.5.0（2026-12-15）· 官方 MCP Server（`robodata[mcp]` / `robodata mcp`）

- **新增官方 MCP Server 可选扩展（`pip install "robodata-workbench[mcp]"` / `[all]`，核心 CLI 保持零侵入）**：
  - 基于官方 Python `mcp` SDK（`FastMCP`）通过 `stdio` 暴露 **12 个领域聚合强类型工具**与 **2 个内置工作流 Prompt**，支持 Claude Desktop、Cursor、Antigravity 等任意 MCP 客户端直接调用；
  - **深度全覆盖 Studio 引擎能力（混合会话模型）**：支持 `open_or_list_sessions` 持 `session_id` 连续迭代修片/导出，也支持直接传 `data_root` 一步直查；覆盖 `doctor`、6 格式自动探测（`detect_and_inspect_dataset`）、23+1 质检与第 4 层数据集毒性洞察（`run_quality_check`）、单集诊断与密集视觉扫描（`diagnose_episode`）、无损配方编辑与批处理（`edit_recipe`）、声明式自定义厂规管理（`manage_custom_rules`）、VLM 语义巡检/自动分段/语义检索及无 Key 离线降级（`vlm_assistant`）、3D 轨迹提取与资产库扫描打标（`spatial_and_catalog`）、多格式变换导出（`export_dataset`）、安全多集合并（`merge_datasets`）以及运行历史/GC/批量队列管理（`manage_runs_and_batch`）；
  - **协议级与参数级双保险**：所有只读/破坏性工具声明标准 MCP `ToolAnnotations`（`readOnlyHint` / `destructiveHint`）；涉及磁盘写出的操作（`export`、`merge`、`gc_apply`、`batch_start`）强制校验 `confirm=true`，源数据保持 100% 只读零拷贝。

## v2.4.5（2026-12-15）· 自适应零奈奎斯特几何平滑、平滑后残余复核与云端消融验证

- **纯 NumPy 自适应零奈奎斯特平滑升级（`signal_remedies.py`）**：
  - 针对 `v2.4.4` 云端双赛道（ALOHA + PushT）实测暴露的默认 `Savitzky-Golay (window=5, polyorder=2)` 对逐帧反相 `(-1)^t` 奈奎斯特抖动保留 `37.1%` 残余通带（`H(π) = -13/35`）的问题，新增纯 NumPy 零相移**二项式低通核**（`method="binomial"`，`w=5/7/9` 均满足严格奈奎斯特零点 `H(π) == 0.0`、零负旁瓣、保持四元数单位模长 / 欧拉角展开 / 二值夹爪逐字节不变）；
  - 新增 `select_adaptive_smooth_config`：先用 `SG(w=5, p=2)` 保留正常人类操作尖峰，随后立刻重算 `_detect_action_jerk`，仅在残余抖动仍超标时自动升级至 `binomial(w=5 → w=7)`；100% 向后兼容旧版 `recipe.json`（省略 `method`/`resolved` 时沿用历史行为）。
- **平滑后残余抖动诚实复核（`metrics.py` / `mutations.py` / `spike_repair.py` / 前端同步）**：
  - Stage-1 仅对命中 `high_action_jerk` 的轨迹预计算 `recommended_smooth_config`（健康轨迹 0 ms 额外开销），批处理 `smooth_high_jerk` 与前端单条平滑开关自动采纳；
  - 若平滑后残余抖动仍未达标则显式标记 `resolved=False`，`effective_episode_score_and_grade` 与前端四维看板不再虚假退还 `jerk_pen` 或消除警告。
- **云端同硬件单变量对照实测（L4 PushT & A100 ALOHA，3 种子 `42/102/202`）**：
  - **2D PushT（`DiffusionPolicy`, L4 `bf16`）**：Parquet 残余抖动告警清零（`0/159`），`@20k` 较 `v2.4.4` **IoU 显著提升 `+4.88 pp`（`71.5% → 76.4%`, `p=0.0251`）**、`≥80%` 升至 `64.7%`（超越旧 17 规则）、**`≥95%` 达 `48.7%` 精确追平 Clean 上限**，且动作抖动从 `1,045.5` 暴降 **`-47.8%` 至 `546.1`（全场最稳，优于 Clean `590.6`）**；
  - **3D ALOHA（`ACTPolicy`, A100 `bf16`）**：Parquet 最差残余加速度暴降 **57 倍（`0.185 → 0.00324`，`0/40` 告警）**，下游 600 次全节点均值与 `v2.4.4` 统计打平（`40.8% vs 40.0%`，证明 `ACTPolicy` 100 步动作块对高频手抖钝感，剩余差距由 4/8 未对齐控制滞后主导）。

## v2.4.4（2026-12-14）· NAS 与非本地挂载全面兼容、异步打开/导出根治 `Failed to fetch`、导出取消与目录浏览加速

- **NAS 映射盘、挂载点与本机局域网 UNC 全面兼容**：
  - 修复 Windows 上 `Path.resolve()` 将已映射网络盘（如 `W:\`）还原为 `\\server\share` 后被全仓路径守卫误杀的问题：保留映射盘符不强制改写，并在目录浏览器快捷盘符中通过 Win32 内核位图直接展示 `W:\ (网络盘)`（零阻塞探测，断线离线盘不卡死）；
  - 本机回环模式下放行合法局域网 SMB 共享路径（`\\nas\share`），继续严格拦截 Windows 设备路径（`\\?\` / `\\.\`）、畸形混斜杠路径及远程 `--host 0.0.0.0` 模式下的所有 UNC 访问；
  - 递归数据集发现（`fs_discover.py`）与资产库扫描（`asset_catalog.py`）改为跟随目录软链接与挂载点并内置防循环保护，彻底解决挂载卷内数据集扫不到的问题。
- **异步打开与异步导出（含「取消导出」按钮）彻底消除长任务 `Failed to fetch`**：
  - 新增 `robodata/studio/async_jobs.py`，为 `POST /api/studio/open`、`POST /api/studio/sessions/{id}/export` 与 `/export-advanced` 提供异步后台作业模式（同时 100% 兼容原有同步接口契约），彻底消灭 NAS 逐帧 HDF5 建索引或长达数十分钟编码时单条 HTTP 长连接超时导致的 `Failed to fetch`；
  - 新增 `POST /api/studio/sessions/{id}/export-cancel` 与前后端协同取消能力，并在导出页检测到 NAS 逐帧小文件时给出温和耗时提示（不擅自拷贝几十 GB 到本机临时盘）。
- **目录浏览加速、进度轮询降频与代码卫生清理**：
  - `/api/studio/fs/browse` 的目录徽章嗅探增加 30 秒 TTL 缓存，并在网络盘下跳过二级子目录深度嗅探，显著降低浏览延迟；
  - 前端 `open-progress` / `export-progress` 由 300–400 ms 固定轮询升级为 `500 ms → 1500 ms` 退避轮询（切后台自动降至 `3000 ms`）；
  - 补齐 `useDesktopLifecycle` 关窗定时器的卸载清理，并同步更新 `action.yml` 的双语及 6 格式说明。

## v2.4.3（2026-12-13）· 全栈桌面交互可靠性加固与 15 类边界逻辑彻底清零

- **Windows 11 资源管理器弹窗修复与跨系统桌面交互加固**：
  - 修复 `RoboData 工作台.lnk` 遗留 `WindowStyle=7` 导致 `os.startfile` 在 Windows 11 多标签资源管理器下静默创建不可见隐藏窗口的问题；改为强制 `SW_SHOWNORMAL=1` 拉起并自动置顶（自动复用已打开同目录窗口、正确转义含逗号路径、兼容单文件父目录与中文系统目录），同时脱敏所有子进程环境变量；
  - 桌面快捷方式生成器内置自动生成蓝紫闪电 `.ico` 图标、无黑框静默调用 PowerShell（超时放宽至 `15s`）并自动读取当前实际运行端口；带路径或拖拽文件夹启动 `--app` 现也复用本机已运行的单实例服务；
  - 修复 `cancel_active_studio_work()` 锁名拼写错误导致千条大集分片多进程池未随退出释放的漏洞，并同步取消运行中的批量队列任务；修复本机 IPv6 回环（`--host ::1`）被主机头/跨域白名单误拦的问题。
- **全工作台防误触、统一按钮反馈与业务状态逻辑清零**：
  - **退出与高危操作防误触**：顶栏「退出软件 / Quit」新增中英双语二次确认弹窗与后台 `409 Conflict` 活动任务拦截（支持确认后强制退出）；无法撤销的「一键还原全部」新增行内二次确认；导出与多批次合并进行中锁定弹窗关闭与步骤切换并校验会话防串台；
  - **全出口统一反馈与零静默失败**：专业模式导出弹窗补齐实时进度条、「打开文件夹」与「复制路径」；多批次合并完成卡片补齐「打开文件夹」与「复制路径」；所有复制按钮失败时弹出明确提示，下载体检报告/配方/模板延迟 1.5s 回收 Blob 链接并弹出下载提示；打开数据集失败一律弹全局提示条；
  - **状态卡死与目录/批量队列逻辑修复**：拆分 `VlmAssistantModal` 复核与切段独立序号彻底消除并发转圈卡死，修复「配置 VLM」跳错设置页；目录浏览器跳过损坏软链接并用 Win32 纯内存位图查询盘符避免离线共享盘卡死 15 秒；后台会话淘汰改为 LRU 且绝不淘汰正在导出的数据；清空缓存自动跳过使用中的目录；批量队列隔离外部侧车进度、保留中文目录名、取消排队秒变已取消；导出报告按实际导出帧数重算精简比例，自动目录名改用本机当地时间。

## v2.4.2（2026-12-13）· 无黑框独立桌面软件窗口模式、重复双击单实例复用与关窗自动干净停机

- **无黑框独立软件窗口启动（`robodata open --app` & `desktop_window.py`）**：
  - **0 MB 体积膨胀的原生级桌面窗口**：桌面快捷图标与已装好环境的一键启动器（Windows `.lnk` / `.bat`、macOS `.command`、Linux `.desktop`）默认以无后台黑框方式（Windows `pythonw.exe` / 跨平台后台脱离会话）启动本地服务，并自动调用本机已安装的 Edge / Chrome / Chromium 以 `--app` 无地址栏独立应用窗口打开工作台；若用户电脑仅安装 Safari 或 Firefox，自动无缝回退至系统默认浏览器打开；
  - **重复双击防多开复用与首次安装友好提示**：启动前先探测本机目标端口（及 `desktop_instance.json` 记录端口）的 `/api/studio/health` 服务指纹，若已在运行则直接弹出窗口连接现有实例并在 1 秒内退出启动器，绝不重复起后台进程；首次安装或传 `--upgrade` 时保留可见安装进度，无黑框后台异常退出时自动记录 `desktop_launch_error.log` 并弹出原生系统错误提示框；
  - **终端工程师零打扰**：命令行直接执行 `robodata open` 100% 保持原有终端日志输出与普通浏览器打开习惯，按需添加 `--app` 即可切换独立桌面窗口体验。
- **15 秒空闲自动干净退出（防刷新误杀 + 导出任务保护）与顶栏双语「退出软件 / Quit」**：
  - 独立桌面窗口模式下，前端每 5 秒发送轻量心跳并在 `pagehide` 发送离线信标；连续 15 秒无任何活动窗口（按 `F5` 刷新毫秒级重连绝不误杀）且无正在运行的导出、多目录合并或批处理任务时，后台服务自动干净退出、释放全部内存与端口；
  - 简明模式与专业模式顶栏在桌面窗口模式下新增中英双语 **「退出软件 / Quit」** 按钮（配套本机回环与跨站来源 CSRF 安全校验），点击即可一键停机并展示零后台残留确认页。

## v2.4.1（2026-12-13）· 五千条多摄大集 2 秒极速秒开、前端测试拆分与 70% 覆盖率门禁、九大公开集报告刷新与官方商店上架

- **五千条多机位大数据集全栈提速 25.8 倍与零卡顿虚拟化（`scripts/bench_5000ep_scale.py`）**：
  - **Stage-1 秒开从 `50.3s` 压至 `1.94s`（热启）/ `2.54s`（冷启）**：新增零重依赖子进程分片解析器 `shard_worker.py`（结合 PEP 562 懒加载、列投影读取、路径解析缓存与有界并发视频头探测），子进程仅回传轻量质检摘要、父进程并行重叠构建 `22.9 MB` 零拷贝 `float32` 内存视图，彻底消除跨进程大数组拷贝与 5,000 次磁盘配置文件重复读取；
  - **四维全局洞察与动作冲突内存尖峰消除（提速 `7.8×`）**：向量化 `channel_semantics`、`physics_qc`（矩阵累计和 15 档滞后互相关与频带缓存）、`outcome_triage`（BLAS 终点距离矩阵）与 `insights` 去重聚类，并将 `dataset_toxicity.py` 跨轨迹动作冲突检测从 `44.8 GB` 三维张量改为稀疏二维候选对校验（峰值内存降至 `< 12 MB`，5,000 条全集洞察耗时 `2.00 s`）；
  - **Stage-2 自适应批量推送与前端虚拟化渲染**：后台视频深检按数据集规模自适应合并 SSE `episode_update` 广播（5,000 条全程仅推送 `40` 次批量帧，杜绝五千次状态风暴）；前端总览健康矩阵接入 `@tanstack/react-virtual` 行虚拟化（挂载节点恒定 `<= 168` 个），并在列表栏、抽查页与标注页实现 $O(N)$ 单遍预计算排序与大集快速跳选（`AnnotateEpisodePicker.tsx`）。
- **前端测试全量拆分 `< 600` 行与云端 `>= 70%` 覆盖率硬门禁**：
  - 将原 1,399 行单体前端测试拆分为 9 个职责清晰的模块化测试文件（60 项单元与集成测试全部通过），并在 `test_architecture_guards.py` 中移除测试文件行数豁免，实现全仓 Python 与前端源码及测试文件 `< 600` 行零死角守护；
  - 接入 `@vitest/coverage-v8` 并在 `vite.config.ts` 与 `.github/workflows/tests.yml` 中启用 `src/studio/**/*.{ts,tsx}` 语句与行覆盖率 `>= 70%` 强制门禁。
- **九大公开数据集 23 项规则重审、压测档案同步与 GitHub Marketplace 官方上架**：
  - 使用 `2.4.1` 23+1 规则引擎重新运行 9 个固定版本 HuggingFace 公开 LeRobot 数据集审计（刷新 `docs/PUBLIC_STUDIO_AUDIT.md`），补充五千条规模压测报告（`docs/QC_BENCHMARK.md`）与 `v2.4.1` 推广文案（`docs/LAUNCH_KIT.md`），优化双语 `action.yml` 描述并将 `RoboData quality gate` 正式发布至 GitHub Marketplace。

## v2.4.0（2026-12-13）· 全栈历史欠债彻底清零：升级不丢进度、全格式命令行统一、导出与洞察物理对齐、全双语体验与跨端容器加固

- **保护用户进度与多格式导出物理一致性**：
  - **版本升级绝不误删本地进度**：`ensure_clean_runtime_caches()` 从清理名单中移除 `studio_recipes` 与 `studio_mappings`，升级版本后所有本地筛选进度与字段映射记录完整保留；
  - **多格式导出四元数 SLERP 与欧拉角最短弧修复**：向多格式导出与坐标系变换链路完整透传 `feature_names`，确保导出为 LeRobot v2.1 / ALOHA HDF5 / Parquet 时严格执行四元数球面插值与欧拉角解卷绕；Windows 下导出视频流初始化异常时自动释放全部已打开句柄，杜绝文件锁残留；
  - **四维洞察与成败初筛实时同步全部修复**：`insights.py` 与 `outcome_triage.py` 完整纳入滞后对齐（`lag_shifts`）与几何平滑（`smooth_configs`），并在 Stage-2 后台扫描及 2 fps 深度视觉精扫完成后即时刷新缓存与会话快照；多 Topic ROS 2 `.mcap` 的保存映射（`state_keys`/`action_keys`）重开直通免重复弹窗；嵌套子目录 ROS 1 `.bag` 自动发现并做同名相机话题防撞名保护。
- **命令行 `robodata check` / `inspect` / `adapters` 与网页工作台全格式合一**：
  - `robodata check --data-root` 现原生支持 **全部 6 种格式**（通用 LeRobot v2.0 / v2.1 / v3.0、HDF5、逐帧 HDF5、ROS 2 `.mcap`、ROS 1 `.bag`、RLDS TFRecord）同进程极速体检，并附带 `studio_summary` 23+1 规则评分摘要，同时 100% 保持既有 CI 契约、JUnit/SARIF 与退出码（`0/1/2/3/4`）；
  - `robodata adapters list|detect|inspect` 接入 Studio 全格式探测器（对任意本地 6 格式数据集均精准识别并返回退出码 `0`）；Studio 导出目录随附的 `QUALITY_REPORT.json` 补齐 `contract_digest` 哈希摘要字段，与 `verify_contract()` 完全互通。
- **前端高自由度交互、全链路英文双语与跨平台双击启动器加固**：
  - **高自由度机械臂波形分组切换**：超过 6 通道（如双臂 14-DoF ALOHA / 灵巧手）新增通道分组切换条（`1–6` / `7–12` / `13+`），彻底告别后半段关节无法查看波形的盲区；
  - **高频并发防回跳与键盘安全**：筛选更新引入单调请求序号与精确撤销栈，SSE 轮询回退保留本地最新进度；全局单键快捷键自动避开按钮、复选框与下拉菜单焦点，子任务切段与标注支持 `Escape` 一键取消；英文模式下所有规则诊断、问题提示与提示语实现完整双语展示，默认浅色主题首帧零闪屏，并允许内网工作站配置局域网 HTTP 视觉模型服务（Ollama / vLLM）；
  - **Windows / macOS 双击启动器防自毁与国内镜像兜底**：修复桌面快捷方式在运行中改写自身批处理文件的致命隐患（改为指向工作目录内部启动桩，桌面仅保留单一干净图标，原生兼容 Windows OneDrive 桌面与 Linux XDG 桌面），新增 `setlocal` 防 `(x86)` 路径括号崩溃、国内清华源自动回退与 `--upgrade` 一键升级。
- **容器镜像、4 份云端实验手册、全套文档与互动官网一致性闭环**：
  - 修复 `Dockerfile` 多阶段构建（补齐 `README.md`、`ffmpeg`、站点包内置前端与容器目录浏览权限）、修复 `acceptance.yml` 验收参数并将全包覆盖率门禁提升至 `--cov=robodata --cov-fail-under=80`；
  - 修复 `colab_04` 在 Python 3.13 环境下的独立 `Python 3.12` 训练环境引导与多随机种子参数解析；清退全仓 10 个零引用历史草稿/旧脚本与官网 11 个无引用历史旧图（再瘦身逾 7.5 MB），并由 `test_version_consistency.py` 自动锁死中英文 `README`、`RULES.md` 与文档脚本引用。

## v2.3.2（2026-12-12）· 全库零豁免代码质量收敛、历史边角料大扫除与自动化流水线防挤爆治理

- **全代码库抹平「新老双标」，取消全部复杂度白名单**：
  - 将早期核心模块 `robodata/quality.py`（原 666 行）与超长高分支函数（`robodata/cli.py:main`、`robodata/dataset.py:load_metadata`、`robodata/errors.py:explain_error`、`scripts/bench_v220_qc_accuracy.py` 及 `tools/conversion/*.py`）拆分为职责单一的子模块（`quality_checks.py`、`quality_video_checks.py`、`cli_handlers.py`），保持对外 CLI 命令、参数、退出码与导入路径 100% 原样兼容；
  - 删除 `pyproject.toml` 中除 `tests/**` 外的所有 `C901` 复杂度豁免项；将 `< 600` 行源码红线守护扩大至整个 `robodata/**/*.py` 与 `frontend/src/**/*.{ts,tsx,css}`，并将 Vulture 死代码门禁扩大至 `robodata`、`scripts` 与 `tools/conversion` 全范围（同步清除 `conversion.py` 与 `runtime.py` 中 2 处历史死参数）。
- **仓库历史僵尸资产与冗余配置大扫除（瘦身逾 13 MB）**：
  - 核验公开站点零引用后，清退 `docs/assets/` 下 41 个早期无引用截图/动图及时间轴清单、根目录遗留草稿 `spec.md`、`examples/v04-evidence/`、`scripts/windows/*` 旧启动脚本与 `scripts/upgrade.*`，并移除 `.gitattributes` 中旧 `app.py` 残留规则。
- **自动化流水线防挤爆治理与版本号单一事实源收口**：
  - 精简 `.github/workflows/` 为 4 条有效流水线（移除与主流水线完全重复的 `linux-smoke.yml` 及引用已删除脚本的 `aloha-integration.yml`），新增同分支/PR 并发自动取消旧排队规则并避免打 `v*` 发版标签时重复跑测试；
  - 收紧 `.github/dependabot.yml`（切换为原生 `uv` 生态同步锁文件、按周合并提单并限制并发打开上限），保护 `tools/conversion` 冻结转换环境与 `Python 3.10 + numpy 1.26` 最低兼容底线；消除 `robodata/web.py` 硬编码版本号字符串并由一致性测试锁死版本链与 `[all] == [web] + [formats]`。

## v2.3.1（2026-12-11）· 红队代码质量审查加固、前后端算分单一事实源与 `<600` 行架构死门禁

- **前后端模块瘦身与 `<600` 行自动化架构门禁（`test_architecture_guards.py`）**：
  - 将前端 4 个超 600 行模块拆分为职责单一的子模块（`types_advanced.ts`、`qualityRules.ts`、`qualityBoard.ts`、`useRecipeHandoff.ts`），消除 `curation.py` 与 `recipe_handoff.py` 的重复配方解析逻辑以及 `App.tsx` 的重复通知栏挂载；
  - `test_architecture_guards.py` 新增前端全量 `.ts/.tsx` 生产代码 `< 600` 行强门禁，与后端 Studio Python 模块 `< 600` 行、Ruff `C901 <= 20`、Vulture、TSC、Knip 形成双向防膨胀闭环。
- **核心状态一致性与并发边界修复**：
  - **统一三处修复后算分公式**：以 `effective_episode_score_and_grade` 与 `getEffectiveEpisodeStatus` 为前后端唯一算分口径，完整对齐子任务切段/裁剪比例恢复、控制滞后对齐恢复与几何平滑恢复分值；
  - **并发扫描与部分预览保护**：在 Stage-2 视频深检进行中修改自定义规矩时改发 `sync` 事件（不提前切断 SSE 流）；使用 `max_episodes` 部分预览带 `.robodata_recipe.json` 的大数据集时保留未加载区间的进度不截断；本地执行「一键还原」后重开不再被旧外部进度静默覆盖；
  - **自定义规矩与跨系统启动器加固**：修复「必含摄像头」输入框逗号输入与畸形 JSON 导入防崩校验；通道名优先精确匹配并定位真实越界帧号；`.gitattributes` 与构建流水线强制锁定 Windows `.bat` 为 `CRLF`、macOS `.command` 为 `LF +x`，桌面快捷方式生成改为环境变量传参彻底杜绝特殊引号路径注入。

## v2.3.0（2026-12-11）· 免敲命令双击启动、团队进度无损接力、零代码自定义厂规与机型固有微延迟智能校准

- **智能区分“机型固有轻微延迟”与“真控制故障”（`custom_rules.py` + `StepInspectOverview.tsx`）**：
  - 当整批数据 `≥60%` 轨迹稳定存在一致的 `2~4` 帧（约 `0.1 秒`）从臂舵机跟随微延迟（如真机 SO-101）时，自动识别为**硬件正常体质**（蓝色温和提示，**不亮黄牌、不扣健康分**，同时保留可选「一键对齐延迟」按钮）；内置演示集首屏均分从 `67.6` 回归真实的 `89+`，一键修飞点+剪发呆即可达 `100` 分全绿；
  - 当单条延迟 `≥6` 帧，或整批正常（`0~1` 帧）唯独个别轨迹突然掉链子时，`100%` 照常亮黄牌扣分，绝不漏检真故障；
  - 同步升级 `dataset_toxicity.py` 多模态动作冲突检测（`action_conflicts`）：采用多步真实位移向量与视觉阶段门控，彻底消除双臂/单臂归零起始位与重力静差悬停引发的假冲突误报。
- **团队接力「保存 / 载入进度」与防覆盖保护（`recipe_handoff.py` + `RecipeHandoffPopover.tsx`）**：
  - **死守原目录 100% 默认只读底线**：平时打开和筛选任何数据，原文件夹内绝不自动写入任何文件；
  - 顶栏新增 **「保存/接力进度」** 按钮：支持 ① 一键下载几 KB 的 `.json` 进度小文件微信发同事、② 一键导入同事进度文件（支持 `Ctrl+Z` 随时撤销）、③ 主动点击「存一份跟数据文件夹放一起」（生成 `.robodata_recipe.json`，遇只读共享盘自动无缝转为浏览器下载）；
  - 拔移动硬盘换电脑打开时：若对方电脑未标过则自动还原全部进度；若本机已有不同标记，顶部弹出**二选一防覆盖提示条**（「用硬盘里同事的进度」或「保留我本机的进度」），绝不悄悄顶掉心血。
- **零代码网页填表“自定义检查规矩”（`SettingsCustomRulesTab.tsx` + 纯 JSON 防中毒架构）**：
  - 在「全局设置 → 自定义规矩」中无需写一行代码，直接填数字配置 **单条最短/最长秒数、最少/最多帧数、必含摄像头名单、指定关节/通道数值上下限**，保存后对当前打开数据集即时重算打分；
  - 支持导出/导入纯配置 `.json` 小文件统一全组验收标准（`100%` 不执行外部 `.py` 脚本，彻底杜绝木马风险），并在顶栏提供醒目「已启用 N 条自定义规矩 · 点此关闭」胶囊防止换机型忘关。
- **免敲命令双击启动脚本与一键生成桌面快捷图标（`launchers/` + `desktop_launcher.py`）**：
  - 新增开箱双击即用的 Windows `launchers/启动RoboData工作台.bat` 与 macOS `launchers/Start-RoboData.command`（轻量几 KB，首次联网自动配好独立环境，之后断网也可双击使用，不触发无签名 `.exe` 杀毒红框拦截）；
  - 新增命令行 `robodata desktop-shortcut` 与网页设置中心「在电脑桌面生成启动图标」按钮。

## v2.2.0（2026-12-11）· 具身智能专业质检与数据提纯内核升级（23 项规则 + 物理/视觉/毒性四维健康引擎）

- **单条物理与控制深度体检（`physics_qc.py` + `robot_profiles.py`）**：
  - **State–Action 控制滞后（`state_action_lag`）与跟踪失步（`action_tracking_stall`）**：自动区分绝对位置空间与 Delta/速度动作空间，基于速度互相关与残差下降比精准抓出 `≥3` 帧控制延迟（零误报容忍正常 `0–1` 帧伺服滞后与 Delta 空间），同时定位发指令但机械臂持续卡停区间；
  - **关节限位饱和与超速包络（`joint_limit_saturation`）**：默认零配置通过“边界削波贴平 + 指令显著外推”自动检测限位顶死，并支持在设置中心可选 `auto / so101 / aloha_vx300s / piper / franka_panda` 或自定义本地 `.json` 物理机型配置；
  - **时长无关平滑度指标（SPARC & LDJ）**：纯 `np.fft.rfft` 实现 Balasubramanian 频谱弧长（SPARC）与对数无量纲加加速度（LDJ），彻底规避“轨迹越长平滑度分越低”的长度混淆偏差。
- **视觉可用性体检与按需 2 fps 深度视觉精扫（`visual_qc.py` + `router_qc.py`）**：
  - Stage-2 默认抽帧升级至 `12` 帧 `320×180` 灰度（纯 NumPy 零 OpenCV 依赖），在现有黑屏/冻帧基础上新增 **运动模糊/失焦（`visual_blur`）**、**严重过曝/欠曝（`visual_exposure`）** 与 **镜头遮挡/光照骤变（`visual_occlusion_or_flash`）**；
  - 新增 `POST /api/studio/sessions/{id}/episodes/{ep}/deep-visual-scan` 与前端「深度视觉精扫 (2 fps)」按钮，按需顺序解码抓瞬间手挡镜头或闪爆。
- **数据集级训练毒性诊断与多样性治理（`dataset_toxicity.py` + `insights.py`）**：
  - **状态–动作多模态冲突体检（`action_conflicts`）**：在同一任务、相近任务阶段与物理状态下定位动作方向显著相反的跨轨迹冲突对，防止 BC/ACT 取平均撞墙；
  - **8×8 工作空间 2D 覆盖热力图（`workspace_coverage`）**：支持命名末端 XY 或 SVD-PCA 自动投影，输出覆盖率、空间香农熵与前 2 热点集中度预警；
  - **多样性引导去重（`diversity_selection`）**：在重复轨迹簇内优先保留高分代表样本。
- **物理可逆一键修复闭环（`signal_remedies.py` + Recipe v3 + 导出一致）**：
  - Recipe 升级至 `schema_version: 3`（无缝兼容 v2），新增 `lag_shifts`（动作滞后一键时间对齐）与 `smooth_configs`（纯 NumPy 几何保真 Savitzky-Golay 平滑：自动跳过二值夹爪、欧拉角解卷绕、四元数单位归一化）；
  - 统一接入预览曲线、`repair_overlay` 前后叠图与全部导出器，并**在 LeRobot 导出时保留视频零拷贝硬链接通道**。
- **四维具身健康看板、交付报告与定量基准**：
  - 首屏 `StepInspectScoreCard` 与 HTML/MD/JSON 验收报告升级为 **四维具身健康评分（格式时序 / 物理控制 / 视觉可用性 / 多样性与一致性）**；
  - 新增可复现基准脚本 `scripts/bench_v220_qc_accuracy.py` 与报告 `docs/QC_BENCHMARK.md`：6 类可控注入故障全部达成 **100.0% Precision / 100.0% Recall / 100.0% F1（0 误报）**，并在 8 套真实机器人数据上完成低误报审计；同步全面焕新中英文 `README`、`docs/RULES.md` 与 `docs/LAUNCH_KIT.md`。

## v2.1.4（2026-12-11）· 统一总目录递归扫描、极简批量筛选多选器与合并精准防呆报错

- **毫秒级总目录递归发现（`fs_discover.py` + `GET /api/studio/fs/discover`）**：
  - 专为 OSS/云盘嵌套下载目录设计，支持 4 层深度递归扫描（自动跳过 `.git`、`data`、`videos`、`meta` 等内部目录），纯元信息扫描（不读 Parquet、不解视频），一次性自动归组识别 **LeRobot v2/v3、嵌套 ROS 2 MCAP、逐帧/单文件 HDF5、ROS 1 `.bag` 与 RLDS TFRecord** 全部 5 种格式。
- **统一「扫描全部子集 + 极简筛选多选」接入全部 3 个入口（`DatasetDiscoverView.tsx` + `DirectoryBrowserModal.tsx`）**：
  - 提供关键词搜索 + 格式胶囊过滤（`全部 / LeRobot / MCAP / HDF5 / ROS1 / RLDS`）+ 全选/清空勾选；
  - 全面打通 **首页导入（`StepImportPage` 新增「扫描总目录」直达按钮）**、**多批次合并（`MergeModal` 新增「扫描总目录批量添加」，自动预选 LeRobot 并灰显不可直接合并的异构格式提示去批处理转换）**与 **批处理队列（`BatchPipelineModal` 支持全格式一次多选入队）**。
- **合并预检精准防呆报错（`merge_probe.py`）**：
  - 彻底取代原先笼统的“所需文件不存在”，逐行精确指出具体 `源 #i (<目录名>)` 是非 LeRobot 格式（提示去批处理转换）还是包含多个子集的父目录（提示点「扫描总目录批量添加」一键勾选）。

## v2.1.3（2026-12-11）· 双臂多 Topic 嵌套 MCAP 对齐、修复前后波形叠图、CI `numpy 1.26` 矩阵与实操演示

- **真机双臂多 Topic 原生 `.mcap` 全链路打通（`mcap_mapping.py` + `mcap_loader.py` + `MappingModal.tsx`）**：
  - **支持嵌套 `ros2 bag record` 目录**：`detect_local_format` 与 `discover_mcap_files` 自动向下扫描单层轨迹子目录，直接打开整批父目录即可识别全部 `.mcap`；
  - **多 Topic 横向拼接与双臂自动预设**：新增 `state_keys` / `action_keys` 列表契约（100% 向后兼容单 Topic）与 `dual_arm_mcap` 自动识别，支持 AZ1 / Galaxea HDAS 等将左右臂与夹爪拆分在 4~8 个 Topic 中的真机遥操包，并自动生成带 `gripper_*` 前缀的语义通道名；
  - **高频关节 → 相机基准时钟对齐（`clock_mode`）**：当关节反馈频率（如 200 Hz）高于主相机频率（如 15 Hz）2 倍以上时，默认按主相机时间戳对齐（告别同一帧图片重复 13 倍与 FPS 虚高），映射弹窗支持一键切换相机/状态时钟。
- **前端毛刺修复前/后波形叠图对比（`session.py` + `TimelinePlot.tsx`）**：
  - 后端 `episode_detail` 新增轻量稀疏 `repair_overlay`，仅返回修复前后发生变化的离群点；
  - 前端时间轴新增「修复对比」开关，在 uPlot 曲线上同屏叠加**修复前原毛刺虚线（橙红）**与**修复后落点圆点（翠绿）**。
- **CI 最低依赖矩阵与测试质量加固**：
  - `.github/workflows/tests.yml` 新增 `legacy-compat-matrix`（`Python 3.10 + numpy>=1.26,<2 + pyarrow>=16,<19`），对一线 ROS 2 Humble / 旧版训练容器做持续自动化实测；
  - 修复 `metrics_rules.py` 极端时间戳相减的 `RuntimeWarning: overflow` 告警，新增专项单测将 `ros1_bag_codec.py`、`export_accel.py`、`router.py` 覆盖率显著拉升；
  - 录制并嵌入 15 秒本地工作台实操演示 GIF（`docs/assets/robodata-studio-demo.gif`）至中英文 README 首屏。

## v2.1.2（2026-12-11）· 多格式并行导出（ALOHA HDF5 / LeRobot v2.1 / 变换 v3.0）与大批量 ROS/RLDS 多进程导入

- **多格式导出多核并行引擎（`export_parallel.py` + `exporters_extra.py` + `exporter_aloha.py`）**：
  - **ALOHA HDF5 进程级并行**：新增可序列化数据源描述符 `describe_episode_media` 与 `aloha_hdf5_episode_worker`，按轨迹粒度启用 `ProcessPoolExecutor`（彻底绕开 `libhdf5` 全局 C 锁并并行压 `gzip=1`），100% 保持 4D RGB 张量格式与下游训练兼容；16 核实测 24 条 3 相机轨迹由 `27.40s` 降至 `8.79s`（**3.12×** 加速）；
  - **LeRobot v2.1 轨迹级多线程并发**：按轨迹并发解码、变换、写 Parquet 与编码 MP4，增加 NVENC 并发硬件编码会话上限保护（`BoundedSemaphore(3)` 防消费级显卡会话打满回退），结果严格按 `episode_index` 保序汇总 `episodes_stats.jsonl`；16 核实测由 `14.86s` 降至 `6.69s`（**2.22×** 加速）；
  - **带变换（降帧 / 缩放 / 中心裁剪）LeRobot v3.0 相机级并行**：同一轨迹下多路相机通过复用线程池并行解码、PIL 变换与 H.264/NVENC 编码；16 核实测由 `6.09s` 降至 `3.43s`（**1.78×** 加速）。
- **大批量原生格式多进程导入（`mcap_loader.py` + `ros1_bag_loader.py` + `rlds_loader.py`）**：
  - 新增大小门限自适应规划器 `select_ingest_process_workers`（Windows 默认 `>= 64 MB`、POSIX `>= 16 MB` 且 `>= 4` 文件），子进程内先将数值矩阵堆叠为连续 NumPy 数组消除 IPC 序列化瓶颈，小批量零启动开销、大批量自动开启 `ProcessPoolExecutor` 按文件/分片并行解码并严格保序；
  - 统一复用现有 `accel_mode`（`auto` / `gpu` / `cpu_mp` / `cpu_compat`）与可用内存守卫，老旧低配机器或兼容模式自动退回单线程低占用。

## v2.1.1（2026-12-11）· SO(3)/欧拉角/离散通道语义毛刺修复、k-NN 多峰终点分诊与一线环境零干扰兼容

- **算法正确性升级（`channel_semantics.py` + `spike_repair.py` + `outcome_triage.py`）**：
  - **通道语义分型与几何保真毛刺修复**：新增 [channel_semantics.py](robodata/studio/channel_semantics.py)，对末端四元数 4 维组先做 `q ↔ -q` 半球符号连续性对齐（消除双重覆盖假毛刺）并用真 **SLERP 球面线性插值**严格保持单位模长 `||q|| = 1`；对欧拉角通道做 `±π` 相位解卷绕与最短弧插值；对二值/离散夹爪通道禁止跨态线性插值，杜绝捏造物理上不存在的“半开合”指令；
  - **多工位/多模态任务终点分诊升级**：[outcome_triage.py](robodata/studio/outcome_triage.py) 的 `terminal_pose_outlier` 从全局单中位数升级为纯 NumPy **k-NN 局部近邻距离**（`k=3`），原生支持双工位/多工位多峰任务（如 80%/20% 非对称分拣），消除合法副工位误报同时保持对真实离群失败的检出能力。
- **架构命名清洁与一线环境兼容性**：
  - 消除历史版本号路由命名，将 `router_v18.py`、`router_v19.py`、`router_v20.py` 按领域职责规范重命名为 `router_transforms_batch.py`、`router_catalog_spatial.py`、`router_vlm.py`；
  - [pyproject.toml](pyproject.toml) 依赖下限放宽至 `numpy>=1.26,<3`、`pyarrow>=16,<26`，`frontend/package.json` 放宽至 `node>=20`；中英 README 首屏优先推荐 `uv tool install "robodata-workbench[all]"` / `pipx` 独立隔离安装，彻底避免冲坏一线 ROS 2 Humble / PyTorch `numpy 1.26` 训练环境。

## v2.1.0（2026-12-11）· 架构大瘦身、4x/5x 高倍速播放根治与全仓质量门禁升级

- **架构瘦身与死代码清零（净删 `-12,000+` 行）**：
  - 彻底移除历史 Legacy 套装 A（`robodata_business/`、`robodata/business/`、26 条已废弃旧 API 路由、10 个废弃编排模块、15 个旧测试与 15 个僵尸验收脚本），完整保留全部 Studio 能力、CLI 质量工具套（`open` / `check` / `inspect` / `doctor` / `merge` / `verify-fixtures` / `adapters` / `gc` / `status`）与 `action.yml`；
  - [robodata/web.py](robodata/web.py) 从 652 行瘦身至 162 行；独立迁移 `tools/conversion/unit_journal.py` 保障离线转换续跑零回归；
  - 开启 Vite `build.emptyOutDir` 并新增 `scripts/sync_frontend_dist.py`，`robodata/_frontend_dist/assets/` 从 188 个历史堆积文件（`8.55 MB`）净化为 20 个纯净产物（`~890 KB`，体积下降约 90%）；新增内联 SVG favicon 消除浏览器 `/favicon.ico` 404 噪音。
- **高倍速播放（4x / 5x）与真机浏览流畅度根治**：
  - **单通道原子切图防冻帧（`LatestFrameImage.tsx`）**：为 HDF5 / MCAP / RLDS / ROS1 / PyAV 逐帧流引入单通道离屏加载锁（每路相机同一时刻至多 1 个在途请求），4x/5x 或快速拖动进度条时不再掐断在途请求，自动跳过过期中间帧直追最新帧，彻底消除画面冻死与 6 连接池拥堵；
  - **共享播放引擎与 MP4 防 Seek 锁死（`useStudioPlayback.ts`）**：统一 `SimpleVideoPlayer` 与 `CameraStage` 播放时钟，MP4 `<video>` 增加 `!seeking` 守卫、`350 ms` 纠偏冷却与按倍速缩放容差，修复单路放大重挂载暂停、首帧负 `dt` 倒退、单帧裁剪 60Hz 刷 seek 与专业版逐帧步进冲突；暂停态预取增加 `120 ms` 防抖；
  - **后端单帧 HDF5 同帧多相机共享读取预热（`hdf5_per_frame.py`）**：`PerFrameHdf5FrameProvider.link_siblings()` 让同一帧的多路相机只打开 1 次 `.hdf5` 文件即预热同帧全部相机 LRU 缓存（容量扩至 160 帧），大幅减少并发 HDF5 全局锁争用；
  - **3D 轨迹离屏缓存（`SpatialTrajectory3D.tsx`）**：静态 3D 坐标系与轨迹预渲染至离屏 Canvas，播放时仅做 `drawImage` + `O(log N)` 播放头叠加，深度伪彩同步接入 `LatestFrameImage`。
- **可维护性、可观测性与界面减负**：
  - **全仓模块瘦身与复杂度治理**：后端全部 49 个 Studio 模块 `< 600` 行且全仓 Ruff 圈复杂度 `C901 <= 20`（拆解 24 个超复杂函数，最高复杂度由 93 降至 ≤20）；前端所有组件/Hook `< 600` 行；
  - **顶栏减负、两级设置与 100% 双语收口**：简版/专业版顶栏共享「工具箱」下拉菜单（资产库 / 多库合并 / 批处理队列 / VLM 助手）；设置弹窗重构为「常用设置」与「高级与集成」两级页签并补齐加载失败显式错误态；全量 28 个含中文前端组件 100% 接入 `useI18n`；
  - **结构化脱敏轮转日志（`logging_utils.py`）**：清零后端 22 处宽泛 `except Exception: pass/continue`，统一写入 `~/.robodata/logs/studio.log`（5 MB × 3 轮转），采用 `_RedactingFormatter` 对日志正文、JSON 带引号密钥、Base64 Bearer Token 与异常堆栈全量脱敏；`Dockerfile` 补齐 `--extra all` 开箱支持 HDF5 与 MCAP。
- **自动化防退化门禁与开源社区基础设施**：
  - 接入 **Ruff `C901 <= 20` + Vulture + Knip + 6 项架构硬契约守卫测试（`tests/test_architecture_guards.py`）+ 零 Mock 真实后端 Playwright E2E（`live-backend.spec.ts`）** 并配置进 GitHub Actions；
  - 仓库默认主页切回英文 `README.md`（顶部显眼切换 `README.zh-CN.md`），新增公开路线图 [docs/ROADMAP.md](docs/ROADMAP.md) 与贡献指南 [CONTRIBUTING.md](CONTRIBUTING.md)。

## v2.0.1（2026-12-09）· 全仓功能审查、死代码清理与前后端一致性加固

- **数据安全与核心功能缺陷修复（后端）**：
  - **设置「一键清理缓存」不再误删筛选配方与字段映射**：`inspect_cache_usage` 与 `clear_ephemeral_caches` 改用独立 `_UI_CLEARABLE_CACHE_ENTRIES`（仅清 `hdf5_index`、`studio_demo_v1`、`studio_recent.json`），严格保留用户 `studio_recipes/` 与 `studio_mappings/`；
  - **多格式/变换导出准确性全面修复（`transforms.py` / `exporters_extra.py`）**：`iter_episode_rgb_frames` 尊重 `to_timestamp` 上界防止共享 MP4 跨轨迹串帧，EOF 缺失超过 2 帧显式报错；修复 `lerobot_v3` 的 `data/chunk_index`、`lerobot_v21` 的 `video_info` 字段键与 `dense_task_index` 切段对齐；为 GPU 编码补齐 `yuv420p` 转换与首帧回退 `libx264`；`aloha_hdf5` 跳过无意义 GPU 探测并正确标注 `ALOHA HDF5 流式写入`；非 v3 格式报告 `ts_verify` 明确标注 `SKIPPED` 而非假 `PASS`；
  - **批处理队列真实深检与坏片剔除（`batch_queue.py`）**：开启 `align_tail` 或 `drop_bad` 时自动等待 Stage-2 视频深度扫描完成；`drop_bad` 同时剔除硬故障与 `<60` 分轨迹；继承全局 `default_min_frames`/`accel_mode` 并严格校验模板参数；
  - **质检预设与设置真生效（`metrics.py` / `engine.py` / `settings.py` / `merge.py`）**：`open_dataset` 单次读取配置并传入 `analyze_episode_table`（不再在每条轨迹内反复读盘和写 `os.environ`）；`inspect_profile` 同时控制 `high_action_jerk` 与 `gripper_chatter`；`idle_trim_sensitivity` 按帧率比例缩放阈值；修复 `clear_vlm_api_key` / `clear_hf_token` 环境变量清理与 `video_preset` 覆盖逻辑；
  - **3D 轨迹、资产库、VLM 与路由一致性修复（`router*.py` / `spatial_viz.py` / `vlm_engine.py` / `asset_catalog.py` / `mcap_loader.py` / `rlds_loader.py` / `demo_data.py`）**：统一全量本地路径接口的远程访问保护与集中式 UNC 校验（`fs.py`）；`trajectory3d` 实时应用飞点修复与裁剪范围；`frame-colormap` 缓存前钳位帧号；`vlm/triage` 与 `vlm/search` 按有效分评判且修复 `"high quality"` 误命中 `high_action_jerk`；`asset_catalog` 识别 `MERGE_REPORT.json`、保留用户自定义标签并在重扫时自动清理已删除目录；MCAP 补齐 `16uc1`/`mono16` 深度图解码；RLDS 相机去重并重置步流任务名。
- **前端交互、表单校验、未接线功能补全与死代码清理**：
  - **补全未接线能力**：资产库弹窗（`AssetLibraryModal`）正式接入 `PATCH /api/studio/catalog/{id}/tags` 支持行内增删自定义标签并显示扫描计数；VLM 弹窗展示 `VLM 视觉` / `离线运动学降级` 模式徽章、抽帧列表与降级原因；专业模式导出补全 Toast 反馈与 HF 上传命令复制；
  - **修复高频交互与状态漂移**：修复 `default_ui_mode` 启动即被 `localStorage` 覆盖的问题；`useCurationSession` 乐观更新失败自动回滚并阻止误报绿 Toast；`useSessionStream` 断流自动降级轮询；修复拖拽 `<input type="range">` 导致专业模式快捷键失效；保留批处理/合并弹窗草稿状态；专业模式轨迹列表与诊断栏改用 `getEffectiveEpisodeStatus` 实时同步修复后得分；
  - **表单校验与一致性**：导出/变换/合并/设置/目录浏览器统一补齐 `target_fps`、配对 `resize_width/height`、`min_frames`、`val_ratio`、`https://` URL 与非法目录名校验；跨格式或启用变换时禁用极速硬链接按钮；设置中清除凭证与测试 VLM 仅局部 PATCH 对应字段；
  - **清理死代码与无用依赖**：删除后端死函数 `probe_hardware_h264_encoder`、重复 UNC 辅助函数及无效字段回退；移除前端未使用的 `@radix-ui/react-tabs`、`@radix-ui/react-tooltip`、未导出使用的 `DialogTrigger`/`DialogClose` 与重复死分支。

## v2.0.0（2026-12-09）· 旗舰 2.0：可插拔 VLM 多模态 AI 数据助手（2×2 关键帧拼图推理、自动切段、自然语言语义检索）

- **可插拔 VLM 多模态引擎（`vlm_engine.py` + `router_v20.py` + `VlmAssistantModal.tsx`，零新增重型 SDK 依赖）**：
  - **OpenAI 兼容 REST 统一接入**：在「⚙️ 全局设置 → VLM AI 助手」内置一键预设，支持本地 **Ollama**（`http://127.0.0.1:11434/v1`）、**vLLM / LM Studio**，以及云端 **通义千问 Qwen-VL / Gemini / OpenAI**；API 密钥严格掩码脱敏，云端强制 HTTPS 且防御云元数据 SSRF 与重定向跳转，内置「保存并测试连通性」测速；
  - **2×2 关键帧拼图低成本视觉推理**：每条轨迹自动采样 4 个关键帧拼合为单张带帧号标注的 `640×480` JPEG 拼图（Token 成本直降 75%），支持 **VLM 视觉成败复核**（`POST /api/studio/sessions/{id}/vlm/triage`）与 **VLM 自动切分子任务建议**（`POST /api/studio/sessions/{id}/vlm/auto-segment`，非破坏预览 + 一键应用 + `Ctrl+Z` 可撤销）；
  - **优雅离线降级与双语自然语言语义检索**：未配置任何 API Key 或本地模型时自动降级为离线运动学与规则启发式复核/切段；新增 `POST /api/studio/sessions/{id}/vlm/search`，支持中英自然语言搜索轨迹与关键帧（如“高频抖动”、“头尾发呆”、“单帧飞点”、“疑似失败”、“高分优质”或任意任务词）并一键精准跳转。
- **2.0 完整产品闭环（`v1.6.1 → v2.0.0` 全链路成型）**：
  - 集**多格式零拷贝只读打开 + 17 项质检与第 3 层成败初筛 + 3D 空间轨迹与深度伪彩 + VLM AI 助手 + 后处理变换工具箱（降频/缩放/单位/Delta）+ 多格式导出（LeRobot v3.0 / v2.1 / ALOHA HDF5）+ 跨硬件自适应 GPU/多进程加速 + 多目录批处理队列 + 本地/NAS 资产库与血缘追踪 + 全局设置中心**于一体。

## v1.9.0（2026-12-09）· 3D 空间轨迹与深度伪彩联动、多数据集资产库与自动血缘追踪

- **轻量级 3D 末端轨迹与深度伪彩渲染（`spatial_viz.py` + `SpatialTrajectory3D.tsx`，零 Three.js 重包依赖）**：
  - 新增 `GET /api/studio/sessions/{id}/episodes/{ep}/trajectory3d`：自动识别 `eef_x/y/z` 末端 XYZ 通道，对纯关节空间自动降维 3D SVD/PCA 投影，支持自定义通道、夹爪开合色彩映射（蓝→橙）、跳变毛刺红点标注以及与视频播放头实时联动的 HTML5 Canvas 3D 拖拽旋转/滚轮缩放视口；
  - 新增 `GET /api/studio/sessions/{id}/episodes/{ep}/frame-colormap`：纯 NumPy 256 级感知均匀 **Turbo / Inferno** 伪彩查找表（支持视频型 LeRobot 与帧型 HDF5/MCAP/RLDS 双源），让深度相机或灰度红外帧清晰可读。
- **本地/NAS 多数据集资产库与自动血缘追踪（`asset_catalog.py` + `AssetLibraryModal.tsx`）**：
  - 新增 `/api/studio/catalog/scan`、`/api/studio/catalog`、`/tags`、`/DELETE`：一键递归扫描本地盘或 NAS 根目录下的 LeRobot v3/v2.1、ALOHA HDF5、逐帧 HDF5、MCAP、ROS 1 bag 与 RLDS 数据集，持久化索引至 `runtime_home()/studio_catalog.json`（不随清缓存丢失，移除索引绝不删磁盘文件）；
  - 自动解析导出产物中的 `QUALITY_REPORT.json`，自动建立 `原始数据 → 清洗衍生集` 血缘边（附带清洗前后轨迹数与质量分跃升），支持按名称/路径/机器人/标签筛选并一键打开。

## v1.8.0（2026-12-09）· 数据后处理变换工具箱、多格式导出与批量处理队列流水线

- **非破坏性数据后处理变换工具箱（`transforms.py` + `TransformToolboxPanel.tsx`）**：
  - 导出时支持直接做**音画/表格同步帧率重采样**（`target_fps`，如 30Hz→10/15/20Hz 单调对齐零漂移）、**统一图像缩放与居中裁剪**（`resize_width/height` + `crop_mode: none | center`，预设 224×224 / 320×240 / 640×480）、**关节角度单位换算**（`deg2rad` / `rad2deg`，支持 `unit_dims` 保护夹爪维）以及**动作空间表示转换**（`abs_to_delta` / `delta_to_abs`）；
  - 未启用任何变换且目标为 LeRobot v3.0 时继续直走 `v1.6.2` 极速零回归路径。
- **多目标训练格式一键导出（`exporters_extra.py` + `POST /api/studio/sessions/{id}/export-advanced`）**：
  - 支持一键导出 **LeRobot v3.0**（OpenPI / `lerobot>=0.4`）、**LeRobot v2.1**（生成完整 `episodes.jsonl` / `episodes_stats.jsonl` / `tasks.jsonl` 与每轨迹独立 Parquet/MP4，可重新被 RoboData 回读验收）以及 **标准 ALOHA HDF5**（`episode_i.hdf5` 含 `/observations/qpos`、`/action`、`/observations/images/<cam>`）；
  - 导出结果卡片新增一键复制 **HuggingFace Hub 上传 CLI 命令**（自动带上已配镜像 `HF_ENDPOINT`，绝不内嵌 `HF_TOKEN`）。
- **多目录批处理队列与共享清洗模板（`batch_queue.py` + `BatchPipelineModal.tsx`）**：
  - 支持一次性添加多个本地数据集目录，按可导入/导出的团队标准 JSON 清洗模板顺序执行「打开 → 自动清洗（截尾差/修飞点/裁发呆/安全阈值剔坏片）→ 变换 → 多格式导出」；
  - 独立会话实例零污染当前工作台、单目录故障严格隔离绝不中断整队、支持随时取消剩余队列并实时查看每目录前后对比。

## v1.7.0（2026-12-09）· 全局设置中心（本机硬件自检卡、4 档手动 GPU/CPU 加速、默认导出路径、缓存清理与 HF 镜像凭证）

- **统一全局设置中心（`settings.py` + `SettingsModal.tsx` + 4 个新 API）**：
  - 顶栏（极简 4 步模式与专业导播模式）统一新增「⚙️ 全局设置」弹窗，按 5 大分栏持久化管理用户偏好（写入 `runtime_home()/studio_settings.json`，版本升级与清缓存绝不丢失）；
  - **硬件与加速自检卡**：实时探测本机 CPU 核数、可用物理内存（支持 Windows/macOS/Linux cgroup）与第一梯队 GPU 编码器（`h264_nvenc` / `h264_videotoolbox`），提供 **4 档手动选择**：`自动自适应` / `优先 GPU 硬件编码`（无可用独显时灰显并说明原因）/ `强制 CPU 多进程` / `纯 CPU 兼容模式`；导出页与专业导出弹窗默认继承全局设置并支持单次覆盖；
  - **导出与存储**：自定义默认导出根目录（避免 C 盘爆满与跨盘拷贝）、H.264 速度/体积预设（`ultrafast` / `veryfast` / `fast`）与画质 `CRF`（18–28）、临时索引与演示缓存占用统计及「一键安全清理（绝不删除 `exports/` 与设置）」；
  - **质检默认、数据源与联动**：支持质检严苛度预设与默认 `min_frames`、界面配置 `HF_ENDPOINT`（含一键 `hf-mirror.com`）与 `HF_TOKEN`（后端严格掩码脱敏，绝不回传明文或写入报告）、导出自动落盘 `QUALITY_REPORT.html` 以及导出完成后一键打开本地文件夹。

## v1.6.2（2026-12-09）· 跨硬件自适应加速导出（按相机多进程 + GPU 第一梯队硬编探活 + 零崩溃降级）

- **跨硬件分级自适应加速引擎（零新增第三方依赖，`export_accel.py` + `export_pipeline.py`）**：
  - **按相机 `spawn` 多进程并行 + 16 帧批包 IPC**：在多核大内存机器与大批量导出（`CPU ≥ 4 核`、`可用内存 ≥ 4 GB`、`相机 ≥ 2`、Windows `≥ 1200` 帧 / POSIX `≥ 400` 帧）下自动启用按相机独立子进程（上限 4 进程），彻底绕开 Python GIL 并发解码 JPEG 与编码 H.264，实测 640×480×4 相机大批量稳态吞吐达 **`147` 机器人帧/秒（`588` 相机帧/秒）**，较 `v1.6.1` 多线程再提速 **+38%**（累计较 `v1.6.0` 提速 **~5.8×**）；
  - **第一梯队 GPU 硬编单帧探活与单路无缝回退**：仅探测高可靠 `h264_nvenc`（NVIDIA Win/Linux）与 `h264_videotoolbox`（macOS），按实际目标分辨率内存干跑探活并缓存；多路并发撞上消费级显卡 session 上限时，**撞限单路自动无缝回退 `libx264`**，其余路继续跑 GPU 硬编，绝不整单失败；
  - **低配机与受限环境零崩溃兜底**：低核数、低内存、单相机或中小批量自动保持 `v1.6.1` 多线程模式避免子进程冷启动拖慢；容器/沙箱禁止 `spawn` 时自动降级多线程并继续完成导出；任意子进程异常即时终止、零僵尸进程、原子清理半成品目录。
- **前端极简控制与引擎透明回显（`StepExportPage.tsx` + `QUALITY_REPORT`）**：
  - 导出页「更多高级设置」新增 2 选 1 加速模式开关：**「自动自适应（推荐）」/「纯 CPU 兼容模式」**（`accel_mode: auto | compat`）；
  - 导出实时进度条、导出完成卡片以及 `QUALITY_REPORT.json/md` 均清晰标注本次实际命中的硬件加速引擎。

## v1.6.1（2026-12-09）· 多相机并行导出流水线、在线 RGB 统计加速与实时导出进度条

- **帧型/视频源导出算子全链路提速（零新增第三方依赖，`export_pipeline.py` + `exporter.py` + `lerobot_stats.py`）**：
  - **消除导出后全量重解码算 `stats.json`**：新增 `OnlineRgbStatsAccumulator`，在物理编码循环内顺手按步长抽样累计 RGB 均值/方差/极值（耗时从数秒~数分钟降至 `< 15 ms`）；逻辑导出与合并场景 `_sample_video_rgb_stats` 改用 keyframe `seek()` 稀疏跳采，彻底告别长视频 $O(N)$ 全量顺序解码；
  - **单次打开 HDF5 零锁争抢 + 多相机并行解码与 H.264 编码**：逐帧 HDF5 每帧仅 open/close 1 次读取全路相机，多帧 HDF5 每轨迹仅 open 1 次；主线程零 `libhdf5` 锁争抢将紧凑原始载荷直接送入每路相机独立后台线程（有界队列 `maxsize=32`）并行完成零冗余 JPEG 解码（仅非 RGB 时 `convert("RGB")`）+ `libx264`（默认 `preset=veryfast`，支持 `ROBODATA_VIDEO_PRESET` 覆盖）编码，实测 4×100×4 路 640×480 逐帧 HDF5 端到端导出提速 **2.9×–3.5×**（`15.7 s → 4.45 s` / `359` 相机帧/秒），且缓冲内存降低 25 倍；
  - **物理重切零 `YUV→RGB→YUV` 往返 + Parquet 向量化写盘**：`_encode_trimmed_video_segment` 直接 `frame.reformat(..., format="yuv420p")` 并重置 `out_frame.time_base` 对齐输出流，视频源物理重切同步多相机并行；`observation.state` / `action` 改用 `pa.ListArray.from_arrays` 零 Python 循环写入。
- **实时导出进度条与跨盘拷贝预警（`GET /api/studio/sessions/{id}/export-progress` + `StepExportPage`）**：
  - 后端正式接通 `progress_cb` 节流回调，实时汇报阶段、已完成轨迹/帧数、当前编码帧率（帧/秒）与预计剩余时间（ETA）；
  - 前端导出页每 400 ms 轮询展示实时进度条，并在 Windows 逻辑导出源/目标盘符不同时提前提示跨盘将退化为文件拷贝。

## v1.6.0（2026-12-09）· 纯 Python RLDS / ROS 1 Bag 免依赖直读、第 3 层任务成败语义初筛与 3D 双臂/真机策略闭环消融

- **六大主流具身格式大满贯：新增纯 Python RLDS（Open X-Embodiment TFRecord）与 ROS 1 `.bag` 只读导入器**：
  - `rlds_loader.py`：纯 Python + NumPy 原生解析 TFRecord（含 `.tfrecord.gz` 与 TFDS `<dataset>/<version>/*.tfrecord-00000-of-NNNNN` 分片目录）与 `tf.train.Example` 线格式，**免装 1.5 GB `tensorflow` / `protobuf` 依赖**，支持 Episode 级与 Step 流式两种 RLDS 布局、按字节偏移懒加载图像与标准 LeRobot v3.0 物理导出；
  - `ros1_bag_loader.py`：纯 Python 原生解析 ROS 1 Bag V2.0（支持未压缩与 `bz2` 数据块，并支持自动线性恢复 `Ctrl+C` 断电未写尾索引的残损 `.bag` 文件）及 `JointState` / `CompressedImage` / `Image`（含 16 位深度图） / `PoseStamped` / `TwistStamped` / `MultiArray`，**Windows / macOS / Linux 免装系统 ROS 1 开箱即用**。
- **第 3 层任务成败语义初筛引擎（`outcome_triage.py` + `DatasetInsightsPanel` + 双语 HTML 报告）**：
  - 在不改动源数据、绝不盲目自动误删的前提下，基于同任务群体运动学共识自动初筛四类高置信度“格式合法但任务疑似失败”轨迹：`aborted_short`（早停重录）、`missed_grasp`（抓取型任务全程未触发夹爪开合，自动豁免非抓取推物任务零误报）、`tail_frantic_retry`（尾段滑落高频重抓）与 `terminal_pose_outlier`（终点姿态显著偏离目标共识 `> 4.5 MAD`），支持一键点击编号直达视频复核。
- **可复现 3D 双臂 ALOHA（MuJoCo 闭环）与真机 SO-101 双机位策略清洗消融实证（`docs/ABLATION_3D_ALOHA_SO101.md`）**：
  - 在 **3D 14-DoF 双臂 ALOHA（`gym_aloha/AlohaTransferCube-v0` 50 种子闭环）** 上，零真值标签自动清洗（`100.0% F1`，`14/14` 条飞点与相机尾差轨迹无损挽救）将闭环 3D 抓取抬起率从 `16.0%` 提升至 **`42.0%`（`+26.0 pp`，`2.6×`）**、双臂空中交接率从 `10.0%` 提升至 **`36.0%`（`+26.0 pp`，`3.6×`）**、关节抖动加速度降低 **`75.2%`**；
  - 在 **真实物理 6-DoF SO-101 双机位（`lerobot/svla_so101_pickplace` 留出真机测试集）** 上，零真值自动清洗（`100.0% F1`，`11/11` 无损挽救）将动作块 L1 误差降低 **`13.8%`**（`4.301° → 3.709°`）、`p99` 极端误差降低 **`4.33°`**、预测轨迹加速度抖动降低 **`51.9%`**；
  - 同步修复了 MP4 帧数少于表格行数未提前触发 `video_frame_count` 及 `adopt_all_trims` 未对 `min_stream_frames - 1` 做上界钳位两处边界问题，并将前端 HTML 报告拆分为独立模块 `htmlReport.ts`（前后端全部单文件均 `< 780` 行）。

## v1.5.0（2026-12-09）· 相机尾帧缺失一键无损截齐、大目录建索引实时进度、双语自动语言与全栈模块化重构

- **一线脏数据无损自救：相机/关节表尾帧缺失一键安全截齐（`align_tail_mismatches`）**：
  - 针对真实遥操作停录（如 `Ctrl+C` 断流）常见的「相机画面帧数少于关节状态表 1~N 帧」故障，Stage-1 现立即检出 `video_frame_count` 并计算最短相机流帧数 `min_stream_frames`；
  - 体检总览页（Step 2）与终检导出页（Step 4）提供醒目 **「一键按最短流安全截齐 / 1-Click Align Tail Frames」** 无损自救横幅（支持 `Ctrl+Z` 原子撤销），自动将受影响轨迹安全裁剪至 `[0, min_stream_frames - 1]` 并实时恢复综合评分与 17 项规则看板绿灯，无需整条丢弃宝贵真机轨迹。
- **大规模逐帧 HDF5 冷启动建索引实时进度条（`GET /api/studio/open-progress`）**：
  - 首次打开数百集/数万帧逐帧 HDF5 目录构建本地加速索引时，导入页（Step 1）实时轮询展示建索引进度条与百分比，彻底消除大目录首次加载等待焦虑。
- **国际化体验闭环：首屏自动语言识别、双语可打印 HTML 验收报告与英文工作流 GIF**：
  - 支持 `?lang=en|zh` 参数覆盖、`localStorage` 持久化以及非中文浏览器（`navigator.language`）首屏自动默认英文界面；
  - 可打印 HTML 质量验收报告（`generateHtmlQualityReport`）全面支持中英双语输出；英文 `README.md` 配备全英文实机 SO-101 4 步工作流 GIF（`docs/assets/studio-demo-en.gif`）。
- **全栈模块化拆解、前端 `< 500 kB` 按需分包与 CI 覆盖率硬门禁**：
  - 后端 Studio 引擎完成 20 模块职责拆解（新增 `spike_repair.py`、`video_probe.py`、`lerobot_stats.py`、`exporter.py`、`session.py`、`deep_scan.py`、`mutations.py` 以及 `hdf5_loader.py` / `hdf5_per_frame.py` / `mcap_loader.py`），全部 `robodata/studio/*.py` 单文件均控制在 `≤ 750` 行以内并保持 100% 向后兼容导出；
  - 前端提取 `useCurationSession.ts` 并对专业模式（`uPlot` 波形图与导播组件）及弹窗实施 `React.lazy` 按需懒加载与 Vite `manualChunks` 分包，主包体积从 `696 kB` 降至 `217 kB`（零 `> 500 kB` 构建告警）；
  - GitHub CI 新增 `ruff F401` 死代码静态门禁、`pytest-cov --cov=robodata.studio --cov-fail-under=80`（实测 `83.12%`）覆盖率门禁与 `en-US` 自动英文 Chromium E2E 测试。

## v1.4.0（2026-12-08）· 逐帧 HDF5 混合直读缓存、孤立单帧飞点插值修复、防误删安全闸与 Layer-4 分布洞察

- **通用逐帧 HDF5 目录原生支持 + 本地 Parquet 数值索引缓存**：
  - `detect_local_format()`、`_sniff_dir_badge()` 与 `probe_hdf5()` 全面支持「父目录 / 子目录 / 逐帧 `.hdf5`」结构（如 `matching_cable/<ep_id>/<frame>.hdf5`），内置 `matching_cable_hdf5` 预设（命中 `puppet/joint_position` 与 `master/joint_position` 免弹窗按 `20 FPS` 秒开，默认仅选 RGB 相机不误选 Depth），其他自定义字段名自动走 3 秒映射卡；
  - **单集子目录防呆聚合**：即使用户直接点进单条 Episode 的逐帧子目录（如 `68/`），也能自动嗅探单帧结构聚合成 1 条轨迹，不再把上千个单帧 `.hdf5` 误拆为上千条 1 帧假轨迹；
  - **混合直读 + 本地缓存防卡死**：图像全程通过 `PerFrameHdf5FrameProvider`（兼容 0D scalar bytes / 1D uint8 JPEG / 3D / 4D / 2D 多种单帧存储形态）按帧懒加载 + LRU 缓存；数值轨迹首次多线程提取后自动持久化至 `runtime_home()/hdf5_index/<fingerprint>.parquet`，二次打开直接命中缓存秒开，目录变动自动失效重算。
- **孤立单帧飞点线性插值修复（安全无损帧级清洗）**：
  - `detect_repairable_spikes()` 与 `apply_spike_repairs_to_matrices()` 严格限定只修复「前后帧连续、中间单帧暴跳」的孤立编码器/通信毛刺（绝不外推首尾帧、绝不盲插连续多帧异常）；
  - 配方 `recipe.json` 新增 `spike_repairs`（支持单步原子撤销），实时联动清洗前后综合评分、17 项规则看板与 `StepExportPage` 摘要，并在导出 LeRobot v3.0 Parquet 与重算 `meta/stats.json` 时真实写入前后帧线性插值结果，不改帧数、不破坏时间戳等间隔。
- **「一键自动修好」防误删安全闸与系统性误判预警**：
  - 体检页默认仅勾选无损项（「裁剪发呆」+「修复飞点」），**「剔除异常轨迹 (`dropBad`)」默认不勾选**，杜绝误判时一键静默全删；
  - 手动勾选剔除且预计剔除比例 `≥ 20%` 时弹出二次确认栏，明确提示整条剔除条数与占比；
  - 当全集 `> 50%` 轨迹命中同一硬错误时，顶栏醒目提示疑似字段映射或目录格式不匹配，并支持一键跳转检查字段映射。
- **Layer-4 数据集分布洞察（`insights.py` + `DatasetInsightsPanel`）**：
  - 新增任务均衡度、关节通道有效覆盖率（死通道/低方差/饱和预警）与基于动作曲线特征的精确/近重复轨迹聚类分析与一键去重。

## v1.3.1（2026-12-07）· 开源真实 SO-101 机械臂内置演示集、原生相机比例大画面与全站 0.5x–5x 倍速

- **内置演示集全面升级为开源真机实拍（`lerobot/svla_so101_pickplace`，Apache-2.0）**：
  - 彻底告别合成像素动画，`robodata open demo` 与首屏「一键体验演示数据」现直接离线秒开 **8 条真实 SO-101 双相机（4:3，30 FPS H.264，仅 2.16 MB）**桌面抓取数据，自带真实关节单帧飞点与首尾静止发呆，零联网、零版权风险。
- **视频画面原生比例适配 + 全站 0.5x / 1x / 2x / 4x / 5x 统一倍速**：
  - `SimpleVideoPlayer` 读取每路相机真实原生宽高比（4:3 / 16:9 / 3:4）自适应铺满，彻底消除标注页与多相机视图的宽黑边与压扁问题；
  - 始终在右上角提供显眼「放大 / 多路」单路切换按钮（支持双击画面放大）与首帧加载过渡提示；
  - 看片页、标注切段页、专业模式全面统一支持 **`0.5x / 1x / 2x / 4x / 5x`** 播放倍速，轻松速览 90 秒以上长轨迹。

## v1.3.0（2026-12-07）· 精致科技蓝灰 4 步极简流水线 + 专业模式双轨体验、16:9/9:16 双端适配与 HTML 体检报告

- **默认「浅色 · 4 步极简流水线」+ 右上角一键切换「专业模式」**：
  - 彻底重构视觉风格为**精致科技蓝灰（清爽冷白底 + 深靛蓝主色 + 1px 细线框 + 克制语义圆点）**，默认浅色打开、删减约 75% 冗长小字描述；
  - 顶栏升级为清晰 4 步流水线（**① 导入对齐 → ② 体检洗片 → ③ 标注切段 [人工选做，可一键跳过] → ④ 终检导出**），清晰区分机器自动与人工介入环节，同时一键保留原有完整「专业模式」（多轨 uPlot 波形图、全量诊断明细与键盘流快捷键，切换零状态丢失）。
- **零文字负担的数据与流程可视化升级**：
  - **第 ② 步体检总览页**：集成综合评分圆环、三项核心质检维度条（画面与时间同步 / 动作有效度 / 格式完整度）、全集状态矩阵（点击任意单元直达对应视频）、质量分清洗前后分布柱状图、**17 项质检规则实时看板**（点击任意命中规则直达故障轨迹），以及默认勾好 2 项的 **「一键自动修好」**（支持单步原子撤销与一键还原）；
  - **极简看片页 + 智能彩色进度条**：用直观的彩色进度条替代折线图（主动作段 + 灰斜纹发呆区 + 可点击红色异常定位点），配合「保留 / 剪头尾 / 剔除」3 颗利落按钮；
  - **第 ④ 步终检导出页**：展示 4 节点自动/人工流水线验收条与 **LeRobot v3.0 交付包结构自检清单**，导出完成后提供 **「打开洗完的数据再看一眼 / 复制保存路径 / 下载自包含 HTML 体检报告（可直打 PDF）」** 完整闭环。
- **16:9 电脑横屏 + 9:16 手机竖屏全分辨率真适配**：
  - 电脑 16:9 宽屏下导入、体检总览、终检导出均采用平衡双栏满屏布局；
  - 手机 9:16 竖屏（实测 `390×844`）自动切换为两行顶栏、顶部横向轨迹胶囊条与上下满宽双路视频，全流程零横向溢出。

## v1.2.0（2026-12-06）· 全平台适配（Windows / macOS / Ubuntu SSH）、零手输目录浏览器与全按钮 1:1 报错核验

- **Windows + macOS Apple Silicon + Ubuntu（桌面 & 无头远程 SSH）三端全适配**：
  - GitHub CI 正式接入 **`macos-latest`（Apple Silicon ARM64）**，与 Ubuntu / Windows 组成三端全量验证矩阵；
  - `robodata open` 自动检测无头 Linux / SSH 环境：跳过自动弹浏览器并在终端打印可直接复制的 `ssh -L <port>:127.0.0.1:<port> <user>@<host>` 转发命令；
  - 默认端口（`8765`）被占用时自动顺延检测 `[port..port+20]` 可用端口并提示，告别端口冲突崩溃；
  - 前端按操作系统自适应展示快捷键（macOS 显示 `⌘ + Z`）与路径占位示例。
- **前 5 分钟零阻力开箱体验**：
  - 新增**服务端可视化目录浏览弹窗**（`/api/studio/fs/browse` + `DirectoryBrowserModal`），支持一键切盘符/`~`/`/Volumes`、自动嗅探标注 `LeRobot / HDF5 / MCAP` 徽标、支持新建输出子目录，全面接入「打开数据集 / 合并批次 / 导出数据集」全部路径框；`127.0.0.1` / `ssh -L` 默认开放，`--host 0.0.0.0` 默认返回 `403` 防局域网隐私泄露（支持显式 `--allow-remote-browse`）；
  - 新增**最近打开记录**（`/api/studio/recent`），持久化最近 10 个本地/HF 数据集支持一键重开；
  - 统一路径清洗：自动剥离 Windows「复制文件地址」自带外层引号（`"C:\..."`）、展开 `~` 并兼容 macOS/Linux 终端拖入的转义空格；
  - 新增**视频解码失败自动降级 PyAV 单帧流**（`/api/studio/sessions/{id}/video-frame/...`）：Safari / 旧浏览器遇到 AV1 等不支持硬解的 MP4 时无缝切换 PyAV 逐帧 JPEG 流并展示 `兼容解码 (PyAV)` 徽标；若视频本身损坏则直显后端真实解码报错，杜绝沉默黑框；
  - 逻辑导出与安全合并跨盘退化为文件拷贝时显式提示 `cross_device_copy`。
- **前后端报错 1:1 真实对齐与实机 QA 验收（见 `docs/UX_QA_REPORT_V120.md`）**：
  - 修复 `OpenDatasetModal` 切换 Tab 残留旧报错与 `DirectoryBrowserModal` 并发目录加载竞态；结构化中文化 HuggingFace 401/403（`HF_TOKEN`）、404、离线/超时（`HF_ENDPOINT`）、损坏 JSON/Parquet/MP4 与权限报错；
  - 完成 **30/30 零 Mock 全按钮实机巡检**、**16/16 前后端报错 1:1 逐字对照** 与 **1,000 条轨迹（100,000 帧）压测**（`1.43s` 首屏、`+38.3 MB` 内存、`0.12 ms` 切集）。

## v1.1.1（2026-12-06）· v1.1 红队深审、真数据集压测与实机导播台仿真修复（18 项加固）

- **官方 LeRobot v3.0 `meta/tasks.parquet` 索引格式完全对齐（P0）**：导出与合并现在均按官方 LeRobot v3.0 索引格式（任务文本作为 DataFrame index、`task_index` 为列）写出 `meta/tasks.parquet`；多批次合并直接复用 `load_metadata` 解析出的索引式 `tasks.parquet` 与 v2.x `tasks.jsonl`，完整保留多子任务按帧标签。
- **导播台输入、快捷键与弹窗体验修复（P0/P1）**：
  - 修复 `SubtaskBar` 子任务输入框逐键异步 PATCH 导致的快速输入乱序与吃空格问题（改为本地草稿 + 回车/失焦提交，且支持 `Ctrl+Z` 撤销）；
  - 修复全局快捷键拦截浏览器/系统组合键的问题（`Ctrl+C / Ctrl+X / Ctrl+A / Ctrl+S` 现不再误触发切段/剔除/采纳裁剪）；
  - 修复 `CameraStage` 行内改任务无改动失焦时误发 PATCH 与入撤销栈；修复 `ExportModal` / `RelabelModal` / `MergeModal` 二次打开残留上次报错或状态、`MergeModal` 未自动预填当前数据集与重复 React key 警告；新增 `ExportModal` 短于 16 帧预警条、`MergeModal` 可选目标分辨率与 Pydantic 422 校验错误友好展示。
- **合并与导出边界鲁棒性全面加固（P0/P1）**：
  - `NaN/Inf` 全面过滤与 `json.dumps(..., allow_nan=False)` 严禁写出非法 JSON；`verify_exported_timestamps` 拦截 `NaN/Inf` 时间戳；
  - 合并时校验 `null`/不等长 `state/action` 行（返回清晰 422 而非 500）、拦截多路相机重复映射到同一目标相机、源集相机数少于基准时正确阻止合并、新增跨相机名（如 `up/side ↔ front/wrist`）1-to-1 位置兜底映射建议；修复 v2.x 源在 `reencode_h264` 模式下因实际帧率略低被提前截断的问题；
  - 合并与导出全生命周期异常（含 `skip_short` 过滤后 0 轨迹、目标为普通文件、HDF5/MCAP 图像帧不足）自动清理半截目录零残留；逻辑导出正确保留真实视频编码（如 `av1`）并在 0 相机时省略 `video_path`；`dense_task_index` 内部空洞继承前一段任务且与 `trims` 正确求交；批量改任务同步更新已切子任务段；`robodata merge --probe-only` 现无需传 `-o` 并新增 `--target-width / --target-height` 参数；Windows `save_recipe` 使用唯一临时文件名消除并发写入冲突。

## v1.1.0（2026-12-06）· 真实工程痛点闭环：多批次安全合并、可视化改指令/切子任务与零崩溃导出

- **多批次安全合并（CLI `robodata merge` + Studio「合并批次」弹窗）**：专治 `lerobot` 社区高频痛点 `#5576 / #3177 / #4976 / #2326`。自动预检多源集的 FPS、状态/动作维度、相机名与视频 `time_base` 差异；FPS 或关节维度不一致时严格拦截绝不静默混脏；支持跨源相机名映射对齐（如 `cam_top → cam_high`）与按源覆写任务指令；提供 **极速分片安全模式（`safe_sharded`，默认，硬链接保留独立分片从数学上消灭异构 time_base 漂移）** 与 **统一 H.264 整数 PTS 重编码模式（`reencode_h264`，自动统一编码与分辨率）**。
- **可视化改任务指令 + 长轨迹按帧切分子任务**：支持在 Studio 顶部直接行内修改当前轨迹任务指令，以及左侧「批量改任务指令」（统一覆写或查找替换错别字）；播放头停在任意帧按 **`C` 键**即可将长轨迹切分为多段彩色子任务片段（无损持久化至 `recipe.json`，支持 `Ctrl+Z` 撤销），导出时自由切换 **「拆成独立子轨迹（通用兼容 ACT/Diffusion/VLA）」** 或 **「保留单条连续长轨迹按帧写 `task_index`（长程 VLA 模式）」**。
- **零崩溃开训导出保障**：导出与合并均基于最终保留/裁剪/切段后的真实数据自动重算完整 **`meta/stats.json`**（含 `min/max/mean/std/q01/q99` 与相机 RGB 统计），自动扫描并标红**零方差常量通道**（防归一化除零 `NaN`）；新增 **最短帧数保护（`min_frames`）** 防裁得比 `chunk_size` 更短导致训练崩溃、可选 **`train / val` 切分（`val_ratio`）**，以及导出后视频时间戳容差自检。
- **额外修复**：修复 Parquet 列表列在 pandas 转 dict 后变为 `np.ndarray` 导致部分 LeRobot v3.0 轨迹真实 `task` 文本回退为默认占位文案的问题。

## v1.0.1（2026-12-06）· 红队深度审计与仿真压测修复（21 项 P0/P1/P2 根治）

- **PyPI Wheel 前端打包修复（P0-1）**：在 `pyproject.toml` 为 Hatchling 显式添加 `artifacts = ["robodata/_frontend_dist/**"]` 并在 `release.yml` 增加 Wheel 内置 `index.html` 强断言，彻底修复 `.gitignore` 导致 PyPI 干净安装后 `robodata open` 报 404 的问题。
- **本地标准 LeRobot v2.0/v2.1 与 0 相机 v3.0 兼容（P0-2 / P1-1）**：Studio 路径自动启用通用 v2 读取（无需私有 `robodata_source.json` 即可直接打开任意本地 v2.0/v2.1 及其全部相机），并支持纯关节 0 相机 LeRobot v3.0 数据集的导出与重新打开闭环。
- **判据对齐与鲁棒性加固（P0-3 / P0-5 / P0-6 / P0-7）**：
  - 修复短轨迹 `signal_step_spike` 基线被尖峰拉高导致漏检的问题与 `row_count` 元数据长度核对，Studio 现已 100% 命中全部 `8/8` `known-bad` 反例集；
  - 0 帧空轨迹返回完整零初始化指标字典防止前端白屏；共享 Parquet 分片单行 `null` 不再波及同分片其他干净轨迹；全面防护 `NaN/Inf` 时间戳与可空 `frame_index` 导致的 JSON 500 崩溃和 `INT64_MIN`。
- **SSE 竞态、MCAP/HDF5 边界与前端导播台精修（P0-4 / P1-2~P1-9 / P2-1~P2-5）**：
  - `/api/studio/sessions/{id}/events` 订阅瞬间下发全量 `sync` 与终态 `episodes`，根治小数据集「深检中…」假死；每次打开/换映射分配唯一 `session_id` 并限制内存会话上限（LRU 防泄漏）；
  - 修复无统计信息 MCAP 丢 Topic、损坏 MCAP 抛 500、ROS 2 `Image` 行对齐 `step` 偏移、`JointTrajectory` 解析、HDF5/MCAP 图像帧数不匹配检测与多文件维度冲突防护；
  - 导出前预校验全部媒体文件与维度且失败自动清理半截目录，物理重编码统一整数 `export_fps` 消除非整数帧率音画漂移；修复 `CameraStage` 裁剪播停卡帧与 EOF 循环停播、0 相机占位提示、`TimelinePlot` 缺帧 X 轴安全、快速 `K/X` 串行化提交以及 `robodata open --host 0.0.0.0` 访问与缺少 `[web]` 时的友好提示。

## v1.0.0（2026-12-06）· RoboData Studio：全格式零拷贝秒开、17 项具身遥操作体检与统一 LeRobot v3.0 洗练工作台

- **全格式零拷贝原生直开与 `robodata open`**：
  - 新增 `robodata open [本地路径 | demo | --hf-repo <owner/repo>]` 命令与隔离式 `/api/studio/*` 极速引擎，彻底绕开旧版强制全量拷贝入库、逐条起 Python 子进程与整片 CPU 软解视频三大瓶颈；
  - 原生支持 **LeRobot v2.0 / v2.1 / v3.0**、**HuggingFace Hub 仓库**、**通用 HDF5**（ALOHA `episode_*.hdf5` 目录、Robomimic 多轨迹 `.hdf5`、自定义键名 `.hdf5/.h5`）与 **ROS 2 `.mcap`**（纯 Python CDR 解析，免安装系统 ROS 2）；
  - 标准结构免配置直开，陌生字段/Topic 自动弹出 **3 秒下拉映射指认卡**并持久化至非侵入缓存目录；HDF5 / `.mcap` 内嵌图像走懒加载单帧 JPEG 流（`JPEG 懒流 / RAW 懒流`）免转码预览。
- **17 项具身数据体检 + 0～100 演示质量分置顶（`RULE_VERSION = 1.0.0`）**：
  - 在原有 13 条确定性硬规则基础上新增 4 项遥操作高频软指标：**首尾静止死区识别**（`head_tail_idle`，自动给出建议裁剪区间 `[suggested_trim_in, suggested_trim_out]`）、**动作急动度/高频手抖**（`high_action_jerk`）、**夹爪反复犹豫抽搐**（`gripper_chatter`）以及**结合关节运动判定的相机黑屏/冻帧抽检**（`camera_blackout_or_freeze`）；
  - 采用两阶段渐进秒开架构（Stage 1 内存 PyArrow 直扫 `<800ms` 出首屏、切集 `<50ms` 0 白屏；Stage 2 常驻线程池 SSE 流式回填 100 条视频深检 `<6s`）。
- **全新统一 UI 套件单屏导播台（`Tailwind CSS + shadcn/ui + TanStack Query/Virtual + uPlot`）**：
  - 彻底移除旧版四页签后台表单与重型 ECharts，换装专业深浅双色单屏导播台（打包体积仅 `165 kB gzip`）；
  - 支持烂片自动置顶、多路相机 `0.5x / 1x / 2x / 4x` 同步倍速播放、60fps Canvas 波形与异常红点秒跳、低误触快捷键流（`↑/↓` 切集、`Space` 播停、`←/→` 逐帧、`[/]` 裁剪、`A` 采纳建议、`K/X` 保留/剔除、`Ctrl+Z` 撤销）、一键批量剔除 `<70 分` 与全集自动掐头去尾。
- **原目录 100% 只读与统一洗练导出标准 LeRobot v3.0**：
  - 筛片与裁剪配方独立持久化、源目录零字节修改；导出前展示**清洗前后对比战报卡（Before / After Summary）**；
  - LeRobot 源支持 **极速逻辑导出（默认 ~0.2s 硬链接零重编码）** 与 **物理瘦身导出** 双模式，HDF5 / ROS 2 `.mcap` 源一步洗练转码为标准 LeRobot v3.0（均附带 `QUALITY_REPORT.json/.md` 并通过严格 `robodata check` 校验）；同步提供 PyPI `[web]`、`[formats]`、`[all]` 依赖分层并在发版 Wheel 中内置前端静态产物。

## v0.19.1（2026-12-06）· PyPI 安装路径隔离、HF Hub 兼容修复与物理判据加固

- **PyPI 安装运行目录隔离**：新增 `IS_SOURCE_CHECKOUT` 检测；非源码安装（`pip`/`uv` 安装至 `site-packages`）时将运行目录与业务存储自动指向用户可写目录（`ROBODATA_HOME` 或 `~/.cache/robodata`）、默认报告输出指向 `./robodata-reports`，并将后台子进程 `cwd` 切至可写运行目录；`robodata doctor` 在非源码环境下将 `conversion_env` 与 `conversion_pin` 标为 `skip`。
- **HuggingFace Hub 直检与 LeRobot 兼容修复**：修复 `--hf-repo` 在 `lerobot/aloha_static_coffee`（跳过离线固定版本断言）与 `jmrog/so100_sweet_pick`（统一启用通用 v2 读取器）上的加载问题；补齐 `_list_repo_files` 递归分页、`revision`/路径 URL 编码、0 字节缓存重验、LeRobot v2 多 chunk 分片路径模板解析、`v3.0` `meta/tasks.parquet` 列优先解析，以及按已同步分片限定清单比对范围（避免 `--max-episodes` / `--skip-video` 误报未拉取分片缺失）。
- **物理信号判据加固**：修复 `signal_step_spike` 在短轨迹多毛刺场景下的参考步长盲区（排除双侧脉冲候选边后再估计基线步长，9 个公开数据集 329 条机械臂轨迹保持 0 误报）；扩展 `valid_vector_segments` 支持 0D 标量与高维张量展平并防护空维度；`signal_non_static` 改为对 `observation.state` 与 `action` 独立判定。
- **CI 输出、工作台与文档一致性**：`robodata check --output <dir> --format junit|sarif` 同步写入指定 `--output` 目录；`action.yml` 在门禁执行前提前导出 `report-dir`；修复工作台 `POST /api/runs` 独立验包 `verify_delivery` 误要求 `batch_id` 导致的 422、跨批次验包状态串扰、HDF5 上传文件残留、问题徽章样式与报告中文证据标签；清理全仓 25 处失效相对文档链接。

## v0.19.0（2026-12-06）· HuggingFace 直连抽检与真机物理信号判据

- **HuggingFace Hub 一键直检**：`robodata check --hf-repo <owner/dataset>`（支持 `--hf-revision`、`--episodes`、`--max-episodes`、`--skip-video`、`--endpoint`）自动解析固定 commit SHA 并按需拉取分片缓存至 `~/.cache/robodata/hf`；根命令新增 `-V / --version`。
- **真机物理信号层判据（`RULE_VERSION = 0.4.0`，共 13 条）**：新增 `signal_non_static`（拦截整段状态或动作死锁/空录）与 `signal_step_spike`（五点局部窗口抓单帧孤立毛刺回跳，并支持 `--max-step-delta` 绝对步长上限）；`fixtures/known-bad` 扩充至 **8/8** 反例集（新增 `frozen-joint`、`joint-step-spike`）。
- **社区真实数据集毛刺捕获**：在 9 个公开 HuggingFace LeRobot v3.0 数据集（389 条 Episode / 84,566 帧）回归中，官方集与四类机械臂集 0 误报，并在 2 个灵巧手触觉社区数据集中精准抓出 3 条单帧传感器毛刺（`0 -> -15 -> 0` / `-1 -> -25 -> -1`）。

## v0.18.0（2026-12-04）· 轻量 CLI 内核、模块化重构与公开数据集实测

- **依赖与架构解耦**：彻底移除旧版 Streamlit 入口（`app.py` / `robodata/ui_*`）与 `plotly`，将 `fastapi`/`uvicorn`/`python-multipart` 迁入 `[project.optional-dependencies].web`，CLI 核心仅保留 6 个数据与音视频基础依赖；`requires-python` 放宽至 `>=3.10,<3.13`。
- **源码模块化**：将 `robodata/business.py` 拆分为 `robodata/business/` 包（`constants` / `requests` / `validation` / `coordinator` / `__main__`），将 `frontend/src/App.tsx` 拆分为 `utils/`、`components/` 与 4 个按路由划分的 `views/`。
- **公开 LeRobot v3.0 实测**：新增 `scripts/audit_public_lerobot.py` 与 [docs/CASE_STUDY.md](docs/CASE_STUDY.md)，实测 HuggingFace `lerobot/pusht`、`lerobot/svla_so101_pickplace` 与 `lerobot/aloha_sim_transfer_cube_human`（共 306 条 episode / 57,589 帧，纯表检查 11.48 s、含全量视频解码 36.72 s，306/306 通过）。
- **文档与仓库瘦身**：清理跨仓库残留素材与 30 余份历史审计/阶段文档，改为英文优先 `README.md` + `README.zh-CN.md`。

## v0.17.0（2026-11-22 发布）· 交付门禁与可安装性

**让「别人也能用」：一行 Action 接进别人的仓库，一条命令装成 CLI。**

- **GitHub Action**：新增根目录 `action.yml`，一行 `uses` 即可对指定数据目录跑质检，退出码非零拦下流水线；报告写到 `robodata-report/`。新增 `action-self-test.yml` 用已知坏样本验证「该红就红」。
- **命令行安装**：README 增加 `uv tool install "robodata-workbench @ git+..."`，不经过 PyPI。
- **doctor 修复**：非源码安装时版本链检查改为 `skip`，不再误报失败。
- **转换校验**：`conversion.py` 的 174/9/3 提取为 `LEGACY_VERIFY_*`，失败信息说明旧入口适用 demo_0-2，扩容走业务链。
- **文档**：README 首屏改为 30 秒自验；CI_INTEGRATION 补 Action 用法；新增 RELEASING；SOP 启动入口改 8765，旧版 Streamlit 标为「仅作对照」。
- **实测**：本机 371 passed / 19 skipped；acceptance 带 `run_full=true` 四 job 全 success；Action 自测 success；命令行安装后 `doctor` 返回 `ok: true`。
- 版本链统一到 0.17.0。

## v0.16.1（2026-11-20 发布）· 队列可见：运行诊断页直接看任务、取消与重试

**补上 v0.16.0 队列的操作界面，不改后端契约。**

- **任务队列面板**：运行诊断页显示任务编号、状态、创建时间、结果/错误；运行/排队可取消，失败/取消可重试；每 5 秒刷新。
- **状态文案**：补齐 `succeeded` / `canceled`；界面仍只做查看、取消、重试，任务计划由 CLI 冻结提交。
- **实测**：前端 **27 passed**；生产构建通过；Chromium **2 passed**；Python **374 passed / 16 skipped**。
- 版本链统一到 0.16.1。

## v0.16.0（2026-11-19 发布）· 可运维：单机队列、预览级续跑、目录治理

**不扩格式，把“能跑通一次”变成“中断可恢复、任务可排队、目录可治理”。**

- **持久队列**：新增 SQLite 任务队列与独立 worker，支持租约、接管、取消、重试、幂等提交；`jobs` / `worker` CLI 与 `/api/jobs`。
- **预览续跑**：Matching Cable 预览按 Episode 编码并写 journal，重启只复用输入摘要与产物哈希都一致的单元，再用官方 `aggregate_datasets` 合并；`source_manifest` 记录复用/编码集数。
- **目录治理**：新增 `layout.py`、`status`、`gc --dry-run|--apply`、磁盘预检；GC 只删失败/中断且未被批次或登记表引用的运行目录。
- **Linux/Docker**：Python 测试改为 Ubuntu + Windows 矩阵；acceptance 新增 `linux-conversion`；Docker 增加 web + 一次性 worker，容器内验证队列可打开，但不含隔离转换环境。
- **实测**：500 帧电信 Matching Cable 经队列完整业务链 218.27 s；重复提交返回已有任务；预览续跑 2×2 夹具复用 1 集、只编码 1 集；取消任务进入 `canceled`。
- **测试**：Python 374 passed / 16 skipped。
- 版本链统一到 0.16.0。

## v0.15.0（2026-11-19 发布）· 有选择的广度：LeRobot v2.1、MCAP 检查、Train 交接

**把通用 v2.1 和 Train 交接做成真实链路；MCAP 只做检查，不假装能转换。**

- **LeRobot v2.1**：新增通用适配器，要求 `meta/episodes_stats.jsonl`；转换调用官方 `convert_dataset_v21_to_v30`；`official_verify` 全量对照源 parquet；当前只支持全量 Episode，子集明确失败。
- **MCAP 检查**：新增 `mcap` inspection-only 适配器，读取 topic/type/计数并校验可选 `robodata_mcap.json`；不推断语义、不导入、不转换。
- **Registry API**：新增只读 `/api/registry`、`/api/registry/{id}`、`/api/registry/{id}/{version}`。
- **Train 交接**：新增 `scripts/verify_train_handoff.py`，安全解包、验卡、验结论、官方加载；新增 `docs/TRAIN_HANDOFF.md`。
- **UI**：来源下拉新增 LeRobot v2.1；主布局未变。
- **实测**：v2.1 2×5 合成夹具 `process` 97.00 s，幂等重跑 0.67 s；数据卡 `lerobot-v21-demo` v1；Train 交接 `status=passed`；MCAP 合成 fixture 检查通过，无真实样本。
- **测试**：Python 359 passed / 16 skipped。
- 版本链统一到 0.15.0。

## v0.14.0（2026-11-19 发布）· 契约化：适配器、无头计划与数据卡

**不加新格式，先把“支持”做成可测试、可拒绝、可插拔的契约。**

- **Adapter Contract v1**：新增 `robodata/adapters/`，四个内置适配器迁移到探测/预检/托管复制/预览/清单契约；导入编排不再按 `kind` 分支；`adapter_id == source_kind` 有硬校验。
- **CLI**：新增 `robodata adapters list|detect|inspect`、`robodata doctor`；`import-batch --source auto` 自动探测，失败返回专用退出码与逐项原因。
- **无头计划**：`robodata process --plan` 一条命令跑完导入、质检、标注、审核、转换、验证、打包与登记；退出码区分通过/业务拒绝/无适配器/计划无效/运行失败。
- **阶段级幂等**：复用已导入批次、已批准标注、当前产物与交付 ZIP；500 帧同计划重跑 0.54 s；节点级断点续跑未做。
- **数据卡**：交付 ZIP 内新增 `dataset/dataset_card.json`，`card_digest` 可重算；新增 `registry.sqlite3` 与 `robodata registry` 命令；同 ID/版本不同内容冲突，不覆盖。
- **视频统计**：转换入口把整数批次的平方/方差计算转 float64，直方图保持整数再计算，修复 `uint8` 平方溢出导致的 `std=0`；旧包不追溯改写。
- **500 帧端到端**：`process` 209.67 s；数据卡 `telecom-matching-cable-500` v1；ZIP 26 个文件含数据卡；登记表 1 条；修复后视频 `std≈0.202`。
- **全量转换链路**：7 Episode / 11,879 帧预览 1,354.58 s，复用 `format_write` 184.75 s，`official_verify` 28.10 s；11,879 行、28 个视频，视频 `std≈0.207`。完整 7 集 `process`（打包/交付/登记）未跑。
- **测试**：Python 353 passed / 14 skipped；前端 26 passed；`verify-fixtures` 6/6；浏览器流程 2 passed。
- 版本链统一到 0.14.0。

## v0.13.0（2026-11-19 发布）· Matching Cable 编码一次

**去掉第二次视频编码，保留逐帧源数值回核和全有或全无回退。**

- **预览布局**：每个 Episode 一个数值 parquet、每路相机一个 MP4；预览显式 `finalize()` 后才生成 `reuse` 清单和哈希。
- **转换复用**：`format_write` 校验复用清单并复制预览视频，重写数值 parquet、任务索引、`meta/episodes`、统计和 `info.json`；不再第二次编码。
- **源数值回核**：逐帧重读已选源 HDF5，与预览 parquet 对照；`format_write` 记录 `source_numeric_consistency_rechecked=true`，`official_verify` 仍为 `false`（范围不同）。
- **全有或全无回退**：预览不兼容、视频哈希/帧数/分辨率/统计异常或数量不完整时，整批回退重编码并记录 `fallback_reason`，不混合来源。
- **子集重编号**：支持从预览中选子集并重写 `index`、`episode_index`、`task_index` 和统计。
- **500 帧 A/B**：预览 60.79 s；复用 `format_write` 18.28 s；强制重编码 58.71 s；数值逐列相等，4 路视频 SHA-256 逐字节相等。
- **全量 7 集 / 11,879 帧**：预览 1,338.44 s；复用 `format_write` 206.46 s；干净重编码 1,072.68 s；复用约为重编码的 19.2%。复用输出 `official_verify` 28.51 s、`output_quality` 73.09 s（77/77 覆盖、0 issue）、`archive_verify` 27.89 s；11,879 行数值逐列相等，28/28 个视频 SHA-256 相同。
- **测试**：`scripts/verify_matching_optional.py` 增加复用、子集重编号、篡改视频回退和 archive verify；Python 全量 328 passed / 14 skipped。
- 版本链统一到 0.13.0。

## v0.12.1（2026-11-19 发布）· 大样本编码提速与超时校准

**不改变字段语义，只让 10 GB 量级的 Matching Cable 数据跑得完。**

- **默认编码线程**：四路相机每路编码器线程数改为 `max(1, min(4, CPU//4))`，给解码和 I/O 留余量；本机 500 帧预览 75.73 s → 64.74 s（约 15%）。
- **可选硬件编码**：新增 `ROBODATA_MATCHING_VCODEC`，本机 `h264_nvenc` 500 帧 63.59 s，仅比 4 线程 x264 快约 2%；没有 NVENC 的机器保持 `h264`。
- **超时校准**：`format_write` 30→60 分钟，`official_verify` 20→30 分钟，`output_quality` 20→40 分钟，打包/验包 30→60 分钟，`file_validation` 10→20 分钟，`matching_validation`/`field_mapping` 20→30 分钟。
- **真实数据基线**：电信 7 Episode / 11,879 帧 / 10.04 GB 结构兼容；2 Episode × 2 帧完整业务链与 500 帧格式写入/官方加载通过。
- 版本链统一到 0.12.1。

## v0.12.0（2026-11-19 发布）· Matching Cable 缺失流可见

**不要求数据完整才配进流程。** 在 PR #2 的 Matching Cable 适配器上，把缺失相机、深度和可选字段改成逐条可见的来源事实，并补合成回归。

- **可选流**：`camera_0..3` 可缺，至少 1 路 RGB；深度 `camera_1..2`、`puppet/eef`、`master/eef`、`puppet/joint_effort`、`puppet/6f` 均可缺。缺失写入 `missing_cameras`、`missing_depth_source_cameras`、`optional_fields`，不补造、不阻断。
- **触觉**：适配器不读取触觉字段，固定记录 `tactile.status=not_provided`；存在也不进入交付。
- **时间与完整性**：50 ± 10 ms 硬校验；源帧数必须与预览完全相等；清单含 `sha256` 时重新计算哈希；候选集拒绝重复索引。
- **验证语义**：官方验证字段改为 `output_loader_consistency_checked`，同时明确 `source_numeric_consistency_rechecked=false`；业务门禁同步，不再把输出加载检查冒充源数值重核。
- **合成回归**：新增 `scripts/verify_matching_optional.py`，2 Episode × 2 帧、只有一路 RGB、无深度/触觉/可选字段，预览 + 六阶段通过；`acceptance.yml` 的 `full-windows` 增加该步骤。
- **界面**：来源锁定面板显示已写入相机、缺失相机、缺失深度和触觉状态。
- **文档**：新增 `docs/REPRODUCTION.md` 五分钟复现页与外部复现 issue 模板。
- 版本链统一到 0.12.0。

## v0.11.0（2026-11-18 发布）· 可复现验收

**不加格式、不加页面。** 把固定来源的真实样本验收做成一条可重跑命令，并接入官方 DataLoader 与 Docker/Linux CI。

- **真实样本**：`robodata fetch-sample` 支持 `--episodes` 子集、`--verify-only`、`--verify-upstream`、`--endpoint`；逐文件核对上游清单哈希，写出 `source_manifest.json`。本机固定 revision 的 Episode 0–1 共 9 个文件 / 19,215,391 字节。
- **一条命令**：`scripts/verify_pipeline.py` 串联来源、导入、质检、审核、转换、输出抽帧、DataLoader、交付和独立 ZIP 验证；`--mode source|fast|full` 按需选择。
- **终态一致性**：转换失败时先把未执行节点收口为 `skipped`，再写入 `failed` 终态；轮询方不会读到「已失败但后续节点仍 pending」的中间状态，新增回归测试。
- **官方加载器**：`scripts/probe_dataloader.py` 在 `lerobot 0.4.4` + `torch 2.7.1+cpu` 下检查动作/状态 `float32 [B,6]`、图像 `float32 [B,3,480,640]`、task 文本与不打乱顺序。
- **实测**：`--mode full` 跑完 9 个阶段约 106.1 秒；2 Episode / 1,300 帧；DataLoader 读取 4 个 batch / 32 帧；ZIP 独立解包通过。
- **Docker/Linux**：新增 `Dockerfile`、`.dockerignore` 与 `acceptance.yml` 的 `source-linux`、`full-windows`、`docker-linux` 三个 job；本机无 Docker，容器结论仅来自 CI。
- **文档**：新增 [docs/DOCKER.md](docs/DOCKER.md) 容器边界说明。
- 版本链统一到 0.11.0。

## v0.10.0（2026-11-18 发布）· Evidence-grade

**只做可信度收口，不加导入格式、页面或适配器。**

- **版本链**：`pyproject.toml` 0.6.0 → 0.10.0，`config.py` 0.8.0 → 0.10.0，与 README、release 徽章、`frontend/package.json` 对齐；新增 `tests/test_version_consistency.py`，版本漂移或缺少发布说明即失败。
- **运行列表**：抽出 `_state_from_directory()`，`list_runs` 不再对每条记录重复 `resolve()` 运行根目录；300 条运行记录的 `/api/runs` 恢复到 5 秒阈值内，只读与中断派生语义不变。
- **规模证据**：`scripts/benchmark_quality.py` 支持按规模指定重复次数；新增 10 万行 ×3 与 100 万行 ×1 实测，原始 JSON 与边界见 `docs/benchmarks/2026-11-18-scale-experiment.md`。100 万行为 61.245 秒、16,328 行/秒，仅表格检查。
- **训练输入冒烟**：新增 `scripts/train_smoke.py` 与 `docs/TRAINING_SMOKE.md`；合成数据 100 步线性动作探针 MSE 0.71632246 → 0.00012241，明确不宣称策略训练效果。
- **Linux**：新增 `.github/workflows/linux-smoke.yml`，在 ubuntu-latest 跑核心 Python 检查与 `verify-fixtures`；Docker 与 Linux 桌面未验证。
- 版本链统一到 0.10.0。

## v0.9.0（2026-11-14 发布）· 上线级审计与状态回退修复

针对「提交审核后离开一小时，回来发现页面全部回退到导入阶段」的反馈，完成前后端上线级审计、复现、修复与全量回归：

- **P0 根因**：GET / SSE 读路径曾无条件调用 `business.reconcile_run`，重放质检登记会把全部任务审核打回草稿、清掉清洗确认、递增内容版本，并让已验证输出与交付包失效；前端硬编码的阶段进度因此只剩「导入」。SSE 终态未下发 `done`，浏览器 `EventSource` 无限重连，进一步放大了读路径副作用。
- **后端**：读路径改为纯只读（含 `get_run(mark_interrupted=False)` 派生视图）；恢复登记改为显式 `POST /api/runs/{id}/recover`，并对质检登记增加破坏性确认门禁；SSE 终态 `event: done` + 心跳 + 7200s 超时；`reconcile_run` 增加 `force`、状态早返回与重试硬上限；补充上传大小上限、路径脱敏、文件锁与版本校验加固。
- **前端**：`listenRun` 终态 / `done` / 错误事件自动关闭；URL 与 localStorage 会话恢复；`refresh` 竞态防护与写操作串行化；阶段进度改由 `deriveStages(batch, runs)` 推导；质检重跑与恢复质检登记均需显式确认；内容版本变更提示与草稿自动失效。
- **409 可操作兜底**：API 客户端保留 HTTP 状态码；质检重跑 / 恢复质检登记 / 修改筛选决定被后端门禁拒绝时，错误条提供「确认并重试」，先取服务器最新 `revision` 与 `content_version` 再带确认标记重发，消除重复 409 循环。
- **产物失效提示**：保存标注、提交审核、审核、确认筛选在已有当前产物时先说清「产物与交付包将变为非当前版本」，成功后不再静默。
- **归因纠正**：写成功后同步版本基准，`refresh` 的版本变更提示改为中性表述，不再把用户自己的操作报成「后台处理」。
- **测试**：新增 `tests/test_launch_audit.py`（状态持久化、负向边界、并发幂等、性能压力、SSE 生命周期、只读护栏）与 `frontend/src/progress.test.ts`、`session.test.ts`、`api.test.ts` 及扩展的 `App.test.tsx`（合计 26 项）。
- 验收：Python 全量 **289 passed, 7 skipped, 13 subtests passed**；审计套件 **43 passed**；前端 26 项单测与生产构建通过；真实 `uvicorn` 终态 SSE 8 ms 内闭环。发布为 **v0.9.0**，运行边界仍为本机单用户 loopback。

## 未发布 · 工程扩展实验（2026-11-12）

- 新增 `scripts/benchmark_quality.py` 与 `docs/benchmarks/`：对现有 `run_checks(check_video=False)` 做 1k / 5k / 10k 行合成表格吞吐测量，保存 JSON 原始结果；明确不包括 IO、视频、转换和打包，不外推生产容量。
- 新增独立 `examples/ros2_mcap/` 单 topic ROS2 MCAP 示例：用可选锁定依赖解析 `std_msgs/msg/Float64`，保留 `log_time` 纳秒语义、来源 SHA-256、重复时间与 gap 检查；不接入 Episode/API、不改主项目依赖。
- 随附的 5 条 MCAP 文件为合成 fixture，不是实机采集数据；专项测试在可选依赖安装后运行。
- 新增 `docs/demo-5min.md` 面试短讲稿与追问证据索引；README 增加规模实验、MCAP 示例和 5 分钟讲稿入口。

## v0.8.0（2026-11-12 发布）

- 两套应用界面重做为 **16:9 固定工作台**：顶栏 48px、侧栏 216px、主区自适应、检视面板 320px；具身底部时间轴 96px、基金底部口径状态条 34px。整页不再滚动，仅主区与检视面板局部滚动。
- 导航从顶栏迁入侧栏；新增右侧检视面板（当前帧、任务、逐路检查、质检与候选、来源锁定），可收起。
- 具身侧把播放／逐帧／拖动／5 个百分比书签集中到全局时间轴，统一驱动真实视频 `currentTime`；状态与动作曲线新增当前帧游标；点击相机放大，支持空格、← →、1–4、Esc 快捷键。
- 基金侧改为全宽表格（32px 行高、固定表头），10 行在 1920×1080 首屏全部可见；点行联动右侧检视，收益不可用时显示带原因的说明块。
- 新增 4 张 1920×1080 界面截图；作品集展示页增加 16:9 新界面区块并更新版本标识。
- **纯前端布局层重构**：API 契约、Python 业务实现、数据口径、验收范围与「仅本机运行」边界均未改变；面板拖拽与布局保存未实现。

## v0.7.0（2026-11-11 发布）

- 展示页新增四路相机同步时间轴：8 个时刻可拖动／播放，帧来自已验收交付包四路视频按相同帧索引解码拼接；采样参数与逐路亮度／方差核验写入 `docs/assets/timeline/manifest.json`。
- 新增真实数据图集（8 帧时间轴总览、5 条 Episode × 4 路相机抽样、质检报告聚焦图）与九个界面视角画廊；历史界面明确标注版本。
- 扩充两仓 README 介绍、30 秒读懂卡片、架构与职责说明、能力边界与面试追问速查表。
- Chromium 桌面 1280px / 移动 390px 双视口实跑通过：无坏图、无横向溢出、无脚本错误，交互全部正常。
- 业务代码与数据验收范围未变；时间轴为静态帧序列，不代表硬件同步或实时播放。

## v0.6.0（2026-11-10 发布）

- 在固定公开 ALOHA Coffee 配置中加入四路相机预览、逐相机视频质检和 LeRobot v3.0 转换／交付流程。
- 固定上游 revision 与文件清单校验；支持范围限于 ALOHA Coffee Episode 0–4，不声明未知来源兼容或硬件相机同步。
- 增加 Windows / Python 3.12 手动集成工作流；固定 ALOHA Episode 0–4 端到端转换、官方加载、质检、独立验包与源哈希复核通过。
- 增加 React + TypeScript 工作台、FastAPI 同源本地服务及 Node.js 24 锁定前端构建；旧 Streamlit 页面保留为回退入口。
- 添加工作台、episode 与相机浏览、运行诊断和交付核验视图；README 展示实际 ALOHA 四路相机静态截图与短演示，并保留独立标注的 SO-100 流程演示。
- 更新 E2E 流程、README、架构说明与启动器的 Node.js 24 检查。
- 自动验收使用脚本明确标注的模拟审核门禁，覆盖固定 ALOHA Coffee Episode 0–4 全流程。

## v0.5.0

- 在工作台打通 SO-100 的审核后最终质检、LeRobot v2.0 → v3.0 转换、输出质检、打包和独立验包。
- 只有所有阶段验证通过后才登记当前输出；失败运行保留诊断且不可作为交付下载。
- 更新版本状态、验收文档和作品展示边界。
