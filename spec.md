# RoboData v1.0（具身数据极速体检与洗片剪辑台）方案说明

## 一句话
为具身智能 / VLA 算法工程师与开源社区打造一款**零拷贝秒开全格式机器人数采文件（LeRobot v2/v3、HuggingFace 在线库、通用 HDF5、ROS 2 `.mcap`）、自动把烂片置顶、支持剪映式快捷键筛片与掐头去尾裁剪，并一键洗练导出标准 LeRobot v3.0 训练集**的本地桌面级极速工作台。

---

## 范围

**做：**
1. **全格式零拷贝原生直开（Universal Zero-Copy Open）**
   - 新增 `robodata open [本地路径 | HF仓库ID]` 命令一键秒开工作台；Web 顶栏支持随时切换本地目录/文件、拉取 HuggingFace `owner/repo`（按需缓存前 N 条或全集）、以及**一键加载内置坏片演示集**（新用户 3 秒上手体验）。
   - 原生支持 **LeRobot v2.0 / v2.1 / v3.0**、**通用 HDF5**（标准 ALOHA `episode_*.hdf5` 目录、Robomimic 多轨迹单 `.hdf5`、自定义键名 `.hdf5/.h5`）与 **ROS 2 `.mcap`**（无需本机安装庞大 ROS 2 系统环境，纯 Python 解析 CDR 消息）。
   - **智能嗅探 + 3 秒字段映射指认卡**：主流目录/Topic 命名自动匹配秒开；遇到陌生 HDF5 键名或自定义 `.mcap` Topic 时，弹出极简下拉指认卡选择 `状态 (state) / 动作 (action) / 相机流 (cameras) / 时间戳基准`，确认一次后自动记忆同目录配置。
   - **免全量转码流式预览**：LeRobot MP4 走原生 HTTP `206 Partial Content (Range)` 流（精确锁定 v3.0 分片 `[from_timestamp, to_timestamp)` 起止边界）；HDF5 与 `.mcap` 内嵌图像帧走后端内存按需解码/JPEG 直出流，无需预先全盘转码成 MP4 即可拖动审片。
2. **17 项具身专属体检 + 0～100 演示质量分排序（Quality Doctor & Bad-First Ranking）**
   - 保留并向量化加速现有 13 项基础结构与物理毛刺规则（缺字段、维度、NaN/Inf、时间戳单调与间隔、死锁信号 `signal_non_static`、自适应单帧毛刺 `signal_step_spike`、视频帧数与 PTS 对齐）。
   - 新增 **4 项真机遥操作核心软指标**：
     1. **首尾静止死区识别（Head/Tail Idle Dead-Zone）**：量化起止发呆帧占比，自动算出每条轨迹的建议裁剪起止点 `[suggested_trim_in, suggested_trim_out]`；
     2. **动作平滑度 / 急动度评分（Action Jerk）**：基于高阶差分检测遥操作手抖、主从臂失步回弹与连续高频锯齿震荡；
     3. **相机黑屏与画面冻帧抽检（Camera Blackout & Freeze）**：后台稀疏关键帧采样比对亮度均值/方差与帧间差分，抓出 USB 相机假死卡帧或遮挡黑屏；
     4. **末端 / 夹爪反复犹豫抽搐检测（Gripper Chatter）**：识别短时间窗口内夹爪维度高频反复开合。
   - 汇总计算 **0～100 综合质量分**，左侧列表默认按**「硬故障 > 低质量分优先（烂片置顶）」**排序，支持按异常规则标签过滤与**按分数/规则阈值一键批量标记剔除**。
3. **统一工业级 UI 套件与剪映 / Foxglove 式单屏导播台**
   - 前端统一采用 **`Tailwind CSS` + `shadcn/ui`（Radix UI 原语）+ `TanStack Query`（切集缓存与相邻轨迹预取，彻底消除切集白屏）+ `TanStack Virtual`（千条列表虚拟滚动）+ `uPlot`（轻量 60fps Canvas 多轨波形时间轴，替换重型 ECharts）**。
   - 默认专业深色导播台主题，支持一键切换浅色主题；左（虚拟化坏片优先列表 + 批量筛选工具条）、中上（自适应多路相机同步网格 + `0.5x / 1x / 2x / 4x` 倍速播放）、中下（关节/动作多轨波形 + 异常红标点击秒跳对应视频帧 + 首尾死区阴影 + 可拖拽 `[入点, 出点]` 裁剪把手）、右（可折叠体检诊断卡与快捷键面板）单屏可调宽布局。
   - **低误触直觉快捷键流**：`↑ / ↓`（或 `W / S`）切换上下条轨迹、`Space` 播放/暂停、`← / →` 单帧步进、`1 / 2 / 4` 切换播放倍速、`[ / ]` 设裁剪入出点、`A` 一键采纳系统建议首尾裁剪、`K` 标记保留（Keep）并跳下一条、`X` 标记剔除（Drop）并跳下一条、`Ctrl/Cmd + Z` 多步撤销；同时支持「一键批量剔除 `<阈值` 烂片」与「一键批量采纳全集首尾死区裁剪」。
