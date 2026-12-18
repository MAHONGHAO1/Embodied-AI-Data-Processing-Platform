"""Cross-platform path normalization, directory browser, recent history, and SSH/port helpers.

Designed for real embodied-AI engineers running RoboData Studio across:
- Windows 10/11 (Explorer "Copy as path" quotes, drive letters)
- macOS Apple Silicon / Intel (Finder dragged backslash-escaped spaces, ~ expansion)
- Ubuntu Linux desktop & headless remote SSH GPU servers (SSH port-forward hints, port auto-fallback)
"""

from __future__ import annotations

import ctypes
import getpass
from datetime import datetime, timezone
import json
import ntpath
import os
from pathlib import Path
import platform
import re
import socket
import string
import sys
import threading
import time
from typing import Any
import uuid

from ..config import runtime_home

DATASET_FILE_SUFFIXES = {".hdf5", ".h5", ".mcap", ".bag"}
_TFRECORD_BROWSE_RE = re.compile(r"\.tfrecord(?:-\d+-of-\d+)?(?:\.gz)?$", re.IGNORECASE)
MAX_BROWSE_ENTRIES = 400
MAX_RECENT_ENTRIES = 10
_RECENT_LOCK = threading.Lock()
_BADGE_CACHE_LOCK = threading.Lock()
_BADGE_CACHE: dict[tuple[str, bool], tuple[float, str | None]] = {}
_BADGE_CACHE_TTL_S = 30.0
_BADGE_CACHE_MAX = 2048
_WIN_DRIVE_RE = re.compile(r"^([A-Za-z]):[\\/]")
_VALID_SMB_UNC_RE = re.compile(r"^\\\\([^\\/?*\"<>|.\s][^\\/?*\"<>|\s]*)\\([^\\/?*\"<>|\s]+)(?:\\.*)?$")


def safe_export_stem(path: Path | str) -> str:
    """Return a filesystem-safe export directory prefix from a dataset dir or file path."""
    p = Path(path)
    try:
        use_stem = p.is_file() or p.suffix.lower() in DATASET_FILE_SUFFIXES
    except OSError:
        use_stem = p.suffix.lower() in DATASET_FILE_SUFFIXES
    raw = p.stem if use_stem else p.name
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", raw).strip("._ ")
    return cleaned or "dataset"


def detect_os_family() -> str:
    """Return normalized OS family: 'windows', 'macos', or 'linux'."""
    plat = sys.platform.lower()
    if plat.startswith("win"):
        return "windows"
    if plat == "darwin":
        return "macos"
    return "linux"


def strip_path_quotes(raw: str | Path) -> str:
    """Iteratively strip surrounding whitespace and matching quotes from a user-supplied path."""
    text = str(raw or "").strip()
    while len(text) >= 2 and text[0] == text[-1] and text[0] in {'"', "'"}:
        text = text[1:-1].strip()
    return text


def is_windows_device_path(raw: str | Path) -> bool:
    """True for NT/Win32 device namespace paths (`\\\\?\\...`, `\\\\.\\...`) which are always blocked."""
    cleaned = strip_path_quotes(raw)
    if not cleaned:
        return False
    norm = cleaned.replace("/", "\\")
    return norm.startswith(("\\\\?\\", "\\\\.\\")) or norm in {"\\\\?", "\\\\."}


def is_unc_or_device_path(raw: str | Path) -> bool:
    """True when raw path (even with mixed slashes or nested quotes) is a Windows UNC/device path."""
    cleaned = strip_path_quotes(raw)
    if not cleaned:
        return False
    return cleaned.replace("/", "\\").startswith("\\\\")


def _is_valid_smb_unc(raw: str) -> bool:
    """True only for canonical `\\\\host\\share...` UNC paths (blocks device paths and mixed slashes)."""
    if is_windows_device_path(raw):
        return False
    if not raw.startswith("\\\\"):
        return False
    return bool(_VALID_SMB_UNC_RE.match(raw))


def reject_unc_path(raw: str | Path) -> str:
    """Validate raw path string strictly rejecting all UNC/device paths."""
    cleaned = strip_path_quotes(raw)
    if not cleaned:
        raise ValueError("路径不能为空")
    if is_unc_or_device_path(cleaned):
        raise ValueError("出于安全原因，禁止访问 UNC 网络共享或设备路径")
    return cleaned


