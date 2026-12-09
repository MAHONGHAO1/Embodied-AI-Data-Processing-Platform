"""Non-destructive curation recipe mutations and one-click batch actions on StudioSession."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .curation import (
    compute_before_after_summary,
    normalize_segments,
    normalize_spike_repairs,
    save_recipe,
)
from .metrics import effective_episode_score_and_grade, episode_min_stream_frames
from .session import StudioSession, _sort_episodes_bad_first


def apply_curation_mutation(
    session: StudioSession,
    *,
    recipe_cache_root: Path | None,
    decisions: dict[str, str] | None = None,
    trims: dict[str, list[int] | None] | None = None,
    task_overrides: dict[str, str | None] | None = None,
    segments: dict[str, list[dict[str, Any]] | None] | None = None,
    spike_repairs: dict[str, list[dict[str, Any]] | None] | None = None,
) -> dict[str, Any]:
    with session._lock:
        cur_decisions = dict(session.recipe.get("decisions") or {})
        cur_trims = dict(session.recipe.get("trims") or {})
        cur_tasks = dict(session.recipe.get("task_overrides") or {})
        cur_segments = dict(session.recipe.get("segments") or {})
        cur_repairs = dict(session.recipe.get("spike_repairs") or {})

        if decisions:
            for ep_str, val in decisions.items():
                if val not in {"keep", "drop", "unreviewed"}:
                    raise ValueError(f"无效筛选状态：{val}")
                if val == "unreviewed":
                    cur_decisions.pop(str(ep_str), None)
                else:
                    cur_decisions[str(ep_str)] = val

        if trims:
            for ep_str, bounds in trims.items():
                if bounds is None:
                    cur_trims.pop(str(ep_str), None)
                else:
                    if not isinstance(bounds, (list, tuple)) or len(bounds) != 2:
                        raise ValueError(f"无效的裁剪范围：{bounds}")
                    ep_idx = int(ep_str)
                    if ep_idx not in session.episodes:
                        raise KeyError(f"未找到轨迹 #{ep_idx}")
                    n_frames = int(session.episodes[ep_idx]["row_count"])
                    if n_frames <= 0:
                        cur_trims.pop(str(ep_str), None)
                        continue
                    t_in = max(0, min(n_frames - 1, int(bounds[0])))
                    t_out = max(t_in, min(n_frames - 1, int(bounds[1])))
                    if t_in == 0 and t_out == n_frames - 1:
                        cur_trims.pop(str(ep_str), None)
                    else:
                        cur_trims[str(ep_str)] = [t_in, t_out]

        if task_overrides:
            for ep_str, text in task_overrides.items():
                ep_idx = int(ep_str)
                if ep_idx not in session.episodes:
                    raise KeyError(f"未找到轨迹 #{ep_idx}")
                cleaned = (text or "").strip() if text is not None else ""
                orig_task = str(session.episodes[ep_idx].get("task") or "").strip()
                if not cleaned or cleaned == orig_task:
                    cur_tasks.pop(str(ep_str), None)
                else:
                    cur_tasks[str(ep_str)] = cleaned

        if segments:
            for ep_str, raw_segs in segments.items():
                ep_idx = int(ep_str)
                if ep_idx not in session.episodes:
                    raise KeyError(f"未找到轨迹 #{ep_idx}")
                if not raw_segs:
                    cur_segments.pop(str(ep_str), None)
                else:
                    n_frames = int(session.episodes[ep_idx]["row_count"])
                    base_task = cur_tasks.get(str(ep_str)) or str(session.episodes[ep_idx].get("task") or "robot demonstration")
                    norm = normalize_segments(raw_segs, n_frames, base_task)
                    if norm:
                        cur_segments[str(ep_str)] = norm
                    else:
                        cur_segments.pop(str(ep_str), None)

        if spike_repairs:
            for ep_str, raw_reps in spike_repairs.items():
                ep_idx = int(ep_str)
                if ep_idx not in session.episodes:
                    raise KeyError(f"未找到轨迹 #{ep_idx}")
                if not raw_reps:
                    cur_repairs.pop(str(ep_str), None)
                else:
                    n_frames = int(session.episodes[ep_idx]["row_count"])
                    norm_reps = normalize_spike_repairs(raw_reps, n_frames)
                    if norm_reps:
                        cur_repairs[str(ep_str)] = norm_reps
                    else:
                        cur_repairs.pop(str(ep_str), None)

        session.recipe["decisions"] = cur_decisions
        session.recipe["trims"] = cur_trims
        session.recipe["task_overrides"] = cur_tasks
        session.recipe["segments"] = cur_segments
        session.recipe["spike_repairs"] = cur_repairs
        save_recipe(session.recipe, recipe_cache_root)
        ep_list = _sort_episodes_bad_first(list(session.episodes.values()))
        summary = compute_before_after_summary(ep_list, session.recipe, repo_or_path=session.repo_or_path)
        return {"recipe": session.recipe, "summary": summary}


def apply_batch_action(
    session: StudioSession,
    *,
    recipe_cache_root: Path | None,
    action: str,
    score_threshold: int = 60,
    task_text: str | None = None,
    find_text: str | None = None,
    replace_text: str | None = None,
    episode_indices: list[int] | None = None,
) -> dict[str, Any]:
    with session._lock:
        decisions = dict(session.recipe.get("decisions") or {})
        trims = dict(session.recipe.get("trims") or {})
        task_overrides = dict(session.recipe.get("task_overrides") or {})
        segments = dict(session.recipe.get("segments") or {})
        spike_repairs = dict(session.recipe.get("spike_repairs") or {})
        affected = 0

        if action == "drop_below_score":
            for ep_idx, ep in session.episodes.items():
                eff_score, _ = effective_episode_score_and_grade(ep, session.recipe)
                if eff_score < score_threshold:
                    decisions[str(ep_idx)] = "drop"
                    affected += 1
        elif action == "drop_hard_errors":
            for ep_idx, ep in session.episodes.items():
                _, eff_grade = effective_episode_score_and_grade(ep, session.recipe)
                if eff_grade == "error":
                    decisions[str(ep_idx)] = "drop"
                    affected += 1
        elif action == "adopt_all_trims":
            for ep_idx, ep in session.episodes.items():
                key = str(ep_idx)
                if decisions.get(key) == "drop":
                    continue
                m = ep.get("metrics") or {}
                t_in = m.get("suggested_trim_in")
                t_out = m.get("suggested_trim_out")
                if t_in is not None and t_out is not None:
                    n_frames = int(ep.get("row_count", 0))
                    min_sf = episode_min_stream_frames(ep)
                    max_out = (min_sf - 1) if (min_sf is not None and min_sf >= 1) else max(0, n_frames - 1)
                    cur_bounds = trims.get(key)
                    if cur_bounds and len(cur_bounds) == 2:
                        max_out = min(max_out, int(cur_bounds[1]))
                    clamped_out = min(int(t_out), max_out)
                    clamped_in = min(int(t_in), clamped_out)
                    trims[key] = [max(0, clamped_in), max(0, clamped_out)]
                    affected += 1
        elif action == "align_tail_mismatches":
            for ep_idx, ep in session.episodes.items():
                key = str(ep_idx)
                if decisions.get(key) == "drop":
                    continue
                n_frames = int(ep.get("row_count", 0))
                min_sf = episode_min_stream_frames(ep)
                if min_sf is None or n_frames <= 1:
                    continue
                cur_bounds = trims.get(key)
                cur_in = max(0, min(n_frames - 1, int(cur_bounds[0]))) if cur_bounds else 0
                cur_out = max(cur_in, min(n_frames - 1, int(cur_bounds[1]))) if cur_bounds else (n_frames - 1)
                target_out = min_sf - 1
                if cur_out > target_out and cur_in <= target_out:
                    trims[key] = [cur_in, target_out]
                    affected += 1
        elif action == "relabel_tasks":
            target_set = set(int(i) for i in episode_indices) if episode_indices else None
            new_val = (task_text or "").strip()
            needle = find_text if (find_text is not None and find_text != "") else ""
            repl = replace_text if replace_text is not None else ""
            if not new_val and not needle:
                raise ValueError("批量改指令需要提供新的任务文本或查找替换关键词")
            for ep_idx, ep in session.episodes.items():
                if decisions.get(str(ep_idx)) == "drop":
                    continue
                if target_set is not None and ep_idx not in target_set:
                    continue
                key = str(ep_idx)
                orig_t = str(ep.get("task") or "").strip()
                cur_t = task_overrides.get(key) or orig_t
                ep_changed = False
                if needle:
                    updated_t = cur_t.replace(needle, repl).strip()
                    if updated_t and updated_t != cur_t:
                        if updated_t == orig_t:
                            task_overrides.pop(key, None)
                        else:
                            task_overrides[key] = updated_t
                        ep_changed = True
                    if key in segments:
                        new_segs = []
                        seg_changed = False
                        for s in segments[key]:
                            st_old = str(s.get("task") or "")
                            st_new = st_old.replace(needle, repl).strip() or st_old
                            if st_new != st_old:
                                seg_changed = True
                            new_segs.append({**s, "task": st_new})
                        if seg_changed:
                            segments[key] = new_segs
                            ep_changed = True
                elif new_val:
                    if new_val != cur_t:
                        if new_val == orig_t:
                            task_overrides.pop(key, None)
                        else:
                            task_overrides[key] = new_val
                        ep_changed = True
                    if key in segments:
                        segments[key] = [{**s, "task": new_val} for s in segments[key]]
                        ep_changed = True
                if ep_changed:
                    affected += 1
        elif action == "repair_all_spikes":
            for ep_idx, ep in session.episodes.items():
                if decisions.get(str(ep_idx)) == "drop":
                    continue
                reps = (ep.get("metrics") or {}).get("repairable_spikes") or []
                if reps:
                    norm = normalize_spike_repairs(reps, int(ep["row_count"]))
                    if norm:
                        spike_repairs[str(ep_idx)] = norm
                        affected += 1
        elif action == "reset_all":
            affected = len(decisions) + len(trims) + len(task_overrides) + len(segments) + len(spike_repairs)
            decisions = {}
            trims = {}
            task_overrides = {}
            segments = {}
            spike_repairs = {}
        else:
            raise ValueError(f"未知批量操作：{action}")

        session.recipe["decisions"] = decisions
        session.recipe["trims"] = trims
        session.recipe["task_overrides"] = task_overrides
        session.recipe["segments"] = segments
        session.recipe["spike_repairs"] = spike_repairs
        save_recipe(session.recipe, recipe_cache_root)
        ep_list = _sort_episodes_bad_first(list(session.episodes.values()))
        summary = compute_before_after_summary(ep_list, session.recipe, repo_or_path=session.repo_or_path)
        return {"affected": affected, "recipe": session.recipe, "summary": summary}
