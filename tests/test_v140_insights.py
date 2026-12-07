"""Tests for v1.4.0 Layer-4 Dataset Distribution Insights (task balance, channel coverage, near-duplicates)."""

from __future__ import annotations

from fastapi.testclient import TestClient
import numpy as np

from robodata.studio.insights import compute_dataset_insights
from robodata.web import create_app


def _make_ep(idx: int, task: str, rows: int = 60) -> dict:
    return {
        "episode_index": idx,
        "task": task,
        "row_count": rows,
        "duration_s": rows / 30.0,
        "score": 95,
        "grade": "good",
        "issues": [],
        "metrics": {},
        "deep_scanned": True,
    }


def test_task_imbalance_and_curation_override():
    eps = [_make_ep(i, "pick red cube") for i in range(6)] + [_make_ep(6, "stack blue cup")]
    t = np.linspace(0, 2 * np.pi, 60)
    cache = {
        ep["episode_index"]: {
            "action": np.column_stack(
                [
                    np.sin(t + ep["episode_index"] * 0.9),
                    np.cos(t * (1.0 + ep["episode_index"] * 0.25)),
                ]
            ),
            "state": np.zeros((60, 2)),
        }
        for ep in eps
    }

    res = compute_dataset_insights(eps, cache, {"decisions": {}, "trims": {}, "task_overrides": {}}, ["j0", "j1"], 30.0)
    assert res["task_balance"]["unique_tasks"] == 2
    assert res["task_balance"]["imbalance_ratio"] == 6.0
    assert res["task_balance"]["imbalance_flagged"] is True
    assert any(a["kind"] == "task_imbalance" for a in res["alerts"])

    # Drop 4 episodes of the dominant task -> ratio drops to 2.0 (< 3.0)
    recipe = {"decisions": {"0": "drop", "1": "drop", "2": "drop", "3": "drop"}, "trims": {}, "task_overrides": {}}
    res_balanced = compute_dataset_insights(eps, cache, recipe, ["j0", "j1"], 30.0)
    assert res_balanced["active_episodes"] == 3
    assert res_balanced["task_balance"]["imbalance_ratio"] == 2.0
    assert res_balanced["task_balance"]["imbalance_flagged"] is False


def test_channel_coverage_flags_constant_and_outlier_squeezed():
    eps = [_make_ep(0, "task_a", 100), _make_ep(1, "task_a", 100)]
    t = np.linspace(0, 1, 100)
    # ch0: smooth normal sine; ch1: constant zero-variance; ch2: normal [-1, 1] plus one extreme +40 spike!
    ch2_a = np.sin(2 * np.pi * t)
    ch2_b = np.cos(2 * np.pi * t)
    ch2_b[50] = 40.0

    cache = {
        0: {"action": np.column_stack([np.sin(2 * np.pi * t), np.full(100, 0.5), ch2_a]), "state": None},
        1: {"action": np.column_stack([np.cos(2 * np.pi * t), np.full(100, 0.5), ch2_b]), "state": None},
    }
    res = compute_dataset_insights(eps, cache, {}, ["shoulder", "unused_joint", "wrist_spike"], 30.0)
    cov = res["channel_coverage"]
    assert cov["constant_channels"] == 1
    assert cov["squeezed_channels"] == 1
    assert len(cov["channels"]) == 3
    assert cov["channels"][0]["is_constant"] is False
    assert cov["channels"][0]["outlier_squeezed"] is False
    assert len(cov["channels"][0]["bins"]) == 12
    assert cov["channels"][1]["is_constant"] is True
    assert cov["channels"][2]["outlier_squeezed"] is True
    assert cov["channels"][2]["tail_outlier_ratio"] >= 0.35
    alert_kinds = {a["kind"] for a in res["alerts"]}
    assert "constant_channels" in alert_kinds
    assert "outlier_squeezed" in alert_kinds


def test_duplicate_and_near_duplicate_trajectory_clustering():
    t = np.linspace(0, 2 * np.pi, 80)
    base_curve = np.column_stack([np.sin(t), np.cos(t), np.sin(2 * t)])
    near_curve = base_curve + 0.03 * np.sin(3 * t)[:, None]
    distinct_a = np.column_stack([np.cos(t * 1.3), -np.sin(t * 0.7), t / 6.0 - 0.5])
    distinct_b = np.column_stack([-np.sin(t * 0.8), np.sin(t * 1.9), -t / 6.0 + 0.5])

    eps = [_make_ep(i, "pick cube", 80) for i in range(5)]
    cache = {
        0: {"action": base_curve.copy(), "state": None},
        1: {"action": base_curve.copy(), "state": None},  # exact duplicate of #0
        2: {"action": near_curve.copy(), "state": None},  # near duplicate of #0/#1
        3: {"action": distinct_a, "state": None},
        4: {"action": distinct_b, "state": None},
    }

    res = compute_dataset_insights(eps, cache, {}, ["j0", "j1", "j2"], 30.0)
    dup = res["duplicate_clusters"]
    assert dup["checked_episodes"] == 5
    assert len(dup["clusters"]) == 1
    assert dup["clusters"][0]["episodes"] == [0, 1, 2]
    assert dup["redundant_episode_indices"] == [1, 2]
    assert dup["duplicate_episode_count"] == 2
    assert any(a["kind"] == "duplicate_trajectories" for a in res["alerts"])

    # After dropping redundant [1, 2], zero duplicate clusters remain and score rises to 100!
    res_clean = compute_dataset_insights(
        eps, cache, {"decisions": {"1": "drop", "2": "drop"}}, ["j0", "j1", "j2"], 30.0
    )
    assert res_clean["duplicate_clusters"]["duplicate_episode_count"] == 0
    assert res_clean["diversity_score"] == 100


def test_studio_api_insights_endpoint_on_real_so101_demo(tmp_path, monkeypatch):
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path))
    app = create_app()
    client = TestClient(app)

    open_res = client.post("/api/studio/open", json={"kind": "demo"})
    assert open_res.status_code == 200
    snap = open_res.json()
    session_id = snap["session_id"]

    # Ensure clean unreviewed baseline regardless of any prior local recipe
    reset_res = client.post(f"/api/studio/sessions/{session_id}/batch-action", json={"action": "reset_all"})
    assert reset_res.status_code == 200

    ins_res = client.get(f"/api/studio/sessions/{session_id}/insights")
    assert ins_res.status_code == 200
    data = ins_res.json()
    assert data["active_episodes"] == 8
    assert data["total_episodes"] == 8
    assert data["task_balance"]["unique_tasks"] >= 1
    assert len(data["channel_coverage"]["channels"]) == 6
    assert data["elapsed_ms"] < 500.0

    # Dropping one episode dynamically updates active_episodes in /insights
    patch_res = client.patch(
        f"/api/studio/sessions/{session_id}/curation",
        json={"decisions": {"0": "drop"}},
    )
    assert patch_res.status_code == 200
    ins_after = client.get(f"/api/studio/sessions/{session_id}/insights").json()
    assert ins_after["active_episodes"] == 7
