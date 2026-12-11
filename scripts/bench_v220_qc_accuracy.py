"""Reproducible v2.2.0 QC accuracy benchmark (controlled fault injection + real OSS false-positive audit)."""

from __future__ import annotations

import json
from pathlib import Path
import time
from typing import Any

import numpy as np

from robodata.studio.dataset_toxicity import (
    compute_action_conflicts,
    compute_workspace_coverage,
)
from robodata.studio.engine import StudioManager
from robodata.studio.fs_discover import discover_datasets
from robodata.studio.physics_qc import (
    compute_sparc_and_ldj,
    detect_joint_limit_saturation,
    detect_state_action_lag_and_stall,
)
from robodata.studio.signal_remedies import apply_geometry_safe_smooth, apply_lag_shift_to_action
from robodata.studio.visual_qc import evaluate_visual_sequence


def _f1(tp: int, fp: int, fn: int) -> dict[str, Any]:
    prec = tp / max(1, tp + fp)
    rec = tp / max(1, tp + fn)
    f1 = 2 * prec * rec / max(1e-9, prec + rec)
    return {
        "tp": tp, "fp": fp, "fn": fn,
        "precision": round(prec * 100.0, 1),
        "recall": round(rec * 100.0, 1),
        "f1": round(f1 * 100.0, 1),
    }


def _make_traj(seed: int, n: int = 120, dims: int = 6) -> np.ndarray:
    rng = np.random.default_rng(seed)
    t = np.linspace(0.0, 2.5 * np.pi, n)
    cols = []
    for _ in range(dims):
        ph = rng.uniform(0.0, 2.0 * np.pi)
        w = rng.uniform(0.7, 1.4)
        amp = rng.uniform(0.6, 1.5)
        cols.append(amp * np.sin(w * t + ph) + 0.25 * amp * np.cos(2.0 * w * t - ph))
    return np.column_stack(cols)