def validate_local_or_nas_path(raw: str | Path, *, allow_loopback_unc: bool | None = None) -> str:
    """Validate user-supplied local, mapped-NAS (`W:\\`), or loopback-only SMB UNC (`\\\\nas\\share`) path.

    Always blocks Windows device paths (`\\\\?\\`, `\\\\.\\`) and malformed mixed-slash UNC strings.
    Canonical SMB UNC paths (`\\\\host\\share`) are permitted ONLY in local loopback mode.
    """
    cleaned = strip_path_quotes(raw)
    if not cleaned:
        raise ValueError("路径不能为空")
    if is_windows_device_path(cleaned):
        raise ValueError("出于安全原因，禁止访问 Windows 设备路径（\\\\?\\ 或 \\\\.\\）")
    if is_unc_or_device_path(cleaned):
        bind_host = os.getenv("ROBODATA_WEB_HOST", "127.0.0.1").strip() or "127.0.0.1"
        allow_unc = is_loopback_host(bind_host) if allow_loopback_unc is None else bool(allow_loopback_unc)
        if not allow_unc:
            raise ValueError("出于安全原因，远程监听模式下禁止访问 UNC 网络共享路径")
        if not _is_valid_smb_unc(cleaned):
            raise ValueError("UNC 网络共享路径格式无效（请使用标准格式 \\\\服务器名\\共享目录）")
    return cleaned


def _windows_drive_type(drive_letter: str) -> int:
    if detect_os_family() != "windows":
        return 0
    try:
        return int(ctypes.windll.kernel32.GetDriveTypeW(f"{drive_letter.upper()}:\\"))
    except (AttributeError, OSError):
        return 0


def is_network_path(path: str | Path) -> bool:
    """True when `path` is a UNC share or a Windows mapped network drive (`DRIVE_REMOTE == 4`)."""
    text = strip_path_quotes(path)
    if not text:
        return False
    if is_unc_or_device_path(text):
        return True
    m = _WIN_DRIVE_RE.match(text)
    if m and _windows_drive_type(m.group(1)) == 4:
        return True
    return False


def clear_browse_badge_cache() -> None:
    """Clear the short-lived directory browse badge cache."""
    with _BADGE_CACHE_LOCK:
        _BADGE_CACHE.clear()


def normalize_user_path(raw: str | Path) -> Path:
    """Normalize user-pasted filesystem paths safely across Windows/macOS/Linux.

    Preserves Windows mapped NAS drive letters (`W:\\...`) instead of letting `Path.resolve()`
    rewrite them into raw `\\\\server\\share\\...` UNC paths (which also avoids extra SMB syscalls).
    """
    text = strip_path_quotes(raw)
    if not text:
        raise ValueError("路径不能为空")

    if _is_valid_smb_unc(text):
        return Path(os.path.normpath(text))

    candidate = Path(text).expanduser()
    # macOS/Linux terminals escape spaces with `\ ` when dragging folders; unescape only if needed
    if not candidate.exists() and detect_os_family() != "windows" and "\\ " in text:
        unescaped = Path(text.replace("\\ ", " ")).expanduser()
        if unescaped.exists():
            candidate = unescaped

    # Preserve mapped network drive letters (`W:\...`) on Windows without expanding to UNC
    if detect_os_family() == "windows":
        m = _WIN_DRIVE_RE.match(str(candidate))
        if m and _windows_drive_type(m.group(1)) == 4:
            if os.name == "nt":
                return Path(os.path.abspath(str(candidate)))
            return Path(ntpath.normpath(str(candidate)))

    return candidate.resolve()


def is_loopback_host(host: str | None) -> bool:
    h = (host or "127.0.0.1").strip().lower()
    return h in {"", "127.0.0.1", "localhost", "::1"}


def is_remote_browse_allowed() -> bool:
    """Allow directory browsing on loopback (incl. ssh -L), block on 0.0.0.0 unless explicitly opted in."""
    host = os.getenv("ROBODATA_WEB_HOST", "127.0.0.1").strip()
    if is_loopback_host(host):
        return True
    flag = os.getenv("ROBODATA_ALLOW_REMOTE_BROWSE", "").strip().lower()
    return flag in {"1", "true", "yes", "on"}


