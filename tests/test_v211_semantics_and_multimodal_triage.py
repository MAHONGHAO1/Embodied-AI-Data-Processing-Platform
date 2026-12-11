"""Regression tests for v2.1.1: SO(3) SLERP / Euler / discrete spike repair & k-NN multi-modal triage."""

from __future__ import annotations

import math
import numpy as np

from robodata.studio.channel_semantics import classify_channels, slerp_midpoint, wrap_to_pi
from robodata.studio.outcome_triage import compute_task_outcome_triage
from robodata.studio.spike_repair import (
    _detect_signal_spikes,
    apply_spike_repairs_to_matrices,
    detect_repairable_spikes,
)


def test_quaternion_sign_flip_immunity_and_slerp_unit_norm_repair():
    """q <-> -q sign flips must NOT be flagged; real 1-frame quaternion spikes must repair via unit-norm SLERP."""
    names = ["eef_x", "eef_y", "eef_z", "eef_qx", "eef_qy", "eef_qz", "eef_qw"]
    n = 20
    angles = np.linspace(0.0, math.pi / 2, n)
    mat = np.zeros((n, 7), dtype=np.float32)
    mat[:, 0] = np.linspace(0.0, 0.5, n)
    mat[:, 5] = np.sin(angles / 2.0)  # qz
    mat[:, 6] = np.cos(angles / 2.0)  # qw

    # Inject a pure double-cover hemisphere flip at frame 8 (q -> -q -> q): physically identical!
    mat_flip = mat.copy()
    mat_flip[8, 3:7] = -mat_flip[8, 3:7]
    assert _detect_signal_spikes(mat_flip, feature_names=names) == []

    # Inject a real corrupted quaternion spike at frame 10 (norm blown up to >5)
    mat_corrupt = mat.copy()
    mat_corrupt[10, 3:7] = np.array([4.5, -3.2, 2.1, 1.0], dtype=np.float32)
    repairs = detect_repairable_spikes(mat_corrupt, mat_corrupt, feature_names=names)
    state_repairs = [r for r in repairs if r["column"] == "observation.state"]
    assert len(state_repairs) == 1
    assert state_repairs[0]["frame"] == 10
    assert state_repairs[0]["quat_groups"] == [[3, 4, 5, 6]]

    repaired_s, _, count = apply_spike_repairs_to_matrices(mat_corrupt, mat_corrupt, repairs)
    assert count == 2  # state + action
    q_repaired = repaired_s[10, 3:7].astype(np.float64)
    # Strictly unit norm and matches true SLERP midpoint
    assert abs(float(np.linalg.norm(q_repaired)) - 1.0) < 1e-5
    expected_q = slerp_midpoint(mat[9, 3:7], mat[11, 3:7])
    assert expected_q is not None
    assert abs(float(np.dot(q_repaired, expected_q))) > 0.9999


def test_euler_pi_wrap_immunity_and_shortest_arc_repair():
    """Euler +-pi boundary wraps must not trigger false spikes; true spikes repair via shortest arc."""
    names = ["eef_x", "eef_roll", "eef_pitch", "eef_yaw"]
    n = 20
    # Smooth rotation crossing +pi -> -pi -> +pi around frame 10
    yaw = np.array([wrap_to_pi(3.05 + i * 0.02) for i in range(n)], dtype=np.float32)
    mat = np.zeros((n, 4), dtype=np.float32)
    mat[:, 3] = yaw
    # Force an oscillation right across +-pi (+3.13 -> -3.13 -> +3.13)
    mat[9, 3] = np.float32(3.13)
    mat[10, 3] = np.float32(-3.13)
    mat[11, 3] = np.float32(3.13)
    assert _detect_signal_spikes(mat, feature_names=names) == []

    # Now inject a genuine 1-frame yaw spike to 0.0 when neighbors are +3.10 and -3.10
    mat_bad = mat.copy()
    mat_bad[9, 3] = np.float32(3.10)
    mat_bad[10, 3] = np.float32(0.0)
    mat_bad[11, 3] = np.float32(-3.10)
    repairs = detect_repairable_spikes(mat_bad, mat_bad, feature_names=names)
    assert any(r["frame"] == 10 and 3 in r["dims"] for r in repairs)
    repaired_s, _, _ = apply_spike_repairs_to_matrices(mat_bad, mat_bad, repairs)
    # Shortest arc between +3.10 and -3.10 is near +-pi (NOT 0.0!)
    assert abs(abs(float(repaired_s[10, 3])) - math.pi) < 0.05


