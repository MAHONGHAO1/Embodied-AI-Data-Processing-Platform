"""TDD tests for v2.4.5 adaptive zero-Nyquist smoothing and post-smooth residual jerk verification."""

from __future__ import annotations

import numpy as np

from robodata.studio.metrics import analyze_episode_table
from robodata.studio.metrics_rules import _detect_action_jerk
from robodata.studio.mutations import _apply_smooth_configs_patch, _batch_smooth_high_jerk
from robodata.studio.signal_remedies import (
    apply_all_signal_remedies,
    apply_geometry_safe_smooth,
    normalize_smooth_entry,
    select_adaptive_smooth_config,
)
from robodata.studio.spike_repair import effective_episode_score_and_grade


def _make_smooth_base(n: int = 200, dims: int = 4) -> np.ndarray:
    t = np.linspace(0.0, 2.0 * np.pi, n, dtype=np.float64)
    cols = [np.sin(t + 0.5 * d) + 0.3 * np.cos(2.0 * t - 0.3 * d) for d in range(dims)]
    return np.column_stack(cols)


def _make_nyquist_tremor(n: int = 200, dims: int = 4, amp: float = 0.25) -> np.ndarray:
    base = _make_smooth_base(n, dims)
    alt = np.where(np.arange(n) % 2 == 0, 1.0, -1.0)[:, None]
    return base + amp * alt


def test_binomial_eliminates_nyquist_tremor_where_savgol_w5p2_leaks() -> None:
    """Reproduces the ALOHA/PushT v2.4.4 defect and proves binomial(w=5) kills Nyquist (-1)^t."""
    base = _make_smooth_base(200, 4)
    tremor = _make_nyquist_tremor(200, 4, amp=0.25)

    assert _detect_action_jerk(tremor, None)["flagged"] is True

    # v2.4.4 SG(w=5, p=2) passes 13/35 = 37.1% of Nyquist oscillation -> still flagged!
    sm_sg = apply_geometry_safe_smooth(tremor, window=5, polyorder=2, method="savgol")
    assert sm_sg is not None
    res_sg = _detect_action_jerk(sm_sg, None)
    assert res_sg["flagged"] is True

    # v2.4.5 binomial(w=5) has exact mathematical zero at Nyquist H(pi)=0 -> clears jerk!
    sm_bin = apply_geometry_safe_smooth(tremor, window=5, polyorder=2, method="binomial")
    assert sm_bin is not None
    res_bin = _detect_action_jerk(sm_bin, None)
    assert res_bin["flagged"] is False
    # Interior residual relative to clean smooth base should be tiny compared to SG
    err_sg = float(np.mean(np.abs(sm_sg[10:-10] - base[10:-10])))
    err_bin = float(np.mean(np.abs(sm_bin[10:-10] - base[10:-10])))
    assert err_bin < err_sg * 0.25