def is_headless_or_ssh() -> bool:
    """Detect headless Linux / remote SSH sessions where webbrowser.open() should be skipped."""
    if os.getenv("SSH_CONNECTION") or os.getenv("SSH_CLIENT") or os.getenv("SSH_TTY"):
        return True
    if detect_os_family() == "linux":
        if not os.getenv("DISPLAY") and not os.getenv("WAYLAND_DISPLAY"):
            return True
    return False


def format_ssh_tunnel_hint(port: int) -> str:
    """Build a copy-ready `ssh -L` tunnel command for remote headless Linux/macOS servers."""
    try:
        user = getpass.getuser()
    except Exception:
        user = "user"
    try:
        host = socket.gethostname()
    except Exception:
        host = "<server-ip>"
    return f"ssh -L {port}:127.0.0.1:{port} {user}@{host}"


def pick_available_port(host: str, preferred_port: int, *, max_tries: int = 20) -> tuple[int, bool]:
    """Return `(chosen_port, shifted)` finding the first bindable TCP port starting at `preferred_port`."""
    bind_host = host.strip() or "127.0.0.1"
    family = socket.AF_INET6 if ":" in bind_host else socket.AF_INET
    probe_connect_host = "::1" if bind_host in {"::", "::0"} else ("127.0.0.1" if bind_host == "0.0.0.0" else bind_host)
    for offset in range(max(1, max_tries)):
        cand = preferred_port + offset
        if cand > 65535:
            break
        # 1. Active listener check (works identically across Windows, Linux, and macOS BSD sockets)
        with socket.socket(family, socket.SOCK_STREAM) as probe:
            probe.settimeout(0.08)
            try:
                if probe.connect_ex((probe_connect_host, cand)) == 0:
                    continue
            except OSError:
                pass
        # 2. Exclusive bind check WITHOUT SO_REUSEADDR so occupied ports never slip through on macOS
        with socket.socket(family, socket.SOCK_STREAM) as sock:
            try:
                sock.bind((bind_host, cand))
                return cand, offset > 0
            except OSError:
                continue
    raise OSError(
        f"端口 {preferred_port}–{min(65535, preferred_port + max_tries - 1)} 均被占用，请用 --port 指定其他可用端口"
    )


def _list_windows_local_drives() -> list[dict[str, Any]]:
    """Enumerate local, removable, RAM, and mapped NAS drives via Win32 bitmask (zero blocking SMB I/O)."""
    roots: list[dict[str, Any]] = []
    try:
        k32 = ctypes.windll.kernel32
        mask = int(k32.GetLogicalDrives())
        for idx, drive in enumerate(string.ascii_uppercase):
            if not (mask & (1 << idx)):
                continue
            root_str = f"{drive}:\\"
            dtype = int(k32.GetDriveTypeW(root_str))
            if dtype in {2, 3, 6}:  # REMOVABLE, FIXED, RAMDISK
                roots.append({"label": root_str, "path": root_str})
            elif dtype == 4:  # DRIVE_REMOTE (mapped NAS / SMB drive — listed without blocking exists() probe)
                roots.append({"label": f"{root_str} (网络盘)", "path": root_str, "network": True})
        return roots
    except (AttributeError, OSError):
        for drive in string.ascii_uppercase:
            dp = Path(f"{drive}:\\")
            try:
                if dp.exists():
                    roots.append({"label": f"{drive}:\\", "path": str(dp)})
            except OSError:
                continue
        return roots


def _list_quick_roots() -> list[dict[str, str]]:
    roots: list[dict[str, str]] = []
    home = Path.home().resolve()
    roots.append({"label": "主目录 (~)", "path": str(home)})
    cwd = Path.cwd().resolve()
    if cwd != home:
        roots.append({"label": "当前工作目录", "path": str(cwd)})
    if detect_os_family() == "windows":
        roots.extend(_list_windows_local_drives())
    else:
        roots.append({"label": "根目录 (/)", "path": "/"})
        for common in ("/mnt", "/data", "/Volumes"):
            cp = Path(common)
            try:
                if cp.is_dir():
                    roots.append({"label": common, "path": str(cp)})
            except OSError:
                continue
    return roots


def _match_badge_filename(name: str) -> str | None:
    low = name.lower()
    if low.endswith((".hdf5", ".h5")):
        return "hdf5"
    if low.endswith(".mcap"):
        return "mcap"
    if low.endswith(".bag"):
        return "rosbag"
    if _TFRECORD_BROWSE_RE.search(name):
        return "rlds"
    return None


