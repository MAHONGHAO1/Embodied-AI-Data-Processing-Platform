"""Parallel camera H.264 workers (thread + spawn multiprocess), zero-contention HDF5 readers & Arrow helpers."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import multiprocessing as mp
import os
from pathlib import Path
import queue
import threading
from typing import Any, Callable

import av
import numpy as np
import pyarrow as pa

from .export_accel import open_h264_output_stream
from .formats_common import _bytes_to_rgb, _get_h5py, _normalize_rgb_frame
from .hdf5_loader import Hdf5FrameProvider, decode_hdf5_raw_frame
from .hdf5_per_frame import PerFrameHdf5FrameProvider, _extract_compressed_bytes
from .lerobot_stats import OnlineRgbStatsAccumulator

_VALID_X264_PRESETS = {"ultrafast", "superfast", "veryfast", "faster", "fast", "medium"}


def idle_export_progress() -> dict[str, Any]:
    return {
        "active": False,
        "stage": "idle",
        "completed": 0,
        "total": 0,
        "completed_frames": 0,
        "total_frames": 0,
        "fps": 0.0,
        "eta_seconds": 0.0,
        "detail": "",
        "accel_label": "",
        "accel_label_en": "",
    }


def format_export_progress(prog: dict[str, Any]) -> dict[str, Any]:
    return {
        "active": prog.get("stage") != "done",
        "stage": str(prog.get("stage") or "exporting"),
        "completed": int(prog.get("completed") or 0),
        "total": int(prog.get("total") or 0),
        "completed_frames": int(prog.get("completed_frames") or 0),
        "total_frames": int(prog.get("total_frames") or 0),
        "fps": float(prog.get("fps") or 0.0),
        "eta_seconds": float(prog.get("eta_seconds") or 0.0),
        "detail": str(prog.get("detail") or ""),
        "accel_label": str(prog.get("accel_label") or ""),
        "accel_label_en": str(prog.get("accel_label_en") or ""),
    }


def resolve_video_preset() -> str:
    """Resolve H.264 x264 preset from ROBODATA_VIDEO_PRESET (default: veryfast)."""
    raw = os.getenv("ROBODATA_VIDEO_PRESET", "veryfast").strip().lower()
    return raw if raw in _VALID_X264_PRESETS else "veryfast"


def numpy_2d_to_arrow_list(mat: np.ndarray) -> pa.Array:
    """Zero-Python-loop conversion of (N, D) float32 ndarray to Arrow list<float32>."""
    arr = np.ascontiguousarray(mat, dtype=np.float32)
    if arr.ndim != 2:
        arr = arr.reshape(arr.shape[0], -1) if arr.ndim >= 1 else np.zeros((0, 0), dtype=np.float32)
    n_rows, dim = int(arr.shape[0]), int(arr.shape[1])
    if n_rows == 0:
        return pa.array([], type=pa.list_(pa.float32()))
    offsets = np.arange(n_rows + 1, dtype=np.int32) * dim
    values = pa.array(arr.reshape(-1), type=pa.float32())
    return pa.ListArray.from_arrays(pa.array(offsets, type=pa.int32()), values)


def _decode_queued_payload(kind: str, payload: Any, *, dataset_path: str = "", frame_label: str = "") -> np.ndarray:
    """Decode raw HDF5 payload inside the camera worker (or pass through pre-decoded RGB)."""
    if kind == "rgb":
        return payload
    if kind == "pf_compressed":
        raw = payload if isinstance(payload, bytes) else _extract_compressed_bytes(payload)
        if raw is None:
            raise ValueError(f"无法解析压缩图像帧 {dataset_path} ({frame_label})")
        return _bytes_to_rgb(raw)
    if kind == "pf_raw":
        arr = np.asarray(payload)
        if arr.ndim == 4 and arr.shape[0] == 1:
            arr = arr[0]
        return _normalize_rgb_frame(arr)
    if kind == "mf_compressed":
        return decode_hdf5_raw_frame(payload, compressed=True)
    if kind == "mf_raw":
        return decode_hdf5_raw_frame(payload, compressed=False)
    raise ValueError(f"未知的帧编码队列载荷类型：{kind}")


def _compact_ipc_payload(kind: str, payload: Any) -> Any:
    """Convert compressed HDF5 items into compact raw bytes before crossing process boundaries."""
    if kind == "pf_compressed" and not isinstance(payload, bytes):
        raw = _extract_compressed_bytes(payload)
        return raw if raw is not None else payload
    if kind == "mf_compressed" and not isinstance(payload, bytes):
        try:
            return bytes(payload) if isinstance(payload, (bytearray, memoryview)) else np.asarray(payload, dtype=np.uint8).tobytes()
        except Exception:
            return payload
    return payload


def _encode_loop_core(
    *,
    out_mp4: Path,
    width: int,
    height: int,
    export_fps: float,
    preset: str,
    x264_threads: int,
    preferred_codec: str,
    total_expected_frames: int,
    in_queue: Any,
    abort_event: Any,
) -> tuple[str, dict[str, Any] | None]:
    """Shared decode + online RGB stats + H.264 encode/mux loop for both thread and process workers."""
    stats_acc = OnlineRgbStatsAccumulator(max_samples=48, total_expected_frames=total_expected_frames)
    container: av.container.OutputContainer | None = None
    actual_codec = "libx264"
    try:
        container, stream, actual_codec = open_h264_output_stream(
            out_mp4,
            width=width,
            height=height,
            export_fps=export_fps,
            preset=preset,
            x264_threads=x264_threads,
            preferred_codec=preferred_codec,
        )
        while True:
            if abort_event.is_set():
                return actual_codec, None
            try:
                item = in_queue.get(timeout=0.1)
            except queue.Empty:
                continue
            if item is None:
                break
            batch = item if isinstance(item, list) else [item]
            for pts, kind, payload, dpath, flabel in batch:
                if abort_event.is_set():
                    return actual_codec, None
                rgb = _decode_queued_payload(kind, payload, dataset_path=dpath, frame_label=flabel)
                if stats_acc.should_sample(pts):
                    stats_acc.add_rgb(rgb)
                out_frame = av.VideoFrame.from_ndarray(rgb, format="rgb24")
                if out_frame.width != width or out_frame.height != height or actual_codec != "libx264":
                    out_frame = out_frame.reformat(width=width, height=height, format="yuv420p")
                out_frame.pts = pts
                for pkt in stream.encode(out_frame):
                    container.mux(pkt)
        if not abort_event.is_set():
            for pkt in stream.encode():
                container.mux(pkt)
        return actual_codec, (stats_acc.finalize() if stats_acc.sampled > 0 else None)
    finally:
        if container is not None:
            try:
                container.close()
            except Exception:
                pass


def _camera_process_entry(
    out_mp4_str: str,
    width: int,
    height: int,
    export_fps: float,
    preset: str,
    x264_threads: int,
    preferred_codec: str,
    total_expected_frames: int,
    in_queue: Any,
    result_queue: Any,
    abort_event: Any,
) -> None:
    """Top-level picklable entrypoint for per-camera spawn worker process (zero GIL contention)."""
    try:
        actual_codec, stats = _encode_loop_core(
            out_mp4=Path(out_mp4_str),
            width=width,
            height=height,
            export_fps=export_fps,
            preset=preset,
            x264_threads=x264_threads,
            preferred_codec=preferred_codec,
            total_expected_frames=total_expected_frames,
            in_queue=in_queue,
            abort_event=abort_event,
        )
        result_queue.put({"ok": True, "actual_codec": actual_codec, "stats": stats})
    except BaseException as exc:
        abort_event.set()
        try:
            result_queue.put({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
        except Exception:
            pass


class CameraEncoderWorker:
    """Dedicated background decode+H.264-encode thread for one camera MP4 with bounded queue & online stats."""

    is_process = False

    def __init__(
        self,
        cam: str,
        out_mp4: Path,
        *,
        width: int,
        height: int,
        export_fps: float,
        preset: str,
        x264_threads: int,
        preferred_codec: str = "libx264",
        total_expected_frames: int,
        abort_event: Any,
        queue_size: int = 32,
    ):
        self.cam = cam
        self.out_mp4 = out_mp4
        self.width = width
        self.height = height
        self.export_fps = export_fps
        self.preset = preset
        self.x264_threads = max(1, int(x264_threads))
        self.preferred_codec = preferred_codec
        self.total_expected_frames = total_expected_frames
        self.abort_event = abort_event
        self.actual_codec = "libx264"
        self._final_stats: dict[str, Any] | None = None
        self._queue: queue.Queue[tuple[int, str, Any, str, str] | None] = queue.Queue(maxsize=max(2, queue_size))
        self.error: BaseException | None = None
        self._thread = threading.Thread(target=self._run, name=f"robodata-enc-{cam}", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def submit(self, pts: int, payload: Any, *, kind: str = "rgb", dataset_path: str = "", frame_label: str = "") -> None:
        while True:
            if self.abort_event.is_set():
                if self.error is not None:
                    raise self.error
                raise RuntimeError(f"相机 {self.cam} 编码已中止")
            try:
                self._queue.put((pts, kind, payload, dataset_path, frame_label), timeout=0.1)
                return
            except queue.Full:
                continue

    def finish_signal(self) -> None:
        while not self.abort_event.is_set():
            try:
                self._queue.put(None, timeout=0.1)
                return
            except queue.Full:
                continue

    def join(self, timeout: float | None = None) -> None:
        if self._thread.is_alive():
            self._thread.join(timeout=timeout)

    def cleanup(self) -> None:
        pass

    def finalized_stats(self) -> dict[str, Any] | None:
        return self._final_stats

    def _run(self) -> None:
        try:
            self.actual_codec, self._final_stats = _encode_loop_core(
                out_mp4=self.out_mp4,
                width=self.width,
                height=self.height,
                export_fps=self.export_fps,
                preset=self.preset,
                x264_threads=self.x264_threads,
                preferred_codec=self.preferred_codec,
                total_expected_frames=self.total_expected_frames,
                in_queue=self._queue,
                abort_event=self.abort_event,
            )
        except BaseException as exc:
            self.error = exc
            self.abort_event.set()


class ProcessCameraEncoderWorker:
    """Dedicated spawn child process for one camera MP4 (true GIL-free parallel decode + H.264 encode)."""

    is_process = True

    def __init__(
        self,
        cam: str,
        out_mp4: Path,
        *,
        mp_ctx: Any,
        width: int,
        height: int,
        export_fps: float,
        preset: str,
        x264_threads: int,
        preferred_codec: str = "libx264",
        total_expected_frames: int,
        abort_event: Any,
        queue_size: int = 4,
        ipc_batch_size: int = 16,
    ):
        self.cam = cam
        self.out_mp4 = out_mp4
        self.abort_event = abort_event
        self.actual_codec = preferred_codec
        self._final_stats: dict[str, Any] | None = None
        self.error: BaseException | None = None
        self._ipc_batch_size = max(1, int(ipc_batch_size))
        self._pending: list[tuple[int, str, Any, str, str]] = []
        self._queue = mp_ctx.Queue(maxsize=max(2, queue_size))
        self._result_queue = mp_ctx.Queue(maxsize=2)
        self._proc = mp_ctx.Process(
            target=_camera_process_entry,
            args=(
                str(out_mp4),
                width,
                height,
                export_fps,
                preset,
                max(1, int(x264_threads)),
                preferred_codec,
                total_expected_frames,
                self._queue,
                self._result_queue,
                abort_event,
            ),
            name=f"robodata-mp-{cam}",
            daemon=True,
        )

    def start(self) -> None:
        self._proc.start()

    def _poll_result(self) -> None:
        try:
            res = self._result_queue.get_nowait()
        except queue.Empty:
            return
        if isinstance(res, dict):
            if res.get("ok"):
                self.actual_codec = str(res.get("actual_codec") or self.actual_codec)
                self._final_stats = res.get("stats")
            else:
                self.error = RuntimeError(f"相机 {self.cam} 子进程编码失败：{res.get('error', 'unknown error')}")
                self.abort_event.set()

    def _put_checked(self, item: Any) -> None:
        while True:
            self._poll_result()
            if self.abort_event.is_set():
                if self.error is not None:
                    raise self.error
                raise RuntimeError(f"相机 {self.cam} 编码已中止")
            if not self._proc.is_alive():
                self._poll_result()
                if self.error is not None:
                    raise self.error
                raise RuntimeError(f"相机 {self.cam} 编码子进程异常退出 (exitcode={self._proc.exitcode})")
            try:
                self._queue.put(item, timeout=0.1)
                return
            except queue.Full:
                continue

    def submit(self, pts: int, payload: Any, *, kind: str = "rgb", dataset_path: str = "", frame_label: str = "") -> None:
        compact = _compact_ipc_payload(kind, payload)
        self._pending.append((pts, kind, compact, dataset_path, frame_label))
        if len(self._pending) >= self._ipc_batch_size:
            batch = self._pending
            self._pending = []
            self._put_checked(batch)

    def finish_signal(self) -> None:
        if self._pending and not self.abort_event.is_set() and self._proc.is_alive():
            batch = self._pending
            self._pending = []
            try:
                self._put_checked(batch)
            except Exception:
                return
        while not self.abort_event.is_set() and self._proc.is_alive():
            try:
                self._queue.put(None, timeout=0.1)
                return
            except queue.Full:
                continue

    def join(self, timeout: float | None = None) -> None:
        if self._proc.is_alive():
            self._proc.join(timeout=timeout)
        if self._proc.is_alive():
            self._proc.terminate()
            self._proc.join(timeout=2.0)
        self._poll_result()
        if self.error is None and not self.abort_event.is_set() and self._proc.exitcode not in (None, 0):
            self.error = RuntimeError(f"相机 {self.cam} 编码子进程异常退出 (exitcode={self._proc.exitcode})")

    def cleanup(self) -> None:
        if self._proc.is_alive():
            try:
                self._proc.terminate()
                self._proc.join(timeout=2.0)
            except Exception:
                pass
        for q in (self._queue, self._result_queue):
            try:
                q.cancel_join_thread()
            except Exception:
                pass
            try:
                q.close()
            except Exception:
                pass

    def finalized_stats(self) -> dict[str, Any] | None:
        return self._final_stats


def start_frame_encoder_workers(
    *,
    cameras: list[str],
    phys_dims: dict[str, tuple[int, int]],
    target: Path,
    export_fps: float,
    video_preset: str,
    x264_threads: int,
    total_planned_frames: int,
    plan: dict[str, Any],
) -> tuple[dict[str, Any], Any, str | None]:
    """Start adaptive multiprocess (or thread) camera workers, falling back seamlessly to threads on spawn error."""
    preferred_codec = str(plan.get("preferred_codec") or "libx264")
    use_mp = bool(plan.get("use_multiprocess"))
    max_procs = int(plan.get("max_process_workers") or 0)

    if use_mp and max_procs > 0:
        mp_ctx = mp.get_context("spawn")
        mp_abort = mp_ctx.Event()
        workers: dict[str, Any] = {}
        try:
            for idx, cam in enumerate(cameras):
                w, h = phys_dims[cam]
                out_mp4 = target / "videos" / cam / "chunk-000" / "file-000.mp4"
                if idx < max_procs:
                    worker: Any = ProcessCameraEncoderWorker(
                        cam,
                        out_mp4,
                        mp_ctx=mp_ctx,
                        width=w,
                        height=h,
                        export_fps=export_fps,
                        preset=video_preset,
                        x264_threads=x264_threads,
                        preferred_codec=preferred_codec,
                        total_expected_frames=total_planned_frames,
                        abort_event=mp_abort,
                    )
                else:
                    worker = CameraEncoderWorker(
                        cam,
                        out_mp4,
                        width=w,
                        height=h,
                        export_fps=export_fps,
                        preset=video_preset,
                        x264_threads=x264_threads,
                        preferred_codec=preferred_codec,
                        total_expected_frames=total_planned_frames,
                        abort_event=mp_abort,
                    )
                worker.start()
                workers[cam] = worker
            return workers, mp_abort, None
        except Exception:
            mp_abort.set()
            for w_obj in workers.values():
                w_obj.join(timeout=2.0)
                w_obj.cleanup()
            workers.clear()
            runtime_fallback = "multiprocess_spawn_failed"
    else:
        runtime_fallback = None

    thread_abort = threading.Event()
    workers = {}
    for cam in cameras:
        w, h = phys_dims[cam]
        out_mp4 = target / "videos" / cam / "chunk-000" / "file-000.mp4"
        worker = CameraEncoderWorker(
            cam,
            out_mp4,
            width=w,
            height=h,
            export_fps=export_fps,
            preset=video_preset,
            x264_threads=x264_threads,
            preferred_codec=preferred_codec,
            total_expected_frames=total_planned_frames,
            abort_event=thread_abort,
        )
        worker.start()
        workers[cam] = worker
    return workers, thread_abort, runtime_fallback


def _can_use_per_frame_batch(providers: dict[str, Any], cameras: list[str]) -> bool:
    if not cameras:
        return False
    first = providers.get(cameras[0])
    if not isinstance(first, PerFrameHdf5FrameProvider):
        return False
    ref_files = first.frame_files
    return all(
        isinstance(providers.get(c), PerFrameHdf5FrameProvider)
        and (providers[c].frame_files is ref_files or providers[c].frame_files == ref_files)
        for c in cameras[1:]
    )


def _can_use_multi_frame_hdf5_batch(providers: dict[str, Any], cameras: list[str]) -> bool:
    if not cameras:
        return False
    first = providers.get(cameras[0])
    if not isinstance(first, Hdf5FrameProvider):
        return False
    ref_path = first.file_path
    return all(
        isinstance(providers.get(c), Hdf5FrameProvider) and providers[c].file_path == ref_path
        for c in cameras[1:]
    )


def dispatch_episode_frames(
    *,
    cameras: list[str],
    frame_providers: dict[str, Any],
    workers: dict[str, Any],
    io_pool: ThreadPoolExecutor | None,
    t_in: int,
    seg_len: int,
    global_frame: int,
    batch_size: int,
    check_errors: Callable[[], None],
    on_batch_done: Callable[[int], None],
) -> None:
    """Feed camera encoder workers without HDF5 lock contention while decoding+encoding in parallel."""
    if not cameras or seg_len <= 0:
        return

    if _can_use_per_frame_batch(frame_providers, cameras):
        h5py = _get_h5py()
        ref_files = frame_providers[cameras[0]].frame_files
        cam_specs = [
            (
                cam,
                frame_providers[cam].dataset_path,
                bool(frame_providers[cam].compressed),
                "pf_compressed" if frame_providers[cam].compressed else "pf_raw",
            )
            for cam in cameras
        ]
        for local_f in range(seg_len):
            check_errors()
            src_f = t_in + local_f
            fpath = ref_files[src_f]
            raw_items: list[tuple[str, str, str, Any]] = []
            with h5py.File(fpath, "r") as hf:
                for cam, dpath, compressed, kind in cam_specs:
                    if dpath not in hf:
                        raise ValueError(f"帧文件 {fpath.name} 缺少相机字段 {dpath}")
                    ds = hf[dpath]
                    if ds.ndim == 0:
                        item = ds[()]
                    elif ds.ndim >= 1 and ds.shape[0] == 1 and (compressed or ds.ndim == 4):
                        item = ds[0]
                    else:
                        item = ds[:]
                    raw_items.append((cam, dpath, kind, item))
            pts = global_frame + local_f
            for cam, dpath, kind, item in raw_items:
                workers[cam].submit(pts, item, kind=kind, dataset_path=dpath, frame_label=fpath.name)
            if (local_f + 1) % 8 == 0 or (local_f + 1) == seg_len:
                on_batch_done(global_frame + local_f + 1)
        return

    if _can_use_multi_frame_hdf5_batch(frame_providers, cameras):
        h5py = _get_h5py()
        ep_file = frame_providers[cameras[0]].file_path
        cam_specs_mf = [
            (
                cam,
                frame_providers[cam].dataset_path,
                "mf_compressed" if frame_providers[cam].compressed else "mf_raw",
            )
            for cam in cameras
        ]
        with h5py.File(ep_file, "r") as hf:
            dsets = {cam: (hf[dpath], dpath, kind) for cam, dpath, kind in cam_specs_mf}
            for local_f in range(seg_len):
                check_errors()
                src_f = t_in + local_f
                pts = global_frame + local_f
                for cam in cameras:
                    ds, dpath, kind = dsets[cam]
                    workers[cam].submit(pts, ds[src_f], kind=kind, dataset_path=dpath, frame_label=ep_file.name)
                if (local_f + 1) % 8 == 0 or (local_f + 1) == seg_len:
                    on_batch_done(global_frame + local_f + 1)
        return

    # Generic FrameProvider path (MCAP, RLDS, ROS 1 bag, or mixed providers)
    def _read_generic(args: tuple[str, int]) -> np.ndarray:
        return frame_providers[args[0]].get_rgb(args[1])

    n_cams = len(cameras)
    for b_start in range(0, seg_len, batch_size):
        check_errors()
        b_end = min(seg_len, b_start + batch_size)
        read_tasks = [
            (cam, t_in + local_f)
            for local_f in range(b_start, b_end)
            for cam in cameras
        ]
        decoded_flat = (
            list(io_pool.map(_read_generic, read_tasks))
            if (io_pool is not None and len(read_tasks) > 1)
            else [_read_generic(t) for t in read_tasks]
        )
        for offset in range(b_end - b_start):
            pts = global_frame + b_start + offset
            base = offset * n_cams
            for ci, cam in enumerate(cameras):
                workers[cam].submit(pts, decoded_flat[base + ci], kind="rgb")
        on_batch_done(global_frame + b_end)
