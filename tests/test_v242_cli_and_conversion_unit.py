"""OS-agnostic unit tests for CLI handlers and conversion registry/state helpers (no external venv required)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from robodata import cli_handlers, conversion
from robodata.cli import main as cli_main
from robodata.dataset import dataset_fingerprint
from robodata.runtime import _node, utc_now
from robodata.studio.demo_data import ensure_studio_demo


def test_conversion_registry_and_step_state_transitions(tmp_path: Path) -> None:
    """Covers `list_exports`, `latest_export`, `_finalize_failed`, `_step_failed`, and `_read_step` in pure Python."""
    out_root = tmp_path / "exports"
    run_dir = out_root / "run_001"
    staging = run_dir / "staging"
    staging.mkdir(parents=True)
    (staging / "sample.parquet").write_bytes(b"PAR1")
    fp = dataset_fingerprint(staging)

    # 1. Untrusted marker pointing outside `<run>/staging` must be rejected
    bad_dir = out_root / "run_bad"
    bad_dir.mkdir(parents=True)
    (bad_dir / "available.json").write_text(
        json.dumps({"run_id": "run_bad", "status": "available", "output_path": str(tmp_path), "fingerprint": fp}),
        encoding="utf-8",
    )
    assert conversion.list_exports(out_root) == []
    assert conversion.latest_export(out_root) is None

    # 2. Valid verified staging marker is returned
    (run_dir / "available.json").write_text(
        json.dumps({"run_id": "run_001", "status": "available", "output_path": str(staging), "fingerprint": fp}),
        encoding="utf-8",
    )
    found = conversion.list_exports(out_root)
    assert len(found) == 1 and found[0]["run_id"] == "run_001"
    assert conversion.latest_export(out_root)["run_id"] == "run_001"

    # 3. Step state transitions (`_read_step` passed, invalid passed, diagnostic failure, and timeout)
    coord_dir = tmp_path / "coord_run"
    (coord_dir / "steps").mkdir(parents=True)

    def _fresh_state() -> dict[str, Any]:
        n1 = _node("file_validation")
        n2 = _node("hdf5_validation")
        return {"run_id": "r1", "status": "running", "started_at": utc_now(), "nodes": [n1, n2], "artifacts": {}}

    st_ok = _fresh_state()
    (coord_dir / "steps" / "file_validation.json").write_text(
        json.dumps({"stage": "file_validation", "status": "passed", "details": {"rows": 10}}),
        encoding="utf-8",
    )
    res_ok = conversion._read_step(coord_dir, st_ok, "file_validation", success=True)
    assert res_ok is not None and st_ok["nodes"][0]["evidence"] == {"rows": 10}

    # Exit 0 without valid passed JSON must fail safely
    st_bad_json = _fresh_state()
    (coord_dir / "steps" / "file_validation.json").write_text(json.dumps({"status": "unknown"}), encoding="utf-8")
    assert conversion._read_step(coord_dir, st_bad_json, "file_validation", success=False) is None
    st_bad_pass = _fresh_state()
    assert conversion._read_step(coord_dir, st_bad_pass, "file_validation", success=True) is None
    assert st_bad_pass["status"] == "failed"
    assert st_bad_pass["nodes"][1]["status"] == "skipped"

    # Diagnostic file failure & timeout failure
    st_diag = _fresh_state()
    (coord_dir / "diagnostic.json").write_text(
        json.dumps({"stage": "file_validation", "message_zh": "字段缺失", "file": "a.h5", "demo": "demo_0"}),
        encoding="utf-8",
    )
    assert conversion._read_step(coord_dir, st_diag, "file_validation", success=False) is None
    assert st_diag["nodes"][0]["input_path"] == "a.h5"

    st_to = _fresh_state()
    st_to["nodes"][0]["status"] = "timed_out"
    assert conversion._read_step(coord_dir, st_to, "file_validation", success=False) is None
    assert "超时" in st_to["message"]


def test_cli_handlers_pure_unit_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Covers `fetch-sample`, `convert`, `verify-export`, `show-run`, `merge`, `inspect`, and JUnit/SARIF `check`."""
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path / "home"))
    demo_dir = ensure_studio_demo()

    # 1. `inspect` & `check --format junit/sarif --emit-contract` on built-in demo dataset
    assert cli_main(["inspect", "--data-root", str(demo_dir), "--episode", "0"]) == 0
    out_ci = tmp_path / "ci_out"
    contract_dir = tmp_path / "contract_out"
    rc_junit = cli_main([
        "check", "--data-root", str(demo_dir), "--max-episodes", "2",
        "--skip-video", "--format", "junit", "--output", str(out_ci), "--emit-contract", str(contract_dir),
    ])
    assert rc_junit in {0, 3}
    assert (out_ci / "quality_junit.xml").is_file()
    assert (contract_dir / "QUALITY_REPORT.json").is_file()

    rc_sarif = cli_main([
        "check", "--data-root", str(demo_dir), "--max-episodes", "2",
        "--skip-video", "--format", "sarif", "--output", str(out_ci),
    ])
    assert rc_sarif in {0, 3}
    assert (out_ci / "quality_sarif.sarif").is_file()

    # 2. `fetch-sample` argument validation & mocked fetch/verify
    assert cli_main(["fetch-sample", "--source", "robomimic", "--verify-only"]) == 1
    assert cli_main(["fetch-sample", "--verify-upstream"]) == 1
    monkeypatch.setattr("robodata.source.verify_manifest", lambda *_a, **_kw: {"ok": True})
    monkeypatch.setattr("robodata.source.fetch_sample", lambda *_a, **_kw: {"episodes": [0]})
    assert cli_main(["fetch-sample", "--data-root", str(tmp_path / "s"), "--verify-only"]) == 0
    assert cli_main(["fetch-sample", "--data-root", str(tmp_path / "s"), "--episodes", "0-1"]) == 0

    # 3. `convert`, `verify-export`, and `show-run` with mocked runtime coordinator
    fake_h5 = tmp_path / "in.hdf5"
    fake_h5.write_bytes(b"HDF5")
    monkeypatch.setattr("robodata.runtime.start_run", lambda *_a, **_kw: "run-xyz")
    monkeypatch.setattr("robodata.runtime.wait_run", lambda *_a, **_kw: {"run_id": "run-xyz", "status": "completed"})
    monkeypatch.setattr("robodata.runtime.get_run", lambda *_a, **_kw: {"run_id": "run-xyz", "status": "completed"})
    monkeypatch.setattr("robodata.runtime.read_events", lambda *_a, **_kw: [{"event": "done"}])
    assert cli_main(["convert", "--input", str(fake_h5), "--output-root", str(tmp_path / "o")]) == 0
    assert cli_main(["verify-export", "--input", str(fake_h5), "--export", str(demo_dir)]) == 0
    assert cli_main(["show-run", "run-xyz"]) == 0
    assert cli_main(["show-run", "run-xyz", "--events"]) == 0

    # 4. `merge --probe-only` & full `merge` argument parsing
    monkeypatch.setattr("robodata.studio.merge.probe_merge_sources", lambda _s: {"can_merge": True})
    monkeypatch.setattr("robodata.studio.merge.merge_lerobot_datasets", lambda *_a, **_kw: {"episodes": 4})
    assert cli_main(["merge", str(demo_dir), str(demo_dir), "--probe-only"]) == 0
    assert cli_main([
        "merge", str(demo_dir), str(demo_dir), "-o", str(tmp_path / "merged"),
        "--camera-remap", "0:cam_a=cam_b", "--task-override", "1=Pick cube",
    ]) == 0
    assert callable(cli_handlers.cmd_merge)
