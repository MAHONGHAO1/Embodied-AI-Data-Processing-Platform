<!-- Copywriting note: Keep plain first-person voice, real evidence, and honest boundaries. Avoid marketing buzzwords on future updates. -->
# RoboData

**Don't burn a night of GPU time only to find bad robot demos hiding in your folder.**

[简体中文（默认）](README.md) | **English**

[![CI](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml/badge.svg)](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/robodata-workbench.svg)](https://pypi.org/project/robodata-workbench/)
[![Python 3.10–3.12](https://img.shields.io/badge/python-3.10--3.12-blue.svg)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Interactive Showcase](https://img.shields.io/badge/interactive-mahonghao1.github.io%2Frobodata-c43c1c.svg)](https://mahonghao1.github.io/robodata/)

I built RoboData (`v2.4.4`) after losing too many imitation-learning runs to quiet teleoperation data bugs.

When you finish recording a few hundred real-robot episodes, a handful almost always hide frozen cameras, blurry frames, 1-frame sensor spikes, state–action lag, or half a minute of dead air before the arm moves. And when you merge two days of LeRobot logs, MP4 timestamp seams love to blow up training.

RoboData runs locally and **never modifies your source files**—it surfaces the worst episodes first, repairs what can be safely saved using physical/geometric math, lets you review at 4×/5× across cameras, and exports clean datasets via zero-copy hardlinks. Want to see how the scorer behaves before installing? Try the [interactive showcase](https://mahonghao1.github.io/robodata/) right in your browser.

![RoboData Studio 15-second live workflow](docs/assets/robodata-studio-demo.gif)
*15-second clip: open a folder read-only → 23 checks float bad episodes to the top → patch spikes with before/after curve overlay → zero-copy export.*

![3D Bimanual ALOHA 2x2 closed-loop rollout comparison (#1042)](docs/assets/aloha-3d-2x2-eval1042.gif)
*Same held-out scene (`#1042`), side by side (official LeRobot `ACTPolicy`): top row raw dirty and drop-only both fail the handover; bottom row RoboData auto-rescue and the clean ceiling both complete it cleanly.*

```bash
# Recommended: isolated install so it never touches your ROS 2 / PyTorch / numpy 1.26 env
uv tool install "robodata-workbench[all]"   # or: pipx install "robodata-workbench[all]"
robodata open demo                          # open the bundled 2.16 MB real SO-101 sample offline
robodata open /path/to/data                 # open your own folder read-only (source files untouched)
robodata desktop-shortcut                   # optional: zero-console desktop icon that opens a standalone app window
```

<details>
<summary>pip install, multi-day safe merge, double-click launchers, and clean upgrade</summary>

Compatible with `numpy>=1.26,<3` and `pyarrow>=16,<26` (CI covers Python 3.10 + `numpy 1.26` floor):

```bash
pip install "robodata-workbench[all]"
```

Merge multi-day LeRobot logs without hitting `lerobot#5576` / `#3177` timestamp crashes:

```bash
robodata merge ./day1_am ./day2_pm -o ./merged_v3 \
  --camera-remap 1:observation.images.cam_top=observation.images.cam_high \
  --min-frames 16 --val-ratio 0.1
```

- `pip install robodata-workbench` — CLI quality gate only
- `pip install "robodata-workbench[web]"` — CLI + browser workbench (no Node.js needed)
- `pip install "robodata-workbench[formats]"` — pure-Python `h5py`, `mcap`, `mcap-ros2-support`
- `launchers/` includes double-click launchers for Windows (`.bat`) and macOS (`.command`) that launch a chromeless standalone app window with zero console box and clean 15s auto-shutdown on close (also available via `robodata open --app`)
- `pip install --upgrade --force-reinstall --no-cache-dir "robodata-workbench[all]"` — clean upgrade (keeps `exports/`)

</details>

---

## 1. Why ad-hoc scripts and existing viewers fall short

If you train ACT, Diffusion Policy, or VLA models, you have probably hit these four walls:

1. **Inspecting logs shouldn't wreck your training box:** Data arrives as LeRobot v2/v3, HuggingFace repos, HDF5, RLDS, ROS 2 `.mcap`, or legacy ROS 1 `.bag`. Installing TensorFlow or ROS 1 just to inspect a folder routinely breaks pinned PyTorch / CUDA / ROS 2 environments.
2. **Real teleop is too expensive to throw away on a 1-frame glitch:** Dropping an entire episode because one encoder spiked or one camera ended two frames early throws away 98% good data.
3. **Valid files still poison policies:** Logs that pass schema checks still hide control lag, actuator stalls, blurry/occluded cameras, failed grasps, and multi-modal action conflicts—burning hours of GPU time before you discover the arm just freezes.
4. **Multi-day merges crash on MP4 time bases:** Naive concatenation of Monday and Tuesday videos triggers `FrameTimestampError` right at the seam.

| | Foxglove / Rerun | Ad-hoc Scripts | Official LeRobot CLI | Cloud Platforms | **RoboData (MIT)** |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Where data lives** | Local | Local | Local | Multi-GB upload | **100% local, strictly read-only** |
| **Formats** | Logs / MCAP | One-off per rig | LeRobot only | Vendor-locked | **LeRobot v2/v3, HF, HDF5, RLDS, MCAP, ROS 1 bag** |
| **Embodied QC** | Visual playback only | Fragile thresholds | Basic schema check | Basic web player | **23 physics/vision checks + action conflict + 2D coverage** |
| **Handling bad frames** | View-only | Usually drops whole ep | Drops whole ep | Manual review | **SLERP spike fix + lag align + geo smooth + k-NN triage** |
| **Merge & export** | N/A | Error-prone concat | Hits `#5576/#3177` | Platform export | **Hardlinked shard merge + multi-core v3/v2.1/HDF5 + CI gate** |

---

## 2. What `v2.4.3` actually does for you

1. **Read 6 formats in pure Python + `1.94 s` 5,000-episode open**
   - Open RLDS without TensorFlow and ROS 1 `.bag` without ROS 1 (including sequential recovery of crashed unindexed bags). Dual-arm multi-topic ROS 2 `.mcap` aligns automatically to the primary camera clock.
   - Point "Scan Root" at nested OSS/drive folders and it groups every child dataset in `4.1 ms`. All 9 public HuggingFace datasets open under `0.5 s`; `5,000` dual-camera 14-DoF episodes / `200k` frames load in `1.94 s` (`22.9 MB` zero-copy arrays).
2. **23 physics & vision checks + zero-code custom rules**
   - Covers schema/timestamps, **state–action control lag** (auto-detects position vs. delta action space, and recognizes a cohort-wide `2–4` frame inherent servo lag as an informational blue badge instead of falsely penalizing every run), **actuator stalls**, **joint limit clipping** (presets for SO-101/ALOHA/Piper/Franka), **SPARC/LDJ smoothness**, **blur/exposure/occlusion**, **multi-modal action conflicts**, and an **8×8 2D workspace coverage heatmap**.
   - Define your own acceptance criteria in the browser (min duration, required cameras, joint bounds) and share them as plain safe JSON—no custom code execution.
   - Peer k-NN triage floats likely failed grasps and early aborts to the top—**never auto-deleting a single episode without your say.**
3. **Reversible repairs, curve overlays & lightweight team handoff**
   - Every trim and fix lives in a tiny `recipe.json` while originals stay read-only. Spike repair respects channel math: hemisphere-aligned SLERP for quaternions, shortest-arc unwrapping for Euler angles, and zero fake `0.5` states on binary grippers—with a toggleable Before/After overlay on the 60 fps waveform.
   - Includes one-click lag alignment, geometry-preserving smoothing, smooth 4×/5× multi-cam playback, a lightweight 3D trajectory widget, optional VLM helper (falls back offline with zero API keys), and conflict-protected recipe download/sidecar handoff between teammates.
4. **Zero-copy `~0.2 s` export & crash-free multi-day merges**
   - Logical LeRobot v3.0 export finishes in `~0.2 s` via video hardlinks (even when Parquet is rewritten for lag alignment or smoothing).
   - Multi-core parallel export to **LeRobot v3.0, v2.1, ALOHA HDF5, and Parquet** (`3.12×` faster HDF5 and `2.22×` faster v2.1 on 16 cores); `robodata merge` defaults to `safe_sharded` hardlinked shards with camera remapping and fresh `meta/stats.json`.
5. **Auditable HTML reports & GitHub Action CI gate**
   - Generate standalone HTML / Markdown / JSON acceptance reports or drop the built-in GitHub Action (`junit` / `sarif`) straight into CI.

---

## 3. Does rescuing really beat deleting? Cloud policy benchmarks

Deleting every flawed episode is the easy shortcut—until half an afternoon of real teleop vanishes. To test whether rescuing is actually worth it, I compared unmodified HuggingFace LeRobot policies (`ACTPolicy` / `DiffusionPolicy`) across raw dirty data, a fair **drop-only** baseline (Arm D: same idle trimming, drops every spiked/mismatched run), RoboData auto-rescue (**zero ground-truth labels**), and clean data.

### 1. 3D Bimanual ALOHA Cube Transfer (`ACTPolicy` · 3 seeds × 20k steps)

| Data preparation | Kept eps | Peak success (`5k–20k`) | By seed (`42 / 102 / 202`) | Avg `5k–20k` (`N=600`) | At `10k` | Accel RMS ↓ |
| :--- | ---: | ---: | :---: | ---: | ---: | ---: |
| **A · Raw dirty** | 56 | 20.0% ± 3.5% | `22% / 22% / 16%` | 11.8% | 12.0% | 45.1 rad/s² |
| **D · Fair drop-only** | 26 | 42.0% ± 10.0% | `42% / 32% / 52%` | 30.8% | 28.7% | 37.3 rad/s² |
| **B · RoboData auto-rescue** | **40** | **48.0% ± 10.0%** | **`48% / 38% / 58%`** | **39.2%** | **42.0%** | **37.9 rad/s²** |
| **C · Clean ceiling** | 40 | 56.0% ± 12.0% | `56% / 44% / 68%` | 48.7% | 51.3% | 35.5 rad/s² |

In plain terms: dirty data barely learns (`11.8%` avg); dropping helps a lot, but tossing 14 fixable runs leaves only 26 demos. RoboData fixed 8 spikes and 6 tail mismatches in **`36.8 s`** (`100%` fault F1, `0` false positives), finishing **`+6.0 pp` ahead of drop-only on every single seed**, **`+8.3 pp` across all checkpoints** (`p = 4.64e-4`), and **`+13.3 pp` at 10k** (`p = 0.0039`).

![3D Bimanual ALOHA 3-seed learning curves and peak success](docs/assets/aloha-3d-3seed-benchmark.png)

### 2. Three more checks (including zero-injection native real robot data, both sides shown)

- **2D PushT (`DiffusionPolicy`, 50 fixed seeds):** `0` false drops, 69 flawed episodes rescued, reaching **`69.3%`** peak coverage (`88.4%` of clean ceiling) with lower jitter than both dirty and drop-only.
- **Fault-injected Real 6-DoF SO-101 (`ACTPolicy`):** Beat drop-only on all 4 metrics (`L1`, `RMSE`, `p99`, jitter). Note a sneaky trap: open-loop `L1` alone hides rare spikes (dirty looks close to clean), while `RMSE` and worst-1% `p99` immediately expose the twitches that break closed-loop rollouts.
- **Zero-injection native real SO-101 (`lerobot/svla_so101_pickplace`, 3 seeds, `8k` steps, twin T4s):** No fake faults injected—kept `40/40` demos, patched `3` real single-frame spikes, trimmed `1,320` native idle border frames (`-13.7%`, score `89.8 → 97.8`).
  - **Inside the active motion window (`N=30`):** Improved `L1` (`4.67° → 4.58°`), **`RMSE` (`7.43° → 7.31°`, `p=0.045`)**, global `p99` (`27.34° → 26.59°`), and **jitter (`-3.48%`, `p=0.017`)** on `3/3` seeds.
  - **Honest trade-off:** On **untrimmed** full clips (~13% dead-air borders), raw sat tighter along the motionless ends (`L1 4.36° vs 4.55°`, `p=0.0017`), though RoboData stayed smoother (`-4.66%`, `p=0.0071`). Practical tip: if your deployment waits motionless for a start cue, keep a ~5-frame margin when trimming.
  - Bonus read-only audit on real haptic `TAPTIC` (`30` eps): isolated `98` single-frame spikes in `27/30` eps in `2.5 s` (`55.0 → 80.7`, leaving 5 multi-frame anomalies untouched).

<details>
<summary>Expand: Native SO-101 chart, 12-second local QC benchmark & 4 Colab notebooks</summary>

![Zero-injection native real SO-101 3-seed benchmark](docs/assets/so101-native-3seed-benchmark.png)

Reproduce the 6 new QC detectors locally in 12 s: `uv run --locked python scripts/bench_v220_qc_accuracy.py` ([full audit](docs/QC_BENCHMARK.md))

| Check | Measured result | Notes |
| :--- | :--- | :--- |
| **6 new QC detectors** (lag / stall / limit / blur / exposure / occlusion) | **`100.0%` Precision / Recall / F1 (`0` FP)** | Includes 0–1 frame servo & Delta-action negative controls; `20/20` lags realigned to `0` |
| **Geometry-preserving smoothing (SPARC)** | **`-3.151` → `-2.439` (`+0.713`)** | Quaternions stay unit-norm `1.0 ± 1e-4`; binary grippers untouched byte-for-byte |
| **8 real-robot datasets false-positive audit** | **`0` FP on healthy bimanual MCAP & real captures** | Separates inherent ~3-frame SO-101 servo lag without false blocks |
| **4 Colab notebooks** | [ALOHA](https://colab.research.google.com/github/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/blob/main/notebooks/colab_01_aloha_and_export_bench.ipynb) · [PushT](https://colab.research.google.com/github/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/blob/main/notebooks/colab_02_pusht_diffusion.ipynb) · [SO-101 Injected](https://colab.research.google.com/github/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/blob/main/notebooks/colab_03_so101_real_vla.ipynb) · [SO-101 Native](https://colab.research.google.com/github/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/blob/main/notebooks/colab_04_so101_native_real.ipynb) | [Full stats table](docs/BENCHMARKS_CLOUD.md) |

</details>

---

## 4. What the app looks like

**1. Overview Dashboard — 23 live rules, multi-modal action conflicts & 8×8 workspace coverage heatmap**
![RoboData overview dashboard](docs/assets/studio-v220-overview.png)

**2. Pro Mode — 4×/5× synced multi-cam, Before/After curve overlay, 3D PCA trajectory & depth colormap**
![RoboData Pro Mode with 3D trajectory and Turbo depth colormap](docs/assets/studio-v201-pro-3d.png)

---

## 5. When not to use RoboData

- **You need a multi-user cloud annotation SaaS:** RoboData is a single-machine / workstation local tool. Teams share lightweight `recipe.json` files, HTML reports, or standard exported datasets—no accounts, no cloud upload, no lock-in.
- **You need a hardware teleop recording driver:** RoboData covers everything between finished recordings and training ingestion, not live arm control.
- **Requirements:** Python `3.10–3.12`, CI tested on Windows, macOS (Apple Silicon), and Ubuntu.

---

## 6. Community & docs

- **Want a free audit on a public dataset or support for your rig's HDF5 / MCAP layout?** Drop it in [Discussions #24](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/discussions/24) or open an [Issue](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/issues).
- **Links:** [Interactive Showcase](https://mahonghao1.github.io/robodata/) · [简体中文 README](README.md) · [23 Rules Reference](docs/RULES.md) · [Cloud Benchmarks](docs/BENCHMARKS_CLOUD.md) · [QC Accuracy Audit](docs/QC_BENCHMARK.md) · [9 Public HF Audit](docs/PUBLIC_STUDIO_AUDIT.md) · [Roadmap](docs/ROADMAP.md) · [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md) · [MIT License](LICENSE)
