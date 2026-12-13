# Real-World Audit: Public HuggingFace LeRobot v3.0 Datasets

This audit measures `robodata` against three pinned, full-scale public LeRobot v3.0 datasets from HuggingFace (**306 episodes / 57,589 frames / 156.10 MB**, **3,366 episode-rule checks**) without cherry-picking episode subsets.

## Environment

- **Date**: 2026-12-04 (UTC)
- **Checker**: `robodata.quality.run_batch` (`RULE_VERSION = 0.3.0`, measured on `0.17.0` prior to the `0.18.0` doc release; zero rule changes in `0.18.0`)
- **Runtime**: Python `3.12.10` on `Windows-11-10.0.26300-SP0`
- **Reproduce**: `uv run python scripts/audit_public_lerobot.py` (downloads pinned revisions into gitignored `work/public-audit/`)

## Summary Results

| Dataset (pinned SHA) | Episodes | Frames | Cameras / FPS | Size | Tabular (`--skip-video`) | Full Video Decode | Gate Verdict |
| --- | ---: | ---: | --- | ---: | ---: | --- | --- |
| [`lerobot/pusht`](https://huggingface.co/datasets/lerobot/pusht/tree/7628202a2180972f291ba1bc6723834921e72c19) (`7628202a`) | 206 | 25,650 | 1 cam / 10 FPS | 7.33 MB | 7.99 s (3,211.1 fps) | 11.28 s (2,274.2 fps) | **206/206 passed** (2,266/2,266 checks) |
| [`lerobot/svla_so101_pickplace`](https://huggingface.co/datasets/lerobot/svla_so101_pickplace/tree/f641879e22172be7e8161d5e6c1503c2d2feb657) (`f641879e`) | 50 | 11,939 | 2 cams / 30 FPS | 82.13 MB | 1.64 s (7,288.9 fps) | 12.89 s (926.3 fps) | **50/50 passed** (550/550 checks) |
| [`lerobot/aloha_sim_transfer_cube_human`](https://huggingface.co/datasets/lerobot/aloha_sim_transfer_cube_human/tree/6a43d500f101255823a9d2b9dc244eeb01a2cd31) (`6a43d500`) | 50 | 20,000 | 1 cam / 50 FPS | 66.64 MB | 1.85 s (10,805.6 fps) | 12.55 s (1,593.7 fps) | **50/50 passed** (550/550 checks) |
| **Total** | **306** | **57,589** | — | **156.10 MB** | **11.48 s** | **36.72 s** | **306/306 passed** (0 issues) |

## Observations

1. **Zero silent passes in `--skip-video` mode**: In the tabular-only pass (11.48 s total, 3,211–10,806 frames/s), all 8 tabular rules executed per episode (2,448 checks total), while every episode stayed explicitly marked `incomplete` with 918 `not_checked` records across the 3 video rules (`--fail-on-incomplete` turns that into exit code `4` in CI).
2. **Video decode throughput scales with stream count and frame dimensions**: Single-camera `pusht` (`observation.image`, 10 FPS) decoded at **2,274.2 frames/s**; two-camera `svla_so101_pickplace` (`observation.images.up` + `observation.images.side`, 30 FPS, 82.13 MB MP4s) decoded at **926.3 frames/s**, verifying PTS-to-timestamp correspondence on both streams across all 50 episodes.
3. **Multi-shard parquet indexing**: `aloha_sim_transfer_cube_human` spans three parquet shards (`file-000.parquet` through `file-002.parquet`) and 50 episodes at 50 FPS; global dataset index bounds (`dataset_from_index` / `dataset_to_index`), per-episode monotonicity, and `1/fps` interval tolerances held with zero violations.

## Community Wild-Dataset Audit (6 Public Datasets, 4 Robot Platforms)

To verify `robodata` on unseen community-uploaded LeRobot v3.0 datasets outside the `lerobot/*` namespace, we audited six additional pinned repositories spanning **4 robot types** (`so_follower`, `bi_rebot_b601_follower`, `mecharm270`, `panda_ee`), **83 episodes / 26,977 frames / 350.44 MB** (`robodata` `0.18.0`, 2026-12-04 UTC).

- **Reproduce**: `uv run --locked --extra all python scripts/audit_studio_v1_public.py` (audits all 9 pinned HuggingFace repositories — the 3 `lerobot/*` benchmarks above plus the 6 community datasets below — or inspect any single pinned SHA directly via `uv run --locked --extra all robodata check --hf-repo <repo_id> --hf-revision <pinned_sha>`)

| Dataset (pinned SHA) | Robot Type | Episodes / Frames | Cameras / FPS | Size | Tabular (`--skip-video`) | Full Video Decode | Gate Verdict |
| --- | --- | ---: | --- | ---: | ---: | --- | --- |
| [`Lemon139143/so101-task001`](https://huggingface.co/datasets/Lemon139143/so101-task001/tree/843caf43b13830dc1acd333cae44acceb77671cf) (`843caf43`) | `so_follower` | 5 / 897 | 2 cams / 30 FPS | 14.62 MB | 0.47 s (1,917.9 fps) | 1.19 s (753.1 fps) | **5/5 passed** (55/55 checks) |
| [`geonmin-kim/rebot-5shot-train-noaruco`](https://huggingface.co/datasets/geonmin-kim/rebot-5shot-train-noaruco/tree/90e6e8b7856984d9f6979de60702a314e1b473c8) (`90e6e8b7`) | `bi_rebot_b601_follower` | 5 / 2,692 | 3 cams / 30 FPS | 37.84 MB | 0.81 s (3,335.1 fps) | 3.26 s (825.0 fps) | **5/5 passed** (55/55 checks) |
| [`ArnavG07/Apple_Day2_2_20261204_111445`](https://huggingface.co/datasets/ArnavG07/Apple_Day2_2_20261204_111445/tree/234d5ddd8a698aa0f0fb53a2ca94e7d5f92978de) (`234d5ddd`) | `mecharm270` | 10 / 7,808 | 1 cam / 30 FPS | 85.41 MB | 0.77 s (10,186.7 fps) | 5.01 s (1,558.3 fps) | **10/10 passed** (110/110 checks) |
| [`TAPTIC/eval_cardv2_haptic_base_20261204_pinch`](https://huggingface.co/datasets/TAPTIC/eval_cardv2_haptic_base_20261204_pinch/tree/983af9eb21c4b9f0ef68fa38ea95a2110a2ff43e) (`983af9eb`) | `panda_ee` | 30 / 6,450 | 2 cams / 10 FPS | 81.77 MB | 1.40 s (4,624.5 fps) | 6.17 s (1,044.8 fps) | **30/30 passed** (330/330 checks) |
| [`NOHAPTIC/eval_cardv2_nohaptic_base_20261204_pinch`](https://huggingface.co/datasets/NOHAPTIC/eval_cardv2_nohaptic_base_20261204_pinch/tree/8197bce1e2c6e82f795cb5f05aefb9a7e800d970) (`8197bce1`) | `panda_ee` | 30 / 6,430 | 2 cams / 10 FPS | 85.04 MB | 1.43 s (4,483.1 fps) | 6.67 s (964.7 fps) | **30/30 passed** (330/330 checks) |
| [`Hrishikesh332/apple_v4_n_hand_20261204_102451`](https://huggingface.co/datasets/Hrishikesh332/apple_v4_n_hand_20261204_102451/tree/083522782add18810b0d8bb6065e24db0286e52c) (`08352278`) | `mecharm270` | 3 / 2,700 | 1 cam / 30 FPS | 35.80 MB | 0.28 s (9,811.2 fps) | 1.68 s (1,603.5 fps) | **3/3 passed** (33/33 checks) |
| **Community Total** | **4 platforms** | **83 / 26,977** | **1–3 cams** | **350.44 MB** | **5.15 s** | **23.98 s** | **83/83 passed** (0 issues) |

Across all 9 audited public datasets (**389 episodes / 84,566 frames / 506.54 MB**, including 1-, 2-, and 3-camera setups), `robodata` completed full tabular + MP4 video decoding in **60.70 s** total with zero schema adapter crashes.

### Physical Signal Rule Addendum (`v0.19.0`, `RULE_VERSION = 0.4.0`)

Re-running the 9 cached datasets under `RULE_VERSION = 0.4.0` (13 rules, adding `signal_non_static` and 5-point `signal_step_spike` impulse detection):

- **Official `lerobot/*` benchmarks (306 episodes) & 4 community arm datasets (23 episodes)**: **329/329 passed** (`0` false positives across radian joints, degree joints, pixel coordinates, and binary suction pumps).
- **Dexterous tactile community datasets (`TAPTIC/*` & `NOHAPTIC/*`, 60 episodes)**: `signal_step_spike` caught **3 genuine single-frame hardware tactile sensor glitches** where an idle finger force channel spiked for a single 100 ms frame and immediately returned to baseline:
  - `NOHAPTIC/eval_cardv2_nohaptic_base_20261204_pinch` — Episode `1`, frame `137`, `xhand.force.ring.x`: `[0.0, 0.0, -15.0, 0.0, 0.0]`
  - `TAPTIC/eval_cardv2_haptic_base_20261204_pinch` — Episode `10`, frame `174`, `xhand.force.thumb.x`: `[-1.0, -1.0, -25.0, -1.0, -1.0]`
  - `TAPTIC/eval_cardv2_haptic_base_20261204_pinch` — Episode `11`, frame `228`, `xhand.force.ring.x`: `[0.0, 0.0, -14.0, 0.0, 0.0]`

## Scope & Limitations

- Known-bad failure detection is regression-tested via the 8 deterministic fixtures in [`fixtures/known-bad/`](../fixtures/known-bad/) (`robodata verify-fixtures`, **8/8** hit, covering tabular, video, frozen-joint, and single-frame spike defects).
- Video timestamp checks verify file-level frame-index and PTS mapping (`max(1e-5, 0.5 / fps)` s tolerance); they do not prove physical camera hardware synchronization or downstream policy training performance.
