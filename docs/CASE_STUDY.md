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

1. **Zero silent passes in `--skip-video` mode**: In the tabular-only pass (11.48 s total, 3,211–10,806 frames/s), all 8 tabular rules executed per episode (2,448 checks total), while every episode stayed explicitly marked `incomplete` with 918 `not_checked` records across the 3 video rules (`--fail-on-incomplete` turns that into exit code `1` in CI).
2. **Video decode throughput scales with stream count and frame dimensions**: Single-camera `pusht` (`observation.image`, 10 FPS) decoded at **2,274.2 frames/s**; two-camera `svla_so101_pickplace` (`observation.images.up` + `observation.images.side`, 30 FPS, 82.13 MB MP4s) decoded at **926.3 frames/s**, verifying PTS-to-timestamp correspondence on both streams across all 50 episodes.
3. **Multi-shard parquet indexing**: `aloha_sim_transfer_cube_human` spans three parquet shards (`file-000.parquet` through `file-002.parquet`) and 50 episodes at 50 FPS; global dataset index bounds (`dataset_from_index` / `dataset_to_index`), per-episode monotonicity, and `1/fps` interval tolerances held with zero violations.

## Scope & Limitations

- All three upstream HuggingFace releases are clean reference datasets; known-bad failure detection is separately regression-tested via the 6 deterministic fixtures in [`fixtures/known-bad/`](../fixtures/known-bad/) (`robodata verify-fixtures`, 6/6 hit).
- Video timestamp checks verify file-level frame-index and PTS mapping (`max(1e-5, 0.5 / fps)` s tolerance); they do not prove physical camera hardware synchronization or downstream policy training performance.