def test_discrete_binary_gripper_never_synthesizes_half_open():
    """Binary discrete gripper channels must never linearly interpolate to 0.5 / 50 when neighbors differ."""
    names = ["j0", "j1", "gripper_cmd"]
    n = 16
    mat = np.zeros((n, 3), dtype=np.float32)
    mat[:, 0] = np.linspace(0.0, 1.0, n)
    mat[8:, 2] = 100.0  # binary gripper {0, 100}
    sem = classify_channels(mat, names)
    assert 2 in sem["discrete_dims"]

    # Manual repair request on boundary frame 8 (prev=0, next=100) must NOT write 50.0!
    repaired_s, _, _ = apply_spike_repairs_to_matrices(
        mat,
        mat,
        [{"column": "observation.state", "frame": 8, "dims": [2]}],
        feature_names=names,
    )
    assert float(repaired_s[8, 2]) in (0.0, 100.0)

    # Isolated glitch (0 -> 100 -> 0) snaps cleanly back to 0.0
    mat_glitch = np.zeros((n, 3), dtype=np.float32)
    mat_glitch[:, 0] = np.linspace(0.0, 1.0, n)
    mat_glitch[6, 2] = 100.0
    repairs = detect_repairable_spikes(mat_glitch, mat_glitch, feature_names=names)
    repaired_g, _, _ = apply_spike_repairs_to_matrices(mat_glitch, mat_glitch, repairs, feature_names=names)
    assert float(repaired_g[6, 2]) == 0.0


def test_multimodal_bimodal_task_triage_avoids_false_positives_and_catches_outlier():
    """Asymmetric 80%/20% bimodal goal task must NOT flag valid 20% bin, yet must still catch off-table outlier."""
    rng = np.random.default_rng(42)
    active_eps = []
    episodes_cache = {}
    n_frames = 60

    # 16 episodes ending at Left Bin [2.0, 0.0, 0.0], 4 episodes ending at Right Bin [-2.0, 0.0, 0.0],
    # plus 1 failed outlier ending at [0.0, 5.0, 0.0]
    goals = (
        [np.array([2.0, 0.0, 0.0, 1.0]) for _ in range(16)]
        + [np.array([-2.0, 0.0, 0.0, 1.0]) for _ in range(4)]
        + [np.array([0.0, 5.0, 0.0, 1.0])]
    )
    for idx, goal in enumerate(goals):
        noise = rng.normal(0.0, 0.03, size=4)
        start = np.array([0.0, 0.0, 0.0, 0.0])
        traj = np.linspace(start, goal + noise, n_frames).astype(np.float32)
        active_eps.append({"episode_index": idx, "task": "sort_object", "row_count": n_frames})
        episodes_cache[idx] = {"state": traj, "action": traj}

    res = compute_task_outcome_triage(
        active_eps,
        episodes_cache,
        trims={},
        spike_repairs={},
        task_overrides={},
        feature_names=["x", "y", "z", "gripper"],
        fps=30.0,
    )
    # Episodes 16..19 (valid 20% right-bin cluster) must NOT be falsely flagged!
    flagged = set(res["suspected_episode_indices"])
    assert not (flagged & {16, 17, 18, 19})
    # Episode 20 (true off-table outlier) MUST be caught!
    assert 20 in flagged
