"""Fast, read-only recursive dataset discovery for nested local / OSS download directories."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .formats_common import _TFRECORD_SUFFIX_RE, _natural_sort_key
from .fs import normalize_user_path, validate_local_or_nas_path

_SKIP_DIR_NAMES = frozenset({
    ".git", ".hg", ".svn", ".venv", "venv", "node_modules", "__pycache__",
    "data", "videos", "meta", "logs", "images", ".cache", "dist", "build",
})
_DEFAULT_MAX_DEPTH = 4
_DEFAULT_MAX_RESULTS = 300


def _read_lerobot_brief(info_path: Path) -> tuple[str, int | None]:
    try:
        info = json.loads(info_path.read_text(encoding="utf-8"))
        ver = str(info.get("codebase_version") or "v3.0")
        raw_eps = info.get("total_episodes")
        ep_cnt = int(raw_eps) if isinstance(raw_eps, int) and not isinstance(raw_eps, bool) else None
        return ver, ep_cnt
    except Exception:
        return "v3.0", None


def _scan_dir_entries(cur: Path) -> tuple[list[os.DirEntry[str]], list[os.DirEntry[str]]]:
    files: list[os.DirEntry[str]] = []
    dirs: list[os.DirEntry[str]] = []
    try:
        with os.scandir(cur) as it:
            for entry in it:
                if entry.name.startswith("."):
                    continue
                try:
                    if entry.is_file(follow_symlinks=True):
                        files.append(entry)
                    elif entry.is_dir(follow_symlinks=True):
                        dirs.append(entry)
                except OSError:
                    continue
    except OSError:
        return [], []
    dirs.sort(key=lambda d: _natural_sort_key(d.name))
    return files, dirs


def _classify_direct_dir(cur: Path, files: list[os.DirEntry[str]]) -> tuple[str, str, int | None] | None:
    info_path = cur / "meta" / "info.json"
    if info_path.is_file():
        ver, ep_cnt = _read_lerobot_brief(info_path)
        return "lerobot", ver, ep_cnt

    mcap_n = sum(1 for f in files if f.name.lower().endswith(".mcap"))
    if mcap_n > 0:
        return "mcap", "ros2", mcap_n
    h5_n = sum(1 for f in files if f.name.lower().endswith((".hdf5", ".h5")))
    if h5_n > 0:
        return "hdf5", "hdf5", h5_n
    bag_n = sum(1 for f in files if f.name.lower().endswith(".bag"))
    if bag_n > 0:
        return "rosbag", "ros1", bag_n
    rlds_n = sum(1 for f in files if _TFRECORD_SUFFIX_RE.search(f.name))
    if rlds_n > 0:
        return "rlds", "tfrecord", rlds_n
    return None


def _count_two_level_mcap_child(sub_dirs: list[os.DirEntry[str]]) -> int:
    """Count `.mcap` files inside an episode dir whose subdirs are ROS 2 bag folders (`epXX/recording/*.mcap`)."""
    if not sub_dirs:
        return 0
    total = 0
    for gd in sub_dirs:
        if gd.name.lower() in _SKIP_DIR_NAMES:
            continue
        gp = Path(gd.path)
        if (gp / "meta" / "info.json").is_file():
            return -1
        g_files, g_dirs = _scan_dir_entries(gp)
        m_n = sum(1 for f in g_files if f.name.lower().endswith(".mcap"))
        other_n = sum(
            1
            for f in g_files
            if f.name.lower().endswith((".bag", ".hdf5", ".h5")) or _TFRECORD_SUFFIX_RE.search(f.name)
        )
        if other_n > 0 or g_dirs or (m_n == 0 and g_files):
            return -1
        total += m_n
    return total


def _classify_nested_group_dir(dirs: list[os.DirEntry[str]]) -> tuple[str, str, int] | None:
    """Detect a parent folder whose subdirs are ALL per-episode MCAP (1- or 2-level)/Bag/HDF5/RLDS leaves."""
    if not dirs:
        return None
    mcap_total, bag_total, h5_ep_dirs, rlds_shards = 0, 0, 0, 0
    matched_dirs = 0
    for d in dirs:
        sub_p = Path(d.path)
        if (sub_p / "meta" / "info.json").is_file():
            return None
        sub_files, sub_dirs = _scan_dir_entries(sub_p)
        m_n = sum(1 for f in sub_files if f.name.lower().endswith(".mcap"))
        b_n = sum(1 for f in sub_files if f.name.lower().endswith(".bag"))
        h_n = sum(1 for f in sub_files if f.name.lower().endswith((".hdf5", ".h5")))
        r_n = sum(1 for f in sub_files if _TFRECORD_SUFFIX_RE.search(f.name))
        if (m_n + b_n + h_n + r_n) == 0:
            deep_m = _count_two_level_mcap_child(sub_dirs)
            if deep_m > 0:
                m_n = deep_m
            elif deep_m < 0 or sub_dirs or sub_files:
                # If any sibling holds deeper folders (e.g. mixed Downloads/OSS root), do NOT swallow it
                return None
            else:
                continue
        matched_dirs += 1
        mcap_total += m_n
        bag_total += b_n
        if h_n > 0:
            h5_ep_dirs += 1
        rlds_shards += r_n

    non_zero = sum(1 for c in (mcap_total, bag_total, h5_ep_dirs, rlds_shards) if c > 0)
    if non_zero != 1 or matched_dirs == 0:
        return None
    if mcap_total > 0:
        return "mcap", "nested", mcap_total
    if bag_total > 0:
        return "rosbag", "nested", bag_total
    if h5_ep_dirs > 0:
        return "hdf5", "per_frame", h5_ep_dirs
    if rlds_shards > 0:
        return "rlds", "tfrecord", rlds_shards
    return None


def discover_datasets(
    root_path: str | Path,
    *,
    max_depth: int = _DEFAULT_MAX_DEPTH,
    max_results: int = _DEFAULT_MAX_RESULTS,
) -> dict[str, Any]:
    """Recursively discover all readable robotics datasets under `root_path` without heavy I/O."""
    validate_local_or_nas_path(root_path)
    resolved = normalize_user_path(root_path)
    if not resolved.exists():
        raise FileNotFoundError(f"找不到目录：{resolved}")
    if not resolved.is_dir():
        raise ValueError(f"递归扫描需要文件夹路径：{resolved}")

    capped_depth = max(0, min(6, int(max_depth)))
    capped_results = max(1, min(500, int(max_results)))
    items: list[dict[str, Any]] = []
    truncated = False
    visited_real: set[str] = set()

    def _walk(cur: Path, depth: int) -> None:
        nonlocal truncated
        if len(items) >= capped_results:
            truncated = True
            return
        try:
            real_key = os.path.normcase(os.path.realpath(str(cur)))
        except OSError:
            real_key = os.path.normcase(str(cur))
        if real_key in visited_real:
            return
        visited_real.add(real_key)
        files, dirs = _scan_dir_entries(cur)
        direct = _classify_direct_dir(cur, files)
        if direct is not None:
            fmt, ver, ep_cnt = direct
            rel = "." if cur == resolved else cur.relative_to(resolved).as_posix()
            items.append({
                "path": str(cur),
                "rel_path": rel,
                "name": cur.name,
                "format": fmt,
                "version": ver,
                "episode_count": ep_cnt,
            })
            return

        nested = _classify_nested_group_dir(dirs)
        if nested is not None:
            fmt, ver, ep_cnt = nested
            rel = "." if cur == resolved else cur.relative_to(resolved).as_posix()
            items.append({
                "path": str(cur),
                "rel_path": rel,
                "name": cur.name,
                "format": fmt,
                "version": ver,
                "episode_count": ep_cnt,
            })
            return

        if depth >= capped_depth:
            return
        for d in dirs:
            if d.name.lower() in _SKIP_DIR_NAMES:
                continue
            _walk(Path(d.path), depth + 1)
            if truncated:
                return

    _walk(resolved, 0)
    items.sort(key=lambda x: _natural_sort_key(x["rel_path"]))
    counts: dict[str, int] = {}
    for it in items:
        fmt = str(it["format"])
        counts[fmt] = counts.get(fmt, 0) + 1

    return {
        "root_path": str(resolved),
        "total": len(items),
        "truncated": truncated,
        "counts_by_format": counts,
        "items": items,
    }
