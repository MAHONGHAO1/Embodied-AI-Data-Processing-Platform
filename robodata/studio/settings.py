"""Persistent RoboData Studio user settings, hardware self-check, cache manager & OS folder opener."""

from __future__ import annotations

import ipaddress
import json
import os
from pathlib import Path
import platform
import re
import shutil
import socket
import subprocess
import sys
import threading
from typing import Any
from urllib.parse import urlparse
import uuid

from ..config import _UI_CLEARABLE_CACHE_ENTRIES, runtime_home
from .export_accel import available_memory_gb, probe_hardware_h264_config
from .fs import detect_os_family, is_headless_or_ssh, is_loopback_host, is_unc_or_device_path, normalize_user_path, reject_unc_path
from .robot_profiles import normalize_robot_profile_spec
from .settings_reports import write_export_html_report

_SETTINGS_LOCK = threading.Lock()

VALID_ACCEL_MODES = {"auto", "gpu", "cpu_mp", "cpu_compat"}
VALID_VIDEO_PRESETS = {"ultrafast", "veryfast", "fast"}
VALID_INSPECT_PROFILES = {"balanced", "strict", "relaxed"}
VALID_IDLE_SENSITIVITIES = {"normal", "sensitive", "conservative"}
VALID_UI_MODES = {"simple", "pro"}

DEFAULT_SETTINGS: dict[str, Any] = {
    "accel_mode": "auto",
    "video_preset": "veryfast",
    "video_crf": 23,
    "default_export_dir": "",
    "inspect_profile": "balanced",
    "robot_profile": "auto",
    "default_min_frames": 16,
    "idle_trim_sensitivity": "normal",
    "hf_endpoint": "",
    "hf_token": "",
    "default_ui_mode": "simple",
    "auto_save_html_report": True,
    "auto_open_export_folder": False,
    "vlm_enabled": False,
    "vlm_base_url": "",
    "vlm_model": "",
    "vlm_api_key": "",
}


def settings_file_path(base_dir: Path | None = None) -> Path:
    root = (base_dir or runtime_home()).resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root / "studio_settings.json"


def normalize_accel_mode(raw: str | None) -> str:
    val = str(raw or "auto").strip().lower()
    if val == "compat":
        return "cpu_compat"
    if val not in VALID_ACCEL_MODES:
        raise ValueError("加速模式 accel_mode 必须是 auto、gpu、cpu_mp 或 cpu_compat")
    return val


def _mask_secret(token: str) -> str:
    t = token.strip()
    if not t:
        return ""
    if len(t) <= 12:
        return "****"
    return f"{t[:4]}••••{t[-4:]}"


_NON_CANONICAL_NUMERIC_HOST_RE = re.compile(r"^(?:0x[0-9a-f]+|0[0-7]+|\d+)(?:\.(?:0x[0-9a-f]+|0[0-7]+|\d+)){0,3}$", re.IGNORECASE)


def is_public_global_ip(raw_ip: str) -> bool:
    """Return True iff raw_ip is a strictly global public IP (unwrapping IPv6-mapped/6to4/Teredo)."""
    clean = raw_ip.strip().split("%", 1)[0]
    try:
        ip = ipaddress.ip_address(clean)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        elif ip.sixtofour is not None:
            ip = ip.sixtofour
        elif ip.teredo is not None:
            return is_public_global_ip(str(ip.teredo[1]))
    return bool(
        ip.is_global
        and not ip.is_private
        and not ip.is_loopback
        and not ip.is_link_local
        and not ip.is_multicast
        and not ip.is_reserved
        and not ip.is_unspecified
    )


