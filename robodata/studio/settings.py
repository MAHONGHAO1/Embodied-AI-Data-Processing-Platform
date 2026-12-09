"""Persistent RoboData Studio user settings, hardware self-check, cache manager & OS folder opener."""

from __future__ import annotations

import html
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


def _sanitize_settings(raw: dict[str, Any]) -> dict[str, Any]:
    out = dict(DEFAULT_SETTINGS)
    if "accel_mode" in raw and raw["accel_mode"] is not None:
        try:
            out["accel_mode"] = normalize_accel_mode(str(raw["accel_mode"]))
        except ValueError:
            pass
    if str(raw.get("video_preset") or "").strip().lower() in VALID_VIDEO_PRESETS:
        out["video_preset"] = str(raw["video_preset"]).strip().lower()
    if "video_crf" in raw and raw["video_crf"] is not None and not isinstance(raw["video_crf"], bool):
        try:
            out["video_crf"] = max(18, min(28, int(raw["video_crf"])))
        except (TypeError, ValueError):
            pass
    if isinstance(raw.get("default_export_dir"), str):
        out["default_export_dir"] = raw["default_export_dir"].strip()
    if str(raw.get("inspect_profile") or "").strip().lower() in VALID_INSPECT_PROFILES:
        out["inspect_profile"] = str(raw["inspect_profile"]).strip().lower()
    if "default_min_frames" in raw and raw["default_min_frames"] is not None and not isinstance(raw["default_min_frames"], bool):
        try:
            out["default_min_frames"] = max(1, min(1000, int(raw["default_min_frames"])))
        except (TypeError, ValueError):
            pass
    if str(raw.get("idle_trim_sensitivity") or "").strip().lower() in VALID_IDLE_SENSITIVITIES:
        out["idle_trim_sensitivity"] = str(raw["idle_trim_sensitivity"]).strip().lower()
    if isinstance(raw.get("hf_endpoint"), str):
        try:
            out["hf_endpoint"] = _validate_hf_endpoint(raw["hf_endpoint"])
        except ValueError:
            out["hf_endpoint"] = ""
    if isinstance(raw.get("hf_token"), str):
        out["hf_token"] = raw["hf_token"].strip()
    if str(raw.get("default_ui_mode") or "").strip().lower() in VALID_UI_MODES:
        out["default_ui_mode"] = str(raw["default_ui_mode"]).strip().lower()
    if "auto_save_html_report" in raw:
        out["auto_save_html_report"] = bool(raw["auto_save_html_report"])
    if "auto_open_export_folder" in raw:
        out["auto_open_export_folder"] = bool(raw["auto_open_export_folder"])
    if "vlm_enabled" in raw:
        out["vlm_enabled"] = bool(raw["vlm_enabled"])
    if isinstance(raw.get("vlm_base_url"), str):
        try:
            out["vlm_base_url"] = validate_vlm_base_url(raw["vlm_base_url"])
        except ValueError:
            out["vlm_base_url"] = ""
    if isinstance(raw.get("vlm_model"), str):
        out["vlm_model"] = raw["vlm_model"].strip()[:120]
    if isinstance(raw.get("vlm_api_key"), str):
        out["vlm_api_key"] = raw["vlm_api_key"].strip()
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