4. **原目录 100% 只读、清洗前后战报卡与双模式 LeRobot v3.0 导出**
   - 筛片与裁剪状态实时持久化到独立轻量配方 JSON（随时可撤销恢复，绝不改动原数据目录一字节）。
   - 导出前展示**「清洗前后对比战报卡（Before / After Summary）」**（原始/保留轨迹数、剔除坏片数、裁去发呆帧数与节省比例、平均质量分变化）。
   - 一键导出提供清晰出口：
     - **极速逻辑导出 LeRobot v3.0（LeRobot 源默认，秒级落盘）**：原 MP4 文件直接硬链接零拷贝、无损收紧 `meta/episodes` 的 `[from_timestamp, to_timestamp)` 窗口并重切 Parquet，零重编码画质损失，立刻喂给 `lerobot-train`；
     - **物理瘦身导出 LeRobot v3.0（LeRobot 源可选 / HDF5 & MCAP 源默认，带 SSE 进度条）**：物理重切重编码标准 MP4 分片与归零时间戳 Parquet，真正回收被裁废帧与坏片占用的磁盘空间，并附带 `QUALITY_REPORT.json/.md`；
     - **一键复制官方 `lerobot-edit-dataset` 命令与 JSON 清洗清单**。
5. **两阶段渐进秒开与后端隔离并发引擎（`/api/studio/*`）**
   - 新增独立轻量后端包 `robodata/studio/` 与 `/api/studio/*` 极速接口，新前端 100% 走 `/api/studio/*`；现有 `robodata_business` 路由与历史 330 条测试暂时保留兼容不破坏，避免重构爆炸。
   - 彻底绕开旧路径的三大性能死穴（全盘复制导入、每条轨迹新起 Python 子进程、读相机头先算全文件 SHA-256 并 CPU 软解整片像素）。
   - **第一阶段（首屏秒开）**：内存 `PyArrow` 向量化直扫表格 + 容器流头秒读，毫秒级渲染界面、波形、毛刺与首尾裁剪建议；
   - **第二阶段（后台流式深检）**：进程内常驻线程池并行执行 `PyAV` 仅拆包（`demux` 不解像素）PTS 对齐 + 稀疏关键帧黑屏/冻帧抽检，通过 **SSE（Server-Sent Events）** 实时逐条推送进度与更新评分。
6. **PyPI 轻量依赖分层与 CLI 100% 向后兼容**
   - 保持 `robodata-workbench` 核心包轻量（仅 LeRobot 依赖），依赖分层为：`[web]`（工作台 FastAPI/Uvicorn）、`[formats]`（`h5py`、`mcap`、`mcap-ros2-support`）、`[all]`（全部功能）。打开 `.hdf5 / .mcap` 时若未装 `[formats]`，返回清晰引导与一键复制安装命令，不报 500。
   - 已发布 PyPI 的 `robodata check`（含 `--hf-repo`、`--format junit|sarif`）、`verify-fixtures`、`convert`、`doctor` 100% 保持兼容。

**不做：**
- **不做强制复制入库**：打开本地数据不再复制文件到 `work/business/`，也不再阻塞计算数十 GB 视频的全量 SHA-256。
- **不做多级人工审批状态机**：Web 端彻底砍掉「草稿 → 提交审核 → 领导审批通过 / 驳回」流程及逐条文本填表表单。
- **不做后台队列页与交付单签收页**：Web 端移除旧版四页签（`数据概览 / 轨迹标注 / 运行诊断 / 成果交付`）、SQLite `Jobs/Worker` 监控页、以及 `Registry / ZIP 交付包上传核验` 界面。
- **不做原地覆盖清理**：绝不直接删除或覆写用户源目录内的原始文件。
- **不做重型云端多租户权限系统或 3D URDF 仿真引擎**：聚焦本地单机「多视角视频 + 物理时序体检 + 筛片剪辑 + LeRobot v3.0 洗练导出」黄金闭环。

---

## 分阶段交付路线（Milestones）

- **Phase 1｜极速核心引擎 + 全新单屏工作台 + LeRobot / HF 闭环（首期交付核心）**
  - `robodata/studio/` 零拷贝内存引擎 + 4 项遥操作新指标与 0～100 质量分 + 两阶段渐进 SSE 深检 + `robodata open` 命令；
  - `frontend/` 全量升级为 `Tailwind CSS + shadcn/ui + TanStack Query/Virtual + uPlot` 深浅双色单屏导播台（多路相机倍速同步、波形红点跳转、直觉快捷键、批量筛选/裁剪、清洗前后战报卡）；
  - LeRobot v2/v3 极速逻辑导出与物理瘦身导出 + `lerobot-edit-dataset` 命令复制；
  - 跑通全部后端单测、前端 Vitest 与性能基准。
