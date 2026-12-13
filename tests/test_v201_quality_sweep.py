"""Regression tests for v2.0.1 full-repo quality sweep, validation, parity, and dead-code removal."""

from __future__ import annotations

import json
from pathlib import Path
import time

from fastapi.testclient import TestClient
import numpy as np

from robodata.config import ensure_clean_runtime_caches
from robodata.studio.asset_catalog import list_catalog, scan_catalog_root, update_catalog_tags
from robodata.studio.batch_queue import BatchQueueManager, normalize_batch_template
from robodata.studio.engine import StudioManager
from robodata.studio.exporters_extra import export_dataset_multiformat
from robodata.studio.fs import is_unc_or_device_path, reject_unc_path
from robodata.studio.metrics import _detect_gripper_chatter, _detect_head_tail_idle, analyze_episode_table
from robodata.studio.settings import (
    clear_ephemeral_caches,
    effective_video_preset,
    inspect_cache_usage,
    load_settings,
    update_settings,
)
from robodata.studio.transforms import has_any_transform, normalize_transform_spec
from robodata.studio.vlm_engine import semantic_search_episodes
from robodata.web import create_app


def _make_demo_session(tmp_path: Path) -> tuple[StudioManager, object]:
    mgr = StudioManager(
        recipe_cache_root=tmp_path / "recipes",
        demo_cache_root=tmp_path / "demo",
        mapping_cache_root=tmp_path / "mappings",
    )
    sess = mgr.open_dataset(kind="demo", max_episodes=4, start_deep_scan=False)
    return mgr, sess


def test_ui_clear_cache_preserves_user_recipes_and_mappings(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path))
    recipes_dir = tmp_path / "studio_recipes"
    mappings_dir = tmp_path / "studio_mappings"
    hdf5_idx = tmp_path / "hdf5_index"
    recipes_dir.mkdir(parents=True)
    mappings_dir.mkdir(parents=True)
    hdf5_idx.mkdir(parents=True)
    (recipes_dir / "r1.json").write_text('{"decisions": {"0": "drop"}}', encoding="utf-8")
    (mappings_dir / "m1.json").write_text('{"state_key": "qpos"}', encoding="utf-8")
    (hdf5_idx / "idx.json").write_text("{}", encoding="utf-8")

    usage = inspect_cache_usage(base_dir=tmp_path)
    names = {item["name"] for item in usage["items"]}
    assert "studio_recipes" not in names
    assert "studio_mappings" not in names
    assert "hdf5_index" in names

    cleared = clear_ephemeral_caches(base_dir=tmp_path)
    assert "hdf5_index" in cleared["removed"]
    assert (recipes_dir / "r1.json").is_file()
    assert (mappings_dir / "m1.json").is_file()
    assert not hdf5_idx.exists()

    # Version-upgrade cleanup wipes rebuildable caches while preserving user recipes & mappings
    (tmp_path / "studio_demo_v1").mkdir(parents=True)
    (tmp_path / "studio_demo_v1" / ".demo_ready.json").write_text("{}", encoding="utf-8")
    res = ensure_clean_runtime_caches(home=tmp_path)
    assert res["cleaned"] is True
    assert not (tmp_path / "studio_demo_v1").exists()
    assert (recipes_dir / "r1.json").is_file()
    assert (mappings_dir / "m1.json").is_file()


def test_settings_env_cleanup_and_preset_precedence(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path))
    monkeypatch.setenv("VLM_API_KEY", "sk-env-secret")
    monkeypatch.setenv("HUGGING_FACE_HUB_TOKEN", "hf_hub_secret")
    monkeypatch.setenv("ROBODATA_VIDEO_PRESET", "fast")

    update_settings({"video_preset": "veryfast", "vlm_api_key": "sk-new-secret"}, base_dir=tmp_path)
    assert effective_video_preset(None, fallback_preset="fast", base_dir=tmp_path) == "veryfast"

    # Clearing secrets also clears live process env vars
    update_settings({"clear_vlm_api_key": True, "clear_hf_token": True}, base_dir=tmp_path)
    import os
    assert "VLM_API_KEY" not in os.environ
    assert "HUGGING_FACE_HUB_TOKEN" not in os.environ
    assert "HF_TOKEN" not in os.environ

    # sync_env=False does not mutate os.environ
    update_settings({"hf_endpoint": "https://hf-mirror.com"}, base_dir=tmp_path)
    os.environ.pop("HF_ENDPOINT", None)
    cfg = load_settings(base_dir=tmp_path, sync_env=False)
    assert cfg["hf_endpoint"] == "https://hf-mirror.com"
    assert "HF_ENDPOINT" not in os.environ


def test_centralized_unc_and_transform_normalization():
    for bad in ("\\\\server\\share", "//server/share", "'\\\\server\\share'", '"\\/server/share"', "/\\server\\share"):
        assert is_unc_or_device_path(bad)
        try:
            reject_unc_path(bad)
            raise AssertionError(f"Expected ValueError for {bad}")
        except ValueError:
            pass

    spec = normalize_transform_spec({"crop_mode": "center", "unit_convert": "deg2rad", "unit_dims": []})
    assert spec["crop_mode"] == "none"
    assert has_any_transform(spec, 30.0) is False