def _make_textured_frame(seed: int, *, blur: bool = False, over: bool = False, occlude: bool = False) -> np.ndarray:
    rng = np.random.default_rng(seed)
    h, w = 180, 320
    yy, xx = np.mgrid[0:h, 0:w]
    if occlude:
        return np.full((h, w), 215.0, dtype=np.float32)
    if blur:
        return (95.0 + 0.12 * xx + 0.08 * yy + rng.normal(0.0, 0.4, (h, w))).astype(np.float32)
    base = 115.0 + 42.0 * (((xx // 14 + yy // 14) % 2) * 2 - 1)
    img = np.clip(base + rng.normal(0.0, 5.0, (h, w)), 0.0, 255.0).astype(np.float32)
    if over:
        img[:115, :] = 252.0
    return img


def run_synthetic_benchmark() -> dict[str, Any]:
    results: dict[str, Any] = {}

    # 1. State-Action Control Lag (20 positive [3-5f lag] vs 20 negative [10 normal 0-1f + 10 delta space])
    tp = fp = fn = 0
    lag_rescued = 0
    for i in range(20):
        a = _make_traj(100 + i)
        lag = 3 + (i % 3)
        s = np.vstack([np.repeat(a[:1], lag, axis=0), a[:-lag]])
        r = detect_state_action_lag_and_stall(s, a, 30.0)
        if r["lag_flagged"]:
            tp += 1
            a_fix = apply_lag_shift_to_action(a, r["suggested_lag_shift"])
            if not detect_state_action_lag_and_stall(s, a_fix, 30.0)["lag_flagged"]:
                lag_rescued += 1
        else:
            fn += 1
    for i in range(10):
        a = _make_traj(200 + i)
        s = np.vstack([a[:1], a[:-1]]) if i % 2 else a.copy()
        if detect_state_action_lag_and_stall(s, a, 30.0)["lag_flagged"]:
            fp += 1
    for i in range(10):
        s = _make_traj(300 + i)
        delta_a = np.vstack([np.diff(s, axis=0), np.zeros((1, s.shape[1]))])
        if detect_state_action_lag_and_stall(s, delta_a, 30.0)["lag_flagged"]:
            fp += 1
    results["state_action_lag"] = {**_f1(tp, fp, fn), "lag_rescued": f"{lag_rescued}/{tp}"}

    # 2. Action Tracking Stall (15 positive vs 15 negative)
    tp = fp = fn = 0
    for i in range(15):
        s = _make_traj(400 + i)
        a = s.copy()
        s[40:65] = s[40]
        a[40:65, 0] = s[40, 0] + 1.5
        if detect_state_action_lag_and_stall(s, a, 30.0)["stall_flagged"]:
            tp += 1
        else:
            fn += 1
    for i in range(15):
        s = _make_traj(450 + i)
        a = np.vstack([s[1:], s[-1:]])
        if detect_state_action_lag_and_stall(s, a, 30.0)["stall_flagged"]:
            fp += 1
    results["action_tracking_stall"] = _f1(tp, fp, fn)

    # 3. Zero-config Joint Limit Clipping (15 positive vs 15 negative)
    tp = fp = fn = 0
    for i in range(15):
        s = _make_traj(500 + i)
        a = s.copy()
        hi = float(s[:, 0].max())
        s[45:72, 0] = hi
        a[45:72, 0] = hi + 0.6
        if detect_joint_limit_saturation(s, a, 30.0)["flagged"]:
            tp += 1
        else:
            fn += 1
    for i in range(15):
        s = _make_traj(550 + i)
        if detect_joint_limit_saturation(s, s.copy(), 30.0)["flagged"]:
            fp += 1
    results["joint_limit_saturation"] = _f1(tp, fp, fn)

    # 4. Visual Blur / Exposure / Occlusion (12 pos + 12 neg each)
    for kind in ("blur", "exposure", "occlusion"):
        tp = fp = fn = 0
        rule_name = {"blur": "visual_blur", "exposure": "visual_exposure", "occlusion": "visual_occlusion_or_flash"}[kind]
        for i in range(12):
            if kind == "blur":
                seq = [(f * 10, _make_textured_frame(600 + i * 20 + f, blur=True)) for f in range(12)]
            elif kind == "exposure":
                seq = [(f * 10, _make_textured_frame(700 + i * 20 + f, over=True)) for f in range(12)]
            else:
                seq = [(f * 10, _make_textured_frame(800 + i * 20 + f, occlude=(f == 5))) for f in range(12)]
            r = evaluate_visual_sequence(seq, camera_name="cam", fps=30.0)
            if any(it["rule"] == rule_name for it in r["issues"]):
                tp += 1
            else:
                fn += 1
        for i in range(12):
            seq = [(f * 10, _make_textured_frame(900 + i * 20 + f)) for f in range(12)]
            r = evaluate_visual_sequence(seq, camera_name="cam", fps=30.0)
            if any(it["rule"] == rule_name for it in r["issues"]):
                fp += 1
        results[rule_name] = _f1(tp, fp, fn)

    # 5. Geometry-Safe Smoothness Improvement (SPARC + accel RMS before/after)
    sparc_before, sparc_after = [], []
    for i in range(10):
        base = _make_traj(1100 + i, n=120, dims=4)
        noisy = base + 0.09 * np.sin(np.arange(120)[:, None] * 2.6)
        sm = apply_geometry_safe_smooth(noisy, window=5, polyorder=2)
        sb = compute_sparc_and_ldj(noisy, 30.0)["sparc_score"]
        sa = compute_sparc_and_ldj(sm, 30.0)["sparc_score"]
        if sb is not None and sa is not None:
            sparc_before.append(sb)
            sparc_after.append(sa)
    results["geometry_smooth_sparc_gain"] = {
        "sparc_before_avg": round(float(np.mean(sparc_before)), 3),
        "sparc_after_avg": round(float(np.mean(sparc_after)), 3),
        "improvement": round(float(np.mean(sparc_after) - np.mean(sparc_before)), 3),
    }

    # 6. Multi-modal Action Conflict & Workspace Coverage sanity
    t = np.linspace(0.0, 1.0, 40)
    s_a = np.column_stack([t, np.zeros_like(t), np.zeros_like(t)])
    s_b = np.column_stack([-t, np.zeros_like(t), np.zeros_like(t)])
    eps = [{"episode_index": 0, "task": "pick"}, {"episode_index": 1, "task": "pick"}]
    eff_c = {0: (s_a, np.vstack([s_a[1:], s_a[-1:]])), 1: (s_b, np.vstack([s_b[1:], s_b[-1:]]))}
    conf_pos = compute_action_conflicts(eps, eff_c, {}, {}, ["eef_x", "eef_y", "eef_z"])
    eff_clean = {0: (s_a, np.vstack([s_a[1:], s_a[-1:]])), 1: (s_a + np.array([0.0, 0.5, 0.0]), np.vstack([s_a[1:], s_a[-1:]]) + np.array([0.0, 0.5, 0.0]))}
    conf_neg = compute_action_conflicts(eps, eff_clean, {}, {}, ["eef_x", "eef_y", "eef_z"])
    cov = compute_workspace_coverage(eps, eff_c, {}, ["eef_x", "eef_y", "eef_z"])
    results["dataset_toxicity"] = {
        "conflict_pos_flagged": conf_pos["flagged"],
        "conflict_neg_flagged": conf_neg["flagged"],
        "workspace_coverage_pct": cov["grid_coverage_pct"],
    }
    return results


def run_real_datasets_audit() -> list[dict[str, Any]]:
    mgr = StudioManager()
    rows: list[dict[str, Any]] = []
    targets: list[tuple[str, dict[str, Any]]] = [("bundled_so101_demo", {"kind": "demo"})]
    oss_root = Path(r"C:\Users\EDY\Downloads\oss_test_samples")
    if oss_root.is_dir():
        disc = discover_datasets(str(oss_root))
        for item in disc["items"]:
            targets.append((item["name"], {"kind": "local", "path": item["path"]}))

    for name, open_kwargs in targets:
        t0 = time.perf_counter()
        try:
            sess = mgr.open_dataset(start_deep_scan=True, **open_kwargs)
        except Exception as exc:
            rows.append({"dataset": name, "error": str(exc)})
            continue
        deadline = time.perf_counter() + 25.0
        while sess.deep_scan_status == "running" and time.perf_counter() < deadline:
            time.sleep(0.05)
        snap = sess.snapshot()
        ins = sess.insights()
        rule_hits: dict[str, int] = {}
        for ep in snap["episodes"]:
            for r in {iss["rule"] for iss in ep["issues"]}:
                rule_hits[r] = rule_hits.get(r, 0) + 1
        rows.append({
            "dataset": name,
            "format": snap["format_version"],
            "episodes": len(snap["episodes"]),
            "avg_score": snap["summary"]["avg_score_before"],
            "diversity_score": ins["diversity_score"],
            "conflict_pairs": ins["action_conflicts"]["conflict_pair_count"],
            "coverage_pct": ins["workspace_coverage"]["grid_coverage_pct"],
            "v22_rule_hits": {
                k: v for k, v in rule_hits.items()
                if k in {
                    "state_action_lag", "action_tracking_stall", "joint_limit_saturation",
                    "visual_blur", "visual_exposure", "visual_occlusion_or_flash",
                }
            },
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        })
    return rows


if __name__ == "__main__":
    payload = {
        "synthetic_accuracy": run_synthetic_benchmark(),
        "real_datasets_audit": run_real_datasets_audit(),
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