def _validate_outbound_url(raw: str, *, label: str, allow_local_http: bool) -> str:
    url = raw.strip().rstrip("/")
    if not url:
        return ""
    parsed = urlparse(url)
    allowed_schemes = {"http", "https"} if allow_local_http else {"https"}
    if parsed.scheme not in allowed_schemes or not parsed.netloc or not parsed.hostname:
        raise ValueError(
            f"{label} 必须是合法的 https:// 域名" + ("（或本地 http://127.0.0.1）" if allow_local_http else "（禁止明文 http://）")
        )
    if parsed.username or parsed.password or "@" in parsed.netloc:
        raise ValueError(f"{label} 不能包含用户名或密码")
    if parsed.query or parsed.fragment:
        raise ValueError(f"{label} 不能包含查询参数或锚点")
    if any(ch in url for ch in (" ", "\t", "\r", "\n", ";", "&", "|", "`", "$", "'", '"', "<", ">")):
        raise ValueError(f"{label} 包含非法空白或特殊字符")
    host = parsed.hostname.strip().lower().rstrip(".")
    if "%" in host:
        raise ValueError(f"{label} 不能包含 IPv6 作用域标识")
    is_local = host in {"127.0.0.1", "localhost", "::1"}
    allow_local = allow_local_http and is_local
    if parsed.scheme == "http" and not allow_local:
        raise ValueError(f"非本机 {label} 必须使用 https://")
    if not allow_local:
        if host in {"localhost"} or host.endswith((".localhost", ".local", ".internal")):
            raise ValueError(f"{label} 不能指向本机或内网域名")
        try:
            ipaddress.ip_address(host)
            if not is_public_global_ip(host):
                raise ValueError(f"{label} 不能指向私网、回环或云元数据 IP")
        except ValueError as exc:
            if label in str(exc):
                raise
            # Reject hex/octal/decimal/shorthand IPv4 encodings (e.g. 0xa9fea9fe, 2852039166, 127.1)
            if _NON_CANONICAL_NUMERIC_HOST_RE.match(host):
                raise ValueError(f"{label} 禁止使用非标准数字 IP 编码") from None
    return url


def _validate_hf_endpoint(raw: str) -> str:
    """Validate HF mirror endpoint: HTTPS only, no credentials/query/fragment, no SSRF targets."""
    return _validate_outbound_url(raw, label="HF 镜像地址", allow_local_http=False)


def validate_vlm_base_url(raw: str) -> str:
    """Validate OpenAI-compatible VLM base URL: HTTPS for cloud or explicit loopback HTTP for local Ollama/vLLM."""
    return _validate_outbound_url(raw, label="VLM 接口地址", allow_local_http=True)


def verify_resolved_vlm_host(base_url: str) -> None:
    """Resolve hostname immediately before HTTP request to block DNS-to-private/metadata SSRF."""
    parsed = urlparse(base_url)
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    is_local = host in {"127.0.0.1", "localhost", "::1"}
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        return  # Let requests surface connection/DNS failure cleanly
    for _fam, _st, _proto, _canon, sockaddr in infos:
        ip_str = str(sockaddr[0]).split("%", 1)[0]
        if is_local:
            try:
                if not ipaddress.ip_address(ip_str).is_loopback:
                    raise ValueError(f"本地 VLM 地址 {host} 解析到了非回环 IP ({ip_str})")
            except ValueError as exc:
                if "解析到了" in str(exc):
                    raise
        elif not is_public_global_ip(ip_str):
            raise ValueError(f"VLM 域名 {host} 解析到了私网或云元数据 IP ({ip_str})，已出于 SSRF 防护拦截")


def _parse_bounded_int(val: Any, *, field: str, lo: int, hi: int) -> int:
    if isinstance(val, bool):
        raise ValueError(f"{field} 必须是整数")
    try:
        iv = int(val)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} 必须是整数") from exc
    if iv < lo or iv > hi:
        raise ValueError(f"{field} 必须在 {lo} 到 {hi} 之间")
    return iv


_ENUM_FIELD_RULES: dict[str, tuple[set[str], str]] = {
    "video_preset": (VALID_VIDEO_PRESETS, "视频预设必须是 ultrafast、veryfast 或 fast"),
    "inspect_profile": (VALID_INSPECT_PROFILES, "质检预设必须是 balanced、strict 或 relaxed"),
    "idle_trim_sensitivity": (VALID_IDLE_SENSITIVITIES, "发呆灵敏度必须是 normal、sensitive 或 conservative"),
    "default_ui_mode": (VALID_UI_MODES, "默认界面模式必须是 simple 或 pro"),
}
_INT_FIELD_BOUNDS: dict[str, tuple[int, int]] = {
    "video_crf": (18, 28),
    "default_min_frames": (1, 1000),
}
_BOOL_FIELDS = ("auto_save_html_report", "auto_open_export_folder", "vlm_enabled")
_STRIPPED_STR_FIELDS: dict[str, int | None] = {
    "default_export_dir": None,
    "hf_token": None,
    "vlm_model": 120,
    "vlm_api_key": None,
}


