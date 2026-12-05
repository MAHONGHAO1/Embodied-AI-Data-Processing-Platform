# RoboData

**Pre-delivery quality gate, LeRobot converter, and local inspection workbench for robotics demonstration datasets.**

**English** | [中文](README.zh-CN.md)

[![CI](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml/badge.svg)](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/robodata-workbench.svg)](https://pypi.org/project/robodata-workbench/)
[![Python 3.10–3.12](https://img.shields.io/badge/python-3.10--3.12-blue.svg)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Interactive Demo](https://img.shields.io/badge/demo-mahonghao1.github.io%2Frobodata-1677ff.svg)](https://mahonghao1.github.io/robodata/)

`robodata` catches broken robot datasets **before** training jobs burn GPU hours: dropped camera streams, timestamp jumps, duplicate frames, NaN joints, or broken LeRobot v3.0 shards. If a check fails or coverage is incomplete, the gate stops the batch and tells you which episode, frame, and rule failed.

![ALOHA Coffee multi-camera frame timeline](docs/assets/aloha-timeline-sheet.jpg)

> Four H.264 camera streams from a verified ALOHA Coffee delivery package decoded at matching frame indices (frames 0, 150, …, 1050; 5,500 frames @ 50 FPS).

---

## Quickstart (CLI-First)

The CLI core has zero web framework dependencies (`numpy`, `pandas`, `pyarrow`, `av`, `requests`, `pillow` only; Python 3.10–3.12).

```bash
# Install from PyPI
pip install robodata-workbench

# Or run from source with uv (includes known-bad regression fixtures)
git clone https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform.git
cd Embodied-AI-Data-Processing-Platform
uv sync --locked
```

Verify in 30 seconds — including direct one-command audits against public HuggingFace datasets:

```bash
# 1. Inspect version, environment, and built-in adapters
robodata --version
robodata doctor

# 2. Gate any HuggingFace LeRobot v2.0 / v3.0 dataset directly (no manual download script)
robodata check --hf-repo lerobot/svla_so101_pickplace --max-episodes 5

# 3. Gate a local dataset and emit a delivery contract
robodata check --data-root <path-to-dataset> --emit-contract ./delivery

# 4. Run all 8 known-bad regression fixtures from a source checkout (8/8 must hit expected rules)
robodata verify-fixtures
```

CI exit codes: `0` pass · `2` load failure · `3` data anomaly · `1` runner error (add `--fail-on-incomplete` to fail when any rule is skipped, and `--format junit` or `--format sarif` for CI annotations).

---

## Quality Rules & GitHub Action

Every episode is evaluated against **13 deterministic rules** (`RULE_VERSION = 0.4.0`; full thresholds in [docs/RULES.md](docs/RULES.md)):

| Category | Rules | What It Catches |
| --- | --- | --- |
| **Tabular & Timing (8)** | `required_fields`, `row_count`, `episode_identity`, `vector_shape`, `numeric_finite`, `frame_index`, `timestamp_monotonic`, `timestamp_interval` | Missing columns, length mismatch vs `meta/`, wrong dimensions, `NaN`/`Inf`, index gaps, duplicate/backward timestamps, `1/fps` interval drift |
| **Physical Signals (2)** | `signal_non_static`, `signal_step_spike` | Frozen encoder / dead-teleop empty recordings, single-frame bus/sensor glitch impulses (`--max-step-delta` for explicit step caps) |
| **Video (3 / camera)** | `video_decode`, `video_frame_count`, `video_timestamp_mapping` | Corrupt/missing MP4s, frame-count mismatch vs parquet rows, PTS-to-timestamp drift beyond `max(1e-5, 0.5 / fps)` s |

Drop the composite Action directly into any repository ([docs/CI_INTEGRATION.md](docs/CI_INTEGRATION.md)):

```yaml
- uses: MAHONGHAO1/Embodied-AI-Data-Processing-Platform@main
  with:
    data-root: datasets/my-lerobot-run
    source: so100
    format: sarif
    fail-on-incomplete: "true"
```

---

## Real-World Audit (HuggingFace LeRobot v3.0)

Measured end-to-end against three pinned full-scale public datasets (**306 episodes / 57,589 frames / 156.10 MB**; Python 3.12.10 on Windows 11). Reproducible via `uv run python scripts/audit_public_lerobot.py` — details in [docs/CASE_STUDY.md](docs/CASE_STUDY.md).

| Dataset (pinned SHA) | Episodes / Frames | Cameras / FPS | Tabular (`--skip-video`) | Full Video Decode | Gate Verdict |
| --- | --- | --- | --- | --- | --- |
| `lerobot/pusht` (`7628202a`) | 206 / 25,650 | 1 cam / 10 FPS | 7.99 s (3,211 fps) | 11.28 s (2,274 fps) | **206/206 passed** |
| `lerobot/svla_so101_pickplace` (`f641879e`) | 50 / 11,939 | 2 cams / 30 FPS | 1.64 s (7,289 fps) | 12.89 s (926 fps) | **50/50 passed** |
| `lerobot/aloha_sim_transfer_cube_human` (`6a43d500`) | 50 / 20,000 | 1 cam / 50 FPS | 1.85 s (10,806 fps) | 12.55 s (1,594 fps) | **50/50 passed** |

In `--skip-video` mode, all 306 episodes are explicitly marked `incomplete` rather than falsely passed. Across 6 additional community-uploaded LeRobot v3.0 datasets spanning 4 robot embodiments (**83 episodes / 26,977 frames**; **9 datasets / 389 episodes / 84,566 frames** combined), `signal_step_spike` caught **3 genuine single-frame hardware tactile sensor glitches** (`0 → -15 → 0`) while maintaining zero false positives on all 329 arm episodes — details in [docs/CASE_STUDY.md](docs/CASE_STUDY.md).

---

## Optional Local Workbench (`[web]`)

Need visual multi-camera frame scrubbing, state/action plots, curation, and delivery ZIP verification? Install the `[web]` extra and build the React UI (Node.js 24 LTS):

```bash
uv sync --locked --extra web
cd frontend && npm ci && npm run build && cd ..
uv run --locked --extra web python -m robodata.web
# Open http://127.0.0.1:8765
```

![RoboData local workbench](docs/assets/workbench-v0.12.1.png)

No-install static preview & timeline: [mahonghao1.github.io/robodata/](https://mahonghao1.github.io/robodata/).

---

## Documentation

| Document | Topic |
| --- | --- |
| [docs/RULES.md](docs/RULES.md) | 11 quality rules, exact formulas, and tolerances |
| [docs/CASE_STUDY.md](docs/CASE_STUDY.md) | Real-world HuggingFace LeRobot v3.0 audit report |
| [docs/DATA_CONTRACT.md](docs/DATA_CONTRACT.md) | `QUALITY_REPORT.json` / `QUALITY_REPORT.md` schema |
| [docs/ADAPTER_CONTRACT.md](docs/ADAPTER_CONTRACT.md) | Source adapter interface (`detect`, `preflight`, `prepare`) |
| [docs/CI_INTEGRATION.md](docs/CI_INTEGRATION.md) | Exit codes, JUnit/SARIF output, and GitHub Action |
| [docs/PROCESS_PLAN.md](docs/PROCESS_PLAN.md) | Headless `robodata process --plan` pipeline |
| [docs/TRAIN_HANDOFF.md](docs/TRAIN_HANDOFF.md) | Downstream delivery verification before training |
| [docs/REPRODUCTION.md](docs/REPRODUCTION.md) | Offline & pinned-sample reproduction guide |
| [docs/DOCKER.md](docs/DOCKER.md) | Container image for the local workbench |
| [CHANGELOG.md](CHANGELOG.md) | Release history |

## Scope

- Runs locally (`127.0.0.1` only for `[web]`); raw input datasets are treated as read-only.
- Video timestamp checks verify file-level PTS correspondence (`max(1e-5, 0.5 / fps)` s tolerance) and do not claim camera hardware sync.
- Built-in LeRobot v3.0 conversion (`tools/conversion`) requires a separate PyTorch/LeRobot environment (`uv sync --project tools/conversion --locked`).
