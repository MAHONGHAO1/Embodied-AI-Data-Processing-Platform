"""Shareable curation recipe templates and strictly sequential background Batch Queue Pipeline."""

from __future__ import annotations

from collections import OrderedDict
from datetime import datetime, timezone
import math
from pathlib import Path
import queue
import tempfile
import threading
import time
from typing import Any
import uuid

from ..errors import explain_error
from .engine import StudioManager
from .exporters_extra import export_dataset_multiformat
from .fs import normalize_user_path, safe_export_stem, validate_local_or_nas_path
from .metrics import effective_episode_score_and_grade
from .settings import load_settings, normalize_accel_mode, resolve_default_export_root
from .transforms import VALID_EXPORT_FORMATS, normalize_transform_spec

MAX_BATCH_JOBS = 20
MAX_BATCH_SOURCES = 64


def _parse_bounded_float(val: Any, *, field: str, lo: float, hi: float) -> float:
    if isinstance(val, bool):
        raise ValueError(f"{field} 必须是有限数字")
    try:
        fv = float(val)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} 必须是有限数字") from exc
    if not math.isfinite(fv) or fv < lo or fv > hi:
        raise ValueError(f"{field} 必须在 {lo} 到 {hi} 之间")
    return fv


def default_batch_template() -> dict[str, Any]:
    cfg = load_settings(sync_env=False)
    return {
        "name": "Standard Clean & Export",
        "schema_version": "robodata-template-v1",
        "auto_clean": {
            "drop_bad": False,
            "trim_idle": True,
            "repair_spikes": True,
            "align_tail": True,
            "max_drop_ratio": 0.30,
        },
        "export": {
            "export_format": "lerobot_v3",
            "mode": "logical",
            "subtask_mode": "split_episodes",
            "min_frames": int(cfg.get("default_min_frames") or 16),
            "skip_short": True,
            "val_ratio": 0.0,
            "accel_mode": str(cfg.get("accel_mode") or "auto"),
            "transforms": normalize_transform_spec(None),
        },
    }


