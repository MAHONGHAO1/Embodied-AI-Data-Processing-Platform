"""Built-in and custom JSON physical robot profiles for joint-limit and velocity envelope QC."""

from __future__ import annotations

import json
import math
from typing import Any

from .fs import normalize_user_path, validate_local_or_nas_path

BUILTIN_ROBOT_PROFILES: dict[str, dict[str, Any]] = {
    "auto": {
        "id": "auto",
        "name_zh": "自动（零配置统计推断）",
        "name_en": "Auto (Zero-Config Empirical)",
        "description_zh": "无需提前配置机型，通过边界削波贴平与发指令未动自动检测限位饱和，通吃所有机械臂",
        "description_en": "Zero-config empirical saturation & stall detection that works on any robot out of the box",
        "dof": None,
        "units": "auto",
        "joint_limits": None,
        "max_vel": None,
    },
    "so101": {
        "id": "so101",
        "name_zh": "SO-100 / SO-101（6 轴桌面机械臂）",
        "name_en": "SO-100 / SO-101 (6-DoF Arm)",
        "description_zh": "适配 HuggingFace LeRobot SO-100/SO-101（角度制 deg，含 5 关节 + 1 夹爪）",
        "description_en": "HuggingFace LeRobot SO-100/SO-101 profile (degrees: 5 arm joints + 1 gripper)",
        "dof": 6,
        "units": "deg",
        "joint_limits": [
            [-130.0, 130.0],
            [-110.0, 110.0],
            [-110.0, 110.0],
            [-115.0, 115.0],
            [-175.0, 175.0],
            [-5.0, 105.0],
        ],
        "max_vel": [260.0, 260.0, 260.0, 320.0, 360.0, 400.0],
    },
    "aloha_vx300s": {
        "id": "aloha_vx300s",
        "name_zh": "ALOHA ViperX-300S（14 轴双臂）",
        "name_en": "ALOHA ViperX-300S (14-DoF Bimanual)",
        "description_zh": "适配标准 ALOHA 双臂（弧度制 rad，左臂 6+1 夹爪、右臂 6+1 夹爪）",
        "description_en": "Standard bimanual ALOHA ViperX-300S profile (radians: 2 × [6 joints + gripper])",
        "dof": 14,
        "units": "rad",
        "joint_limits": [
            [-3.14, 3.14], [-1.85, 1.25], [-1.76, 1.60], [-3.14, 3.14], [-1.86, 2.23], [-3.14, 3.14], [0.0, 1.5],
            [-3.14, 3.14], [-1.85, 1.25], [-1.76, 1.60], [-3.14, 3.14], [-1.86, 2.23], [-3.14, 3.14], [0.0, 1.5],
        ],
        "max_vel": [3.8, 3.8, 3.8, 4.5, 4.5, 5.0, 6.0] * 2,
    },
    "piper": {
        "id": "piper",
        "name_zh": "AgileX Piper（7 轴单臂 / 14 轴双臂）",
        "name_en": "AgileX Piper (7/14-DoF)",
        "description_zh": "适配松灵 Piper 单臂或双臂（弧度制 rad）",
        "description_en": "AgileX Piper single-arm or bimanual profile (radians)",
        "dof": 7,
        "units": "rad",
        "joint_limits": [
            [-2.62, 2.62], [0.0, 3.14], [-2.97, 0.0], [-1.83, 1.83], [-1.22, 1.22], [-3.14, 3.14], [0.0, 0.08],
        ],
        "max_vel": [3.5, 3.5, 3.5, 4.2, 4.2, 5.0, 2.0],
    },
    "franka_panda": {
        "id": "franka_panda",
        "name_zh": "Franka Emika Panda（7+1 轴）",
        "name_en": "Franka Emika Panda (7+1 DoF)",
        "description_zh": "适配 Franka Panda 7 轴关节与夹爪（弧度制 rad）",
        "description_en": "Franka Emika Panda 7-DoF arm + gripper (radians)",
        "dof": 8,
        "units": "rad",
        "joint_limits": [
            [-2.8973, 2.8973],
            [-1.7628, 1.7628],
            [-2.8973, 2.8973],
            [-3.0718, -0.0698],
            [-2.8973, 2.8973],
            [-0.0175, 3.7525],
            [-2.8973, 2.8973],
            [0.0, 0.08],
        ],
        "max_vel": [2.175, 2.175, 2.175, 2.175, 2.61, 2.61, 2.61, 1.0],
    },
}