- **Phase 2｜通用 HDF5 + ROS 2 `.mcap` 原生直开与统一转 LeRobot v3.0**
  - 新增 `[formats]` 可选依赖组与通用 `Universal Source Adapter`（ALOHA `episode_*.hdf5`、Robomimic `.hdf5`、自定义 HDF5、ROS 2 `.mcap` 纯 Python CDR 解码）；
  - 前端接入「3 秒字段映射指认卡」与同目录自动记忆；
  - 后端实现 HDF5/MCAP 懒加载按帧 JPEG 预览流，并打通「审片裁剪 → 统一导出标准 LeRobot v3.0」闭环。
- **Phase 3｜`v1.0.0` 工程封版与对外发布**
  - 性能硬指标压测验收（`<800ms` / `<50ms` / `<6s`）与 Playwright 全链路键盘交互 E2E；
  - 更新 `pyproject.toml`（`v1.0.0` + extras）、`README.md`、PyPI 发版与个人主页展示。

---

## 关键决策

| 决策 | 选择 | 理由 | 备选 |
|---|---|---|---|
| **核心产品定位** | 极速「具身数据集体检 + 可视化筛片裁剪工作台」 | 直击 LeRobot 社区与中小具身团队「采完数据到开训 VLA 之间无好用洗片工具」的高频刚需，避开与大厂卷重型企业云中台 | 外包批次审批交付平台；纯命令行无 UI 库 |
| **旧版裁撤与后端隔离** | Web 端彻底重做单屏工作台并独走 `/api/studio/*`；旧 `robodata_business` 路由先保留不破坏 330 条旧测试 | 界面彻底零包袱，同时避免开工时一口气炸掉上百个历史测试拖垮进度 | 新老四页签并存；开工即物理删光旧后端 |
| **输入数据源范围** | Phase 1 打透 LeRobot v2/v3 + HF + 内置 Demo；Phase 2 接入通用 HDF5 + ROS 2 `.mcap` 原生直开 | 分阶段控风险，最终打通「任意真机原格式直开 → 洗完统一转 LeRobot v3.0」护城河 | 一次大爆炸全做完才验收；只做 LeRobot |
| **异构字段与预览策略** | 主流结构自动嗅探 + 陌生字段弹「3 秒下拉指认卡」+ 内存懒加载流式出图 | 兼顾零配置秒开体验与不同本体命名严谨对齐，避免预转码整包 MP4 的漫长等待 | 强制手写 JSON 配置文件；打开前全量转码 MP4 |
| **保存与双模式导出** | 原目录 100% 只读 + 实时配方 + LeRobot 源默认「0.2s 硬链接逻辑窗口导出」/ 可选「物理重编码瘦身导出」+ 战报卡 | 充分利用 LeRobot v3.0 共享分片 `[from_timestamp, to_timestamp)` 特性实现秒级无损导出，同时满足缩减磁盘与异构转码需求 | 所有裁剪强制全量重编码；原地覆盖删改 |
| **依赖分层** | 核心默认仅 LeRobot；可选分组 `[web]`、`[formats]`、`[all]` | 保护只用 `robodata check` 跑 CI 的轻量用户不被迫安装 `h5py` 等 C 扩展 | 全部塞入默认 `dependencies` |
| **统一 UI 与键位** | `Tailwind + shadcn/ui + TanStack Query/Virtual + uPlot`；`↑/↓` 切集、`K` 保留、`X` 剔除、`1/2/4` 倍速、`[/]` 裁剪 | 工业级工具质感、60fps 跟手拖动、键位直觉零记忆冲突 | 手写 CSS + ECharts；Ant Design；`J/K` 切集 |
| **后端低延迟架构** | 两阶段渐进秒开（PyArrow 内存直扫 `<800ms` 首屏）+ 常驻线程池 SSE 流式回填视频深检 | 彻底根治逐条起 Python 子进程和全片软解视频的卡顿顽疾，兼顾秒开与深度体检 | 同步阻塞跑完全部视频检查再进界面 |

---

## 验收标准

