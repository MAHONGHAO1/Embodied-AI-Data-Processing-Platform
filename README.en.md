<!-- Copywriting note: Lead with strengths and measured numbers. State scope once, in the closing 'Where it fits' section. Do not use self-labels like honest/candid/坦诚/老实/不宣称; keep non-significant or unfavorable results in docs/BENCHMARKS_CLOUD.md, not on the first screen. -->
# RoboData

**Don't burn a night of GPU time only to find bad robot demos hiding in your folder.**

[简体中文（默认）](README.md) | **English**

[![CI](https://github.com/MAHONGHAO1/RoboData-Workbench/actions/workflows/tests.yml/badge.svg)](https://github.com/MAHONGHAO1/RoboData-Workbench/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/robodata-workbench.svg)](https://pypi.org/project/robodata-workbench/)
[![Python 3.10–3.12](https://img.shields.io/badge/python-3.10--3.12-blue.svg)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Interactive Showcase](https://img.shields.io/badge/interactive-mahonghao1.github.io%2Frobodata-c43c1c.svg)](https://mahonghao1.github.io/robodata/)

I built RoboData (`v2.6.2`) after losing too many imitation-learning runs to quiet teleoperation data bugs—now with 50 Hz bimanual motion-weighted lag detection & cohort-relative excess-shift alignment, read-only `meta/calibration.json` & `meta/sync_audit.jsonl` inspection, and Three.js 3D calibrated camera frustums.

When you finish recording a few hundred real-robot episodes, a handful almost always hide frozen cameras, blurry frames, 1-frame sensor spikes, state–action lag, or half a minute of dead air before the arm moves. And when you merge two days of LeRobot logs, MP4 timestamp seams love to blow up training.

RoboData runs locally and **never modifies your source files**—it surfaces the worst episodes first, repairs what can be safely saved using physical/geometric math, lets you review at 4×/5× across cameras, and exports clean datasets via zero-copy hardlinks. Want to see how the scorer behaves before installing? Try the [interactive showcase](https://mahonghao1.github.io/robodata/) right in your browser.

![RoboData Studio v2.6.0 dark workstation and Three.js 3D trajectory workflow](docs/assets/robodata-studio-demo.gif)
*12-second clip: dark obsidian 4-step wizard opens bundled real SO-101 dual-cam data → 23 checks float bad episodes first → switch to resizable 3-pane Pro Workbench → click the glowing crimson `#101` anomaly sphere inside the Three.js WebGL2 3D trajectory to jump straight to the spike frame → sync video/waveforms & apply auto-trim.*

![3D Bimanual ALOHA 2x2 closed-loop rollout comparison (v2.4.4, pose #1034)](docs/assets/aloha-3d-2x2-v244.gif)
*Same held-out scene (`#1034`, official LeRobot `ACTPolicy` @ 20k): top row raw dirty and the old 17-rule baseline both fail (`r=1`); bottom row RoboData `v2.4.4` zero-label rescue and the clean oracle both complete the bimanual handover (`r=4`).*

```bash
# Recommended: isolated install so it never touches your ROS 2 / PyTorch / numpy 1.26 env
uv tool install "robodata-workbench[all]"   # or: pipx install "robodata-workbench[all]"
robodata open demo                          # open the bundled 2.16 MB real SO-101 sample offline
robodata open /path/to/data                 # open your own folder read-only (source files untouched)
robodata mcp                                # optional: launch the official stdio MCP server for Claude Desktop / Cursor / Antigravity
robodata desktop-shortcut                   # optional: zero-console desktop icon that opens a standalone app window
```

<details>
<summary>AI Agent MCP config, pip install, multi-day safe merge, double-click launchers, and clean upgrade</summary>

Connect Claude Desktop, Cursor, or Antigravity directly to `robodata mcp` (12 typed domain tools covering 6-format detection, 23+1 QC + toxicity insights, episode diagnosis, non-destructive recipe edits, custom rules, VLM triage/search with offline fallback, 3D trajectory & asset catalog, and confirmed export/merge; all disk writes require `confirm=True`):

```json
{
  "mcpServers": {
    "robodata": { "command": "robodata", "args": ["mcp"] }
  }
}
```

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

## 2. What `v2.6.2` actually does for you

1. **Read 6 formats in pure Python + `1.94 s` 5,000-episode open**
   - Open RLDS without TensorFlow and ROS 1 `.bag` without ROS 1 (including sequential recovery of crashed unindexed bags). Dual-arm multi-topic ROS 2 `.mcap` aligns automatically to the primary camera clock.
   - Point "Scan Root" at nested OSS/drive folders and it groups every child dataset in `4.1 ms`. All 9 public HuggingFace datasets open under `0.5 s`; `5,000` dual-camera 14-DoF episodes / `200k` frames load in `1.94 s` (`22.9 MB` zero-copy arrays).
2. **23 physics & vision checks + zero-code custom rules**
   - Covers schema/timestamps, **state–action control lag** (auto-detects position vs. delta action space, and recognizes a cohort-wide `2–4` frame inherent servo lag as an informational blue badge instead of falsely penalizing every run), **actuator stalls**, **joint limit clipping** (presets for SO-101/ALOHA/Piper/Franka), **SPARC/LDJ smoothness**, **blur/exposure/occlusion**, **multi-modal action conflicts**, and an **8×8 2D workspace coverage heatmap**.
   - Define your own acceptance criteria in the browser (min duration, required cameras, joint bounds) and share them as plain safe JSON—no custom code execution.
   - Peer k-NN triage floats likely failed grasps and early aborts to the top—**never auto-deleting a single episode without your say.**
3. **Reversible repairs, curve overlays & lightweight team handoff**
   - Every trim and fix lives in a tiny `recipe.json` while originals stay read-only. Spike repair respects channel math: hemisphere-aligned SLERP for quaternions, shortest-arc unwrapping for Euler angles, and zero fake `0.5` states on binary grippers—with a toggleable Before/After overlay on the 60 fps waveform.
   - Includes one-click lag alignment, geometry-preserving smoothing, smooth 4×/5× multi-cam playback, a resizable 3-pane Pro Workbench with an interactive **Three.js WebGL2 3D spatial trajectory** (orbit/zoom + clickable crimson anomaly spheres synced to frames), optional VLM helper (offline fallback with zero API keys), conflict-protected team recipe handoff, and a unified dark workstation design language shared with our upstream collector **[RoboCollect Station v0.4.0](https://github.com/MAHONGHAO1/RoboCollect-Station)**.
4. **Zero-copy `~0.2 s` export & crash-free multi-day merges**
   - Logical LeRobot v3.0 export finishes in `~0.2 s` via video hardlinks (even when Parquet is rewritten for lag alignment or smoothing).
   - Multi-core parallel export to **LeRobot v3.0, v2.1, ALOHA HDF5, and Parquet** (`3.12×` faster HDF5 and `2.22×` faster v2.1 on 16 cores); `robodata merge` defaults to `safe_sharded` hardlinked shards with camera remapping and fresh `meta/stats.json`.
5. **Auditable HTML reports & GitHub Action CI gate**
   - Generate standalone HTML / Markdown / JSON acceptance reports or drop the built-in GitHub Action (`junit` / `sarif`) straight into CI.

---

## 3. Does rescuing really beat deleting? Cloud policy benchmarks

Deleting every flawed episode is the easy shortcut—until half an afternoon of real teleop vanishes. To test whether rescuing is actually worth it, I compared unmodified HuggingFace LeRobot policies (`ACTPolicy` / `DiffusionPolicy`) across raw dirty data, a fair **drop-only** baseline (Arm D: same idle trimming, drops every spiked/mismatched run), RoboData auto-rescue (**zero ground-truth labels**), and clean data.

### 1. 2D PushT · rescue vs. drop (`DiffusionPolicy` · L4 `bf16` · 3 seeds)

- **`99.2% F1`** fault detection with zero labels; `159/160` valid demos kept (`v2.6.2` cohort excess-lag alignment shifts all `24/24` lagged outliers by exact `+4` frames while preserving inherent servo phase on normal runs).
- **`77.0%` (`76.95% ± 4.47%`) IoU at `@20k`**: **`+19.9 pp` over drop-only (95% CI `13.9–25.8`, `p = 2.3e-10`)** and **`+12.5 pp` over raw dirty (`p = 1.5e-4`)**; pooled across all checkpoints (`N=600`) it leads drop-only by `+13.6 pp` (`p = 2.4e-16`).
- High-precision pushes (IoU `≥95%`) rise from `18.7%` (drop-only) to **`50.7%` (`+32.0 pp`, `p = 1.2e-9`), edging past the clean-data oracle's `48.7%`**; rollout action acceleration drops **`-46.3%`** (`1,045.5 → 561.4`).

### 2. 3D Bimanual ALOHA Cube Transfer · `v2.4.4` 5-Arm Suite (`ACTPolicy` · A100 `bf16` · 3 seeds × 20k steps)

This suite mixes **optical blur + flash occlusion**, **actuator stalls + joint-limit clipping**, **control lag**, and **teleop hand tremor** into 62 episodes and adds an explicit **Old 17-Rule Baseline** arm:

| Data preparation | Unrecoverable F1 | Kept eps | `@20k` Transfer (3-seed mean) | By seed (`42 / 102 / 202`) | Rollout Accel RMS ↓ |
| :--- | ---: | ---: | ---: | :---: | ---: |
| **A · Raw dirty** | — | 62 | 31.3% ± 4.2% | `36% / 30% / 28%` | 34.2 rad/s² |
| **D · Fair drop-only** | 50.0% | 14 | 32.7% ± 8.3% | `30% / 42% / 26%` | 35.8 rad/s² |
| **V1 · Old 17-rule baseline** | 50.0% (leaked 12) | 44 | 40.0% ± 10.0% | `30% / 50% / 40%` | 41.1 rad/s² |
| **B · RoboData `v2.4.4` (zero-label)** | **100.0% (0 FP / 0 FN)** | **40** | **40.7% ± 6.1%** | **`34% / 42% / 46%`** | **31.7 rad/s²** |
| **B++ · RoboData `v2.6.2` (50Hz lag + excess shift)** | **100.0% (0 FP / 0 FN)** | **40** | **46.7% ± 11.5%** | **`40% / 60% / 40%`** | **30.9 rad/s²** |
| **C · Clean oracle** | — | 40 | 52.0% ± 15.9% | `46% / 40% / 70%` | 29.4 rad/s² |

- **`100.0% F1` on unrecoverable faults in `22.3 s` with zero labels**; the old 17 rules leaked all 12 blur/occlusion/stall failures (`50.0% F1`). All `40/40` valid demos are kept—nearly 3× what drop-only keeps.
- **`v2.6.2` lifts 50 Hz bimanual lag recall from `4/8` to `8/8` (100%)**: `@20k` full transfer reaches **`46.7%`**, **`+14.0 pp` over drop-only (95% CI `6.0–22.0`, `p = 0.0010`)** and **`+15.3 pp` over raw dirty (`p = 0.0016`)**, while rollout acceleration drops to **`30.9 rad/s²`** (`24.8%` smoother than the old 17 rules and close to the clean oracle's `29.4`).
- Adaptive zero-Nyquist smoothing cuts worst-case exported acceleration by **57×** (`0/40` flagged).

![3D Bimanual ALOHA v2.4.4 5-arm 3-seed benchmark](docs/assets/aloha-3d-3seed-benchmark.png)

### 3. Real robots, haptics & export throughput

- **4-format `640×480` physical export (`v2.4.4`, T4 NVENC):** HDF5 **`98.8 img/s`**, RLDS **`104.0 img/s`**, ROS 2 MCAP **`92.4 img/s`**, ROS 1 `.bag` **`111.9 img/s`** (`1.7×–2.1×` faster than `v1.6.1`, `0.000 s` PTS drift, `LeRobotDataset len=400` pass).
- **Fault-injected real 6-DoF SO-101, 6 arms × 3 seeds (Blackwell RTX PRO 6000 `bf16`):** **`100.0% F1`** on unrecoverable faults in `5.48 s` with zero labels; `v2.6.2` cohort excess-lag calibration shifts only the `6/6` lagged outlier runs (leaving 26 normal Feetech servo runs unshifted), cutting active-span L1 error from `v2.4.4`'s `5.21°` down to **`4.68° ± 0.02°`** (`-0.52°` vs. `v2.4.4`, `p = 0.00018`; `-0.27°` vs. raw dirty, `p = 0.024`; matching the `4.65°` clean oracle within `0.03°`, `p = 0.92`).
- **Zero-injection native real SO-101 (`lerobot/svla_so101_pickplace`, Blackwell, 3 seeds):** 40 real teleop demos audited in `4.84 s` and all kept (`89.8 → 100.0`); disabling head-idle trimming (`v2.6.2 No-Trim`) eliminates `96%` of the open-loop start-pose boundary penalty (full-span L1 **`4.51°`** vs. `5.07°` trimmed, matching `4.49°` raw).
- **Zero-injection real haptic `TAPTIC` (Franka + 12-DoF xHand + 15-axis tactile force, T4, 3 seeds):** **`87` real tactile force spikes patched across `22/24` episodes** in `27.7 s` (`53.9 → 88.1`), lowering held-out 18-DoF L1 error in `v2.6.2` to **`0.0576`** on raw test (**`0.0567`** on spike-cleaned state test, beating raw untouched `0.0583 / 0.0572` on both).

Full paired statistics (every checkpoint and evaluation window) and per-scenario tuning tips (e.g. how many buffer frames to keep when the robot must idle before a command, or when to toggle smoothing on dexterous hands) live in [the full cloud benchmark](docs/BENCHMARKS_CLOUD.md).

<details>
<summary>Expand: 2D PushT, Real SO-101 & TAPTIC charts, 12-second local QC benchmark & Colab notebooks</summary>

![2D PushT v2.4.5 adaptive smoother ablation benchmark](docs/assets/pusht-2d-benchmark.png)

![Real SO-101 Mixed v2.4.4 5-arm 3-seed benchmark](docs/assets/so101-mixed-3seed-benchmark.png)

![Zero-injection native real SO-101 v2.4.4 3-seed benchmark](docs/assets/so101-native-3seed-benchmark.png)

![Zero-injection real haptic TAPTIC v2.4.4 3-seed benchmark](docs/assets/taptic-native-3seed-benchmark.png)

Reproduce the 6 new QC detectors locally in 12 s: `uv run --locked python scripts/bench_v220_qc_accuracy.py` ([full audit](docs/QC_BENCHMARK.md))

| Check | Measured result | Notes |
| :--- | :--- | :--- |
| **6 new QC detectors** (lag / stall / limit / blur / exposure / occlusion) | **`100.0%` Precision / Recall / F1 (`0` FP)** | Includes 0–1 frame servo & Delta-action negative controls; `20/20` lags realigned to `0` |
| **Geometry-preserving smoothing (SPARC)** | **`-3.151` → `-2.439` (`+0.713`)** | Quaternions stay unit-norm `1.0 ± 1e-4`; binary grippers untouched byte-for-byte |
| **8 real-robot datasets false-positive audit** | **`0` FP on healthy bimanual MCAP & real captures** | Separates inherent ~3-frame SO-101 servo lag without false blocks |
| **5 Colab notebooks** | [ALOHA](https://colab.research.google.com/github/MAHONGHAO1/RoboData-Workbench/blob/main/notebooks/colab_01_aloha_and_export_bench.ipynb) · [PushT](https://colab.research.google.com/github/MAHONGHAO1/RoboData-Workbench/blob/main/notebooks/colab_02_pusht_diffusion.ipynb) · [SO-101 Injected](https://colab.research.google.com/github/MAHONGHAO1/RoboData-Workbench/blob/main/notebooks/colab_03_so101_real_vla.ipynb) · [SO-101 Native](https://colab.research.google.com/github/MAHONGHAO1/RoboData-Workbench/blob/main/notebooks/colab_04_so101_native_real.ipynb) · [TAPTIC Haptic](https://colab.research.google.com/github/MAHONGHAO1/RoboData-Workbench/blob/main/notebooks/colab_05_taptic_native_real.ipynb) | [Full stats table](docs/BENCHMARKS_CLOUD.md) |

</details>

---

## 4. What the app looks like

**1. 4-Step Guided Overview (Default Entry) — Obsidian dark workstation, 23 live rules, multi-modal action conflicts & 8×8 workspace coverage**
![RoboData v2.6.0 overview dashboard](docs/assets/studio-v260-overview.png)

**2. Resizable 3-Pane Pro Workbench — Synced multi-cam, 60 fps uPlot waveforms & Three.js WebGL2 3D trajectory with clickable anomaly spheres**
![RoboData v2.6.0 Pro Workbench with Three.js 3D trajectory](docs/assets/studio-v260-pro-3d.png)

---

## 5. Where it fits

- **Who it's for:** individuals and teams training ACT / Diffusion Policy / VLA models on hundreds to thousands of real or simulated episodes who need to audit, repair, merge, and convert data before training.
- **How teams share work:** runs locally on a laptop or collection workstation; teams hand off via few-KB `recipe.json` files, HTML reports, or shared folders—no accounts, no cloud upload.
- **Upstream pairing:** RoboData covers everything between finished recordings and training; for edge recording and MuJoCo multi-arm simulation, pair it with the sister project **[RoboCollect Station](https://github.com/MAHONGHAO1/RoboCollect-Station)** (native LeRobot v2.1 output + dual-MCP orchestration).
- **Requirements:** Python `3.10–3.12`, CI green on Windows, macOS (Apple Silicon), and Ubuntu.

---

## 6. Community & docs

- **Want a free audit on a public dataset or support for your rig's HDF5 / MCAP layout?** Drop it in [Discussions #24](https://github.com/MAHONGHAO1/RoboData-Workbench/discussions/24) or open an [Issue](https://github.com/MAHONGHAO1/RoboData-Workbench/issues).
- **Links:** [Interactive Showcase](https://mahonghao1.github.io/robodata/) · [简体中文 README](README.md) · [23 Rules Reference](docs/RULES.md) · [Cloud Benchmarks](docs/BENCHMARKS_CLOUD.md) · [QC Accuracy Audit](docs/QC_BENCHMARK.md) · [9 Public HF Audit](docs/PUBLIC_STUDIO_AUDIT.md) · [Roadmap](docs/ROADMAP.md) · [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md) · [MIT License](LICENSE)
