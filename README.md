# RoboData

Local-first, strictly read-only **data quality control, physics-aware repair, and format refinery** for embodied AI & robot manipulation datasets — run it before burning GPU hours on training.

**English (Default)** | [简体中文](README.zh-CN.md)

[![CI](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml/badge.svg)](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/robodata-workbench.svg)](https://pypi.org/project/robodata-workbench/)
[![Python 3.10–3.12](https://img.shields.io/badge/python-3.10--3.12-blue.svg)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Live Page](https://img.shields.io/badge/page-mahonghao1.github.io%2Frobodata-1677ff.svg)](https://mahonghao1.github.io/robodata/)

---

### Why RoboData exists

Between **teleoperation data collection** and **policy training** (ACT / Diffusion Policy / VLA), robotics teams routinely get hit by three avoidable failures:

1. **Fragmented formats & fragile environments:** Raw data lands as ROS 2 `.mcap`, legacy ROS 1 `.bag`, RLDS, HDF5, or LeRobot v2/v3. Installing TensorFlow or ROS 1 just to inspect data breaks pinned CUDA / PyTorch / ROS 2 training boxes.
2. **Expensive real demos thrown away on 1-frame glitches:** Most pipelines drop an entire episode whenever a sensor spikes, a camera cuts 2 frames short, or teleop lags — throwing away 98% valid frames and shrinking the training pool.
3. **Silent training toxicity passes format checks:** Structurally valid logs still hide **state-action control lag, actuator stalls, joint limit clipping, blurry/occluded cameras, failed grasps, and multi-modal action conflicts** that cause BC/ACT policies to stall or average into obstacles.

![RoboData Studio 15-second live workflow demo](docs/assets/robodata-studio-demo.gif)
*Read-only open → 4D embodied QC & 23 automated checks → geometry-preserving repair with Before/After waveform overlay → zero-copy export & verifiable delivery report.*

![Same-seed 3D ALOHA 2x2 closed-loop comparison on held-out pose #1042](docs/assets/aloha-3d-2x2-eval1042.gif)
*Held-out pose `#1042` rollout (official LeRobot `ACTPolicy`): raw dirty (Arm A) and drop-only (Arm D) both fail mid-task; RoboData zero-label auto-rescue (Arm B) and clean ceiling (Arm C) complete the full bimanual transfer.*

```bash
# Recommended: isolated install (never touches your ROS 2 / PyTorch / numpy 1.26 env)
uv tool install "robodata-workbench[all]"   # or: pipx install "robodata-workbench[all]"
robodata open demo                          # opens a bundled 2.16 MB real SO-101 dual-cam sample offline
robodata open /path/to/data                 # opens any local folder read-only (never edits source files)
robodata desktop-shortcut                   # optional: place a zero-CLI double-click launcher icon on Desktop (or use launchers/)
```

<details>
<summary>pip install, safe multi-day merge snippet, optional extras &amp; clean upgrade</summary>

Supports `numpy>=1.26,<3` and `pyarrow>=16,<26` (CI-tested on Python 3.10 + `numpy 1.26`):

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
- `pip install "robodata-workbench[web]"` — CLI + browser Studio (no Node.js needed)
- `pip install "robodata-workbench[formats]"` — pure-Python `h5py`, `mcap`, and `mcap-ros2-support`
- `pip install --upgrade --force-reinstall --no-cache-dir "robodata-workbench[all]"` — clean upgrade (keeps `exports/` untouched)

</details>

---

## 1. End-to-End Local Workflow (`v2.3.0`)

1. **Zero-Dependency Multi-Format Ingest & Recursive Discovery**
   - Pure-Python read-only readers for **LeRobot v2/v3, HuggingFace repos, HDF5 (episode & per-frame), RLDS (no TensorFlow), ROS 2 `.mcap` (incl. nested dual-arm multi-topic + camera-clock alignment), and ROS 1 `.bag` (no ROS 1; rescues unindexed `Ctrl+C` crashed bags)**.
   - **Recursive Folder Discovery** scans nested OSS/cloud download folders in milliseconds (`4.1 ms` across 7 mixed datasets) with instant format filtering and multi-select batch enqueue.
2. **4D Embodied QC Engine (23 Checks + Layer-3 Triage + Dataset Toxicity — zero OpenCV/SciPy)**
   - **Schema & Timing (8):** required columns, row count, episode ID, vector shape, finite values, frame continuity, monotonic timestamps, sampling intervals.
   - **Physics, Control & Smoothness (8 + Zero-Code Custom Rules):** cohort-smart state-action control lag (auto-guards delta spaces and classifies uniform `2–4`f hardware servo delay as a non-penalizing blue info note while flagging real lag drops), command tracking stalls, zero-config + robot-profile (`so101`/`aloha_vx300s`/`piper`/`franka_panda`) joint-limit checks, **zero-code Web Custom Team Rules** (duration/frames/cameras/channel bounds, safe declarative JSON), duration-invariant **SPARC / LDJ** smoothness, head/tail idle dead-zones, action jerk, gripper chatter, dead teleop & spikes.
   - **Visual Perception Usability (7 / cam):** decode integrity, frame-count alignment, PTS mapping, blackout/freeze, **motion blur/defocus, over/under-exposure, occlusion/lighting shock**, plus an on-demand **2 fps deep visual scan**.
   - **Dataset-Level Training Toxicity & Layer-3 Outcome Triage:** cross-episode **state-action multi-modal conflict** detection, **8×8 2D workspace coverage heatmap** (EEF XY / SVD-PCA), diversity-guided deduplication, and multi-modal k-NN suspected-failure ranking (never silently drops).
3. **High-Speed Visual Review & Physically Reversible Remedies (Recipe v3)**
   - Smooth **4×/5× multi-cam playback**, 60fps `uPlot` waveforms, 3D EEF/PCA trajectory canvas, depth colormaps, subtask splitting, inline relabeling, and optional offline-capable VLM helper.
   - Non-destructive remedies stored in `recipe.json` (source folder stays 100% read-only by default, with 1-click **Share Progress** `.json` download/import, explicit sidecar handoff, and 2-choice anti-overwrite conflict guard) plus Before/After waveform diff overlays: **SO(3) quaternion SLERP + Euler `±π` unwrap + discrete gripper-safe spike repair**, **1-click control lag alignment**, and **geometry-preserving Savitzky-Golay smoothing**.
4. **Multi-Core Export, Safe Merge & Batch Pipeline**
   - Zero-copy hardlink logical export (~`0.2 s` — preserved even when applying lag alignment or smoothing to Parquet!).
   - Multi-core parallel export to **LeRobot v3.0, LeRobot v2.1, ALOHA HDF5, Parquet** with automatic/manual hardware acceleration (`auto / gpu / cpu_mp / cpu_compat`), Transform Toolbox (FPS/resize/crop/units/delta), `safe_sharded` multi-day merger, and Batch Queue Pipeline.
5. **Auditable Delivery & CI Gate**
   - Standalone **4D HTML / Markdown / JSON quality reports**, local asset lineage catalog, and a **GitHub Action CI gate** (`junit` / `sarif`).

---

## 2. How RoboData Compares (and What We Don't Do)

| | Foxglove / Rerun | Ad-hoc Scripts | Official LeRobot CLI | Cloud Platforms | **RoboData (MIT)** |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Data location** | Local | Local | Local | Multi-GB cloud upload | **100% local, strictly read-only** |
| **Input formats** | Logs / MCAP | One-off per robot | LeRobot only | Vendor-locked | **LeRobot v2/v3, HF, HDF5, RLDS, MCAP, ROS 1 bag** |
| **Embodied QC** | Visual playback only | Fragile regex/rules | Basic schema check | Basic web player | **23 physics/vision checks + action conflict & 2D coverage** |
| **Repair & curation** | View-only | Usually drops whole ep | Drops whole ep | Manual review | **SLERP spike fix + lag align + geo smooth + k-NN triage** |
| **Merge & export** | N/A | Error-prone concat | Hits `#5576 / #3177` | Platform export | **`safe_sharded` merge + multi-core v3/v2.1/HDF5 + CI gate** |

**Non-goals (clear boundaries):** RoboData is a single-machine / collection-line **local QC and post-processing engine**, not a hosted multi-user annotation SaaS and not a hardware teleop driver. Teams share reproducible `recipe.json` files, HTML acceptance reports, or standard exported datasets with zero lock-in.

**Why teams run it before training:**
- **Rescues expensive real demos** instead of throwing away whole trajectories on 1–2 bad frames (proven +6.0 to +8.3 pp policy gain below);
- **Catches silent GPU burners** (control lag, blurry wrist cams, timestamp drift, multi-modal action conflicts) before 20-hour training runs;
- **Gives collection & ML teams one objective acceptance certificate** (`QUALITY_REPORT.html` + CI exit codes);
- **Zero lock-in & zero env breakage:** isolated `uv tool` install, read-only source access, standard open output formats.

---

## 3. Verified Benchmarks

### A. Closed-Loop Policy Proof: Repairing Beats Dropping Bad Episodes

Unmodified official HuggingFace LeRobot `ACTPolicy` on **3D Bimanual ALOHA** (`480×640`, NVIDIA L4, 3 seeds `42/102/202` × 20k steps, 50 fixed 3D cube poses → `N = 600` rollouts/arm across 5k–20k, zero ground-truth fault labels; `100%` fault F1, `0` FP, rescued `14/14` repairable episodes in `36.8 s`):

| Arm | Train Eps | Peak Full Transfer (5k–20k) | By Seed (`42 / 102 / 202`) | Avg 5k–20k (`N=600`) | Matched 10k | Action Accel RMS ↓ |
| :--- | ---: | ---: | :---: | ---: | ---: | ---: |
| **A · Raw dirty** | 56 | 20.0% ± 3.5% | `22% / 22% / 16%` | 11.8% | 12.0% | 45.1 rad/s² |
| **D · Fair drop-only** | 26 | 42.0% ± 10.0% | `42% / 32% / 52%` | 30.8% | 28.7% | 37.3 rad/s² |
| **B · RoboData auto-rescue** | **40** | **48.0% ± 10.0%** | **`48% / 38% / 58%`** | **39.2%** | **42.0%** | **37.9 rad/s²** |
| **C · Clean ceiling** | 40 | 56.0% ± 12.0% | `56% / 44% / 68%` | 48.7% | 51.3% | 35.5 rad/s² |

- **vs. Raw dirty:** `2.40×` peak (`+28.0 pp`, `p = 9.61e-8`) and `3.31×` across all checkpoints (`p = 3.54e-28`).
- **vs. Fair drop-only:** `+6.0 pp` on **all 3 seeds** at peak, **`+8.3 pp` across 5k–20k** (`p = 4.64e-4`), and **`+13.3 pp` at 10k** (`p = 0.0039`).
- **2D PushT (`DiffusionPolicy`) & Real 6-DoF SO-101 (`ACTPolicy`):** Same trend — `69.3%` peak IoU on PushT (`88.4%` of clean ceiling) and 4/4 metric sweep over drop-only on fault-injected real SO-101.
- **Zero-injection native real SO-101 (`lerobot/svla_so101_pickplace`, 3 seeds, `8k` steps, twin T4s):** No synthetic faults added — RoboData kept `40/40` demos, patched `3` real single-frame spikes (`action[5]`), and trimmed `1,320` native idle border frames (`-13.7%`, score `89.8 → 97.8`). Inside the **active motion window** (`N = 30`), it lowered `L1` (`4.67° → 4.58°`, `3/3` seeds, `p = 0.080`), **`RMSE` (`7.43° → 7.31°`, `3/3` seeds, `p = 0.045`)**, pooled `p99` (`27.34° → 26.59°`, `3/3` seeds), and **accel jitter (`-3.48%`, `3/3` seeds, `p = 0.017`)**. *Honest flip side:* on **untrimmed** full clips (~13% dead-air start/end), raw fit the motionless borders tighter (`L1 4.36° vs 4.55°`, `p = 0.0017`), though RoboData stayed smoother (`-4.66%`, `p = 0.0071`). In a read-only audit of real haptic `TAPTIC` (`30` eps), it also isolated `98` single-frame spikes across `27/30` eps (`55.0 → 80.7`, leaving 5 multi-frame jumps untouched). [Full dual-window stats & 4 Colab notebooks →](docs/BENCHMARKS_CLOUD.md)

![3-seed 3D Bimanual ALOHA learning curve, peak success, and smoothness](docs/assets/aloha-3d-3seed-benchmark.png)

<details>
<summary>Expand zero-injection native real SO-101 3-seed dual-window chart (NB-04)</summary>

![Zero-injection native real SO-101 3-seed benchmark](docs/assets/so101-native-3seed-benchmark.png)

Reproduce: [notebooks/colab_04_so101_native_real.ipynb](notebooks/colab_04_so101_native_real.ipynb)

</details>

### B. `v2.2.0` Embodied QC Accuracy & Parallel Throughput

Reproduce locally via `uv run --locked python scripts/bench_v220_qc_accuracy.py` ([full real-data audit →](docs/QC_BENCHMARK.md)):

| Track | Result | Notes |
| :--- | :--- | :--- |
| **6 new v2.2 QC detectors** (`lag`, `stall`, `limit_clip`, `blur`, `exposure`, `occlusion`) | **100.0% Precision / 100.0% Recall / 100.0% F1 (`0` FP)** | Includes normal 0–1f servo & delta-action negative controls; `20/20` lags aligned back to `0` |
| **Geometry-safe smoothing (SPARC gain)** | **`-3.151` → `-2.439` (`+0.713`)** | Quaternions keep `‖q‖ = 1.0 ± 1e-4`; binary grippers bit-for-bit untouched |
| **Real field captures audit (8 datasets)** | **0 FP on clean dual-arm MCAP & QuicCollect** | Surfacing real ~3f SO-101 servo lag as non-blocking warning |
| **Fast read-only open & folder discovery** | **`< 500 ms` on 9 HF sets · `4.1 ms` OSS folder scan** | `1,000` eps / 100k frames loaded in `1.43 s` (`+38.3 MB` RSS) |
| **16-core parallel export speedup** | **ALOHA HDF5 `3.12×` · LeRobot v2.1 `2.22×` · Transf. v3.0 `1.78×`** | Zero-copy hardlink LeRobot v3.0 export in `~0.2 s` |

---

## 4. Studio Interface & Engineering Tradeoffs (`v2.2.0`)

**1. 4D Embodied Data Health Dashboard — 23 live rules, State-Action Conflict detection & 8×8 Workspace Coverage Heatmap**
![RoboData v2.2.0 4D Embodied Health Dashboard](docs/assets/studio-v220-overview.png)

**2. Pro Mode — synced multi-cam 4×/5× playback, `uPlot` waveforms with Before/After repair diff, 3D PCA trajectory & Turbo depth colormap**
![RoboData Pro Mode with 3D PCA trajectory and Turbo colormap](docs/assets/studio-v201-pro-3d.png)

<details>
<summary>Engineering tradeoffs table, VLM offline fallback &amp; GitHub Action CI gate</summary>

| Problem | Naive pitfall | What RoboData does instead | Source |
| :--- | :--- | :--- | :--- |
| **SO(3) & gripper spike repair** | Scalar linear interpolation breaks quaternion unit norm, corrupts `±π` Euler wrap, and invents half-open `0.5` gripper commands | Classifies channel semantics first: **SLERP** with `q↔-q` hemisphere alignment, Euler unwrap, strict discrete gripper protection | [channel_semantics.py](robodata/studio/channel_semantics.py) · [spike_repair.py](robodata/studio/spike_repair.py) |
| **Control lag vs. delta actions** | Raw position correlation misses lag on smooth trajectories and false-positives on delta-action datasets | Auto-distinguishes position vs. delta action spaces; uses velocity cross-correlation + residual ratio `√(1-r)` tolerating normal 0–1f servo follow | [physics_qc.py](robodata/studio/physics_qc.py) |
| **Multi-modal terminal poses** | Unimodal global median+MAD false-flags valid multi-bin pick-and-place tasks | Pure-NumPy **k-NN local neighbor distance (`k=3`)** consensus — ranks high, never auto-drops | [outcome_triage.py](robodata/studio/outcome_triage.py) |
| **Multi-day merge crashes** | Concatenating mixed `time_base` MP4s causes `lerobot#5576` / `#3177` `FrameTimestampError` | Defaults to **`safe_sharded` hardlinked shards**, camera key remapping (`#2326`), and fresh `meta/stats.json` | [merge.py](robodata/studio/merge.py) |
| **4×/5× multi-cam playback stalls** | Hammering `<img src>` / `<video>.currentTime` saturates HTTP/1.1 sockets and locks decoders | Single-channel offscreen frame skipper (`LatestFrameImage`) + `!seeking` cooldown sync | [LatestFrameImage.tsx](frontend/src/studio/components/LatestFrameImage.tsx) · [useStudioPlayback.ts](frontend/src/studio/useStudioPlayback.ts) |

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

## 5. Community & Docs

- **Free dataset audit / custom robot format request:** Open a thread in [Discussions #24](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/discussions/24) or an [Issue](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/issues) — we actively adapt real-robot HDF5/MCAP schemas.
- **Vote on upcoming milestones:** [Discussions #25](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/discussions/25) · [Full Roadmap](docs/ROADMAP.md) · [Contributing](CONTRIBUTING.md)
- **Docs:** [简体中文](README.zh-CN.md) · [QC Accuracy Benchmark](docs/QC_BENCHMARK.md) · [Cloud Policy Benchmarks](docs/BENCHMARKS_CLOUD.md) · [23 Rules Reference](docs/RULES.md) · [HF Public Audit](docs/PUBLIC_STUDIO_AUDIT.md) · [CI Gate](docs/CI_INTEGRATION.md) · [Changelog](CHANGELOG.md) · [MIT License](LICENSE)

<details>
<summary>Chinese Community Group / 中文具身数据交流群（小红书扫码加入）</summary>

打开 **小红书** 扫描下方二维码加入 **「具身数据交流群」**（有效期至 `2027-01-08`，永久入口见 [Discussions #24](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/discussions/24)）：

<img src="docs/assets/community-xhs-group-qr.jpg" alt="Xiaohongshu Embodied Data Community Group QR" width="220" />

</details>
