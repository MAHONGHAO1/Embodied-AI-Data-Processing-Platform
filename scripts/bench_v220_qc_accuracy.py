"""Reproducible v2.2.0 QC accuracy benchmark (controlled fault injection + real OSS false-positive audit)."""

from __future__ import annotations

import argparse
import json
import os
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


def _bench_control_and_limits() -> dict[str, Any]:
    out: dict[str, Any] = {}
    tp = fp = fn = lag_rescued = 0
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
    out["state_action_lag"] = {**_f1(tp, fp, fn), "lag_rescued": f"{lag_rescued}/{tp}"}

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
    out["action_tracking_stall"] = _f1(tp, fp, fn)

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
    out["joint_limit_saturation"] = _f1(tp, fp, fn)
    return out


def _make_visual_seq(kind: str, idx: int) -> list[tuple[int, np.ndarray]]:
    if kind == "blur":
        return [(f * 10, _make_textured_frame(600 + idx * 20 + f, blur=True)) for f in range(12)]
    if kind == "exposure":
        return [(f * 10, _make_textured_frame(700 + idx * 20 + f, over=True)) for f in range(12)]
    return [(f * 10, _make_textured_frame(800 + idx * 20 + f, occlude=(f == 5))) for f in range(12)]


def _bench_visual_and_smoothness() -> dict[str, Any]:
    out: dict[str, Any] = {}
    rule_map = {"blur": "visual_blur", "exposure": "visual_exposure", "occlusion": "visual_occlusion_or_flash"}
    for kind, rule_name in rule_map.items():
        tp = fp = fn = 0
        for i in range(12):
            r = evaluate_visual_sequence(_make_visual_seq(kind, i), camera_name="cam", fps=30.0)
            if any(it["rule"] == rule_name for it in r["issues"]):
                tp += 1
            else:
                fn += 1
        for i in range(12):
            clean_seq = [(f * 10, _make_textured_frame(900 + i * 20 + f)) for f in range(12)]
            r = evaluate_visual_sequence(clean_seq, camera_name="cam", fps=30.0)
            if any(it["rule"] == rule_name for it in r["issues"]):
                fp += 1
        out[rule_name] = _f1(tp, fp, fn)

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
    out["geometry_smooth_sparc_gain"] = {
        "sparc_before_avg": round(float(np.mean(sparc_before)), 3),
        "sparc_after_avg": round(float(np.mean(sparc_after)), 3),
        "improvement": round(float(np.mean(sparc_after) - np.mean(sparc_before)), 3),
    }
    return out


def run_synthetic_benchmark() -> dict[str, Any]:
    results: dict[str, Any] = {**_bench_control_and_limits(), **_bench_visual_and_smoothness()}
    t = np.linspace(0.0, 1.0, 40)
    s_a = np.column_stack([t, np.zeros_like(t), np.zeros_like(t)])
    s_b = np.column_stack([-t, np.zeros_like(t), np.zeros_like(t)])
    eps = [{"episode_index": 0, "task": "pick"}, {"episode_index": 1, "task": "pick"}]
    eff_c = {0: (s_a, np.vstack([s_a[1:], s_a[-1:]])), 1: (s_b, np.vstack([s_b[1:], s_b[-1:]]))}
    conf_pos = compute_action_conflicts(eps, eff_c, {}, {}, ["eef_x", "eef_y", "eef_z"])
    eff_clean = {
        0: (s_a, np.vstack([s_a[1:], s_a[-1:]])),
        1: (s_a + np.array([0.0, 0.5, 0.0]), np.vstack([s_a[1:], s_a[-1:]]) + np.array([0.0, 0.5, 0.0])),
    }
    conf_neg = compute_action_conflicts(eps, eff_clean, {}, {}, ["eef_x", "eef_y", "eef_z"])
    cov = compute_workspace_coverage(eps, eff_c, {}, ["eef_x", "eef_y", "eef_z"])
    results["dataset_toxicity"] = {
        "conflict_pos_flagged": conf_pos["flagged"],
        "conflict_neg_flagged": conf_neg["flagged"],
        "workspace_coverage_pct": cov["grid_coverage_pct"],
    }
    return results


def run_real_datasets_audit(real_datasets_dir: Path | None = None) -> list[dict[str, Any]]:
    mgr = StudioManager()
    rows: list[dict[str, Any]] = []
    targets: list[tuple[str, dict[str, Any]]] = [("bundled_so101_demo", {"kind": "demo"})]
    env_dir = os.environ.get("ROBODATA_BENCH_DATASETS_DIR", "").strip()
    oss_root = real_datasets_dir if real_datasets_dir is not None else (Path(env_dir).expanduser() if env_dir else None)
    if oss_root is not None and oss_root.is_dir():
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
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--real-datasets-dir",
        type=Path,
        default=None,
        help="Optional local corpus directory for real OSS dataset audit (or set ROBODATA_BENCH_DATASETS_DIR)",
    )
    cli_args = parser.parse_args()
    payload = {
        "synthetic_accuracy": run_synthetic_benchmark(),
        "real_datasets_audit": run_real_datasets_audit(cli_args.real_datasets_dir),
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
