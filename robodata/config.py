"""固定来源配置与可覆盖的数据范围。

两处数据范围都支持通过环境变量扩容，无需改动代码：

    ROBODATA_HDF5_EPISODES=0-9        # robomimic HDF5：全部 10 条 demo（531 帧）
    ROBODATA_SO100_EPISODES=0-49      # SO-100：全部 50 条（32068 帧）

两者默认都保持 V0.4 验收所用的最小范围，避免既有验收数字与访客的下载量
被动放大。范围变化会改变输入指纹，已导入批次需重新导入，这是预期行为。
"""
import os
from pathlib import Path
import shutil
import uuid

PROJECT_ROOT = Path(__file__).resolve().parents[1]
IS_SOURCE_CHECKOUT = (PROJECT_ROOT / "pyproject.toml").is_file()
REPO_ID = "jmrog/so100_sweet_pick"
REVISION = "54141acb0bd6bcb868e34b4eb328f26481d333b2"
CAMERA = "observation.images.laptop"
APP_VERSION = "2.4.4"
RULE_VERSION = "2.4.4"


def runtime_home() -> Path:
    """Resolve user-writable runtime work directory without polluting site-packages."""
    override = os.environ.get("ROBODATA_HOME", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    if IS_SOURCE_CHECKOUT:
        return PROJECT_ROOT / "work"
    return (Path.home() / ".cache" / "robodata").expanduser().resolve()


# Version-bump cache reset ONLY removes rebuildable indexes/demo caches — NEVER user recipes or mappings!
_EPHEMERAL_CACHE_ENTRIES = (
    "hdf5_index",
    "studio_demo_v1",
)

# Settings UI "Clear Cache" only deletes rebuildable indexes/demo caches — NEVER user recipes or mappings!
_UI_CLEARABLE_CACHE_ENTRIES = (
    "hdf5_index",
    "studio_demo_v1",
    "studio_recent.json",
)


def ensure_clean_runtime_caches(home: Path | None = None) -> dict[str, object]:
    """Reset ephemeral Studio caches once whenever APP_VERSION changes; never touches user exports/."""
    base = (Path(home).expanduser().resolve() if home is not None else runtime_home())
    base.mkdir(parents=True, exist_ok=True)
    marker = base / ".runtime_version"
    prev_version: str | None = None
    if marker.is_file():
        try:
            prev_version = marker.read_text(encoding="utf-8").strip() or None
        except OSError:
            prev_version = None

    if prev_version == APP_VERSION:
        return {"cleaned": False, "previous_version": prev_version, "current_version": APP_VERSION, "removed": []}

    removed: list[str] = []
    for name in _EPHEMERAL_CACHE_ENTRIES:
        target = base / name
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
                removed.append(name)
        except OSError:
            continue

    tmp = base / f".runtime_version.{uuid.uuid4().hex[:8]}.tmp"
    try:
        tmp.write_text(APP_VERSION + "\n", encoding="utf-8")
        tmp.replace(marker)
    except OSError:
        pass
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)

    return {
        "cleaned": bool(removed),
        "previous_version": prev_version,
        "current_version": APP_VERSION,
        "removed": removed,
    }


def default_data_root() -> Path:
    if IS_SOURCE_CHECKOUT:
        return PROJECT_ROOT / "data" / "so100_sweet_pick"
    return runtime_home() / "data" / "so100_sweet_pick"


def default_report_root() -> Path:
    if IS_SOURCE_CHECKOUT:
        return PROJECT_ROOT / "reports"
    override = os.environ.get("ROBODATA_HOME", "").strip()
    if override:
        return Path(override).expanduser().resolve() / "reports"
    return (Path.cwd() / "robodata-reports").resolve()


DEFAULT_WORK_ROOT = runtime_home()
DEFAULT_DATA_ROOT = default_data_root()
DEFAULT_REPORT_ROOT = default_report_root()
DEFAULT_RULE_PARAMS = {
    "interval_relative_tolerance": 0.10,
    "timestamp_absolute_tolerance": 0.00001,
    "static_min_frames": 8.0,
    "static_epsilon": 1e-6,
    "spike_min_abs": 2.5,
    "spike_ratio": 15.0,
    "max_step_delta": 0.0,
}
FIELD_NAMES = ["main_shoulder_pan", "main_shoulder_lift", "main_elbow_flex", "main_wrist_flex", "main_wrist_roll", "main_gripper"]


def parse_episode_range(raw, default):
    """解析 "0-9" / "0,1,2" / "0-2,5" 形式的数据范围。

    空值返回默认范围的副本；非法输入抛出 ValueError，避免静默使用错误范围。
    返回值已排序去重，便于直接参与输入指纹计算。
    """
    text = (raw or "").strip()
    if not text:
        return list(default)
    items = []
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            lo_text, _, hi_text = part.partition("-")
            try:
                lo, hi = int(lo_text), int(hi_text)
            except ValueError as exc:
                raise ValueError(f"数据范围片段无法解析：{part}") from exc
            if hi < lo:
                raise ValueError(f"数据范围区间上界小于下界：{part}")
            items.extend(range(lo, hi + 1))
        else:
            try:
                items.append(int(part))
            except ValueError as exc:
                raise ValueError(f"数据范围片段无法解析：{part}") from exc
    if not items:
        raise ValueError(f"数据范围为空：{raw!r}")
    if any(index < 0 for index in items):
        raise ValueError(f"数据范围不能为负：{raw!r}")
    return sorted(set(items))


def _safe_env_episode_range(env_name: str, default: tuple[int, ...]) -> list[int]:
    try:
        return parse_episode_range(os.environ.get(env_name), default)
    except ValueError:
        return list(default)


HDF5_EPISODES = _safe_env_episode_range("ROBODATA_HDF5_EPISODES", (0, 1, 2))

# SO-100 任务范围。默认 5 条（浏览子集，约 53 MB）；全集 50 条 / 32068 帧
# 通过 ROBODATA_SO100_EPISODES=0-49 启用（单相机约 650 MB）。
SO100_EPISODES = _safe_env_episode_range("ROBODATA_SO100_EPISODES", (0, 1, 2, 3, 4))
EPISODES = tuple(SO100_EPISODES)
