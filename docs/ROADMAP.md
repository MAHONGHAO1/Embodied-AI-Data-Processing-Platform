# RoboData Roadmap · 具身数据中枢演进路线图

> **North Star / 核心定位:** Neutral, local-first **Data-Centric Hub for Embodied AI** — connecting multi-format robot captures, verifiable quality gates, reproducible dataset mixtures, and rollout failure triage into one continuous data flywheel.

---

## Explicit Non-Goals（边界与红线）

To stay fast, reliable, and framework-neutral:

1. **No teleoperation / hardware driver stack** — we never couple to proprietary robot SDKs or camera hardware (collection-side integration stays zero-intrusion via folder `watch`).
2. **No custom VLA training framework** — we stay neutral upstream & downstream of **LeRobot, OpenPI, GR00T, and Diffusion Policy**.
3. **Local-first by default** — zero mandatory cloud upload, zero mandatory API keys, and 100% read-only on source datasets.

---

## Version Milestones

### `v2.1` (Shipped) — Clean Engineering Foundation
- Removed `12,000+` lines of legacy orchestration bloat; kept Studio + full CLI quality suite (`open / check / inspect / doctor / merge / verify-fixtures / adapters / gc / status`).
- Single-channel 4×/5× multi-camera playback (`LatestFrameImage` + `useStudioPlayback`), same-file multi-cam HDF5 cache warmup, and offscreen-cached 3D trajectory canvas.
- Enforced CI anti-regression gates: Ruff (`C901 <= 20`), Vulture, Knip, `<600` LOC module boundaries, `>=80%` Studio test coverage, and zero-mock live-backend Playwright E2E.

### `v2.2` (Next · 6–8 weeks) — Developer SDK, Quality Badges & Preset Ecosystem
- **`robodata` Python SDK**: Load curated recipes directly into LeRobot / PyTorch training scripts (`Recipe.load(...)`) without forcing duplicate dataset copies.
- **Public Dataset Quality Badge (`robodata badge`)**: Generate verifiable quality scorecards & Markdown badges for HuggingFace / GitHub dataset cards.
- **Plugin Rules & Robot Format Preset Registry**: Declarative YAML mapping presets for popular real-robot HDF5/MCAP rigs + pluggable custom Python inspection rules.

### `v2.3 – v2.4` — Declarative Multi-Source Mixture & Collection Watchdog
- **Declarative `mixture.yaml` Engine**: Blend multiple local capture sessions + public LeRobot / HDF5 / MCAP sets with task/quality weighting, unified camera/action remapping, and snapshot lineage hashes (`v1_raw → v2_clean → v3_mix`).
- **`robodata watch` Collection-Time Sentinel**: Zero-hardware-intrusion folder watcher that inspects each newly recorded episode within seconds and surfaces live rig/operator yield alerts.

### `v3.0` — Eval-to-Data Flywheel (Rollout Triage + Semantic Retrieval)
- **Rollout Failure Import**: Ingest real-robot or simulator evaluation rollouts (LeRobot / OpenPI / GR00T) alongside training data.
- **Visual + Action Embedding Search**: Use lightweight visual/kinematic embeddings to jump from a failed rollout frame directly to the nearest training episodes and uncover coverage blind spots.
- **AI-Assisted Pre-Labeling & Next-Recipe Loop**: Cluster duplicates, propose subtask splits / quality scores via VLM, and export the next clean training recipe in one click.

---

## Licensing & Open-Core Boundary

- **Core (MIT, permanently open source):** Full local Studio UI, CLI, Python SDK, all format readers/exporters, built-in quality rules, declarative recipes/mixtures, `robodata watch`, and local Eval-to-Data triage.
- **Future Team / Enterprise Extensions (only after core community maturity):** Multi-user review workflows, vendor acceptance settlement reports, and distributed S3/NAS cluster runners.

---

## Shape the Roadmap

Have a real-robot format that's painful to inspect, or want to vote on `v2.2` priorities? Join [GitHub Discussions](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/discussions) or open an [Issue](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/issues).
