# RoboData Studio v1.0.1 — 9 Public HuggingFace LeRobot Datasets 17-Check Audit

> Generated automatically by `scripts/audit_studio_v1_public.py` (`robodata-workbench 1.0.1`, `RULE_VERSION 1.0.0`, Python `3.12.10`).

## Headline Findings

- **Corpus**: **9 pinned HuggingFace LeRobot v3.0 datasets** (**389 episodes / 84,566 frames** across official benchmarks & real-world community teleoperation).
- **Head/Tail Idle Dead-Zone Waste**: **83/389 episodes (21.3%)** contain leading/trailing idle dead-zones; adopting RoboData Studio's automatic `[trim_in, trim_out]` suggestions removes **2,535 redundant idle frames (3.0%)** without dropping valid motion.
- **Real-World Anomalies Surfaced Automatically**: `{'head_tail_idle': 69, 'signal_step_spike': 57, 'high_action_jerk': 48, 'camera_blackout_or_freeze': 3, 'gripper_chatter': 42}`.
- **Zero-Copy Studio Latency**: Every dataset opened in **< 500 ms (Stage 1, max 478 ms)** directly in place with zero file copying.

## Per-Dataset Breakdown

| Dataset (`pinned SHA`) | Ep / Frames | Cams / FPS | Stage 1 Open | Stage 2 Deep Scan | Avg Score | Auto-Trim Savings | Surfaced Findings (ep count) |
| --- | ---: | :---: | ---: | ---: | ---: | ---: | --- |
| `lerobot/pusht` (`7628202a2180`) | 206 / 25,650 | 1 / 10 | 470 ms | 10.51 s | **100.0** (min 100) | **0.2%** (45f) | — |
| `lerobot/svla_so101_pickplace` (`f641879e2217`) | 50 / 11,939 | 2 / 30 | 171 ms | 12.34 s | **90.2** (min 54) | **13.8%** (1,650f) | `head_tail_idle` ×50, `signal_step_spike` ×3 |
| `lerobot/aloha_sim_transfer_cube_human` (`6a43d500f101`) | 50 / 20,000 | 1 / 50 | 478 ms | 7.89 s | **99.5** (min 88) | **0.1%** (11f) | `high_action_jerk` ×2 |
| `Lemon139143/so101-task001` (`843caf43b138`) | 5 / 897 | 2 / 30 | 35 ms | 0.46 s | **81.8** (min 78) | **47.6%** (427f) | `head_tail_idle` ×5 |
| `geonmin-kim/rebot-5shot-train-noaruco` (`90e6e8b78569`) | 5 / 2,692 | 3 / 30 | 92 ms | 0.51 s | **80.8** (min 72) | **4.2%** (113f) | `camera_blackout_or_freeze` ×3, `head_tail_idle` ×5 |
| `ArnavG07/Apple_Day2_2_20261204_111445` (`234d5ddd8a69`) | 10 / 7,808 | 1 / 30 | 50 ms | 1.49 s | **95.8** (min 94) | **2.9%** (227f) | `head_tail_idle` ×7 |
| `TAPTIC/eval_cardv2_haptic_base_20261204_pinch` (`983af9eb21c4`) | 30 / 6,450 | 2 / 10 | 162 ms | 2.52 s | **49.0** (min 33) | **0.0%** (0f) | `gripper_chatter` ×19, `high_action_jerk` ×23, `signal_step_spike` ×27 |
| `NOHAPTIC/eval_cardv2_nohaptic_base_20261204_pinch` (`8197bce1e2c6`) | 30 / 6,430 | 2 / 10 | 155 ms | 2.82 s | **47.0** (min 34) | **0.0%** (0f) | `gripper_chatter` ×23, `high_action_jerk` ×23, `signal_step_spike` ×27 |
| `Hrishikesh332/apple_v4_n_hand_20261204_102451` (`083522782add`) | 3 / 2,700 | 1 / 30 | 27 ms | 0.17 s | **96.0** (min 94) | **2.3%** (62f) | `head_tail_idle` ×2 |

## Reproducibility

```bash
pip install "robodata-workbench[all]"
python scripts/audit_studio_v1_public.py
```
