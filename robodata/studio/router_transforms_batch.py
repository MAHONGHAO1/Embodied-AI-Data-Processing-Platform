"""FastAPI sub-router for v1.8.0: Transform Toolbox, Multi-Format Export, and Batch Queue Pipeline."""

from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path
from typing import Any, Literal
import uuid

import av
from fastapi import APIRouter, HTTPException
import pyarrow as pa
from pydantic import BaseModel, Field

from ..errors import explain_error
from .async_jobs import get_async_job_registry
from .batch_queue import default_batch_template, get_batch_queue_manager, normalize_batch_template
from .desktop_window import get_desktop_lifecycle
from .engine import get_studio_manager
from .export_pipeline import format_export_progress
from .exporters_extra import export_dataset_multiformat
from .fs import is_remote_browse_allowed, safe_export_stem
from .router_schemas import _guard_local_path
from .settings import resolve_default_export_root

router_transforms_batch = APIRouter(prefix="/api/studio", tags=["studio-transforms-batch"])


def _check_local_path_allowed(raw: str | None) -> Path:
    return _guard_local_path(raw)


class TransformSpecModel(BaseModel):
    target_fps: int | None = Field(default=None, ge=1, le=240)
    resize_width: int | None = Field(default=None, ge=32, le=3840)
    resize_height: int | None = Field(default=None, ge=32, le=3840)
    crop_mode: Literal["none", "center"] = "none"
    unit_convert: Literal["none", "deg2rad", "rad2deg"] = "none"
    unit_dims: list[int] | None = None
    action_mode: Literal["keep", "abs_to_delta", "delta_to_abs"] = "keep"


class AdvancedExportRequest(BaseModel):
    output_dir: str | None = None
    export_format: Literal["lerobot_v3", "lerobot_v21", "aloha_hdf5"] = "lerobot_v3"
    mode: Literal["logical", "physical"] = "logical"
    subtask_mode: Literal["split_episodes", "dense_task_index"] = "split_episodes"
    min_frames: int | None = Field(default=None, ge=1, le=10000)
    skip_short: bool = True
    val_ratio: float = Field(default=0.0, ge=0.0, le=0.49)
    accel_mode: Literal["auto", "gpu", "cpu_mp", "cpu_compat", "compat"] | None = None
    video_preset: Literal["ultrafast", "veryfast", "fast"] | None = None
    video_crf: int | None = Field(default=None, ge=18, le=28)
    transforms: TransformSpecModel | None = None
    async_job: bool = False


class BatchQueueStartRequest(BaseModel):
    sources: list[str] = Field(min_length=1, max_length=64)
    output_root: str | None = None
    template: dict[str, Any] | None = None


class BatchTemplateValidateRequest(BaseModel):
    template: dict[str, Any]


