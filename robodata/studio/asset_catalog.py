"""Local/NAS Multi-Dataset Asset Catalog & Automatic Data Lineage Tracker (QUALITY_REPORT.json)."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import threading
from typing import Any
import uuid

from ..config import runtime_home
from .fs import is_unc_or_device_path, normalize_user_path, strip_path_quotes

_CATALOG_LOCK = threading.Lock()
_SKIP_DIR_NAMES = {".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache", "dist", "build"}
_MAX_DIRS_VISITED = 5000


def catalog_file_path(base_dir: Path | None = None) -> Path:
    root = (base_dir or runtime_home()).resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root / "studio_catalog.json"


def _norm_path_key(path_str: str) -> str:
    return os.path.normcase(os.path.normpath(path_str))


def _asset_id_for(path: Path) -> str:
    return hashlib.sha256(_norm_path_key(str(path.resolve())).encode("utf-8")).hexdigest()[:12]


def _is_link_or_junction(entry_or_path: Any) -> bool:
    try:
        if entry_or_path.is_symlink():
            return True
    except OSError:
        return True
    is_junc = getattr(entry_or_path, "is_junction", None)
    if callable(is_junc):
        try:
            if is_junc():
                return True
        except OSError:
            return True
    return False


def _dir_size_mb(path: Path, *, max_files: int = 2000) -> tuple[float, bool]:
    total = 0
    count = 0
    if path.is_file():
        try:
            return round(path.stat().st_size / (1024.0 ** 2), 2), False
        except OSError:
            return 0.0, False
    stack: list[Path] = [path]
    truncated = False
    while stack and count < max_files:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    if count >= max_files:
                        truncated = True
                        break
                    if _is_link_or_junction(entry):
                        continue
                    try:
                        if entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                            count += 1
                        elif entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                    except OSError:
                        continue
        except OSError:
            continue
    return round(total / (1024.0 ** 2), 2), truncated


def _read_quality_report(ds_dir: Path) -> dict[str, Any] | None:
    for fname in ("QUALITY_REPORT.json", "MERGE_REPORT.json"):
        qr = ds_dir / fname
        if qr.is_file():
            try:
                data = json.loads(qr.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except (OSError, ValueError):
                continue
    return None


def _sanitize_untrusted_source_root(raw_src: str) -> str:
    """Normalize source_root from untrusted QUALITY_REPORT.json WITHOUT calling Path.resolve() (no SMB SSRF)."""
    cleaned = strip_path_quotes(raw_src)
    if not cleaned or is_unc_or_device_path(cleaned):
        return ""
    if "://" in cleaned:
        return ""
    # Only normalize absolute local paths; preserve HF repo_ids without resolving against CWD
    if os.path.isabs(cleaned):
        return os.path.normpath(cleaned)
    return ""


def _inspect_candidate_dir(cur: Path, entries: list[os.DirEntry[str]]) -> dict[str, Any] | None:
    """Classify `cur` using already-fetched scandir entries (zero redundant NAS listings)."""
    names = {e.name for e in entries}
    fmt: str | None = None
    episodes = 0
    frames = 0
    fps = 0.0
    robot_type = ""

    if "meta" in names and (cur / "meta" / "info.json").is_file():
        try:
            info = json.loads((cur / "meta" / "info.json").read_text(encoding="utf-8"))
            if not isinstance(info, dict):
                return None
            cb = str(info.get("codebase_version") or "").lower()
            fmt = "lerobot_v3" if cb.startswith("v3") else "lerobot_v21"
            episodes = int(info.get("total_episodes") or 0)
            frames = int(info.get("total_frames") or 0)
            fps = float(info.get("fps") or 0.0)
            robot_type = str(info.get("robot_type") or "")
        except (OSError, ValueError, TypeError):
            return None
    elif "dataset_info.json" in names and any(".tfrecord" in n.lower() for n in names):
        fmt = "rlds"
    else:
        ep_h5s = [e for e in entries if e.name.startswith("episode_") and e.name.lower().endswith((".hdf5", ".h5"))]
        if ep_h5s:
            fmt = "aloha_hdf5"
            episodes = len(ep_h5s)
        else:
            num_subdirs = [e for e in entries if e.name.isdigit() and not _is_link_or_junction(e) and e.is_dir(follow_symlinks=False)]
            if num_subdirs:
                try:
                    with os.scandir(num_subdirs[0].path) as sub_it:
                        if any(se.name.lower().endswith(".hdf5") for se in sub_it):
                            fmt = "hdf5_per_frame"
                            episodes = len(num_subdirs)
                except OSError:
                    pass

    if fmt is None:
        return None

    qr = _read_quality_report(cur)
    kind = "curated" if qr is not None else "raw"
    avg_score: float | None = None
    source_root = ""
    episodes_before: int | None = None
    avg_score_before: float | None = None
    if qr is not None:
        ba = qr.get("before_after") if isinstance(qr.get("before_after"), dict) else {}
        rec = qr.get("recipe") if isinstance(qr.get("recipe"), dict) else {}
        for key, target_var in (("avg_score_after", "avg"), ("avg_score_before", "avg_b")):
            if ba.get(key) is not None:
                try:
                    if target_var == "avg":
                        avg_score = float(ba[key])
                    else:
                        avg_score_before = float(ba[key])
                except (TypeError, ValueError):
                    pass
        if ba.get("episodes_before") is not None:
            try:
                episodes_before = int(ba["episodes_before"])
            except (TypeError, ValueError):
                pass
        raw_src = rec.get("source_root")
        if not raw_src and isinstance(qr.get("sources"), list) and qr["sources"]:
            raw_src = qr["sources"][0]
        source_root = _sanitize_untrusted_source_root(str(raw_src or ""))

    tags = [fmt, kind]
    if robot_type:
        tags.append(robot_type[:32])
    size_mb, size_trunc = _dir_size_mb(cur)

    return {
        "asset_id": _asset_id_for(cur),
        "path": str(cur.resolve()),
        "name": cur.name or str(cur),
        "format": fmt,
        "kind": kind,
        "robot_type": robot_type,
        "episodes": episodes,
        "frames": frames,
        "fps": round(fps, 2),
        "disk_mb": size_mb,
        "disk_mb_truncated": size_trunc,
        "avg_score": avg_score,
        "avg_score_before": avg_score_before,
        "episodes_before": episodes_before,
        "source_root": source_root,
        "tags": sorted(set(t for t in tags if t)),
        "scanned_at": datetime.now(timezone.utc).isoformat(),
    }


def _load_catalog_unlocked(path: Path) -> dict[str, dict[str, Any]]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        assets = data.get("assets") if isinstance(data, dict) else None
        if isinstance(assets, dict):
            return {str(k): dict(v) for k, v in assets.items() if isinstance(v, dict)}
    except (OSError, ValueError):
        pass
    return {}


def _save_catalog_unlocked(path: Path, assets: dict[str, dict[str, Any]]) -> None:
    tmp = path.with_name(f"{path.stem}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp.write_text(json.dumps({"schema_version": 1, "assets": assets}, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)


def _compute_lineage(assets: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    by_path: dict[str, dict[str, Any]] = {_norm_path_key(str(a["path"])): a for a in assets}
    by_id: dict[str, dict[str, Any]] = {a["asset_id"]: a for a in assets}
    children_map: dict[str, list[str]] = {a["asset_id"]: [] for a in assets}
    parent_map: dict[str, str | None] = {a["asset_id"]: None for a in assets}
    edges: list[dict[str, Any]] = []

    for a in assets:
        raw_src = str(a.get("source_root") or "").strip()
        if not raw_src or is_unc_or_device_path(raw_src):
            continue
        parent = by_path.get(_norm_path_key(raw_src))
        if parent is not None and parent["asset_id"] != a["asset_id"]:
            pid = parent["asset_id"]
            cid = a["asset_id"]
            parent_map[cid] = pid
            children_map[pid].append(cid)
            edges.append({
                "parent_id": pid,
                "parent_name": parent["name"],
                "child_id": cid,
                "child_name": a["name"],
                "episodes_before": a.get("episodes_before"),
                "episodes_after": a.get("episodes"),
                "avg_score_before": a.get("avg_score_before"),
                "avg_score_after": a.get("avg_score"),
            })

    enriched: list[dict[str, Any]] = []
    for a in assets:
        aid = a["asset_id"]
        pid = parent_map.get(aid)
        p_obj = by_id.get(pid) if pid else None
        enriched.append({
            **a,
            "parent_id": pid,
            "parent_name": p_obj["name"] if p_obj else None,
            "children_ids": children_map.get(aid, []),
        })
    return enriched, edges


def _build_single_file_asset(entry: os.DirEntry[str]) -> dict[str, Any] | None:
    suf = Path(entry.name).suffix.lower()
    if suf not in {".hdf5", ".h5", ".mcap", ".bag"}:
        return None
    child = Path(entry.path)
    fmt = "hdf5" if suf in {".hdf5", ".h5"} else ("mcap" if suf == ".mcap" else "ros1_bag")
    f_mb, f_trunc = _dir_size_mb(child)
    return {
        "asset_id": _asset_id_for(child),
        "path": str(child.resolve()),
        "name": child.name,
        "format": fmt,
        "kind": "raw",
        "robot_type": "",
        "episodes": 0,
        "frames": 0,
        "fps": 0.0,
        "disk_mb": f_mb,
        "disk_mb_truncated": f_trunc,
        "avg_score": None,
        "avg_score_before": None,
        "episodes_before": None,
        "source_root": "",
        "tags": [fmt, "raw"],
        "scanned_at": datetime.now(timezone.utc).isoformat(),
    }


def _walk_catalog_dir(
    cur: Path,
    depth: int,
    *,
    depth_cap: int,
    entry_cap: int,
    discovered: list[dict[str, Any]],
    visited_inodes: set[tuple[int, int]],
    state: dict[str, int],
) -> None:
    if len(discovered) >= entry_cap or state["dirs_visited"] >= _MAX_DIRS_VISITED:
        return
    try:
        st = cur.stat()
        if st.st_ino:
            key = (st.st_dev, st.st_ino)
            if key in visited_inodes:
                return
            visited_inodes.add(key)
    except OSError:
        return
    state["dirs_visited"] += 1
    try:
        with os.scandir(cur) as it:
            entries = sorted(list(it), key=lambda e: e.name.lower())
    except OSError:
        return

    meta = _inspect_candidate_dir(cur, entries)
    if meta is not None:
        discovered.append(meta)
        return
    if depth >= depth_cap:
        return

    for entry in entries:
        if len(discovered) >= entry_cap or state["dirs_visited"] >= _MAX_DIRS_VISITED:
            break
        if _is_link_or_junction(entry):
            continue
        try:
            if entry.is_dir(follow_symlinks=False):
                if entry.name in _SKIP_DIR_NAMES or entry.name.startswith("."):
                    continue
                _walk_catalog_dir(
                    Path(entry.path),
                    depth + 1,
                    depth_cap=depth_cap,
                    entry_cap=entry_cap,
                    discovered=discovered,
                    visited_inodes=visited_inodes,
                    state=state,
                )
            elif entry.is_file(follow_symlinks=False):
                asset = _build_single_file_asset(entry)
                if asset is not None:
                    discovered.append(asset)
        except OSError:
            continue


def _merge_scanned_catalog(cat_path: Path, root: Path, discovered: list[dict[str, Any]]) -> None:
    root_norm = _norm_path_key(str(root))
    with _CATALOG_LOCK:
        stored = _load_catalog_unlocked(cat_path)
        discovered_ids = {item["asset_id"] for item in discovered}
        stale_ids = [
            aid for aid, prev in stored.items()
            if aid not in discovered_ids
            and _norm_path_key(str(prev.get("path") or "")).startswith(root_norm)
            and not Path(str(prev.get("path") or "")).exists()
        ]
        for aid in stale_ids:
            stored.pop(aid, None)
        for item in discovered:
            aid = item["asset_id"]
            prev = stored.get(aid)
            if prev and isinstance(prev.get("tags"), list):
                if prev.get("user_edited_tags"):
                    item["tags"] = [str(t) for t in prev["tags"]]
                    item["user_edited_tags"] = True
                else:
                    item["tags"] = sorted(set(item["tags"]) | set(str(t) for t in prev["tags"]))
            stored[aid] = item
        _save_catalog_unlocked(cat_path, stored)


def scan_catalog_root(
    root_path: str,
    *,
    max_depth: int = 3,
    max_entries: int = 200,
    base_dir: Path | None = None,
) -> dict[str, Any]:
    """Scan a local/NAS directory tree safely (bounded dirs, anti-UNC, anti-symlink/junction loops)."""
    raw = strip_path_quotes(root_path)
    if is_unc_or_device_path(raw):
        raise ValueError("出于安全原因，禁止扫描 UNC 网络共享或设备路径")
    root = normalize_user_path(raw)
    if is_unc_or_device_path(str(root)):
        raise ValueError("出于安全原因，禁止扫描 UNC 网络共享路径")
    if not root.is_dir():
        raise FileNotFoundError(f"扫描目录不存在：{root}")

    discovered: list[dict[str, Any]] = []
    _walk_catalog_dir(
        root,
        0,
        depth_cap=max(0, min(6, int(max_depth))),
        entry_cap=max(1, min(500, int(max_entries))),
        discovered=discovered,
        visited_inodes=set(),
        state={"dirs_visited": 0},
    )
    _merge_scanned_catalog(catalog_file_path(base_dir), root, discovered)
    listing = list_catalog(base_dir=base_dir)
    return {"scanned_root": str(root), "discovered_count": len(discovered), **listing}


def list_catalog(
    *,
    query: str = "",
    fmt: str = "",
    kind: str = "",
    tag: str = "",
    base_dir: Path | None = None,
) -> dict[str, Any]:
    cat_path = catalog_file_path(base_dir)
    with _CATALOG_LOCK:
        stored = _load_catalog_unlocked(cat_path)

    all_items = sorted(stored.values(), key=lambda x: str(x.get("scanned_at") or ""), reverse=True)
    enriched, edges = _compute_lineage(all_items)

    q = query.strip().lower()
    f_fmt = fmt.strip().lower()
    f_kind = kind.strip().lower()
    f_tag = tag.strip().lower()

    filtered = []
    for item in enriched:
        if f_fmt and str(item.get("format", "")).lower() != f_fmt:
            continue
        if f_kind and str(item.get("kind", "")).lower() != f_kind:
            continue
        if f_tag and f_tag not in [str(t).lower() for t in item.get("tags", [])]:
            continue
        if q:
            hay = f"{item.get('name', '')} {item.get('path', '')} {item.get('robot_type', '')} {' '.join(item.get('tags', []))}".lower()
            if q not in hay:
                continue
        filtered.append(item)

    visible_ids = {a["asset_id"] for a in filtered}
    visible_edges = [e for e in edges if e["parent_id"] in visible_ids and e["child_id"] in visible_ids]

    return {
        "assets": filtered,
        "edges": visible_edges,
        "stats": {
            "total_assets": len(enriched),
            "raw_count": sum(1 for a in enriched if a.get("kind") == "raw"),
            "curated_count": sum(1 for a in enriched if a.get("kind") == "curated"),
            "total_episodes": sum(int(a.get("episodes") or 0) for a in enriched),
            "total_disk_mb": round(sum(float(a.get("disk_mb") or 0.0) for a in enriched), 2),
        },
    }


def update_catalog_tags(asset_id: str, tags: list[str], *, base_dir: Path | None = None) -> dict[str, Any]:
    cat_path = catalog_file_path(base_dir)
    clean_tags = sorted({str(t).strip()[:32] for t in tags if str(t).strip()})[:16]
    with _CATALOG_LOCK:
        stored = _load_catalog_unlocked(cat_path)
        if asset_id not in stored:
            raise KeyError(f"资产不存在：{asset_id}")
        stored[asset_id]["tags"] = clean_tags
        stored[asset_id]["user_edited_tags"] = True
        _save_catalog_unlocked(cat_path, stored)
        return dict(stored[asset_id])


def delete_catalog_asset(asset_id: str, *, base_dir: Path | None = None) -> dict[str, Any]:
    """Remove an index entry from studio_catalog.json (NEVER deletes dataset files on disk)."""
    cat_path = catalog_file_path(base_dir)
    with _CATALOG_LOCK:
        stored = _load_catalog_unlocked(cat_path)
        if asset_id not in stored:
            raise KeyError(f"资产不存在：{asset_id}")
        removed = stored.pop(asset_id)
        _save_catalog_unlocked(cat_path, stored)
    return {"removed": removed["asset_id"], "path": removed["path"]}
