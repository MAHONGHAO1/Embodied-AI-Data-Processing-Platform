# RoboData

Inspect, repair, trim, and merge robot teleoperation datasets locally before burning GPU time on training.

**English (Default)** | [简体中文](README.zh-CN.md)

[![CI](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml/badge.svg)](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/robodata-workbench.svg)](https://pypi.org/project/robodata-workbench/)
[![Python 3.10–3.12](https://img.shields.io/badge/python-3.10--3.12-blue.svg)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Live Page](https://img.shields.io/badge/page-mahonghao1.github.io%2Frobodata-1677ff.svg)](https://mahonghao1.github.io/robodata/)

- **Policy gain (tested against fair drop-only):** Across 3 seeds of official LeRobot `ACTPolicy` on 3D ALOHA, zero-label repair raised peak transfer from **`20.0%` to `48.0%`** (`2.40×`, `p = 9.61e-8`), beat dropping faulty episodes (`42.0%`) by **`+6.0 pp` on every seed** at peak, and led by **`+8.3 pp`** across all 5k–20k checkpoints (`N = 600`, `p = 4.64e-4`).
- **Zero heavy runtimes, fast read-only open:** Pure-Python readers for **LeRobot v2/v3, HuggingFace repos, HDF5, RLDS (no TensorFlow), ROS 2 `.mcap`, and ROS 1 `.bag` (no ROS 1; recovers unindexed crashed bags)**. Opened 9 public HF sets in **`< 500 ms`** each; `1,000` episodes / 100k frames loaded in `1.43 s` (`+38.3 MB` RSS).
- **Single-command local delivery (`v2.1`):** One isolated install bundles the streamlined `EN / 中文` browser Studio (~890 KB dist, smooth 4×/5× multi-cam playback, dual-arm multi-topic MCAP auto-alignment, before/after spike repair diff overlay, 3D EEF/PCA trajectory canvas, multi-core parallel export, and an offline-capable VLM helper).

![RoboData Studio 15-second live workflow demo](docs/assets/robodata-studio-demo.gif)
*Live local Studio walkthrough: open dataset read-only → 17-rule inspection & triage → one-click geometric spike repair with before/after curve diff → zero-copy export with Before/After report.*

![Same-seed 3D ALOHA 2x2 closed-loop comparison on held-out pose #1042](docs/assets/aloha-3d-2x2-eval1042.gif)
*Held-out pose `#1042` rollout: top row raw dirty (Arm A) and drop-only (Arm D) both fail mid-task; bottom row RoboData auto-rescue (Arm B) and clean ceiling (Arm C) finish the full bimanual transfer.*

```bash
# Recommended: isolated install (never touches your ROS 2 / PyTorch / numpy 1.26 training env)
uv tool install "robodata-workbench[all]"   # or: pipx install "robodata-workbench[all]"
robodata open demo                          # opens a bundled 2.16 MB real SO-101 sample offline
robodata open /path/to/data                 # opens your local folder read-only (never edits source files)
```

<details>
<summary>pip install, safe merge snippet, optional installs &amp; clean upgrade</summary>

Or install via `pip` inside a dedicated virtualenv (supports `numpy>=1.26,<3` and `pyarrow>=16,<26`):

```bash
pip install "robodata-workbench[all]"
```

Merge multi-day LeRobot captures without hitting `lerobot#5576` / `#3177` timestamp errors:

```bash
robodata merge ./day1_am ./day2_pm -o ./merged_v3 \
  --camera-remap 1:observation.images.cam_top=observation.images.cam_high \
  --min-frames 16 --val-ratio 0.1
```

- `pip install robodata-workbench` — CLI checks only
- `pip install "robodata-workbench[web]"` — CLI + browser UI (no Node.js needed)
- `pip install "robodata-workbench[formats]"` — adds pure-Python `h5py`, `mcap`, and `mcap-ros2-support`
- `pip install --upgrade --force-reinstall --no-cache-dir "robodata-workbench[all]"` — clean upgrade (keeps `exports/` untouched and clears stale caches)

</details>

---

## 1. Benchmarks: Does repairing actually beat dropping bad episodes?

The fair engineering question isn't "is dirty data bad?" — it's **why repair spikes and tail-frame shortfalls instead of just deleting every noisy episode?**

We included a **Fair Drop-Only baseline (Arm D)** that trims the exact same idle regions and simply drops every episode with a spike, camera tail mismatch, or hard fault. All models below are **unmodified official HuggingFace LeRobot** policies (`ACTPolicy` / `DiffusionPolicy`), curated with **zero ground-truth labels** (the 3 tracks below ran on `v1.6.1`, sharing the same 17 deterministic rules and batch rescue actions shipped in `v2.1.0`).

### 3D Bimanual ALOHA — 3 Seeds (`ACTPolicy`, `480×640`, NVIDIA L4)

3 seeds (`42, 102, 202`) × 4 arms × `20,000` steps, evaluated every 5k steps on **50 fixed 3D cube poses** (`N = 150` rollouts/arm/checkpoint; `N = 600` across 5k–20k). Zero-label unrecoverable fault detection hit **`100% F1`** (`16/16`, `0` false positives) and rescued `8/8` spikes + `6/6` tail shortfalls in `36.8 s`.

| Arm | Train Eps | Peak Full Transfer (5k–20k) | By Seed (`42 / 102 / 202`) | Avg 5k–20k (`N=600`) | Matched 10k | Action Accel RMS ↓ |
| :--- | ---: | ---: | :---: | ---: | ---: | ---: |
| **A · Raw dirty** | 56 | 20.0% ± 3.5% | `22% / 22% / 16%` | 11.8% | 12.0% | 45.1 rad/s² |
| **D · Fair drop-only** | 26 | 42.0% ± 10.0% | `42% / 32% / 52%` | 30.8% | 28.7% | 37.3 rad/s² |
| **B · RoboData (auto-rescue)** | **40** | **48.0% ± 10.0%** | **`48% / 38% / 58%`** | **39.2%** | **42.0%** | **37.9 rad/s²** |
| **C · Clean ceiling** | 40 | 56.0% ± 12.0% | `56% / 44% / 68%` | 48.7% | 51.3% | 35.5 rad/s² |

- **vs. Raw dirty:** `2.40×` peak (`+28.0 pp`, Wilcoxon `p = 9.61e-8`) and `3.31×` across all checkpoints (`p = 3.54e-28`).
- **vs. Drop-only:** `+6.0 pp` on **all 3 seeds** at peak (`p = 0.208` at `N=150`), **`+8.3 pp` across 5k–20k** (`N=600`, `p = 4.64e-4`), and **`+13.3 pp` at 10k** (`p = 0.0039`).
- **vs. Clean ceiling:** recovered **`85.7%`** of clean peak performance (`p = 0.077`, no statistically significant gap at peak).

![3-seed 3D Bimanual ALOHA learning curve, peak success, and smoothness](docs/assets/aloha-3d-3seed-benchmark.png)

### 2D PushT & Real 6-DoF SO-101

- **2D PushT (official `DiffusionPolicy`, 50 fixed seeds, 20k steps, T4):** `0` false positives, rescuing `45` spikes and `24` tail shortfalls. Mean max IoU reached **`69.3%`** at 15k (`67.8%` at 20k, `88.4%` of clean ceiling) vs. `55.1% / 60.7%` raw and `61.4% / 59.2%` drop-only, with lower accel RMS (`599.5` vs `616.3 / 660.5`).
- **Real 6-DoF SO-101 (official `ACTPolicy`, `480×640` dual-cam, 8k steps, 10 untouched episodes):** `93.3% F1` (`TP=14, FP=0, FN=2`), rescuing `11` spikes and `6` tail shortfalls. Beat **Drop-only on all 4 metrics** (`L1 4.59° vs 4.80°`, `RMSE 7.67° vs 8.09°`, `p99 29.17° vs 31.27°`, `accel 492.6 vs 504.2 deg/s²`) and lowered tail errors vs. **Raw dirty** (`RMSE 7.67° vs 7.81°`, `p99 29.17° vs 30.58°`).
  > **Honest note:** Raw dirty data scored `4.40°` on open-loop mean `L1` (close to clean's `4.32°`), because L1 acts like a median and masks sparse spikes — the same outliers still show up in `RMSE / p99` and compound in closed-loop rollouts like ALOHA.

<details>
<summary>Expand PushT &amp; real SO-101 3-panel charts</summary>

![2D PushT 4-arm DiffusionPolicy benchmark](docs/assets/pusht-2d-benchmark.png)

![Real SO-101 4-arm ACTPolicy benchmark](docs/assets/so101-real-benchmark.png)

</details>

> **Synthetic injection vs. native real faults:** Official simulation benchmarks are pre-curated before release (`lerobot/pusht` scores `100.0`, `lerobot/aloha_sim_transfer_cube_human` scores `99.5`), so controlled fault injection is required to measure closed-loop causality. Meanwhile, real `lerobot/svla_so101_pickplace` scores `90.2` natively (`13.8%` idle ends + `3` real single-frame spikes); a 3-seed zero-injection native cleaning check (reporting both active-motion and full untrimmed windows plus stall ratio) is tracked in [docs/BENCHMARKS_CLOUD.md](docs/BENCHMARKS_CLOUD.md).

### 4-format `640×480` export throughput (Colab L4)

| Input format | Throughput | Wall time | Max PTS drift | `LeRobotDataset` readback |
| :--- | ---: | ---: | ---: | :---: |
| ALOHA HDF5 (dual-cam) | 58.6 img/s | 13.66 s | 0.000 s | Pass (`len=400`) |
| RLDS (`.tfrecord.gz`, no TF) | 50.3 img/s | 7.95 s | 0.000 s | Pass (`len=400`) |
| ROS 2 `.mcap` (pure Python) | 48.6 img/s | 8.22 s | 0.000 s | Pass (`len=400`) |
| ROS 1 `.bag` (`bz2`, no ROS 1) | 62.1 img/s | 6.44 s | 0.000 s | Pass (`len=400`) |

**Reproduce it:** [Full stats & CIs](docs/BENCHMARKS_CLOUD.md) · [![Open ALOHA Notebook](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/blob/main/notebooks/colab_01_aloha_and_export_bench.ipynb) · [PushT notebook](https://colab.research.google.com/github/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/blob/main/notebooks/colab_02_pusht_diffusion.ipynb) · [SO-101 notebook](https://colab.research.google.com/github/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/blob/main/notebooks/colab_03_so101_real_vla.ipynb)

---

## 2. Engineering design tradeoffs

RoboData splits inspection into a fast columnar pass and an async video pass, keeping source files strictly read-only:

```mermaid
flowchart LR
    IN["6 read-only inputs: LeRobot / HF / HDF5 / RLDS / MCAP / ROS1 bag"]
    S1["Stage-1 columnar scan: PyArrow + NumPy, open < 500 ms"]
    S2["Stage-2 async video scan: ThreadPool + PyAV + SSE"]
    Q["4-layer triage & repair: 17 rules / outcome heuristics / spike patch / tail align"]
    OUT["Verified output: safe_sharded merge / v3·v2.1·HDF5 / stats.json / lineage"]
    IN --> S1 --> Q
    IN --> S2 --> Q
    Q --> OUT
```

| Problem | Naive pitfall | What RoboData does instead | Code |
| :--- | :--- | :--- | :--- |
| **1-frame encoder spikes** | Full-sequence `p95` inflates itself on short episodes (e.g., 8 frames) and misses spikes; interpolating multi-frame faults fabricates physics | Excludes bilateral impulse candidates **before** estimating the per-channel median step; linearly interpolates **only isolated single-frame spikes**, flagging longer faults | [spike_repair.py](robodata/studio/spike_repair.py) |
| **Valid logs, failed grasps** | Integrity checks pass every structurally valid recording; auto-dropping on heuristics kills valid multimodal motions | Layer-3 peer statistics (`<38%` median length, `≥65%` peer gripper actuation with zero movement here, rapid final-25% re-grasps, `>4 MAD` terminal pose) — **ranks high, never auto-drops** | [outcome_triage.py](robodata/studio/outcome_triage.py) |
| **Multi-day merge crashes** | Concatenating MP4s with mixed `time_base` (`1/15360` vs `1/90000`) skews boundary PTS (`lerobot#5576`) and triggers `FrameTimestampError` (`#3177`) | Defaults to **`safe_sharded` hardlinked shards** (zero-copy, no re-encode), remaps camera keys (`#2326`), and recomputes fresh `meta/stats.json` | [merge.py](robodata/studio/merge.py) |
| **Heavy format runtimes** | Pulling 2 GB TensorFlow or ROS 1 Noetic breaks pinned CUDA training boxes | Pure-Python TFRecord / `Example` wire reader and `#ROSBAG V2.0` chunk parser, including sequential recovery of unindexed `Ctrl+C` crashed `.bag` files | [ros1_bag_loader.py](robodata/studio/ros1_bag_loader.py) · [rlds_loader.py](robodata/studio/rlds_loader.py) |
| **4×/5× multi-cam stalls** | Mutating `<img src>` every 16ms aborts in-flight frames and saturates HTTP/1.1's 6-socket pool; hammering `<video>.currentTime` locks hardware decoders | Single-channel offscreen image loader (`LatestFrameImage`) with automatic frame skipping, same-file multi-cam HDF5 cache warmup, and `!seeking` + 350ms cooldown video sync | [LatestFrameImage.tsx](frontend/src/studio/components/LatestFrameImage.tsx) · [useStudioPlayback.ts](frontend/src/studio/useStudioPlayback.ts) |
| **3D view & VLM bloat** | Three.js / vendor VLM SDKs inflate bundles; per-frame prompting burns tokens and breaks offline | Offscreen-cached Canvas 3D EEF / SVD-PCA + pure-NumPy Turbo/Inferno LUTs; OpenAI-compatible REST VLM (HTTPS + SSRF guard) with 4-frame `640×480` 2×2 montages (~75% fewer tokens) and offline fallback | [spatial_viz.py](robodata/studio/spatial_viz.py) · [vlm_engine.py](robodata/studio/vlm_engine.py) |

---

## 3. Studio screenshots & scope (`v2.1.0`)

Captured from RoboData Studio on the bundled 2.16 MB real SO-101 sample (`EN` and `中文` switch cleanly in-app; `v2.1.0` further streamlines the top bar into a unified **Toolbox** menu and 2-tier **General / Advanced** settings while cutting `12,000+` lines of legacy code and 90% of frontend dist bloat):

**1. Pro Mode — synced dual cameras, 6-DoF `uPlot` waveforms, `@101f` spike marker, 3D PCA trajectory & Turbo colormap (`113 ms` initial open)**
![RoboData Pro Mode with 3D PCA trajectory and Turbo colormap](docs/assets/studio-v201-pro-3d.png)

**2. Guided inspect overview — auto-trim & spike repair enabled by default; mass-drop left unchecked**
![RoboData guided overview and 17-rule status board](docs/assets/studio-v201-overview.png)

**3. Pluggable VLM helper — works with Ollama / vLLM / Qwen-VL / Gemini, or falls back offline with no API key**
![RoboData VLM assistant in offline kinematic fallback mode](docs/assets/studio-v201-vlm-triage.png)

<details>
<summary>10-second animated English workflow GIF</summary>

![RoboData Studio English demo workflow](docs/assets/studio-demo-en.gif)

</details>

| | Ad-hoc scripts | LeRobot CLI | Cloud platforms | **RoboData (MIT)** |
| :--- | :--- | :--- | :--- | :--- |
| Data location | Local | Local | Uploaded to cloud | **Local, read-only on source** |
| Formats | One-off per format | LeRobot only | Vendor-specific | **LeRobot v2/v3, HF, HDF5, RLDS, MCAP, ROS 1 bag** |
| Review & repair | Manual spot checks | Schema checks | Web player | **17 rules + spike/tail rescue + 3D view + optional VLM** |
| Merge & export | Fragile concat | Can hit `#5576/#3177` | Platform export | **`safe_sharded` merge + v3.0 / v2.1 / HDF5 + batch queue** |

**Limits:** Single-machine local tool with no hosted multi-user backend (share `recipe.json`, local/NAS catalog folders, or exported packs across teammates). Tested on **Python 3.10–3.12** across Windows, macOS (Apple Silicon), and Ubuntu.

---

## 4. Roadmap & Community

We are building RoboData into the neutral, local-first **Data-Centric Hub for Embodied AI** — evolving from fast dataset curation (`v2.1`) to a **Python SDK & HF Quality Badge (`v2.2`)**, **declarative multi-source dataset mixing + `robodata watch` (`v2.3–v2.4`)**, and **Eval-to-Data rollout failure triage (`v3.0`)**.

- **Read the full roadmap:** [docs/ROADMAP.md](docs/ROADMAP.md)
- **Want a free quality audit on your public dataset or support for your robot's HDF5 / MCAP layout?** Open a thread in [GitHub Discussions](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/discussions) or an [Issue](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/issues) — we actively help adapt real-robot formats!
- **Want to contribute a robot format preset or inspection rule?** See [CONTRIBUTING.md](CONTRIBUTING.md).

<details>
<summary>Chinese Community Group / 中文具身数据交流群（小红书扫码加入）</summary>

打开 **小红书** 扫描下方二维码加入 **「具身数据交流群」**（有效期至 `2027-01-08`，永久讨论入口见 [Discussions #24 免费数据集体检](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/discussions/24) 与 [Discussions #25 v2.2 投票](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/discussions/25)）：

<img src="docs/assets/community-xhs-group-qr.jpg" alt="Xiaohongshu Embodied Data Community Group QR" width="220" />

</details>

---

<details>
<summary>17 built-in checks, 9-dataset HF audit &amp; GitHub Action CI gate</summary>

- **Tabular & timing (8):** `required_fields`, `row_count`, `episode_identity`, `vector_shape`, `numeric_finite`, `frame_index`, `timestamp_monotonic`, `timestamp_interval`
- **Physical signals (2):** `signal_non_static`, `signal_step_spike`
- **Video integrity (3 / cam):** `video_decode`, `video_frame_count`, `video_timestamp_mapping`
- **Teleop quality (4):** `head_tail_idle`, `high_action_jerk`, `gripper_chatter`, `camera_blackout_or_freeze`
- **Public HF audit:** 9 pinned LeRobot v3.0 sets (`389` eps / `84,566` frames) all opened in `< 500 ms`; `21.3%` (`83/389`) had trimmable idle ends (`13.8%` in `lerobot/svla_so101_pickplace`, `47.6%` in a community SO-101 set). See [docs/PUBLIC_STUDIO_AUDIT.md](docs/PUBLIC_STUDIO_AUDIT.md).

```yaml
- uses: MAHONGHAO1/Embodied-AI-Data-Processing-Platform@main
  with:
    data-root: datasets/my-lerobot-run
    source: so100
    format: sarif
    fail-on-incomplete: "true"
```

Exit codes: `0` pass · `2` load error · `3` data anomaly · `4` incomplete (`--fail-on-incomplete`) · `1` runner error (`--format junit|sarif`).

</details>

---

## Docs

[简体中文文档](README.zh-CN.md) · [Roadmap](docs/ROADMAP.md) · [Contributing](CONTRIBUTING.md) · [Cloud Benchmarks](docs/BENCHMARKS_CLOUD.md) · [HF Audit](docs/PUBLIC_STUDIO_AUDIT.md) · [Rules](docs/RULES.md) · [Data Contract](docs/DATA_CONTRACT.md) · [CI Gate](docs/CI_INTEGRATION.md) · [Changelog](CHANGELOG.md) · [MIT License](LICENSE)
