# RoboData

**Zero-copy embodied AI dataset doctor, visual NLE trimmer, and LeRobot v3.0 refinery for LeRobot, HDF5, and ROS 2 MCAP.**

**English** | [中文](README.zh-CN.md)

[![CI](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml/badge.svg)](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/robodata-workbench.svg)](https://pypi.org/project/robodata-workbench/)
[![Python 3.10–3.12](https://img.shields.io/badge/python-3.10--3.12-blue.svg)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Interactive Demo](https://img.shields.io/badge/demo-mahonghao1.github.io%2Frobodata-1677ff.svg)](https://mahonghao1.github.io/robodata/)

`robodata` bridges the gap between raw teleoperation capture and VLA training: open **LeRobot v2/v3**, **HuggingFace Hub**, **ALOHA/Robomimic/custom `.hdf5`**, or **ROS 2 `.mcap`** in place (zero copy, 100% read-only source), automatically float the worst demos to the top with **17 quality checks**, trim idle head/tail dead-zones with keyboard shortcuts, and export a clean **LeRobot v3.0** dataset ready for `lerobot-train` or OpenPI.

![RoboData Studio v1.0 single-screen NLE workbench](docs/assets/studio-v1.0.0.png)

> **RoboData Studio v1.0** — Built with `Tailwind CSS + shadcn/ui + TanStack Query/Virtual + uPlot`: `<800 ms` zero-copy Stage-1 open on 100 episodes, `<50 ms` zero-flash episode switching, background SSE video deep scan, 60fps synchronized multi-camera + joint telemetry scrubbing, and 1-click Before/After LeRobot v3.0 export.

---

## Quickstart

Install only what you need from PyPI (the Studio web bundle is pre-built inside the wheel — no Node.js required):

```bash
# 1. Full Studio workbench + HDF5 & ROS 2 MCAP support (recommended)
pip install "robodata-workbench[all]"

# 2. Launch Studio immediately with the built-in 12-episode bad-demo showcase
robodata open demo

# 3. Open any local LeRobot v2/v3 directory, ALOHA/Robomimic .hdf5, or ROS 2 .mcap
robodata open /path/to/dataset_or_mcap

# 4. Or inspect a HuggingFace dataset directly in Studio or CLI
robodata open --hf-repo lerobot/aloha_static_coffee
robodata check --hf-repo lerobot/svla_so101_pickplace --max-episodes 5
```

Minimal dependency tiers:
- `pip install robodata-workbench` — lightweight CLI quality gate only (`numpy`, `pandas`, `pyarrow`, `av`, `requests`, `pillow`)
- `pip install "robodata-workbench[web]"` — CLI + RoboData Studio web workbench
- `pip install "robodata-workbench[formats]"` — adds pure-Python `h5py` + `mcap` + `mcap-ros2-support` (no system ROS 2 required)
- `pip install "robodata-workbench[all]"` — everything included

CI exit codes for `robodata check`: `0` pass · `2` load failure · `3` data anomaly · `4` incomplete check (with `--fail-on-incomplete`) · `1` runner error (`--format junit` or `--format sarif`).

---

## 17 Quality Checks & Teleoperation Scoring (`RULE_VERSION = 1.0.0`)

Every episode receives a deterministic **0–100 quality score** (bad episodes auto-sorted to the top) combining **13 hard integrity rules** ([docs/RULES.md](docs/RULES.md)) and **4 teleoperation quality detectors**:

| Category | Rules | What It Catches |
| --- | --- | --- |
| **Tabular & Timing (8)** | `required_fields`, `row_count`, `episode_identity`, `vector_shape`, `numeric_finite`, `frame_index`, `timestamp_monotonic`, `timestamp_interval` | Missing columns, length mismatch vs `meta/`, wrong dimensions, `NaN`/`Inf`, index gaps, backward/duplicate timestamps, `1/fps` interval drift |
| **Physical Signals (2)** | `signal_non_static`, `signal_step_spike` | Frozen encoder / dead-teleop empty recordings, single-frame tactile/joint glitch impulses (`--max-step-delta` optional cap) |
| **Video Integrity (3 / cam)** | `video_decode`, `video_frame_count`, `video_timestamp_mapping` | Corrupt/missing MP4s, frame-count mismatch vs Parquet rows, PTS drift beyond `max(1e-5, 0.5 / fps)` s |
| **Teleop Quality & Auto-Trim (4)** | `head_tail_idle`, `high_action_jerk`, `gripper_chatter`, `camera_blackout_or_freeze` | Leading/trailing idle dead-zones (auto-suggests `[trim_in, trim_out]`), high-frequency hand tremor/jerk, rapid gripper hesitation, motion-correlated camera blackout or USB freeze |

### Keyboard-First Curation & Non-Destructive Export

- **Navigate & Scrub**: `↑ / ↓` or `W / S` switch episodes · `Space` play/pause · `← / →` frame step · `1 / 2 / 4` speed (`0.5x–4x`)
- **Trim & Decide**: `[` / `]` set trim in/out · `A` adopt suggested head/tail trim · `K` keep & next · `X` drop & next · `Ctrl+Z` undo
- **100% Read-Only Source + Dual-Mode Export**:
  - **Instant Logical Export (`~0.2s`)**: hardlinks source LeRobot MP4 shards, tightens v3.0 `[from_timestamp, to_timestamp)` windows, rewrites clean Parquet — zero re-encoding loss.
  - **Physical Compact / Unified Format Export**: re-encodes kept & trimmed frames (from LeRobot, HDF5, or ROS 2 `.mcap`) into a clean, self-contained **LeRobot v3.0** dataset with `QUALITY_REPORT.json/.md` and copyable `lerobot-edit-dataset` command.

---

## Real-World Audit & Benchmarks

- **Studio Engine Benchmark (100-episode LeRobot v3.0, Windows 11 / Python 3.12)**: Stage-1 zero-copy open **`< 800 ms`**, cached episode switch **`< 50 ms`**, 100-episode Stage-2 multi-thread SSE video deep scan **`< 6 s`**.
- **Public HuggingFace LeRobot v3.0 Audit** (**9 datasets / 389 episodes / 84,566 frames**; [docs/CASE_STUDY.md](docs/CASE_STUDY.md)): 306/306 official episodes passed cleanly; `signal_step_spike` caught **3 genuine single-frame hardware tactile glitches** (`0 → -15 → 0`) in community xHand datasets with **0 false positives** across all 329 arm episodes.

Drop the composite GitHub Action into any repository ([docs/CI_INTEGRATION.md](docs/CI_INTEGRATION.md)):

```yaml
- uses: MAHONGHAO1/Embodied-AI-Data-Processing-Platform@main
  with:
    data-root: datasets/my-lerobot-run
    source: so100
    format: sarif
    fail-on-incomplete: "true"
```

---

## Documentation

| Document | Topic |
| --- | --- |
| [spec.md](spec.md) | RoboData v1.0 Studio product & architecture specification |
| [docs/RULES.md](docs/RULES.md) | Deterministic quality rules, exact formulas, and tolerances |
| [docs/CASE_STUDY.md](docs/CASE_STUDY.md) | Real-world HuggingFace LeRobot v3.0 audit report |
| [docs/DATA_CONTRACT.md](docs/DATA_CONTRACT.md) | `QUALITY_REPORT.json` / `QUALITY_REPORT.md` schema |
| [docs/ADAPTER_CONTRACT.md](docs/ADAPTER_CONTRACT.md) | Source adapter interface (`detect`, `preflight`, `prepare`) |
| [docs/CI_INTEGRATION.md](docs/CI_INTEGRATION.md) | Exit codes, JUnit/SARIF output, and GitHub Action |
| [docs/PROCESS_PLAN.md](docs/PROCESS_PLAN.md) | Headless `robodata process --plan` pipeline |
| [docs/TRAIN_HANDOFF.md](docs/TRAIN_HANDOFF.md) | Downstream delivery verification before training |
| [CHANGELOG.md](CHANGELOG.md) | Release history (`v0.1.0` → `v1.0.0`) |

## License

MIT — see [LICENSE](LICENSE).
