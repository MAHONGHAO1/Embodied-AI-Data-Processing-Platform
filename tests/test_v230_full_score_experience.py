"""End-to-end acceptance tests for RoboData v2.3.0 Full-Score Sprint (Criteria 1-6)."""

from __future__ import annotations

import errno
from pathlib import Path
import shutil
import time

from fastapi.testclient import TestClient
import numpy as np
import pytest

from robodata.cli import main as cli_main
from robodata.studio.curation import compute_before_after_summary
from robodata.studio.custom_rules import (
    _resolve_channel_index,
    calibrate_cohort_servo_lag,
    evaluate_episode_custom_rules,
)
from robodata.studio.demo_data import ensure_studio_demo
from robodata.studio.engine import get_studio_manager
from robodata.studio.metrics import compute_quality_score, effective_episode_score_and_grade
from robodata.web import create_app

ROOT = Path(__file__).resolve().parents[1]


def _wait_deep_scan_done(client: TestClient, sid: str, timeout_s: float = 10.0) -> dict:
    deadline = time.time() + timeout_s
    snap = {}
    while time.time() < deadline:
        res = client.get(f"/api/studio/sessions/{sid}")
        assert res.status_code == 200
        snap = res.json()
        if snap["deep_scan"]["status"] == "completed":
            return snap
        time.sleep(0.05)
    return snap