BUILTIN_PROFILE_IDS = frozenset(BUILTIN_ROBOT_PROFILES.keys())


def list_robot_profiles() -> list[dict[str, Any]]:
    """Return UI-ready metadata for all built-in robot physical profiles."""
    return [
        {
            "id": p["id"],
            "name_zh": p["name_zh"],
            "name_en": p["name_en"],
            "description_zh": p["description_zh"],
            "description_en": p["description_en"],
            "dof": p["dof"],
            "units": p["units"],
        }
        for p in BUILTIN_ROBOT_PROFILES.values()
    ]


def _validate_custom_profile_payload(data: Any, src_label: str) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ValueError(f"自定义机型配置文件必须是 JSON 对象：{src_label}")
    raw_limits = data.get("joint_limits")
    limits: list[list[float]] | None = None
    if raw_limits is not None:
        if not isinstance(raw_limits, list) or not raw_limits:
            raise ValueError("joint_limits 必须是非空 [[min, max], ...] 列表")
        limits = []
        for pair in raw_limits:
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                raise ValueError("joint_limits 每项必须是 [min, max]")
            lo, hi = float(pair[0]), float(pair[1])
            if not (math.isfinite(lo) and math.isfinite(hi)) or lo >= hi:
                raise ValueError(f"joint_limits 区间无效：[{lo}, {hi}]")
            limits.append([lo, hi])

    raw_vel = data.get("max_vel")
    max_vel: list[float] | None = None
    if raw_vel is not None:
        if not isinstance(raw_vel, list) or not raw_vel:
            raise ValueError("max_vel 必须是非空正数列表")
        max_vel = []
        for v in raw_vel:
            fv = float(v)
            if not math.isfinite(fv) or fv <= 0:
                raise ValueError(f"max_vel 必须为正数：{v}")
            max_vel.append(fv)

    if limits is None and max_vel is None:
        raise ValueError("自定义机型配置至少需要提供 joint_limits 或 max_vel")

    return {
        "id": str(data.get("id") or "custom"),
        "name_zh": str(data.get("name_zh") or data.get("name") or src_label),
        "name_en": str(data.get("name_en") or data.get("name") or src_label),
        "dof": len(limits) if limits is not None else len(max_vel or []),
        "units": str(data.get("units") or "rad"),
        "joint_limits": limits,
        "max_vel": max_vel,
    }


def normalize_robot_profile_spec(raw: str | None) -> str:
    """Validate a built-in profile ID or local JSON file path for StudioSettings."""
    val = str(raw or "auto").strip()
    if not val:
        return "auto"
    low = val.lower()
    if low in BUILTIN_PROFILE_IDS:
        return low
    validate_local_or_nas_path(val)
    resolved = normalize_user_path(val)
    validate_local_or_nas_path(str(resolved))
    if resolved.suffix.lower() != ".json":
        raise ValueError("robot_profile 必须是内置机型名称或本地 .json 配置文件路径")
    if not resolved.is_file():
        raise ValueError(f"找不到机型配置文件：{resolved}")
    _validate_custom_profile_payload(json.loads(resolved.read_text(encoding="utf-8")), resolved.name)
    return str(resolved)


def resolve_robot_profile(spec: str | None) -> dict[str, Any]:
    """Load a built-in or local JSON robot physical profile, falling back cleanly to 'auto'."""
    val = str(spec or "auto").strip()
    if not val or val.lower() in BUILTIN_PROFILE_IDS:
        return dict(BUILTIN_ROBOT_PROFILES.get(val.lower(), BUILTIN_ROBOT_PROFILES["auto"]))
    try:
        validate_local_or_nas_path(val)
        resolved = normalize_user_path(val)
        if resolved.is_file() and resolved.suffix.lower() == ".json":
            data = json.loads(resolved.read_text(encoding="utf-8"))
            return _validate_custom_profile_payload(data, resolved.name)
    except (OSError, ValueError, TypeError):
        pass
    return dict(BUILTIN_ROBOT_PROFILES["auto"])
