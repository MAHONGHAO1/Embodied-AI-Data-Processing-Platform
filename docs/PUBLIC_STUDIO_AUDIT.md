# RoboData Studio v2.4.1 — 9 Public HuggingFace LeRobot Datasets Quality Audit

> Generated automatically by `scripts/audit_studio_v1_public.py` (`robodata-workbench 2.4.1`, `RULE_VERSION 2.4.1`, Python `3.12.10`).

## Headline Findings

- **Corpus**: **9 pinned HuggingFace LeRobot v3.0 datasets** (**389 episodes / 84,566 frames** across official benchmarks & real-world community teleoperation).
- **Head/Tail Idle Dead-Zone Waste**: **83/389 episodes (21.3%)** contain leading/trailing idle dead-zones; adopting RoboData Studio's automatic `[trim_in, trim_out]` suggestions removes **2,535 redundant idle frames (3.0%)** without dropping valid motion.
- **Real-World Anomalies Surfaced Automatically**: `{'camera_blackout_or_freeze': 4, 'visual_exposure': 206, 'head_tail_idle': 69, 'signal_step_spike': 57, 'action_tracking_stall': 15, 'high_action_jerk': 48, 'joint_limit_saturation': 5, 'gripper_chatter': 23}`.
- **Zero-Copy Studio Latency**: Every dataset opened in **< 500 ms (Stage 1, max 450 ms)** directly in place with zero file copying.

## Per-Dataset Breakdown

| Dataset (`pinned SHA`) | Ep / Frames | Cams / FPS | Stage 1 Open | Stage 2 Deep Scan | Avg Score | Auto-Trim Savings | Surfaced Findings (ep count) |
| --- | ---: | :---: | ---: | ---: | ---: | ---: | --- |
| `lerobot/pusht` (`7628202a2180`) | 206 / 25,650 | 1 / 10 | 265 ms | 15.46 s | **89.9** (min 68) | **0.2%** (45f) | `camera_blackout_or_freeze` ×1, `visual_exposure` ×206 |
| `lerobot/svla_so101_pickplace` (`f641879e2217`) | 50 / 11,939 | 2 / 30 | 282 ms | 12.77 s | **90.2** (min 54) | **13.8%** (1,650f) | `head_tail_idle` ×50, `signal_step_spike` ×3 |
| `lerobot/aloha_sim_transfer_cube_human` (`6a43d500f101`) | 50 / 20,000 | 1 / 50 | 344 ms | 10.18 s | **98.0** (min 85) | **0.1%** (11f) | `action_tracking_stall` ×5, `high_action_jerk` ×2 |
| `Lemon139143/so101-task001` (`843caf43b138`) | 5 / 897 | 2 / 30 | 65 ms | 0.81 s | **59.6** (min 51) | **47.6%** (427f) | `action_tracking_stall` ×5, `head_tail_idle` ×5, `joint_limit_saturation` ×3 |
| `geonmin-kim/rebot-5shot-train-noaruco` (`90e6e8b78569`) | 5 / 2,692 | 3 / 30 | 169 ms | 0.83 s | **61.0** (min 45) | **4.2%** (113f) | `action_tracking_stall` ×5, `camera_blackout_or_freeze` ×3, `head_tail_idle` ×5, `joint_limit_saturation` ×2 |
| `ArnavG07/Apple_Day2_2_20261204_111445` (`234d5ddd8a69`) | 10 / 7,808 | 1 / 30 | 126 ms | 3.73 s | **95.8** (min 94) | **2.9%** (227f) | `head_tail_idle` ×7 |
| `TAPTIC/eval_cardv2_haptic_base_20261204_pinch` (`983af9eb21c4`) | 30 / 6,450 | 2 / 10 | 351 ms | 7.04 s | **55.0** (min 35) | **0.0%** (0f) | `gripper_chatter` ×9, `high_action_jerk` ×23, `signal_step_spike` ×27 |
| `NOHAPTIC/eval_cardv2_nohaptic_base_20261204_pinch` (`8197bce1e2c6`) | 30 / 6,430 | 2 / 10 | 450 ms | 7.07 s | **52.4** (min 34) | **0.0%** (0f) | `gripper_chatter` ×14, `high_action_jerk` ×23, `signal_step_spike` ×27 |
| `Hrishikesh332/apple_v4_n_hand_20261204_102451` (`083522782add`) | 3 / 2,700 | 1 / 30 | 76 ms | 0.35 s | **96.0** (min 94) | **2.3%** (62f) | `head_tail_idle` ×2 |

> **Domain Notes (`v2.4.1`, 23+1 checks)**:
> - `lerobot/pusht` is a 2D Pygame simulation whose solid pure-white (`RGB(255, 255, 255)`) canvas occupies ~88% of every frame, triggering the real-camera `visual_exposure` (`>= 42%` saturated pixels) warning; 3D textured scenes (`aloha_sim_transfer_cube_human` and all 6 real-camera datasets) record `0` exposure false positives.
> - `lerobot/svla_so101_pickplace` exhibits uniform `~3`-frame leader–follower servo delay across all 50 episodes; `calibrate_cohort_servo_lag` classifies cohort-wide `2–4` frame delay as non-penalizing `severity="info"` (`0` score deduction, omitted from defect counts above).

## Reproducibility

```bash
pip install "robodata-workbench[all]"
python scripts/audit_studio_v1_public.py
```
