"""TDD tests for v2.6.2: 50Hz bimanual motion-weighted lag detection & cohort-relative excess-lag compensation."""
from __future__ import annotations

from pathlib import Path
import sys
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from robodata.studio.custom_rules import calibrate_cohort_servo_lag
from robodata.studio.metrics import analyze_episode_table, compute_quality_score
from robodata.studio.physics_qc import detect_state_action_lag_and_stall

_BIMANUAL_14_NAMES = [
    "left_waist", "left_shoulder", "left_elbow", "left_forearm_roll", "left_wrist_angle", "left_wrist_rotate", "left_gripper",
    "right_waist", "right_shoulder", "right_elbow", "right_forearm_roll", "right_wrist_angle", "right_wrist_rotate", "right_gripper",
]


def _make_bimanual_50hz_episode(seed: int, n: int = 400, servo_lag: int = 2, extra_teleop_lag: int = 0) -> tuple[np.ndarray, np.ndarray]:
    """Simulate a 14-DoF 50Hz bimanual episode with motionless waiting joints, encoder quantization noise, and compliant grippers."""
    rng = np.random.default_rng(seed)
    t = np.linspace(0.0, 8.0, n, dtype=np.float64)
    clean_cmd = np.zeros((n, 14), dtype=np.float64)

    # Left arm: 2 waiting joints (0, 3) + 4 active reach-grasp joints (1, 2, 4, 5) with 1-3 Hz human sub-movements
    active_env_l = 1.0 / (1.0 + np.exp((t - 4.2) * 2.5))
    for j in (1, 2, 4, 5):
        ph = rng.uniform(0.0, np.pi)
        clean_cmd[:, j] = active_env_l * (
            0.34 * np.sin(2.4 * t + ph) + 0.16 * np.cos(6.8 * t - ph) + 0.08 * np.sin(12.5 * t + 0.5 * ph)
        )
    for j in (0, 3):
        clean_cmd[:, j] = 0.008 * np.sin(0.8 * t + j)

    # Right arm: 2 waiting joints (7, 10) + 4 handover joints (8, 9, 11, 12) with 1-3 Hz human sub-movements
    active_env_r = 1.0 / (1.0 + np.exp(-(t - 4.8) * 2.5))
    for j in (8, 9, 11, 12):
        ph = rng.uniform(0.0, np.pi)
        clean_cmd[:, j] = active_env_r * (
            0.30 * np.sin(2.2 * t + ph) + 0.14 * np.cos(7.2 * t + ph) + 0.07 * np.sin(13.0 * t - 0.5 * ph)
        )
    for j in (7, 10):
        clean_cmd[:, j] = 0.009 * np.cos(0.7 * t + j)

    # Continuous normalized grippers [0..1] closing smoothly
    clean_cmd[:, 6] = np.clip((t - 2.0) / 0.30, 0.0, 1.0)
    clean_cmd[:, 13] = np.clip((t - 5.2) / 0.30, 0.0, 1.0)

    # Measured state follows clean_cmd with physical PD servo lag; grippers lag 5f due to rigid-object contact compliance
    state = np.vstack([np.repeat(clean_cmd[:1], servo_lag, axis=0), clean_cmd[:-servo_lag]]).copy()
    grip_lag = 5
    for gd in (6, 13):
        state[:, gd] = np.concatenate([np.repeat(clean_cmd[0, gd], grip_lag), clean_cmd[:-grip_lag, gd]])

    noise_scale = np.array([0.0018] * 6 + [0.001] + [0.0018] * 6 + [0.001], dtype=np.float64)
    state += rng.normal(0.0, 1.0, size=state.shape) * noise_scale[None, :]
    action_clean = clean_cmd + rng.normal(0.0, 0.0008, size=clean_cmd.shape)

    if extra_teleop_lag > 0:
        action = np.vstack([action_clean[extra_teleop_lag:], np.repeat(action_clean[-1:], extra_teleop_lag, axis=0)])
    else:
        action = action_clean
    return state.astype(np.float32), action.astype(np.float32)


def test_50hz_bimanual_asymmetric_idle_arm_lag_recall_and_zero_clean_fp():
    """50Hz bimanual episodes with waiting joints and compliant grippers must detect +5f lag (total 7f) with 0 clean FP."""
    caught = 0
    for s in range(8):
        st, ac_lag = _make_bimanual_50hz_episode(seed=500 + s, servo_lag=2, extra_teleop_lag=5)
        res = detect_state_action_lag_and_stall(st, ac_lag, 50.0, feature_names=_BIMANUAL_14_NAMES)
        if res["lag_flagged"] and res["lag_frames"] == 7:
            caught += 1
    assert caught == 8, f"Expected 8/8 exact 7-frame recall on 50Hz bimanual lag episodes, got {caught}/8"

    clean_fp = 0
    clean_raw_lags = []
    for s in range(12):
        st_clean, ac_clean = _make_bimanual_50hz_episode(seed=600 + s, servo_lag=2, extra_teleop_lag=0)
        res_clean = detect_state_action_lag_and_stall(st_clean, ac_clean, 50.0, feature_names=_BIMANUAL_14_NAMES)
        if res_clean["lag_flagged"]:
            clean_fp += 1
        clean_raw_lags.append(res_clean["raw_best_lag"])
    assert clean_fp == 0, f"Expected 0 false positives on 50Hz normal 2-frame PD servo episodes, got {clean_fp}"
    assert all(lg == 2 for lg in clean_raw_lags), f"Expected clean raw_best_lag == 2 across cohort, got {clean_raw_lags}"


