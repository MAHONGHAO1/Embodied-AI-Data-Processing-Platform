# Contributing to RoboData · 参与共建

Thank you for helping make embodied AI data quality transparent and reproducible! Whether you have a tricky real-robot dataset, a format request, or a PR, we welcome all contributions.

## 3 Easiest Ways to Get Involved

1. **Request a Free Public Dataset Audit:** Drop a HuggingFace dataset ID (or anonymized schema) in [GitHub Discussions](https://github.com/MAHONGHAO1/Embodied-AI-Data-Processing-Platform/discussions) and we'll help run a full quality check.
2. **Submit a Robot Format / Mapping Preset:** If your rig exports custom HDF5, ROS 2 `.mcap`, or ROS 1 `.bag` keys, open an issue with the field tree (no raw video needed!) or contribute a preset to `robodata/studio/`.
3. **Report Edge Cases or Contribute Rules/Fixes:** Pick up any `good first issue` or report real-world playback, merge, or export bugs.

---

## Local Development Setup

```bash
# 1. Backend (Python 3.10–3.12 with uv)
uv sync --locked --extra all

# 2. Frontend (Node 24)
cd frontend && npm ci && cd ..

# 3. Run Studio locally (live backend + bundled or dev frontend)
uv run python -m uvicorn robodata.web:app --host 127.0.0.1 --port 8765
```

When editing frontend UI, rebuild and sync the bundled static dist cleanly:

```bash
cd frontend && npm run build && cd ..
uv run python scripts/sync_frontend_dist.py
```

---

## Quality Gates (Checked Automatically in CI)

Before opening a PR, please run the local gates:

```bash
# Python lint, complexity (C901 <= 20), dead-code, fixtures & tests (>=80% Studio coverage)
uv run ruff check .
uv run vulture robodata scripts tools/conversion --exclude tools/conversion/.venv --min-confidence 80
uv run robodata doctor --quiet
uv run robodata verify-fixtures
uv run pytest -q --cov=robodata.studio --cov-fail-under=80

# Frontend typecheck, Knip dead-code check & unit tests
cd frontend
npx tsc --noEmit
npm run check:dead
npm test
```

### Guardrails enforced by `tests/test_architecture_guards.py`
- Keep all `robodata/**/*.py` and `frontend/src/**/*.{ts,tsx,css}` production modules under **600 LOC** and all Python functions under **C901 ≤ 20** (zero non-test exemptions).
- Never swallow broad exceptions silently (`except Exception: pass`); log via `get_studio_logger(__name__)` (auto-redacts secrets).
- Every frontend component containing Chinese text must use `useI18n()` for full `EN / 中文` parity.
- Keep `robodata/_frontend_dist/` clean using `scripts/sync_frontend_dist.py`.
