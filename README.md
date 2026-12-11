# RoboData

Inspect, repair, trim, and merge robot teleoperation datasets locally before burning GPU time on training.

**English** | [中文](README.zh-CN.md)

[![CI](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml/badge.svg)](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/robodata-workbench.svg)](https://pypi.org/project/robodata-workbench/)
[![Python 3.10–3.12](https://img.shields.io/badge/python-3.10--3.12-blue.svg)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Live Page](https://img.shields.io/badge/page-mahonghao1.github.io%2Frobodata-1677ff.svg)](https://mahonghao1.github.io/robodata/)

![RoboData Studio opening a real SO-101 dual-camera sample](docs/assets/studio-demo-en.gif)

If you train ACT, Diffusion Policy, or VLAs on real teleop data, you probably waste a lot of hours finding out *after* training that a few recordings had frozen cameras, single-frame encoder glitches, long idle pauses at the start/end, or mismatched MP4 timestamps (`FrameTimestampError`).

RoboData opens **LeRobot v2/v3**, **HuggingFace repos**, **HDF5**, **RLDS (`.tfrecord`)**, **ROS 2 `.mcap`**, and **ROS 1 `.bag`** strictly read-only on your machine, flags bad episodes automatically, helps you rescue fixable ones instead of blindly tossing half your dataset, and exports clean **LeRobot v3.0 / v2.1 / ALOHA HDF5** with recomputed stats.

```text
Raw logs (LeRobot / HDF5 / RLDS / MCAP / ROS 1 .bag)  ──▶  RoboData (read-only)  ──▶  Clean export (v3.0 / v2.1 / HDF5)
```

---

## Try it in 30 seconds

```bash
pip install "robodata-workbench[all]"
robodata open demo             # opens a bundled 2.16 MB real SO-101 sample offline
robodata open /path/to/data    # opens your local folder read-only (never edits source files)
```

Merge multi-day LeRobot captures without hitting timestamp errors (`lerobot#5576`, `#3177`):

```bash
robodata merge ./day1_am ./day2_pm -o ./merged_v3 \
  --camera-remap 1:observation.images.cam_top=observation.images.cam_high \
  --min-frames 16 --val-ratio 0.1
```

<details>
<summary>Smaller installs &amp; clean upgrade</summary>

- `pip install robodata-workbench` — CLI checks only
- `pip install "robodata-workbench[web]"` — CLI + browser Studio UI (pre-built, no Node.js needed)
- `pip install "robodata-workbench[formats]"` — adds pure-Python `h5py`, `mcap`, and `mcap-ros2-support`
- `pip install "robodata-workbench[all]"` — everything

Clean upgrade (keeps your `exports/` untouched and drops stale UI caches automatically):

```bash
pip install --upgrade --force-reinstall --no-cache-dir "robodata-workbench[all]"
```

</details>

---

## Does cleaning actually beat just dropping bad episodes?

That's the fair question. Instead of only comparing against raw corrupted data, we also tested a **Fair Drop-Only baseline (Arm D)** that trims the exact same idle regions and simply deletes every episode with an encoder spike, camera tail mismatch, or hard fault.

All policies below are **unmodified official HuggingFace LeRobot** implementations (`ACTPolicy` / `DiffusionPolicy`). RoboData ran with **zero ground-truth fault labels** (benchmarked with `v1.6.1`, using the same 17 deterministic rules and rescue actions shipped in `v2.0.1`).

### 1. 3D Bimanual ALOHA — 3 Seeds (`ACTPolicy`, `480×640`, NVIDIA L4)

3 training seeds (`42, 102, 202`) × 4 arms × 20,000 steps, evaluated every 5k steps on **50 fixed 3D cube poses** (`N = 150` rollouts per arm per checkpoint; `N = 600` across 5k–20k). Zero-label fault detection hit **100% F1** (`16/16`, `0` false positives) and rescued `8/8` spikes + `6/6` tail shortfalls in `36.8 s`.

![Same-seed 3D ALOHA 2x2 closed-loop comparison on held-out pose #1042](docs/assets/aloha-3d-2x2-eval1042.gif)

| Arm | Train Eps | Peak Full Transfer (5k–20k) | By Seed (`42 / 102 / 202`) | Avg 5k–20k (`N=600`) | Matched 10k | Action Accel RMS ↓ |
| :--- | ---: | ---: | :---: | ---: | ---: | ---: |
| **A · Raw dirty** | 56 | 20.0% ± 3.5% | `22% / 22% / 16%` | 11.8% | 12.0% | 45.1 rad/s² |
| **D · Drop-only** | 26 | 42.0% ± 10.0% | `42% / 32% / 52%` | 30.8% | 28.7% | 37.3 rad/s² |
| **B · RoboData (auto-rescue)** | **40** | **48.0% ± 10.0%** | **`48% / 38% / 58%`** | **39.2%** | **42.0%** | **37.9 rad/s²** |
| **C · Clean ceiling** | 40 | 56.0% ± 12.0% | `56% / 44% / 68%` | 48.7% | 51.3% | 35.5 rad/s² |

- **vs. Raw dirty**: `2.40×` peak transfer (`+28.0 pp`, Wilcoxon `p = 9.61e-8`) and `3.31×` across all checkpoints (`p = 3.54e-28`).
- **vs. Drop-only**: beat dropping on **all 3 seeds by +6.0 pp** at peak (`p = 0.208` at `N=150`), by **`+8.3 pp` across all checkpoints** (`N=600`, `p = 4.64e-4`), and by **`+13.3 pp` at 10k steps** (`p = 0.0039`). Rescuing those 14 fixable episodes saves both data and convergence speed.
- **vs. Clean ceiling**: recovered **85.7%** of clean-data peak performance (`p = 0.077`, no statistically significant gap at peak).

![3-seed 3D Bimanual ALOHA learning curve, peak success, and smoothness](docs/assets/aloha-3d-3seed-benchmark.png)

### 2. 2D PushT (`DiffusionPolicy`, 50 fixed seeds, T4)

Same 4-arm setup, 20k steps (`seed 42`, `0` false positives, `45` spikes + `24` tail mismatches rescued). RoboData reached **69.3%** mean max IoU at 15k (`67.8%` at 20k, `88.4%` of the clean ceiling) with smoother control (`599.5` vs `616.3` raw and `660.5` drop-only).

![2D PushT 4-arm DiffusionPolicy benchmark](docs/assets/pusht-2d-benchmark.png)

### 3. Real 6-DoF SO-101 (`ACTPolicy`, `480×640` dual-cam, 10 held-out episodes)

Zero-label curation got **93.3% F1** (`TP=14, FP=0, FN=2`) and rescued `11` spikes + `6` tail shortfalls. At 8k steps on 10 untouched real episodes, RoboData beat **Drop-Only on all 4 metrics** (`L1 4.59° vs 4.80°`, `RMSE 7.67° vs 8.09°`, `p99 29.17° vs 31.27°`, `accel 492.6 vs 504.2 deg/s²`) and lowered tail errors vs. **Raw Dirty** (`RMSE 7.67° vs 7.81°`, `p99 29.17° vs 30.58°`).

> **Honest note:** Raw dirty data scored `4.40°` on open-loop mean L1 (close to clean's `4.32°`), because L1 behaves like a median and shrugs off rare spikes. Those same spikes still show up in `RMSE` / `p99` and blow up in closed-loop rollouts like ALOHA above.

![Real SO-101 4-arm ACTPolicy benchmark](docs/assets/so101-real-benchmark.png)

### 4. Format conversion speed (`640×480` → LeRobot v3.0, Colab L4)

| Input format | Throughput | Wall time | Max PTS drift | `LeRobotDataset` check |
| :--- | ---: | ---: | ---: | :---: |
| ALOHA HDF5 (dual-cam) | 58.6 img/s | 13.66 s | 0.000 s | Pass (`len=400`) |
| RLDS (`.tfrecord.gz`) | 50.3 img/s | 7.95 s | 0.000 s | Pass (`len=400`) |
| ROS 2 `.mcap` | 48.6 img/s | 8.22 s | 0.000 s | Pass (`len=400`) |
| ROS 1 `.bag` (`bz2`) | 62.1 img/s | 6.44 s | 0.000 s | Pass (`len=400`) |

**Reproduce it yourself:** [Full stats & CIs](docs/BENCHMARKS_CLOUD.md) · [![Open ALOHA Notebook](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/blob/main/notebooks/colab_01_aloha_and_export_bench.ipynb) · [PushT notebook](https://colab.research.google.com/github/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/blob/main/notebooks/colab_02_pusht_diffusion.ipynb) · [SO-101 notebook](https://colab.research.google.com/github/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/blob/main/notebooks/colab_03_so101_real_vla.ipynb)

---

## What it does

- **Opens 6 formats read-only, without heavy runtimes.** LeRobot v2/v3, HuggingFace Hub repos, HDF5 (episode or per-frame), pure-Python RLDS (no TensorFlow), pure-Python ROS 2 `.mcap`, and pure-Python ROS 1 `.bag` (no ROS 1 install, and recovers unindexed crashed bags).
- **Fixes what's worth saving.** Runs 17 deterministic/teleop checks plus basic outcome triage (aborted runs, missed grasps, terminal-pose outliers). Linearly patches isolated 1-frame spikes, trims tail-frame mismatches between cameras and joint logs, cuts leading/trailing idle dead-zones, and asks before dropping `≥ 20%` of a set.
- **Fast browser review (`EN / 中文`).** Guided 4-step view for quick cleanup, or switch to Pro Mode for `0.5x–5x` native-ratio multi-cam playback, 60 fps `uPlot` joint curves, interactive 3D EEF/PCA trajectories, Turbo/Inferno depth colormaps, keyboard trimming, and `C`-key subtask splitting.
- **Clean export, transforms & safe merging.** Export to **LeRobot v3.0**, **LeRobot v2.1**, or **ALOHA HDF5** with recomputed `meta/stats.json` (including `q01/q99` and online RGB stats), FPS resampling, resize/crop, `deg ↔ rad`, `abs ↔ delta`, batch queue templates, and `safe_sharded` merging to avoid `FrameTimestampError`.
- **Optional catalog & VLM helper.** Index datasets across local drives or a NAS with parent → child lineage from `QUALITY_REPORT.json`. Hook up any OpenAI-compatible vision model (local Ollama/vLLM or Qwen-VL/Gemini) for 2×2 keyframe triage, subtask hints, and text search — or leave it unconfigured and stay 100% offline.

---

## How it fits next to other tools

| | Ad-hoc scripts | LeRobot CLI | Cloud platforms | **RoboData (MIT)** |
| :--- | :--- | :--- | :--- | :--- |
| Where data lives | Local | Local | Uploaded to cloud | **Local, read-only on source** |
| Formats | Whatever you wrote | LeRobot only | Vendor-dependent | **LeRobot v2/v3, HF, HDF5, RLDS, MCAP, ROS 1 bag** |
| Triage & repair | Manual spot checks | Basic schema | Web player | **17 rules + spike/tail rescue + `0.5x–5x` UI** |
| Multi-day merge | Fragile | Can hit `#5576/#3177` | Platform export | **`safe_sharded` merge + fresh `stats.json`** |

**Current limits:** RoboData is a single-machine desktop/localhost tool (no hosted multi-user server — share JSON recipes or exported folders via Git/NAS). Tested on **Python 3.10–3.12** across Windows, macOS (Apple Silicon), and Ubuntu/SSH.

---

<details>
<summary>17 built-in quality checks (<code>RULE_VERSION = 1.0.0</code>)</summary>

- **Tabular & timing (8):** `required_fields`, `row_count`, `episode_identity`, `vector_shape`, `numeric_finite`, `frame_index`, `timestamp_monotonic`, `timestamp_interval`
- **Physical signals (2):** `signal_non_static`, `signal_step_spike`
- **Video integrity (3 per camera):** `video_decode`, `video_frame_count`, `video_timestamp_mapping`
- **Teleop quality (4):** `head_tail_idle`, `high_action_jerk`, `gripper_chatter`, `camera_blackout_or_freeze`

Thresholds adapt per channel via robust `p95–p05` span and median step size, so they work across radians, degrees, and meters without tuning. Override explicitly when you need hard robot caps:

```bash
robodata check --data-root ./my_robot_v3 --max-step-delta 0.5 --fail-on-incomplete --format sarif
```

</details>

<details>
<summary>Speed &amp; public HuggingFace dataset audit</summary>

- **9 pinned HuggingFace LeRobot v3.0 sets** (`389` episodes / `84,566` frames): every set opened zero-copy in **`< 500 ms`** (max `478 ms`). **21.3%** (`83/389`) had trimmable idle ends (`13.8%` in `lerobot/svla_so101_pickplace`, `47.6%` in a community SO-101 set), plus real camera freezes and tactile spikes. See [docs/PUBLIC_STUDIO_AUDIT.md](docs/PUBLIC_STUDIO_AUDIT.md).
- **1,000-episode load test** (`100k` frames): **`1.43 s`** load, **`+38.3 MB`** RSS, **`0.12 ms`** episode switch. See [docs/UX_QA_REPORT_V120.md](docs/UX_QA_REPORT_V120.md).

</details>

<details>
<summary>Use as a GitHub Action CI gate</summary>

```yaml
- uses: MAHONGHAO1/Embodied-AI-Data-Processing-Platform@main
  with:
    data-root: datasets/my-lerobot-run
    source: so100
    format: sarif
    fail-on-incomplete: "true"
```

Exit codes: `0` pass · `2` load error · `3` data issue · `4` incomplete (`--fail-on-incomplete`) · `1` runner error (`--format junit|sarif`).

</details>

---

## Docs

[Cloud Benchmarks](docs/BENCHMARKS_CLOUD.md) · [Rules](docs/RULES.md) · [Data Contract](docs/DATA_CONTRACT.md) · [Adapters](docs/ADAPTER_CONTRACT.md) · [CI Gate](docs/CI_INTEGRATION.md) · [Docker](docs/DOCKER.md) · [Changelog](CHANGELOG.md) · [MIT License](LICENSE)
