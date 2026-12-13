"""LeRobot feature schema builder and QUALITY_REPORT JSON/Markdown writer."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

from ..config import APP_VERSION, RULE_VERSION
from ..contract import CONTRACT_VERSION, VERDICT_DELIVERABLE, digest_of


def build_lerobot_v3_features(
    *,
    src_features: dict[str, Any],
    first_ep_meta: dict[str, Any],
    cameras: list[str],
    effective_mode: str,
    phys_dims: dict[str, tuple[int, int]],
    export_fps: float,
    state_dim: int,
    action_dim: int,
    video_info_key: str = "info",
) -> dict[str, Any]:
    """Construct canonical LeRobot v3.0 meta/info.json features mapping."""
    new_features: dict[str, Any] = {
        "observation.state": {
            "dtype": "float32", "shape": [state_dim],
            **({"names": src_features["observation.state"]["names"]}
               if isinstance(src_features.get("observation.state"), dict) and src_features["observation.state"].get("names")
               else {}),
        },
        "action": {
            "dtype": "float32", "shape": [action_dim],
            **({"names": src_features["action"]["names"]}
               if isinstance(src_features.get("action"), dict) and src_features["action"].get("names")
               else {}),
        },
        "timestamp": {"dtype": "float32", "shape": [1]},
        "frame_index": {"dtype": "int64", "shape": [1]},
        "episode_index": {"dtype": "int64", "shape": [1]},
        "index": {"dtype": "int64", "shape": [1]},
        "task_index": {"dtype": "int64", "shape": [1]},
    }
    for cam in cameras:
        src_cam_feat = src_features.get(cam) or {}
        cam_info = (first_ep_meta.get("camera_meta") or {}).get(cam) or {}
        if effective_mode == "physical" and cam in phys_dims:
            w, h = phys_dims[cam]
            shape, codec_name = [h, w, 3], "h264"
        else:
            src_shape = src_cam_feat.get("shape")
            if isinstance(src_shape, list) and len(src_shape) >= 2:
                shape = list(src_shape)
            elif cam_info.get("width") and cam_info.get("height"):
                shape = [int(cam_info["height"]), int(cam_info["width"]), 3]
            else:
                shape = [240, 320, 3]
            vinfo = src_cam_feat.get("video_info") or src_cam_feat.get("info") or {}
            codec_name = str(cam_info.get("codec") or vinfo.get("video.codec") or "h264")
        new_features[cam] = {
            "dtype": "video", "shape": shape, "names": ["height", "width", "channels"],
            video_info_key: {
                "video.fps": export_fps, "video.codec": codec_name,
                "video.height": int(shape[0]), "video.width": int(shape[1]),
                "video.pix_fmt": "yuv420p", "video.is_depth_map": False, "has_audio": False,
            },
        }
    return new_features


def write_export_quality_reports(
    target: Path,
    *,
    effective_mode: str,
    subtask_mode: str,
    accel_summary: dict[str, Any],
    min_frames: int,
    skipped_short: list[str],
    splits: dict[str, str],
    link_modes: set[str],
    elapsed_ms: float,
    stats_warnings: list[dict[str, Any]],
    ts_verify: dict[str, Any],
    summary: dict[str, Any],
    recipe: dict[str, Any],
    exported_episodes: int,
    global_frame: int,
    tasks_count: int,
) -> None:
    """Write QUALITY_REPORT.json and QUALITY_REPORT.md for a completed LeRobot export."""
    frames_before = int(summary.get("frames_before") or 0)
    actual_removed_frames = max(0, frames_before - int(global_frame))
    actual_savings_pct = round(actual_removed_frames * 100.0 / frames_before, 1) if frames_before > 0 else 0.0
    report_payload: dict[str, Any] = {
        "schema_version": "1.0",
        "contract_version": CONTRACT_VERSION,
        "app_version": APP_VERSION,
        "rule_version": RULE_VERSION,
        "verdict": VERDICT_DELIVERABLE,
        "generator": f"robodata-studio {APP_VERSION} (rules {RULE_VERSION})",
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "export_mode": effective_mode,
        "subtask_mode": subtask_mode,
        "acceleration": accel_summary,
        "min_frames": min_frames,
        "skipped_short": skipped_short,
        "splits": splits,
        "video_link_modes": sorted(link_modes),
        "elapsed_ms": elapsed_ms,
        "stats_warnings": stats_warnings,
        "timestamp_verification": ts_verify,
        "before_after": summary,
        "actual_removed_frames": actual_removed_frames,
        "actual_frame_savings_pct": actual_savings_pct,
        "recipe": recipe,
    }
    report_payload["contract_digest"] = digest_of(report_payload)
    (target / "QUALITY_REPORT.json").write_text(json.dumps(report_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    md_lines = [
        "# RoboData Studio 清洗导出报告",
        "",
        f"- **导出模式**：`{effective_mode}` / 子任务模式 `{subtask_mode}` / 加速引擎 `{accel_summary['label_zh']}`（耗时 `{elapsed_ms} ms`）",
        f"- **轨迹数量**：`{summary['episodes_before']}` → **`{exported_episodes}`**（剔除 `{summary['dropped_count']}` 条坏片，跳过过短 `{len(skipped_short)}` 条）",
        f"- **总帧数**：`{frames_before}` → **`{global_frame}`**（裁剪 `{summary['trimmed_episodes']}` 条轨迹，净省 `{actual_removed_frames}` 帧 / `{actual_savings_pct}%`；几何修复 `{summary['repaired_spike_count']}` 处飞点，控制滞后对齐 `{summary.get('lag_aligned_episodes', 0)}` 条，几何保真平滑 `{summary.get('smoothed_episodes', 0)}` 条）",
        f"- **任务指令**：重标 `{summary['relabeled_episodes']}` 条 · 切分子任务 `{summary['segmented_episodes']}` 条（输出 `{tasks_count}` 个任务指令）",
        f"- **数据集切分**：`{json.dumps(splits, ensure_ascii=False)}`",
        f"- **meta/stats.json 重算**：已生成（含 `q01/q99`；零方差预警 `{len(stats_warnings)}` 项）",
        f"- **视频时间戳容差自检**：`{'SKIPPED' if ts_verify.get('skipped_format') else ('PASS' if ts_verify['ok'] else 'WARN')}`（校验 `{ts_verify['checked_segments']}` 段，最大漂移 `{ts_verify['max_duration_drift_s']} s`）",
        "",
    ]
    (target / "QUALITY_REPORT.md").write_text("\n".join(md_lines), encoding="utf-8")
