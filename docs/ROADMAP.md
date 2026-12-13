# RoboData Roadmap · 具身数据中枢演进路线图

> **North Star / 核心定位:** Neutral, local-first **Data-Centric Hub for Embodied AI** — connecting multi-format robot captures, verifiable physics & visual quality gates, non-destructive team recipes, and rollout failure triage into one practical engineering loop.

---

## Explicit Non-Goals（边界与红线）

To stay fast, reliable, and framework-neutral:

1. **No teleoperation / hardware driver stack** — we never couple to proprietary robot SDKs or camera drivers (collection-side integration stays zero-intrusion via folder `watch`).
2. **No custom VLA training framework** — we stay neutral upstream & downstream of **LeRobot, OpenPI, GR00T, and Diffusion Policy**.
3. **Local-first & zero arbitrary code execution** — zero mandatory cloud upload, zero mandatory API keys, 100% read-only on source datasets, and **declarative JSON only** for custom team rules (never executing untrusted Python plugin scripts).

---

## Version Milestones

### `v2.1` (Shipped) — Clean Engineering Foundation
- Removed `12,000+` lines of legacy orchestration bloat; consolidated on Studio + full CLI quality suite (`open / check / inspect / doctor / merge / verify-fixtures / adapters / gc / status`).
- Single-channel 4×/5× multi-camera playback (`LatestFrameImage` + `useStudioPlayback`), same-file multi-camera HDF5 warmup, and offscreen-cached 3D trajectory canvas.
- Enforced CI anti-regression gates: Ruff (`C901 <= 20`), Vulture, Knip, `<600` LOC module boundaries, `>=80%` Studio test coverage, and zero-mock live-backend Playwright E2E.

### `v2.2` (Shipped) — 4D Embodied QC Engine & Reversible Physical Remedies
- **23 Built-in Episode Checks + Dataset Toxicity**: Added state-action control lag, tracking stall, zero-config & robot-profile (`so101 / aloha_vx300s / piper / franka_panda`) joint limit saturation, duration-invariant SPARC / LDJ smoothness, pure-NumPy visual blur / exposure / occlusion checks, 2 fps on-demand deep visual scan, state-action multi-modal conflict detection, and 8×8 2D workspace coverage heatmaps.
- **Physically Reversible Recipe v3**: Channel-aware spike repair (SO(3) quaternion SLERP, Euler unwrap, discrete gripper protection), 1-click lag alignment (`lag_shifts`), geometry-safe Savitzky-Golay smoothing (`smooth_configs`), Before/After waveform overlays, and ~0.2 s zero-copy hardlinked video export.

### `v2.3` (Shipped) — Zero-CLI Launchers, Team Recipe Handoff & Declarative Custom Rules
- **Zero-CLI Double-Click Launchers & Desktop Shortcuts**: Shipped Windows `.bat` / macOS `.command` zero-terminal launchers plus `robodata desktop-shortcut`, automatic port fallback, and headless SSH tunnel hints.
- **1-Click Team Recipe Export / Import Handoff**: Portable `robodata_recipe.json` sharing across data operators and training engineers without duplicating gigabytes of raw video.
- **Zero-Code Declarative JSON Custom Rules (`custom_team_rule`)**: Safe pure-data JSON team constraints (duration bounds, frame-count bounds, required cameras, per-channel `[min, max]` limits) with zero arbitrary Python execution risk.
- **Cohort Servo-Lag Auto-Calibration**: Automatically distinguishes uniform `2–4` frame leader-follower hardware servo delay (`info`, zero false score penalty) from genuine lag anomalies (`warning`).

### `v2.4` (Shipped) — Unified Full-Format Check Engine, High-DoF Waveform Banks & Full Bilingual UX
- **Unified CLI & Studio Full-Format Check Engine**: `robodata check` and Studio share the full multi-format inspection pipeline across LeRobot v2.0/v2.1/v3.0, HDF5 (single/multi/per-frame), ROS 2 `.mcap`, ROS 1 `.bag`, and RLDS `.tfrecord`.
- **High-DoF (`>6`-DoF) Waveform Banks**: Clean bank selector (`J1–6`, `J7–12`, `J13–14`, etc.) for 14-DoF bimanual ALOHA, dexterous hands, and humanoids without truncating channels past dimension 6.
- **Full Bilingual (`zh / en`) Diagnostics & Hardened Container Packaging**: Complete bilingual issue labels/remedies, pre-bundled wheel frontend assets (`_frontend_dist`), and out-of-the-box Linux Docker directory browsing with `ffmpeg` pre-installed.

### `v2.5` (Next) — Collection-Time Watchdog & Declarative Dataset Mixtures
- **`robodata watch` Collection-Time Sentinel**: Zero-hardware-intrusion folder watcher that inspects each newly recorded episode within seconds of file close and surfaces live rig/operator yield alerts (camera freeze, servo stall, exposure drift).
- **Declarative `mixture.yaml` Builder**: Blend multiple local capture sessions and public LeRobot / HDF5 / MCAP sets with task/quality weighting, unified camera/action remapping, and reproducible lineage manifests (`raw -> curated -> mixture`).
- **Dataset Quality Scorecard & Badge (`robodata badge`)**: Generate verifiable Markdown / JSON quality scorecards for HuggingFace and GitHub dataset cards.

### `v3.0` — Eval-to-Data Flywheel (Rollout Failure Triage + Coverage Loop)
- **Rollout Failure Import**: Ingest real-robot or simulator evaluation rollouts (LeRobot / OpenPI / GR00T) alongside training episodes in the same timeline inspector.
- **Visual + Kinematic Nearest-Neighbor Retrieval**: Jump from a failed rollout state directly to the closest training episodes to diagnose multi-modal conflicts or workspace blind spots, then export the next targeted collection/curation recipe.

---

## Licensing & Open-Core Boundary

- **Core (MIT, permanently open source):** Full local Studio UI, CLI, all 6 format readers/exporters, 23 built-in quality rules, declarative JSON custom rules, team recipes, future `mixture.yaml` / `robodata watch`, and local Eval-to-Data triage.
- **Optional Enterprise / Cluster Add-ons (only after core community maturity):** Multi-user review queues, vendor settlement acceptance portals, and distributed S3/NAS batch runners.

---

## Shape the Roadmap

Have a real-robot capture layout that is tedious to inspect, or want to vote on `v2.5` priorities? Join [GitHub Discussions](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/discussions) or open an [Issue](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/issues).