- [ ] **首屏秒开延迟**：在本地包含 100 条轨迹的标准 LeRobot 数据集上，打开到工作台首屏渲染出坏片排序列表、首条轨迹波形、建议裁剪区间且可交互的时间 **< 800 ms**（零文件复制）。
- [ ] **切集瞬切无白屏**：在工作台内点击或按 `↑ / ↓` 切换轨迹（含缓存与相邻预取），波形与相机画面切换响应时间 **< 50 ms**，且 DOM 不出现清空闪白（0 blank flash）。
- [ ] **后台流式深检吞吐**：100 条本地 LeRobot 轨迹完成全量 17 项检查（含多相机容器拆包 PTS 校验与稀疏关键帧黑屏/冻帧抽检）并通过 SSE 全部回填完毕的总耗时 **< 6 s**，期间界面播放、倍速拖拽与打标操作完全不阻塞。
- [ ] **4 项新指标与反例捕获**：新增构造的 `head_tail_idle`（首尾长静止）、`high_action_jerk`（高频锯齿抖动）、`camera_blackout_or_freeze`（黑屏/冻帧）、`gripper_chatter`（夹爪反复抽搐）反例样本均被准确检出，0～100 质量分正确将异常轨迹排在正常轨迹之前，且首尾死区样本自动给出非空 `[suggested_trim_in, suggested_trim_out]`。
- [ ] **极速洗片与战报闭环**：支持单条键盘筛片/裁剪、`0.5x / 1x / 2x / 4x` 倍速播放、点击波形异常红点跳转对应视频帧、按分数阈值批量标剔除、一键批量采纳首尾裁剪，并在导出前准确展示清洗前后对比战报卡。
- [ ] **零破坏安全红线**：经历打开、剔除坏片、拖拽裁剪、撤销恢复及导出新数据集全流程后，源数据目录的文件数量、字节大小与 SHA-256 与操作前 **100% 完全一致**，且不生成任何未授权临时文件到源目录。
- [ ] **全格式直开与统一 LeRobot v3.0 导出（Phase 1 + Phase 2）**：无需手写配置文件即可直开 LeRobot v2/v3、HuggingFace 仓库、ALOHA/Robomimic `.hdf5` 与 ROS 2 `.mcap`（陌生结构弹出字段下拉指认卡）；各类源经过「整条剔除 + 首尾帧裁剪」导出后的 LeRobot v3.0 目录均能通过 `robodata check --fail-on-incomplete` 零错误校验。
- [ ] **工程质量与兼容门禁**：`ruff check .` 零报错，`robodata verify-fixtures` 全绿，既有 330 条 Python 历史测试保持通过，新增 `studio` 后端单测 + 新前端 Vitest + Playwright 端到端交互测试全部通过。

---

## 假设

1. **ROS 2 `.mcap` 免 ROS 环境纯 Python 解析**：默认通过 `[formats]` 可选组中的 `mcap` + `mcap-ros2-support` 在 Windows / macOS / Linux 下纯 Python 解码标准 `JointState`、`Float32MultiArray`、`CompressedImage`、`Image` 消息，不要求系统预装原生 ROS 2。
2. **多轨迹组织约定**：文件夹内多个独立 `.hdf5`（如 ALOHA `episode_*.hdf5`）或多个 `.mcap` 文件默认聚合为同一数据集的多条 Episode；单个包含 `/data/demo_*` 的 `.hdf5` 按内部 `demo_*` 拆分为多条 Episode；单个 `.mcap` 文件视为 1 条 Episode。
3. **相机黑屏/冻帧采样密度**：为保障 100 条数据集在 `< 6 s` 内跑完后台深检，默认每条每路相机均匀抽取 **8 个关键时间点帧** 检测纯黑与连续画面冻结，而非逐帧全解整片像素。
4. **末端/夹爪维度识别**：特征名含 `gripper` / `hand` 时精确绑定夹爪抽搐检测；未命名向量默认对最后一维检验有界双稳态开合跳变，非双稳态分布则自动跳过不误报。

---

## 未确认

1. **自定义私有 ROS 2 `.msg` 消息定义**：若某个团队的 `.mcap` 缺失内嵌 `ros2msg` schema 文本且采用完全私有非标消息类型，纯 Python 解析器无法反序列化负载，届时提示用户补充 schema 或仅展示标准 Topic。
2. **超大无索引断电 `.mcap`（> 20 GB）**：标准 `.mcap` 尾部带 Summary 索引可毫秒秒开；未封尾断电的超大无索引文件首次建内存索引可能需要数秒线性扫描。

---

## 风险与代价

1. **物理瘦身导出与 HDF5/MCAP 导出时的视频编码耗时**：LeRobot 源默认走 0.2s 硬链接逻辑窗口导出；仅当用户主动勾选「物理瘦身导出」或导出 HDF5/MCAP 源时，需要用 `PyAV` 编码 MP4（需提供 SSE 进度条并支持取消）。
2. **未压缩 `.hdf5` 大数组内存峰值**：单条未压缩 RGB 数组可达数百 MB，后端预览必须严格按单帧索引懒读（`h5py` 单帧切片），禁止整数组读入内存。
3. **前端大版本全量替换**：`frontend/` 将彻底替换为 `Tailwind + shadcn/ui + uPlot` 新架构，旧四页签视图组件与对应前端单测需要同步下线并重建完整新测试套件。
