"""Comprehensive unit & integration tests for RoboData v2.2.0 embodied QC engine."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient
import numpy as np
import pyarrow.parquet as pq
import pytest

from robodata.studio.dataset_toxicity import (
    compute_action_conflicts,
    compute_diversity_selection,
    compute_workspace_coverage,
)
from robodata.studio.engine import StudioManager
from robodata.studio.physics_qc import (
    analyze_episode_physics_qc,
    compute_sparc_and_ldj,
    detect_joint_limit_saturation,
    detect_state_action_lag_and_stall,
)
from robodata.studio.robot_profiles import (
    list_robot_profiles,
    normalize_robot_profile_spec,
    resolve_robot_profile,
)
from robodata.studio.signal_remedies import (
    apply_all_signal_remedies,
    apply_geometry_safe_smooth,
    apply_lag_shift_to_action,
)
from robodata.studio.visual_qc import evaluate_visual_sequence
from robodata.web import create_app


def _make_smooth_traj(n: int = 120, dims: int = 4) -> np.ndarray:
    t = np.linspace(0.0, 2.0 * np.pi, n, dtype=np.float64)
    cols = [np.sin(t + 0.5 * d) + 0.3 * np.cos(2.0 * t - d) for d in range(dims)]
    return np.column_stack(cols)


def test_robot_profiles_builtin_and_custom_json(tmp_path: Path):
    profiles = list_robot_profiles()
    ids = {p["id"] for p in profiles}
    assert {"auto", "so101", "aloha_vx300s", "piper", "franka_panda"}.issubset(ids)
    assert normalize_robot_profile_spec("SO101") == "so101"
    assert resolve_robot_profile("so101")["dof"] == 6

    custom = tmp_path / "my_arm.json"
    custom.write_text(json.dumps({"id": "my_arm", "units": "rad", "joint_limits": [[-2.0, 2.0], [-1.5, 1.5]], "max_vel": [3.0, 3.0]}), encoding="utf-8")
    norm_path = normalize_robot_profile_spec(str(custom))
    loaded = resolve_robot_profile(norm_path)
    assert loaded["id"] == "my_arm"
    assert loaded["dof"] == 2

    with pytest.raises(ValueError):
        normalize_robot_profile_spec(str(tmp_path / "missing.json"))
    with pytest.raises(ValueError):
        normalize_robot_profile_spec("\\\\server\\share\\bad.json")


def test_physics_qc_lag_positive_negative_and_delta_guard():
    n = 150
    action = _make_smooth_traj(n, 4)

    # 1. Positive control: state lags action by 4 frames
    state_lag4 = np.vstack([np.repeat(action[:1], 4, axis=0), action[:-4]])
    res_pos = detect_state_action_lag_and_stall(state_lag4, action, 30.0)
    assert res_pos["action_space"] == "position"
    assert res_pos["lag_flagged"] is True
    assert res_pos["lag_frames"] == 4
    assert res_pos["suggested_lag_shift"] == 4

    # 2. Negative control: normal 1-frame servo follow delay MUST NOT flag
    state_lag1 = np.vstack([action[:1], action[:-1]])
    res_norm = detect_state_action_lag_and_stall(state_lag1, action, 30.0)
    assert res_norm["lag_flagged"] is False

    # 3. Negative control: delta/velocity action space auto-detected & not falsely stalled
    delta_action = np.vstack([np.diff(action, axis=0), np.zeros((1, 4))])
    res_delta = detect_state_action_lag_and_stall(action, delta_action, 30.0)
    assert res_delta["action_space"] == "delta"
    assert res_delta["lag_flagged"] is False
    assert res_delta["stall_flagged"] is False

    # 4. Applying lag shift resolves lag back to 0!
    aligned_action = apply_lag_shift_to_action(action, res_pos["suggested_lag_shift"])
    res_after = detect_state_action_lag_and_stall(state_lag4, aligned_action, 30.0)
    assert res_after["lag_flagged"] is False


def test_physics_qc_stall_limit_clipping_and_sparc():
    n = 120
    state = _make_smooth_traj(n, 4)
    action = state.copy()
    # Inject 24-frame tracking stall where action pushes hard but state freezes
    state[40:64, :] = state[40, :]
    action[40:64, 0] = state[40, 0] + 1.4
    res_stall = detect_state_action_lag_and_stall(state, action, 30.0)
    assert res_stall["stall_flagged"] is True
    assert res_stall["stall_runs"][0]["start_frame"] <= 42

    # Zero-config empirical clipping: flat ceiling pinned while action pushes outward
    clip_s = _make_smooth_traj(n, 3)
    clip_a = clip_s.copy()
    hi = float(clip_s[:, 0].max())
    clip_s[50:75, 0] = hi
    clip_a[50:75, 0] = hi + 0.5
    res_clip = detect_joint_limit_saturation(clip_s, clip_a, 30.0, robot_profile_spec="auto")
    assert res_clip["flagged"] is True
    assert res_clip["saturation_hits"][0]["mode"] == "empirical_clipping"

    # Explicit SO-101 profile velocity & joint limit violation
    so_s = np.zeros((60, 6), dtype=np.float64)
    so_s[:, 0] = np.linspace(-10.0, 129.0, 60)
    so_s[35:, 0] = 129.0
    so_s[10:15, 1] = [0.0, 20.0, 2.5, 24.0, 4.0]  # > 500 deg/s > 260 deg/s (continuous)
    res_so = detect_joint_limit_saturation(so_s, so_s, 30.0, robot_profile_spec="so101")
    assert res_so["flagged"] is True
    assert res_so["profile_id"] == "so101"
    assert len(res_so["velocity_hits"]) >= 1

    # SPARC smoothness: smooth trajectory vs high-frequency tremor
    smooth_s = _make_smooth_traj(120, 3)
    smooth_long = _make_smooth_traj(300, 3)
    noisy_s = smooth_s + 0.12 * np.sin(np.arange(120)[:, None] * 2.5)
    sp_short = compute_sparc_and_ldj(smooth_s, 30.0)
    sp_long = compute_sparc_and_ldj(smooth_long, 30.0)
    sp_noisy = compute_sparc_and_ldj(noisy_s, 30.0)
    assert sp_short["sparc_score"] is not None and sp_long["sparc_score"] is not None
    assert abs(sp_short["sparc_score"] - sp_long["sparc_score"]) < 0.8
    assert sp_noisy["sparc_score"] < sp_short["sparc_score"] - 0.5

    # Combined helper sanity
    phys = analyze_episode_physics_qc(smooth_s, smooth_s, 30.0)
    assert phys["lag"]["lag_flagged"] is False
    assert phys["saturation"]["flagged"] is False


def _make_textured_gray(h: int = 180, w: int = 320, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:h, 0:w]
    base = 110.0 + 45.0 * (((xx // 16 + yy // 16) % 2) * 2 - 1)
    return np.clip(base + rng.normal(0.0, 4.0, size=(h, w)), 0.0, 255.0).astype(np.float32)


def test_visual_qc_clean_blur_exposure_and_occlusion():
    # Clean crisp sequence -> zero visual warnings
    clean = [(i * 10, _make_textured_gray(seed=i)) for i in range(12)]
    res_clean = evaluate_visual_sequence(clean, camera_name="cam_high", fps=30.0)
    assert res_clean["issues"] == []
    assert res_clean["sharpness_median"] is not None and res_clean["sharpness_median"] > 100.0

    # Blurry sequence (smooth low-frequency gradient, laplacian var ~ 0)
    yy, xx = np.mgrid[0:180, 0:320]
    blur_img = (90.0 + 0.15 * xx + 0.1 * yy).astype(np.float32)
    blur_seq = [(i * 10, blur_img) for i in range(10)]
    res_blur = evaluate_visual_sequence(blur_seq, camera_name="cam_wrist", fps=30.0)
    assert any(it["rule"] == "visual_blur" for it in res_blur["issues"])

    # Overexposed sequence (>50% blown-out pixels >= 248)
    over_img = _make_textured_gray(seed=1)
    over_img[:120, :] = 253.0
    over_seq = [(i * 10, over_img) for i in range(10)]
    res_over = evaluate_visual_sequence(over_seq, camera_name="cam_high", fps=30.0)
    assert any(it["rule"] == "visual_exposure" for it in res_over["issues"])

    # Sudden occlusion/flash on frame 50
    occ_seq = list(clean)
    occ_frame = np.full((180, 320), 210.0, dtype=np.float32)
    occ_seq[5] = (50, occ_frame)
    res_occ = evaluate_visual_sequence(occ_seq, camera_name="cam_wrist", fps=30.0)
    assert any(it["rule"] == "visual_occlusion_or_flash" for it in res_occ["issues"])
    assert 50 in res_occ["occlusion_frames"]


def test_dataset_toxicity_conflicts_coverage_and_diversity_selection():
    # Two episodes at identical starting state [0, 0, 0] diverging in opposite directions
    t = np.linspace(0.0, 1.0, 40)
    s_a = np.column_stack([t, 0.15 * t, np.zeros_like(t)])
    a_a = np.vstack([s_a[1:], s_a[-1:]])
    s_b = np.column_stack([-t, -0.15 * t, np.zeros_like(t)])
    a_b = np.vstack([s_b[1:], s_b[-1:]])
    eps = [
        {"episode_index": 0, "task": "pick", "score": 82},
        {"episode_index": 1, "task": "pick", "score": 96},
    ]
    eff = {0: (s_a, a_a), 1: (s_b, a_b)}
    conf = compute_action_conflicts(eps, eff, {}, {}, ["eef_x", "eef_y", "eef_z"])
    assert conf["conflict_pair_count"] >= 1
    assert conf["flagged"] is True
    assert conf["top_conflicts"][0]["cosine_sim"] < -0.5

    # Vision-conditioned tasks (`has_cameras=True`) departing a shared reset/home pose at t=0 must NOT false-positive,
    # whereas genuine mid-task opposing crossings (`phase ~ 0.5`) must still flag even with cameras present.
    conf_vision_home = compute_action_conflicts(eps, eff, {}, {}, ["eef_x", "eef_y", "eef_z"], has_cameras=True)
    assert conf_vision_home["flagged"] is False
    t_mid = np.linspace(-1.0, 1.0, 60)
    sa_mid = np.column_stack([t_mid, 0.2 * t_mid, np.ones_like(t_mid)])
    sb_mid = np.column_stack([-t_mid, -0.2 * t_mid, np.ones_like(t_mid)])
    conf_vision_mid = compute_action_conflicts(
        eps, {0: (sa_mid, sa_mid), 1: (sb_mid, sb_mid)}, {}, {}, ["eef_x", "eef_y", "gripper"], has_cameras=True
    )
    assert conf_vision_mid["flagged"] is True

    # Coverage heatmap: eef_xy projection detected
    cov = compute_workspace_coverage(eps, eff, {}, ["eef_x", "eef_y", "eef_z"])
    assert cov["projection_mode"] == "eef_xy"
    assert cov["axis_labels"] == ["eef_x", "eef_y"]
    assert cov["occupied_cells"] >= 2

    # Diversity selection keeps highest-score representative (#1 score 96 > #0 score 82)
    div = compute_diversity_selection(eps, {"clusters": [{"cluster_id": 1, "episodes": [0, 1]}]})
    assert div["recommended_keep_indices"] == [1]
    assert div["recommended_drop_indices"] == [0]


def test_signal_remedies_geometry_preservation_and_api_export_parity(tmp_path: Path):
    # Geometry-safe smooth preserves unit quaternion, unwraps Euler, leaves binary gripper untouched
    n = 60
    t = np.linspace(0.0, 2.0, n)
    ang = np.linspace(2.6, 3.8, n)
    euler = ((ang + np.pi) % (2.0 * np.pi)) - np.pi  # wraps across +-pi
    half_t = 0.5 * t
    q = np.column_stack([np.sin(half_t), np.zeros(n), np.zeros(n), np.cos(half_t)])
    q[20:40] = -q[20:40]  # double-cover sign flip
    gripper = np.where(t > 1.0, 1.0, 0.0)
    joint = np.sin(t * 2.0) + 0.08 * np.sin(np.arange(n) * 2.7)

    mat = np.column_stack([joint, euler, q, gripper]).astype(np.float32)
    names = ["joint_0", "eef_yaw", "quat_x", "quat_y", "quat_z", "quat_w", "gripper"]
    sm = apply_geometry_safe_smooth(mat, window=5, polyorder=2, feature_names=names)
    assert sm is not None
    # Binary gripper bit-for-bit preserved
    assert np.array_equal(sm[:, 6], mat[:, 6])
    # Quaternions stay unit norm
    q_norms = np.linalg.norm(sm[:, 2:6], axis=1)
    assert np.allclose(q_norms, 1.0, atol=1e-4)
    # Continuous joint jitter reduced
    assert float(np.std(np.diff(sm[:, 0], n=2))) < float(np.std(np.diff(mat[:, 0], n=2)))

    # End-to-end API + Recipe v3 + Deep Visual Scan + Export bit-for-bit parity
    app = create_app()
    client = TestClient(app)
    rp_res = client.get("/api/studio/robot-profiles")
    assert rp_res.status_code == 200
    assert any(p["id"] == "so101" for p in rp_res.json()["profiles"])

    open_res = client.post("/api/studio/open", json={"kind": "demo"})
    assert open_res.status_code == 200
    snap = open_res.json()
    sid = snap["session_id"]

    # Ensure clean recipe before and after (demo shares local recipe cache)
    client.post(f"/api/studio/sessions/{sid}/batch-action", json={"action": "reset_all"})
    try:
        # Patch lag_shifts & smooth_configs on ep 0
        patch_res = client.patch(
            f"/api/studio/sessions/{sid}/curation",
            json={
                "lag_shifts": {"0": 2},
                "smooth_configs": {"0": {"window": 5, "polyorder": 2, "columns": ["action"]}},
            },
        )
        assert patch_res.status_code == 200
        assert patch_res.json()["summary"]["lag_aligned_episodes"] == 1
        assert patch_res.json()["summary"]["smoothed_episodes"] == 1

        # Detail contains repair_overlay + applied remedies
        ep0 = client.get(f"/api/studio/sessions/{sid}/episodes/0").json()
        assert ep0["lag_shift"] == 2
        assert ep0["smooth_config"]["window"] == 5
        assert len(ep0["repair_overlay"]) > 0

        # On-demand deep visual scan works via HTTP
        dv_res = client.post(f"/api/studio/sessions/{sid}/episodes/0/deep-visual-scan", json={"sample_fps": 2.0})
        assert dv_res.status_code == 200
        assert dv_res.json()["episode"]["metrics"]["deep_visual_scanned"] is True

        # Insights includes v2.2 action_conflicts, workspace_coverage, diversity_selection
        ins = client.get(f"/api/studio/sessions/{sid}/insights").json()
        assert "action_conflicts" in ins
        assert "workspace_coverage" in ins
        assert "diversity_selection" in ins

        # Logical export preserves videos via hardlink while writing lag+smoothed action parquet identically
        drop_others = {str(e["episode_index"]): "drop" for e in snap["episodes"] if e["episode_index"] != 0}
        client.patch(f"/api/studio/sessions/{sid}/curation", json={"decisions": drop_others})
        out_dir = tmp_path / "v220_export"
        exp_res = client.post(
            f"/api/studio/sessions/{sid}/export",
            json={"output_dir": str(out_dir), "mode": "logical"},
        )
        assert exp_res.status_code == 200
        pq_file = next((out_dir / "data").rglob("*.parquet"))
        tbl = pq.read_table(pq_file)
        ep0_rows = [r for r, e in zip(tbl["action"].to_pylist(), tbl["episode_index"].to_pylist()) if e == 0]
        assert len(ep0_rows) == ep0["row_count"]
        exported_ch0 = np.asarray([row[0] for row in ep0_rows], dtype=np.float64)
        preview_ch0 = np.asarray(ep0["action_series"][0], dtype=np.float64)
        assert np.allclose(exported_ch0, preview_ch0, atol=1e-3)
    finally:
        client.post(f"/api/studio/sessions/{sid}/batch-action", json={"action": "reset_all"})
