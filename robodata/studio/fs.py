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
import os
from pathlib import Path
import platform
import re
import socket
import string
import sys
import threading
from typing import Any
import uuid

from ..config import runtime_home

DATASET_FILE_SUFFIXES = {".hdf5", ".h5", ".mcap", ".bag"}
_TFRECORD_BROWSE_RE = re.compile(r"\.tfrecord(?:-\d+-of-\d+)?(?:\.gz)?$", re.IGNORECASE)
MAX_BROWSE_ENTRIES = 400
MAX_RECENT_ENTRIES = 10
_RECENT_LOCK = threading.Lock()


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


def is_unc_or_device_path(raw: str | Path) -> bool:
    """True when raw path (even with mixed slashes or nested quotes) is a Windows UNC/device path."""
    cleaned = strip_path_quotes(raw)
    if not cleaned:
        return False
    return cleaned.replace("/", "\\").startswith("\\\\")


def reject_unc_path(raw: str | Path) -> str:
    """Validate raw path string before resolve() so Windows SMB/NTLM connections are never triggered."""
    cleaned = strip_path_quotes(raw)
    if not cleaned:
        raise ValueError("路径不能为空")
    if is_unc_or_device_path(cleaned):
        raise ValueError("出于安全原因，禁止访问 UNC 网络共享或设备路径")
    return cleaned


def normalize_user_path(raw: str | Path) -> Path:
    """Normalize user-pasted filesystem paths safely across Windows/macOS/Linux.

    Handles:
    - Windows Explorer "Copy as path" surrounding double/single quotes (`"C:\\data\\so100"`)
    - Leading/trailing whitespace & newlines
    - Tilde (`~`) home directory expansion
    - macOS/Linux terminal drag-and-drop escaped spaces (`/Users/a/my\\ data`) when unescaped path exists
    """
    text = strip_path_quotes(raw)
    if not text:
        raise ValueError("路径不能为空")

    candidate = Path(text).expanduser()
    # macOS/Linux terminals escape spaces with `\ ` when dragging folders; unescape only if needed
    if not candidate.exists() and detect_os_family() != "windows" and "\\ " in text:
        unescaped = Path(text.replace("\\ ", " ")).expanduser()
        if unescaped.exists():
            candidate = unescaped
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


def _list_windows_local_drives() -> list[dict[str, str]]:
    """Enumerate local/removable/RAM drives via Win32 bitmask so offline mapped NAS drives never hang."""
    roots: list[dict[str, str]] = []
    try:
        k32 = ctypes.windll.kernel32
        mask = int(k32.GetLogicalDrives())
        for idx, drive in enumerate(string.ascii_uppercase):
            if not (mask & (1 << idx)):
                continue
            root_str = f"{drive}:\\"
            if int(k32.GetDriveTypeW(root_str)) in {2, 3, 6}:  # REMOVABLE, FIXED, RAMDISK
                roots.append({"label": root_str, "path": root_str})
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


def _sniff_dir_badge(entry: Path) -> str | None:
    """Fast bounded check to tag LeRobot / HDF5 (incl. per-frame episode subdirs) / MCAP folders."""
    try:
        if (entry / "meta" / "info.json").is_file():
            return "lerobot"
        # Peek at most 16 direct children to detect ALOHA HDF5, MCAP, or per-frame HDF5 subdirs
        checked = 0
        subdirs: list[Path] = []
        with os.scandir(entry) as it:
            for child in it:
                checked += 1
                if checked > 16:
                    break
                name_l = child.name.lower()
                if name_l.endswith((".hdf5", ".h5")):
                    return "hdf5"
                if name_l.endswith(".mcap"):
                    return "mcap"
                if name_l.endswith(".bag"):
                    return "rosbag"
                if _TFRECORD_BROWSE_RE.search(child.name):
                    return "rlds"
                if len(subdirs) < 4 and not child.name.startswith("."):
                    try:
                        if child.is_dir(follow_symlinks=True):
                            subdirs.append(Path(child.path))
                    except OSError:
                        pass
        for sub in subdirs:
            sub_checked = 0
            try:
                with os.scandir(sub) as sit:
                    for schild in sit:
                        sub_checked += 1
                        if sub_checked > 8:
                            break
                        sname_l = schild.name.lower()
                        if sname_l.endswith((".hdf5", ".h5")):
                            return "hdf5"
                        if sname_l.endswith(".mcap"):
                            return "mcap"
                        if sname_l.endswith(".bag"):
                            return "rosbag"
                        if _TFRECORD_BROWSE_RE.search(schild.name):
                            return "rlds"
            except OSError:
                continue
    except OSError:
        return None
    return None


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
    current_badge = _sniff_dir_badge(target)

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
                "badge": _sniff_dir_badge(p),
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
