"""Regression tests for v0.19.1 audit fixes (C1–C4, H1–H6)."""

from __future__ import annotations

import io
import json
from pathlib import Path
import re

import numpy as np
import pandas as pd
import pytest

from robodata import cli, config, dataset, doctor, hf_hub, quality, reports, runtime
from robodata.layout import Layout
from robodata.models import Episode


def test_c1_pypi_install_uses_writable_user_paths_and_skips_conversion_doctor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_site_pkg = tmp_path / "readonly_site_packages"
    fake_home = tmp_path / "user_home"
    fake_cwd = tmp_path / "caller_cwd"
    fake_cwd.mkdir(parents=True)

    monkeypatch.setattr(config, "PROJECT_ROOT", fake_site_pkg)
    monkeypatch.setattr(config, "IS_SOURCE_CHECKOUT", False)
    monkeypatch.delenv("ROBODATA_HOME", raising=False)
    monkeypatch.delenv("ROBODATA_RUNS_ROOT", raising=False)
    monkeypatch.delenv("ROBODATA_BUSINESS_ROOT", raising=False)
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("USERPROFILE", str(fake_home))
    monkeypatch.chdir(fake_cwd)

    expected_home = (fake_home / ".cache" / "robodata").resolve()
    layout = Layout.current()
    assert layout.home == expected_home
    assert layout.runs == expected_home / "runs"
    assert layout.business == expected_home / "business"
    assert layout.reports == (fake_cwd / "robodata-reports").resolve()
    assert runtime._root() == expected_home / "runs"
    assert runtime._worker_cwd() == expected_home
    assert not fake_site_pkg.exists()

    custom_home = tmp_path / "custom_robodata_home"
    monkeypatch.setenv("ROBODATA_HOME", str(custom_home))
    custom_layout = Layout.current()
    assert custom_layout.home == custom_home.resolve()
    assert custom_layout.reports == (custom_home / "reports").resolve()

    doc = doctor.run_doctor()
    assert doc["ok"] is True
    by_name = {item["name"]: item["status"] for item in doc["checks"]}
    assert by_name["version_chain"] == "skip"
    assert by_name["conversion_env"] == "skip"
    assert by_name["conversion_pin"] == "skip"
    assert by_name["work_dir"] == "pass"


