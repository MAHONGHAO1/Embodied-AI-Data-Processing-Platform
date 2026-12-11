"""Pure-Python ROS 1 Bag V2.0 header parser and genpy binary message decoders."""

from __future__ import annotations

import struct

import numpy as np

from .formats_common import _bytes_to_rgb, _normalize_rgb_frame


def _parse_bag_header_fields(raw: bytes | memoryview) -> dict[str, bytes]:
    mv = raw if isinstance(raw, memoryview) else memoryview(raw)
    pos = 0
    end = len(mv)
    fields: dict[str, bytes] = {}
    while pos + 4 <= end:
        flen = struct.unpack_from("<I", mv, pos)[0]
        pos += 4
        fend = pos + flen
        if fend > end:
            break
        chunk = bytes(mv[pos:fend])
        eq = chunk.find(b"=")
        if eq > 0:
            fields[chunk[:eq].decode("ascii", errors="ignore")] = chunk[eq + 1 :]
        pos = fend
    return fields


def _skip_std_header(mv: memoryview, pos: int) -> tuple[int, int]:
    """Skip `std_msgs/Header` (seq u32, secs u32, nsecs u32, frame_id str) -> (next_pos, stamp_ns)."""
    if pos + 16 > len(mv):
        raise ValueError("Truncated ROS 1 std_msgs/Header")
    _seq, secs, nsecs, fid_len = struct.unpack_from("<IIII", mv, pos)
    pos += 16 + fid_len
    return pos, int(secs) * 1_000_000_000 + int(nsecs)


def _decode_ros1_numeric_msg(payload: bytes | memoryview, msg_type: str) -> tuple[np.ndarray | None, list[str]]:
    mv = payload if isinstance(payload, memoryview) else memoryview(payload)
    end = len(mv)
    try:
        if "JointState" in msg_type:
            pos, _ = _skip_std_header(mv, 0)
            name_cnt = struct.unpack_from("<I", mv, pos)[0]
            pos += 4
            names: list[str] = []
            for _ in range(name_cnt):
                slen = struct.unpack_from("<I", mv, pos)[0]
                pos += 4
                names.append(bytes(mv[pos : pos + slen]).decode("utf-8", errors="ignore"))
                pos += slen
            pos_cnt = struct.unpack_from("<I", mv, pos)[0]
            pos += 4
            if pos_cnt > 0 and pos + pos_cnt * 8 <= end:
                vec = np.frombuffer(mv[pos : pos + pos_cnt * 8], dtype="<f8").astype(np.float32)
                return vec, names[:pos_cnt]
            pos += pos_cnt * 8
            vel_cnt = struct.unpack_from("<I", mv, pos)[0]
            pos += 4
            if vel_cnt > 0 and pos + vel_cnt * 8 <= end:
                vec = np.frombuffer(mv[pos : pos + vel_cnt * 8], dtype="<f8").astype(np.float32)
                return vec, names[:vel_cnt]
            return None, []

        if "MultiArray" in msg_type:
            dim_cnt = struct.unpack_from("<I", mv, 0)[0]
            pos = 4
            for _ in range(dim_cnt):
                lbl_len = struct.unpack_from("<I", mv, pos)[0]
                pos += 4 + lbl_len + 8  # label + size(u32) + stride(u32)
            pos += 4  # data_offset(u32)
            data_cnt = struct.unpack_from("<I", mv, pos)[0]
            pos += 4
            if data_cnt <= 0:
                return None, []
            dt = "<f4" if "Float32" in msg_type else "<f8"
            item_sz = 4 if dt == "<f4" else 8
            if pos + data_cnt * item_sz > end:
                return None, []
            vec = np.frombuffer(mv[pos : pos + data_cnt * item_sz], dtype=dt).astype(np.float32)
            return vec, []

        if "PoseStamped" in msg_type or msg_type.endswith("/Pose"):
            pos = _skip_std_header(mv, 0)[0] if "Stamped" in msg_type else 0
            if pos + 56 <= end:
                vals = np.frombuffer(mv[pos : pos + 56], dtype="<f8").astype(np.float32)
                return vals.copy(), ["px", "py", "pz", "qx", "qy", "qz", "qw"]

        if "TwistStamped" in msg_type or msg_type.endswith("/Twist"):
            pos = _skip_std_header(mv, 0)[0] if "Stamped" in msg_type else 0
            if pos + 48 <= end:
                vals = np.frombuffer(mv[pos : pos + 48], dtype="<f8").astype(np.float32)
                return vals.copy(), ["vx", "vy", "vz", "wx", "wy", "wz"]
    except Exception:
        return None, []
    return None, []


def _decode_ros1_image_msg(payload: bytes | memoryview, msg_type: str) -> tuple[np.ndarray | None, bytes | None]:
    """Decode `sensor_msgs/CompressedImage` or `sensor_msgs/Image` into `(rgb_or_None, jpeg_or_None)`."""
    mv = payload if isinstance(payload, memoryview) else memoryview(payload)
    pos, _ = _skip_std_header(mv, 0)
    if "CompressedImage" in msg_type:
        fmt_len = struct.unpack_from("<I", mv, pos)[0]
        pos += 4 + fmt_len
        data_len = struct.unpack_from("<I", mv, pos)[0]
        pos += 4
        raw = bytes(mv[pos : pos + data_len])
        if raw[:2] == b"\xff\xd8":
            return None, raw
        return _bytes_to_rgb(raw), None

    height, width, enc_len = struct.unpack_from("<III", mv, pos)
    pos += 12
    enc = bytes(mv[pos : pos + enc_len]).decode("ascii", errors="ignore").lower()
    pos += enc_len
    _big_endian, step, data_len = struct.unpack_from("<BII", mv, pos)
    pos += 9
    raw_pix = mv[pos : pos + data_len]
    if height <= 0 or width <= 0:
        raise ValueError("ROS 1 Image 分辨率无效")
    if enc in ("16uc1", "mono16"):
        arr16 = np.frombuffer(raw_pix, dtype=">u2" if _big_endian else "<u2")[: height * width].reshape(height, width)
        return _normalize_rgb_frame(arr16), None
    channels = 3 if enc in ("rgb8", "bgr8") else 4 if enc in ("rgba8", "bgra8") else 1 if enc == "mono8" else 0
    if channels == 0:
        raise ValueError(f"暂不支持的 ROS 1 Image 编码：{enc}")
    buf = np.frombuffer(raw_pix, dtype=np.uint8)
    row_stride = max(int(step) if step else width * channels, width * channels)
    needed = (height - 1) * row_stride + width * channels
    if buf.size < needed:
        raise ValueError(f"ROS 1 Image 像素字节不足（期望 {needed}，实际 {buf.size}）")
    if row_stride == width * channels:
        img = buf[: height * width * channels].reshape(height, width, channels)
    else:
        padded = buf[: height * row_stride]
        if padded.size < height * row_stride:
            padded = np.pad(padded, (0, height * row_stride - padded.size))
        img = padded.reshape(height, row_stride)[:, : width * channels].reshape(height, width, channels)
    if enc == "bgr8":
        return img[:, :, ::-1].copy(), None
    if enc == "rgb8":
        return img.copy(), None
    if enc == "rgba8":
        return img[:, :, :3].copy(), None
    if enc == "bgra8":
        return img[:, :, :3][:, :, ::-1].copy(), None
    gray = img[:, :, 0]
    return np.stack([gray, gray, gray], axis=-1), None
