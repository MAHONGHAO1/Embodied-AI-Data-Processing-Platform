# RoboData

**Don't burn a night of GPU time only to discover bad demos hiding in your folder.**

**English (Default)** | [简体中文](README.zh-CN.md)

[![CI](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml/badge.svg)](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/robodata-workbench.svg)](https://pypi.org/project/robodata-workbench/)
[![Python 3.10–3.12](https://img.shields.io/badge/python-3.10--3.12-blue.svg)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Live Page](https://img.shields.io/badge/page-mahonghao1.github.io%2Frobodata-1677ff.svg)](https://mahonghao1.github.io/robodata/)

I built RoboData after losing too many training runs to quiet teleoperation bugs — a frozen camera here, a single-frame encoder spike there, half a minute of dead air before the arm moves, or an MP4 timestamp crash when merging two days of LeRobot logs.

It runs locally and **never edits your original files**. Point it at a folder to bubble the worst episodes to the top, save the ones worth fixing instead of deleting everything, scrub multi-camera footage at 4×/5× without freezing, and export clean data for training.

- **Measured against just deleting bad runs:** On 3D bimanual ALOHA (3 seeds of official LeRobot `ACTPolicy`), raw dirty data peaked at **`20.0%`**, dropping every noisy episode hit `42.0%`, and RoboData auto-rescue reached **`48.0%`** — **`+6.0 pp` ahead of drop-only on every single seed** (`39.2%` vs. `30.8%` averaged across all checkpoints).
- **Leaves your training environment alone:** Pure-Python readers for **LeRobot v2/v3, HuggingFace repos, HDF5, RLDS (no TensorFlow), ROS 2 `.mcap` (with dual-arm multi-topic alignment), and ROS 1 `.bag` (no ROS 1; recovers unindexed crashed bags)**. All 9 public HF sets open in **`< 0.5 s`**; `1,000` episodes load in `1.43 s` (`+38.3 MB` RAM).
- **One isolated command (`v2.1`):** Bundles the lightweight `EN / 中文` browser Studio (~890 KB dist) with smooth 4×/5× playback, before/after spike repair curve overlays, parallel multi-core export, a Canvas 3D trajectory widget, and an optional vision-model helper that still works offline.

![RoboData Studio 15-second live workflow demo](docs/assets/robodata-studio-demo.gif)
*15-second walkthrough: open a folder read-only → run 17 checks → patch a spike with the before/after curve overlay → export without copying raw videos.*

![Same-seed 3D ALOHA 2x2 closed-loop comparison on held-out pose #1042](docs/assets/aloha-3d-2x2-eval1042.gif)
*Same held-out pose (`#1042`), side by side: top row raw dirty and drop-only both drop the handover; bottom row RoboData auto-rescue and the clean ceiling both finish cleanly.*

```bash
# Recommended: isolated install (never touches your ROS 2 / PyTorch / numpy 1.26 env)
uv tool install "robodata-workbench[all]"   # or: pipx install "robodata-workbench[all]"
robodata open demo                          # opens a bundled 2.16 MB real SO-101 sample offline
robodata open /path/to/data                 # opens your folder read-only (source files stay untouched)
```

<details>
<summary>pip install, safe multi-day merge command, smaller extras &amp; upgrading</summary>

Prefer `pip`? Drop it into its own virtualenv (supports `numpy>=1.26,<3` and `pyarrow>=16,<26`):

```bash
pip install "robodata-workbench[all]"
```

Merge separate LeRobot sessions without hitting `lerobot#5576` / `#3177` timestamp errors:

```bash
robodata merge ./day1_am ./day2_pm -o ./merged_v3 \
  --camera-remap 1:observation.images.cam_top=observation.images.cam_high \
  --min-frames 16 --val-ratio 0.1
```

- `pip install robodata-workbench` — CLI checks only
- `pip install "robodata-workbench[web]"` — CLI + browser Studio (no Node.js required)
- `pip install "robodata-workbench[formats]"` — adds pure-Python `h5py`, `mcap`, and `mcap-ros2-support`
- `pip install --upgrade --force-reinstall --no-cache-dir "robodata-workbench[all]"` — clean upgrade (keeps `exports/` untouched and clears stale caches)

</details>

---

## 1. Why repair noisy demos instead of just deleting them?

Deleting every bumpy episode is the easy shortcut — until you look up and realize half an afternoon of teleop just vanished.

To check if rescuing is genuinely worth it, I trained **unmodified official HuggingFace LeRobot** policies (`ACTPolicy` / `DiffusionPolicy`) on cloud GPUs and included a **Fair Drop-Only baseline (Arm D)**: it trims the exact same idle lead-in/out frames as RoboData, then simply deletes every episode containing a spike, camera tail mismatch, or hard fault. Cleaning ran with **zero ground-truth labels**.

### 3D Bimanual ALOHA — 3 Seeds

| How training data was prepared | Kept eps | Best success | By seed (`42 / 102 / 202`) | Overall avg | At 10k steps | Jitter ↓ |
| :--- | ---: | ---: | :---: | ---: | ---: | ---: |
| **A · Raw dirty** | 56 | 20.0% ± 3.5% | `22% / 22% / 16%` | 11.8% | 12.0% | 45.1 rad/s² |
| **D · Fair drop-only** | 26 | 42.0% ± 10.0% | `42% / 32% / 52%` | 30.8% | 28.7% | 37.3 rad/s² |
| **B · RoboData auto-rescue** | **40** | **48.0% ± 10.0%** | **`48% / 38% / 58%`** | **39.2%** | **42.0%** | **37.9 rad/s²** |
| **C · Clean ceiling** | 40 | 56.0% ± 12.0% | `56% / 44% / 68%` | 48.7% | 51.3% | 35.5 rad/s² |

In plain terms: training straight on dirty data barely works (`11.8%` average). Deleting every flawed run gets you most of the way back, but tossing 14 fixable recordings leaves only 26 demos — slower convergence, lower ceiling. RoboData fixed 8 spikes and 6 tail mismatches in **`36.8 s`** (zero missed hard faults, zero false drops), finished **`+6.0 pp` ahead of drop-only on all three seeds**, and recovered **`85.7%`** of clean peak performance.

> <sub>Protocol & stats: official `ACTPolicy` (`480×640`, NVIDIA L4 `bf16`, `20,000` steps × 3 seeds, evaluated every `5k` on 50 fixed poses; `N = 150`/ckpt, `600` across `5k–20k`; curated with `v1.6.1`, sharing the same 17 rules in `v2.1`). Zero-label fault detection hit `100% F1` (`16/16, FP=0`). Two-sided Wilcoxon: vs. raw `p = 9.61e-8` (peak) / `p = 3.54e-28` (all); vs. drop-only `p = 0.208` (peak) / `+8.3 pp, p = 4.64e-4` (all) / `+13.3 pp, p = 0.0039` (10k); vs. clean `p = 0.077` (peak).</sub>

![3-seed 3D Bimanual ALOHA learning curve, peak success, and smoothness](docs/assets/aloha-3d-3seed-benchmark.png)

### 2D PushT & Real 6-DoF SO-101

- **2D PushT (`DiffusionPolicy`, 50 fixed seeds, 20k steps, T4):** Zero false drops (`FP = 0`), saving `45` spikes and `24` tail shortfalls. Mean max IoU hit **`69.3%`** at 15k (`67.8%` at 20k, `88.4%` of clean) vs. `55.1% / 60.7%` raw and `61.4% / 59.2%` drop-only, with smoother output (`599.5` vs. `616.3 / 660.5`).
- **Real 6-DoF SO-101 (`ACTPolicy`, dual-cam `480×640`, 8k steps, 10 untouched episodes):** `93.3% F1` (`TP=14, FP=0, FN=2`), rescuing `11` spikes and `6` tail shortfalls. Beat **drop-only on all 4 metrics** (`L1 4.59° vs 4.80°`, `RMSE 7.67° vs 8.09°`, `p99 29.17° vs 31.27°`, jitter `492.6 vs 504.2 deg/s²`) and lowered tail errors vs. **raw dirty** (`RMSE 7.67° vs 7.81°`, `p99 29.17° vs 30.58°`).
  > **A sneaky takeaway:** If you only stare at open-loop mean `L1`, dirty data (`4.40°`) looks nearly identical to clean (`4.32°`) — `L1` behaves like a median and shrugs off sparse outliers. Check `RMSE` and the worst 1% (`p99`) and the spikes jump right back out; once you run closed-loop like ALOHA, one twitch breaks the whole episode.

<details>
<summary>Expand PushT &amp; real SO-101 3-panel charts</summary>

![2D PushT 4-arm DiffusionPolicy benchmark](docs/assets/pusht-2d-benchmark.png)

![Real SO-101 4-arm ACTPolicy benchmark](docs/assets/so101-real-benchmark.png)

</details>

> **Synthetic vs. native real faults:** Public simulation benchmarks are hand-curated before release (`lerobot/pusht` scores `100.0`, `aloha_sim` scores `99.5`), so controlled injection is needed to measure closed-loop causality. Real `lerobot/svla_so101_pickplace` natively carries `13.8%` idle ends and `3` real single-frame spikes; zero-injection native checks are tracked in [docs/BENCHMARKS_CLOUD.md](docs/BENCHMARKS_CLOUD.md).

### 4-format `640×480` export speed (Colab L4)

| Input format | Speed | Wall time | Max PTS drift | `LeRobotDataset` readback |
| :--- | ---: | ---: | ---: | :---: |
| ALOHA HDF5 (dual-cam) | 58.6 img/s | 13.66 s | 0.000 s | Pass (`len=400`) |
| RLDS (`.tfrecord.gz`, no TF) | 50.3 img/s | 7.95 s | 0.000 s | Pass (`len=400`) |
| ROS 2 `.mcap` (pure Python) | 48.6 img/s | 8.22 s | 0.000 s | Pass (`len=400`) |
| ROS 1 `.bag` (`bz2`, no ROS 1) | 62.1 img/s | 6.44 s | 0.000 s | Pass (`len=400`) |

*Note: `v2.1.2` added multi-core parallel export locally — on a 16-core machine, ALOHA HDF5 runs `3.12×` faster, LeRobot v2.1 `2.22×`, and transformed v3.0 `1.78×`.*

**Reproduce it:** [Full stats & CIs](docs/BENCHMARKS_CLOUD.md) · [![Open ALOHA Notebook](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/blob/main/notebooks/colab_01_aloha_and_export_bench.ipynb) · [PushT notebook](https://colab.research.google.com/github/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/blob/main/notebooks/colab_02_pusht_diffusion.ipynb) · [SO-101 notebook](https://colab.research.google.com/github/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/blob/main/notebooks/colab_03_so101_real_vla.ipynb)

---

## 2. Six real bugs that shaped the design

Almost every interesting part started as the obvious naive implementation and broke the first time I fed it messy robot logs. Opening runs in two read-only passes so you never wait on video decoding just to browse:

```mermaid
flowchart LR
    IN["6 read-only inputs: LeRobot / HF / HDF5 / RLDS / MCAP / ROS1 bag"]
    S1["Pass 1 · tables first: PyArrow + NumPy, opens under 0.5 s"]
    S2["Pass 2 · background video scan: decode, freezes and sync streamed live"]
    Q["Check and fix: 17 rules / peer triage / 1-frame spike patch / tail align"]
    OUT["Safe output: hardlinked merge / LeRobot v3·v2.1·HDF5 / fresh stats.json"]
    IN --> S1 --> Q
    IN --> S2 --> Q
    Q --> OUT
```

1. **A plain 95th-percentile spike check blinds itself on short clips** ([spike_repair.py](robodata/studio/spike_repair.py) · [channel_semantics.py](robodata/studio/channel_semantics.py))
   On an 8-frame episode, one big spike pulls the cutoff right up with it and slips past undetected. RoboData sets jump-and-snap-back candidates aside *before* estimating normal step speed, and only patches isolated single frames — multi-frame glitches stay flagged in red instead of invented. In `v2.1`, quaternions use SLERP, Euler angles take the shortest arc, discrete grippers are never blended into fake half-open states, and you can toggle a before/after diff overlay right on the plot.

2. **Valid files can still be failed grasps** ([outcome_triage.py](robodata/studio/outcome_triage.py))
   Clean timestamps don't mean the robot picked up the cube. Comparing peer episodes of the same task floats obvious outliers — unusually short aborts, untouched grippers, frantic final re-grasps, and ending poses far from their nearest `k-NN` neighbors (so multi-zone tasks don't trigger false alarms) — to the top. **Ranked first, never auto-deleted.**

3. **Merging two days of MP4s wrecks timestamps** ([merge.py](robodata/studio/merge.py))
   Recordings from separate days often carry mismatched time bases (`1/15360` vs. `1/90000`), so blindly concatenating them triggers `FrameTimestampError` (`lerobot#5576` / `#3177`). Instead of stitching video streams together, `safe_sharded` writes zero-copy hardlinked shards, remaps renamed cameras (`cam_top` → `cam_high`), and rebuilds `meta/stats.json`.

4. **Inspecting a bag shouldn't trash your CUDA box** ([ros1_bag_loader.py](robodata/studio/ros1_bag_loader.py) · [rlds_loader.py](robodata/studio/rlds_loader.py) · [mcap_mapping.py](robodata/studio/mcap_mapping.py))
   Nobody wants to install ROS 1 or 2 GB of TensorFlow just to peek inside a folder. Pure-Python readers parse RLDS TFRecords and ROS 1 `.bag` chunks directly — including sequential recovery for unindexed bags killed mid-recording with `Ctrl+C`. `v2.1.3` also scans nested `ros2 bag` folders and aligns dual-arm multi-topic `.mcap` streams to the camera clock (so 200 Hz joints stop duplicating 15 Hz images 13×).

5. **Scrubbing multiple cameras at 4×/5× loves to freeze browsers** ([LatestFrameImage.tsx](frontend/src/studio/components/LatestFrameImage.tsx) · [useStudioPlayback.ts](frontend/src/studio/useStudioPlayback.ts))
   Swapping `<img src>` every 16 ms cancels in-flight frames and jams HTTP/1.1's 6-socket pool; hammering `<video>.currentTime` stalls hardware decoders. `v2.1.0` fixes both with a single-flight offscreen image loader that skips stale frames, shared multi-camera HDF5 read warmup, and `!seeking` cooldown guards on MP4 sync.

6. **3D trajectory view and an AI helper that stay lightweight and optional** ([spatial_viz.py](robodata/studio/spatial_viz.py) · [vlm_engine.py](robodata/studio/vlm_engine.py))
   Rather than bundling Three.js, the 3D view is an offscreen-cached Canvas paired with NumPy depth colormaps. The vision-model helper talks plain OpenAI-compatible REST (local Ollama / vLLM, Qwen-VL, or Gemini) and packs 4 keyframes into one 2×2 grid (~75% fewer tokens). Leave the API key blank and it falls back to offline heuristics.

---

## 3. What the app actually looks like

Captured locally on the bundled 2.16 MB real SO-101 sample (`EN` and `中文` switch inside the UI; stills are from `v2.0.1`, while `v2.1` further tightened the top bar into one **Toolbox** menu, dropped `12,000+` lines of legacy code, and shrank frontend assets to ~890 KB):

**1. Pro Mode — worst runs ranked left, synced dual cameras center, frame-101 spike flagged in red, draggable 3D path & depth colormap right (`113 ms` open)**
![RoboData Pro Mode with 3D PCA trajectory and Turbo colormap](docs/assets/studio-v201-pro-3d.png)

**2. Overview (default page) — auto-trim and spike repair start checked; drop-anomalies stays unchecked so nobody nukes good teleop by accident**
![RoboData guided overview and 17-rule status board](docs/assets/studio-v201-overview.png)

**3. Optional AI helper — wire up Ollama, vLLM, Qwen-VL, or Gemini, or skip the key and search offline**
![RoboData VLM assistant in offline kinematic fallback mode](docs/assets/studio-v201-vlm-triage.png)

<details>
<summary>10-second animated English workflow clip</summary>

![RoboData Studio English demo workflow](docs/assets/studio-demo-en.gif)

</details>

| | Ad-hoc scripts | LeRobot CLI | Cloud platforms | **RoboData (MIT)** |
| :--- | :--- | :--- | :--- | :--- |
| Where data lives | Local | Local | Uploaded | **Local, source untouched** |
| Formats | One script each | LeRobot only | Vendor-dependent | **LeRobot v2/v3, HF, HDF5, RLDS, MCAP, ROS 1 bag** |
| Review & repair | Manual spot checks | Schema checks | Web player | **17 checks + spike/tail rescue + 3D view + optional VLM** |
| Merge & export | Fragile concat | Can hit `#5576/#3177` | Platform export | **Hardlinked merge + v3.0 / v2.1 / HDF5 + parallel export** |

**Honest limits:** Single-machine local tool, no hosted multi-user backend (share `recipe.json` files, a NAS folder, or exported packs with teammates). Tested on **Python 3.10–3.12** across Windows, macOS (Apple Silicon), and Ubuntu.

---

## 4. Roadmap & community

Next up: a **Python SDK & HuggingFace quality badge (`v2.2`)**, **declarative multi-source mixing + `robodata watch` (`v2.3–v2.4`)**, and **Eval-to-Data rollout failure triage (`v3.0`)**.

- **Full roadmap:** [docs/ROADMAP.md](docs/ROADMAP.md)
- **Want a free audit on a public dataset or support for your robot's HDF5 / MCAP layout?** Drop it in [GitHub Discussions](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/discussions) or an [Issue](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/issues) — happy to help wire it up.
- **Want to add a preset or check rule?** See [CONTRIBUTING.md](CONTRIBUTING.md).

<details>
<summary>Chinese Community Group / 中文具身数据交流群（小红书扫码加入）</summary>

打开 **小红书** 扫描下方二维码加入 **「具身数据交流群」**（有效期至 `2027-01-08`，永久讨论入口见 [Discussions #24 免费数据集体检](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/discussions/24) 与 [Discussions #25 v2.2 投票](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/discussions/25)）：

<img src="docs/assets/community-xhs-group-qr.jpg" alt="Xiaohongshu Embodied Data Community Group QR" width="220" />

</details>

---

<details>
<summary>17 built-in checks, 9-dataset HF audit &amp; GitHub Action CI gate</summary>

- **Tables & timing (8):** `required_fields`, `row_count`, `episode_identity`, `vector_shape`, `numeric_finite`, `frame_index`, `timestamp_monotonic`, `timestamp_interval`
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