def _sniff_subdir_badge(subdirs: list[Path]) -> str | None:
    grandchildren: list[Path] = []
    for sub in subdirs:
        if (sub / "meta" / "info.json").is_file():
            return None
        try:
            with os.scandir(sub) as sit:
                for idx, schild in enumerate(sit):
                    if idx >= 8:
                        break
                    badge = _match_badge_filename(schild.name)
                    if badge is not None:
                        return badge
                    if len(grandchildren) < 4 and not schild.name.startswith(".") and _safe_is_dir(schild):
                        grandchildren.append(Path(schild.path))
        except OSError:
            continue
    if any((gc / "meta" / "info.json").is_file() for gc in grandchildren):
        return None
    found_mcap = False
    for gc in grandchildren:
        try:
            with os.scandir(gc) as git:
                for idx, gchild in enumerate(git):
                    if idx >= 8:
                        break
                    gbadge = _match_badge_filename(gchild.name)
                    if gbadge == "mcap":
                        found_mcap = True
                    elif gbadge is not None:
                        return None
        except OSError:
            continue
    return "mcap" if found_mcap else None


def _sniff_dir_badge_uncached(entry: Path, *, shallow: bool = False) -> str | None:
    """Fast bounded check to tag LeRobot / HDF5 (incl. per-frame episode subdirs) / MCAP folders."""
    try:
        if (entry / "meta" / "info.json").is_file():
            return "lerobot"
        # Peek bounded direct children; skip nested subdir probes on slow network/NAS shares
        max_children = 8 if shallow else 16
        subdirs: list[Path] = []
        with os.scandir(entry) as it:
            for idx, child in enumerate(it):
                if idx >= max_children:
                    break
                badge = _match_badge_filename(child.name)
                if badge is not None:
                    return badge
                if not shallow and len(subdirs) < 4 and not child.name.startswith(".") and _safe_is_dir(child):
                    subdirs.append(Path(child.path))
        return _sniff_subdir_badge(subdirs) if subdirs else None
    except OSError:
        return None


def _sniff_dir_badge(entry: Path, *, shallow: bool = False) -> str | None:
    """Cached directory format badge sniffer (30s TTL) to keep `/fs/browse` snappy locally and on NAS."""
    now = time.monotonic()
    key = (str(entry), bool(shallow))
    with _BADGE_CACHE_LOCK:
        hit = _BADGE_CACHE.get(key)
        if hit is not None and (now - hit[0]) < _BADGE_CACHE_TTL_S:
            return hit[1]
    badge = _sniff_dir_badge_uncached(entry, shallow=shallow)
    with _BADGE_CACHE_LOCK:
        if len(_BADGE_CACHE) >= _BADGE_CACHE_MAX:
            _BADGE_CACHE.clear()
        _BADGE_CACHE[key] = (now, badge)
    return badge


def _safe_is_dir(entry: os.DirEntry[str]) -> bool:
    try:
        return entry.is_dir(follow_symlinks=True)
    except OSError:
        return False


