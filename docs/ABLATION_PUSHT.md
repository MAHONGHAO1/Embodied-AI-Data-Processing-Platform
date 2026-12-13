# Closed-Loop Simulation Ablation: Does RoboData Cleaning Actually Improve Policy Training?

> **TL;DR**: On HuggingFace [`lerobot/pusht`](https://huggingface.co/datasets/lerobot/pusht) with realistic teleop faults injected (27.2% corrupted episodes + 70 head/tail idle dead-zones), **two clicks in RoboData Studio** (`drop_below_score < 80` + `adopt_all_trims`, completed in **6.81 s** with zero ground-truth labels) raised closed-loop **Visual DDIM Diffusion Policy** success rate from **0.0% -> 14.0% (+14.0 pp)** and mean peak PushT coverage from **12.5% -> 58.8% (+46.3 pp)** over **50 identical `gym-pusht/PushT-v0` evaluation seeds** — closely tracking the clean reference ceiling (**10.0%** success / **57.1%** peak coverage).

![PushT Closed-Loop Ablation Chart](assets/ablation-pusht-chart.png)

### Same-Seed Closed-Loop Rollout Comparison (Seed #1039)

![Arm A Dirty vs Arm B RoboData Cleaned Rollout](assets/ablation-pusht-rollout.gif)

---

## 1. Main Quantitative Results (50 Fixed `gym-pusht/PushT-v0` Rollouts per Arm)

All three arms use the **exact same** model architecture (`SpatialSoftmax ResNet + FiLM-MLP DDIM Diffusion Policy`, `To=2, Tp=8, Ta=4`), random seed (`42`), batch size (`128`), optimizer (`AdamW 3e-4` + cosine schedule + `EMA 0.995`), and compute budget (`5,000` gradient steps on `NVIDIA GeForce RTX 3060 Laptop GPU`):

| Training Arm | Train Episodes | Train Frames | Closed-Loop Success Rate (50 seeds) | Mean Max Coverage | Mean Final Coverage | Eval Action Jerk (px/s²) | Train Time |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Arm A — Raw Dirty Teleop** | 206 | 28,730 | **0.0%** | 12.5% | 0.4% | 15.27 | 152.3 s |
| **Arm B — RoboData Studio Auto-Cleaned** | 153 | 19,484 | **14.0% (+14.0 pp)** | **58.8% (+46.3 pp)** | **32.9%** | **6.72 (-8.55)** | 167.1 s |
| **Arm C — Clean `lerobot/pusht` Ceiling** | 206 | 25,650 | 10.0% | 57.1% | 31.2% | 7.07 | 170.4 s |

---

## 2. RoboData Studio Detection & Trimming Accuracy (Zero Ground Truth)

To mirror real-world teleop failure modes observed in our [9-dataset public HuggingFace audit](PUBLIC_STUDIO_AUDIT.md), Arm A injected **56 corrupted episodes** (14 frozen/stuck + 14 single-frame encoder spikes + 14 high-jerk teleop tremor + 14 camera blackouts with blind drift) and **3,080 head/tail idle dead-zone frames** across 70 clean episodes.

Running `StudioManager` (provenance: first recorded at `v1.0.1`; for current `v2.4+` 3-seed 3D ALOHA & native SO-101 experiments see [BENCHMARKS_CLOUD.md](BENCHMARKS_CLOUD.md)) with strictly two batch actions (`drop_below_score < 80` + `adopt_all_trims` -> logical LeRobot v3.0 export):

| Metric | Measured Result |
| :--- | :--- |
| Stage 1 Instant Load (`206` eps) | **3548.2 ms** |
| Stage 2 Background Video Deep Scan | **2918.5 ms** |
| Logical Zero-Copy LeRobot v3.0 Export | **296.0 ms** |
| End-to-End Studio Cleaning Time | **6.81 s** |
| Bad-Episode Detection Precision / Recall / F1 | **98.1% / 92.9% / 95.4%** (`TP=52, FP=1, FN=4`) |
| Fault Category Recall | Frozen: **10/14**, Spike: **14/14**, High-Jerk: **14/14**, Camera Blackout: **14/14** |
| Head/Tail Dead-Zone Recovery | Trimmed **2,800** idle frames across **74** episodes (out of 3,080 injected idle frames) |
| Studio Quality Score Lift | **86.4 -> 99.2** |

---

## 3. Reproducing Locally

```bash
# Requires CUDA PyTorch + gym-pusht in an isolated environment (not bundled into robodata core)
SDL_VIDEODRIVER=dummy python scripts/ablation_pusht_cleaning.py
```

Raw machine-readable results (including all 50 per-seed scores for every arm) are saved to `work/ablation_pusht/ablation_pusht_results.json`.
