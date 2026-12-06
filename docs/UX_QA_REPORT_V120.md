# RoboData Studio v1.2.0 全按钮实机巡检、前后端报错 1:1 核验与 1000 条轨迹压测报告

> 本报告记录 **`RoboData Studio v1.2.0`** 在发布前的**零 Mock 实机端到端验收**（真实 `robodata open` 后端 + 真实打包 `_frontend_dist` + 真实 Playwright Chromium 浏览器，无任何 `page.route` 假响应）、**16 项真实故障前后端报错 1:1 逐字对照**以及 **1,000 条轨迹（100,000 帧）规模与内存压测**。

---

## 1. 零 Mock 全按钮实机巡检矩阵（30/30 通过 · 0 未捕获页面异常）

| # | 模块 | 实机操作与验证点 | 结果 |
|---|---|---|---|
| 01 | 启动 | `robodata open demo` 自动拉起并加载内置 12 条坏片集（首屏 `Episode #001`） | PASS |
| 02 | TopBar | 深浅双色主题切换（`dark → light → dark`，验证 `html.dark` 状态翻转） | PASS |
| 03 | TopBar | 右侧诊断面板收起与展开 | PASS |
| 04 | EpisodeListRail | 5 个筛选 Tab（全部 / 异常 / `<80分` / 保留 / 剔除）实时过滤 | PASS |
| 05 | EpisodeListRail | 排序切换（烂片置顶 ↔ 编号正序） | PASS |
| 06 | EpisodeListRail | 一键「剔除 `<70 分`」批量操作并更新顶部摘要 | PASS |
| 07 | EpisodeListRail | 一键「全集掐头去尾」批量采纳首尾死区裁剪 | PASS |
| 08 | RelabelModal | 空输入前端拦截提示 | PASS |
| 09 | RelabelModal | 统一设为新指令 + 查找并替换错别字（`v1 → v2`）并更新非剔除轨迹 | PASS |
| 10 | CameraStage | 逐帧步进按钮（下一帧×2 → 上一帧 = `Frame 1`） | PASS |
| 11 | CameraStage | 播放/暂停按钮 + `2x / 4x / 1x` 倍速切换 | PASS |
| 12 | CameraStage | 多路相机「独显该路相机 (Solo)」↔「恢复多路视角」 | PASS |
| 13 | CameraStage + TopBar | 「保留 (K)」按钮 + TopBar「撤销」按钮回退 | PASS |
| 14 | InspectorRail | 异常诊断红点「跳至 42f」精准跳转播放头 | PASS |
| 15 | TimelinePlot | `Action / State` 波形切换 + 设入点 `[` / 设出点 `]` 跨帧区间裁剪 | PASS |
| 16 | SubtaskBar | 「切子任务 (C)」→ 极速连续输入含空格指令（`approach red cube`）回车保存 → 清空切段 | PASS |
| 17 | ExportModal | 内置「浏览…」弹窗跳转目录 + 填写新建子目录名可视化选定导出路径 | PASS |
| 18 | ExportModal | 真实「极速逻辑导出」（写出标准 v3.0 + `meta/stats.json` + 索引式 `meta/tasks.parquet`） | PASS |
| 19 | ExportModal | 真实「物理瘦身导出」（PyAV 物理重切编码 + `meta/stats.json`） | PASS |
| 20 | ExportModal | 「复制命令」与「下载 JSON 配方」按钮无报错 | PASS |
| 21 | OpenDatasetModal | 切换 `本地目录 → HuggingFace` Tab 自动清空旧报错，杜绝跨 Tab 串错 | PASS |
| 22 | DirectoryBrowser | 返回上一级目录（`↑`）+ 自动识别 `LeRobot / HDF5 / MCAP` 徽标 + 点选 `.mcap` 文件 | PASS |
| 23 | MappingModal (MCAP) | 点击「手动映射」弹出真实 ROS 2 MCAP Topic 映射卡 → 确认并渲染 `JPEG 懒流` | PASS |
| 24 | MappingModal (HDF5) | 粘贴 Windows 带双引号路径（`"C:\...\custom_hdf5_dir"`）自动去引号 → 打开 HDF5 `RAW 懒流` | PASS |
| 25 | OpenDatasetModal | 「最近打开」一键重开 `custom_robot.mcap` 并复用已保存映射缓存零弹窗直开 | PASS |
| 26 | MergeModal | 仅填 1 个源集点击预检：前端准确提示「请至少填写 2 个本地 LeRobot 数据集目录路径」 | PASS |
| 27 | MergeModal | 20 FPS vs 30 FPS 预检：严格显示「存在冲突已拦截」与帧率冲突说明 | PASS |
| 28 | MergeModal | 「增加源集」添加源 #2 + 点击「删除源 #2」图标按钮移除 | PASS |
| 29 | MergeModal | 异名相机（`cam_top → cam_high`）自动映射 + 真实「极速分片安全模式」合并 + `stats.json` | PASS |
| 30 | MergeModal | 真实「统一 H.264 重编码」（自定义 `160×120`）+ 点击「立即在 Studio 打开」无缝加载合并集 | PASS |

---

## 2. 前后端报错 1:1 真实对照表（16/16 完全一致）

