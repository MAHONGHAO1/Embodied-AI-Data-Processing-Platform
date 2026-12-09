"""Parallel camera H.264 workers (thread + spawn multiprocess), zero-contention HDF5 readers & Arrow helpers."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import multiprocessing as mp
from pathlib import Path
import queue
import threading
import time
from typing import Any, Callable

import av
import numpy as np

from .export_accel import (
    format_export_progress,
    idle_export_progress,
    numpy_2d_to_arrow_list,
    open_h264_output_stream,
    resolve_video_preset,
)
from .formats_common import _bytes_to_rgb, _get_h5py, _normalize_rgb_frame
from .hdf5_loader import Hdf5FrameProvider, decode_hdf5_raw_frame
from .hdf5_per_frame import PerFrameHdf5FrameProvider, _extract_compressed_bytes
from .lerobot_stats import OnlineRgbStatsAccumulator

__all__ = [
    "CameraEncoderWorker",
    "ProcessCameraEncoderWorker",
    "dispatch_episode_frames",
    "finalize_frame_encoder_workers",
    "format_export_progress",
    "has_compressed_hdf5_providers",
    "idle_export_progress",
    "numpy_2d_to_arrow_list",
    "resolve_video_preset",
    "resolve_worker_error",
    "start_frame_encoder_workers",
]


def has_compressed_hdf5_providers(
    episodes_data: dict[int, dict[str, Any]],
    kept_plan: list[tuple[int, int, int, list[str], dict[str, Any]]],
    cameras: list[str],
) -> bool:
    """True when frame providers are compressed HDF5 streams (where child processes offload GIL JPEG decode)."""
    if not kept_plan or not cameras:
        return False
    first_ep = episodes_data.get(kept_plan[0][0]) or {}
    providers = first_ep.get("frame_providers") or {}
    return any(
        isinstance(providers.get(cam), (PerFrameHdf5FrameProvider, Hdf5FrameProvider))
        and bool(getattr(providers.get(cam), "compressed", False))
        for cam in cameras
    )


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


def _make_encoded_frame(rgb: np.ndarray, width: int, height: int, *, force_yuv: bool, pts: int) -> av.VideoFrame:
    out_frame = av.VideoFrame.from_ndarray(rgb, format="rgb24")
    if out_frame.width != width or out_frame.height != height or force_yuv:
        out_frame = out_frame.reformat(width=width, height=height, format="yuv420p")
    out_frame.pts = pts
    return out_frame


def _encode_loop_core(
    *,
    out_mp4: Path,
    width: int,
    height: int,
    export_fps: float,
    preset: str,
    x264_threads: int,
    video_crf: int = 23,
    preferred_codec: str,
    preferred_opts: dict[str, str] | None,
    total_expected_frames: int,
    in_queue: Any,
    abort_event: Any,
) -> tuple[str, dict[str, Any] | None]:
    """Shared decode + online RGB stats + H.264 encode/mux loop with first-frame HW fallback."""
    stats_acc = OnlineRgbStatsAccumulator(max_samples=48, total_expected_frames=total_expected_frames)
    container: av.container.OutputContainer | None = None
    actual_codec = "libx264"
    encoded_frames = 0
    try:
        container, stream, actual_codec = open_h264_output_stream(
            out_mp4,
            width=width,
            height=height,
            export_fps=export_fps,
            preset=preset,
            x264_threads=x264_threads,
            video_crf=video_crf,
            preferred_codec=preferred_codec,
            preferred_opts=preferred_opts,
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
                out_frame = _make_encoded_frame(rgb, width, height, force_yuv=(actual_codec != "libx264"), pts=pts)
                if encoded_frames == 0 and actual_codec != "libx264":
                    # Some NVENC/VideoToolbox drivers open lazily and fail only on frame 0 encode()
                    try:
                        for pkt in stream.encode(out_frame):
                            container.mux(pkt)
                    except Exception:
                        try:
                            container.close()
                        except Exception:
                            pass
                        container = None
                        try:
                            out_mp4.unlink(missing_ok=True)
                        except OSError:
                            pass
                        container, stream, actual_codec = open_h264_output_stream(
                            out_mp4,
                            width=width,
                            height=height,
                            export_fps=export_fps,
                            preset=preset,
                            x264_threads=x264_threads,
                            video_crf=video_crf,
                            preferred_codec="libx264",
                        )
                        retry_frame = _make_encoded_frame(rgb, width, height, force_yuv=False, pts=pts)
                        for pkt in stream.encode(retry_frame):
                            container.mux(pkt)
                else:
                    for pkt in stream.encode(out_frame):
                        container.mux(pkt)
                encoded_frames += 1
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
    video_crf: int,
    preferred_codec: str,
    preferred_opts: dict[str, str] | None,
    total_expected_frames: int,
    in_queue: Any,
    result_queue: Any,
    abort_event: Any,
) -> None:
    """Top-level picklable entrypoint for per-camera spawn worker process (zero GIL contention)."""
    try:
        actual_codec, stats = _encode_loop_core(
            out_mp4=Path(out_mp4_str), width=width, height=height, export_fps=export_fps,
            preset=preset, x264_threads=x264_threads, video_crf=video_crf,
            preferred_codec=preferred_codec, preferred_opts=preferred_opts,
            total_expected_frames=total_expected_frames, in_queue=in_queue, abort_event=abort_event,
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
        video_crf: int = 23,
        preferred_codec: str = "libx264",
        preferred_opts: dict[str, str] | None = None,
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
        self.video_crf = int(video_crf)
        self.preferred_codec = preferred_codec
        self.preferred_opts = preferred_opts
        self.total_expected_frames = total_expected_frames
        self.abort_event = abort_event
        self.actual_codec = "libx264"
        self._final_stats: dict[str, Any] | None = None
        self._queue: queue.Queue[tuple[int, str, Any, str, str] | None] = queue.Queue(maxsize=max(2, queue_size))
        self.error: BaseException | None = None
        self._thread = threading.Thread(target=self._run, name=f"robodata-enc-{cam}", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def poll_error(self) -> BaseException | None:
        return self.error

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
                out_mp4=self.out_mp4, width=self.width, height=self.height,
                export_fps=self.export_fps, preset=self.preset, x264_threads=self.x264_threads,
                video_crf=self.video_crf, preferred_codec=self.preferred_codec,
                preferred_opts=self.preferred_opts, total_expected_frames=self.total_expected_frames,
                in_queue=self._queue, abort_event=self.abort_event,
            )
        except BaseException as exc:
            self.error = exc
            self.abort_event.set()


def _terminate_then_kill(proc: Any) -> None:
    """Reliably terminate a hung child process across Windows & POSIX (SIGTERM -> SIGKILL)."""
    if not proc.is_alive():
        return
    try:
        proc.terminate()
        proc.join(timeout=2.0)
    except Exception:
        pass
    if proc.is_alive():
        try:
            proc.kill()
            proc.join(timeout=1.0)
        except Exception:
            pass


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
        video_crf: int = 23,
        preferred_codec: str = "libx264",
        preferred_opts: dict[str, str] | None = None,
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
        self._result_received = False
        self.error: BaseException | None = None
        self._ipc_batch_size = max(1, int(ipc_batch_size))
        self._pending: list[tuple[int, str, Any, str, str]] = []
        self._queue = mp_ctx.Queue(maxsize=max(2, queue_size))
        self._result_queue = mp_ctx.Queue(maxsize=2)
        self._proc = mp_ctx.Process(
            target=_camera_process_entry,
            args=(
                str(out_mp4), width, height, export_fps, preset,
                max(1, int(x264_threads)), int(video_crf), preferred_codec, preferred_opts,
                total_expected_frames, self._queue, self._result_queue, abort_event,
            ),
            name=f"robodata-mp-{cam}",
            daemon=True,
        )

    def start(self) -> None:
        self._proc.start()

    def _poll_result(self, timeout: float = 0.0) -> bool:
        if self._result_received:
            return True
        try:
            res = self._result_queue.get(timeout=timeout) if timeout > 0 else self._result_queue.get_nowait()
        except (queue.Empty, ValueError, OSError):
            return False
        self._result_received = True
        if isinstance(res, dict):
            if res.get("ok"):
                self.actual_codec = str(res.get("actual_codec") or self.actual_codec)
                self._final_stats = res.get("stats")
            else:
                self.error = RuntimeError(f"相机 {self.cam} 子进程编码失败：{res.get('error', 'unknown error')}")
                self.abort_event.set()
        return True

    def poll_error(self) -> BaseException | None:
        self._poll_result()
        return self.error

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
        entry = (pts, kind, compact, dataset_path, frame_label)
        # Never accumulate 16 large uncompressed ndarrays in RAM; flush immediately for non-bytes payloads
        if not isinstance(compact, bytes):
            if self._pending:
                prev = self._pending
                self._pending = []
                self._put_checked(prev)
            self._put_checked([entry])
            return
        self._pending.append(entry)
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
            except BaseException as exc:
                self.error = self.error or exc
                self.abort_event.set()
                return
        while not self.abort_event.is_set() and self._proc.is_alive():
            try:
                self._queue.put(None, timeout=0.1)
                return
            except queue.Full:
                continue
            except BaseException as exc:
                self.error = self.error or exc
                self.abort_event.set()
                return

    def join(self, timeout: float | None = None) -> None:
        # Drain _result_queue BEFORE waiting on proc.join() to prevent mp.Queue pipe deadlock
        deadline = (time.perf_counter() + timeout) if timeout is not None else None
        while not self._result_received and self._proc.is_alive():
            wait_s = 0.1
            if deadline is not None:
                rem = deadline - time.perf_counter()
                if rem <= 0:
                    break
                wait_s = min(0.1, rem)
            self._poll_result(timeout=wait_s)
        rem_join = max(0.0, deadline - time.perf_counter()) if deadline is not None else None
        if self._proc.is_alive():
            self._proc.join(timeout=rem_join)
        if self._proc.is_alive():
            _terminate_then_kill(self._proc)
        self._poll_result()
        if self.error is None and not self.abort_event.is_set() and self._proc.exitcode not in (None, 0):
            self.error = RuntimeError(f"相机 {self.cam} 编码子进程异常退出 (exitcode={self._proc.exitcode})")

    def cleanup(self) -> None:
        _terminate_then_kill(self._proc)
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


def resolve_worker_error(workers: dict[str, Any], fallback_exc: BaseException | None = None) -> BaseException | None:
    """Poll all workers so root-cause child errors are never masked by a sibling's abort_event error."""
    for worker in workers.values():
        err = worker.poll_error()
        if err is not None:
            return err
    return fallback_exc


