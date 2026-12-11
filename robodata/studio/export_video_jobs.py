"""Thread & spawn-multiprocess per-camera H.264 encoder workers with first-frame HW fallback."""

from __future__ import annotations

from pathlib import Path
import queue
import threading
import time
from typing import Any

import av
import numpy as np

from .formats_common import _bytes_to_rgb, _normalize_rgb_frame
from .hdf5_loader import decode_hdf5_raw_frame
from .hdf5_per_frame import _extract_compressed_bytes
from .lerobot_stats import OnlineRgbStatsAccumulator
from .logging_utils import get_studio_logger

logger = get_studio_logger(__name__)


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


def _fallback_open_x264(
    out_mp4: Path,
    *,
    container: av.container.OutputContainer | None,
    width: int,
    height: int,
    export_fps: float,
    preset: str,
    x264_threads: int,
    video_crf: int,
) -> tuple[av.container.OutputContainer, av.video.stream.VideoStream, str]:
    if container is not None:
        try:
            container.close()
        except Exception as close_exc:
            logger.debug("Process worker fallback close ignored: %s", close_exc)
    try:
        out_mp4.unlink(missing_ok=True)
    except OSError:
        logger.debug("Failed to unlink partial MP4 during HW fallback: %s", out_mp4)
    from . import export_pipeline as _ep

    return _ep.open_h264_output_stream(
        out_mp4, width=width, height=height, export_fps=export_fps,
        preset=preset, x264_threads=x264_threads, video_crf=video_crf, preferred_codec="libx264",
    )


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
    from . import export_pipeline as _ep

    try:
        container, stream, actual_codec = _ep.open_h264_output_stream(
            out_mp4, width=width, height=height, export_fps=export_fps,
            preset=preset, x264_threads=x264_threads, video_crf=video_crf,
            preferred_codec=preferred_codec, preferred_opts=preferred_opts,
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
                    try:
                        for pkt in stream.encode(out_frame):
                            container.mux(pkt)
                    except Exception:
                        container, stream, actual_codec = _fallback_open_x264(
                            out_mp4, container=container, width=width, height=height,
                            export_fps=export_fps, preset=preset, x264_threads=x264_threads, video_crf=video_crf,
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
            except Exception as close_exc:
                logger.debug("Process worker final close ignored: %s", close_exc)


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
        except Exception as put_exc:
            logger.debug("Result queue error push failed: %s", put_exc)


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
    except Exception as term_exc:
        logger.debug("Worker terminate ignored: %s", term_exc)
    if proc.is_alive():
        try:
            proc.kill()
            proc.join(timeout=1.0)
        except Exception as kill_exc:
            logger.debug("Worker kill ignored: %s", kill_exc)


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
            except Exception as q_exc:
                logger.debug("Queue cancel_join_thread ignored: %s", q_exc)
            try:
                q.close()
            except Exception as q_exc:
                logger.debug("Queue close ignored: %s", q_exc)

    def finalized_stats(self) -> dict[str, Any] | None:
        return self._final_stats
