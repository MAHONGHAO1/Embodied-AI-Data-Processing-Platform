"""FastAPI router for RoboData Studio (/api/studio/*).

Gives the single-screen workbench sub-50ms RAM-backed switching, SSE deep-scan streaming,
HTTP Range video streaming, and non-destructive LeRobot v3.0 export.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
import json
import os
from pathlib import Path
import uuid

import av
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
import pyarrow as pa
import requests

from ..config import APP_VERSION, RULE_VERSION
from ..errors import explain_error
from .desktop_lifecycle import consume_desktop_open_token
from .desktop_window import get_desktop_lifecycle, is_desktop_app_mode, require_loopback_desktop_control
from .engine import NeedsMappingError, get_studio_manager
from .formats import MissingFormatDependencyError
from .fs import (
    browse_directory, detect_os_family, is_loopback_host, is_remote_browse_allowed,
    list_recent_datasets, safe_export_stem,
)
from .fs_discover import discover_datasets
from .merge import merge_lerobot_datasets, probe_merge_sources
from .router_schemas import (
    BatchActionRequest, CurationPatchRequest, ExportRequest, MergeProbeRequest,
    MergeRunRequest, OpenDatasetRequest, OpenFolderRequest, ProbeRequest,
    SettingsPatchRequest, SpikeRepairPayload, SubtaskSegmentPayload,
    _guard_local_path, _scrub_session_paths,
)
from .settings import (
    clear_ephemeral_caches, inspect_cache_usage, inspect_hardware_profile,
    load_settings, open_local_folder, public_settings, resolve_default_export_root, update_settings,
)

router = APIRouter(prefix="/api/studio", tags=["studio"])

__all__ = [
    "BatchActionRequest", "CurationPatchRequest", "ExportRequest", "MergeProbeRequest",
    "MergeRunRequest", "OpenDatasetRequest", "OpenFolderRequest", "ProbeRequest",
    "SettingsPatchRequest", "SpikeRepairPayload", "SubtaskSegmentPayload",
    "_guard_local_path", "_scrub_session_paths", "router",
]


@router.get("/health")
def studio_health(wakeup: bool = False, open_token: str | None = None):
    initial_kind = os.getenv("ROBODATA_STUDIO_OPEN_KIND", "").strip() or None
    initial_target = os.getenv("ROBODATA_STUDIO_OPEN_TARGET", "").strip() or None
    bind_host = os.getenv("ROBODATA_WEB_HOST", "127.0.0.1").strip() or "127.0.0.1"
    loopback = is_loopback_host(bind_host)
    lifecycle = get_desktop_lifecycle()
    if wakeup and loopback:
        lifecycle.touch_wakeup()
    browse_ok = is_remote_browse_allowed()
    token_open = consume_desktop_open_token(open_token) if (open_token and loopback) else None
    if token_open is not None:
        initial_kind, initial_target = token_open["kind"], token_open["target"]
    target_val = Path(initial_target).name if (initial_kind == "local" and initial_target and not browse_ok) else initial_target
    safe_initial = {"kind": initial_kind, "target": target_val} if initial_kind else None
    return {
        "ok": True,
        "version": APP_VERSION,
        "rule_version": RULE_VERSION,
        "studio": "v1",
        "os_family": detect_os_family(),
        "host_scope": "loopback" if loopback else "remote",
        "browse_enabled": browse_ok,
        "desktop_app": is_desktop_app_mode(),
        "shutting_down": lifecycle.is_shutting_down(),
        "initial_open": safe_initial,
        "default_export_root": resolve_default_export_root() if browse_ok else "",
    }


@router.get("/settings")
async def get_studio_settings():
    cfg = load_settings()
    hw = await asyncio.to_thread(inspect_hardware_profile)
    cache = await asyncio.to_thread(inspect_cache_usage)
    pub = public_settings(cfg)
    if not is_remote_browse_allowed():
        pub = {**pub, "default_export_dir": "", "effective_export_root": ""}
        cache = {**cache, "cache_root": ""}
    return {"settings": pub, "hardware": hw, "cache": cache}


@router.patch("/settings")
async def patch_studio_settings(request: SettingsPatchRequest):
    patch = request.model_dump(exclude_unset=True)
    sensitive = {"default_export_dir", "hf_endpoint", "hf_token", "clear_hf_token", "vlm_enabled", "vlm_base_url", "vlm_model", "vlm_api_key", "clear_vlm_api_key"}
    if (set(patch.keys()) & sensitive) and not is_remote_browse_allowed():
        raise HTTPException(status_code=403, detail="远程监听模式下默认禁止修改服务端导出路径、HF 凭证或 VLM 接口配置")
    try:
        updated = await asyncio.to_thread(update_settings, patch)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if "custom_rules" in patch:
        await asyncio.to_thread(get_studio_manager().reapply_custom_rules, updated.get("custom_rules"))
    hw = await asyncio.to_thread(inspect_hardware_profile)
    cache = await asyncio.to_thread(inspect_cache_usage)
    return {"settings": public_settings(updated), "hardware": hw, "cache": cache}


@router.post("/cache/clear")
async def clear_studio_cache():
    if not is_remote_browse_allowed():
        raise HTTPException(status_code=403, detail="远程监听模式下默认禁止清空服务端缓存")
    return await asyncio.to_thread(clear_ephemeral_caches)


@router.post("/fs/open-folder")
async def open_studio_folder(payload: OpenFolderRequest, request: Request):
    try:
        require_loopback_desktop_control(
            origin=request.headers.get("origin"),
            client_host=request.client.host if request.client else None,
            sec_fetch_site=request.headers.get("sec-fetch-site"),
            referer=request.headers.get("referer"),
        )
        return await asyncio.to_thread(open_local_folder, payload.path)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=explain_error(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=explain_error(exc)) from exc
    except (ValueError, OSError, RuntimeError) as exc:
        raise HTTPException(status_code=422, detail=explain_error(exc)) from exc


@router.get("/fs/browse")
def browse_fs(path: str | None = None, include_files: bool = True, show_hidden: bool = False):
    if not is_remote_browse_allowed():
        raise HTTPException(status_code=403, detail="远程监听模式（--host 0.0.0.0）默认关闭服务端目录浏览以保护隐私。推荐改用 ssh -L 端口转发，或在可信内网启动时显式添加 --allow-remote-browse。")
    try:
        return browse_directory(path, include_files=include_files, show_hidden=show_hidden)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=explain_error(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=explain_error(exc)) from exc
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=422, detail=explain_error(exc)) from exc


@router.get("/fs/discover")
async def discover_fs_datasets(path: str, max_depth: int = 4, max_results: int = 300):
    if not is_remote_browse_allowed():
        raise HTTPException(status_code=403, detail="远程监听模式（--host 0.0.0.0）默认关闭服务端目录扫描以保护隐私。")
    try:
        return await asyncio.to_thread(discover_datasets, path, max_depth=max_depth, max_results=max_results)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=explain_error(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=explain_error(exc)) from exc
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=422, detail=explain_error(exc)) from exc


@router.get("/open-progress")
def get_open_progress():
    return get_studio_manager().get_open_progress()


@router.get("/recent")
def get_recent_datasets():
    if not is_remote_browse_allowed():
        return {"items": []}
    manager = get_studio_manager()
    return {"items": list_recent_datasets(manager._recipe_cache_root)}


@router.get("/sessions")
def list_sessions():
    items = [_scrub_session_paths(s) for s in get_studio_manager().list_sessions()]
    return {"sessions": items}


@router.post("/probe")
async def probe_local_path(request: ProbeRequest):
    manager = get_studio_manager()
    try:
        _guard_local_path(request.path)
        return await asyncio.to_thread(manager.probe_local, request.path)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=explain_error(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=explain_error(exc)) from exc
    except MissingFormatDependencyError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (ValueError, OSError, json.JSONDecodeError, pa.ArrowException, RuntimeError) as exc:
        raise HTTPException(status_code=422, detail=explain_error(exc)) from exc


@router.post("/open")
async def open_dataset(request: OpenDatasetRequest):
    manager = get_studio_manager()
    try:
        open_path = request.path
        if request.kind == "local":
            env_init_kind = os.getenv("ROBODATA_STUDIO_OPEN_KIND", "").strip()
            env_init_target = os.getenv("ROBODATA_STUDIO_OPEN_TARGET", "").strip()
            if (
                not is_remote_browse_allowed()
                and env_init_kind == "local"
                and env_init_target
                and request.path in {Path(env_init_target).name, "__server_initial__"}
            ):
                open_path = env_init_target
            elif request.path:
                _guard_local_path(request.path)
        session = await asyncio.to_thread(
            manager.open_dataset,
            kind=request.kind,
            path=open_path,
            hf_repo=request.hf_repo,
            hf_revision=request.hf_revision,
            max_episodes=request.max_episodes,
            mapping=request.mapping,
            force_probe=request.force_probe,
            start_deep_scan=True,
        )
        return {"status": "ready", **_scrub_session_paths(session.snapshot())}
    except NeedsMappingError as exc:
        return {"status": "needs_mapping", "path": exc.probe.get("path") or request.path, "probe": exc.probe}
    except MissingFormatDependencyError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=explain_error(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=explain_error(exc)) from exc
    except requests.exceptions.HTTPError as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        http_code = status if status in {401, 403, 404, 429} else 502
        raise HTTPException(status_code=http_code, detail=explain_error(exc)) from exc
    except requests.exceptions.RequestException as exc:
        raise HTTPException(status_code=503, detail=explain_error(exc)) from exc
    except (ValueError, KeyError, OSError, json.JSONDecodeError, pa.ArrowException, av.error.FFmpegError, RuntimeError) as exc:
        raise HTTPException(status_code=422, detail=explain_error(exc)) from exc


@router.get("/sessions/{session_id}")
def get_session_snapshot(session_id: str):
    try:
        return _scrub_session_paths(get_studio_manager().get_session(session_id).snapshot())
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/sessions/{session_id}/insights")
async def get_session_insights(session_id: str):
    try:
        session = get_studio_manager().get_session(session_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return await asyncio.to_thread(session.insights)


@router.get("/sessions/{session_id}/events")
async def stream_session_events(session_id: str):
    try:
        session = get_studio_manager().get_session(session_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    async def event_generator():
        sub = session.subscribe()
        try:
            # Immediately sync full current episode list + progress right after subscribing
            # so Stage-2 updates that completed before EventSource connected are NEVER lost!
            snap = session.snapshot()
            deep = snap["deep_scan"]
            if deep["status"] == "completed":
                payload = json.dumps(
                    {
                        "elapsed_ms": deep["elapsed_ms"] or 0.0,
                        "completed": deep["completed"],
                        "total": deep["total"],
                        "episodes": snap["episodes"],
                        "summary": snap["summary"],
                    },
                    ensure_ascii=False,
                    allow_nan=False,
                )
                yield f"event: scan_complete\ndata: {payload}\n\n"
                return

            sync_payload = json.dumps(
                {
                    "completed": deep["completed"],
                    "total": deep["total"],
                    "episodes": snap["episodes"],
                    "summary": snap["summary"],
                },
                ensure_ascii=False,
                allow_nan=False,
            )
            yield f"event: sync\ndata: {sync_payload}\n\n"
            _, queue = sub
            while True:
                if get_desktop_lifecycle().is_shutting_down():
                    break
                try:
                    event_type, payload_obj = await asyncio.wait_for(queue.get(), timeout=2.0)
                except asyncio.TimeoutError:
                    if get_desktop_lifecycle().is_shutting_down():
                        break
                    with session._lock:
                        is_done = session.deep_scan_status == "completed"
                    if is_done:
                        done_snap = session.snapshot()
                        done_payload = json.dumps(
                            {
                                "elapsed_ms": done_snap["deep_scan"]["elapsed_ms"] or 0.0,
                                "completed": done_snap["deep_scan"]["completed"],
                                "total": done_snap["deep_scan"]["total"],
                                "episodes": done_snap["episodes"],
                                "summary": done_snap["summary"],
                            },
                            ensure_ascii=False,
                            allow_nan=False,
                        )
                        yield f"event: scan_complete\ndata: {done_payload}\n\n"
                        break
                    yield ": keepalive\n\n"
                    continue
                payload = json.dumps(payload_obj, ensure_ascii=False, allow_nan=False)
                yield f"event: {event_type}\ndata: {payload}\n\n"
                if event_type == "scan_complete":
                    break
        finally:
            session.unsubscribe(sub)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/sessions/{session_id}/episodes/{episode_index}")
def get_episode_detail(session_id: str, episode_index: int):
    try:
        return get_studio_manager().get_session(session_id).episode_detail(episode_index)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/sessions/{session_id}/videos/{episode_index}/{camera_name:path}")
def stream_episode_video(session_id: str, episode_index: int, camera_name: str):
    try:
        session = get_studio_manager().get_session(session_id)
        with session._lock:
            cached = session.episodes_cache.get(episode_index)
            if cached is None:
                raise KeyError(f"未找到轨迹 #{episode_index}")
            video_path = cached["camera_paths"].get(camera_name)
            if video_path is None:
                raise KeyError(f"未找到相机 {camera_name}")
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    resolved = Path(video_path).resolve()
    root_resolved = Path(session.root_path).resolve()
    if not resolved.is_relative_to(root_resolved):
        raise HTTPException(status_code=403, detail="视频路径超出数据集根目录")
    if not resolved.is_file():
        raise HTTPException(status_code=404, detail=f"视频文件不存在：{resolved.name}")
    # Starlette FileResponse handles HTTP 206 Partial Content (Range) natively!
    return FileResponse(
        path=resolved,
        media_type="video/mp4",
        headers={"Cache-Control": "private, max-age=3600"},
    )


@router.get("/sessions/{session_id}/video-frame/{episode_index}/{camera_name:path}/{frame_index}")
async def stream_video_frame_fallback(session_id: str, episode_index: int, camera_name: str, frame_index: int):
    """PyAV frame-by-frame JPEG fallback for browsers that cannot natively decode AV1/HEVC."""
    manager = get_studio_manager()
    try:
        jpeg_bytes = await asyncio.to_thread(
            manager.get_video_frame_jpeg,
            session_id,
            episode_index,
            camera_name,
            frame_index,
        )
    except (KeyError, FileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=explain_error(exc) if isinstance(exc, FileNotFoundError) else str(exc)) from exc
    except (ValueError, OSError, av.error.FFmpegError) as exc:
        raise HTTPException(status_code=422, detail=explain_error(exc)) from exc
    return Response(
        content=jpeg_bytes,
        media_type="image/jpeg",
        headers={"Cache-Control": "private, max-age=3600"},
    )


@router.get("/sessions/{session_id}/frames/{episode_index}/{camera_name:path}/{frame_index}")
async def stream_episode_frame(session_id: str, episode_index: int, camera_name: str, frame_index: int):
    manager = get_studio_manager()
    try:
        jpeg_bytes = await asyncio.to_thread(
            manager.get_frame_jpeg,
            session_id,
            episode_index,
            camera_name,
            frame_index,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return Response(
        content=jpeg_bytes,
        media_type="image/jpeg",
        headers={"Cache-Control": "private, max-age=3600"},
    )


@router.patch("/sessions/{session_id}/curation")
def patch_curation(session_id: str, request: CurationPatchRequest):
    try:
        segs_dict = None
        if request.segments is not None:
            segs_dict = {
                k: ([s.model_dump() for s in v] if v is not None else None)
                for k, v in request.segments.items()
            }
        repairs_dict = None
        if request.spike_repairs is not None:
            for repairs in request.spike_repairs.values():
                if repairs is not None:
                    for item in repairs:
                        if any(d < 0 for d in item.dims):
                            raise ValueError("spike_repairs.dims 必须是非负整数下标")
            repairs_dict = {
                k: ([r.model_dump() for r in v] if v is not None else None)
                for k, v in request.spike_repairs.items()
            }
        smooth_dict = None
        if request.smooth_configs is not None:
            smooth_dict = {
                k: (v.model_dump() if v is not None else None)
                for k, v in request.smooth_configs.items()
            }
        return _scrub_session_paths(get_studio_manager().update_curation(
            session_id,
            decisions=request.decisions,
            trims=request.trims,
            task_overrides=request.task_overrides,
            segments=segs_dict,
            spike_repairs=repairs_dict,
            lag_shifts=request.lag_shifts,
            smooth_configs=smooth_dict,
        ))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=422, detail=explain_error(exc)) from exc


@router.post("/sessions/{session_id}/batch-action")
def run_batch_action(session_id: str, request: BatchActionRequest):
    try:
        return _scrub_session_paths(get_studio_manager().batch_action(
            session_id,
            action=request.action,
            score_threshold=request.score_threshold,
            task_text=request.task_text,
            find_text=request.find_text,
            replace_text=request.replace_text,
            episode_indices=request.episode_indices,
        ))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=422, detail=explain_error(exc)) from exc


@router.get("/sessions/{session_id}/export-progress")
def get_export_progress(session_id: str):
    return get_studio_manager().get_export_progress(session_id)


@router.post("/sessions/{session_id}/export")
async def export_dataset(session_id: str, request: ExportRequest):
    manager = get_studio_manager()
    try:
        session = manager.get_session(session_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if not is_remote_browse_allowed():
        raise HTTPException(status_code=403, detail="远程监听模式下默认禁止向服务端磁盘导出数据（可通过 --allow-remote-browse 开启）")
    if request.output_dir and request.output_dir.strip():
        try:
            out_path = _guard_local_path(request.output_dir)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    else:
        ts_tag = datetime.now().strftime("%Y%m%d_%H%M%S")
        stamp = f"{safe_export_stem(session.root_path)}_curated_{ts_tag}_{uuid.uuid4().hex[:4]}"
        out_path = (Path(resolve_default_export_root()) / stamp).resolve()

    try:
        with get_desktop_lifecycle().busy_job_guard():
            return await asyncio.to_thread(
                manager.export_session,
                session_id,
                output_dir=out_path,
                mode=request.mode,
                subtask_mode=request.subtask_mode,
                min_frames=request.min_frames,
                skip_short=request.skip_short,
                val_ratio=request.val_ratio,
                accel_mode=request.accel_mode,
                video_preset=request.video_preset,
                video_crf=request.video_crf,
            )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=explain_error(exc)) from exc
    except (ValueError, OSError, RuntimeError, av.error.FFmpegError, pa.ArrowException) as exc:
        raise HTTPException(status_code=422, detail=explain_error(exc)) from exc


@router.post("/merge/probe")
async def probe_merge_endpoint(request: MergeProbeRequest):
    if not is_remote_browse_allowed():
        raise HTTPException(status_code=403, detail="远程监听模式下默认禁止向服务端磁盘写入合并数据（可通过 --allow-remote-browse 开启）")
    try:
        for src in request.sources:
            _guard_local_path(src)
        return await asyncio.to_thread(probe_merge_sources, request.sources)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=explain_error(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=explain_error(exc)) from exc
    except (ValueError, OSError, json.JSONDecodeError, pa.ArrowException, av.error.FFmpegError) as exc:
        raise HTTPException(status_code=422, detail=explain_error(exc)) from exc


@router.post("/merge/run")
async def run_merge_endpoint(request: MergeRunRequest):
    if not is_remote_browse_allowed():
        raise HTTPException(status_code=403, detail="远程监听模式下默认禁止向服务端磁盘写入合并数据（可通过 --allow-remote-browse 开启）")
    try:
        for src in request.sources:
            _guard_local_path(src)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if request.output_dir and request.output_dir.strip():
        try:
            out_path = _guard_local_path(request.output_dir)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    else:
        ts_tag = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = (Path(resolve_default_export_root()) / f"merged_{ts_tag}_{uuid.uuid4().hex[:4]}").resolve()
    try:
        remaps = {int(k): v for k, v in (request.camera_remaps or {}).items()}
        t_ov = {int(k): v for k, v in (request.task_overrides or {}).items()}
        with get_desktop_lifecycle().busy_job_guard():
            return await asyncio.to_thread(
                merge_lerobot_datasets,
                request.sources,
                output_dir=out_path,
                mode=request.mode,
                camera_remaps=remaps,
                task_overrides=t_ov,
                min_frames=request.min_frames,
                skip_short=request.skip_short,
                val_ratio=request.val_ratio,
                target_width=request.target_width,
                target_height=request.target_height,
            )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=explain_error(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=explain_error(exc)) from exc
    except (ValueError, TypeError, OSError, RuntimeError, av.error.FFmpegError, pa.ArrowException) as exc:
        raise HTTPException(status_code=422, detail=explain_error(exc)) from exc