def browse_directory(
    path: str | None = None,
    *,
    include_files: bool = True,
    show_hidden: bool = False,
) -> dict[str, Any]:
    """List directories and supported dataset files safely for the Studio DirectoryBrowserModal."""
    if path and str(path).strip():
        validate_local_or_nas_path(path)
        target = normalize_user_path(path)
        if target.is_file():
            target = target.parent
    else:
        target = Path.home().resolve()

    if not target.exists():
        raise FileNotFoundError(f"目录不存在：{target}")
    if not target.is_dir():
        raise ValueError(f"路径不是目录：{target}")

    parent = str(target.parent) if target.parent != target else None
    is_net = is_network_path(target)
    current_badge = _sniff_dir_badge(target, shallow=is_net)

    dirs: list[dict[str, Any]] = []
    files: list[dict[str, Any]] = []
    truncated = False

    try:
        entries = list(os.scandir(target))
    except PermissionError as exc:
        raise PermissionError(f"没有权限访问目录：{target}") from exc

    entries.sort(key=lambda e: (not _safe_is_dir(e), e.name.lower()))
    for entry in entries:
        name = entry.name
        if not show_hidden and name.startswith("."):
            continue
        try:
            is_dir = entry.is_dir(follow_symlinks=True)
        except OSError:
            continue
        if is_dir:
            if len(dirs) + len(files) >= MAX_BROWSE_ENTRIES:
                truncated = True
                break
            p = Path(entry.path)
            dirs.append({
                "name": name,
                "path": str(p),
                "kind": "dir",
                "badge": _sniff_dir_badge(p, shallow=is_net),
            })
        elif include_files:
            suf = Path(name).suffix.lower()
            is_tfr = bool(_TFRECORD_BROWSE_RE.search(name))
            if suf in DATASET_FILE_SUFFIXES or is_tfr:
                if len(dirs) + len(files) >= MAX_BROWSE_ENTRIES:
                    truncated = True
                    break
                badge = (
                    "rlds"
                    if is_tfr
                    else "hdf5"
                    if suf in {".hdf5", ".h5"}
                    else "rosbag"
                    if suf == ".bag"
                    else "mcap"
                )
                try:
                    size_mb = round(entry.stat().st_size / (1024 * 1024), 2)
                except OSError:
                    size_mb = None
                files.append({
                    "name": name,
                    "path": str(Path(entry.path)),
                    "kind": "file",
                    "badge": badge,
                    "size_mb": size_mb,
                })

    return {
        "current_path": str(target),
        "parent_path": parent,
        "current_badge": current_badge,
        "os_family": detect_os_family(),
        "platform": platform.system(),
        "roots": _list_quick_roots(),
        "entries": dirs + files,
        "truncated": truncated,
    }


def _recent_file(cache_root: Path | None = None) -> Path:
    root = cache_root if cache_root is not None else runtime_home()
    return Path(root) / "studio_recent.json"


def _recent_dedupe_key(kind: str, target: str) -> tuple[str, str]:
    clean = str(target or "").strip()
    if kind == "local":
        clean = os.path.normcase(clean)
    return kind, clean


def _load_recent_raw_unlocked(fp: Path) -> list[dict[str, Any]]:
    if not fp.is_file():
        return []
    try:
        data = json.loads(fp.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return []
    if not isinstance(data, list):
        return []
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for item in data:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind") or "")
        target = str(item.get("target") or "").strip()
        if not kind or not target:
            continue
        key = _recent_dedupe_key(kind, target)
        if key in seen:
            continue
        seen.add(key)
        out.append({k: v for k, v in item.items() if k != "exists"})
    return out


def list_recent_datasets(cache_root: Path | None = None) -> list[dict[str, Any]]:
    fp = _recent_file(cache_root)
    with _RECENT_LOCK:
        raw_items = _load_recent_raw_unlocked(fp)
    cleaned: list[dict[str, Any]] = []
    for item in raw_items:
        kind = str(item.get("kind") or "")
        target = str(item.get("target") or "")
        exists = True
        if kind == "local":
            try:
                exists = Path(target).exists()
            except OSError:
                exists = False
        cleaned.append({**item, "exists": exists})
    cleaned.sort(key=lambda it: not bool(it.get("exists")))
    return cleaned[:MAX_RECENT_ENTRIES]


def record_recent_dataset(
    *,
    kind: str,
    target: str,
    label: str,
    format_version: str = "",
    episode_count: int = 0,
    cache_root: Path | None = None,
) -> None:
    """Persist last opened local / HF dataset atomically (best-effort; skips built-in demo)."""
    if kind not in {"local", "hf_repo"} or not target.strip():
        return
    fp = _recent_file(cache_root)
    norm_target = str(target).strip()
    new_key = _recent_dedupe_key(kind, norm_target)
    with _RECENT_LOCK:
        try:
            fp.parent.mkdir(parents=True, exist_ok=True)
            existing = _load_recent_raw_unlocked(fp)
            deduped = [
                item for item in existing
                if _recent_dedupe_key(str(item.get("kind") or ""), str(item.get("target") or "")) != new_key
            ]
            entry = {
                "kind": kind,
                "target": norm_target,
                "label": label,
                "format_version": format_version,
                "episode_count": int(episode_count),
                "opened_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }
            payload = [entry, *deduped][:MAX_RECENT_ENTRIES]
            tmp = fp.with_name(f"{fp.stem}.{uuid.uuid4().hex[:8]}.tmp")
            try:
                tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
                os.replace(tmp, fp)
            finally:
                if tmp.exists():
                    try:
                        tmp.unlink()
                    except OSError:
                        pass
        except OSError:
            return