def start_frame_encoder_workers(
    *,
    cameras: list[str],
    phys_dims: dict[str, tuple[int, int]],
    target: Path,
    export_fps: float,
    video_preset: str,
    x264_threads: int,
    video_crf: int = 23,
    total_planned_frames: int,
    plan: dict[str, Any],
) -> tuple[dict[str, Any], Any, str | None]:
    """Start adaptive multiprocess (or thread) camera workers, falling back cleanly to threads on spawn error."""
    pref_codecs = plan.get("preferred_codecs") or {}
    pref_opts_map = plan.get("preferred_opts") or {}
    default_codec = str(plan.get("preferred_codec") or "libx264")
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
                cam_codec = str(pref_codecs.get(cam) or default_codec)
                cam_opts = pref_opts_map.get(cam)
                if idx < max_procs:
                    worker: Any = ProcessCameraEncoderWorker(
                        cam, out_mp4, mp_ctx=mp_ctx, width=w, height=h, export_fps=export_fps,
                        preset=video_preset, x264_threads=x264_threads, video_crf=video_crf,
                        preferred_codec=cam_codec, preferred_opts=cam_opts,
                        total_expected_frames=total_planned_frames, abort_event=mp_abort,
                    )
                else:
                    worker = CameraEncoderWorker(
                        cam, out_mp4, width=w, height=h, export_fps=export_fps,
                        preset=video_preset, x264_threads=x264_threads, video_crf=video_crf,
                        preferred_codec=cam_codec, preferred_opts=cam_opts,
                        total_expected_frames=total_planned_frames, abort_event=mp_abort,
                    )
                # Register BEFORE start() so partial start failure always cleans up allocated mp.Queues
                workers[cam] = worker
                worker.start()
            return workers, mp_abort, None
        except Exception:
            mp_abort.set()
            for w_obj in workers.values():
                try:
                    w_obj.join(timeout=2.0)
                except Exception:
                    pass
                w_obj.cleanup()
            workers.clear()
            runtime_fallback = "multiprocess_spawn_failed"
    else:
        runtime_fallback = None

    thread_abort = threading.Event()
    workers = {}
    try:
        for cam in cameras:
            w, h = phys_dims[cam]
            out_mp4 = target / "videos" / cam / "chunk-000" / "file-000.mp4"
            worker = CameraEncoderWorker(
                cam, out_mp4, width=w, height=h, export_fps=export_fps,
                preset=video_preset, x264_threads=x264_threads, video_crf=video_crf,
                preferred_codec=str(pref_codecs.get(cam) or default_codec),
                preferred_opts=pref_opts_map.get(cam),
                total_expected_frames=total_planned_frames,
                abort_event=thread_abort,
            )
            workers[cam] = worker
            worker.start()
    except Exception:
        thread_abort.set()
        for w_obj in workers.values():
            w_obj.join(timeout=2.0)
        raise
    return workers, thread_abort, runtime_fallback


def finalize_frame_encoder_workers(
    workers: dict[str, Any],
) -> tuple[dict[str, str], dict[str, dict[str, Any]]]:
    """Signal EOF, join all frame workers cleanly, raise root-cause error if any, and collect codecs+stats."""
    for worker in workers.values():
        worker.finish_signal()
    for worker in workers.values():
        worker.join()
    root_err = resolve_worker_error(workers)
    if root_err is not None:
        raise root_err
    actual_codecs: dict[str, str] = {}
    precomputed_stats: dict[str, dict[str, Any]] = {}
    for cam, worker in workers.items():
        actual_codecs[cam] = str(getattr(worker, "actual_codec", "libx264"))
        st = worker.finalized_stats()
        if st is not None:
            precomputed_stats[cam] = st
        worker.cleanup()
    workers.clear()
    return actual_codecs, precomputed_stats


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
        read_tasks = [(cam, t_in + local_f) for local_f in range(b_start, b_end) for cam in cameras]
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