def test_criterion1_demo_hardware_lag_no_false_yellow_and_reaches_100(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Criterion 1: Demo normal episodes show blue info (no score drop); initial avg >= 82, 100 after auto-clean."""
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path / "home"))
    app = create_app()
    with TestClient(app) as client:
        res = client.post("/api/studio/open", json={"kind": "demo"})
        assert res.status_code == 200
        sid = res.json()["session_id"]
        snap = _wait_deep_scan_done(client, sid)

        assert snap["summary"]["avg_score_before"] >= 82.0
        hw_info_eps = [
            ep for ep in snap["episodes"]
            if ep["metrics"].get("lag_is_hardware_characteristic")
        ]
        assert len(hw_info_eps) >= 6
        for ep in hw_info_eps:
            assert ep["metrics"]["lag_flagged"] is False
            lag_issues = [i for i in ep["issues"] if i["rule"] == "state_action_lag"]
            assert lag_issues and all(i["severity"] == "info" for i in lag_issues)

        spike_eps = [
            ep for ep in snap["episodes"]
            if any(i["rule"] == "signal_step_spike" and i["severity"] == "error" for i in ep["issues"])
        ]
        assert len(spike_eps) == 2

        # 1-Click Auto-Clean: repair spikes + trim idle -> reaches 100.0 all green!
        r1 = client.post(f"/api/studio/sessions/{sid}/batch-action", json={"action": "repair_all_spikes"})
        assert r1.status_code == 200
        r2 = client.post(f"/api/studio/sessions/{sid}/batch-action", json={"action": "adopt_all_trims"})
        assert r2.status_code == 200
        summary = r2.json()["summary"]
        assert summary["avg_score_after"] == 100.0
        assert summary["hard_errors_after"] == 0

        # Optional 1-click lag alignment still works for hardware-characteristic episodes
        r3 = client.post(f"/api/studio/sessions/{sid}/batch-action", json={"action": "adopt_lag_alignments"})
        assert r3.status_code == 200
        assert r3.json()["affected"] >= 6


def test_criterion2_severe_or_isolated_lag_still_warns_and_deducts():
    """Criterion 2: >=6f lag or isolated single-episode lag in a clean batch stays warning & deducts score."""
    # Case A: Severe 7-frame lag across all episodes -> NOT downgraded
    severe_batch = {
        i: {
            "episode_index": i,
            "issues": [{"rule": "state_action_lag", "label": "控制滞后", "severity": "warning", "message": "7f"}],
            "metrics": {"lag_frames": 7, "lag_ms": 233.3, "lag_flagged": True, "suggested_lag_shift": 7},
            "score": 88,
            "grade": "warn",
        }
        for i in range(4)
    }
    calibrate_cohort_servo_lag(severe_batch, fps=30.0, score_fn=compute_quality_score)
    for ep in severe_batch.values():
        assert ep["metrics"]["lag_flagged"] is True
        assert not ep["metrics"].get("lag_is_hardware_characteristic")
        assert ep["issues"][0]["severity"] == "warning"
        assert ep["score"] < 100

    # Case B: 4 normal episodes (0-1f) + 1 isolated 4f lag drop -> NOT downgraded
    isolated_batch = {
        i: {
            "episode_index": i,
            "issues": [],
            "metrics": {"lag_frames": 0, "lag_flagged": False, "suggested_lag_shift": 0},
            "score": 100,
            "grade": "good",
        }
        for i in range(4)
    }
    isolated_batch[4] = {
        "episode_index": 4,
        "issues": [{"rule": "state_action_lag", "label": "控制滞后", "severity": "warning", "message": "4f"}],
        "metrics": {"lag_frames": 4, "lag_ms": 133.3, "lag_flagged": True, "suggested_lag_shift": 4},
        "score": 88,
        "grade": "warn",
    }
    calibrate_cohort_servo_lag(isolated_batch, fps=30.0, score_fn=compute_quality_score)
    assert isolated_batch[4]["metrics"]["lag_flagged"] is True
    assert isolated_batch[4]["issues"][0]["severity"] == "warning"
    assert isolated_batch[4]["score"] < 100


def test_criteria3_and_4_readonly_default_sidecar_conflict_fallback_and_import(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Criteria 3 & 4: 0 files written by default; explicit sidecar handoff, conflict guard, read-only fallback, and JSON import."""
    raw_demo = ensure_studio_demo(tmp_path / "demo_seed")
    ds_dir = tmp_path / "usb_dataset"
    shutil.copytree(raw_demo, ds_dir)
    files_before = sorted(p.relative_to(ds_dir).as_posix() for p in ds_dir.rglob("*"))

    # Machine A: open local folder & make edits -> 0 new files in ds_dir!
    home_a = tmp_path / "home_machine_a"
    monkeypatch.setenv("ROBODATA_HOME", str(home_a))
    with TestClient(create_app()) as client_a:
        opened = client_a.post("/api/studio/open", json={"kind": "local", "path": str(ds_dir)}).json()
        sid_a = opened["session_id"]
        patch_res = client_a.patch(
            f"/api/studio/sessions/{sid_a}/curation",
            json={
                "decisions": {"0": "drop", "1": "keep"},
                "trims": {"2": [5, 40]},
                "task_overrides": {"1": "pick red block handoff"},
            },
        )
        assert patch_res.status_code == 200
        files_after_edit = sorted(p.relative_to(ds_dir).as_posix() for p in ds_dir.rglob("*"))
        assert files_after_edit == files_before
        assert not (ds_dir / ".robodata_recipe.json").exists()

        # Simulate read-only shared drive fallback
        orig_write_text = Path.write_text

        def _deny_sidecar_write(self_path: Path, *args, **kwargs):
            if ".robodata_recipe" in self_path.name:
                raise OSError(errno.EROFS, "Read-only file system")
            return orig_write_text(self_path, *args, **kwargs)

        monkeypatch.setattr(Path, "write_text", _deny_sidecar_write)
        fb = client_a.post(f"/api/studio/sessions/{sid_a}/recipe/save-sidecar")
        assert fb.status_code == 200
        fb_json = fb.json()
        assert fb_json["saved"] is False
        assert fb_json["readonly_fallback"] is True
        assert fb_json["recipe"]["decisions"]["0"] == "drop"
        monkeypatch.setattr(Path, "write_text", orig_write_text)

        # Explicitly save sidecar next to dataset
        saved = client_a.post(f"/api/studio/sessions/{sid_a}/recipe/save-sidecar")
        assert saved.status_code == 200
        assert saved.json()["saved"] is True
        assert (ds_dir / ".robodata_recipe.json").is_file()

    # Machine B (fresh blank cache): auto-loads colleague's sidecar 100%!
    home_b = tmp_path / "home_machine_b"
    monkeypatch.setenv("ROBODATA_HOME", str(home_b))
    with TestClient(create_app()) as client_b:
        snap_b = client_b.post("/api/studio/open", json={"kind": "local", "path": str(ds_dir)}).json()
        assert snap_b["recipe_handoff"]["source"] == "sidecar_auto"
        assert snap_b["recipe"]["decisions"] == {"0": "drop", "1": "keep"}
        assert snap_b["recipe"]["trims"] == {"2": [5, 40]}
        assert snap_b["recipe"]["task_overrides"] == {"1": "pick red block handoff"}

        # Machine B makes different local edits without saving sidecar
        sid_b = snap_b["session_id"]
        client_b.patch(
            f"/api/studio/sessions/{sid_b}/curation",
            json={"decisions": {"0": "keep", "3": "drop"}},
        )

    # Machine B restarts and re-opens ds_dir -> detects conflict, preserves local, exposes sidecar for 2-choice banner!
    with TestClient(create_app()) as client_b2:
        conflict_snap = client_b2.post("/api/studio/open", json={"kind": "local", "path": str(ds_dir)}).json()
        assert conflict_snap["recipe_handoff"]["source"] == "conflict_pending"
        assert conflict_snap["recipe"]["decisions"]["3"] == "drop"
        assert conflict_snap["recipe_handoff"]["conflict"]["sidecar_recipe"]["decisions"]["0"] == "drop"

    # Criterion 4: WeChat JSON import sanitizes out-of-range keys & clamps trims
    with TestClient(create_app()) as client_c:
        sid_c = client_c.post("/api/studio/open", json={"kind": "local", "path": str(ds_dir)}).json()["session_id"]
        imp = client_c.post(
            f"/api/studio/sessions/{sid_c}/recipe/import",
            json={
                "recipe": {
                    "decisions": {"1": "drop", "999": "drop"},
                    "trims": {"2": [3, 99999]},
                    "task_overrides": {"2": "imported colleague task"},
                }
            },
        )
        assert imp.status_code == 200
        imp_snap = imp.json()
        assert imp_snap["recipe"]["decisions"] == {"1": "drop"}
        assert "999" not in imp_snap["recipe"]["decisions"]
        assert imp_snap["recipe"]["trims"]["2"][0] == 3
        assert imp_snap["recipe"]["task_overrides"]["2"] == "imported colleague task"


def test_criterion5_zero_code_custom_rules_live_rescore(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Criterion 5: Declarative custom team rules validate, live-rescore open sessions, and clear cleanly."""
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path / "home_rules"))
    with TestClient(create_app()) as client:
        snap0 = client.post("/api/studio/open", json={"kind": "demo"}).json()
        sid = snap0["session_id"]
        snap0 = _wait_deep_scan_done(client, sid)
        base_avg = snap0["summary"]["avg_score_before"]

        # Invalid rule bounds rejected cleanly with 400/422
        bad_res = client.patch(
            "/api/studio/settings",
            json={"custom_rules": {"enabled": True, "min_duration_s": 20.0, "max_duration_s": 5.0}},
        )
        assert bad_res.status_code in (400, 422)

        # Apply 3 custom team rules
        rules_payload = {
            "enabled": True,
            "min_duration_s": 1.0,
            "max_duration_s": 2.0,
            "required_cameras": ["belly_cam_missing"],
            "channel_bounds": [{"channel": "0", "min": -0.0001, "max": 0.0001, "target": "both"}],
        }
        upd = client.patch("/api/studio/settings", json={"custom_rules": rules_payload})
        assert upd.status_code == 200
        assert upd.json()["settings"]["active_custom_rules_count"] == 3

        snap_flagged = client.get(f"/api/studio/sessions/{sid}").json()
        assert snap_flagged["summary"]["avg_score_before"] < base_avg
        assert all(
            any(i["rule"] == "custom_team_rule" and i["severity"] == "warning" for i in ep["issues"])
            for ep in snap_flagged["episodes"]
        )

        # 1-click disable restores exact original score
        off = client.patch(
            "/api/studio/settings",
            json={"custom_rules": {**rules_payload, "enabled": False}},
        )
        assert off.status_code == 200
        assert off.json()["settings"]["active_custom_rules_count"] == 0
        snap_restored = client.get(f"/api/studio/sessions/{sid}").json()
        assert snap_restored["summary"]["avg_score_before"] == base_avg
        assert all(
            not any(i["rule"] == "custom_team_rule" for i in ep["issues"])
            for ep in snap_restored["episodes"]
        )


def test_criterion6_double_click_launchers_and_desktop_shortcut_api_and_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Criterion 6: Windows .bat & macOS .command launchers exist; API & CLI generate working desktop shortcuts."""
    win_bat = ROOT / "launchers" / "启动RoboData工作台.bat"
    mac_cmd = ROOT / "launchers" / "Start-RoboData.command"
    assert win_bat.is_file()
    assert mac_cmd.is_file()
    bat_bytes = win_bat.read_bytes()
    cmd_bytes = mac_cmd.read_bytes()
    assert b"\r\n" in bat_bytes and b"\n" not in bat_bytes.replace(b"\r\n", b"")
    assert b"\r\n" not in cmd_bytes
    assert "robodata" in bat_bytes.decode("utf-8")
    assert "robodata" in cmd_bytes.decode("utf-8")

    fake_desktop = tmp_path / "FakeDesktop"
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path / "home_shortcut"))
    monkeypatch.setenv("ROBODATA_DESKTOP_DIR", str(fake_desktop))
    monkeypatch.setenv("ROBODATA_NO_WSH_LNK", "1")
    monkeypatch.delenv("ROBODATA_WEB_PORT", raising=False)

    with TestClient(create_app()) as client:
        res = client.post("/api/studio/desktop-shortcut")
        assert res.status_code == 200
        body = res.json()
        assert body["ok"] is True
        assert Path(body["launcher_path"]).is_file()
        assert "open --port 8765" in Path(body["launcher_path"]).read_text(encoding="utf-8")

    cli_desktop = tmp_path / "CliDesktop"
    rc = cli_main(["desktop-shortcut", "--dir", str(cli_desktop), "--port", "8799"])
    assert rc == 0
    created_files = list(cli_desktop.iterdir())
    assert len(created_files) >= 1
    assert any("8799" in f.read_text(encoding="utf-8") for f in created_files if f.suffix != ".lnk")


