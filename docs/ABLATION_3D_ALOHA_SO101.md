# 3D Manipulation Cleaning Ablation: MuJoCo Bimanual ALOHA (Closed-Loop) & Real Physical SO-101 Hardware

> **TL;DR**: Does RoboData's non-destructive field self-rescue (`repair_all_spikes` + `align_tail_mismatches` + `adopt_all_trims` + `drop_below_score`) measurably improve **3D bimanual & physical robot manipulation policies** without losing valid demonstrations?
> - **Part A — 3D Closed-Loop MuJoCo 14-DoF Bimanual ALOHA (`gym_aloha/AlohaTransferCube-v0`, 50 fixed 3D cube-pose seeds)**: Zero-label cleaning in **23.32 s** achieved **100.0% F1** on unrecoverable faults (`TP=16, FP=0, FN=0`), **rescued 14/14 (100%)** isolated-spike & camera-tail-shortfall episodes without dropping a single valid demo, raised closed-loop **3D cube lift rate from 16.0% → 42.0% (+26.0 pp, 2.6×)** and **bimanual mid-air handover rate from 10.0% → 36.0% (+26.0 pp, 3.6×)**, and cut 3D joint command acceleration tremor by **75.2%** (`31.52 → 7.81 rad/s²`).
> - **Part B — Real Physical 6-DoF SO-101 Dual-Camera Hardware (`lerobot/svla_so101_pickplace`, 10 untouched real-robot test episodes)**: Zero-label cleaning in **27.80 s** achieved **100.0% F1** (`TP=12, FP=0, FN=0`), **rescued 11/11 (100%)** spike/tail episodes, lowered held-out real-hardware chunk L1 error from **4.301° → 3.709° (-13.8%)**, reduced `p99` worst-case joint spike error from **31.424° → 27.097° (-4.33°)**, and cut predicted trajectory acceleration RMS by **51.9%** (`2,814.1 → 1,354.9 deg/s²`).

![3D Bimanual ALOHA & Real SO-101 Ablation Chart](assets/ablation-3d-aloha-chart.png)

### Same-Seed 3D MuJoCo Closed-Loop Rollout Comparison (Seed #1003)

![Arm A Dirty vs Arm B RoboData v1.6 Cleaned 3D ALOHA Rollout](assets/ablation-3d-aloha-rollout.gif)

---

## 1. Part A: 3D Closed-Loop Bimanual ALOHA (`gym_aloha/AlohaTransferCube-v0`)

### Experimental Design (Oracle-Matched 40-Demo Controlled Protocol)