def _sanitize_int_field(raw_val: Any, lo: int, hi: int) -> int | None:
    if raw_val is None or isinstance(raw_val, bool):
        return None
    try:
        return max(lo, min(hi, int(raw_val)))
    except (TypeError, ValueError):
        return None


def _sanitize_settings(raw: dict[str, Any]) -> dict[str, Any]:
    out = dict(DEFAULT_SETTINGS)
    if raw.get("accel_mode") is not None:
        try:
            out["accel_mode"] = normalize_accel_mode(str(raw["accel_mode"]))
        except ValueError:
            pass
    if raw.get("robot_profile") is not None:
        try:
            out["robot_profile"] = normalize_robot_profile_spec(str(raw["robot_profile"]))
        except (ValueError, OSError):
            out["robot_profile"] = "auto"
    for key, (valid_vals, _err) in _ENUM_FIELD_RULES.items():
        val = str(raw.get(key) or "").strip().lower()
        if val in valid_vals:
            out[key] = val
    for key, (lo, hi) in _INT_FIELD_BOUNDS.items():
        parsed = _sanitize_int_field(raw.get(key), lo, hi)
        if parsed is not None:
            out[key] = parsed
    for key, max_len in _STRIPPED_STR_FIELDS.items():
        if isinstance(raw.get(key), str):
            text = raw[key].strip()
            out[key] = text[:max_len] if max_len is not None else text
    for key in _BOOL_FIELDS:
        if key in raw:
            out[key] = bool(raw[key])
    for key, validator in (("hf_endpoint", _validate_hf_endpoint), ("vlm_base_url", validate_vlm_base_url)):
        if isinstance(raw.get(key), str):
            try:
                out[key] = validator(raw[key])
            except ValueError:
                out[key] = ""
    return out


def _apply_env_from_settings(
    settings: dict[str, Any],
    *,
    sync_cleared_endpoint: bool = False,
    sync_cleared_token: bool = False,
    sync_cleared_vlm_key: bool = False,
) -> None:
    """Sync user-configured HF mirror/token into process env safely."""
    ep = str(settings.get("hf_endpoint") or "").strip()
    if ep:
        os.environ["HF_ENDPOINT"] = ep
    elif sync_cleared_endpoint:
        os.environ.pop("HF_ENDPOINT", None)
    tok = str(settings.get("hf_token") or "").strip()
    if tok:
        os.environ["HF_TOKEN"] = tok
    elif sync_cleared_token:
        os.environ.pop("HF_TOKEN", None)
        os.environ.pop("HUGGING_FACE_HUB_TOKEN", None)
    if sync_cleared_vlm_key:
        os.environ.pop("VLM_API_KEY", None)


def _load_raw_settings_unlocked(path: Path) -> dict[str, Any]:
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            pass
    return {}


def load_settings(base_dir: Path | None = None, *, sync_env: bool = True) -> dict[str, Any]:
    path = settings_file_path(base_dir)
    with _SETTINGS_LOCK:
        raw = _load_raw_settings_unlocked(path)
        if raw:
            cleaned = _sanitize_settings(raw)
            if sync_env:
                _apply_env_from_settings(cleaned)
            return cleaned
        return dict(DEFAULT_SETTINGS)


def effective_video_preset(
    explicit: str | None = None,
    *,
    fallback_preset: str,
    base_dir: Path | None = None,
) -> str:
    """Resolve video preset: explicit > saved user setting (if file exists) > ROBODATA_VIDEO_PRESET > fallback."""
    valid = {"ultrafast", "superfast", "veryfast", "faster", "fast", "medium"}
    if explicit and str(explicit).strip().lower() in valid:
        return str(explicit).strip().lower()
    env_preset = os.getenv("ROBODATA_VIDEO_PRESET", "").strip().lower()
    path = settings_file_path(base_dir)
    with _SETTINGS_LOCK:
        raw = _load_raw_settings_unlocked(path)
    saved_vp = str(raw.get("video_preset") or "").strip().lower()
    if saved_vp in VALID_VIDEO_PRESETS:
        return saved_vp
    if env_preset in valid:
        return env_preset
    return fallback_preset