def test_c2_h3_hf_hub_aloha_and_so100_pagination_url_encoding_and_manifest_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    aloha_sha = "b" * 40
    so100_sha = "c" * 40

    # 1. Build mock v3.0 lerobot/aloha_static_coffee (with non-pinned SHA, 2 episodes, "task" column).
    aloha_cams = [
        "observation.images.cam_high",
        "observation.images.cam_low",
        "observation.images.cam_left_wrist",
        "observation.images.cam_right_wrist",
    ]
    aloha_info = json.dumps({
        "codebase_version": "v3.0",
        "robot_type": "aloha",
        "fps": 50.0,
        "total_episodes": 2,
        "features": {
            "observation.state": {"dtype": "float32", "shape": [2], "names": ["j0", "j1"]},
            "action": {"dtype": "float32", "shape": [2], "names": ["j0", "j1"]},
            **{cam: {"dtype": "video", "shape": [32, 32, 3]} for cam in aloha_cams},
        },
        "data_path": "data/chunk-{chunk_index:03d}/file-{file_index:03d}.parquet",
        "video_path": "videos/{video_key}/chunk-{chunk_index:03d}/file-{file_index:03d}.mp4",
    }).encode("utf-8")

    ep_rows = []
    for ep_i in (0, 1):
        row = {
            "episode_index": ep_i, "length": 10, "task_index": 0,
            "dataset_from_index": ep_i * 10, "dataset_to_index": (ep_i + 1) * 10,
            "data/chunk_index": 0, "data/file_index": ep_i,
        }
        for cam in aloha_cams:
            row[f"videos/{cam}/chunk_index"] = 0
            row[f"videos/{cam}/file_index"] = ep_i
            row[f"videos/{cam}/from_timestamp"] = 0.0
            row[f"videos/{cam}/to_timestamp"] = 10 / 50.0
        ep_rows.append(row)
    aloha_ep_buf = io.BytesIO()
    pd.DataFrame(ep_rows).to_parquet(aloha_ep_buf, index=False)

    # Column-based tasks.parquet (RangeIndex 0, explicit "task" column)
    aloha_tasks_buf = io.BytesIO()
    pd.DataFrame({"task_index": [0], "task": ["make coffee"]}).to_parquet(aloha_tasks_buf, index=False)

    aloha_data0_buf = io.BytesIO()
    pd.DataFrame({
        "index": list(range(10)),
        "episode_index": [0] * 10,
        "frame_index": list(range(10)),
        "timestamp": [i / 50.0 for i in range(10)],
        "task_index": [0] * 10,
        "observation.state": [[0.1 * i, 0.2 * i] for i in range(10)],
        "action": [[0.1 * i + 0.02, 0.2 * i + 0.02] for i in range(10)],
    }).to_parquet(aloha_data0_buf, index=False)

    aloha_blobs = {
        "meta/info.json": aloha_info,
        "meta/episodes/chunk-000/file-000.parquet": aloha_ep_buf.getvalue(),
        "meta/tasks.parquet": aloha_tasks_buf.getvalue(),
        "data/chunk-000/file-000.parquet": aloha_data0_buf.getvalue(),
        "data/chunk-000/file-001.parquet": aloha_data0_buf.getvalue(),
    }

    # 2. Build mock v2.0 jmrog/so100_sweet_pick with multi-chunk episode 1005 (chunks_size=1000).
    so100_info = json.dumps({
        "codebase_version": "v2.0",
        "robot_type": "so100",
        "fps": 30.0,
        "chunks_size": 1000,
        "data_path": "data/chunk-{episode_chunk:03d}/episode_{episode_index:06d}.parquet",
        "video_path": "videos/chunk-{episode_chunk:03d}/{video_key}/episode_{episode_index:06d}.mp4",
        "features": {
            "observation.state": {"dtype": "float32", "shape": [2], "names": ["j0", "j1"]},
            "action": {"dtype": "float32", "shape": [2], "names": ["j0", "j1"]},
            "observation.images.laptop": {"dtype": "video", "shape": [32, 32, 3]},
        },
    }).encode("utf-8")
    so100_episodes = (
        json.dumps({"episode_index": 0, "tasks": ["pick"], "length": 10}) + "\n"
        + json.dumps({"episode_index": 1005, "tasks": ["pick"], "length": 10}) + "\n"
    ).encode("utf-8")
    so100_tasks = (json.dumps({"task_index": 0, "task": "pick"}) + "\n").encode("utf-8")

    def _v2_parquet(ep_idx: int) -> bytes:
        buf = io.BytesIO()
        pd.DataFrame({
            "episode_index": [ep_idx] * 10,
            "frame_index": list(range(10)),
            "timestamp": [i / 30.0 for i in range(10)],
            "observation.state": [[0.05 * i, 0.1 * i] for i in range(10)],
            "action": [[0.05 * i + 0.01, 0.1 * i + 0.01] for i in range(10)],
        }).to_parquet(buf, index=False)
        return buf.getvalue()

    so100_blobs = {
        "meta/info.json": so100_info,
        "meta/episodes.jsonl": so100_episodes,
        "meta/tasks.jsonl": so100_tasks,
        "meta/notes space.md": b"encoded rel test",
        "data/chunk-000/episode_000000.parquet": _v2_parquet(0),
        "data/chunk-001/episode_001005.parquet": _v2_parquet(1005),
    }

    seen_urls: list[str] = []

    class FakeResp:
        def __init__(self, payload=None, content: bytes = b"", next_url: str | None = None) -> None:
            self._payload = payload
            self._content = content
            self.links = {"next": {"url": next_url}} if next_url else {}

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
        def get(self, url: str, timeout: int = 30, stream: bool = False):
            seen_urls.append(url)
            if url.endswith("/api/datasets/lerobot/aloha_static_coffee/revision/refs%2Fpr%2F7"):
                return FakeResp({"sha": aloha_sha, "cardData": {"license": "mit"}})
            if url.endswith(f"/api/datasets/lerobot/aloha_static_coffee/tree/{aloha_sha}?recursive=true"):
                items = [{"type": "file", "path": k, "size": len(v)} for k, v in aloha_blobs.items()]
                next_u = f"https://huggingface.co/api/datasets/lerobot/aloha_static_coffee/tree/{aloha_sha}?cursor=p2"
                return FakeResp(items[:2], next_url=next_u)
            if url.endswith(f"/api/datasets/lerobot/aloha_static_coffee/tree/{aloha_sha}?cursor=p2"):
                items = [{"type": "file", "path": k, "size": len(v)} for k, v in aloha_blobs.items()]
                return FakeResp(items[2:])
            for rel, raw in aloha_blobs.items():
                if url.endswith(f"/datasets/lerobot/aloha_static_coffee/resolve/{aloha_sha}/{rel}"):
                    return FakeResp(content=raw)

            if url.endswith("/api/datasets/jmrog/so100_sweet_pick"):
                return FakeResp({"sha": so100_sha, "cardData": {"license": "apache-2.0"}})
            if url.endswith(f"/api/datasets/jmrog/so100_sweet_pick/tree/{so100_sha}?recursive=true"):
                items = [
                    {"type": "file", "path": k, "size": 0 if k == "meta/notes space.md" else len(v)}
                    for k, v in so100_blobs.items()
                ]
                return FakeResp(items)
            for rel, raw in so100_blobs.items():
                encoded_rel = rel.replace(" ", "%20")
                if url.endswith(f"/datasets/jmrog/so100_sweet_pick/resolve/{so100_sha}/{encoded_rel}"):
                    return FakeResp(content=raw)
            raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr(hf_hub, "_session", lambda proxy=None: FakeSession())

    # Check lerobot/aloha_static_coffee with --hf-revision refs/pr/7 --max-episodes 1 --skip-video
    out_aloha = tmp_path / "out_aloha"
    code_aloha = cli.main([
        "check",
        "--hf-repo", "lerobot/aloha_static_coffee",
        "--hf-revision", "refs/pr/7",
        "--cache-dir", str(tmp_path / "cache"),
        "--max-episodes", "1",
        "--skip-video",
        "--output", str(out_aloha),
        "--runs-root", str(tmp_path / "runs_aloha"),
    ])
    assert code_aloha == 0
    assert any("refs%2Fpr%2F7" in u for u in seen_urls)
    aloha_report = json.loads((out_aloha / "quality_report.json").read_text(encoding="utf-8"))
    assert aloha_report["source"]["integrity_status"] != "differs_from_manifest"
    assert all(f["status"] == "present" for f in aloha_report["source"]["input_files"])
    aloha_meta = dataset.load_metadata(tmp_path / "cache" / f"lerobot__aloha_static_coffee__{aloha_sha[:12]}")
    assert aloha_meta["tasks"][0]["task"] == "make coffee"

    # Pre-seed a stale 0-byte file for "meta/notes space.md" to verify expected_size == 0 re-downloads
    so100_cache = tmp_path / "cache" / f"jmrog__so100_sweet_pick__{so100_sha[:12]}"
    (so100_cache / "meta").mkdir(parents=True)
    (so100_cache / "meta" / "notes space.md").write_bytes(b"")

    out_so100 = tmp_path / "out_so100"
    code_so100 = cli.main([
        "check",
        "--hf-repo", "jmrog/so100_sweet_pick",
        "--cache-dir", str(tmp_path / "cache"),
        "--episodes", "0,1005",
        "--skip-video",
        "--output", str(out_so100),
        "--runs-root", str(tmp_path / "runs_so100"),
    ])
    assert code_so100 == 0
    assert (so100_cache / "meta" / "notes space.md").read_bytes() == b"encoded rel test"
    assert any("notes%20space.md" in u for u in seen_urls)
    assert any("chunk-001/episode_001005.parquet" in u for u in seen_urls)


