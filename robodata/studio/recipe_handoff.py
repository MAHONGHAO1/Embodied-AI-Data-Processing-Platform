"""Team handoff recipe sidecar, conflict guard, and portable JSON recipe import/export.

Preserves the strict default read-only contract:
  - Opening or editing a dataset NEVER automatically writes inside `source_root`.
  - Sidecar `.robodata_recipe.json` is written ONLY on explicit user request (`save_sidecar_recipe`),
    and gracefully falls back to browser JSON download if `source_root` is a read-only share.
  - On open, if both a sidecar recipe and a differing local recipe exist, local work is NEVER
    silently overwritten; a two-choice `conflict` payload is surfaced to the user.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any
import uuid

from .curation import load_recipe, normalize_segments, normalize_spike_repairs, save_recipe
from .signal_remedies import normalize_lag_shifts, normalize_smooth_configs

SIDECAR_RECIPE_FILENAME = ".robodata_recipe.json"


def sidecar_recipe_path(source_root: Path) -> Path:
    resolved = Path(source_root).resolve()
    if resolved.is_file():
        return resolved.with_name(f"{resolved.name}{SIDECAR_RECIPE_FILENAME}")
    return resolved / SIDECAR_RECIPE_FILENAME


def parse_and_sanitize_recipe(
    raw_data: Any,
    *,
    recipe_id: str,
    source_root: Path,
    episode_rows: dict[int, int] | None = None,
) -> dict[str, Any]:
    """Validate and clamp an imported or sidecar recipe JSON object."""
    if not isinstance(raw_data, dict):
        raise ValueError("进度文件格式无效：顶层必须是 JSON 对象")
    # Unwrap `{ "recipe": { ... } }` envelope if exported with metadata wrapper
    data = raw_data["recipe"] if isinstance(raw_data.get("recipe"), dict) else raw_data

    valid_eps = set(episode_rows.keys()) if episode_rows is not None else None

    def _ep_allowed(k_str: str) -> tuple[bool, int]:
        if not k_str.lstrip("-").isdigit():
            return False, 0
        ep_i = int(k_str)
        if valid_eps is not None and ep_i not in valid_eps:
            return False, ep_i
        n_rows = int(episode_rows[ep_i]) if (episode_rows is not None and ep_i in episode_rows) else 10**9
        return True, max(1, n_rows)

    decisions: dict[str, str] = {}
    for k, v in (data.get("decisions") or {}).items():
        ks = str(k)
        ok, _ = _ep_allowed(ks)
        if ok and v in {"keep", "drop", "unreviewed"} and v != "unreviewed":
            decisions[ks] = str(v)

    trims: dict[str, list[int]] = {}
    for k, v in (data.get("trims") or {}).items():
        ks = str(k)
        ok, n_rows = _ep_allowed(ks)
        if ok and isinstance(v, list) and len(v) == 2:
            try:
                s = max(0, min(n_rows - 1, int(v[0])))
                e = max(s, min(n_rows - 1, int(v[1])))
                trims[ks] = [s, e]
            except (TypeError, ValueError):
                continue

    task_overrides: dict[str, str] = {}
    for k, v in (data.get("task_overrides") or {}).items():
        ks = str(k)
        ok, _ = _ep_allowed(ks)
        if ok and isinstance(v, str) and v.strip():
            task_overrides[ks] = v.strip()[:240]

    segments: dict[str, list[dict[str, Any]]] = {}
    for k, segs in (data.get("segments") or {}).items():
        ks = str(k)
        ok, n_rows = _ep_allowed(ks)
        if ok and isinstance(segs, list) and segs:
            norm_s = normalize_segments(segs, n_rows)
            if norm_s:
                segments[ks] = norm_s

    spike_repairs: dict[str, list[dict[str, Any]]] = {}
    raw_rep = data.get("spike_repairs")
    if isinstance(raw_rep, dict):
        for k, reps in raw_rep.items():
            ks = str(k)
            ok, n_rows = _ep_allowed(ks)
            if ok and isinstance(reps, list) and reps:
                clean_r = normalize_spike_repairs(reps, n_rows)
                if clean_r:
                    spike_repairs[ks] = clean_r

    raw_lags = normalize_lag_shifts(data.get("lag_shifts"))
    lag_shifts = {k: v for k, v in raw_lags.items() if _ep_allowed(k)[0]}

    raw_smooth = normalize_smooth_configs(data.get("smooth_configs"))
    smooth_configs = {k: v for k, v in raw_smooth.items() if _ep_allowed(k)[0]}

    return {
        "schema_version": 3,
        "session_id": recipe_id,
        "source_root": str(source_root),
        "updated_at": str(data.get("updated_at")) if data.get("updated_at") else None,
        "decisions": decisions,
        "trims": trims,
        "task_overrides": task_overrides,
        "segments": segments,
        "spike_repairs": spike_repairs,
        "lag_shifts": lag_shifts,
        "smooth_configs": smooth_configs,
    }


def _canonical_edits(recipe: dict[str, Any]) -> dict[str, Any]:
    dec = {str(k): str(v) for k, v in (recipe.get("decisions") or {}).items() if v in {"keep", "drop"}}
    return {
        "decisions": dec,
        "trims": recipe.get("trims") or {},
        "task_overrides": recipe.get("task_overrides") or {},
        "segments": recipe.get("segments") or {},
        "spike_repairs": recipe.get("spike_repairs") or {},
        "lag_shifts": recipe.get("lag_shifts") or {},
        "smooth_configs": recipe.get("smooth_configs") or {},
    }


def has_recipe_edits(recipe: dict[str, Any] | None) -> bool:
    if not isinstance(recipe, dict):
        return False
    canon = _canonical_edits(recipe)
    return any(bool(val) for val in canon.values())


def recipes_differ(a: dict[str, Any], b: dict[str, Any]) -> bool:
    return json.dumps(_canonical_edits(a), sort_keys=True) != json.dumps(_canonical_edits(b), sort_keys=True)


def resolve_recipe_on_open(
    *,
    recipe_id: str,
    source_root: Path,
    source_kind: str,
    cache_root: Path | None,
    episode_rows: dict[int, int],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Load local recipe and check for optional sidecar `.robodata_recipe.json` without modifying `source_root`."""
    local_recipe = load_recipe(recipe_id, source_root, cache_root)
    default_handoff: dict[str, Any] = {
        "has_sidecar": False,
        "sidecar_path": str(sidecar_recipe_path(source_root)) if source_kind == "local" else None,
        "source": "local",
        "sidecar_updated_at": None,
        "local_updated_at": local_recipe.get("updated_at"),
        "conflict": None,
    }
    if source_kind != "local":
        return local_recipe, default_handoff

    sc_path = sidecar_recipe_path(source_root)
    if not sc_path.is_file():
        return local_recipe, default_handoff

    try:
        raw_sc = json.loads(sc_path.read_text(encoding="utf-8"))
        sidecar_recipe = parse_and_sanitize_recipe(
            raw_sc, recipe_id=recipe_id, source_root=source_root, episode_rows=episode_rows
        )
    except (OSError, ValueError, TypeError):
        return local_recipe, default_handoff

    local_has = has_recipe_edits(local_recipe)
    sidecar_has = has_recipe_edits(sidecar_recipe)

    if not local_has and sidecar_has:
        save_recipe(sidecar_recipe, cache_root)
        return sidecar_recipe, {
            **default_handoff,
            "has_sidecar": True,
            "source": "sidecar_auto",
            "sidecar_updated_at": sidecar_recipe.get("updated_at"),
        }

    if local_has and sidecar_has and recipes_differ(local_recipe, sidecar_recipe):
        return local_recipe, {
            **default_handoff,
            "has_sidecar": True,
            "source": "conflict_pending",
            "sidecar_updated_at": sidecar_recipe.get("updated_at"),
            "conflict": {
                "sidecar_updated_at": sidecar_recipe.get("updated_at"),
                "local_updated_at": local_recipe.get("updated_at"),
                "sidecar_recipe": sidecar_recipe,
            },
        }

    return local_recipe, {
        **default_handoff,
        "has_sidecar": True,
        "source": "synced" if sidecar_has else "local",
        "sidecar_updated_at": sidecar_recipe.get("updated_at"),
    }


