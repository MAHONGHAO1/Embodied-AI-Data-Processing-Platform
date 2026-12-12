"""The version chain and optional dependency sets must agree everywhere they are published.

The workbench writes ``APP_VERSION`` into every quality report. If that value
drifts from pyproject metadata, the FastAPI service, the frontend build, or the
changelog, a report can claim to come from a version that was never released.
Run with ``CHECK_RELEASE_TAG=1`` on a tagged commit to also check the Git tag.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import tomllib

import pytest

import robodata
from robodata.web import create_app

ROOT = Path(__file__).resolve().parents[1]


def _read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def _search(pattern: str, text: str, label: str) -> str:
    match = re.search(pattern, text, re.MULTILINE)
    assert match is not None, f"未在 {label} 中找到版本号"
    return match.group(1)


def collect_versions() -> dict[str, str]:
    pyproject = tomllib.loads(_read("pyproject.toml"))
    config = _read("robodata/config.py")
    frontend = json.loads(_read("frontend/package.json"))
    frontend_lock = json.loads(_read("frontend/package-lock.json"))
    changelog = _read("CHANGELOG.md")
    app = create_app()

    return {
        "pyproject.toml": pyproject["project"]["version"],
        "robodata/config.py APP_VERSION": _search(
            r'^APP_VERSION\s*=\s*"(\d+\.\d+\.\d+)"', config, "robodata/config.py"
        ),
        "robodata.__version__": robodata.__version__,
        "robodata/web.py FastAPI": app.version,
        "frontend/package.json": frontend["version"],
        "frontend/package-lock.json": frontend_lock["version"],
        "CHANGELOG.md": _search(r"^## v(\d+\.\d+\.\d+)", changelog, "CHANGELOG.md"),
    }


def test_web_py_has_no_hardcoded_semver_literals() -> None:
    web = _read("robodata/web.py")
    hardcoded = re.findall(r'"\d+\.\d+\.\d+"', web)
    assert not hardcoded, f"robodata/web.py 不得硬编码版本号字符串，应统一引用 robodata.__version__：{hardcoded}"


def test_optional_dependencies_all_equals_union_of_extras() -> None:
    pyproject = tomllib.loads(_read("pyproject.toml"))
    opt = pyproject["project"]["optional-dependencies"]
    expected_union = set(opt["web"]) | set(opt["formats"])
    actual_all = set(opt["all"])
    assert actual_all == expected_union, f"[project.optional-dependencies].all 与 web+formats 不一致：{actual_all ^ expected_union}"
    assert len(opt["all"]) == len(expected_union), "[project.optional-dependencies].all 存在重复依赖项"


def test_version_chain_agrees() -> None:
    versions = collect_versions()
    unique = set(versions.values())
    assert len(unique) == 1, "版本号不一致：" + "；".join(
        f"{label}={version}" for label, version in versions.items()
    )


def test_latest_git_tag_matches_release_version() -> None:
    if os.environ.get("CHECK_RELEASE_TAG") != "1":
        pytest.skip("仅在发布校验时设置 CHECK_RELEASE_TAG=1")

    version = collect_versions()["robodata/config.py APP_VERSION"]
    try:
        tag = subprocess.check_output(
            ["git", "describe", "--tags", "--abbrev=0"],
            cwd=ROOT,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.CalledProcessError) as exc:
        pytest.fail(f"无法读取 Git tag：{exc}")

    assert tag == f"v{version}", f"最新 tag 是 {tag}，代码版本是 v{version}"
