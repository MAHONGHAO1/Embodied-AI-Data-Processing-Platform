"""Tests for v0.19.0 HuggingFace direct check (--hf-repo), --version, and physical signal rules."""

from __future__ import annotations

import io
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from robodata import cli, hf_hub, quality
from robodata.config import APP_VERSION, RULE_VERSION
from robodata.models import Episode


def _make_episode(
    tmp_path: Path,
    state_rows: list[np.ndarray],
    action_rows: list[np.ndarray],
) -> Episode:
    rows = len(state_rows)
    table = pd.DataFrame({
        "episode_index": [0] * rows,
        "frame_index": list(range(rows)),
        "timestamp": np.arange(rows, dtype=float) / 30.0,
        "observation.state": state_rows,
        "action": action_rows,
    })
    dim = len(state_rows[0])
    return Episode(
        episode_index=0,
        table=table,
        metadata={"info": {"features": {
            "observation.state": {"shape": [dim]},
            "action": {"shape": [dim]},
        }}},
        video_path=tmp_path / "ep0.mp4",
        data_path=tmp_path / "ep0.parquet",
        field_names=[f"j{i}" for i in range(dim)],
        fps=30.0,
        source={"source_kind": "injected_test"},
        expected_length=rows,
    )


def test_cli_version_flag(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["--version"])
    assert exc.value.code == 0
    out = capsys.readouterr().out.strip()
    assert f"robodata {APP_VERSION}" in out
    assert f"rules {RULE_VERSION}" in out


def test_signal_non_static_catches_frozen_trajectory(tmp_path: Path) -> None:
    frozen = [np.array([0.2, -0.4, 0.1], dtype=float) for _ in range(10)]
    moving = [np.array([0.2 + 0.03 * i, -0.4, 0.1], dtype=float) for i in range(10)]

    ep_bad = _make_episode(tmp_path, frozen, moving)
    res_bad = quality.run_checks(ep_bad, check_video=False)
    fired_bad = [item["rule"] for item in res_bad["issues"] if item["category"] == "data_issue"]
    assert "signal_non_static" in fired_bad

    ep_good = _make_episode(tmp_path, moving, moving)
    res_good = quality.run_checks(ep_good, check_video=False)
    fired_good = [item["rule"] for item in res_good["issues"] if item["category"] == "data_issue"]
    assert fired_good == []


def test_signal_step_spike_distinguishes_binary_step_from_impulse_glitch(tmp_path: Path) -> None:
    # Binary suction/gripper step 0 -> 1 stays at 1: must NOT be flagged as an impulse spike.
    binary_step = [
        np.array([0.1 * i, 0.0 if i < 5 else 1.0], dtype=float)
        for i in range(10)
    ]
    actions = [np.array([0.1 * i, 0.5], dtype=float) for i in range(10)]
    ep_step = _make_episode(tmp_path, binary_step, actions)
    res_step = quality.run_checks(ep_step, check_video=False)
    assert [i["rule"] for i in res_step["issues"] if i["category"] == "data_issue"] == []

    # Single-frame glitch [0.3, 0.4, 15.0, 0.6, 0.7] snaps back on next frame: MUST fire.
    glitched = [np.array([0.1 * i, 0.2 * i], dtype=float) for i in range(10)]
    glitched[4] = np.array([15.0, 0.8], dtype=float)
    ep_glitch = _make_episode(tmp_path, glitched, actions)
    res_glitch = quality.run_checks(ep_glitch, check_video=False)
    spikes = [i for i in res_glitch["issues"] if i["rule"] == "signal_step_spike"]
    assert len(spikes) == 1
    assert spikes[0]["row_index"] == 4
    assert spikes[0]["evidence"]["field_name"] == "j0"

    # Explicit max_step_delta cap also catches monotonic oversize jumps.
    res_cap = quality.run_checks(ep_step, params={"max_step_delta": 0.5}, check_video=False)
    cap_hits = [i for i in res_cap["issues"] if i["rule"] == "signal_step_spike"]
    assert len(cap_hits) == 1
    assert cap_hits[0]["row_index"] == 5