def normalize_batch_template(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Validate and normalize a shareable batch curation + export template."""
    tpl = default_batch_template()
    if not raw:
        return tpl
    if not isinstance(raw, dict):
        raise ValueError("模板必须是 JSON 对象")
    if isinstance(raw.get("name"), str) and raw["name"].strip():
        tpl["name"] = raw["name"].strip()[:80]

    ac = raw.get("auto_clean")
    if isinstance(ac, dict):
        for flag in ("drop_bad", "trim_idle", "repair_spikes", "align_tail"):
            if flag in ac:
                tpl["auto_clean"][flag] = bool(ac[flag])
        if "max_drop_ratio" in ac and ac["max_drop_ratio"] is not None:
            tpl["auto_clean"]["max_drop_ratio"] = _parse_bounded_float(
                ac["max_drop_ratio"], field="max_drop_ratio", lo=0.0, hi=1.0
            )

    ex = raw.get("export")
    if isinstance(ex, dict):
        fmt = str(ex.get("export_format") or "lerobot_v3").strip().lower()
        if fmt not in VALID_EXPORT_FORMATS:
            raise ValueError("模板 export_format 必须是 lerobot_v3、lerobot_v21 或 aloha_hdf5")
        tpl["export"]["export_format"] = fmt
        mode = str(ex.get("mode") or "logical").strip().lower()
        if mode not in {"logical", "physical"}:
            raise ValueError("模板 export.mode 必须是 logical 或 physical")
        tpl["export"]["mode"] = mode
        sm = str(ex.get("subtask_mode") or "split_episodes").strip().lower()
        if sm not in {"split_episodes", "dense_task_index"}:
            raise ValueError("模板 export.subtask_mode 必须是 split_episodes 或 dense_task_index")
        tpl["export"]["subtask_mode"] = sm
        if "min_frames" in ex and ex["min_frames"] is not None:
            if isinstance(ex["min_frames"], bool):
                raise ValueError("min_frames 必须是整数")
            mf = int(ex["min_frames"])
            if mf < 1 or mf > 10000:
                raise ValueError("min_frames 必须在 1 到 10000 之间")
            tpl["export"]["min_frames"] = mf
        if "skip_short" in ex:
            tpl["export"]["skip_short"] = bool(ex["skip_short"])
        if "val_ratio" in ex and ex["val_ratio"] is not None:
            tpl["export"]["val_ratio"] = _parse_bounded_float(ex["val_ratio"], field="val_ratio", lo=0.0, hi=0.49)
        if ex.get("accel_mode"):
            tpl["export"]["accel_mode"] = normalize_accel_mode(str(ex["accel_mode"]))
        tpl["export"]["transforms"] = normalize_transform_spec(ex.get("transforms"))

    return tpl


def _safe_slug(name: str, idx: int) -> str:
    return f"{safe_export_stem(name)}_{idx:02d}"


class BatchQueueManager:
    """Strictly sequential, fault-isolated multi-dataset curation & export pipeline."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._cancel_events: dict[str, threading.Event] = {}
        self._queue: queue.Queue[tuple[dict[str, Any], Path, dict[str, Any], threading.Event]] = queue.Queue()
        self._worker: threading.Thread | None = None

    def _ensure_worker_locked(self) -> None:
        if self._worker is None or not self._worker.is_alive():
            self._worker = threading.Thread(
                target=self._worker_loop,
                name="robodata-batch-worker",
                daemon=True,
            )
            self._worker.start()

    def _evict_finished_locked(self) -> None:
        """Evict only terminal jobs so running/queued jobs can never vanish with KeyError."""
        if len(self._jobs) <= MAX_BATCH_JOBS:
            return
        to_remove: list[str] = []
        for jid, job in self._jobs.items():
            if len(self._jobs) - len(to_remove) <= MAX_BATCH_JOBS:
                break
            if job["status"] not in {"queued", "running"}:
                to_remove.append(jid)
        for jid in to_remove:
            self._jobs.pop(jid, None)
            self._cancel_events.pop(jid, None)

    def start_job(
        self,
        *,
        sources: list[str],
        output_root: str | None = None,
        template: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not sources:
            raise ValueError("请至少提供一个待处理的数据集路径")
        if len(sources) > MAX_BATCH_SOURCES:
            raise ValueError(f"单次批处理队列最多支持 {MAX_BATCH_SOURCES} 个数据集")

        resolved_sources: list[str] = []
        seen: set[str] = set()
        for raw_s in sources:
            if not str(raw_s or "").strip():
                continue
            validate_local_or_nas_path(raw_s)
            p_obj = normalize_user_path(raw_s)
            validate_local_or_nas_path(str(p_obj))
            p = str(p_obj)
            if p not in seen:
                seen.add(p)
                resolved_sources.append(p)
        if not resolved_sources:
            raise ValueError("未找到有效的数据集路径")

        tpl = normalize_batch_template(template)
        ts_tag = datetime.now().strftime("%Y%m%d_%H%M%S")
        if output_root and str(output_root).strip():
            validate_local_or_nas_path(output_root)
            out_base = normalize_user_path(output_root)
            validate_local_or_nas_path(str(out_base))
        else:
            out_base = (Path(resolve_default_export_root()) / f"batch_{ts_tag}_{uuid.uuid4().hex[:4]}").resolve()

        # Prevent output root from equaling, containing, or being inside any input dataset
        for src in resolved_sources:
            sp = Path(src).resolve()
            if out_base == sp or out_base in sp.parents or sp in out_base.parents:
                raise ValueError(f"批量输出根目录不能与输入目录重合或互相包含：{sp}")

        job_id = f"bq_{uuid.uuid4().hex[:10]}"
        cancel_ev = threading.Event()
        job: dict[str, Any] = {
            "job_id": job_id,
            "status": "queued",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "finished_at": None,
            "output_root": str(out_base),
            "template": tpl,
            "total": len(resolved_sources),
            "completed": 0,
            "succeeded": 0,
            "failed": 0,
            "cancelled": False,
            "items": [
                {
                    "index": i,
                    "source": src,
                    "name": Path(src).name or src,
                    "status": "queued",
                    "output_dir": "",
                    "episodes_before": 0,
                    "episodes_after": 0,
                    "frames_exported": 0,
                    "avg_score_before": 0.0,
                    "avg_score_after": 0.0,
                    "elapsed_ms": 0.0,
                    "error": "",
                }
                for i, src in enumerate(resolved_sources)
            ],
        }
        with self._lock:
            self._jobs[job_id] = job
            self._cancel_events[job_id] = cancel_ev
            self._evict_finished_locked()
            self._ensure_worker_locked()
        self._queue.put((job, out_base, tpl, cancel_ev))
        return self.get_job(job_id)

    def _worker_loop(self) -> None:
        while True:
            job, out_base, tpl, cancel_ev = self._queue.get()
            try:
                self._run_job(job, out_base, tpl, cancel_ev)
            finally:
                self._queue.task_done()

    def _run_job(self, job: dict[str, Any], out_base: Path, tpl: dict[str, Any], cancel_ev: threading.Event) -> None:
        with self._lock:
            if cancel_ev.is_set() or job.get("cancelled"):
                for it in job["items"]:
                    it["status"] = "cancelled"
                job["cancelled"] = True
                job["status"] = "cancelled"
                job["finished_at"] = datetime.now(timezone.utc).isoformat()
                return
            job["status"] = "running"
        ac = tpl["auto_clean"]
        ex = tpl["export"]
        try:
            out_base.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            msg = explain_error(exc)
            with self._lock:
                for it in job["items"]:
                    it["status"] = "failed"
                    it["error"] = msg
                job["completed"] = len(job["items"])
                job["failed"] = len(job["items"])
                job["status"] = "completed_with_errors"
                job["finished_at"] = datetime.now(timezone.utc).isoformat()
            return

        # Isolated temporary recipe directory so batch runs NEVER read or clobber user's Studio recipes
        with tempfile.TemporaryDirectory(prefix="robodata_batch_recipes_") as tmp_recipe_dir:
            mgr = StudioManager(recipe_cache_root=Path(tmp_recipe_dir))
            with self._lock:
                items_count = len(job["items"])

            for idx in range(items_count):
                if cancel_ev.is_set():
                    with self._lock:
                        job["items"][idx]["status"] = "cancelled"
                    continue

                with self._lock:
                    src_path = job["items"][idx]["source"]
                    job["items"][idx]["status"] = "running"

                t0 = time.perf_counter()
                session = None
                try:
                    needs_deep = bool(ac.get("align_tail") or ac.get("drop_bad"))
                    session = mgr.open_dataset(
                        kind="local",
                        path=src_path,
                        start_deep_scan=needs_deep,
                        ignore_sidecar=True,
                    )
                    if needs_deep and session.deep_scan_status == "running":
                        deadline = time.perf_counter() + 60.0
                        while session.deep_scan_status == "running" and time.perf_counter() < deadline:
                            if cancel_ev.is_set():
                                session._cancelled = True
                                break
                            time.sleep(0.05)
                    sid = session.session_id
                    if ac.get("align_tail"):
                        mgr.batch_action(sid, action="align_tail_mismatches")
                    if ac.get("repair_spikes"):
                        mgr.batch_action(sid, action="repair_all_spikes")
                    if ac.get("trim_idle"):
                        mgr.batch_action(sid, action="adopt_all_trims")
                    if ac.get("drop_bad"):
                        with session._lock:
                            ep_vals = list(session.episodes.values())
                            bad_count = sum(
                                1
                                for ep in ep_vals
                                if (
                                    (sg := effective_episode_score_and_grade(ep, session.recipe))[0] < 60
                                    or sg[1] == "error"
                                )
                            )
                        ratio = bad_count / max(1, len(ep_vals))
                        if bad_count > 0 and ratio <= float(ac.get("max_drop_ratio", 0.30)):
                            mgr.batch_action(sid, action="drop_hard_errors")
                            mgr.batch_action(sid, action="drop_below_score", score_threshold=60)

                    session_meta, ep_cache, ep_list, recipe_copy = session.export_inputs()
                    out_dir = (out_base / _safe_slug(Path(src_path).name, idx)).resolve()
                    if out_dir.exists():
                        out_dir = (out_base / f"{_safe_slug(Path(src_path).name, idx)}_{uuid.uuid4().hex[:4]}").resolve()
                    res = export_dataset_multiformat(
                        source_root=session.root_path,
                        output_dir=out_dir,
                        session_meta=session_meta,
                        episodes_summary=ep_list,
                        episodes_data=ep_cache,
                        recipe=recipe_copy,
                        export_format=ex["export_format"],
                        mode=ex["mode"],
                        subtask_mode=ex["subtask_mode"],
                        min_frames=int(ex["min_frames"]),
                        skip_short=bool(ex["skip_short"]),
                        val_ratio=float(ex["val_ratio"]),
                        accel_mode=ex.get("accel_mode"),
                        transforms=ex.get("transforms"),
                    )
                    summ = res.get("summary") or {}
                    elapsed = round((time.perf_counter() - t0) * 1000.0, 1)
                    with self._lock:
                        it = job["items"][idx]
                        it.update({
                            "status": "done",
                            "output_dir": str(res["output_dir"]),
                            "episodes_before": int(summ.get("episodes_before", len(ep_list))),
                            "episodes_after": int(res.get("episodes_exported", 0)),
                            "frames_exported": int(res.get("frames_exported", 0)),
                            "avg_score_before": float(summ.get("avg_score_before", 0.0)),
                            "avg_score_after": float(summ.get("avg_score_after", 0.0)),
                            "elapsed_ms": elapsed,
                        })
                        job["completed"] += 1
                        job["succeeded"] += 1
                except Exception as exc:
                    elapsed = round((time.perf_counter() - t0) * 1000.0, 1)
                    with self._lock:
                        it = job["items"][idx]
                        it.update({"status": "failed", "elapsed_ms": elapsed, "error": explain_error(exc)})
                        job["completed"] += 1
                        job["failed"] += 1
                finally:
                    if session is not None:
                        session._cancelled = True
                        with session._lock:
                            session.episodes_cache.clear()
                            session._insights_cache = None
                        with mgr._lock:
                            mgr._sessions.pop(session.session_id, None)

        with self._lock:
            job["cancelled"] = cancel_ev.is_set()
            job["status"] = "cancelled" if cancel_ev.is_set() else ("done" if job["failed"] == 0 else "completed_with_errors")
            job["finished_at"] = datetime.now(timezone.utc).isoformat()

    def get_job(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise KeyError(f"找不到批处理任务：{job_id}")
            return {**job, "items": [dict(it) for it in job["items"]]}

    def list_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {**job, "items": [dict(it) for it in job["items"]]}
                for job in reversed(list(self._jobs.values()))
            ]

    def cancel_job(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
            ev = self._cancel_events.get(job_id)
            if job is None or ev is None:
                raise KeyError(f"找不到批处理任务：{job_id}")
            if job["status"] == "queued":
                ev.set()
                job["cancelled"] = True
                job["status"] = "cancelled"
                job["finished_at"] = datetime.now(timezone.utc).isoformat()
                for it in job["items"]:
                    if it.get("status") == "queued":
                        it["status"] = "cancelled"
            elif job["status"] == "running":
                ev.set()
                job["cancelled"] = True
        return self.get_job(job_id)


_BATCH_MANAGER: BatchQueueManager | None = None
_BATCH_SINGLETON_LOCK = threading.Lock()


def get_batch_queue_manager() -> BatchQueueManager:
    global _BATCH_MANAGER
    with _BATCH_SINGLETON_LOCK:
        if _BATCH_MANAGER is None:
            _BATCH_MANAGER = BatchQueueManager()
        return _BATCH_MANAGER
