# 把 check 挂进 CI

`robodata check` 的退出码和两种机器可读格式，都是为流水线准备的。CLI 已发布至 PyPI（`robodata-workbench`）：基础包仅含 6 个轻量依赖（`numpy`、`pandas`、`pyarrow`、`av`、`requests`、`pillow`），即可直接检查 **LeRobot v2.0/v2.1/v3.0、ROS 1 `.bag` 与 RLDS `.tfrecord`**；若流水线还需检查 **HDF5 或 ROS 2 `.mcap`**，安装 `robodata-workbench[formats]`（仅额外增加 `h5py` 与纯 Python `mcap` 解析器，不装 Web 框架、ROS 或 TensorFlow）。

---

## 退出码

| 码 | 含义 | CI 该怎么处理 |
|---|---|---|
| `0` | 可交付：没有数据异常、没有加载失败、没有未检查项 | 放行 |
| `2` | 有加载失败（文件读不出、视频解不开） | 拦下 |
| `3` | 有数据异常（判据不通过） | 拦下 |
| `4` | 结论不完整，且加了 `--fail-on-incomplete` | 拦下 |
| `1` | 运行本身失败或中断 | 拦下，先查工具或环境 |

不加 `--fail-on-incomplete` 时，跳过视频之类的项只记在报告里、不影响退出码——这是有意的：明确选择 `--skip-video` 的人知道自己在做什么。想让「没查全」也不能混过去，就加这个参数。

## 一条命令的产物

```bash
robodata check --data-root ./data \
  --output ./robodata-report \
  --format junit \
  --emit-contract ./delivery \
  --fail-on-incomplete
```

- `--output ./robodata-report` → 输出 `quality_report.json` 与 `quality_report.html`（以及选定的 JUnit/SARIF 文件）。
- `--format junit` → 在 `--output` 目录写 `quality_junit.xml`，测试面板能逐条显示哪条判据挂了。
- `--format sarif` → 在 `--output` 目录写 `quality_sarif.sarif`，代码扫描面板用。
- `--emit-contract ./delivery` → `QUALITY_REPORT.json` + `QUALITY_REPORT.md`，第一行就是结论，随交付包走。

`--format` 一次只出一种。两个都要就跑两遍，或者从同一份 JSON 报告自己转。

## 可复制的 workflow（直接用 PyPI 轻量安装）

放在你自己的仓库 `.github/workflows/quality.yml`：

```yaml
name: dataset quality

on:
  push:
  pull_request:
  workflow_dispatch:

jobs:
  check:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4

      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"

      - name: Install RoboData CLI
        run: pip install "robodata-workbench[formats]"

      - name: Check the dataset
        id: quality
        run: |
          robodata check \
            --data-root "$GITHUB_WORKSPACE/data" \
            --output "$GITHUB_WORKSPACE/robodata-report" \
            --format junit \
            --emit-contract "$GITHUB_WORKSPACE/delivery" \
            --fail-on-incomplete

      - name: Upload the reports
        if: always()
        uses: actions/upload-artifact@v4
        with:
          name: quality-reports
          path: |
            robodata-report/
            delivery/

      - name: Publish test results
        if: always()
        uses: mikepenz/action-junit-report@v5
        with:
          report_paths: robodata-report/quality_junit.xml
          check_name: RoboData 判据
```

`check` 返回 `2` / `3` / `4` 时这一步会红，`if: always()` 保证报告和契约仍然上传——**失败时恰恰最需要看报告**。

`data/` 换成你自己的本地数据集路径（支持 LeRobot v2.0/v2.1/v3.0、HDF5、ROS 2 `.mcap`、ROS 1 `.bag`、RLDS `.tfrecord`），或者直接传 `--hf-repo <owner/dataset>` 抽检 HuggingFace 仓库。没有数据想先在源码检出下看效果，把 `--data-root` 指到仓库里的 `fixtures/known-bad/frame-gap`，会稳定返回 `3`。

## 一行引用：仓库自带的 Action

仓库根有 [action.yml](../action.yml)，别的仓库不必手写安装步骤：

```yaml
- id: gate
  uses: MAHONGHAO1/Embodied-AI-Data-Processing-Platform@main
  with:
    data-root: data/my-dataset
    format: junit
    fail-on-incomplete: "true"
```

它会检出本仓库、按 `uv.lock` 装依赖、跑 `robodata check`，退出码与上面的表一致；即使门禁拦截失败，`steps.gate.outputs.report-dir` 仍会输出报告目录绝对路径（默认 `robodata-report/`），下游可配合 `if: always()` 直接 `upload-artifact`。该 Action 当前面向 Linux runner；仓库自己的 [.github/workflows/action-self-test.yml](../.github/workflows/action-self-test.yml) 会用 `fixtures/known-bad/nan-joint` 验证「判据命中时 Action 确实会红」。

## 判据改了怎么办

报告里的 `rule_version` 和 [docs/RULES.md](RULES.md) 是配套的。规则版本变了，旧报告的结论不该被当新结论用——契约里带着 `rule_version`，下游可以据此决定要不要重跑。

想在源码检出中确认判据引擎没被改坏，跑：

```bash
robodata verify-fixtures
```

它一条命令验完全部 8 个已知坏样本反例（`8/8`），有任何一条预期判据未触发就返回非 `0`。本仓库的 CI 已经在每次 push 跑这一步。

## 当前边界

- `check` 是单机门禁命令，一次跑一个数据目录或一个 `--hf-repo` 目标。
- `--format junit` 和 `--format sarif` 单次调用二选一；两者都会同步写入 `--output` 目录。
- PyPI 安装包只包含核心质检与工作台 Python 代码；`fixtures/known-bad/` 回归样本与 `tools/conversion` 独立转换环境仅随 Git 源码检出提供。