def _apply_secret_patch(
    merged: dict[str, Any],
    patch: dict[str, Any],
    *,
    field: str,
    clear_flag: str,
    label: str,
) -> bool:
    if patch.get(clear_flag):
        merged[field] = ""
        return True
    if field in patch and patch[field] is not None:
        val = str(patch[field]).strip()
        if any(ch in val for ch in ("\r", "\n", "\x00")):
            raise ValueError(f"{label} 不能包含换行符或控制字符")
        if val:
            merged[field] = val
    return False


def _apply_settings_patch(merged: dict[str, Any], patch: dict[str, Any]) -> tuple[bool, bool, bool]:
    if patch.get("accel_mode") is not None:
        merged["accel_mode"] = normalize_accel_mode(str(patch["accel_mode"]))
    if patch.get("robot_profile") is not None:
        merged["robot_profile"] = normalize_robot_profile_spec(str(patch["robot_profile"]))
    for key, (valid_vals, err_msg) in _ENUM_FIELD_RULES.items():
        if patch.get(key) is not None:
            val = str(patch[key]).strip().lower()
            if val not in valid_vals:
                raise ValueError(err_msg)
            merged[key] = val
    for key, (lo, hi) in _INT_FIELD_BOUNDS.items():
        if patch.get(key) is not None:
            merged[key] = _parse_bounded_int(patch[key], field=key, lo=lo, hi=hi)
    for key in _BOOL_FIELDS:
        if patch.get(key) is not None:
            merged[key] = bool(patch[key])
    if patch.get("default_export_dir") is not None:
        raw_dir = str(patch["default_export_dir"]).strip()
        merged["default_export_dir"] = str(normalize_user_path(raw_dir)) if raw_dir else ""
    ep_patched = False
    if patch.get("hf_endpoint") is not None:
        merged["hf_endpoint"] = _validate_hf_endpoint(str(patch["hf_endpoint"]))
        ep_patched = True
    if patch.get("vlm_base_url") is not None:
        merged["vlm_base_url"] = validate_vlm_base_url(str(patch["vlm_base_url"]))
    if patch.get("vlm_model") is not None:
        merged["vlm_model"] = str(patch["vlm_model"]).strip()[:120]
    tok_cleared = _apply_secret_patch(merged, patch, field="hf_token", clear_flag="clear_hf_token", label="HF_TOKEN")
    vlm_key_cleared = _apply_secret_patch(
        merged, patch, field="vlm_api_key", clear_flag="clear_vlm_api_key", label="VLM API 密钥"
    )
    return ep_patched, tok_cleared, vlm_key_cleared


def _atomic_write_settings(path: Path, merged: dict[str, Any]) -> None:
    tmp = path.with_name(f"{path.stem}.{uuid.uuid4().hex[:8]}.tmp")
    payload_bytes = json.dumps(merged, ensure_ascii=False, indent=2).encode("utf-8")
    try:
        if sys.platform != "win32":
            fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as handle:
                handle.write(payload_bytes)
        else:
            tmp.write_bytes(payload_bytes)
        tmp.replace(path)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)


def update_settings(patch: dict[str, Any], base_dir: Path | None = None) -> dict[str, Any]:
    """Validate and atomically persist a partial settings update under lock."""
    path = settings_file_path(base_dir)
    with _SETTINGS_LOCK:
        raw = _load_raw_settings_unlocked(path)
        merged = _sanitize_settings(raw) if raw else dict(DEFAULT_SETTINGS)
        ep_patched, tok_cleared, vlm_key_cleared = _apply_settings_patch(merged, patch)
        _atomic_write_settings(path, merged)
        # Mutate process environment ONLY after disk persistence succeeds
        _apply_env_from_settings(
            merged,
            sync_cleared_endpoint=ep_patched,
            sync_cleared_token=tok_cleared,
            sync_cleared_vlm_key=vlm_key_cleared,
        )
        return merged