def test_end_to_end_bimanual_cohort_excess_lag_restores_exact_5_frame_shift():
    """Full analyze_episode_table + calibrate_cohort_servo_lag + _batch_adopt_lag_alignments recovers exact 5f shift on 8/8 outliers."""
    from robodata.studio.mutations import _batch_adopt_lag_alignments

    class _DummySession:
        def __init__(self, episodes):
            self.episodes = episodes

    episodes_summary = {}
    ts = (np.arange(400, dtype=np.float64) / 50.0).tolist()
    for idx in range(20):
        extra = 5 if idx >= 12 else 0
        st, ac = _make_bimanual_50hz_episode(seed=700 + idx, servo_lag=2, extra_teleop_lag=extra)
        cols = {
            "timestamp": ts,
            "frame_index": list(range(400)),
            "episode_index": [idx] * 400,
            "index": list(range(idx * 400, (idx + 1) * 400)),
            "task_index": [0] * 400,
            "observation.state": st,
            "action": ac,
        }
        episodes_summary[idx] = analyze_episode_table(
            idx, cols, fps=50.0, feature_names=_BIMANUAL_14_NAMES, inspect_profile="balanced", idle_trim_sensitivity="normal"
        )

    calibrate_cohort_servo_lag(episodes_summary, fps=50.0, score_fn=compute_quality_score)
    lag_shifts: dict[str, int] = {}
    affected = _batch_adopt_lag_alignments(_DummySession(episodes_summary), {}, lag_shifts)
    assert affected == 8
    assert lag_shifts == {str(idx): 5 for idx in range(12, 20)}


def test_cohort_relative_excess_lag_preserves_pd_servo_lead_on_mixed_batch(tmp_path: Path):
    """When a cohort has 2f-3f baseline PD servo lag AND 7f outlier anomalies, excess lag (7 - med) is shifted on outliers only."""
    episodes_summary = {}
    # 8 normal cohort episodes with uniform 2-frame physical PD servo delay (unflagged, raw_best_lag=2)
    for i in range(8):
        episodes_summary[i] = {
            "episode_index": i,
            "issues": [],
            "metrics": {
                "action_space": "position",
                "lag_frames": 0,
                "raw_best_lag": 2,
                "lag_ms": 0.0,
                "lag_flagged": False,
                "suggested_lag_shift": 0,
            },
            "score": 100,
            "grade": "good",
        }
    # 2 anomalous bad-station episodes with 2 + 5 = 7 frames total lag
    for i in (8, 9):
        episodes_summary[i] = {
            "episode_index": i,
            "issues": [{"rule": "state_action_lag", "label": "状态-动作控制滞后", "severity": "warning", "message": "7f"}],
            "metrics": {
                "action_space": "position",
                "lag_frames": 7,
                "raw_best_lag": 7,
                "lag_ms": 140.0,
                "lag_flagged": True,
                "suggested_lag_shift": 7,
            },
            "score": 88,
            "grade": "warn",
        }

    calibrate_cohort_servo_lag(episodes_summary, fps=50.0, score_fn=compute_quality_score)

    # Normal episodes keep suggested_lag_shift == 0 when true anomalous outliers exist, or carry cohort_servo_lag == 2
    for i in range(8):
        assert episodes_summary[i]["metrics"]["cohort_servo_lag"] == 2
        assert episodes_summary[i]["metrics"]["lag_flagged"] is False
    # Outlier episodes get cohort-relative excess lag shift: 7 - 2 = 5 frames (preserving 2-frame PD servo lead!)
    for i in (8, 9):
        assert episodes_summary[i]["metrics"]["cohort_servo_lag"] == 2
        assert episodes_summary[i]["metrics"]["lag_flagged"] is True
        assert episodes_summary[i]["metrics"]["suggested_lag_shift"] == 5


