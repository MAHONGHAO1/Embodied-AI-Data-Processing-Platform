# Cloud GPU Multi-Track Benchmarks — Unified `robodata-workbench==2.4.4 / 2.4.5 / 2.6.2` Suite

Every table below comes from end-to-end NVIDIA cloud GPU runs (`A100-SXM4 40GB bf16`, `RTX PRO 6000 Blackwell 96GB bf16`, `L4 24GB bf16`, and `T4 15GB fp16`) using **unmodified official HuggingFace LeRobot policies** (`ACTPolicy` and `DiffusionPolicy`) and **zero ground-truth fault labels** during curation.

Tracks 1–6 were run end-to-end under `robodata-workbench==2.4.4` with **100% homogeneous hardware / precision / batch size** across all arms and all 3 training seeds (`42, 102, 202`). Under `robodata-workbench==2.4.5` (adaptive zero-Nyquist smoothing + post-smooth residual check), we ran a **controlled single-variable ablation** (`arm_b_v245 × 3` seeds) on identical A100 (Track 1 ALOHA) and L4 (Track 3 PushT) hardware while reusing the unchanged deterministic `arm_a/d/v1/c` baselines. We report wins, ties, and physical trade-offs verbatim (two-sided exact McNemar / Wilcoxon `p` and 10,000-resample paired bootstrap 95% CIs).

## Reproducible Colab Notebooks

