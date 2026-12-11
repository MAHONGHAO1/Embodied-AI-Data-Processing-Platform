# RoboData v2.2.0 Embodied QC Accuracy & Real-Data Audit Benchmark

Reproduce locally in ~12 seconds (zero GPU, zero extra dependencies):

```bash
uv run --locked python scripts/bench_v220_qc_accuracy.py
```

---

## 1. Controlled Fault-Injection Accuracy (Precision / Recall / F1)

Every detector is evaluated against both positive fault injections and realistic negative controls (normal 0–1 frame servo lag, delta/velocity action spaces, textured real-like frames, non-conflicting multi-demo trajectories):

| QC Detector | Positive / Negative Split | TP | FP | FN | Precision | Recall | F1 | Remedy Verification |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| **`state_action_lag`** (Control Lag) | 20 lagged (3–5f) vs. 10 normal (0–1f) + 10 delta-action | 20 | **0** | 0 | **100.0%** | **100.0%** | **100.0%** | `20/20` aligned back to 0 lag via `lag_shifts` |
| **`action_tracking_stall`** (Tracking Stall) | 15 stalled-under-command vs. 15 normal | 15 | **0** | 0 | **100.0%** | **100.0%** | **100.0%** | Pinpoints exact stall frame range |
| **`joint_limit_saturation`** (Zero-Config Clip) | 15 flat-top clipped vs. 15 normal | 15 | **0** | 0 | **100.0%** | **100.0%** | **100.0%** | Also supports `so101`/`aloha`/`piper`/`franka`/JSON |
| **`visual_blur`** (Motion Blur / Defocus) | 12 defocused vs. 12 sharp textured | 12 | **0** | 0 | **100.0%** | **100.0%** | **100.0%** | Pure-NumPy 320×180 Laplacian variance |
| **`visual_exposure`** (Over/Under-Exposure) | 12 overexposed vs. 12 normal | 12 | **0** | 0 | **100.0%** | **100.0%** | **100.0%** | Distinguishes glare/crushed darks vs blackout |
| **`visual_occlusion_or_flash`** (Shock/Block) | 12 occluded-frame vs. 12 normal | 12 | **0** | 0 | **100.0%** | **100.0%** | **100.0%** | Exact occluded frame jump marker |

### Smoothness & Dataset-Level Toxicity Verification
- **Geometry-Safe Savitzky-Golay Smooth (`smooth_configs`)**: On 10 high-frequency jitter trajectories, duration-invariant **SPARC** improved from **`-3.151` → `-2.439`** (`+0.713` average gain), while unit quaternions kept $\|q\| = 1.0 \pm 10^{-4}$ and binary gripper channels stayed bit-for-bit unchanged.
- **State–Action Multi-Modal Conflict (`action_conflicts`)**: Positive opposing-direction pair flagged (`true`); parallel non-conflicting pair cleanly passed (`false`).

---

## 2. Real Robot Dataset Audit (False-Positive Control)

Audited across 8 real robot datasets (bundled real SO-101 + 7 real OSS field captures spanning native dual-arm ROS 2 `.mcap` and LeRobot v3.0):

| Dataset | Format | Episodes | Avg Score | Diversity | Conflicts | Workspace Cov. | v2.2 Findings | Wall Time |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | :--- | ---: |
| `1_az1_raw_mcap` (Dual-arm Galaxea) | ROS 2 MCAP | 3 | **100.0** | 94 | 0 | 29.7% | None (0 FP) | 2.42 s |
| `quiccollect_..._000010` | LeRobot v3.0 | 1 | **94.0** | 96 | 0 | 12.5% | None (0 FP) | 0.98 s |
| `quiccollect_..._000012` | LeRobot v3.0 | 1 | **94.0** | 100 | 0 | 10.9% | None (0 FP) | 0.89 s |
| `quiccollect_..._000038` | LeRobot v3.0 | 1 | **94.0** | 75 | 0 | 12.5% | None (0 FP) | 0.94 s |
| `20261006_095640_box_grasp` | LeRobot v3.0 | 2 | 65.0 | 46 | 0 | — | None (0 FP) | 0.31 s |
| `20261010_095927_stack_box` | LeRobot v3.0 | 1 | 46.0 | 94 | 0 | 9.4% | `visual_blur: 1`, `state_action_lag: 1` | 0.20 s |
| `20261024_140902_L_mixture_R_mixture` | LeRobot v3.0 | 2 | 43.5 | 46 | 0 | 3.1% | `visual_blur: 2`, `action_tracking_stall: 1` | 0.25 s |
| `bundled_so101_demo` (`svla_so101_pickplace`) | LeRobot v3.0 | 8 | 67.6 | 100 | 0 | 28.1% | `state_action_lag: 8` (real ~3f servo lag) | 2.71 s |

> **Engineering note on `bundled_so101_demo`**: Real Feetech/Dynamixel leader-follower SO-101 teleoperation genuinely exhibits ~3 frames (~100 ms at 30 Hz) of mechanical follower servo lag behind leader commands. RoboData flags this as an informational **Warning** (never a blocking Error) and offers 1-click non-destructive `lag_shifts` alignment so teams can choose whether to compensate servo delay before training.