To avoid confounding cleaning quality with dataset size, all three arms share the **exact same 40 underlying human demonstrations** (`ep 0..39` of [`lerobot/aloha_sim_transfer_cube_human`](https://huggingface.co/datasets/lerobot/aloha_sim_transfer_cube_human), 50 Hz, 14-DoF bimanual ViperX 300):
- **Arm A — Raw Dirty 3D Teleop (56 eps / 24,000 frames)**: 40 valid human demonstrations subjected to realistic field faults (8 episodes with isolated 1-frame servo bit-flip spikes `≥ 18× joint_std`, 6 episodes with `Ctrl+C` camera tail-frame drops `-8 frames`, 16 episodes with `1.1s` head + `0.9s` tail operator hesitation dead-zones) randomly shuffled with **16 unrecoverable corrupted episodes** (6 frozen dead-teleop, 5 camera blackout + blind drift, 5 sustained high-frequency tremor).
- **Arm B — RoboData Studio v1.6 Auto-Cleaned (40 eps / 16,024 frames)**: Exact Arm A processed through `StudioManager` with **zero ground-truth labels** (`repair_all_spikes` → `align_tail_mismatches` → `adopt_all_trims` → `drop_below_score < 76` → physical LeRobot v3.0 export).
- **Arm C — Clean Reference (40 eps / 16,000 frames)**: The 40 untouched clean human demonstrations prior to fault/idle injection.

All three arms train the **exact same** `SpatialSoftmax ConvResNet + 2-Layer Transformer Action-Chunk Policy` (`chunk_size=25` / `0.50 s` @ 50 Hz, `[-1, +1]` min-max scaling, `AdamW 3e-4`, `batch_size=128`, `EMA 0.995`, `4,000` steps, seed `42` on `NVIDIA GeForce RTX 3060 Laptop GPU`) and run **ACT temporal ensembling** across **50 fixed 3D cube-pose seeds (`1000..1049`, 400 steps each)**:

| Training Arm | Train Ep / Frames | 3D Cube Lift (`r≥1`) | Bimanual Handover (`r≥2`) | Full Transfer (`r=4`) | Mean Peak Reward | Joint Accel RMS (rad/s²) |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| **Arm A — Raw Dirty 3D Teleop** | 56 / 24,000 | 16.0% | 10.0% | 0.0% | 0.26 | 31.52 |
| **Arm B — RoboData v1.6 Auto-Cleaned** | **40 / 16,024** | **42.0% (+26.0 pp)** | **36.0% (+26.0 pp)** | **2.0% (+2.0 pp)** | **0.82 (3.2×)** | **7.81 (-75.2%)** |
| **Arm C — Untrimmed Clean Reference** | 40 / 16,000 | 30.0% | 28.0% | 10.0% | 0.68 | 8.12 |

> **Why did Arm B exceed untrimmed Arm C on 3D Cube Lift (`42.0%` vs `30.0%`) and Bimanual Handover (`36.0%` vs `28.0%`)?**
> Removing static head/tail operator hesitation frames (`adopt_all_trims`) prevents the action-chunk policy from learning stationary modes near the start pose while `repair_all_spikes` eliminates `outlier_squeezed` min-max dynamic-range compression without sacrificing any of the 14 spike/tail-corrupted demonstrations.

---

## 2. Part B: Real Physical 6-DoF SO-101 Dual-Camera Hardware Held-Out Evaluation

Using real physical SO-101 robot hardware trajectories from [`lerobot/svla_so101_pickplace`](https://huggingface.co/datasets/lerobot/svla_so101_pickplace) (`50` episodes, `11,939` frames @ `30 Hz`, dual 4:3 cameras `observation.images.up` + `observation.images.side`, joint angles in degrees):
- **Stratified Held-Out Split**: Every 5th episode (`[4, 9, 14, ..., 49]`, **10 episodes / 2,275 real-hardware frames** evenly spanning all 5 tabletop brick placements) is held out completely untouched for evaluation.
- **Training Split**: 32 clean underlying demos (`Arm C`) vs 44 dirty field episodes (`Arm A`: 6 isolated servo spikes + 5 camera tail drops + 12 head/tail idle zones + 12 frozen/blackout/tremor garbage episodes) vs zero-label RoboData Studio output (`Arm B`: **100.0% F1**, **11/11 spike & tail demos rescued → 32 clean episodes / 6,436 frames exported in 27.80 s**).
- Identical Dual-Camera Visual ACT-Chunking Policies (`chunk_size=15` / `0.50 s` @ 30 Hz, `3,000` steps, seed `42`):

| Training Arm | Train Ep / Frames | Held-Out Chunk L1 Error (↓) | Held-Out RMSE (↓) | `p99` Worst-Case Spike Error (↓) | Pred. Accel RMS (deg/s², ↓) |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **Arm A — Raw Dirty Real Teleop** | 44 / 11,527 | 4.301° | 7.627° | 31.424° | 2,814.1 |
| **Arm B — RoboData v1.6 Auto-Cleaned** | **32 / 6,436** | **3.709° (-13.8%)** | **6.801° (-10.8%)** | **27.097° (-4.33°)** | **1,354.9 (-51.9%)** |
| **Arm C — Clean Real Reference** | 32 / 7,437 | 3.498° | 6.560° | 26.474° | 1,605.8 |

---

## 3. Zero-Ground-Truth Studio Detection & Non-Destructive Rescue Summary

| Studio Metric | Part A: 3D Bimanual ALOHA (`56` eps) | Part B: Real Physical SO-101 (`44` eps) |
| :--- | ---: | ---: |
| Stage-1 Columnar Open | **1,039.6 ms** | **1,325.4 ms** |
| Stage-2 Async Video Deep Scan | **1,257.1 ms** | **2,834.1 ms** |
| Total Clean + Physical H.264 Export Time | **23.32 s** | **27.80 s** |
| Unrecoverable Fault Precision / Recall / F1 | **100.0% / 100.0% / 100.0%** (`16/16`) | **100.0% / 100.0% / 100.0%** (`12/12`) |
| Non-Destructively Rescued Spike + Tail Demos | **14 / 14 (100.0%)** | **11 / 11 (100.0%)** |
| Studio Dataset Health Score Lift | **76.1 → 99.3** | **69.3 → 97.6** |

---

## 4. Reproducing Locally

```bash
# Requires CUDA PyTorch + gym-aloha (mujoco >= 3.8) in an isolated environment
work\ablation_venv\Scripts\python.exe -u scripts\ablation_3d_aloha_so101.py
```

Raw per-seed rewards and full numeric outputs are written to `work/ablation_3d/ablation_3d_results.json`.
