"""Pure-Python TFRecord framing and `tf.train.Example` protobuf wire decoder."""

from __future__ import annotations

import gzip
from pathlib import Path
import struct
from typing import Any

import numpy as np


def _read_varint(buf: memoryview | bytes, pos: int, end: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while pos < end:
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not (b & 0x80):
            return result, pos
        shift += 7
        if shift > 70:
            raise ValueError("Protobuf varint overflow")
    raise ValueError("Truncated protobuf varint")


def _decode_signed_varint64(val: int) -> int:
    return val - (1 << 64) if (val & (1 << 63)) else val


def _skip_wire(buf: memoryview, pos: int, end: int, wire_type: int) -> int:
    if wire_type == 0:
        _, pos = _read_varint(buf, pos, end)
        return pos
    if wire_type == 1:
        return pos + 8
    if wire_type == 2:
        ln, pos = _read_varint(buf, pos, end)
        return pos + ln
    if wire_type == 5:
        return pos + 4
    raise ValueError(f"Unsupported protobuf wire_type={wire_type}")


def _parse_bytes_list(
    buf: memoryview,
    pos: int,
    sub_end: int,
    *,
    file_path: Path | None,
    file_base_offset: int | None,
) -> list[bytes | tuple[Path, int, int]]:
    items: list[bytes | tuple[Path, int, int]] = []
    p2 = pos
    while p2 < sub_end:
        t2, p2 = _read_varint(buf, p2, sub_end)
        if (t2 >> 3) == 1 and (t2 & 0x07) == 2:
            blen, p2 = _read_varint(buf, p2, sub_end)
            b_end = p2 + blen
            is_img = (
                blen >= 4
                and ((buf[p2] == 0xFF and buf[p2 + 1] == 0xD8) or bytes(buf[p2 : p2 + 4]) == b"\x89PNG")
            )
            if is_img and file_path is not None and file_base_offset is not None:
                items.append((file_path, file_base_offset + p2, blen))
            else:
                items.append(bytes(buf[p2:b_end]))
            p2 = b_end
        else:
            p2 = _skip_wire(buf, p2, sub_end, t2 & 0x07)
    return items


def _parse_float_list(buf: memoryview, pos: int, sub_end: int) -> np.ndarray:
    floats: list[float] = []
    p2 = pos
    while p2 < sub_end:
        t2, p2 = _read_varint(buf, p2, sub_end)
        wt2 = t2 & 0x07
        if (t2 >> 3) == 1 and wt2 == 2:
            plen, p2 = _read_varint(buf, p2, sub_end)
            arr = np.frombuffer(buf[p2 : p2 + plen], dtype="<f4").astype(np.float32, copy=True)
            p2 += plen
            if not floats and p2 >= sub_end:
                return arr
            floats.extend(arr.tolist())
        elif (t2 >> 3) == 1 and wt2 == 5:
            floats.append(struct.unpack_from("<f", buf, p2)[0])
            p2 += 4
        else:
            p2 = _skip_wire(buf, p2, sub_end, wt2)
    return np.asarray(floats, dtype=np.float32)


def _parse_int64_list(buf: memoryview, pos: int, sub_end: int) -> np.ndarray:
    ints: list[int] = []
    p2 = pos
    while p2 < sub_end:
        t2, p2 = _read_varint(buf, p2, sub_end)
        wt2 = t2 & 0x07
        if (t2 >> 3) == 1 and wt2 == 2:
            plen, p2 = _read_varint(buf, p2, sub_end)
            pend = p2 + plen
            while p2 < pend:
                v, p2 = _read_varint(buf, p2, pend)
                ints.append(_decode_signed_varint64(v))
        elif (t2 >> 3) == 1 and wt2 == 0:
            v, p2 = _read_varint(buf, p2, sub_end)
            ints.append(_decode_signed_varint64(v))
        else:
            p2 = _skip_wire(buf, p2, sub_end, wt2)
    return np.asarray(ints, dtype=np.int64)


def _parse_feature_value(
    buf: memoryview,
    start: int,
    end: int,
    *,
    file_path: Path | None,
    file_base_offset: int | None,
) -> tuple[str, Any]:
    """Parse `tensorflow.core.example.Feature` into ('bytes'|'float'|'int64', values)."""
    pos = start
    while pos < end:
        tag, pos = _read_varint(buf, pos, end)
        field_no = tag >> 3
        wire_type = tag & 0x07
        if wire_type != 2:
            pos = _skip_wire(buf, pos, end, wire_type)
            continue
        sub_len, pos = _read_varint(buf, pos, end)
        sub_end = pos + sub_len
        if field_no == 1:
            return "bytes", _parse_bytes_list(
                buf, pos, sub_end, file_path=file_path, file_base_offset=file_base_offset
            )
        if field_no == 2:
            return "float", _parse_float_list(buf, pos, sub_end)
        if field_no == 3:
            return "int64", _parse_int64_list(buf, pos, sub_end)
        pos = sub_end
    return "empty", []


def parse_tf_example(
    payload: bytes | memoryview,
    *,
    file_path: Path | None = None,
    file_base_offset: int | None = None,
) -> dict[str, tuple[str, Any]]:
    """Decode `tf.train.Example` bytes into `{key: (kind, values)}`."""
    mv = payload if isinstance(payload, memoryview) else memoryview(payload)
    end = len(mv)
    pos = 0
    out: dict[str, tuple[str, Any]] = {}
    while pos < end:
        tag, pos = _read_varint(mv, pos, end)
        if (tag >> 3) == 1 and (tag & 0x07) == 2:  # Example.features
            flen, pos = _read_varint(mv, pos, end)
            fend = pos + flen
            p2 = pos
            while p2 < fend:
                t2, p2 = _read_varint(mv, p2, fend)
                if (t2 >> 3) == 1 and (t2 & 0x07) == 2:  # Features.feature map entry
                    elen, p2 = _read_varint(mv, p2, fend)
                    eend = p2 + elen
                    key = ""
                    val: tuple[str, Any] = ("empty", [])
                    p3 = p2
                    while p3 < eend:
                        t3, p3 = _read_varint(mv, p3, eend)
                        fn3, wt3 = t3 >> 3, t3 & 0x07
                        if fn3 == 1 and wt3 == 2:
                            klen, p3 = _read_varint(mv, p3, eend)
                            key = bytes(mv[p3 : p3 + klen]).decode("utf-8", errors="replace")
                            p3 += klen
                        elif fn3 == 2 and wt3 == 2:
                            vlen, p3 = _read_varint(mv, p3, eend)
                            val = _parse_feature_value(
                                mv, p3, p3 + vlen, file_path=file_path, file_base_offset=file_base_offset
                            )
                            p3 += vlen
                        else:
                            p3 = _skip_wire(mv, p3, eend, wt3)
                    if key:
                        out[key] = val
                    p2 = eend
                else:
                    p2 = _skip_wire(mv, p2, fend, t2 & 0x07)
            pos = fend
        else:
            pos = _skip_wire(mv, pos, end, tag & 0x07)
    return out


def iter_tfrecord_examples(shard_path: Path, *, max_records: int | None = None):
    """Yield parsed feature dicts from `.tfrecord` or `.tfrecord.gz`."""
    is_gz = shard_path.name.lower().endswith(".gz")
    opener = gzip.open if is_gz else open
    count = 0
    with opener(shard_path, "rb") as fh:
        while True:
            if max_records is not None and count >= max_records:
                break
            hdr = fh.read(12)
            if not hdr:
                break
            if len(hdr) < 12:
                raise ValueError(f"TFRecord 记录头截断：{shard_path.name}")
            rec_len, _len_crc = struct.unpack("<QI", hdr)
            if rec_len > 512 * 1024 * 1024:
                raise ValueError(f"TFRecord 单条记录超出安全上限（{rec_len} bytes）：{shard_path.name}")
            payload_offset = None if is_gz else fh.tell()
            payload = fh.read(rec_len)
            crc_tail = fh.read(4)
            if len(payload) < rec_len or len(crc_tail) < 4:
                raise ValueError(f"TFRecord 数据负载截断：{shard_path.name}")
            parsed = parse_tf_example(
                payload,
                file_path=None if is_gz else shard_path,
                file_base_offset=payload_offset,
            )
            count += 1
            yield parsed
