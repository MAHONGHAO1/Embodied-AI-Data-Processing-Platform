"""Comprehensive tests for RoboData Workbench v2.5.0 official MCP server (12 domain tools + stdio)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys
from typing import Any

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from robodata.mcp_server import create_mcp_server
from robodata.studio.engine import StudioManager


async def _call_tool_json(mcp: Any, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    raw = await mcp.call_tool(name, args or {})
    content = raw[0] if isinstance(raw, tuple) else raw
    text = getattr(content[0], "text", "") if content else ""
    parsed: dict[str, Any] = json.loads(text)
    return parsed


def test_robodata_mcp_all_12_tools_annotations_and_confirm_guards(tmp_path: Path) -> None:
    mgr = StudioManager(
        recipe_cache_root=tmp_path / "recipes",
        demo_cache_root=tmp_path / "demo_cache",
        mapping_cache_root=tmp_path / "mappings",
    )
    mcp = create_mcp_server(manager=mgr, settings_dir=tmp_path / "settings")

    async def _exercise() -> None:
        tools = await mcp.list_tools()
        names = {t.name for t in tools}
        assert names == {
            "doctor",
            "detect_and_inspect_dataset",
            "open_or_list_sessions",
            "run_quality_check",
            "diagnose_episode",
            "edit_recipe",
            "manage_custom_rules",
            "vlm_assistant",
            "spatial_and_catalog",
            "export_dataset",
            "merge_datasets",
            "manage_runs_and_batch",
        }
        by_name = {t.name: t for t in tools}
        assert by_name["doctor"].annotations.readOnlyHint is True
        assert by_name["run_quality_check"].annotations.readOnlyHint is True
        assert by_name["export_dataset"].annotations.destructiveHint is True
        assert by_name["merge_datasets"].annotations.destructiveHint is True
        assert by_name["manage_runs_and_batch"].annotations.destructiveHint is True

        prompts = await mcp.list_prompts()
        assert {p.name for p in prompts} == {
            "dataset_qc_and_rescue",
            "robocollect_to_robodata_pipeline",
        }

        doc = await _call_tool_json(mcp, "doctor")
        assert doc["mcp_extra_installed"] is True

        fmts = await _call_tool_json(mcp, "detect_and_inspect_dataset")
        assert len(fmts["studio_universal_formats"]) >= 5

        opened = await _call_tool_json(
            mcp, "open_or_list_sessions", {"action": "open", "kind": "demo", "max_episodes": 3}
        )
        sid = opened["session_id"]
        root_path = opened["root_path"]
        assert opened["episode_count"] >= 1

        listed = await _call_tool_json(mcp, "open_or_list_sessions", {"action": "list"})
        assert any(s["session_id"] == sid for s in listed["sessions"])

        detected = await _call_tool_json(mcp, "detect_and_inspect_dataset", {"data_root": root_path})
        assert detected["studio_probe"]["format_kind"] == "lerobot"

        qc = await _call_tool_json(mcp, "run_quality_check", {"session_id": sid, "include_insights": True})
        assert qc["episode_count"] == opened["episode_count"]
        assert qc["insights"] is not None

        diag = await _call_tool_json(
            mcp,
            "diagnose_episode",
            {"session_id": sid, "episode_index": 0, "run_deep_visual_audit": True, "sample_fps": 1.0},
        )
        assert diag["episode_index"] == 0
        assert diag["deep_visual_audit"] is not None

        edited = await _call_tool_json(
            mcp,
            "edit_recipe",
            {
                "session_id": sid,
                "decisions": {"0": "keep"},
                "task_overrides": {"0": "mcp_curated_task"},
            },
        )
        assert "mutation" in edited

        rules_get = await _call_tool_json(mcp, "manage_custom_rules", {"action": "get"})
        assert "custom_rules" in rules_get
        rules_upd = await _call_tool_json(
            mcp,
            "manage_custom_rules",
            {"action": "update", "custom_rules": {"enabled": True, "min_frames": 10}},
        )
        assert rules_upd["custom_rules"]["enabled"] is True
        rules_rst = await _call_tool_json(mcp, "manage_custom_rules", {"action": "reset"})
        assert rules_rst["custom_rules"]["enabled"] is False

        # VLM offline heuristic triage, auto-segment & semantic search
        triage = await _call_tool_json(
            mcp, "vlm_assistant", {"action": "triage", "session_id": sid, "episode_index": 0}
        )
        assert triage["episode_index"] == 0
        seg = await _call_tool_json(
            mcp, "vlm_assistant", {"action": "auto_segment", "session_id": sid, "episode_index": 0}
        )
        assert "segments" in seg
        search = await _call_tool_json(
            mcp, "vlm_assistant", {"action": "semantic_search", "session_id": sid, "query": "idle"}
        )
        assert "results" in search

        # 3D trajectory + catalog scan/list
        traj = await _call_tool_json(
            mcp,
            "spatial_and_catalog",
            {"action": "trajectory3d", "session_id": sid, "episode_index": 0, "max_points": 64},
        )
        assert "points" in traj
        cat_list = await _call_tool_json(mcp, "spatial_and_catalog", {"action": "catalog_list"})
        assert "assets" in cat_list

        # Export preview -> confirm=False blocked -> confirm=True real LeRobot v3.0 export
        prev = await _call_tool_json(mcp, "export_dataset", {"action": "preview", "session_id": sid})
        assert "preview_summary" in prev

        out_v3 = tmp_path / "exported_v3"
        blocked_exp = await _call_tool_json(
            mcp,
            "export_dataset",
            {"action": "export", "session_id": sid, "output_dir": str(out_v3), "confirm": False},
        )
        assert blocked_exp["blocked"] is True
        assert not out_v3.exists()

        exported = await _call_tool_json(
            mcp,
            "export_dataset",
            {
                "action": "export",
                "session_id": sid,
                "output_dir": str(out_v3),
                "export_format": "lerobot_v3",
                "confirm": True,
            },
        )
        assert exported["ok"] is True
        assert (out_v3 / "meta" / "info.json").is_file()

        # Merge probe & confirm=False guard
        probe_m = await _call_tool_json(
            mcp, "merge_datasets", {"action": "probe", "sources": [str(out_v3), str(out_v3)]}
        )
        assert probe_m["can_merge"] is True
        blocked_m = await _call_tool_json(
            mcp,
            "merge_datasets",
            {
                "action": "merge",
                "sources": [str(out_v3), str(out_v3)],
                "output_dir": str(tmp_path / "merged_blocked"),
                "confirm": False,
            },
        )
        assert blocked_m["blocked"] is True

        # Runs, GC, and Batch queue controls & confirm guards
        st = await _call_tool_json(mcp, "manage_runs_and_batch", {"action": "status"})
        assert "version" in st
        tpl = await _call_tool_json(mcp, "manage_runs_and_batch", {"action": "batch_template"})
        assert "template" in tpl
        val = await _call_tool_json(
            mcp, "manage_runs_and_batch", {"action": "batch_validate", "template": tpl["template"]}
        )
        assert val["valid"] is True
        blocked_gc = await _call_tool_json(
            mcp, "manage_runs_and_batch", {"action": "gc_apply", "confirm": False}
        )
        assert blocked_gc["blocked"] is True
        blocked_bq = await _call_tool_json(
            mcp,
            "manage_runs_and_batch",
            {"action": "batch_start", "sources": [str(out_v3)], "confirm": False},
        )
        assert blocked_bq["blocked"] is True

    asyncio.run(_exercise())


def test_robodata_mcp_real_stdio_client_end_to_end(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    out_v3 = tmp_path / "stdio_export_v3"

    async def _run_stdio() -> None:
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "robodata.cli", "mcp"],
            cwd=str(repo_root),
            env={"ROBODATA_HOME": str(tmp_path / "rd_home")},
        )
        async with (
            stdio_client(params) as (read_stream, write_stream),
            ClientSession(read_stream, write_stream) as session,
        ):
            await session.initialize()
            tools_resp = await session.list_tools()
            assert len(tools_resp.tools) == 12

            opened = await session.call_tool(
                "open_or_list_sessions",
                {"action": "open", "kind": "demo", "max_episodes": 2},
            )
            open_payload = json.loads(opened.content[0].text)
            sid = open_payload["session_id"]

            qc = await session.call_tool("run_quality_check", {"session_id": sid})
            qc_payload = json.loads(qc.content[0].text)
            assert qc_payload["episode_count"] >= 1

            exp = await session.call_tool(
                "export_dataset",
                {
                    "action": "export",
                    "session_id": sid,
                    "output_dir": str(out_v3),
                    "export_format": "lerobot_v3",
                    "confirm": True,
                },
            )
            exp_payload = json.loads(exp.content[0].text)
            assert exp_payload["ok"] is True
            assert (out_v3 / "meta" / "info.json").is_file()

    asyncio.run(_run_stdio())