| # | 真实故障场景 | HTTP 状态码 | 后端 `detail` / 前端实显文案对齐验证 |
|---|---|---|---|
| E01 | 导出到非空目录 | `422` | `导出目录非空，请指定一个新的空目录：...` — **1:1 逐字一致** |
| E02 | 导出目录与源目录重合/嵌套 | `422` | `导出目标目录不能与原始数据目录重合或嵌套，以确保原始数据 100% 只读安全` — **1:1 逐字一致** |
| E03 | 导出目标路径为普通文件 | `422` | `导出目标路径已存在且为普通文件，请指定目录路径：...` — **1:1 逐字一致** |
| E04 | 导出 `min_frames=999` 严格拦截 | `422` | `检测到 10 条保留轨迹/子任务短于最短长度保护（min_frames=999）...` — **1:1 逐字一致** |
| E05 | 打开不存在的本地路径 | `404` | `找不到路径：...` — **1:1 逐字一致** |
| E06 | 打开格式错误的 HF Repo ID | `422` | `请输入有效的 HuggingFace 数据集名（格式如 lerobot/aloha_static_coffee）` — **1:1 逐字一致** |
| E07 | 打开损坏的 `meta/info.json` | `422` | `元数据不是有效的 JSON 格式，错误位于第 1 行、第 2 列。请检查文件内容或重新获取样本。` — **1:1 逐字一致** |
| E08 | 打开无数据集文件的随机空目录 | `422` | `目录 random_empty_dir 中未识别到 meta/info.json（LeRobot）、.hdf5/.h5 或 .mcap 文件` — **1:1 逐字一致** |
| E09 | 损坏 MP4 触发 `<video onError>` → PyAV 降级帧流失败 | `422` | 前端先降级请求 `/video-frame/`，再展示后端真实错误 `PyAV 解码视频帧失败（文件可能损坏或编码异常）：file-000.mp4` — **1:1 逐字一致** |
| E10 | 合并预检时源目录不存在 | `404` | `未找到数据集目录：...` — **1:1 逐字一致** |
| E11 | 合并到非空输出目录 | `422` | `输出目录非空，请指定一个新的空目录：...` — **1:1 逐字一致** |
| E12 | `--host 0.0.0.0` 下未授权访问 `/api/studio/fs/browse` | `403` | `远程监听模式（--host 0.0.0.0）默认关闭服务端目录浏览以保护隐私。推荐改用 ssh -L 端口转发...` — **单测 + API 实测一致** |
| E13 | HuggingFace 私有/受限仓库（HTTP 401/403） | `401/403` | `数据源要求身份验证（私有/受限仓库请先配置 HF_TOKEN）（HTTP 401）。请核对仓库名、版本分支或访问权限后重试。` — **单测 + API 实测一致** |
| E14 | HuggingFace 离线/无法连接 | `503` | `无法连接数据源。请检查网络连接、代理或镜像配置（HF_ENDPOINT）后重试。` — **单测 + API 实测一致** |
| E15 | 合并 API 传入非数字 `camera_remaps` 键 | `422` | 捕获非法映射键并返回 422 校验错误（绝不 500）且零目录残留 — **单测实测一致** |
| E16 | 合并多个源相机映射到同一目标相机 | `422` | `源集 #1 (...) 中多个相机（...）同时映射到了同一个目标相机 ...，请修正 camera_remaps` — **单测实测一致** |

---

## 3. 1,000 条轨迹（100,000 帧）规模与内存压测

测试集：1,000 条 6-DoF LeRobot v3.0 轨迹（每条 100 帧，共 100,000 帧 Parquet）：

| 指标 | 实测结果 | 说明 |
|---|---|---|
| Stage-1 全集扫描 + 体检首屏耗时 | **`1.43 s`** (`1,433.5 ms`) | PyArrow 向量化读取 + 17 项规则一次性出分 |
| 进程常驻内存增量（RSS Delta） | **`+38.3 MB`** (`169.8 → 208.1 MB`) | 100,000 帧全内存零拷贝缓存仅增加 38.3 MB |
| 轨迹切换平均耗时（50 次跨集随机跳转） | **`0.12 ms`** | 远低于 50 ms 视觉无感阈值 |
| 全集 1,000 条批量改指令耗时 | **`3.9 ms`** | 原子写入 recipe.json + 实时重算对比战报 |

---

## 4. 三端跨平台适配矩阵（Windows / macOS Apple Silicon / Ubuntu Linux）

| 平台 / 场景 | 适配能力 | 验证方式 |
|---|---|---|
| **Windows 10/11** | Explorer「复制文件地址」自动去引号、盘符快捷入口、唯一临时文件原子落盘 | 本机实机 30/30 + GitHub CI `windows-latest` |
| **macOS (Apple Silicon ARM64)** | `⌘ + Z` 快捷键显示、终端拖入路径 `\ ` 空格兼容、`~` 与 `/Volumes` 快捷入口、Safari AV1 自动降级 PyAV 帧流 | GitHub CI `macos-latest` 全量 `pytest` + `verify-fixtures` |
| **Ubuntu Linux（桌面 & 远程无头 SSH GPU 服务器）** | 无头/SSH 自动跳过弹浏览器并打印 `ssh -L <port>:127.0.0.1:<port>` 命令、端口冲突自动顺延（`8765→8766…`）、`--host 0.0.0.0` 默认禁用目录浏览防隐私泄露、跨盘拷贝显式提示 | GitHub CI `ubuntu-latest` (Python 3.10/3.11/3.12 + Playwright + `linux-smoke`) + SSH/端口专项单测 |
