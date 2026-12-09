"""Parallel camera H.264 encoder workers, zero-contention HDF5 readers, and Arrow vectorization helpers."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import queue
import threading
from typing import Any, Callable

import av
import numpy as np
import pyarrow as pa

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
    """Decode raw HDF5 payload inside the camera worker thread (or pass through pre-decoded RGB)."""
    if kind == "rgb":
        return payload
    if kind == "pf_compressed":
        raw = _extract_compressed_bytes(payload)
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


class CameraEncoderWorker:
    """Dedicated background decode+H.264-encode thread for one camera MP4 with bounded queue & online stats."""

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
        total_expected_frames: int,
        abort_event: threading.Event,
        queue_size: int = 32,
    ):
        self.cam = cam
        self.out_mp4 = out_mp4
        self.width = width
        self.height = height
        self.export_fps = export_fps
        self.preset = preset
        self.x264_threads = max(1, int(x264_threads))
        self.abort_event = abort_event
        self.stats_acc = OnlineRgbStatsAccumulator(max_samples=48, total_expected_frames=total_expected_frames)
        self._queue: queue.Queue[tuple[int, str, Any, str, str] | None] = queue.Queue(maxsize=max(2, queue_size))
        self.error: BaseException | None = None
        self._thread = threading.Thread(target=self._run, name=f"robodata-enc-{cam}", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def submit(
        self,
        pts: int,
        payload: Any,
        *,
        kind: str = "rgb",
        dataset_path: str = "",
        frame_label: str = "",
    ) -> None:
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

    def _run(self) -> None:
        container: av.container.OutputContainer | None = None
        try:
            container = av.open(str(self.out_mp4), mode="w")
            stream = container.add_stream("h264", rate=int(self.export_fps))
            stream.width = self.width
            stream.height = self.height
            stream.pix_fmt = "yuv420p"
            stream.options = {
                "preset": self.preset,
                "crf": "23",
                "g": str(int(self.export_fps)),
                "threads": str(self.x264_threads),
            }
            while True:
                if self.abort_event.is_set():
                    return
                try:
                    item = self._queue.get(timeout=0.1)
                except queue.Empty:
                    continue
                if item is None:
                    break
                pts, kind, payload, dpath, flabel = item
                rgb = _decode_queued_payload(kind, payload, dataset_path=dpath, frame_label=flabel)
                if self.stats_acc.should_sample(pts):
                    self.stats_acc.add_rgb(rgb)
                out_frame = av.VideoFrame.from_ndarray(rgb, format="rgb24")
                if out_frame.width != self.width or out_frame.height != self.height:
                    out_frame = out_frame.reformat(width=self.width, height=self.height, format="yuv420p")
                out_frame.pts = pts
                for pkt in stream.encode(out_frame):
                    container.mux(pkt)
            if not self.abort_event.is_set():
                for pkt in stream.encode():
                    container.mux(pkt)
        except BaseException as exc:
            self.error = exc
            self.abort_event.set()
        finally:
            if container is not None:
                try:
                    container.close()
                except Exception:
                    pass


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
    workers: dict[str, CameraEncoderWorker],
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
        # Single-threaded zero-contention HDF5 read (1 file open per frame across ALL cameras),
        # pushing compact raw bytes directly to per-camera parallel decode+encode workers.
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
        # Single file open per episode across ALL cameras; raw slices go straight to parallel camera workers.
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