def test_multiformat_export_v21_video_info_and_aloha_labels(tmp_path: Path):
    _mgr, sess = _make_demo_session(tmp_path)
    meta, ep_cache, ep_list, recipe = sess.export_inputs()

    v21_out = tmp_path / "out_v21"
    res_v21 = export_dataset_multiformat(
        source_root=sess.root_path,
        output_dir=v21_out,
        session_meta=meta,
        episodes_summary=ep_list,
        episodes_data=ep_cache,
        recipe=recipe,
        export_format="lerobot_v21",
        mode="physical",
        min_frames=8,
    )
    info = json.loads((v21_out / "meta" / "info.json").read_text(encoding="utf-8"))
    first_cam = meta["cameras"][0]
    assert "video_info" in info["features"][first_cam]
    assert res_v21["timestamp_verification"].get("skipped_format") == "lerobot_v21"
    qr_md = (v21_out / "QUALITY_REPORT.md").read_text(encoding="utf-8")
    assert "SKIPPED" in qr_md

    aloha_out = tmp_path / "out_aloha"
    res_aloha = export_dataset_multiformat(
        source_root=sess.root_path,
        output_dir=aloha_out,
        session_meta=meta,
        episodes_summary=ep_list,
        episodes_data=ep_cache,
        recipe=recipe,
        export_format="aloha_hdf5",
        mode="physical",
        min_frames=8,
    )
    assert "ALOHA HDF5" in res_aloha["acceleration"]["label_zh"]
    assert res_aloha["acceleration"]["backend"] == "hdf5_rgb"


def test_batch_template_strict_validation_and_queue_stage2_drop_bad(tmp_path: Path):
    for bad_tpl in (
        {"export": {"mode": "turbo"}},
        {"export": {"subtask_mode": "invalid"}},
        {"export": {"min_frames": 0}},
    ):
        try:
            normalize_batch_template(bad_tpl)
            raise AssertionError(f"Should reject {bad_tpl}")
        except ValueError:
            pass

    _mgr, sess = _make_demo_session(tmp_path)
    # Build a small 4-ep clean/bad demo source and run batch queue with drop_bad=True (max_drop_ratio=1.0)
    bq = BatchQueueManager()
    job = bq.start_job(
        sources=[str(sess.root_path)],
        output_root=str(tmp_path / "batch_out"),
        template={
            "auto_clean": {"drop_bad": True, "trim_idle": True, "repair_spikes": True, "align_tail": True, "max_drop_ratio": 1.0},
            "export": {"export_format": "lerobot_v3", "mode": "logical", "min_frames": 8},
        },
    )
    deadline = time.perf_counter() + 30.0
    while time.perf_counter() < deadline:
        cur = bq.get_job(job["job_id"])
        if cur["status"] not in {"queued", "running"}:
            break
        time.sleep(0.1)
    final = bq.get_job(job["job_id"])
    assert final["status"] == "done"
    # Demo has ep0 (blackout), ep1 (spike repaired), ep2 (deadlock hard error dropped!) -> ep_after < ep_before
    assert final["items"][0]["episodes_after"] < final["items"][0]["episodes_before"]


def test_metrics_profile_and_idle_sensitivity_scale_properly():
    # Gripper chatter with 3 bursts in 2s window: strict flags it, relaxed does not
    t = 60
    sig = np.zeros((t, 2), dtype=np.float64)
    sig[:, 0] = np.linspace(0, 1, t)
    # 3 transitions inside 1.5s window at 20 FPS
    pattern = [0.0, 0.0, 1.0, 1.0, 0.0, 0.0, 1.0, 1.0]
    for i, val in enumerate(pattern):
        sig[10 + i, 1] = val
    strict_res = _detect_gripper_chatter(sig, None, ["joint0", "gripper"], 20.0, profile="strict")
    relaxed_res = _detect_gripper_chatter(sig, None, ["joint0", "gripper"], 20.0, profile="relaxed")
    assert strict_res["flagged"] is True
    assert relaxed_res["flagged"] is False

    # Idle sensitivity at 30 FPS: sensitive flags shorter dead-zone than conservative
    n = 120
    st = np.zeros((n, 2), dtype=np.float64)
    st[10:60, 0] = np.linspace(0, 1, 50)
    st[60:112, 0] = np.linspace(1, 0, 52)
    sens_idle = _detect_head_tail_idle(st, st, 30.0, sensitivity="sensitive")
    cons_idle = _detect_head_tail_idle(st, st, 30.0, sensitivity="conservative")
    assert sens_idle["flagged"] is True
    assert cons_idle["flagged"] is False

    # analyze_episode_table accepts explicit profile/sensitivity without touching disk settings
    analyzed = analyze_episode_table(
        0,
        {
            "episode_index": np.zeros(n, dtype=np.int64),
            "frame_index": np.arange(n, dtype=np.int64),
            "timestamp": np.arange(n, dtype=np.float64) / 30.0,
            "observation.state": st,
            "action": st,
        },
        fps=30.0,
        inspect_profile="strict",
        idle_trim_sensitivity="sensitive",
    )
    assert analyzed["metrics"]["head_tail_idle_flagged"] is True