@router_transforms_batch.post("/sessions/{session_id}/export-advanced")
async def export_advanced_endpoint(session_id: str, request: AdvancedExportRequest):
    manager = get_studio_manager()
    try:
        session = manager.get_session(session_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if not is_remote_browse_allowed():
        raise HTTPException(status_code=403, detail="远程监听模式下默认禁止向服务端磁盘导出数据（可通过 --allow-remote-browse 开启）")
    if request.output_dir and request.output_dir.strip():
        try:
            out_path = _check_local_path_allowed(request.output_dir)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    else:
        ts_tag = datetime.now().strftime("%Y%m%d_%H%M%S")
        suffix = {"lerobot_v3": "v3", "lerobot_v21": "v21", "aloha_hdf5": "aloha"}[request.export_format]
        stamp = f"{safe_export_stem(session.root_path)}_{suffix}_{ts_tag}_{uuid.uuid4().hex[:4]}"
        out_path = (Path(resolve_default_export_root()) / stamp).resolve()

    def _run_with_cb(cb):
        session_meta, ep_cache, ep_list, recipe_copy = session.export_inputs()
        return export_dataset_multiformat(
            source_root=session.root_path,
            output_dir=out_path,
            session_meta=session_meta,
            episodes_summary=ep_list,
            episodes_data=ep_cache,
            recipe=recipe_copy,
            export_format=request.export_format,
            mode=request.mode,
            subtask_mode=request.subtask_mode,
            min_frames=request.min_frames,
            skip_short=request.skip_short,
            val_ratio=request.val_ratio,
            accel_mode=request.accel_mode,
            video_preset=request.video_preset,
            video_crf=request.video_crf,
            transforms=request.transforms.model_dump() if request.transforms else None,
            progress_cb=cb,
        )

    if request.async_job:
        try:
            return get_async_job_registry().start_export_job(
                manager=manager,
                session_id=session_id,
                total_steps=len(session.episodes),
                run_export_fn=_run_with_cb,
                detail=request.export_format,
            )
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    def _run():
        def _on_prog(prog: dict[str, Any]) -> None:
            with manager._progress_lock:
                manager._export_progress[session_id] = format_export_progress(prog)

        _on_prog({"stage": "preparing", "total": len(session.episodes), "detail": request.export_format})
        try:
            return _run_with_cb(_on_prog)
        except BaseException:
            _on_prog({"stage": "error", "total": len(session.episodes)})
            raise
        finally:
            with manager._progress_lock:
                if session_id in manager._export_progress:
                    manager._export_progress[session_id]["active"] = False

    try:
        with get_desktop_lifecycle().busy_job_guard():
            return await asyncio.to_thread(_run)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=explain_error(exc)) from exc
    except (ValueError, OSError, RuntimeError, av.error.FFmpegError, pa.ArrowException) as exc:
        raise HTTPException(status_code=422, detail=explain_error(exc)) from exc


@router_transforms_batch.post("/sessions/{session_id}/export-cancel")
def cancel_export_endpoint(session_id: str):
    if not is_remote_browse_allowed():
        raise HTTPException(status_code=403, detail="远程监听模式下默认禁止取消服务端导出任务")
    return get_async_job_registry().cancel_export(session_id)


@router_transforms_batch.get("/batch-queue/template-default")
def get_default_batch_template():
    return {"template": default_batch_template()}


@router_transforms_batch.post("/batch-queue/template-validate")
def validate_batch_template(request: BatchTemplateValidateRequest):
    try:
        return {"template": normalize_batch_template(request.template)}
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router_transforms_batch.post("/batch-queue/start")
def start_batch_queue(request: BatchQueueStartRequest):
    if not is_remote_browse_allowed():
        raise HTTPException(status_code=403, detail="远程监听模式下默认禁止启动服务端本地路径批处理队列")
    try:
        return get_batch_queue_manager().start_job(
            sources=request.sources,
            output_root=request.output_root,
            template=request.template,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=explain_error(exc)) from exc
    except (ValueError, FileNotFoundError, OSError) as exc:
        raise HTTPException(status_code=422, detail=explain_error(exc)) from exc


@router_transforms_batch.get("/batch-queue")
def list_batch_queue():
    if not is_remote_browse_allowed():
        raise HTTPException(status_code=403, detail="远程监听模式下默认禁止访问服务端本地路径批处理队列")
    return {"jobs": get_batch_queue_manager().list_jobs()}


@router_transforms_batch.get("/batch-queue/{job_id}")
def get_batch_queue_job(job_id: str):
    if not is_remote_browse_allowed():
        raise HTTPException(status_code=403, detail="远程监听模式下默认禁止访问服务端本地路径批处理队列")
    try:
        return get_batch_queue_manager().get_job(job_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router_transforms_batch.post("/batch-queue/{job_id}/cancel")
def cancel_batch_queue_job(job_id: str):
    if not is_remote_browse_allowed():
        raise HTTPException(status_code=403, detail="远程监听模式下默认禁止取消服务端本地路径批处理队列")
    try:
        return get_batch_queue_manager().cancel_job(job_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
