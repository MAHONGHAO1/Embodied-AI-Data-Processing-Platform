# RoboData

**面向具身智能机器人演示数据的交付前质检门禁、LeRobot 转换与本地工作台。**

[English](README.md) | **中文**

[![CI](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml/badge.svg)](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/robodata-workbench.svg)](https://pypi.org/project/robodata-workbench/)
[![Python 3.10–3.12](https://img.shields.io/badge/python-3.10--3.12-blue.svg)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![在线演示](https://img.shields.io/badge/demo-mahonghao1.github.io%2Frobodata-1677ff.svg)](https://mahonghao1.github.io/robodata/)

`robodata` 用于在训练任务浪费算力前拦截问题批次：缺路相机、时间戳跳变、重复帧、关节 `NaN`、或者损坏的 LeRobot v3.0 分片。只要任一判据不通过或覆盖不完整，门禁立即拦下批次，并给出具体的 Episode、帧号与证据字段。

![ALOHA Coffee 四路相机同步时间轴](docs/assets/aloha-timeline-sheet.jpg)

> 从通过验收的 ALOHA Coffee 交付包四路 H.264 按相同帧索引解码拼接（第 0、150、…、1050 帧；共 5,500 帧 / 50 FPS）。

---

## 快速上手（CLI 优先）

CLI 核心无任何 Web 框架依赖（仅依赖 `numpy`、`pandas`、`pyarrow`、`av`、`requests`、`pillow`；支持 Python 3.10–3.12）。

```bash
# 直接从 PyPI 安装
pip install robodata-workbench

# 或从源码使用 uv 运行（含已知坏样本回归反例集）
git clone https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform.git
cd Embodied-AI-Data-Processing-Platform
uv sync --locked
```

30 秒验证（支持一条命令直检任意 HuggingFace 公开数据集）：

```bash
# 1. 查看版本、本地环境与内置适配器
robodata --version
robodata doctor

# 2. 直接拉取并抽检任意 HuggingFace LeRobot v2.0 / v3.0 数据集（无需手写下载脚本）
robodata check --hf-repo lerobot/svla_so101_pickplace --max-episodes 5

# 3. 校验本地数据集并生成随包交付契约
robodata check --data-root <数据目录> --emit-contract ./delivery

# 4. 在源码目录下验证全部 8 个已知坏样本反例集（8/8 必须精确命中预期判据）
robodata verify-fixtures
```

CI 退出码：`0` 通过 · `2` 加载失败 · `3` 数据异常 · `4` 检查不完整（加 `--fail-on-incomplete` 时） · `1` 运行失败（`--format junit` 或 `--format sarif` 可直接输出 CI 报告）。

---

## 质检规则与 GitHub Action

每条 Episode 执行 **13 条确定性判据**（`RULE_VERSION = 0.4.0`，详细公式见 [docs/RULES.md](docs/RULES.md)）：

| 类别 | 规则 | 拦截的问题 |
| --- | --- | --- |
| **表格与时钟检查（8 条）** | `required_fields`, `row_count`, `episode_identity`, `vector_shape`, `numeric_finite`, `frame_index`, `timestamp_monotonic`, `timestamp_interval` | 缺必需列、行数与 `meta/` 不符、维度不匹配、`NaN`/`Inf`、帧号断档、时间重复或倒退、`1/fps` 间隔漂移 |
| **真机物理信号检查（2 条）** | `signal_non_static`, `signal_step_spike` | 从臂掉线/编码器卡死导致的整段静止空录、通信错包或传感器单帧孤立毛刺回跳（支持 `--max-step-delta` 绝对步长上限） |
| **视频检查（每路相机 3 条）** | `video_decode`, `video_frame_count`, `video_timestamp_mapping` | 视频损坏或缺失、解码帧数与 parquet 行数不符、PTS 与样本时间差超出 `max(1e-5, 0.5 / fps)` 秒 |

在任意仓库一行接入 GitHub Action（[docs/CI_INTEGRATION.md](docs/CI_INTEGRATION.md)）：

```yaml
- uses: MAHONGHAO1/Embodied-AI-Data-Processing-Platform@main
  with:
    data-root: datasets/my-lerobot-run
    source: so100
    format: sarif
    fail-on-incomplete: "true"
```

---

## 真实公开数据集实测（HuggingFace LeRobot v3.0）

针对三个固定 revision 的公开完整数据集做端到端扫描（共 **306 条 Episode / 57,589 帧 / 156.10 MB**；Windows 11 / Python 3.12.10）。可通过 `uv run python scripts/audit_public_lerobot.py` 一键复现，完整报告见 [docs/CASE_STUDY.md](docs/CASE_STUDY.md)。

| 数据集（固定 SHA） | Episode / 帧数 | 相机 / FPS | 纯表检查（`--skip-video`） | 含全量视频解码 | 门禁结论 |
| --- | --- | --- | --- | --- | --- |
| `lerobot/pusht` (`7628202a`) | 206 / 25,650 | 1 路 / 10 FPS | 7.99 s (3,211 fps) | 11.28 s (2,274 fps) | **206/206 通过** |
| `lerobot/svla_so101_pickplace` (`f641879e`) | 50 / 11,939 | 2 路 / 30 FPS | 1.64 s (7,289 fps) | 12.89 s (926 fps) | **50/50 通过** |
| `lerobot/aloha_sim_transfer_cube_human` (`6a43d500`) | 50 / 20,000 | 1 路 / 50 FPS | 1.85 s (10,806 fps) | 12.55 s (1,594 fps) | **50/50 通过** |

在 `--skip-video` 模式下，306 条 Episode 全部被严格标记为 `incomplete`，不会静默放行。在另外 6 个社区真实上传的 LeRobot v3.0 数据集（覆盖 4 种构型、**83 条 Episode / 26,977 帧**，合计 **9 个公开数据集 / 389 条 Episode / 84,566 帧**）上，物理判据在保持全部 329 条机械臂轨迹 0 误报的同时，精准捕获了 **3 条真实单帧触觉传感器跳变毛刺**（`0 → -15 → 0`），详情见 [docs/CASE_STUDY.md](docs/CASE_STUDY.md)。

---

## 可选本地工作台（`[web]`）

需要多相机逐帧浏览、关节信号曲线、筛选标注与交付 ZIP 核验界面时，安装 `[web]` 可选依赖并构建前端（Node.js 24 LTS）：

```bash
uv sync --locked --extra web
cd frontend && npm ci && npm run build && cd ..
uv run --locked --extra web python -m robodata.web
# 打开 http://127.0.0.1:8765
```

![RoboData 本地工作台](docs/assets/workbench-v0.12.1.png)

免安装静态时间轴演示：[mahonghao1.github.io/robodata/](https://mahonghao1.github.io/robodata/)。

---

## 文档索引

| 文档 | 内容 |
| --- | --- |
| [docs/RULES.md](docs/RULES.md) | 13 条质检规则、公式与阈值定义 |
| [docs/CASE_STUDY.md](docs/CASE_STUDY.md) | HuggingFace LeRobot v3.0 公开数据集实测报告 |
| [docs/DATA_CONTRACT.md](docs/DATA_CONTRACT.md) | `QUALITY_REPORT.json` / `QUALITY_REPORT.md` 契约格式 |
| [docs/ADAPTER_CONTRACT.md](docs/ADAPTER_CONTRACT.md) | 数据源适配器接口契约（`detect` / `preflight` / `prepare`） |
| [docs/CI_INTEGRATION.md](docs/CI_INTEGRATION.md) | 退出码、JUnit/SARIF 与 GitHub Action 集成 |
| [docs/PROCESS_PLAN.md](docs/PROCESS_PLAN.md) | `robodata process --plan` 无头流水线 |
| [docs/TRAIN_HANDOFF.md](docs/TRAIN_HANDOFF.md) | 训练前独立验包交接规范 |
| [docs/REPRODUCTION.md](docs/REPRODUCTION.md) | 离线及固定样本复现指南 |
| [docs/DOCKER.md](docs/DOCKER.md) | 本地工作台 Docker 容器说明 |
| [CHANGELOG.md](CHANGELOG.md) | 版本变更记录 |

## 范围说明

- 所有服务仅在本机运行（`[web]` 仅监听 `127.0.0.1`），原始输入数据保持只读。
- 视频时间戳检查用于核对文件级 PTS 与采样时间映射（容差 `max(1e-5, 0.5 / fps)` 秒），不代表相机硬件同步。
- 内置 LeRobot v3.0 格式转换（`tools/conversion`）需单独同步 PyTorch/LeRobot 隔离环境（`uv sync --project tools/conversion --locked`）。
