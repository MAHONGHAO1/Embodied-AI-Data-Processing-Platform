# Cloud GPU Multi-Track Benchmarks (Official LeRobot Policies)

Every table below comes from end-to-end NVIDIA Colab GPU runs (`L4 bf16` and `T4 fp16`) using **unmodified official HuggingFace LeRobot policies** (`ACTPolicy` and `DiffusionPolicy`).

All curation was performed with **zero ground-truth fault labels** (`robodata-workbench==1.6.1`, whose 17 deterministic checks and batch rescue actions — `repair_all_spikes`, `align_tail_mismatches`, `adopt_all_trims`, `drop_below_score` — match `v2.0.1`). To keep the comparison honest, we include a **Fair Drop-Only baseline (Arm D)** that trims the same idle regions as RoboData and drops every unrecoverable, spike, and tail-mismatch episode instead of repairing fixable ones.

## Reproducible Colab Notebooks

| Track | Policy / Hardware | Notebook |
| :--- | :--- | :---: |
| 1. 4-Format `640×480` Export + 3D Bimanual ALOHA | Official `ACTPolicy` (`480×640`, L4 `bf16`) | [![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/blob/main/notebooks/colab_01_aloha_and_export_bench.ipynb) |
| 2. 2D PushT Closed-Loop | Official `DiffusionPolicy` (T4 `fp16`) | [![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/blob/main/notebooks/colab_02_pusht_diffusion.ipynb) |
| 3. Real 6-DoF SO-101 Dual-Camera (Fault-Injected) | Official `ACTPolicy` (`480×640`, T4 `fp16`) | [![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/blob/main/notebooks/colab_03_so101_real_vla.ipynb) |
| 4. Real 6-DoF SO-101 **Zero-Injection Native** (3 Seeds) + `TAPTIC` Audit | Official `ACTPolicy` (`480×640`, twin T4 `fp16`) | [![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/blob/main/notebooks/colab_04_so101_native_real.ipynb) |

---

## 1. 3D Bimanual ALOHA (`gym_aloha/AlohaTransferCube-v0`, 3 Seeds)

- **Setup**: 3 training seeds (`42, 102, 202`) × 4 arms × `20,000` steps (`batch_size=32`, `chunk_size=100`, ResNet-18 ImageNet backbone, NVIDIA L4 `bf16`). Evaluated at `5k, 10k, 15k, 20k` across **50 fixed 3D cube-pose seeds (`1000..1049`)** = `150` closed-loop rollouts per arm per checkpoint (`600` rollouts per arm across `5k–20k`).
- **Eval note**: Uses bit-exact lazy single-camera rendering (rendering `top` only when `policy._action_queue` is empty instead of rendering all 3 cameras on every physics step), verified pixel- and reward-identical to the default wrapper (`51 min → 35.1 s` per 50-seed checkpoint).
- **Zero-label curation**: **`100.0% F1`** on unrecoverable faults (`TP=16, FP=0, FN=0`), **`8/8`** encoder spikes rescued, **`6/6`** tail shortfalls aligned, score `76.1 → 99.3` in **`36.82 s`**.

| Arm | Train Eps | Peak Full Transfer (5k–20k, `N=150`) | Seed 42 / 102 / 202 Peaks | Matched 10k (`N=150`) | Matched 20k (`N=150`) | Mean 5k–20k (`N=600`) | Action Accel RMS ↓ (Avg 5k–20k) |
| :--- | ---: | ---: | :---: | ---: | ---: | ---: | ---: |
| **Arm A · Raw dirty** | 56 | 20.0% ± 3.5% | `22% / 22% / 16%` | 12.0% | 17.3% | 11.8% | 45.1 rad/s² |
| **Arm D · Fair drop-only** | 26 | 42.0% ± 10.0% | `42% / 32% / 52%` | 28.7% | 32.0% | 30.8% | 37.3 rad/s² |
| **Arm B · RoboData (auto-rescue)** | **40** | **48.0% ± 10.0%** | **`48% / 38% / 58%`** | **42.0%** | **39.3%** | **39.2%** | **37.9 rad/s²** |
| **Arm C · Clean ceiling** | 40 | 56.0% ± 12.0% | `56% / 44% / 68%` | 51.3% | 48.0% | 48.7% | 35.5 rad/s² |

### Paired Statistical Tests (10,000-iteration bootstrap 95% CI, two-sided Wilcoxon)

| Evaluation Slice | Comparison | Full-Transfer Diff | 95% Bootstrap CI | Wilcoxon `p` |
| :--- | :--- | ---: | :---: | ---: |
| Peak within 5k–20k (`N=150`) | Arm B vs. Arm A (Raw dirty) | **+28.0 pp** (`2.40×`) | `[+18.7, +37.3]` | `9.61e-08` |
| Peak within 5k–20k (`N=150`) | Arm B vs. Arm D (Drop-only) | **+6.0 pp** | `[-3.3, +15.3]` | `0.208` |
| Peak within 5k–20k (`N=150`) | Arm B vs. Arm C (Clean ceiling) | `-8.0 pp` (`85.7%` recovery) | `[-16.7, +0.7]` | `0.077` |
| Mean across 5k–20k (`N=600`) | Arm B vs. Arm A (Raw dirty) | **+27.3 pp** (`3.31×`) | `[+23.0, +31.7]` | `3.54e-28` |
| Mean across 5k–20k (`N=600`) | Arm B vs. Arm D (Drop-only) | **+8.3 pp** | `[+3.7, +13.2]` | `4.64e-04` |
| Mean across 5k–20k (`N=600`) | Arm B vs. Arm C (Clean ceiling) | `-9.5 pp` | `[-13.7, -5.3]` | `1.16e-05` |
| Matched 10k (`N=150`) | Arm B vs. Arm A (Raw dirty) | **+30.0 pp** | `[+20.7, +39.3]` | `1.43e-08` |
| Matched 10k (`N=150`) | Arm B vs. Arm D (Drop-only) | **+13.3 pp** | `[+4.7, +22.0]` | `0.0039` |
| Matched 20k (`N=150`) | Arm B vs. Arm A (Raw dirty) | **+22.0 pp** | `[+13.3, +31.3]` | `8.60e-06` |
| Matched 20k (`N=150`) | Arm B vs. Arm D (Drop-only) | **+7.3 pp** | `[-2.0, +17.3]` | `0.131` |

![3-seed 3D Bimanual ALOHA benchmark chart](assets/aloha-3d-3seed-benchmark.png)

![Held-out seed #1042 2x2 closed-loop rollout comparison](assets/aloha-3d-2x2-eval1042.gif)

---

## 2. 2D PushT (`gym_pusht/PushT-v0`, Seed 42)

- **Setup**: 4 arms × `20,000` steps (`batch_size=64`, NVIDIA T4 `fp16`), evaluated at `5k, 10k, 15k, 20k` on **50 fixed seeds (`1000..1049`)** via batched `SyncVectorEnv(25)`.
- **Zero-label curation**: score `81.1 → 99.3`, **`FP = 0`**, `45` spikes rescued, `24` tails aligned, `63` trimmed, `32` dropped (`176` episodes kept).

| Arm | Train Eps | 15k Mean Max IoU | 20k Mean Max IoU | 20k Success (IoU ≥ 80%) | 20k Strict (IoU ≥ 95%) | 20k Accel RMS ↓ |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| **Arm A · Raw dirty** | 208 | 55.1% | 60.7% | 40.0% | 24.0% | 616.3 px/s² |
| **Arm D · Fair drop-only** | 104 | 61.4% | 59.2% | 44.0% | 28.0% | 660.5 px/s² |
| **Arm B · RoboData** | **176** | **69.3%** | **67.8%** | **46.0%** | **32.0%** | **599.5 px/s²** |
| **Arm C · Clean ceiling** | 160 | 76.5% | 78.3% | 68.0% | 48.0% | 575.9 px/s² |

- Single-seed paired Wilcoxon on peak Mean Max IoU (`N=50`): Arm B vs. Arm A `+8.5 pp` (`p = 0.053`), Arm B vs. Arm D `+7.8 pp` (`p = 0.092`), Arm B recovers **`88.4%`** of Arm C (`69.3%` vs `78.3%`).

![2D PushT 4-arm DiffusionPolicy benchmark](assets/pusht-2d-benchmark.png)

---

## 3. Real Physical 6-DoF SO-101 (`lerobot/svla_so101_pickplace`, Seed 42)

- **Setup**: 4 arms × `8,000` steps (`batch_size=16`, `480×640` dual-camera RGB, NVIDIA T4 `fp16`), evaluated on **10 completely untouched real-robot held-out episodes** (`[4, 9, 14, 19, 24, 29, 34, 39, 44, 49]`, 30-step / 1.0 s action chunks).
- **Zero-label curation**: **`93.33% F1`** (`TP=14, FP=0, FN=2`), score `74.4 → 98.0`, `11` spikes rescued, `6` tails aligned, `45` trimmed.

| Arm | Train Eps | 8k Mean L1 (°) ↓ | 8k RMSE (°) ↓ | 8k p99 Tail Error (°) ↓ | 8k Accel RMS (°/s²) ↓ |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **Arm A · Raw dirty** | 56 | 4.40 | 7.81 | 30.58 | 465.1 |
| **Arm D · Fair drop-only** | 26 | 4.80 | 8.09 | 31.27 | 504.2 |
| **Arm B · RoboData** | **40** | **4.59** | **7.67** | **29.17** | **492.6** |
| **Arm C · Clean ceiling** | 40 | 4.32 | 7.36 | 28.32 | 499.0 |

- **Why mean L1 looks flat on raw data**: ACT trains with L1 loss, which is median-seeking and insensitive to sparse outliers in open-loop evaluation. The risk shows up in tail-sensitive hardware safety metrics (`RMSE` and `p99`, where Arm B beats Arm A at both `4k` and `8k`) and under compounding error in closed-loop rollouts (Tracks 1 and 2). Compared to **Drop-Only (Arm D)**, Arm B wins on all 4 metrics at both `4k` and `8k`.

![Real SO-101 4-arm ACTPolicy benchmark](assets/so101-real-benchmark.png)

---

## 4. Multi-Format `640×480` Export Benchmark (Colab L4)

| Source Format | Resolution | Throughput | Wall Time | Max PTS Drift | Official `LeRobotDataset` Readback |
| :--- | :---: | ---: | ---: | ---: | :---: |
| **ALOHA HDF5 (`.hdf5`)** | 640×480 dual-cam | 58.6 img/s | 13.66 s | 0.000 s | Pass (`len=400`) |
| **RLDS (`.tfrecord.gz`)** | 640×480 | 50.3 img/s | 7.95 s | 0.000 s | Pass (`len=400`) |
| **ROS 2 MCAP (`.mcap`)** | 640×480 | 48.6 img/s | 8.22 s | 0.000 s | Pass (`len=400`) |
| **ROS 1 Bag (`.bag` `bz2`)** | 640×480 | 62.1 img/s | 6.44 s | 0.000 s | Pass (`len=400`) |

---

## 5. Zero-Injection Native Real SO-101 (`lerobot/svla_so101_pickplace@f641879e2217`, 3 Seeds)

To test real-world teleoperation flaws **with zero synthetic fault injection**, we ran `native_raw` vs. `native_robodata` on the untouched official HuggingFace real-robot dataset `lerobot/svla_so101_pickplace` (rev `f641879e2217`, 30 fps):

- **Split & training**: 40 train episodes / 10 untouched held-out test episodes (`[4, 9, 14, 19, 24, 29, 34, 39, 44, 49]`), official LeRobot `ACTPolicy` (`480×640` dual-cam RGB), `8,000` steps (`batch_size=16`, evaluated at `4k` and `8k`), **3 seeds (`42, 102, 202`)**, split evenly across twin identical Colab Tesla T4 GPUs (`fp16`).
- **Automatic zero-label curation (`robodata-workbench==2.0.1`)**: `Stage-1` opened in **`226.4 ms`**, `deep_scan` finished in **`6.02 s`**, clean + export took **`31.83 s`**. Kept **`40/40`** episodes (`0` dropped), repaired **`3` real single-frame spikes** on `action[5]` (`ep#2@f92`, `ep#4@f101`, `ep#31@f110`, hard errors `3 → 0`), and trimmed **`1,320` native idle border frames** (`9,664 → 8,344` frames, **`-13.7%`**, avg quality score **`89.8 → 97.8`**). At matched `8,000` steps (`128K` samples), `native_robodata` completes `15.34` effective epochs on real motion vs. `13.25` for `native_raw` (`1.158×`).
- **Dual-window evaluation** (both reported verbatim; paired differences are `robodata - raw`, negative = lower error / smoother motion; 10,000-iter bootstrap 95% CI & exact two-sided Wilcoxon signed-rank `p`):

### A. Final Checkpoint — `8,000` Steps (`N = 30` seed × episode pairs)

| Window & Metric | `native_raw` (3-seed Mean ± SD) | `native_robodata` (3-seed Mean ± SD) | Seed-Mean Diff | Per-Ep Paired Diff (%) | 95% Bootstrap CI | Wilcoxon `p` | Seeds Won |
| :--- | ---: | ---: | ---: | ---: | :---: | ---: | :---: |
| **`active_span` · Mean L1 (°) ↓** | 4.67 ± 0.10 | **4.58 ± 0.03** | `-0.09°` | `-0.10°` (`-2.07%`) | `[-0.19, -0.00]` | `0.080` | **3/3** |
| **`active_span` · RMSE (°) ↓** | 7.43 ± 0.16 | **7.31 ± 0.19** | `-0.12°` | **`-0.19°` (`-2.53%`)** | `[-0.40, +0.04]` | **`0.045`** | **3/3** |
| **`active_span` · p99 (°) ↓** \* | 27.34 ± 0.73 | **26.59 ± 0.64** | `-0.75°` | `-0.05°` (`-0.18%`) | `[-1.73, +1.73]` | `0.919` | **3/3** |
| **`active_span` · Accel RMS (°/s²) ↓** | 912.7 ± 95.6 | **881.0 ± 108.6** | **`-31.7`** | **`-31.7` (`-3.48%`)** | **`[-58.4, -6.2]`** | **`0.017`** | **3/3** |
| **`active_span` · Onset L1 (°) ↓** | **5.32 ± 0.24** | 5.54 ± 0.27 | `+0.22°` | `+0.22°` (`+4.11%`) | `[-0.46, +0.98]` | `0.887` | 0/3 |
| **`active_span` · Stall ratio ↓** | 0.00% | 0.00% | `0.00%` | `0.00%` | `[0.00, 0.00]` | `1.000` | — |
| `full_span` · Mean L1 (°) ↓ | **4.36 ± 0.09** | 4.55 ± 0.03 | `+0.19°` | `+0.19°` (`+4.46%`) | `[+0.09, +0.30]` | `0.0017` | 0/3 |
| `full_span` · RMSE (°) ↓ | **7.25 ± 0.12** | 7.73 ± 0.23 | `+0.48°` | `+0.44°` (`+6.19%`) | `[+0.16, +0.75]` | `0.015` | 0/3 |
| `full_span` · p99 (°) ↓ \* | **27.26 ± 0.36** | 29.90 ± 1.13 | `+2.64°` | `+3.17°` (`+11.66%`) | `[+1.00, +5.53]` | `0.0054` | 0/3 |
| `full_span` · Accel RMS (°/s²) ↓ | 839.4 ± 67.4 | **800.3 ± 96.2** | **`-39.1`** | **`-39.1` (`-4.66%`)** | **`[-65.3, -12.3]`** | **`0.0071`** | **3/3** |

<sub>\* Seed-mean `p99` is computed over pooled frames within each seed (then averaged across 3 seeds); paired diff / 95% CI / Wilcoxon `p` operate on the 30 individual per-episode `p99` values. Per-seed `active_span` `@8k`: **s42** L1 `4.60 vs 4.61`, RMSE `7.21 vs 7.27`, p99 `26.05 vs 26.49`, acc `942.7 vs 963.6`; **s102** L1 `4.55 vs 4.61`, RMSE `7.20 vs 7.43`, p99 `26.41 vs 27.78`, acc `755.5 vs 802.5`; **s202** L1 `4.59 vs 4.78`, RMSE `7.53 vs 7.59`, p99 `27.30 vs 27.74`, acc `944.8 vs 972.1`.</sub>

### B. Early (`4,000` steps) & Pooled `4k + 8k` (`N = 60` pairs)

- **`4,000` steps `active_span` (`N=30`)**: `L1 4.70 vs 4.75°` (`p=0.452`), `RMSE 7.34 vs 7.58°` (`-3.16%, p=0.124`, `20/30` pairs), global `p99 26.82 vs 28.78°` (`-1.96°`, `3/3` seeds, per-ep `p=0.328`), `Accel RMS 872.2 vs 884.5 deg/s²` (`p=0.262`), `Onset L1 5.58 vs 5.87°` (`-4.87%, p=0.164`). On `full_span`: `L1 4.64 vs 4.50°` (`p=0.028`), `Accel RMS 792.3 vs 816.0 deg/s²` (`-2.90%, p=0.064`).
- **Pooled `4k + 8k` `active_span` (`N=60`)**: `L1 4.64 vs 4.71°` (`-1.52%, p=0.078`, `3/3` seeds), **`RMSE 7.33 vs 7.51°` (`-2.85%`, 95% CI `[-0.38, -0.04]`, `p=0.013`, `40/60` pairs)**, global `p99 26.71 vs 28.06°` (`3/3` seeds, per-ep `p=0.467`), **`Accel RMS 876.6 vs 898.6 deg/s²` (`-2.45%`, 95% CI `[-39.7, -4.3]`, `p=0.015`, `3/3` seeds)**, `Onset L1 5.56 vs 5.59°` (`p=0.283`).

![Zero-injection native real SO-101 3-seed benchmark](assets/so101-native-3seed-benchmark.png)

- **Why `active_span` improves while untrimmed `full_span` rises (practical takeaway)**: `native_raw` spends `13.7%` of its training frames memorizing "sit motionless at the dead-air start/end", so it fits those idle lead-in/out borders more tightly on untrimmed held-out clips. Inside the **actual pick-and-place motion (`active_span`)**, trimming idle air + patching the 3 real `action[5]` spikes cuts `L1`, `RMSE` (`p = 0.045`), global `p99`, and acceleration jitter (`p = 0.017`) on **3/3 seeds** at `8k` steps — and smooths acceleration even on `full_span` (`-4.66%, p = 0.0071`). If your real-robot controller waits motionless for a start cue, keep a short **~5-frame idle lead-in margin** rather than trimming flush to frame 0.

### C. Bonus Read-Only Real Haptic Audit (`TAPTIC`)

Scanned `TAPTIC/eval_cardv2_haptic_base_20261204_pinch` (pinned rev `983af9eb21c4`, `30` real haptic/dexterous episodes, `6,450` frames) read-only with `robodata-workbench==2.0.1` (`Stage-1 395.8 ms`, `deep_scan 2.14 s`): found isolated single-frame bilateral spikes in **`27/30` episodes (`98` total repairable spots)**. Dry-running `repair_all_spikes` lifted avg quality score from **`55.0 → 80.7` (`+25.7`)** and cut hard-error episodes from **`27 → 5`** — conservatively leaving the remaining 5 non-isolated multi-frame anomalies flagged without interpolating them.

---

> Earlier local RTX 3060 ablations are kept for history in [ABLATION_3D_ALOHA_SO101.md](ABLATION_3D_ALOHA_SO101.md) and [ABLATION_PUSHT.md](ABLATION_PUSHT.md).