def save_sidecar_recipe(
    *,
    recipe: dict[str, Any],
    source_root: Path,
    source_kind: str,
) -> dict[str, Any]:
    """Explicitly save `.robodata_recipe.json` next to dataset, or return read-only download fallback."""
    if source_kind != "local":
        return {
            "saved": False,
            "readonly_fallback": True,
            "sidecar_path": None,
            "message": "内置演示集或云端缓存不支持写盘保存，已自动切换为下载进度小文件",
            "recipe": recipe,
        }

    sc_path = sidecar_recipe_path(source_root)
    now_iso = datetime.now(timezone.utc).isoformat()
    payload = {
        **recipe,
        "schema_version": 3,
        "updated_at": now_iso,
    }
    tmp = sc_path.with_name(f".robodata_recipe.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
        tmp.replace(sc_path)
    except OSError:
        if tmp.exists():
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
        return {
            "saved": False,
            "readonly_fallback": True,
            "sidecar_path": str(sc_path),
            "message": "该文件夹所在磁盘为只读权限，已自动为你切换为下载进度小文件发给同事",
            "recipe": payload,
        }

    return {
        "saved": True,
        "readonly_fallback": False,
        "sidecar_path": str(sc_path),
        "updated_at": now_iso,
        "message": f"进度已存至数据目录旁（{sc_path.name}），同事插上硬盘即可接着干",
        "recipe": payload,
    }


def save_session_sidecar_for(session: Any, *, cache_root: Path | None) -> dict[str, Any]:
    with session._lock:
        res = save_sidecar_recipe(
            recipe=session.recipe,
            source_root=session.root_path,
            source_kind=session.source_kind,
        )
        if res["saved"]:
            session.recipe["updated_at"] = res["updated_at"]
            save_recipe(session.recipe, cache_root)
            session.recipe_handoff = {
                **session.recipe_handoff,
                "has_sidecar": True,
                "sidecar_path": res["sidecar_path"],
                "source": "synced",
                "sidecar_updated_at": res["updated_at"],
                "conflict": None,
            }
        handoff_copy = dict(session.recipe_handoff)
    return {**res, "recipe_handoff": handoff_copy}


def import_recipe_into_session(session: Any, raw_recipe: Any, *, cache_root: Path | None) -> dict[str, Any]:
    with session._lock:
        ep_rows = {ep_i: int(ep_d["row_count"]) for ep_i, ep_d in session.episodes.items()}
        cleaned = parse_and_sanitize_recipe(
            raw_recipe,
            recipe_id=session.recipe_id,
            source_root=session.root_path,
            episode_rows=ep_rows,
        )
        save_recipe(cleaned, cache_root)
        session.recipe = cleaned
        session.recipe_handoff = {
            **session.recipe_handoff,
            "source": "imported",
            "conflict": None,
        }
        session._insights_cache = None
    return session.snapshot()
