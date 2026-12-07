# RoboData

**Clean, inspect, trim, split, and merge robot teleoperation datasets before training — locally, zero-copy, and in seconds.**

**English** | [中文](README.zh-CN.md)

[![CI](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml/badge.svg)](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/robodata-workbench.svg)](https://pypi.org/project/robodata-workbench/)
[![Python 3.10–3.12](https://img.shields.io/badge/python-3.10--3.12-blue.svg)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Live Demo](https://img.shields.io/badge/demo-mahonghao1.github.io%2Frobodata-1677ff.svg)](https://mahonghao1.github.io/robodata/)

![RoboData Studio real SO-101 10-second live workflow](docs/assets/studio-demo-v13.gif)

*Open any **LeRobot v2/v3**, **HuggingFace Hub**, **ALOHA/Robomimic `.hdf5`**, or **ROS 2 `.mcap`** dataset read-only in place, catch bad episodes across **17 quality checks**, review synced multi-camera video up to `5x` speed, and export training-ready **LeRobot v3.0** — no cloud upload, no Node.js, no throwaway scripts.*

---

## Why RoboData? The Missing Layer Before Policy Training

Most imitation learning / VLA failures start before training even begins — hidden inside raw teleoperation data. **RoboData** sits directly between raw robot data capture and policy training:

```text
  Teleop & Data Capture               Pre-Training Data Refinery                 Policy / VLA Training
 ┌─────────────────────────┐       ┌──────────────────────────────┐         ┌────────────────────────────┐
 │ LeRobot v2/v3 · HF Hub  │       │           RoboData           │         │  lerobot-train · OpenPI    │
 │ ALOHA / Robomimic HDF5  │ ────▶ │ Inspect · Clean · Trim       │ ──────▶ │  ACT · Diffusion Policy    │
 │ ROS 2 .mcap · Custom    │       │ Relabel · Split · Safe Merge │         │  π0 / GR00T / Custom VLA   │
 └─────────────────────────┘       └──────────────────────────────┘         └────────────────────────────┘
        100% Read-Only                   Local · Zero-Copy · MIT               Clean LeRobot v3.0 + Stats
```

### 4 Real Headaches RoboData Eliminates

| What wastes hours in robotics teams today | How RoboData solves it out of the box |
| :--- | :--- |
| **Overnight GPU runs ruined by dirty demos** — 15–45% leading/trailing idle dead-zones, frozen encoders, single-frame sensor spikes, or camera blackouts silently poison policy gradients. | Runs **17 deterministic + teleop quality checks** automatically, ranks the worst episodes to the top (`0–100`), auto-suggests `[trim_in, trim_out]`, and cleans the whole dataset in one click. |
| **Multi-day / multi-robot merges crash with `FrameTimestampError`** — heterogeneous MP4 `time_base`, mismatched camera names, or mixed FPS break downstream loaders (LeRobot `#5576`, `#3177`). | `robodata merge` remaps camera keys (`cam_top → cam_high`), blocks FPS/DoF mismatches before writing a byte, and preserves separate hardlinked MP4 shards (`safe_sharded`) so timestamps never drift. |
| **Format fragmentation across labs and robots** — colleagues hand over LeRobot v2/v3, ALOHA HDF5, and ROS 2 MCAP files, burning days on one-off conversion scripts. | Opens all of them **zero-copy in place** (pure Python — no system ROS 2 needed). Standard schemas auto-detect; custom schemas open via a 3-second dropdown mapper. |
| **Training crashes right after manual trimming** — stale `meta/stats.json`, zero-variance `NaN` channels, or short episodes breaking `chunk_size`. | Every export automatically recomputes full `meta/stats.json` (`min/max/mean/std/q01/q99` + RGB), flags zero-variance channels, enforces `min_frames`, and verifies output video PTS tolerances. |

---

## 30-Second Quickstart

The web workbench is pre-bundled inside the PyPI wheel (no Node.js required) and ships with an **offline real SO-101 dual-camera sample** (`lerobot/svla_so101_pickplace`, Apache-2.0):

```bash
# 1. Install full workbench (CLI + Studio UI + HDF5 & ROS 2 MCAP support)
pip install "robodata-workbench[all]"

# 2. Try immediately offline with the built-in real SO-101 dual-camera demo
robodata open demo

# 3. Inspect & clean any local LeRobot v2/v3 folder, .hdf5, or ROS 2 .mcap (100% read-only)
robodata open /path/to/dataset_or_mcap

# 4. Safely merge multi-day datasets without FrameTimestampError (#5576 / #3177)
robodata merge ./day1_am ./day2_pm -o ./merged_v3 \
  --camera-remap 1:observation.images.cam_top=observation.images.cam_high \
  --min-frames 16 --val-ratio 0.1

# 5. Or inspect HuggingFace datasets directly from Studio or CLI
robodata open --hf-repo lerobot/aloha_static_coffee
robodata check --hf-repo lerobot/svla_so101_pickplace --max-episodes 5
```

<details>
<summary>Lightweight install tiers (install only what you need)</summary>

- `pip install robodata-workbench` — lightweight CLI quality gate only (`numpy`, `pandas`, `pyarrow`, `av`, `requests`, `pillow`)
- `pip install "robodata-workbench[web]"` — CLI + RoboData Studio local web workbench
- `pip install "robodata-workbench[formats]"` — adds pure-Python `h5py` + `mcap` + `mcap-ros2-support` (no system ROS 2 required)
- `pip install "robodata-workbench[all]"` — everything included

</details>

---

## Core Workflows

1. **Zero-Copy Multi-Format Open** — Point `robodata open` at local folders, `.hdf5`, `.mcap`, or `--hf-repo`. Your original files are never modified; stage-1 metadata & tabular checks open in `<500 ms`.
2. **Guided 4-Step Pipeline + 1-Click Pro Mode** — Start fast in the guided flow (`Import & Align → Inspect & Clean → Task Relabel & Subtask Split → Verify & Export`) with 1-click auto-clean, native `4:3 / 16:9 / 3:4` multi-camera playback (`0.5x–5x` speed + 1-click solo zoom), and a smart color scrubber with clickable fault pins — or switch to **Pro Mode** anytime for full 60fps `uPlot` joint/action waveforms and keyboard NLE shortcuts (`↑/↓`, `Space`, `←/→`, `1/2/4/5`, `[`/`]`, `A`, `C`, `K`, `X`, `Ctrl+Z`).
3. **Visual Task Relabeling & Subtask Segmentation** — Fix typos inline or batch find-and-replace instructions across episodes, and press `C` at the playhead to split long-horizon trajectories into subtasks (exportable as independent episodes for ACT/Diffusion or continuous trajectories with dense per-frame `task_index` for long-horizon VLA).
4. **Safe Multi-Batch Merge & Verified LeRobot v3.0 Export** — Export logically via hardlinks (`~0.2s`, zero video re-encoding) or physically re-cut/transcode into unified LeRobot v3.0 with optional `train/val` splits and a standalone printable HTML quality report.

---

## How RoboData Compares

| Capability | Ad-hoc Python Scripts | LeRobot Native CLI | Commercial Cloud Platforms | **RoboData (MIT)** |
| :--- | :---: | :---: | :---: | :---: |
| **Cost & Setup** | High eng time | Free | Enterprise contract / upload wait | **Free (MIT), `pip install` in 30s** |
| **Data Privacy & Speed** | Local | Local | Upload 100s of GB to cloud | **100% local, zero-copy read-only** |
| **Multi-Format Input** | Rewrite per format | LeRobot only | Varies | **LeRobot v2/v3, HF, HDF5, ROS 2 MCAP** |
| **Automated Quality Triage** | Manual spot checks | Basic schema checks | Custom rules | **17 deterministic + teleop rules (0–100)** |
| **Visual Multi-Cam Review & Auto-Trim** | None / slow matplotlib | None | Web player | **Synced native-ratio video (`0.5x–5x`), auto-trim & `uPlot`** |
| **Safe Multi-Batch Merge** | Fragile concat | Vulnerable to `#5576/#3177` | Platform-locked | **Camera remap + `safe_sharded` zero-drift merge** |
| **Training-Ready Handoff** | Easy to forget `stats.json` | Manual steps | Export pipeline | **Auto `meta/stats.json` (`q01/q99`), `min_frames`, PTS check** |

---

## Proven Impact (Reproducible Benchmarks)

### 1. Closed-Loop PushT Diffusion Policy Ablation ([docs/ABLATION_PUSHT.md](docs/ABLATION_PUSHT.md))

Starting from HuggingFace `lerobot/pusht` with realistic teleop faults injected (27.2% frozen/spike/high-jerk/blackout episodes + 70 head/tail idle dead-zones), **two clicks in RoboData Studio** (`drop_below_score < 80` + `adopt_all_trims`, **6.81 s**, zero ground-truth labels → **98.1% precision / 92.9% recall / 95.4% F1**) trained an identical **Visual DDIM Diffusion Policy** (same seed `42`, same 5,000-step RTX 3060 budget) evaluated across **50 fixed `gym-pusht/PushT-v0` seeds**:

| Training Arm | Train Ep / Frames | Success Rate (50 seeds) | Mean Max Coverage | Eval Action Jerk |
| :--- | ---: | ---: | ---: | ---: |
| **Arm A — Raw Dirty Teleop** | 206 / 28,730 | 0.0% | 12.5% | 15.27 px/s² |
| **Arm B — RoboData Auto-Cleaned** | 153 / 19,484 | **14.0% (+14.0 pp)** | **58.8% (+46.3 pp, 4.7×)** | **6.72 px/s² (-56%)** |
| **Arm C — Clean `lerobot/pusht` Reference** | 206 / 25,650 | 10.0% | 57.1% | 7.07 px/s² |

![PushT Closed-Loop Ablation Chart](docs/assets/ablation-pusht-chart.png)

<details>
<summary>Watch same-seed closed-loop PushT rollout comparison (Seed #1039: Arm A Dirty vs Arm B RoboData Cleaned)</summary>

![Arm A Dirty vs Arm B RoboData Cleaned Rollout](docs/assets/ablation-pusht-rollout.gif)

</details>

### 2. Real-World Scale & 9 Public HuggingFace Audits ([docs/PUBLIC_STUDIO_AUDIT.md](docs/PUBLIC_STUDIO_AUDIT.md))

- **9 Pinned HF LeRobot v3.0 Datasets (389 eps / 84,566 frames)**: Every dataset opened zero-copy in **`< 500 ms`** (max `478 ms`). **21.3% of episodes (83/389)** contained trimmable idle waste — including **13.8% (1,650f)** in official `lerobot/svla_so101_pickplace` and **47.6%** in community `Lemon139143/so101-task001` — while background video scanning surfaced **3 camera blackout/freeze episodes** in `geonmin-kim/rebot-5shot-train-noaruco` plus tactile spikes in public xHand sets.
- **1,000-Episode Stress Benchmark ([docs/UX_QA_REPORT_V120.md](docs/UX_QA_REPORT_V120.md))**: `1,000 episodes / 100k frames` loaded in **`1.43 s`**, **`+38.3 MB` RSS**, with **`0.12 ms`** episode switching — verified in CI across **Windows, macOS Apple Silicon (ARM64), and Ubuntu**.

---

## How It Works Under the Hood

### Architecture

```mermaid
flowchart LR
    subgraph Inputs["1. Read-Only Data Sources"]
        S1["LeRobot v2 / v3 & HF Hub"]
        S2["ALOHA / Robomimic .hdf5"]
        S3["ROS 2 .mcap (Pure Python)"]
    end

    subgraph Engine["2. Local Zero-Copy Engine (Python · FastAPI)"]
        E1["Format Sniffer & Schema Mapper"]
        E2["Stage-1 Vectorized Scan (PyArrow + NumPy, <500ms)"]
        E3["Stage-2 Async Video Scan (ThreadPool + PyAV + SSE)"]
        E4["Recipe Engine (Drop / Trim / Relabel / Subtask / Merge)"]
        E1 --> E2 --> E4
        E1 --> E3 --> E4
    end

    subgraph Studio["3. Pre-Bundled Web Workbench (React 19 · Vite · Tailwind v4)"]
        U1["4-Step Guided Flow (Health Ring · 17-Rule Board · Smart Scrubber)"]
        U2["1-Click Pro Mode (uPlot 60fps Waveforms · TanStack Virtual · NLE Keys)"]
        U3["Native-Ratio Multi-Cam Player (HTML5 Video + PyAV JPEG Fallback)"]
    end

    subgraph Outputs["4. Verified Deliverables"]
        O1["Clean LeRobot v3.0 (Hardlink Logical / Physical Re-cut)"]
        O2["Recomputed meta/stats.json (q01/q99) + PTS Self-Check"]
        O3["HTML Quality Report · CLI JUnit / SARIF CI Gate"]
    end

    Inputs --> Engine
    Engine <-->|"REST + SSE + HTTP Range Video"| Studio
    Engine --> Outputs
```

- **Backend (`Python 3.10–3.12` · `FastAPI` · `PyArrow` · `NumPy` · `PyAV` · `h5py` · `mcap`)**:
  - **Two-Stage Zero-Copy Pipeline**: Stage 1 reads Parquet/metadata column-wise with PyArrow so the UI opens immediately (`<500 ms`); Stage 2 runs full video decode, PTS mapping, and blackout/freeze detection asynchronously on a worker threadpool streaming live updates over **SSE**.
  - **Codec & Remote Resilience**: Serves MP4s via HTTP Range streaming and falls back automatically to on-demand **PyAV** JPEG frame extraction for exotic codecs or headless SSH setups.
  - **Zero-Drift Export & Merge**: Logical mode uses filesystem hardlinks (with automatic cross-device copy fallback) for `~0.2s` exports; `robodata merge` defaults to `safe_sharded` separate MP4 shards so mismatched video `time_base` streams never collide.
- **Frontend (`React 19` · `TypeScript` · `Vite 6` · `Tailwind CSS v4` · `Radix UI` · `TanStack Virtual` · `uPlot`)**:
  - **Pre-Compiled in the Wheel**: Built static assets ship inside `robodata/_frontend_dist/`, so Python users run `robodata open` with zero Node.js installation.
  - **Built for Scale & Real Cameras**: Virtualized episode lists (`TanStack Virtual`) and Canvas-based `uPlot` waveforms stay fluid past 1,000+ episodes; the multi-camera player preserves each camera's exact native aspect ratio (`4:3`, `16:9`, `3:4`) with synchronized `0.5x–5x` `requestAnimationFrame` playback.

### The 17 Quality Checks (`RULE_VERSION = 1.0.0`)

Every episode gets a deterministic **0–100 score** combining **13 hard integrity gates** ([docs/RULES.md](docs/RULES.md)) and **4 teleoperation quality detectors**:

| Category | Rules | What It Catches |
| :--- | :--- | :--- |
| **Tabular & Timing (8)** | `required_fields`, `row_count`, `episode_identity`, `vector_shape`, `numeric_finite`, `frame_index`, `timestamp_monotonic`, `timestamp_interval` | Missing columns, row mismatch vs `meta/`, wrong vector dims, `NaN`/`Inf`, frame gaps, backward/duplicate timestamps, `1/fps` drift |
| **Physical Signals (2)** | `signal_non_static`, `signal_step_spike` | Frozen encoder / dead-teleop recordings, single-frame joint/tactile glitch impulses (`--max-step-delta`) |
| **Video Integrity (3 / cam)** | `video_decode`, `video_frame_count`, `video_timestamp_mapping` | Corrupt/missing MP4s, frame-count mismatch vs Parquet rows, PTS drift beyond `max(1e-5, 0.5 / fps)` s |
| **Teleop Quality & Auto-Trim (4)** | `head_tail_idle`, `high_action_jerk`, `gripper_chatter`, `camera_blackout_or_freeze` | Leading/trailing idle dead-zones (auto-computes `[trim_in, trim_out]`), high-frequency hand tremor/jerk, rapid gripper hesitation, motion-correlated camera blackout or USB freeze |

### Adaptive Calibration & Tunable Guardrails (Works Across Robots & Units)

RoboData does **not** hardcode thresholds to one robot arm or unit system:
- **Unit- & DoF-invariant soft detectors**: `head_tail_idle` normalizes each active channel by its own robust `p95–p05` span (works identically for radians, degrees, meters, 2-DoF PushT, 6-DoF SO-101, 14-DoF bimanual ALOHA, or dexterous hands); `signal_step_spike` estimates each channel's clean median step baseline after masking impulse candidates; `video_timestamp_mapping` scales PTS tolerance automatically with each dataset's declared `fps` (`max(1e-5, 0.5 / fps)` s).
- **Explicit CLI & export overrides**: enforce strict per-robot limits whenever needed:
  ```bash
  # Enforce a strict absolute joint-jump ceiling (e.g. 0.5 rad/frame) in CI
  robodata check --data-root ./my_robot_v3 --max-step-delta 0.5 --fail-on-incomplete --format sarif

  # Enforce minimum episode length (chunk_size safety), val split, and video merge mode
  robodata merge ./day1 ./day2 -o ./merged_v3 --min-frames 32 --val-ratio 0.1 --video-mode safe_sharded
  ```

### Supported Formats, Verified Robots & Honest Boundaries

| Area | Status | Details |
| :--- | :--- | :--- |
| **Data Formats** | ✅ Supported | **LeRobot v2.0 / v2.1 / v3.0** (local & HF Hub), **HDF5 / `.h5`** (ALOHA, Robomimic, or custom schema via 3s dropdown mapper), **ROS 2 `.mcap`** (pure Python, no system ROS 2 install) |
| **Verified Embodiments** | ✅ Tested | SO-100 / SO-101 (6-DoF), ALOHA (14-DoF bimanual), Franka/Panda (Robomimic), xHand dexterous/tactile rigs, PushT, mixed 4:3 / 16:9 / 3:4 multi-cam setups |
| **Scale & OS** | ✅ Verified | `1,000 eps / 100k frames` in `1.43s` (`+38.3 MB` RSS); CI green on **Windows, macOS Apple Silicon (ARM64), Ubuntu** (desktop + headless SSH) |
| **Current Scope Boundaries** | 🗺️ Roadmap | **ROS 1 `.bag` & RLDS/TFRecord** not yet natively read (convert to HDF5/LeRobot first); **single-machine local tool** (no multi-user SaaS assignment server — share `recipe.json` or exported v3.0 packs across teammates); **Studio Web UI is currently Chinese-first** (CLI, reports & docs are bilingual; full Studio UI English toggle planned for `v1.4`). |

---

## CI Quality Gate & Headless Automation

Drop RoboData into GitHub Actions to block bad datasets before they ever enter training ([docs/CI_INTEGRATION.md](docs/CI_INTEGRATION.md)):

```yaml
- uses: MAHONGHAO1/Embodied-AI-Data-Processing-Platform@main
  with:
    data-root: datasets/my-lerobot-run
    source: so100
    format: sarif
    fail-on-incomplete: "true"
```

Exit codes for `robodata check`: `0` pass · `2` load failure · `3` data anomaly · `4` incomplete check (with `--fail-on-incomplete`) · `1` runner error (`--format junit|sarif`).

---

## Documentation

| Document | Topic |
| :--- | :--- |
| [docs/RULES.md](docs/RULES.md) | Deterministic quality rules, exact formulas, and tolerances |
| [docs/ABLATION_PUSHT.md](docs/ABLATION_PUSHT.md) | Closed-loop PushT Diffusion Policy cleaning ablation (RTX 3060, 50 seeds) |
| [docs/PUBLIC_STUDIO_AUDIT.md](docs/PUBLIC_STUDIO_AUDIT.md) | 17-check audit across 9 public HuggingFace LeRobot v3.0 datasets |
| [docs/UX_QA_REPORT_V120.md](docs/UX_QA_REPORT_V120.md) | 1,000-episode performance & cross-platform QA report |
| [docs/CI_INTEGRATION.md](docs/CI_INTEGRATION.md) | Exit codes, JUnit/SARIF output, and GitHub Action setup |
| [docs/PROCESS_PLAN.md](docs/PROCESS_PLAN.md) | Headless `robodata process --plan` batch pipeline |
| [docs/DATA_CONTRACT.md](docs/DATA_CONTRACT.md) | `QUALITY_REPORT.json` / `QUALITY_REPORT.md` schema |
| [docs/ADAPTER_CONTRACT.md](docs/ADAPTER_CONTRACT.md) | Writing custom source adapters (`detect`, `preflight`, `prepare`) |
| [docs/TRAIN_HANDOFF.md](docs/TRAIN_HANDOFF.md) | Downstream delivery verification before training |
| [CHANGELOG.md](CHANGELOG.md) | Full release history (`v0.1.0` → `v1.3.1`) |

## License

MIT — see [LICENSE](LICENSE).
