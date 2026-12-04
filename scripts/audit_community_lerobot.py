"""Reproducible quality-gate audit against pinned community LeRobot v3.0 datasets."""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import platform
import sys
import time

import requests

from robodata.config import APP_VERSION, PROJECT_ROOT
from robodata.quality import run_batch

DATASETS = [
    {
        "slug": "lemon_so101_task001",
        "repo_id": "Lemon139143/so101-task001",
        "revision": "843caf43b13830dc1acd333cae44acceb77671cf",
    },
    {
        "slug": "geonmin_rebot_5shot",
        "repo_id": "geonmin-kim/rebot-5shot-train-noaruco",
        "revision": "90e6e8b7856984d9f6979de60702a314e1b473c8",
    },
    {
        "slug": "arnav_apple_day2",
        "repo_id": "ArnavG07/Apple_Day2_2_20261204_111445",
        "revision": "234d5ddd8a698aa0f0fb53a2ca94e7d5f92978de",
    },
    {
        "slug": "taptic_eval_haptic",
        "repo_id": "TAPTIC/eval_cardv2_haptic_base_20261204_pinch",
        "revision": "983af9eb21c4b9f0ef68fa38ea95a2110a2ff43e",
    },
    {
        "slug": "nohaptic_eval_nohaptic",
        "repo_id": "NOHAPTIC/eval_cardv2_nohaptic_base_20261204_pinch",
        "revision": "8197bce1e2c6e82f795cb5f05aefb9a7e800d970",
    },
    {
        "slug": "hrishikesh_apple_v4_n",
        "repo_id": "Hrishikesh332/apple_v4_n_hand_20261204_102451",
        "revision": "083522782add18810b0d8bb6065e24db0286e52c",
    },
]


def _list_files(endpoint: str, repo_id: str, revision: str) -> list[dict]:
    url = f"{endpoint.rstrip('/')}/api/datasets/{repo_id}/tree/{revision}?recursive=true"
    response = requests.get(url, timeout=30)
    response.raise_for_status()
    return [item for item in response.json() if item.get("type") == "file"]


def _download_dataset(endpoint: str, repo_id: str, revision: str, dest: Path) -> int:
    files = _list_files(endpoint, repo_id, revision)
    total_bytes = 0
    for entry in files:
        rel = entry["path"]
        if rel == ".gitattributes":
            continue
        expected_size = int(entry.get("size") or 0)
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_file() and (expected_size == 0 or target.stat().st_size == expected_size):
            total_bytes += target.stat().st_size
            continue
        url = f"{endpoint.rstrip('/')}/datasets/{repo_id}/resolve/{revision}/{rel}"
        last_exc: Exception | None = None
        for attempt in range(4):
            try:
                with requests.get(url, stream=True, timeout=120) as stream:
                    stream.raise_for_status()
                    tmp = target.with_suffix(target.suffix + ".part")
                    with tmp.open("wb") as handle:
                        for chunk in stream.iter_content(chunk_size=1024 * 1024):
                            if chunk:
                                handle.write(chunk)
                    tmp.replace(target)
                last_exc = None
                break
            except requests.RequestException as exc:
                last_exc = exc
                time.sleep(1.5 * (attempt + 1))
        if last_exc is not None:
            raise last_exc
        total_bytes += target.stat().st_size
    return total_bytes


def _summarize_report(report: dict, elapsed: float) -> dict:
    summary = report["summary"]
    episodes = report["episodes"]
    rule_counts = Counter(
        issue["rule"] for issue in report["issues"] if issue.get("category") != "not_checked"
    )
    load_failures = sum(1 for ep in episodes if ep.get("status") == "load_failed")
    incomplete = sum(1 for ep in episodes if ep.get("status") == "incomplete")
    issue_eps = sum(1 for ep in episodes if ep.get("status") == "issues")
    rows = int(summary["row_count"])
    ep_count = int(summary["episode_count"])
    samples = []
    for issue in report["issues"]:
        if issue.get("category") == "not_checked":
            continue
        samples.append({
            "episode_index": issue.get("episode_index"),
            "row_index": issue.get("row_index"),
            "frame_index": issue.get("frame_index"),
            "rule": issue.get("rule"),
            "category": issue.get("category"),
            "message": issue.get("message"),
            "evidence": issue.get("evidence"),
        })
        if len(samples) >= 12:
            break
    return {
        "elapsed_seconds": round(elapsed, 3),
        "runtime_seconds": report.get("runtime_seconds"),
        "episodes": ep_count,
        "frames": rows,
        "frames_per_sec": round(rows / elapsed, 1) if elapsed > 0 else None,
        "passed_episodes": int(summary["passed_episode_count"]),
        "issue_episodes": issue_eps,
        "incomplete_episodes": incomplete,
        "load_failed_episodes": load_failures,
        "data_issue_count": int(summary["data_issue_count"]),
        "load_failure_count": int(summary["load_failure_count"]),
        "not_checked_count": int(summary["not_checked_count"]),
        "coverage_performed": int(summary["coverage_performed"]),
        "coverage_total": int(summary["coverage_total"]),
        "rules_fired": dict(sorted(rule_counts.items())),
        "sample_issues": samples,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit pinned community HuggingFace LeRobot v3.0 datasets.")
    parser.add_argument("--work-dir", type=Path, default=PROJECT_ROOT / "work" / "community-audit")
    parser.add_argument("--endpoint", default="https://huggingface.co")
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)

    work_dir = args.work_dir.resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    output_path = args.output or (work_dir / "summary.json")

    results: list[dict] = []
    for item in DATASETS:
        dest = work_dir / item["slug"]
        print(f"==> Fetching {item['repo_id']}@{item['revision'][:8]} -> {dest}", flush=True)
        record: dict = {
            "repo_id": item["repo_id"],
            "revision": item["revision"],
        }
        try:
            total_bytes = _download_dataset(args.endpoint, item["repo_id"], item["revision"], dest)
            info = json.loads((dest / "meta" / "info.json").read_text(encoding="utf-8"))
            cameras = [
                key
                for key, feat in (info.get("features") or {}).items()
                if isinstance(feat, dict) and feat.get("dtype") == "video"
            ]
            record.update({
                "size_bytes": total_bytes,
                "size_mb": round(total_bytes / (1024 * 1024), 2),
                "robot_type": info.get("robot_type"),
                "fps": info.get("fps"),
                "cameras": cameras,
            })
            t0 = time.perf_counter()
            tab_report = run_batch(dest, check_video=False)
            tab_summary = _summarize_report(tab_report, time.perf_counter() - t0)

            t1 = time.perf_counter()
            full_report = run_batch(dest, check_video=True)
            full_summary = _summarize_report(full_report, time.perf_counter() - t1)

            record["tabular"] = tab_summary
            record["full_video"] = full_summary
            print(
                f"    {item['repo_id']} ({info.get('robot_type')}): {full_summary['episodes']} eps / "
                f"{full_summary['frames']} frames | full={full_summary['elapsed_seconds']}s | "
                f"passed={full_summary['passed_episodes']}/{full_summary['episodes']} | "
                f"rules={full_summary['rules_fired']}",
                flush=True,
            )
        except Exception as exc:
            record["error"] = f"{type(exc).__name__}: {exc}"
            print(f"    ERROR {item['repo_id']}: {record['error']}", flush=True)
        results.append(record)

    payload = {
        "audited_at_utc": datetime.now(timezone.utc).isoformat(),
        "app_version": APP_VERSION,
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "datasets": results,
    }
    output_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nSaved summary -> {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
