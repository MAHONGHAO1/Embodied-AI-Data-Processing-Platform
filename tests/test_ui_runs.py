"""Focused unit tests for robodata.ui_runs persisted run helpers."""

from __future__ import annotations

import json

import pytest

from robodata import ui_runs


def test_filter_events_and_jsonl() -> None:
    events = [
        {"episode_index": 0, "node_id": "video_decode", "level": "info", "message": "ok"},
        {"episode_index": 0, "node_id": "video_decode", "level": "error", "message": "bad frame"},
        {"episode_index": 1, "node_id": "parquet_check", "level": "error", "message": "nan"},
    ]
    filtered = ui_runs.filter_events(events, episode=0, node="video_decode", level="ERROR")
    assert len(filtered) == 1
    assert filtered[0]["message"] == "bad frame"

    lines = ui_runs.events_jsonl(filtered).splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["episode_index"] == 0


def test_available_runs_and_load_report(tmp_path, monkeypatch) -> None:
    runs_dir = tmp_path / "runs"
    run_dir = runs_dir / "20261204T000001_abc123"
    run_dir.mkdir(parents=True)
    report_path = run_dir / "report.json"
    report_path.write_text(json.dumps({"summary": {"data_issue_count": 0}}), encoding="utf-8")
    state = {
        "run_id": "20261204T000001_abc123",
        "status": "completed",
        "started_at": "2026-12-04T00:00:01+00:00",
        "request": {"kind": "quality"},
        "nodes": [],
        "report_path": "report.json",
    }
    (run_dir / "state.json").write_text(json.dumps(state), encoding="utf-8")
    (run_dir / "events.jsonl").write_text("", encoding="utf-8")
    (run_dir / "worker.log").write_text("done\n", encoding="utf-8")

    monkeypatch.setenv("ROBODATA_RUNS_ROOT", str(runs_dir))

    runs = ui_runs.available_runs()
    assert [item["run_id"] for item in runs] == ["20261204T000001_abc123"]

    loaded = ui_runs.load_run("20261204T000001_abc123")
    assert loaded["status"] == "completed"
    assert ui_runs.load_report(loaded) == {"summary": {"data_issue_count": 0}}
    assert [p.name for p in ui_runs.process_logs(loaded)] == ["worker.log"]


def test_process_logs_rejects_path_traversal(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("ROBODATA_RUNS_ROOT", str(tmp_path / "runs"))
    with pytest.raises(ValueError, match="运行编号无效"):
        ui_runs.process_logs({"run_id": "../escape"})