def update_settings(patch: dict[str, Any], base_dir: Path | None = None) -> dict[str, Any]:
    """Validate and atomically persist a partial settings update under lock."""
    path = settings_file_path(base_dir)
    with _SETTINGS_LOCK:
        raw = _load_raw_settings_unlocked(path)
        merged = _sanitize_settings(raw) if raw else dict(DEFAULT_SETTINGS)
        ep_patched = False
        tok_cleared = False
        vlm_key_cleared = False

        if "accel_mode" in patch and patch["accel_mode"] is not None:
            merged["accel_mode"] = normalize_accel_mode(str(patch["accel_mode"]))
        if "video_preset" in patch and patch["video_preset"] is not None:
            vp = str(patch["video_preset"]).strip().lower()
            if vp not in VALID_VIDEO_PRESETS:
                raise ValueError("视频预设必须是 ultrafast、veryfast 或 fast")
            merged["video_preset"] = vp
        if "video_crf" in patch and patch["video_crf"] is not None:
            merged["video_crf"] = _parse_bounded_int(patch["video_crf"], field="video_crf", lo=18, hi=28)
        if "default_export_dir" in patch and patch["default_export_dir"] is not None:
            raw_dir = str(patch["default_export_dir"]).strip()
            merged["default_export_dir"] = str(normalize_user_path(raw_dir)) if raw_dir else ""
        if "inspect_profile" in patch and patch["inspect_profile"] is not None:
            prof = str(patch["inspect_profile"]).strip().lower()
            if prof not in VALID_INSPECT_PROFILES:
                raise ValueError("质检预设必须是 balanced、strict 或 relaxed")
            merged["inspect_profile"] = prof
        if "default_min_frames" in patch and patch["default_min_frames"] is not None:
            merged["default_min_frames"] = _parse_bounded_int(
                patch["default_min_frames"], field="default_min_frames", lo=1, hi=1000
            )
        if "idle_trim_sensitivity" in patch and patch["idle_trim_sensitivity"] is not None:
            sens = str(patch["idle_trim_sensitivity"]).strip().lower()
            if sens not in VALID_IDLE_SENSITIVITIES:
                raise ValueError("发呆灵敏度必须是 normal、sensitive 或 conservative")
            merged["idle_trim_sensitivity"] = sens
        if "hf_endpoint" in patch and patch["hf_endpoint"] is not None:
            merged["hf_endpoint"] = _validate_hf_endpoint(str(patch["hf_endpoint"]))
            ep_patched = True
        if patch.get("clear_hf_token"):
            merged["hf_token"] = ""
            tok_cleared = True
        elif "hf_token" in patch and patch["hf_token"] is not None:
            tok = str(patch["hf_token"]).strip()
            if any(ch in tok for ch in ("\r", "\n", "\x00")):
                raise ValueError("HF_TOKEN 不能包含换行符或控制字符")
            if tok:
                merged["hf_token"] = tok
        if "default_ui_mode" in patch and patch["default_ui_mode"] is not None:
            um = str(patch["default_ui_mode"]).strip().lower()
            if um not in VALID_UI_MODES:
                raise ValueError("默认界面模式必须是 simple 或 pro")
            merged["default_ui_mode"] = um
        if "auto_save_html_report" in patch and patch["auto_save_html_report"] is not None:
            merged["auto_save_html_report"] = bool(patch["auto_save_html_report"])
        if "auto_open_export_folder" in patch and patch["auto_open_export_folder"] is not None:
            merged["auto_open_export_folder"] = bool(patch["auto_open_export_folder"])
        if "vlm_enabled" in patch and patch["vlm_enabled"] is not None:
            merged["vlm_enabled"] = bool(patch["vlm_enabled"])
        if "vlm_base_url" in patch and patch["vlm_base_url"] is not None:
            merged["vlm_base_url"] = validate_vlm_base_url(str(patch["vlm_base_url"]))
        if "vlm_model" in patch and patch["vlm_model"] is not None:
            merged["vlm_model"] = str(patch["vlm_model"]).strip()[:120]
        if patch.get("clear_vlm_api_key"):
            merged["vlm_api_key"] = ""
            vlm_key_cleared = True
        elif "vlm_api_key" in patch and patch["vlm_api_key"] is not None:
            vk = str(patch["vlm_api_key"]).strip()
            if any(ch in vk for ch in ("\r", "\n", "\x00")):
                raise ValueError("VLM API 密钥不能包含换行符或控制字符")
            if vk:
                merged["vlm_api_key"] = vk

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


def write_export_html_report(
    target: Path,
    *,
    effective_mode: str,
    accel_label: str,
    elapsed_ms: float,
    exported_episodes: int,
    global_frame: int,
    summary: dict[str, Any],
    ts_verify: dict[str, Any],
) -> Path:
    """Save a standalone printable QUALITY_REPORT.html next to QUALITY_REPORT.json/md."""
    esc = html.escape
    doc = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<title>RoboData Studio 导出验收报告</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; max-width: 860px; margin: 32px auto; padding: 0 20px; color: #0f172a; background: #f8fafc; }}
  .card {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 12px; padding: 20px; margin-bottom: 16px; }}
  h1 {{ font-size: 20px; margin: 0 0 8px; }}
  .grid {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; margin-top: 14px; }}
  .kpi {{ background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 12px; }}
  .kpi .k {{ font-size: 12px; color: #64748b; }}
  .kpi .v {{ font-size: 18px; font-weight: 700; margin-top: 4px; }}
  .mono {{ font-family: ui-monospace, monospace; font-size: 12px; color: #334155; word-break: break-all; }}
</style>
</head>
<body>
  <div class="card">
    <h1>RoboData Studio 清洗导出验收报告</h1>
    <div class="mono">输出目录：{esc(str(target))}</div>
    <div class="grid">
      <div class="kpi"><div class="k">保留轨迹</div><div class="v">{summary.get('episodes_before', 0)} → {exported_episodes}</div></div>
      <div class="kpi"><div class="k">总帧数（精简 {summary.get('frame_savings_pct', 0)}%）</div><div class="v">{summary.get('frames_before', 0)} → {global_frame}</div></div>
      <div class="kpi"><div class="k">综合评分</div><div class="v">{summary.get('avg_score_before', 0)} → {summary.get('avg_score_after', 0)}</div></div>
    </div>
  </div>
  <div class="card">
    <div><strong>导出模式：</strong>{esc(effective_mode)} · <strong>加速引擎：</strong>{esc(accel_label)} · <strong>耗时：</strong>{elapsed_ms} ms</div>
    <div style="margin-top:8px;"><strong>PTS 容差自检：</strong>{'SKIPPED（非 LeRobot v3 格式）' if ts_verify.get('skipped_format') else ('PASS' if ts_verify.get('ok') else 'WARN')}（校验 {ts_verify.get('checked_segments', 0)} 段，最大漂移 {ts_verify.get('max_duration_drift_s', 0)} s）</div>
  </div>
</body>
</html>
"""
    out = target / "QUALITY_REPORT.html"
    out.write_text(doc, encoding="utf-8")
    return out