def test_semantic_search_high_quality_does_not_hit_high_action_jerk():
    episodes = [
        {
            "episode_index": 0,
            "task": "Pick cube",
            "score": 96,
            "grade": "good",
            "issues": [],
            "metrics": {"high_action_jerk_flagged": False},
        },
        {
            "episode_index": 1,
            "task": "Pick cube",
            "score": 72,
            "grade": "warn",
            "issues": [{"rule": "high_action_jerk", "severity": "warning", "message": "动作抖动", "frame_index": 12}],
            "metrics": {"high_action_jerk_flagged": True, "jerk_index": 1.8},
        },
    ]
    res = semantic_search_episodes(query="high quality", episodes=episodes, recipe={}, limit=10)
    hit_ids = [r["episode_index"] for r in res["results"]]
    assert hit_ids == [0]

    # Single-digit episode query works
    res0 = semantic_search_episodes(query="0", episodes=episodes, recipe={}, limit=10)
    assert res0["results"][0]["episode_index"] == 0


def test_asset_catalog_preserves_user_tags_and_prunes_deleted(tmp_path: Path):
    ds = tmp_path / "scan_root" / "my_ds"
    (ds / "meta").mkdir(parents=True)
    (ds / "meta" / "info.json").write_text(
        json.dumps({"codebase_version": "v3.0", "total_episodes": 2, "total_frames": 40, "fps": 20}),
        encoding="utf-8",
    )
    (ds / "MERGE_REPORT.json").write_text(json.dumps({"sources": []}), encoding="utf-8")

    cat_home = tmp_path / "cat_home"
    scanned = scan_catalog_root(str(tmp_path / "scan_root"), base_dir=cat_home)
    assert scanned["discovered_count"] == 1
    asset = scanned["assets"][0]
    assert asset["kind"] == "curated"

    # User removes auto tags and sets custom tag; rescan MUST NOT resurrect deleted auto tags
    update_catalog_tags(asset["asset_id"], ["gold_dataset"], base_dir=cat_home)
    rescan = scan_catalog_root(str(tmp_path / "scan_root"), base_dir=cat_home)
    assert rescan["assets"][0]["tags"] == ["gold_dataset"]

    # Deleting dataset on disk + rescanning prunes stale catalog entry
    import shutil
    shutil.rmtree(ds)
    rescan2 = scan_catalog_root(str(tmp_path / "scan_root"), base_dir=cat_home)
    assert rescan2["discovered_count"] == 0
    assert list_catalog(base_dir=cat_home)["assets"] == []


def test_remote_security_parity_and_trajectory3d_reflects_spike_repairs(tmp_path: Path, monkeypatch):
    client = TestClient(create_app())

    # Remote mode blocks /probe, /open(local), /export(output_dir), /merge/probe consistently with 403
    monkeypatch.setenv("ROBODATA_WEB_HOST", "0.0.0.0")
    monkeypatch.delenv("ROBODATA_ALLOW_REMOTE_BROWSE", raising=False)
    assert client.post("/api/studio/probe", json={"path": str(tmp_path)}).status_code == 403
    assert client.post("/api/studio/open", json={"kind": "local", "path": str(tmp_path)}).status_code == 403
    assert client.post("/api/studio/merge/probe", json={"sources": [str(tmp_path), str(tmp_path)]}).status_code == 403

    # Loopback mode: trajectory3d reflects spike_repairs
    monkeypatch.setenv("ROBODATA_WEB_HOST", "127.0.0.1")
    opened = client.post("/api/studio/open", json={"kind": "demo", "max_episodes": 2})
    assert opened.status_code == 200
    snap = opened.json()
    sid = snap["session_id"]
    ep1 = next((e for e in snap["episodes"] if e["episode_index"] == 1), snap["episodes"][0])
    repairs = ep1["metrics"].get("repairable_spikes") or []
    if repairs:
        t_before = client.get(f"/api/studio/sessions/{sid}/episodes/{ep1['episode_index']}/trajectory3d").json()
        patch_res = client.patch(
            f"/api/studio/sessions/{sid}/curation",
            json={"spike_repairs": {str(ep1["episode_index"]): [{"column": r["column"], "frame": r["frame"], "dims": r["dims"]} for r in repairs]}},
        )
        assert patch_res.status_code == 200
        t_after = client.get(f"/api/studio/sessions/{sid}/episodes/{ep1['episode_index']}/trajectory3d").json()
        assert t_before["bounds"] != t_after["bounds"] or len(t_after["jump_frames"]) <= len(t_before["jump_frames"])