def test_redteam_regressions_sse_sync_score_parity_partial_open_and_exact_channel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Red-team regressions: SSE sync during running scan, 1-for-1 score parity, partial open, Reset All guard, exact channel."""
    # 1. Exact channel match takes precedence over prefix/substring match, and offending frame_index is accurate
    idx, lbl = _resolve_channel_index("wrist_flex", 2, ["wrist_flex_left", "wrist_flex"])
    assert idx == 1 and lbl == "wrist_flex"

    state_mat = np.zeros((60, 2), dtype=np.float32)
    state_mat[42, 1] = 135.0
    ts = np.arange(60, dtype=np.float64) / 30.0
    dur_only = evaluate_episode_custom_rules(
        row_count=60,
        duration_s=2.0,
        present_cameras=["top"],
        state_mat=state_mat,
        action_mat=state_mat,
        timestamps=ts,
        feature_names=["wrist_flex_left", "wrist_flex"],
        custom_rules={"enabled": True, "min_duration_s": 5.0},
    )
    assert dur_only[0]["frame_index"] is None

    chan_hit = evaluate_episode_custom_rules(
        row_count=60,
        duration_s=2.0,
        present_cameras=["top"],
        state_mat=state_mat,
        action_mat=state_mat,
        timestamps=ts,
        feature_names=["wrist_flex_left", "wrist_flex"],
        custom_rules={
            "enabled": True,
            "channel_bounds": [{"channel": "wrist_flex", "min": -90.0, "max": 90.0, "target": "state"}],
        },
    )
    assert chan_hit[0]["frame_index"] == 42

    # 2. Mixed 2f/3f servo lag batch calibrates cleanly; tiny 3-ep 2/3 batch does NOT silence real lag
    mixed_batch = {
        i: {
            "episode_index": i,
            "issues": ([{"rule": "state_action_lag", "label": "控制滞后", "severity": "warning", "message": "3f"}] if i % 2 else []),
            "metrics": {"lag_frames": 3 if i % 2 else 0, "raw_best_lag": 3 if i % 2 else 2, "lag_flagged": bool(i % 2)},
            "score": 86 if i % 2 else 100,
            "grade": "warn" if i % 2 else "good",
        }
        for i in range(6)
    }
    calibrate_cohort_servo_lag(mixed_batch, fps=30.0, score_fn=compute_quality_score)
    assert all(ep["metrics"]["lag_is_hardware_characteristic"] is True and ep["score"] == 100 for ep in mixed_batch.values())

    tiny_3_batch = {
        0: {"episode_index": 0, "issues": [], "metrics": {"lag_frames": 0, "raw_best_lag": 0, "lag_flagged": False}, "score": 100, "grade": "good"},
        1: {"episode_index": 1, "issues": [{"rule": "state_action_lag", "label": "滞后", "severity": "warning", "message": "3f"}], "metrics": {"lag_frames": 3, "raw_best_lag": 3, "lag_flagged": True}, "score": 86, "grade": "warn"},
        2: {"episode_index": 2, "issues": [{"rule": "state_action_lag", "label": "滞后", "severity": "warning", "message": "3f"}], "metrics": {"lag_frames": 3, "raw_best_lag": 3, "lag_flagged": True}, "score": 86, "grade": "warn"},
    }
    calibrate_cohort_servo_lag(tiny_3_batch, fps=30.0, score_fn=compute_quality_score)
    assert tiny_3_batch[1]["metrics"]["lag_flagged"] is True and tiny_3_batch[1]["score"] < 100

    # 3. Single-source-of-truth parity between effective_episode_score_and_grade and compute_before_after_summary
    ep_lag_jerk = {
        "episode_index": 0,
        "row_count": 100,
        "duration_s": 3.33,
        "score": 66,
        "grade": "warn",
        "issues": [
            {"rule": "state_action_lag", "label": "滞后", "severity": "warning", "message": "4f"},
            {"rule": "high_action_jerk", "label": "抖动", "severity": "warning", "message": "jerk"},
        ],
        "metrics": {
            "lag_flagged": True,
            "lag_frames": 4,
            "high_action_jerk_flagged": True,
            "jerk_index": 3.0,
            "head_tail_idle_flagged": False,
        },
    }
    rec = {
        "decisions": {},
        "trims": {},
        "lag_shifts": {"0": 4},
        "smooth_configs": {"0": {"window": 5, "polyorder": 2, "columns": ["action"]}},
    }
    eff_s, eff_g = effective_episode_score_and_grade(ep_lag_jerk, rec)
    assert eff_s == 100 and eff_g == "good"
    summ = compute_before_after_summary([ep_lag_jerk], rec, repo_or_path="/tmp/x")
    assert summ["avg_score_after"] == 100.0

    # 4. Partial max_episodes open preserves out-of-slice sidecar edits & Reset All is not overwritten by old sidecar
    raw_demo = ensure_studio_demo(tmp_path / "seed_partial")
    ds_dir = tmp_path / "partial_ds"
    shutil.copytree(raw_demo, ds_dir)
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path / "home_p1"))
    with TestClient(create_app()) as c1:
        sid1 = c1.post("/api/studio/open", json={"kind": "local", "path": str(ds_dir)}).json()["session_id"]
        c1.patch(f"/api/studio/sessions/{sid1}/curation", json={"decisions": {"0": "drop", "6": "drop"}})
        c1.post(f"/api/studio/sessions/{sid1}/recipe/save-sidecar")

    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path / "home_p2"))
    with TestClient(create_app()) as c2:
        # Partial open (max_episodes=2) must NOT strip episode "6" from local cache!
        c2.post("/api/studio/open", json={"kind": "local", "path": str(ds_dir), "max_episodes": 2})
        full_snap = c2.post("/api/studio/open", json={"kind": "local", "path": str(ds_dir)}).json()
        assert full_snap["recipe"]["decisions"].get("6") == "drop"
        assert full_snap["recipe_handoff"]["conflict"] is None

        # Intentional Reset All must NOT be silently overwritten on next open
        sid_full = full_snap["session_id"]
        c2.post(f"/api/studio/sessions/{sid_full}/batch-action", json={"action": "reset_all"})
        reopened = c2.post("/api/studio/open", json={"kind": "local", "path": str(ds_dir)}).json()
        assert reopened["recipe"]["decisions"] == {}
        assert reopened["recipe_handoff"]["source"] == "conflict_pending"

        # SSE running deep scan broadcasts "sync" instead of premature "scan_complete"
        sess = get_studio_manager().get_session(reopened["session_id"])
        events_seen: list[str] = []
        orig_bcast = sess.broadcast
        sess.deep_scan_status = "running"
        sess.broadcast = lambda ev, pl: events_seen.append(ev)  # type: ignore[method-assign]
        try:
            get_studio_manager().reapply_custom_rules({"enabled": True, "min_frames": 10})
        finally:
            sess.broadcast = orig_bcast  # type: ignore[method-assign]
        assert events_seen == ["sync"]