| Track | Policy / Hardware | Status | Notebook |
| :--- | :--- | :---: | :---: |
| 1. 3D Bimanual ALOHA 5-Arm × 3-Seed + 4-Format Export | Official `ACTPolicy` (`480×640`, A100 `bf16` + T4 NVENC) | Complete (`15/15`) | [![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/blob/main/notebooks/colab_01_aloha_and_export_bench.ipynb) |
| 2. 2D PushT 5-Arm × 3-Seed Closed-Loop | Official `DiffusionPolicy` (L4 `bf16`) | Complete (`15/15`) | [![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/blob/main/notebooks/colab_02_pusht_diffusion.ipynb) |
| 3. Real 6-DoF SO-101 Mixed Faults 5-Arm × 3-Seed | Official `ACTPolicy` (`480×640`, Blackwell G4 `bf16`) | Complete (`15/15`) | [![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/blob/main/notebooks/colab_03_so101_real_vla.ipynb) |
| 4. Real 6-DoF SO-101 **Zero-Injection Native** 2-Arm × 3-Seed | Official `ACTPolicy` (`480×640`, Blackwell G4 `bf16`) | Complete (`6/6`) | [![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/blob/main/notebooks/colab_04_so101_native_real.ipynb) |
| 5. Real Haptic Dexterous `TAPTIC` **Zero-Injection Native** 2-Arm × 3-Seed | Official `ACTPolicy` (`480×640` dual-cam, T4 `fp16`) | Complete (`6/6`) | [![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/blob/main/notebooks/colab_05_taptic_native_real.ipynb) |

---

## 1. Track 1 · 3D Bimanual ALOHA (`gym_aloha/AlohaTransferCube-v0`, 5 Arms × 3 Seeds)

- **Setup**: 62-episode mixed-fault pool (`40` valid base eps: `6` clean, `6` spikes, `4` tail shortfalls, `8` idle-padded, `8` 5-frame control lags, `8` alternating-frame hand tremors + `22` unrecoverable eps from held-out indices `40..49`: `5` frozen, `5` blackout, `6` optical blur + flash occlusion, `6` motor stall + joint-limit saturation). Official `ACTPolicy` (`batch_size=32`, `20,000` steps, NVIDIA A100-SXM4 `bf16`), evaluated at `5k, 10k, 15k, 20k` on **50 fixed poses (`1000..1049`)** = `150` closed-loop rollouts per arm at `@20k`.
- **Zero-label curation (`v2.4.4`, `22.31 s`, `Stage-1 421.8 ms`, score `69.4 → 95.1`)**:
  - **`RoboData v2.4.4`**: **`100.0% F1`** (`TP=22, FP=0, FN=0`), kept **`40/40`** valid episodes (`6/6` spikes repaired, `4/4` tails aligned, `16` trimmed, `4` lags aligned, `14` smoothed, `22/22` unrecoverable dropped).
  - **`Old 17-Rule Baseline`**: **`50.0% F1`** (`TP=10, FP=8, FN=12`) — leaked ALL `12/12` `blur_occlude` + `stall_clip` failures, mistakenly dropped `8/8` rescuable tremor runs, left `8/8` lags untouched (`44` eps).
  - **`Fair Drop-Only`**: dropped `48` eps, leaving only `14` demos.

| Arm | Unrecoverable F1 | Kept Eps | `@20k` Full Transfer (`N=150`) | Seeds (`42 / 102 / 202`) | `@20k` Handover | `@20k` Peak Reward | `@20k` Accel RMS ↓ |
| :--- | ---: | ---: | ---: | :---: | ---: | ---: | ---: |
| **A · Raw dirty** | — | 62 | 31.3% ± 4.2% | `36% / 30% / 28%` | 72.0% | 2.227 | 34.23 rad/s² |
| **D · Fair drop-only** | 50.0% | 14 | 32.7% ± 8.3% | `30% / 42% / 26%` | 80.0% | 2.393 | 35.78 rad/s² |
| **V1 · Old 17-rule baseline** | 50.0% | 44 | 40.0% ± 10.0% | `30% / 50% / 40%` | 79.3% | 2.553 | 41.11 rad/s² |
| **B · RoboData `v2.4.4`** | **100.0%** | **40** | **40.7% ± 6.1%** | **`34% / 42% / 46%`** | **77.3%** | **2.420** | **31.73 rad/s²** |
| **B+ · RoboData `v2.4.5` (adaptive)** | **100.0%** | **40** | **40.0% ± 12.0%** | **`28% / 52% / 40%`** | **74.7%** | **2.393** | **32.66 rad/s²** |
| **B++ · RoboData `v2.6.2` (50Hz lag + excess shift)** | **100.0%** | **40** | **46.7% ± 11.5%** | **`40% / 60% / 40%`** | **78.0%** | **2.587** | **30.93 rad/s²** |
| **C · Clean oracle** | — | 40 | 52.0% ± 15.9% | `46% / 40% / 70%` | 86.7% | 2.833 | 29.37 rad/s² |

- **Paired tests (`N=150` rollouts @ `20k`)**:
  - `v2.4.4` vs. `Raw Dirty`: **`+9.33 pp`** (`95% CI [+0.00, +18.67]`, `34` wins / `20` losses, exact two-sided McNemar `p = 0.0759`).
  - `v2.4.4` vs. `Drop-Only`: **`+8.00 pp`** (`95% CI [-0.67, +16.67]`, `29` wins / `17` losses, `p = 0.1038`).
  - `v2.4.4` vs. `Old 17-Rule`: `+0.67 pp` transfer (`p = 1.00`) with tighter seed variance (`±6.1%` vs. `±10.0%`) and **`-22.8%` lower rollout acceleration (`31.73` vs. `41.11 rad/s²`)**.
  - **Controlled `v2.4.5` ablation on ALOHA (`arm_b_v245 × 3` on A100 `bf16`, deterministic baselines reused)**: Direct parquet audit confirmed `v2.4.5` cut worst-case tremor acceleration by **57× (`0.185 → 0.00324`, `0/40` episodes still flagged)** and achieved `40.83%` pooled `5k–20k` transfer (`+5.67 pp` vs. Raw Dirty, `p = 0.0352`), isolating the remaining `@20k` gap to the 4/8 unaligned 50 Hz dual-arm `control_lag` runs.
  - **Controlled `v2.6.2` bimanual 50 Hz lag + cohort-relative excess-shift rerun on ALOHA (`arm_b_v251` codebase, now released as `v2.6.2`, A100 `bf16` × 3 seeds, deterministic baselines reused)**: Upgrading 50 Hz lag detection (`[1,2,1]/4` zero-phase pre-filter + motion-weighted correlation excluding compliant grippers) lifted 5-frame lag recall from `4/8 (50%)` to **`8/8 (100%)`** while preserving `0` FP on clean runs and applying only the cohort-relative excess shift (`+5` frames, keeping the 2-frame PD servo lead intact). Downstream `@20k` full transfer jumped to **`46.7% ± 11.5%`** (`40% / 60% / 40%`, Accel RMS **`30.93 rad/s²`**, close to clean oracle `29.37`):
    - `@20k` (`N=150` paired): **`+14.00 pp`** vs. Drop-Only (`95% CI [+6.00, +22.00]`, `p = 0.0010`); **`+15.33 pp`** vs. Raw Dirty (`95% CI [+6.00, +24.67]`, `p = 0.0016`); significantly outperforms every single-component ablation (`+12.67 pp` vs. gate-only `34.0%`, `p = 0.0023`; `+15.33 pp` vs. lag-only `31.3%`, `p = 0.0001`; `+9.33 pp` vs. smooth-only `37.3%`, `p = 0.0164`); vs. Clean Oracle `-5.33 pp` (`p = 0.276` NS); vs. `v2.4.4` `+6.00 pp` (`p = 0.117` NS).
    - Pooled `5k–20k` (`N=600` paired): `40.17%`, **`+5.00 pp`** vs. Raw Dirty (`95% CI [+0.17, +9.83]`, `p = 0.0441`); vs. Drop-Only `+1.83 pp` (`p = 0.449` NS); vs. Clean Oracle `-4.67 pp` (`p = 0.0488`).

![3D Bimanual ALOHA v2.4.4 5-arm 3-seed benchmark](assets/aloha-3d-3seed-benchmark.png)

![Held-out pose #1034 2x2 closed-loop rollout comparison (v2.4.4)](assets/aloha-3d-2x2-v244.gif)

---

## 2. Track 2 · 4-Format `640×480` Physical Export (`robodata-workbench==2.4.4`)

Measured identically (`4` episodes × `100` frames = `400` frames, `LeRobotDataset len=400` readback pass, **`0.000 s`** max PTS drift) on both **Colab T4 (NVENC)** and **Colab A100-SXM4 (12-vCPU libx264 fallback)**:

| Source Format | Resolution | T4 NVENC (`2` vCPU) | A100 CPU (`12` vCPU) | A100 `deep_scan` | Max PTS Drift | Official `LeRobotDataset` |
| :--- | :---: | ---: | ---: | ---: | ---: | :---: |
| **ALOHA HDF5 (`.hdf5`)** | 640×480 dual-cam | **98.8 img/s** (`8.10 s`) | 68.8 img/s (`11.63 s`) | 265.1 ms | 0.000 s | Pass (`len=400`) |
| **RLDS (`.tfrecord.gz`)** | 640×480 | **104.0 img/s** (`3.85 s`) | 76.9 img/s (`5.20 s`) | 110.8 ms | 0.000 s | Pass (`len=400`) |
| **ROS 2 MCAP (`.mcap`)** | 640×480 | **92.4 img/s** (`4.33 s`) | **96.1 img/s** (`4.16 s`) | 140.8 ms | 0.000 s | Pass (`len=400`) |
| **ROS 1 Bag (`.bag` `bz2`)** | 640×480 | **111.9 img/s** (`3.57 s`) | 102.9 img/s (`3.89 s`) | 290.5 ms | 0.000 s | Pass (`len=400`) |

---

## 3. Track 4 · Real Physical 6-DoF SO-101 Mixed Faults (`lerobot/svla_so101_pickplace`, 5 Arms × 3 Seeds)

- **Setup**: 40 train / 10 untouched held-out test episodes (`[4, 9, 14, 19, 24, 29, 34, 39, 44, 49]`), `480×640` dual-camera RGB, official `ACTPolicy` (`8,000` steps, `bs=16`, NVIDIA RTX PRO 6000 Blackwell `bf16`), dual-rollout evaluation (`active_span` resets policy at active start `t = a0`; `full_span` resets at `t = 0`).
- **Zero-label curation (`v2.4.4`, `5.48 s`, score `55.3 → 97.8`)**: **`100.0% F1`** (`TP=22, FP=0, FN=0`), kept `40/40` valid eps (`9` spikes fixed, `4` tails aligned, `44` trimmed, `32` lags aligned, `13` smoothed). Old 17-Rule dropped `18` (`44` eps); Drop-Only left `16` eps.

| Arm (`@8k`, 3-Seed Mean) | Kept Eps | `full_span` L1 (°) ↓ | `full_span` Accel (°/s²) ↓ | `active_span` L1 (°) ↓ | `active_span` RMSE (°) ↓ | `active_span` Accel (°/s²) ↓ |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| **A · Raw dirty** | 62 | 4.78 | 2,317 | 4.93 | 7.70 | 2,342 |
| **D · Fair drop-only** | 16 | 5.35 | 3,106 | 5.12 | 8.45 | 2,246 |
| **V1 · Old 17-rule baseline** | 44 | 5.74 | 3,130 | 5.22 | 8.26 | 2,176 |
| **B · RoboData `v2.4.4`** | **40** | **5.23** | **2,710** | **5.21** | **8.60** | **2,267** |
| **C · Clean oracle** | 40 | 4.61 | 2,312 | 4.65 | 7.33 | 1,992 |

- **Honest physics note**: On `full_span`, `v2.4.4` beats both `Old 17-Rule` (`-0.52°`, `-13.4%` accel) and `Drop-Only` (`-0.13°`, `-12.7%` accel). On `active_span`, calling batch `adopt_lag_alignments` (`32` eps shifted) advances training actions ahead of the native `~3`-frame Feetech hardware servo delay still present in the un-shifted offline held-out test set (`+0.25°` apparent phase offset vs. un-shifted `Raw Dirty`, `p = 0.056`), demonstrating why `v2.3+` cohort calibration leaves uniform hardware servo delay as a non-penalizing blue info badge unless closed-loop phase lead is explicitly desired.

![Real SO-101 Mixed v2.4.4 5-arm 3-seed benchmark](assets/so101-mixed-3seed-benchmark.png)

---

## 4. Track 5 · Zero-Injection Native Real SO-101 (`lerobot/svla_so101_pickplace@f641879e2217`, 3 Seeds)

- **Zero-label curation (`v2.4.4` cohort-calibrated, no uniform lag shift)**: `Stage-1 49.8 ms`, `deep_scan 642.9 ms`, clean + physical export **`4.84 s`**. Kept **`40/40`** eps, repaired `3` real single-frame spikes, trimmed `40` native idle borders (`9,664 → 8,344` frames, `-13.7%`), score **`89.8 → 100.0`**.
- **Dual-rollout eval (Blackwell `bf16`, `N=30` ep-seed pairs)**:
  - **`@4,000` steps (`active_span`)**: `native_v244` beats `native_raw` on L1 (`4.77° vs. 4.84°`, `p=0.56`), p99 (`27.4° vs. 28.9°`, `-1.5°`), and **statistically significantly smoother acceleration (`1,912 vs. 2,179°/s²`, `-12.3%`, 95% CI `[-422, -111]`, two-sided Wilcoxon `p = 0.0020`)**.
  - **`@8,000` steps**: `native_raw` (`4.55°` active / `4.49°` full) edges `native_v244` (`4.70°` active, `p = 0.37` NS; `5.07°` full, `p = 0.0001`). Practical takeaway: trimming idle borders speeds up early convergence and cuts early jerk, while longer schedules on un-trimmed clips match motionless start borders more closely (keep a ~5-frame margin if your robot waits motionless for a trigger).

![Zero-injection native real SO-101 v2.4.4 3-seed benchmark](assets/so101-native-3seed-benchmark.png)

---

## 5. Track 6 · Zero-Injection Native Real Tactile Dexterous `TAPTIC` (3 Seeds)

- **Dataset**: `TAPTIC/eval_cardv2_haptic_base_20261204_pinch@983af9eb21c4` — real Franka Panda (6-DoF EE) + 12-DoF xHand + 15-axis tactile force sensors, dual `480×640` RGB @ `10 Hz` (`24` train / `6` held-out test, `ACTPolicy`, `6,000` steps, T4 `fp16`, 3 seeds).
- **Zero-label curation (`v2.4.4`, `27.71 s`, `Stage-1 231.1 ms`)**: Kept **`24/24`** eps, repaired **`87` real tactile force spikes across `22/24` eps** (`hard_errors 22 → 4`, avg score **`53.9 → 88.1`** `+34.2`), plus `18/24` eps smoothed via `smooth_high_jerk`.
- **3-Seed `@6k` Eval (both raw test & spike-cleaned state test reported verbatim)**:
  - `taptic_raw`: raw test all-18-DoF L1 **`0.0583`** (`clean-state 0.0572`: Franka EE `0.0286`, xHand 12-DoF `0.0715`).
  - `taptic_v244`: raw test all-18-DoF L1 **`0.0591`** (`clean-state 0.0581`: Franka EE `0.0287`, xHand 12-DoF `0.0728`; Seed 202 `v2.4.4` `0.0549` beats `raw` `0.0552`).
  - **Honest engineering takeaway**: Patching 87 real tactile spikes is zero-cost and keeps Franka EE tracking dead-even (`0.0287 vs. 0.0286`), while batch-applying `smooth_high_jerk` to 18/24 crisp 10 Hz dexterous pinch episodes slightly rounds rapid finger transitions (`+0.0013` xHand L1). On high-frequency dexterous hands, keep spike repair on and use RoboData's per-episode smoothing toggle selectively.

![Zero-injection real haptic TAPTIC v2.4.4 3-seed benchmark](assets/taptic-native-3seed-benchmark.png)

---

## 6. Track 3 · 2D PushT (`gym_pusht/PushT-v0`, 5 Arms × 3 Seeds = 3,000 Rollouts)

- **Setup**: 224-episode mixed-fault pool (`160` valid base eps: `40` clean, `24` spikes, `16` tail shortfalls, `32` idle-padded, `24` control lags, `24` alternating-frame hand tremors + `64` unrecoverable eps: `16` frozen, `16` blackout, `16` optical blur + flash occlusion, `16` stall + joint-limit saturation). Official `DiffusionPolicy` (`batch_size=64`, `20,000` steps, NVIDIA L4 `bf16`), evaluated at `5k, 10k, 15k, 20k` on **50 fixed scenes (`1000..1049`)** = `150` rollouts per arm at `@20k` (`600` across `5k–20k`).
- **Zero-label curation (`v2.4.4`, `12.0 s`, `Stage-1 565.5 ms`, score `67.4 → 90.0`)**:
  - **`RoboData v2.4.4`**: **`99.2% F1`** (`TP=64, FP=1, FN=0`), kept **`159/160`** valid eps (`24/24` spikes repaired, `16/16` tails aligned, `58` trimmed, `24/24` lags aligned, `24/24` tremors smoothed; `1` spike ep triggered `gripper_chatter` and was conservatively dropped).
  - **`Old 17-Rule Baseline`**: dropped `56` eps (`168` kept; missed all `32` `blur_occlude` + `stall_clip` failures and falsely dropped all `24` fixable tremor eps, **`53.3% F1`**).
  - **`Fair Drop-Only`**: dropped `152` eps, leaving only `72` demos (`45%` of valid data).

| Arm | Unrecoverable F1 | Kept Eps | `@10k` IoU | `@15k` IoU | `@20k` IoU (`N=150`) | Seeds (`42 / 102 / 202`) | `@20k ≥80%` | `@20k ≥95%` | `@20k` Accel RMS ↓ |
| :--- | ---: | ---: | ---: | ---: | ---: | :---: | ---: | ---: | ---: |
| **A · Raw dirty** | — | 224 | 60.2% | 64.7% | 64.5% ± 2.9% | `63.7 / 67.7 / 62.0%` | 46.7% | 32.7% | 884.4 |
| **D · Fair drop-only** | — | 72 | 52.6% | 61.1% | 57.1% ± 5.5% | `59.5 / 50.8 / 60.9%` | 31.3% | 18.7% | 674.9 |
| **V1 · Old 17-rule baseline** | 53.3% | 168 | 69.8% | 74.0% | 77.9% ± 3.6% | `75.3 / 76.4 / 81.9%` | 62.0% | 46.0% | 684.9 |
| **B · RoboData `v2.4.4` (`SG w5,p2`)** | **99.2%** | **159** | 71.3% | 73.2% | 71.5% ± 4.6% | `66.3 / 74.7 / 73.6%` | 56.7% | 39.3% | 1,045.5 |
| **B+ · RoboData `v2.4.5` (adaptive)** | **99.2%** | **159** | **70.3%** | **73.3%** | **76.4% ± 6.3%** | **`73.8 / 83.5 / 71.8%`** | **64.7%** | **48.7%** | **546.1** |
| **C · Clean oracle** | — | 160 | 73.4% | 71.4% | 79.1% ± 7.9% | `88.0 / 73.2 / 75.9%` | 66.7% | 48.7% | 590.6 |

- **Controlled `v2.4.5` single-variable ablation (`arm_b_v245 × 3` on identical L4 `bf16`, reusing deterministic `arm_a/d/v1/c` baselines; `N=150` @ `20k`)**:
  - **Parquet audit**: `0/159` episodes still flagged for jerk (`median_acc = 5.68`, `max_acc = 42.57`).
  - **`v2.4.5` vs. `v2.4.4`**: **`+4.88 pp` IoU** (`71.5% → 76.4%`, `86` wins / `54` losses, **two-sided Wilcoxon `p = 0.0251`**), `+8.00 pp` `≥80%` (`56.7% → 64.7%`), `+9.33 pp` `≥95%` (`39.3% → 48.7%`), and **`-47.8%` lower rollout acceleration (`1,045.5 → 546.1`, the smoothest policy in the entire 6-arm table — even `-7.5%` smoother than Clean Oracle's `590.6`!)**.
  - **`v2.4.5` vs. `Raw Dirty`**: **`+11.93 pp` IoU** (`95% CI [+5.68, +18.41]`, **`p = 3.82e-5`**), **`+18.00 pp` `≥80%`** (`p = 0.00020`), **`+16.00 pp` `≥95%`** (`p = 0.0012`). Across all `5k–20k` (`N=600`): **`+10.73 pp` IoU** (`p = 9.15e-12`).
  - **`v2.4.5` vs. `Drop-Only`**: **`+19.33 pp` IoU** (`95% CI [+12.93, +25.86]`, **`p = 1.46e-7`**), **`+33.33 pp` `≥80%`** (**`p = 3.91e-10`**), **`+30.00 pp` `≥95%`** (**`p = 1.36e-9`**).
  - **`v2.4.5` vs. `Old 17-Rule`**: Completely closes `v2.4.4`'s `-6.34 pp` (`p=0.016`) deficit (`-1.47 pp`, `p = 0.51` NS) while beating `Old 17-Rule` on `≥80%` (`64.7% vs. 62.0%`), `≥95%` (`48.7% vs. 46.0%`), smoothness (**`-20.3%`, `546.1 vs. 684.9`**), and bad-demo F1 (**`99.2% vs. 53.3%`**).
  - **`v2.4.5` vs. `Clean Oracle`**: **Statistically indistinguishable from Clean ceiling across every metric** — recovers **`96.6%`** of Clean IoU (`76.4% vs. 79.1%`, `p = 0.248` NS), `≥80%` (`64.7% vs. 66.7%`, `p = 0.766` NS), and **ties Clean exactly on `≥95%` precision (`48.7% vs. 48.7%`, `p = 1.00`)** while running `-7.5%` smoother (`546.1 vs. 590.6`).

![2D PushT v2.4.5 adaptive smoother ablation benchmark](assets/pusht-2d-benchmark.png)

---

> Earlier `v1.6.1` / `v2.0.1` single-seed & 4-arm baselines and local RTX 3060 ablations remain archived in git history, [ABLATION_3D_ALOHA_SO101.md](ABLATION_3D_ALOHA_SO101.md), and [ABLATION_PUSHT.md](ABLATION_PUSHT.md).
