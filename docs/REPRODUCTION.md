# 五分钟复现（外部验证用）

这份页面只有一个目标：让第一次接触本仓库的工程师，在**不装 Docker、不下载大数据集**的前提下，用几分钟验证 `robodata`（`v2.4.1`）能否在自己的环境跑通。复现结果可通过 GitHub Issues 的「独立复现报告」模板提交；失败同样有价值。

## 先决条件

- Python `3.10–3.12`
- [uv](https://docs.astral.sh/uv/)
- Node.js `>=20`（仅在修改前端源码并重新构建 `frontend/dist` 时需要；直接跑内置工作台不需要）

## Tier 1 · 离线验证（约 2 分钟，无需外网下载样本）

```bash
git clone https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform.git
cd Embodied-AI-Data-Processing-Platform
uv sync --locked --extra all
uv run --locked --extra all robodata verify-fixtures
uv run --locked --extra all python -m pytest tests/test_version_consistency.py -q
uv run --locked --extra all python scripts/bench_v220_qc_accuracy.py
```

期望结果：

- `verify-fixtures` 输出 `8/8`，8 个已知坏样本全部命中各自 `EXPECTED.md` 声明的判据；
- `test_version_consistency.py` 通过版本链与可选依赖一致性校验（仅跳过需设置 `CHECK_RELEASE_TAG=1` 的发版 tag 检查）；
- `bench_v220_qc_accuracy.py` 在约 10–15 秒内完成 6 类注入故障检出率（`F1 = 1.0`）与真实机器人样本审计并打印 JSON 摘要。

如果失败，请记录操作系统、Python / `uv` 版本、完整命令和原始报错文本。

## Tier 2 · 固定真实 SO-100 样本（约 3–5 分钟，下载约 19.2 MB）

```bash
uv run --locked --extra all robodata fetch-sample --episodes 0-1 --data-root work/samples/so100-e0-1
uv run --locked --extra all robodata check --data-root work/samples/so100-e0-1 --output work/acceptance
```

期望结果：

- 样本来自固定 revision `54141acb0bd6bcb868e34b4eb328f26481d333b2` 的完整 Episode `0` 和 `1`（9 个文件 / `19,215,391` 字节，逐文件大小与 SHA-256 校验通过）；
- `robodata check` 退出码为 `0`，在 `work/acceptance/` 下写出 `quality_report.json` 与 `quality_report.html`（2 条 Episode / 1,300 帧全部通过）。

`huggingface.co` 直连受限时，可只切换传输镜像端点：

```bash
uv run --locked --extra all robodata fetch-sample --episodes 0-1 \
  --data-root work/samples/so100-e0-1 --endpoint https://hf-mirror.com
```

`--endpoint` 只改变下载传输路径；固定 revision 与清单 SHA-256 校验保持不变。镜像偶发 429 时等待后重试，不要改成未固定的分支。

## Tier 3 · 本地可视化工作台（约 30 秒，内置真机 SO-101 样本）

```bash
uv run --locked --extra all robodata open demo
```

期望结果：

- 本地服务在 `http://127.0.0.1:8765` 启动（端口被占用时自动顺延），无需 Node.js 即可直接打开内置 SO-101 真机双机位演示集；
- 页面可正常完成多机位回放、>6-DoF 关节通道分页波形查看、一键去毛刺/裁死区/对齐滞后及配方导出。
- 若你是从源码修改前端界面，再在 `frontend/` 下运行 `npm ci && npm run build` 即可更新静态资源。

公开数据集实测基线详见 [CASE_STUDY.md](CASE_STUDY.md)、[QC_BENCHMARK.md](QC_BENCHMARK.md) 与 [BENCHMARKS_CLOUD.md](BENCHMARKS_CLOUD.md)。

## 提交复现反馈时请记录的事实

1. 操作系统、Python / `uv` 版本（若重新构建了前端，附 Node.js 版本）；
2. 执行的路径（Tier 1 / Tier 2 / Tier 3）；
3. 通过还是失败；失败请贴完整 traceback，不要只贴一句话摘要；
4. 实测耗时；
5. 网络环境（直连 `huggingface.co`、镜像或代理）。

无需真实姓名或机构信息，直接在仓库 GitHub Issues 选择「独立复现报告」模板提交即可。