def test_hf_hub_rejects_invalid_repo_and_fetches_selected_shards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(ValueError, match="repo_id"):
        hf_hub.fetch_hf_dataset("../bad/repo", cache_dir=tmp_path)

    # Build a minimal 2-episode LeRobot v3.0 dataset payload in memory.
    info_bytes = json.dumps({
        "codebase_version": "v3.0",
        "robot_type": "so101",
        "fps": 30.0,
        "features": {
            "observation.state": {"dtype": "float32", "shape": [2], "names": ["j0", "j1"]},
            "action": {"dtype": "float32", "shape": [2], "names": ["j0", "j1"]},
            "observation.images.top": {"dtype": "video", "shape": [32, 32, 3]},
        },
        "data_path": "data/chunk-{chunk_index:03d}/file-{file_index:03d}.parquet",
        "video_path": "videos/{video_key}/chunk-{chunk_index:03d}/file-{file_index:03d}.mp4",
    }).encode("utf-8")

    ep_meta_buf = io.BytesIO()
    pd.DataFrame([
        {
            "episode_index": 0, "length": 8, "task_index": 0, "tasks": ["pick"],
            "dataset_from_index": 0, "dataset_to_index": 8,
            "data/chunk_index": 0, "data/file_index": 0,
            "videos/observation.images.top/chunk_index": 0,
            "videos/observation.images.top/file_index": 0,
            "videos/observation.images.top/from_timestamp": 0.0,
            "videos/observation.images.top/to_timestamp": 8 / 30.0,
        },
        {
            "episode_index": 1, "length": 8, "task_index": 0, "tasks": ["pick"],
            "dataset_from_index": 8, "dataset_to_index": 16,
            "data/chunk_index": 0, "data/file_index": 1,
            "videos/observation.images.top/chunk_index": 0,
            "videos/observation.images.top/file_index": 1,
            "videos/observation.images.top/from_timestamp": 0.0,
            "videos/observation.images.top/to_timestamp": 8 / 30.0,
        },
    ]).to_parquet(ep_meta_buf, index=False)

    tasks_buf = io.BytesIO()
    pd.DataFrame({"task_index": [0]}, index=pd.Index(["pick"], name="task")).to_parquet(tasks_buf)

    data0_buf = io.BytesIO()
    pd.DataFrame({
        "index": list(range(8)),
        "episode_index": [0] * 8,
        "frame_index": list(range(8)),
        "timestamp": [i / 30.0 for i in range(8)],
        "task_index": [0] * 8,
        "observation.state": [[0.1 * i, 0.2 * i] for i in range(8)],
        "action": [[0.1 * i + 0.05, 0.2 * i + 0.05] for i in range(8)],
    }).to_parquet(data0_buf, index=False)

    blobs = {
        "meta/info.json": info_bytes,
        "meta/episodes/chunk-000/file-000.parquet": ep_meta_buf.getvalue(),
        "meta/tasks.parquet": tasks_buf.getvalue(),
        "data/chunk-000/file-000.parquet": data0_buf.getvalue(),
        "data/chunk-000/file-001.parquet": data0_buf.getvalue(),
        "videos/observation.images.top/chunk-000/file-000.mp4": b"unused-in-skip-video",
        "videos/observation.images.top/chunk-000/file-001.mp4": b"unused-in-skip-video",
    }
    requested_urls: list[str] = []
    sha = "a" * 40

    class FakeResponse:
        def __init__(self, payload=None, content: bytes = b"") -> None:
            self._payload = payload
            self._content = content

        def raise_for_status(self) -> None:
            return None

        def json(self):
            return self._payload

        def iter_content(self, chunk_size: int = 1024):
            yield self._content

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    class FakeSession:
        headers: dict[str, str] = {}
        proxies: dict[str, str] = {}

        def get(self, url: str, timeout: int = 30, stream: bool = False):
            requested_urls.append(url)
            if url.endswith("/api/datasets/owner/demo"):
                return FakeResponse({"sha": sha, "cardData": {"license": "apache-2.0"}})
            if f"/tree/{sha}" in url:
                tree = [{"type": "file", "path": k, "size": len(v)} for k, v in blobs.items()]
                return FakeResponse(tree)
            for rel, raw in blobs.items():
                if url.endswith(f"/resolve/{sha}/{rel}"):
                    return FakeResponse(content=raw)
            raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr(hf_hub, "_session", lambda proxy=None: FakeSession())

    fetched = hf_hub.fetch_hf_dataset(
        "owner/demo",
        cache_dir=tmp_path / "cache",
        max_episodes=1,
        skip_video=True,
    )
    assert fetched["episode_indices"] == [0]
    assert fetched["revision"] == sha
    # Episode 1 shard and MP4 files must NOT have been downloaded!
    assert not any("file-001.parquet" in u for u in requested_urls)
    assert not any(".mp4" in u for u in requested_urls)

    # End-to-end CLI check with --hf-repo + --skip-video (incomplete -> exit 0 without --fail-on-incomplete).
    code = cli.main([
        "check",
        "--hf-repo", "owner/demo",
        "--cache-dir", str(tmp_path / "cache"),
        "--max-episodes", "1",
        "--skip-video",
        "--output", str(tmp_path / "out"),
        "--runs-root", str(tmp_path / "runs"),
    ])
    assert code == 0