def public_settings(settings: dict[str, Any]) -> dict[str, Any]:
    """Return frontend-safe settings dict with HF token and VLM API key strictly masked (never raw secrets)."""
    tok = (
        str(settings.get("hf_token") or "")
        or str(os.environ.get("HF_TOKEN") or "")
        or str(os.environ.get("HUGGING_FACE_HUB_TOKEN") or "")
    )
    vlm_key = str(settings.get("vlm_api_key") or "") or str(os.environ.get("VLM_API_KEY") or "")
    out = {k: v for k, v in settings.items() if k not in {"hf_token", "vlm_api_key"}}
    out["hf_token_set"] = bool(tok.strip())
    out["hf_token_masked"] = _mask_secret(tok)
    out["vlm_api_key_set"] = bool(vlm_key.strip())
    out["vlm_api_key_masked"] = _mask_secret(vlm_key)
    out["effective_export_root"] = resolve_default_export_root(settings)
    return out


def resolve_default_export_root(settings: dict[str, Any] | None = None) -> str:
    cfg = settings if settings is not None else load_settings()
    custom = str(cfg.get("default_export_dir") or "").strip()
    if custom:
        try:
            return str(normalize_user_path(custom))
        except ValueError:
            pass
    return str((runtime_home() / "exports").resolve())


def inspect_hardware_profile() -> dict[str, Any]:
    """Probe local CPU, available RAM, and first-tier GPU H.264 encoder availability."""
    cpu_count = max(1, int(os.cpu_count() or 1))
    avail_ram = available_memory_gb()
    hw_cfg = probe_hardware_h264_config(640, 480, 20.0)
    gpu_codec = hw_cfg[0] if hw_cfg is not None else None
    os_fam = detect_os_family()

    if gpu_codec:
        gpu_reason_zh = f"已检测到可用硬件编码器 {gpu_codec}，支持高速低占用 H.264 导出"
        gpu_reason_en = f"Hardware encoder {gpu_codec} ready for fast H.264 export"
    elif os_fam == "macos":
        gpu_reason_zh = "未检测到可用的 Apple VideoToolbox 硬件编码器，将自动使用 CPU libx264"
        gpu_reason_en = "Apple VideoToolbox unavailable; will use CPU libx264"
    else:
        gpu_reason_zh = "未检测到可用的 NVIDIA NVENC 独显或驱动，GPU 硬编已自动禁用（仅支持 CPU）"
        gpu_reason_en = "No usable NVIDIA NVENC GPU/driver detected; GPU mode disabled"

    mp_ok = cpu_count >= 4 and (avail_ram is None or avail_ram >= 4.0)
    if mp_ok:
        mp_reason_zh = f"本机 {cpu_count} 核" + (f" · 可用内存 {avail_ram} GB" if avail_ram is not None else "") + "，大批量自动启用按相机多进程并行"
        mp_reason_en = f"{cpu_count} cores" + (f" · {avail_ram} GB free RAM" if avail_ram is not None else "") + " — eligible for multiprocess"
    else:
        mp_reason_zh = f"当前资源偏紧（{cpu_count} 核" + (f" / {avail_ram} GB 可用内存" if avail_ram is not None else "") + "），自动模式将保持低占用多线程"
        mp_reason_en = f"Constrained host ({cpu_count} cores" + (f" / {avail_ram} GB free" if avail_ram is not None else "") + ") — stays on light threads"

    return {
        "os_family": os_fam,
        "platform": platform.platform(),
        "cpu_count": cpu_count,
        "available_mem_gb": avail_ram,
        "gpu_available": bool(gpu_codec),
        "gpu_codec": gpu_codec,
        "gpu_reason_zh": gpu_reason_zh,
        "gpu_reason_en": gpu_reason_en,
        "multiprocess_eligible": mp_ok,
        "multiprocess_reason_zh": mp_reason_zh,
        "multiprocess_reason_en": mp_reason_en,
    }


def _path_size_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    if path.is_file():
        try:
            return int(path.stat().st_size)
        except OSError:
            return 0
    total = 0
    for root, _dirs, files in os.walk(path):
        for fname in files:
            try:
                total += int((Path(root) / fname).stat().st_size)
            except OSError:
                continue
    return total


