# RoboData

**Zero-copy embodied AI dataset doctor, visual NLE trimmer, and LeRobot v3.0 refinery for LeRobot, HDF5, and ROS 2 MCAP.**

**English** | [中文](README.zh-CN.md)

[![CI](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml/badge.svg)](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/robodata-workbench.svg)](https://pypi.org/project/robodata-workbench/)
[![Python 3.10–3.12](https://img.shields.io/badge/python-3.10--3.12-blue.svg)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Interactive Demo](https://img.shields.io/badge/demo-mahonghao1.github.io%2Frobodata-1677ff.svg)](https://mahonghao1.github.io/robodata/)

`robodata` bridges the gap between raw teleoperation capture and VLA training: open **LeRobot v2/v3**, **HuggingFace Hub**, **ALOHA/Robomimic/custom `.hdf5`**, or **ROS 2 `.mcap`** in place (zero copy, 100% read-only source), automatically float the worst demos to the top with **17 quality checks**, trim idle head/tail dead-zones with keyboard shortcuts, and export a clean **LeRobot v3.0** dataset ready for `lerobot-train` or OpenPI.

![RoboData Studio v1.3.1 real SO-101 10-second live workflow](docs/assets/studio-demo-v13.gif)

> **RoboData Studio v1.3.1** — Ships with an **offline 2.16 MB real SO-101 dual-camera robot demo** (`lerobot/svla_so101_pickplace`, Apache-2.0), native camera aspect-ratio multi-cam player (`4:3 / 16:9 / 3:4` with 1-click solo zoom & `0.5x–5x` speed), clean **4-step guided pipeline** (`Import & Align → Inspect & Clean → Task Relabel & Subtask Split → Verify & Export`) in a crisp Indigo-Slate light UI (16:9 desktop + 9:16 mobile responsive) with **1-click Pro Mode** for full uPlot waveforms & keyboard NLE shortcuts. Cross-platform verified on **Windows, macOS Apple Silicon (ARM64), and Ubuntu (desktop + headless SSH)** with `<500 ms` zero-copy Stage-1 open, **17 live quality checks & score histogram**, **safe multi-dataset merge (`robodata merge`, curing LeRobot `#5576` / `#3177` `FrameTimestampError`)**, **PyAV video fallback**, **directory browser**, **printable HTML quality report**, and **zero-crash LeRobot v3.0 export with recomputed `meta/stats.json` (`q01/q99`)**.

---

## Quickstart

Install only what you need from PyPI (the Studio web bundle is pre-built inside the wheel — no Node.js required):

```bash
# 1. Full Studio workbench + HDF5 & ROS 2 MCAP support (recommended)
pip install "robodata-workbench[all]"

# 2. Launch Studio immediately with the built-in real SO-101 dual-camera demo (offline, 2.16 MB)
robodata open demo

# 3. Open any local LeRobot v2/v3 directory, ALOHA/Robomimic .hdf5, or ROS 2 .mcap
robodata open /path/to/dataset_or_mcap

# 4. Safely merge multi-day / multi-robot LeRobot datasets without FrameTimestampError (#5576/#3177)
robodata merge ./day1_am ./day2_pm -o ./merged_v3 \
  --camera-remap 1:observation.images.cam_top=observation.images.cam_high \
  --min-frames 16 --val-ratio 0.1

# 5. Or inspect a HuggingFace dataset directly in Studio or CLI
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

### Keyboard-First Curation, Subtask Segmentation & Safe Multi-Dataset Merge

- **Navigate & Scrub**: `↑ / ↓` or `W / S` switch episodes · `Space` play/pause · `← / →` frame step · `1 / 2 / 4 / 5` speed (`0.5x–5x`)
- **Trim, Relabel & Split Subtasks**: `[` / `]` set trim in/out · `A` adopt suggested head/tail trim · **`C` split long trajectory into subtask segments at playhead** · inline & batch task relabeling · `K` keep & next · `X` drop & next · `Ctrl+Z` undo
- **Safe Multi-Dataset Merge (`robodata merge` & Studio Merge Modal)**: combines multi-day / multi-collector LeRobot v2/v3 datasets with **camera key remapping**, strict **FPS/DoF mismatch blocking**, and dual zero-drift video modes (`safe_sharded` hardlinks separate MP4 shards so heterogeneous `time_base` never collides — curing LeRobot `#5576` & `#3177`; `reencode_h264` unifies codec & resolution with integer PTS).
- **Zero-Crash Training Handoff (100% Read-Only Source)**:
  - Automatically recomputes **`meta/stats.json`** (`min/max/mean/std/q01/q99` + RGB stats) with **zero-variance `NaN` channel warnings**, **`min_frames` chunk-size protection**, optional **`train/val` split**, dual subtask export (`split_episodes` or `dense_task_index`), and post-export timestamp tolerance verification.
  - **Instant Logical Export (`~0.2s`)** or **Physical Compact / Unified HDF5 & MCAP Export** into standard **LeRobot v3.0**.

---

## Real-World Proof: Closed-Loop Policy Ablation & 9-Dataset Audit

### 1. Closed-Loop PushT Diffusion Policy Ablation ([docs/ABLATION_PUSHT.md](docs/ABLATION_PUSHT.md))

Injecting realistic teleop faults into HuggingFace `lerobot/pusht` (27.2% frozen/spike/high-jerk/blackout episodes + 70 head/tail idle dead-zones), **two clicks in RoboData Studio v1.0.1** (`drop_below_score < 80` + `adopt_all_trims`, **6.81 s**, zero ground-truth labels -> **98.1% precision / 92.9% recall / 95.4% F1**) lifted closed-loop **Visual DDIM Diffusion Policy** performance over **50 identical `gym-pusht/PushT-v0` seeds** (identical 5,000-step RTX 3060 budget):

| Training Arm | Train Ep / Frames | Success Rate (50 seeds) | Mean Max Coverage | Eval Action Jerk |
| --- | ---: | ---: | ---: | ---: |
| **Arm A — Raw Dirty Teleop** | 206 / 28,730 | 0.0% | 12.5% | 15.27 px/s² |
| **Arm B — RoboData Studio Auto-Cleaned** | 153 / 19,484 | **14.0% (+14.0 pp)** | **58.8% (+46.3 pp, 4.7×)** | **6.72 px/s² (-56%)** |
| **Arm C — Clean `lerobot/pusht` Reference** | 206 / 25,650 | 10.0% | 57.1% | 7.07 px/s² |

![PushT Closed-Loop Ablation Chart](docs/assets/ablation-pusht-chart.png)

<details>
<summary>Watch same-seed closed-loop PushT rollout comparison (Seed #1039: Arm A Dirty vs Arm B RoboData Cleaned)</summary>

![Arm A Dirty vs Arm B RoboData Cleaned Rollout](docs/assets/ablation-pusht-rollout.gif)

</details>

### 2. 9 Public HuggingFace LeRobot v3.0 Datasets 17-Check Audit ([docs/PUBLIC_STUDIO_AUDIT.md](docs/PUBLIC_STUDIO_AUDIT.md))

- **389 episodes / 84,566 frames** across 9 pinned official & community datasets: every dataset opened zero-copy in **`< 500 ms`** (Stage 1, max `478 ms`).
- **Head/Tail Idle Dead-Zone Waste**: **83/389 episodes (21.3%)** carry redundant idle frames — including **13.8% (1,650f)** in official `lerobot/svla_so101_pickplace` and **47.6%** in community `Lemon139143/so101-task001`.
- **Real-World Anomalies Surfaced**: Stage-2 deep scan flagged **3 camera freeze/blackout episodes** in `geonmin-kim/rebot-5shot-train-noaruco`, plus tactile spikes & gripper chatter in `TAPTIC` / `NOHAPTIC` xHand datasets (see also [docs/CASE_STUDY.md](docs/CASE_STUDY.md)).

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
| [docs/ABLATION_PUSHT.md](docs/ABLATION_PUSHT.md) | Closed-loop PushT Diffusion Policy cleaning ablation (RTX 3060, 50 seeds) |
| [docs/PUBLIC_STUDIO_AUDIT.md](docs/PUBLIC_STUDIO_AUDIT.md) | Studio v1.0.1 17-check audit across 9 public HuggingFace LeRobot v3.0 datasets |
| [docs/CASE_STUDY.md](docs/CASE_STUDY.md) | Hard-gate CLI HuggingFace audit report (`RULE_VERSION 0.4.0`) |
| [docs/DATA_CONTRACT.md](docs/DATA_CONTRACT.md) | `QUALITY_REPORT.json` / `QUALITY_REPORT.md` schema |
| [docs/ADAPTER_CONTRACT.md](docs/ADAPTER_CONTRACT.md) | Source adapter interface (`detect`, `preflight`, `prepare`) |
| [docs/CI_INTEGRATION.md](docs/CI_INTEGRATION.md) | Exit codes, JUnit/SARIF output, and GitHub Action |
| [docs/PROCESS_PLAN.md](docs/PROCESS_PLAN.md) | Headless `robodata process --plan` pipeline |
| [docs/TRAIN_HANDOFF.md](docs/TRAIN_HANDOFF.md) | Downstream delivery verification before training |
| [CHANGELOG.md](CHANGELOG.md) | Release history (`v0.1.0` → `v1.0.0`) |

## License

MIT — see [LICENSE](LICENSE).