def test_binomial_preserves_quaternion_euler_and_binary_gripper() -> None:
    """Zero-Nyquist binomial smoothing keeps SO(3) unit norm, Euler wrap, and binary grippers intact."""
    n = 120
    t = np.linspace(0.0, 4.0 * np.pi, n)
    alt = np.where(np.arange(n) % 2 == 0, 1.0, -1.0)
    joint = np.sin(t) + 0.12 * alt
    euler = ((t - np.pi) % (2 * np.pi)) - np.pi
    angles = 0.4 * np.sin(t) + 0.05 * alt
    qx = np.sin(angles / 2.0)
    qy = np.zeros(n)
    qz = np.zeros(n)
    qw = np.cos(angles / 2.0)
    # Flip sign mid-trajectory to verify hemisphere alignment
    qx[n // 2 :] *= -1.0
    qw[n // 2 :] *= -1.0
    gripper = (t > 2.0 * np.pi).astype(np.float64)

    mat = np.column_stack([joint, euler, qx, qy, qz, qw, gripper])
    names = ["joint_0", "eef_yaw", "quat_x", "quat_y", "quat_z", "quat_w", "gripper"]
    sm = apply_geometry_safe_smooth(mat, window=5, method="binomial", feature_names=names)
    assert sm is not None
    assert np.array_equal(sm[:, 6], mat[:, 6])
    q_norms = np.linalg.norm(sm[:, 2:6], axis=1)
    assert np.allclose(q_norms, 1.0, atol=1e-4)
    assert float(np.max(np.abs(sm[:, 1]))) <= np.pi + 1e-6


def test_adaptive_selector_prefers_savgol_when_sufficient_and_escalates_on_nyquist() -> None:
    """Keeps peak-preserving SG when it clears jerk, escalates to binomial(w=5/7) when needed."""
    # 1) Mild random tremor where SG(w=5, p=2) is enough -> keep savgol (unconditional assert!)
    n = 200
    base = _make_smooth_base(n, 4)
    rng = np.random.default_rng(7)
    mild = base + rng.normal(0.0, 0.08, size=base.shape)
    assert _detect_action_jerk(mild, None)["flagged"] is True
    assert _detect_action_jerk(apply_geometry_safe_smooth(mild, window=5, polyorder=2, method="savgol"), None)["flagged"] is False
    cfg_mild = select_adaptive_smooth_config(mild, None)
    assert cfg_mild["method"] == "savgol"
    assert cfg_mild["window"] == 5
    assert cfg_mild["resolved"] is True

    # 2) Alternating Nyquist tremor -> SG fails, must auto-escalate to binomial(w=5)
    nyq = _make_nyquist_tremor(200, 4, amp=0.25)
    cfg_nyq = select_adaptive_smooth_config(nyq, None)
    assert cfg_nyq["method"] == "binomial"
    assert cfg_nyq["window"] in (5, 7)
    assert cfg_nyq["resolved"] is True

    # 3) Unsmoothable discrete-protected jitter (binary gripper dims skipped) -> must report resolved=False!
    disc = np.where(np.arange(200) % 2 == 0, 0.0, 1.0)[:, None]
    cfg_unfix = select_adaptive_smooth_config(disc, None, feature_names=["gripper"])
    assert cfg_unfix["resolved"] is False
    assert cfg_unfix["residual_jerk_index"] > 0.0


def test_batch_smooth_and_manual_savgol_patch_honest_resolution() -> None:
    """Batch smooth adopts adaptive binomial; manual SG on a Nyquist ep is marked resolved=False."""
    n = 160
    state = _make_smooth_base(n, 4)
    action = _make_nyquist_tremor(n, 4, amp=0.25)
    columns = {
        "episode_index": np.zeros(n, dtype=np.int64),
        "frame_index": np.arange(n, dtype=np.int64),
        "timestamp": np.arange(n, dtype=np.float64) / 30.0,
        "observation.state": state,
        "action": action,
    }
    ep = analyze_episode_table(episode_index=0, columns=columns, fps=30.0, inspect_profile="balanced")

    class _FakeSession:
        episodes = {0: ep}

    smooth_map: dict[str, dict] = {}
    affected = _batch_smooth_high_jerk(_FakeSession(), {}, smooth_map)  # type: ignore[arg-type]
    assert affected == 1
    assert smooth_map["0"]["method"] == "binomial"
    assert smooth_map["0"]["resolved"] is True

    # Manual patch forcing legacy savgol(w=5,p=2) on the same Nyquist ep must mark resolved=False
    manual_map: dict[str, dict] = {}
    _apply_smooth_configs_patch({0: ep}, manual_map, {"0": {"window": 5, "polyorder": 2, "columns": ["action"]}})
    assert manual_map["0"]["method"] == "savgol"
    assert manual_map["0"]["resolved"] is False
    eff_score, eff_grade = effective_episode_score_and_grade(ep, {"smooth_configs": manual_map})
    assert eff_score == ep["score"]
    assert eff_grade == "warn"


def test_effective_score_does_not_fake_refund_when_smooth_unresolved() -> None:
    """Honest post-smooth verification: resolved=False keeps warning & withholds jerk_pen refund."""
    ep = {
        "episode_index": 0,
        "row_count": 200,
        "score": 80,
        "grade": "warn",
        "issues": [{"rule": "high_action_jerk", "severity": "warning", "message": "jitter"}],
        "metrics": {"high_action_jerk_flagged": True, "jerk_index": 3.0},
    }
    # Resolved smoothing refunds penalty and upgrades to good
    score_ok, grade_ok = effective_episode_score_and_grade(
        ep,
        {"smooth_configs": {"0": {"method": "binomial", "window": 5, "polyorder": 2, "columns": ["action"], "resolved": True}}},
    )
    assert score_ok == 98
    assert grade_ok == "good"

    # Unresolved smoothing must NOT fake-refund jerk penalty or clear warning
    score_bad, grade_bad = effective_episode_score_and_grade(
        ep,
        {"smooth_configs": {"0": {"method": "binomial", "window": 7, "polyorder": 2, "columns": ["action"], "resolved": False}}},
    )
    assert score_bad == 80
    assert grade_bad == "warn"

    # Legacy recipe without method/resolved stays 100% backward compatible
    norm_legacy = normalize_smooth_entry({"window": 5, "polyorder": 2, "columns": ["action"]})
    assert norm_legacy is not None
    assert norm_legacy["method"] == "savgol"
    score_leg, grade_leg = effective_episode_score_and_grade(
        ep,
        {"smooth_configs": {"0": {"window": 5, "polyorder": 2, "columns": ["action"]}}},
    )
    assert score_leg == 98
    assert grade_leg == "good"


def test_analyze_table_and_apply_all_remedies_end_to_end_nyquist() -> None:
    """Stage-1 populates recommended_smooth_config and apply_all_signal_remedies clears Nyquist jitter."""
    n = 160
    state = _make_smooth_base(n, 4)
    action = _make_nyquist_tremor(n, 4, amp=0.25)
    ts = np.arange(n, dtype=np.float64) / 30.0
    columns = {
        "episode_index": np.zeros(n, dtype=np.int64),
        "frame_index": np.arange(n, dtype=np.int64),
        "timestamp": ts,
        "observation.state": state,
        "action": action,
    }
    ep = analyze_episode_table(
        episode_index=0,
        columns=columns,
        fps=30.0,
        inspect_profile="balanced",
        idle_trim_sensitivity="normal",
        robot_profile="auto",
    )
    rec = ep["metrics"].get("recommended_smooth_config")
    assert rec is not None
    assert rec["method"] == "binomial"
    assert rec["resolved"] is True

    # Apply via unified remedy path (same path used by preview & export)
    _, eff_action, meta = apply_all_signal_remedies(state, action, smooth_config=rec)
    assert eff_action is not None
    assert "action" in meta["smoothed_columns"]
    assert _detect_action_jerk(eff_action, state)["flagged"] is False