def test_batch_adopt_lag_alignments_shifts_only_anomalies_when_outliers_present_but_allows_uniform_hw_shift():
    """_batch_adopt_lag_alignments shifts only flagged anomalies in mixed batches, while preserving uniform-cohort behavior."""
    from robodata.studio.mutations import _batch_adopt_lag_alignments

    class _DummySession:
        def __init__(self, episodes):
            self.episodes = episodes

    # Mixed batch: 3 hardware-characteristic normal eps (3f) + 1 severe anomalous outlier (7f -> excess 4f)
    mixed_eps = {
        0: {"metrics": {"lag_flagged": False, "lag_is_hardware_characteristic": True, "suggested_lag_shift": 3}},
        1: {"metrics": {"lag_flagged": False, "lag_is_hardware_characteristic": True, "suggested_lag_shift": 3}},
        2: {"metrics": {"lag_flagged": False, "lag_is_hardware_characteristic": True, "suggested_lag_shift": 3}},
        3: {"metrics": {"lag_flagged": True, "lag_is_hardware_characteristic": False, "suggested_lag_shift": 4}},
    }
    shifts_mixed: dict[str, int] = {}
    affected_mixed = _batch_adopt_lag_alignments(_DummySession(mixed_eps), {}, shifts_mixed)
    assert affected_mixed == 1
    assert shifts_mixed == {"3": 4}

    # Uniform hardware-characteristic cohort (0 flagged outliers, like bundled_so101_demo): shifts all 3 when user clicks
    uniform_eps = {
        0: {"metrics": {"lag_flagged": False, "lag_is_hardware_characteristic": True, "suggested_lag_shift": 3}},
        1: {"metrics": {"lag_flagged": False, "lag_is_hardware_characteristic": True, "suggested_lag_shift": 3}},
        2: {"metrics": {"lag_flagged": False, "lag_is_hardware_characteristic": True, "suggested_lag_shift": 3}},
    }
    shifts_uniform: dict[str, int] = {}
    affected_uniform = _batch_adopt_lag_alignments(_DummySession(uniform_eps), {}, shifts_uniform)
    assert affected_uniform == 3
    assert shifts_uniform == {"0": 3, "1": 3, "2": 3}


def test_mixed_62ep_cohort_with_jerk_stall_blur_and_spikes_still_calibrates_servo_baseline():
    """62-ep mixed-fault PD-servo cohort (SO-101 distribution) must still detect 4f servo baseline and shift only 6 outliers by +4f."""
    from robodata.studio.mutations import _batch_adopt_lag_alignments

    class _DummySession:
        def __init__(self, episodes):
            self.episodes = episodes

    eps = {}
    idx = 0

    def _add(count: int, raw_lag: int, flagged: bool, issues: list[dict]):
        nonlocal idx
        for _ in range(count):
            eps[idx] = {
                "episode_index": idx,
                "issues": list(issues),
                "metrics": {
                    "action_space": "position",
                    "lag_frames": raw_lag if flagged else 0,
                    "raw_best_lag": raw_lag,
                    "lag_ms": round(raw_lag * 1000.0 / 30.0, 1),
                    "lag_flagged": flagged,
                    "suggested_lag_shift": raw_lag if flagged else 0,
                },
                "score": 85,
                "grade": "warn",
            }
            idx += 1

    lag_warn = {"rule": "state_action_lag", "label": "状态-动作控制滞后", "severity": "warning", "message": "lag"}
    # 8 clean + 8 idle_padded (raw_lag=4, flagged)
    _add(8, 4, True, [lag_warn])
    _add(8, 4, True, [lag_warn, {"rule": "head_tail_idle", "severity": "warning", "message": "idle"}])
    # 6 spikes + 4 tail_shortfall (have severity="error" before repair, but valid raw_lag=4!)
    _add(6, 4, True, [lag_warn, {"rule": "signal_step_spike", "severity": "error", "message": "spike"}])
    _add(4, 4, True, [lag_warn, {"rule": "video_frame_count", "severity": "error", "message": "tail"}])
    # 6 anomalous bad-station control_lag outliers (4f servo + 4f teleop lag = 8f)
    _add(6, 8, True, [lag_warn])
    # 8 high-jerk Nyquist tremor episodes (velocity correlation masked -> raw_lag=0)
    _add(8, 0, False, [{"rule": "high_action_jerk", "severity": "warning", "message": "jerk"}])
    # 22 unrecoverable episodes (5 frozen, 5 blackout, 6 blur_occlude, 6 stall_clip -> raw_lag=0)
    _add(5, 0, False, [{"rule": "signal_non_static", "severity": "error", "message": "frozen"}])
    _add(5, 0, False, [{"rule": "camera_blackout_or_freeze", "severity": "error", "message": "blackout"}])
    _add(6, 0, False, [{"rule": "visual_blur", "severity": "warning", "message": "blur"}, {"rule": "visual_occlusion_or_flash", "severity": "warning", "message": "occ"}])
    _add(6, 0, False, [{"rule": "action_tracking_stall", "severity": "warning", "message": "stall"}, {"rule": "joint_limit_saturation", "severity": "warning", "message": "sat"}])

    assert len(eps) == 62
    calibrate_cohort_servo_lag(eps, fps=30.0, score_fn=compute_quality_score)

    # Simulate dropping the 22 unrecoverable episodes (indices 40..61) after spike/tail repair
    decisions = {str(i): "drop" for i in range(40, 62)}
    lag_shifts: dict[str, int] = {}
    affected = _batch_adopt_lag_alignments(_DummySession(eps), decisions, lag_shifts)

    # Only the 6 bad-station outliers (indices 26..31) must be shifted, each by excess 8 - 4 = +4 frames!
    assert affected == 6, f"Expected only 6 outlier episodes shifted, got {affected}: {lag_shifts}"
    assert lag_shifts == {str(i): 4 for i in range(26, 32)}