def inspect_cache_usage(base_dir: Path | None = None) -> dict[str, Any]:
    """Report disk footprint of rebuildable runtime caches (strictly excluding exports/, recipes, mappings & settings)."""
    home = (base_dir or runtime_home()).resolve()
    items: list[dict[str, Any]] = []
    total_bytes = 0
    for entry in _UI_CLEARABLE_CACHE_ENTRIES:
        p = home / entry
        sz = _path_size_bytes(p)
        total_bytes += sz
        items.append({"name": entry, "size_mb": round(sz / (1024.0 ** 2), 2), "exists": p.exists()})
    return {
        "cache_root": str(home),
        "total_mb": round(total_bytes / (1024.0 ** 2), 2),
        "items": items,
    }


def clear_ephemeral_caches(base_dir: Path | None = None) -> dict[str, Any]:
    """Safely clear rebuildable caches without ever touching exports/, recipes, mappings, catalog or settings."""
    home = (base_dir or runtime_home()).resolve()
    before_bytes = sum(_path_size_bytes(home / entry) for entry in _UI_CLEARABLE_CACHE_ENTRIES)
    removed: list[str] = []
    for entry in _UI_CLEARABLE_CACHE_ENTRIES:
        target = home / entry
        if not target.exists() and not target.is_symlink():
            continue
        try:
            if target.is_symlink():
                target.unlink(missing_ok=True)
            elif target.is_dir():
                shutil.rmtree(target, ignore_errors=True)
            else:
                target.unlink(missing_ok=True)
            if not target.exists() and not target.is_symlink():
                removed.append(entry)
        except OSError:
            continue
    after_bytes = sum(_path_size_bytes(home / entry) for entry in _UI_CLEARABLE_CACHE_ENTRIES)
    after = inspect_cache_usage(home)
    freed_mb = round(max(0, before_bytes - after_bytes) / (1024.0 ** 2), 2)
    return {"removed": removed, "freed_mb": freed_mb, "cache": after}


def open_local_folder(path: str) -> dict[str, Any]:
    """Open an existing local directory in OS file explorer (strictly local desktop loopback only)."""
    host = os.getenv("ROBODATA_WEB_HOST", "127.0.0.1").strip()
    if not is_loopback_host(host) or is_headless_or_ssh():
        raise PermissionError("远程监听或无头 SSH 模式下禁止打开服务端本地文件管理器")
    raw_text = reject_unc_path(path)
    target = normalize_user_path(raw_text)
    if is_unc_or_device_path(str(target)) or str(target.drive).startswith("\\\\"):
        raise ValueError("出于安全原因，禁止打开 UNC 网络共享路径")
    if not target.is_dir():
        raise FileNotFoundError(f"目录不存在：{target}")
    if os.getenv("ROBODATA_NO_OS_OPEN", "").strip().lower() in {"1", "true", "yes"}:
        return {"ok": True, "path": str(target), "dry_run": True}
    if sys.platform == "win32":
        os.startfile(str(target), "explore")  # type: ignore[attr-defined]
    else:
        safe_env = {
            k: v for k, v in os.environ.items()
            if k not in {"HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "VLM_API_KEY", "OPENAI_API_KEY"}
        }
        cmd = ["open", str(target)] if sys.platform == "darwin" else ["xdg-open", str(target)]
        subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            env=safe_env,
        )
    return {"ok": True, "path": str(target), "dry_run": False}


__all__ = [
    "DEFAULT_SETTINGS",
    "VALID_ACCEL_MODES",
    "VALID_IDLE_SENSITIVITIES",
    "VALID_INSPECT_PROFILES",
    "VALID_UI_MODES",
    "VALID_VIDEO_PRESETS",
    "clear_ephemeral_caches",
    "effective_video_preset",
    "inspect_cache_usage",
    "inspect_hardware_profile",
    "is_public_global_ip",
    "load_settings",
    "normalize_accel_mode",
    "open_local_folder",
    "public_settings",
    "resolve_default_export_root",
    "settings_file_path",
    "update_settings",
    "validate_vlm_base_url",
    "verify_resolved_vlm_host",
    "write_export_html_report",
]
