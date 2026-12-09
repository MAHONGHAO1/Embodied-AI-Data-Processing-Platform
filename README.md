# RoboData

A local, zero-copy dataset inspector, trimmer, and LeRobot v3.0 exporter for robotics and VLA teams.

**English** | [中文](README.zh-CN.md)

[![CI](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml/badge.svg)](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/robodata-workbench.svg)](https://pypi.org/project/robodata-workbench/)
[![Python 3.10–3.12](https://img.shields.io/badge/python-3.10--3.12-blue.svg)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Demo](https://img.shields.io/badge/demo-mahonghao1.github.io%2Frobodata-1677ff.svg)](https://mahonghao1.github.io/robodata/)

![RoboData Studio real SO-101 10-second workflow](docs/assets/studio-demo-en.gif)

RoboData sits between raw robot teleoperation capture and policy training. It opens **LeRobot v2/v3**, **HuggingFace Hub**, **HDF5**, **RLDS (Open X-Embodiment `.tfrecord`)**, **ROS 2 `.mcap`**, and **ROS 1 `.bag`** datasets strictly read-only, runs **17 quality checks + Layer-3 task outcome triage**, provides synced multi-camera review up to `5x` speed, and exports clean **LeRobot v3.0** datasets with recomputed statistics.

```text
  Capture (LeRobot / HDF5 / RLDS / MCAP / ROS1 .bag) ──▶ RoboData (Inspect · Rescue · Trim · Split · Merge) ──▶ Train (LeRobot / OpenPI / ACT / Diffusion)
```

---

## Highlights

- **Zero-copy, read-only 6-format open**: Inspect local LeRobot v2/v3 folders, HuggingFace repos, episode or per-frame `.hdf5` directories, pure-Python **RLDS (`.tfrecord` / `.tfrecord.gz`, no TensorFlow required)**, pure-Python **ROS 2 `.mcap`**, and pure-Python **ROS 1 `.bag` (no ROS 1 required; recovers unindexed crashed bags)** without modifying source files.
- **Non-destructive triage, spike repair, tail alignment & Layer-3 outcome triage**: Scores every episode `0–100` across 17 deterministic/teleop rules, **Layer-3 task outcome triage** (`aborted_short`, `missed_grasp`, `tail_frantic_retry`, `terminal_pose_outlier`), and Layer-4 distribution insights. Safely interpolates isolated 1-frame encoder spikes, aligns camera/tabular tail-frame shortfalls in 1 click, and guards mass-drops (`dropBad` off by default, confirmation required at `≥ 20%`).
- **Bilingual (`EN / 中文`) guided 4-step UI + 1-click Pro Mode**: Auto-detects browser locale (`?lang=en|zh` override) and ships pre-compiled inside the Python wheel (no Node.js). Review native-aspect multi-camera video (`4:3 / 16:9 / 3:4`, `0.5x–5x` speed, 1-click solo zoom) or switch to Pro Mode for 60fps `uPlot` joint/action waveforms and keyboard NLE shortcuts (`↑/↓`, `Space`, `←/→`, `1/2/4/5`, `[`/`]`, `A`, `C`, `K`, `X`, `Ctrl+Z`).
- **Task relabeling & subtask splitting**: Edit instructions inline or in batch, and press `C` at the playhead to split long episodes into subtasks (exportable as independent episodes or continuous trajectories with dense per-frame `task_index`).
- **Safe multi-batch merge (`robodata merge`)**: Remaps mismatched camera keys, blocks FPS/DoF mismatches before writing, and defaults to `safe_sharded` hardlinked MP4 shards to prevent `FrameTimestampError` (`lerobot#5576`, `#3177`).
- **Training-ready multi-format export, Transform Toolbox & Adaptive GPU/Multiprocess Acceleration (`v1.6.2–v1.8.0`)**: Recomputes full `meta/stats.json` (`min/max/mean/std/q01/q99` + online RGB), enforces `min_frames`, verifies PTS tolerances, supports **LeRobot v3.0 / LeRobot v2.1 / ALOHA HDF5** exports with non-destructive FPS resampling, resize/center-crop, `deg↔rad` unit conversion, `abs↔delta` actions, 4-mode GPU/multiprocess/compat acceleration, Global Settings Center, and sequential multi-folder **Batch Queue Pipeline** with shareable JSON templates.
- **3D Spatial Trajectory, Depth Colormap, Asset Catalog & Pluggable VLM AI Assistant (`v1.9.0–v2.0.0`)**: Interactive zero-Three.js 3D EEF/PCA trajectory canvas synced to playback + pure-NumPy Turbo/Inferno depth colormaps; persistent local/NAS **Asset Library** with automatic `QUALITY_REPORT.json` parent→child data lineage; and an OpenAI-compatible **Pluggable VLM Assistant** (Ollama / vLLM / Qwen-VL / Gemini) using 2×2 keyframe montages for outcome verification, undoable auto-segmentation, and bilingual semantic search with graceful offline fallback.

---

## Quickstart

```bash
# Install CLI + Studio web workbench + HDF5 & ROS 2 MCAP support
pip install "robodata-workbench[all]"

# Launch immediately offline with the bundled real SO-101 dual-camera sample (2.16 MB, Apache-2.0)
robodata open demo

# Open any local LeRobot v2/v3 directory, .hdf5, or ROS 2 .mcap (read-only)
robodata open /path/to/dataset_or_mcap

# Merge multi-day datasets safely without FrameTimestampError (#5576 / #3177)
robodata merge ./day1_am ./day2_pm -o ./merged_v3 \
  --camera-remap 1:observation.images.cam_top=observation.images.cam_high \
  --min-frames 16 --val-ratio 0.1

# Open or gate a HuggingFace dataset directly
robodata open --hf-repo lerobot/aloha_static_coffee
robodata check --hf-repo lerobot/svla_so101_pickplace --max-episodes 5
```

<details>
<summary>Optional install tiers & clean upgrade</summary>

- `pip install robodata-workbench` — CLI quality gate only (`numpy`, `pandas`, `pyarrow`, `av`, `requests`, `pillow`)
- `pip install "robodata-workbench[web]"` — CLI + Studio web workbench
- `pip install "robodata-workbench[formats]"` — adds pure-Python `h5py`, `mcap`, and `mcap-ros2-support`
- `pip install "robodata-workbench[all]"` — everything included

**Clean upgrade (recommended, zero leftover old files, no Node.js required):**

```bash
pip install --upgrade --force-reinstall --no-cache-dir "robodata-workbench[all]"
# Or run the cross-platform helper script:
# Windows PowerShell: .\scripts\upgrade.ps1
# macOS / Linux:      bash scripts/upgrade.sh
```

`pip` removes the entire previous package before installing the new wheel, and RoboData automatically clears stale runtime caches (`studio_mappings/`, `studio_recipes/`, `hdf5_index/`, `studio_recent.json`) on version change while **never touching your exported datasets in `exports/`**.

If you previously ran from a `git clone` source checkout, either move your `work/exports/` out and switch to PyPI, or rebuild the frontend after pulling (`git pull && uv sync --locked --all-extras && (cd frontend && npm ci && npm run build)`).

</details>

---

## Benchmarks

### 1. 3D MuJoCo Bimanual ALOHA & Real Physical SO-101 Ablation ([docs/ABLATION_3D_ALOHA_SO101.md](docs/ABLATION_3D_ALOHA_SO101.md))

Evaluating RoboData's non-destructive pipeline (`repair_all_spikes` → `align_tail_mismatches` → `adopt_all_trims` → `drop_below_score < 76`, **zero ground-truth labels → 100.0% F1 on unrecoverable faults and 100% rescue of all 25 spike/tail-shortfall episodes**) with identical `SpatialSoftmax ConvResNet + Transformer ACT-Chunking` policies (seed `42`, RTX 3060):

- **3D Closed-Loop MuJoCo 14-DoF Bimanual ALOHA (`gym_aloha/AlohaTransferCube-v0`, 50 fixed 3D cube-pose seeds)**:

| Training Arm | Train Ep / Frames | 3D Cube Lift | Bimanual Handover | Full Transfer | Joint Accel RMS |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **Arm A — Raw Dirty 3D Teleop** | 56 / 24,000 | 16.0% | 10.0% | 0.0% | 31.52 rad/s² |
| **Arm B — RoboData v1.6 Auto-Cleaned** | **40 / 16,024** | **42.0% (+26.0 pp, 2.6×)** | **36.0% (+26.0 pp, 3.6×)** | **2.0% (+2.0 pp)** | **7.81 rad/s² (-75%)** |
| **Arm C — Untrimmed Clean Reference** | 40 / 16,000 | 30.0% | 28.0% | 10.0% | 8.12 rad/s² |

- **Real Physical 6-DoF SO-101 Dual-Camera Hardware (`lerobot/svla_so101_pickplace`, 10 untouched real-robot test episodes)**: Held-out chunk L1 error dropped **`4.301° → 3.709° (-13.8%)`**, `p99` worst-case joint spike error dropped **`31.424° → 27.097° (-4.33°)`**, and predicted trajectory acceleration RMS fell **`-51.9%`** (`2,814.1 → 1,354.9 deg/s²`).

![3D Bimanual ALOHA & Real SO-101 Ablation Chart](docs/assets/ablation-3d-aloha-chart.png)

<details>
<summary>Same-seed 3D MuJoCo closed-loop rollout comparison (Seed #1003: Arm A Dirty vs Arm B Cleaned)</summary>

![Arm A Dirty vs Arm B Cleaned 3D ALOHA Rollout](docs/assets/ablation-3d-aloha-rollout.gif)

</details>

### 2. Closed-Loop 2D PushT Diffusion Policy Ablation ([docs/ABLATION_PUSHT.md](docs/ABLATION_PUSHT.md))

Starting from `lerobot/pusht` with injected teleoperation faults (27.2% frozen/spike/high-jerk/blackout episodes + 70 head/tail idle zones), two clicks in RoboData (`drop_below_score < 80` + `adopt_all_trims`, **6.81 s**, zero ground-truth labels → **98.1% precision / 92.9% recall / 95.4% F1**) trained identical **Visual DDIM Diffusion Policies** (seed `42`, 5,000 steps, RTX 3060) evaluated across **50 fixed `gym-pusht/PushT-v0` seeds**:

| Training Arm | Train Ep / Frames | Success Rate (50 seeds) | Mean Max Coverage | Eval Action Jerk |
| :--- | ---: | ---: | ---: | ---: |
| **Arm A — Raw Dirty Teleop** | 206 / 28,730 | 0.0% | 12.5% | 15.27 px/s² |
| **Arm B — RoboData Auto-Cleaned** | 153 / 19,484 | **14.0% (+14.0 pp)** | **58.8% (+46.3 pp, 4.7×)** | **6.72 px/s² (-56%)** |
| **Arm C — Clean `lerobot/pusht` Reference** | 206 / 25,650 | 10.0% | 57.1% | 7.07 px/s² |

![PushT Closed-Loop Ablation Chart](docs/assets/ablation-pusht-chart.png)

<details>
<summary>Same-seed closed-loop rollout comparison (Seed #1039: Arm A Dirty vs Arm B Cleaned)</summary>

![Arm A Dirty vs Arm B Cleaned Rollout](docs/assets/ablation-pusht-rollout.gif)

</details>

### Scale & Public Dataset Audits

- **9 pinned HuggingFace LeRobot v3.0 datasets ([docs/PUBLIC_STUDIO_AUDIT.md](docs/PUBLIC_STUDIO_AUDIT.md))**: `389 episodes / 84,566 frames` all opened zero-copy in **`< 500 ms`** (max `478 ms`); **21.3% (83/389)** had trimmable idle frames (including `13.8%` in `lerobot/svla_so101_pickplace` and `47.6%` in a community SO-101 set), alongside real camera blackouts and tactile spikes.
- **1,000-episode stress test ([docs/UX_QA_REPORT_V120.md](docs/UX_QA_REPORT_V120.md))**: `1,000 episodes / 100k frames` loaded in **`1.43 s`**, **`+38.3 MB` RSS**, **`0.12 ms`** episode switch. Verified in CI on **Windows, macOS Apple Silicon (ARM64), and Ubuntu**.

---

## Architecture & Quality Checks

```mermaid
flowchart LR
    subgraph Sources["Read-Only Inputs"]
        S1["LeRobot v2/v3 & HF Hub"]
        S2["HDF5 · RLDS (.tfrecord)"]
        S3["ROS 2 .mcap · ROS 1 .bag"]
    end

    subgraph Backend["Local Engine (Python · FastAPI)"]
        B1["Format Sniffer & Schema Mapper"]
        B2["Stage-1 Columnar Scan (PyArrow + NumPy)"]
        B3["Stage-2 Async Video Scan (ThreadPool + PyAV + SSE)"]
        B4["Curation, Merge & Stats Engine"]
        B1 --> B2 --> B4
        B1 --> B3 --> B4
    end

    subgraph Frontend["Bundled UI (React 19 · Vite · Tailwind v4)"]
        F1["4-Step Guided Flow & 17-Rule Board"]
        F2["Pro Mode (uPlot · TanStack Virtual · Shortcuts)"]
        F3["Native-Ratio Multi-Cam Player (+ PyAV Fallback)"]
    end

    subgraph Outputs["Deliverables"]
        O1["LeRobot v3.0 (Hardlink Logical / Physical)"]
        O2["Recomputed meta/stats.json + PTS Check"]
        O3["HTML Report · JUnit / SARIF CI"]
    end

    Sources --> Backend
    Backend <-->|"REST · SSE · HTTP Range"| Frontend
    Backend --> Outputs
```

- **Backend (`Python 3.10–3.12`, `FastAPI`, `PyArrow`, `NumPy`, `PyAV`, `h5py`, `mcap`)**: Stage 1 scans Parquet/metadata column-wise for `<500 ms` open; Stage 2 runs video demux/PTS and blackout/freeze checks asynchronously over SSE. Serves MP4s via HTTP Range with automatic PyAV JPEG fallback for unsupported codecs or headless SSH. Logical export uses hardlinks (`~0.2s`, with cross-device copy fallback).
- **Frontend (`React 19`, `TypeScript`, `Vite 6`, `Tailwind v4`, `Radix UI`, `TanStack Virtual`, `uPlot`)**: Pre-built into `robodata/_frontend_dist/` inside the wheel. Virtualized lists and Canvas waveforms keep 1,000+ episodes responsive; multi-cam playback preserves native camera aspect ratios with a `0.5x–5x` rAF clock.

### 17 Quality Checks (`RULE_VERSION = 1.0.0`)

| Category | Rules | Catches |
| :--- | :--- | :--- |
| **Tabular & Timing (8)** | `required_fields`, `row_count`, `episode_identity`, `vector_shape`, `numeric_finite`, `frame_index`, `timestamp_monotonic`, `timestamp_interval` | Missing columns, row mismatch, bad dims, `NaN`/`Inf`, frame gaps, backward/duplicate timestamps, `1/fps` drift |
| **Physical Signals (2)** | `signal_non_static`, `signal_step_spike` | Frozen encoders / empty recordings, single-frame joint or tactile impulse glitches |
| **Video Integrity (3 / cam)** | `video_decode`, `video_frame_count`, `video_timestamp_mapping` | Corrupt/missing MP4s, frame-count mismatch vs Parquet, PTS drift exceeding `max(1e-5, 0.5 / fps)` s |
| **Teleop Quality (4)** | `head_tail_idle`, `high_action_jerk`, `gripper_chatter`, `camera_blackout_or_freeze` | Leading/trailing idle dead-zones (auto `[trim_in, trim_out]`), high-frequency jerk, gripper hesitation, motion-correlated blackout or USB freeze |

**Adaptive calibration & overrides**: `head_tail_idle` normalizes each active channel by its own `p95–p05` span and `signal_step_spike` estimates a clean per-channel median step baseline, so checks adapt across units (radians/degrees/meters), DoF counts (2–14+ DoF), and frame rates. Strict per-robot caps can be enforced explicitly:

```bash
robodata check --data-root ./my_robot_v3 --max-step-delta 0.5 --fail-on-incomplete --format sarif
robodata merge ./day1 ./day2 -o ./merged_v3 --min-frames 32 --val-ratio 0.1 --video-mode safe_sharded
```

---

## Comparison & Compatibility

| Dimension | Custom Scripts | LeRobot CLI | Cloud Data Platforms | **RoboData (MIT)** |
| :--- | :--- | :--- | :--- | :--- |
| **Setup & privacy** | Local, high maintenance | Local, free | Cloud upload / contract | **Local, zero-copy read-only, `pip install`** |
| **Input formats** | One-off per format | LeRobot only | Platform-specific | **LeRobot v2/v3, HF, HDF5, ROS 2 MCAP** |
| **Triage & review** | Manual spot checks | Schema checks | Web player | **17 rules + `0.5x–5x` synced video + `uPlot`** |
| **Merge & export** | Fragile concat | Vulnerable to `#5576/#3177` | Platform export | **`safe_sharded` merge + `stats.json` + PTS check** |

- **Verified formats & embodiments**: LeRobot v2.0/v2.1/v3.0, HDF5/h5 (ALOHA, Robomimic, or custom schema via 3s mapper), ROS 2 `.mcap` (pure Python). Tested across SO-100/SO-101, ALOHA, Franka/Panda, xHand, PushT, and mixed `4:3 / 16:9 / 3:4` multi-cam rigs.
- **Current boundaries**: ROS 1 `.bag` and RLDS/TFRecord are not yet natively read (convert to HDF5/LeRobot first). RoboData is a single-machine local tool (share `recipe.json` or exported v3.0 packs across teammates). The Studio web UI is currently Chinese-first (CLI, reports, and docs are bilingual; Studio UI English toggle planned for `v1.4`).

---

## CI Gate & Documentation

```yaml
- uses: MAHONGHAO1/Embodied-AI-Data-Processing-Platform@main
  with:
    data-root: datasets/my-lerobot-run
    source: so100
    format: sarif
    fail-on-incomplete: "true"
```

`robodata check` exit codes: `0` pass · `2` load failure · `3` data anomaly · `4` incomplete (`--fail-on-incomplete`) · `1` runner error (`--format junit|sarif`).

- **Specs & Contracts**: [docs/RULES.md](docs/RULES.md) · [docs/DATA_CONTRACT.md](docs/DATA_CONTRACT.md) · [docs/ADAPTER_CONTRACT.md](docs/ADAPTER_CONTRACT.md) · [docs/TRAIN_HANDOFF.md](docs/TRAIN_HANDOFF.md)
- **Automation**: [docs/CI_INTEGRATION.md](docs/CI_INTEGRATION.md) · [docs/PROCESS_PLAN.md](docs/PROCESS_PLAN.md)
- **Reports & History**: [docs/ABLATION_PUSHT.md](docs/ABLATION_PUSHT.md) · [docs/PUBLIC_STUDIO_AUDIT.md](docs/PUBLIC_STUDIO_AUDIT.md) · [docs/UX_QA_REPORT_V120.md](docs/UX_QA_REPORT_V120.md) · [CHANGELOG.md](CHANGELOG.md)

## License

MIT — see [LICENSE](LICENSE).