def test_c3_verify_delivery_api_without_batch_id_returns_202(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from robodata import business, web

    called: dict[str, object] = {}

    def fake_verify_delivery(archive_path, **kwargs):
        called["archive_path"] = archive_path
        called["kwargs"] = kwargs
        return "20261206T000000_verifydemo"

    monkeypatch.setattr(business, "start_verify_delivery", fake_verify_delivery)
    client = TestClient(web.create_app())
    archive = tmp_path / "delivery.zip"
    archive.write_bytes(b"PK")
    response = client.post("/api/runs", json={"operation": "verify_delivery", "archive_path": str(archive)})
    assert response.status_code == 202, response.text
    assert response.json()["run_id"] == "20261206T000000_verifydemo"
    assert Path(str(called["archive_path"])).resolve() == archive.resolve()


def test_c4_cli_sarif_and_junit_write_into_output_dir_and_action_exports_report_dir(
    tmp_path: Path,
) -> None:
    fixture = Path(__file__).resolve().parents[1] / "fixtures" / "known-bad" / "frame-gap"
    out_sarif = tmp_path / "sarif_out"
    code = cli.main([
        "check",
        "--data-root", str(fixture),
        "--skip-video",
        "--format", "sarif",
        "--output", str(out_sarif),
        "--runs-root", str(tmp_path / "runs"),
    ])
    assert code == 3
    sarif_file = out_sarif / "quality_sarif.sarif"
    assert sarif_file.is_file()
    sarif_payload = json.loads(sarif_file.read_text(encoding="utf-8"))
    assert sarif_payload["version"] == "2.1.0"

    action_yml = (Path(__file__).resolve().parents[1] / "action.yml").read_text(encoding="utf-8")
    assert action_yml.index('echo "report-dir=$report_dir" >> "$GITHUB_OUTPUT"') < action_yml.index(
        'uv run --locked --no-dev robodata "${args[@]}"'
    )


def test_h1_h2_h6_multi_spike_2d_scalar_shapes_independent_static_and_evidence_labels(
    tmp_path: Path,
) -> None:
    # 1. H1: 20-frame episode with 3 single-frame spikes (including frames 4 & 6 separated by 2 frames).
    rows = 20
    states = [np.array([0.1 * i, 0.2 * i], dtype=float) for i in range(rows)]
    for spike_frame in (4, 6, 14):
        states[spike_frame] = np.array([15.0, 0.2 * spike_frame], dtype=float)
    actions = [np.array([0.1 * i, 0.2 * i], dtype=float) for i in range(rows)]
    ep_multi = Episode(
        episode_index=0,
        table=pd.DataFrame({
            "episode_index": [0] * rows,
            "frame_index": list(range(rows)),
            "timestamp": np.arange(rows, dtype=float) / 30.0,
            "observation.state": states,
            "action": actions,
        }),
        metadata={"info": {"features": {
            "observation.state": {"shape": [2]},
            "action": {"shape": [2]},
        }}},
        video_path=tmp_path / "ep0.mp4",
        data_path=tmp_path / "ep0.parquet",
        field_names=["j0", "j1"],
        fps=30.0,
        source={"source_kind": "injected_test"},
        expected_length=rows,
    )
    res_multi = quality.run_checks(ep_multi, check_video=False)
    spike_rows = sorted(i["row_index"] for i in res_multi["issues"] if i["rule"] == "signal_step_spike")
    assert spike_rows == [4, 6, 14]

    # 2. H2: 0-D scalar shape [], 2-D tensor shape [2, 3], empty shape [0], and NaN action + frozen state.
    ep_scalar = Episode(
        episode_index=0,
        table=pd.DataFrame({
            "episode_index": [0] * 10,
            "frame_index": list(range(10)),
            "timestamp": np.arange(10, dtype=float) / 30.0,
            "observation.state": [np.float64(0.5) for _ in range(10)],
            "action": [np.float64(float("nan")) for _ in range(10)],
        }),
        metadata={"info": {"features": {
            "observation.state": {"shape": []},
            "action": {"shape": []},
        }}},
        video_path=tmp_path / "ep_s.mp4",
        data_path=tmp_path / "ep_s.parquet",
        field_names=["grip"],
        fps=30.0,
        source={"source_kind": "injected_test"},
        expected_length=10,
    )
    res_scalar = quality.run_checks(ep_scalar, check_video=False)
    static_hits = [i for i in res_scalar["issues"] if i["rule"] == "signal_non_static"]
    assert len(static_hits) == 1
    assert static_hits[0]["evidence"]["field"] == "observation.state"

    # 2-D tensor [2, 3] stored as nested object array (as returned by pyarrow/pandas read_parquet)
    nested_2d = []
    for i in range(10):
        outer = np.empty(2, dtype=object)
        outer[0] = np.array([0.1 * i, 0.2 * i, 0.3 * i], dtype=np.float32)
        outer[1] = np.array([0.4 * i, 0.5 * i, 0.6 * i], dtype=np.float32)
        nested_2d.append(outer)
    ep_2d = Episode(
        episode_index=0,
        table=pd.DataFrame({
            "episode_index": [0] * 10,
            "frame_index": list(range(10)),
            "timestamp": np.arange(10, dtype=float) / 30.0,
            "observation.state": nested_2d,
            "action": nested_2d,
        }),
        metadata={"info": {"features": {
            "observation.state": {"shape": [2, 3]},
            "action": {"shape": [2, 3]},
        }}},
        video_path=tmp_path / "ep_2d.mp4",
        data_path=tmp_path / "ep_2d.parquet",
        field_names=["arm_l", "arm_r"],
        fps=30.0,
        source={"source_kind": "injected_test"},
        expected_length=10,
    )
    res_2d = quality.run_checks(ep_2d, params={"max_step_delta": 0.05}, check_video=False)
    cap_issues = [i for i in res_2d["issues"] if i["rule"] == "signal_step_spike"]
    assert cap_issues
    ev = cap_issues[0]["evidence"]
    assert "previous_value" in ev and "current_value" in ev
    display = reports.evidence_for_display(ev)
    assert "上一帧数值" in display and "上一条时间值" not in display
    assert "相邻帧步长" in display and "步长绝对上限" in display

    display_spike = reports.evidence_for_display(
        next(i["evidence"] for i in res_multi["issues"] if i["rule"] == "signal_step_spike")
    )
    assert {"通道索引", "通道名称", "局部窗口值", "单帧突跳幅度", "突跳倍率", "突跳幅度阈值", "突跳倍率阈值"} <= set(
        display_spike
    )


def test_h4_no_broken_relative_markdown_links() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    link_re = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
    excluded = {"node_modules", ".venv", "work", "data", ".pytest_cache"}
    broken: list[str] = []
    for md in sorted(repo_root.rglob("*.md")):
        if any(part in excluded for part in md.parts):
            continue
        for lineno, line in enumerate(md.read_text(encoding="utf-8").splitlines(), 1):
            for match in link_re.finditer(line):
                raw = match.group(1).strip().split()[0]
                if raw.startswith(("http://", "https://", "mailto:", "#")):
                    continue
                rel_target = raw.split("#", 1)[0]
                if rel_target and not (md.parent / rel_target).exists():
                    broken.append(f"{md.relative_to(repo_root).as_posix()}:{lineno} -> {raw}")
    assert broken == [], "Broken relative Markdown links:\n" + "\n".join(broken)
