"""The version chain must agree everywhere it is published.

The workbench writes ``APP_VERSION`` into every quality report. If that value
drifts from pyproject metadata, the FastAPI service, the frontend build, or the
changelog, a report can claim to come from a version that was never released.
Run with ``CHECK_RELEASE_TAG=1`` on a tagged commit to also check the Git tag.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def _search(pattern: str, text: str, label: str) -> str:
    match = re.search(pattern, text, re.MULTILINE)
    assert match is not None, f"未在 {label} 中找到版本号"
    return match.group(1)


def collect_versions() -> dict[str, str]:
    pyproject = _read("pyproject.toml")
    config = _read("robodata/config.py")
    web = _read("robodata/web.py")
    frontend = json.loads(_read("frontend/package.json"))
    app = _read("frontend/src/App.tsx")
    changelog = _read("CHANGELOG.md")

    return {
        "pyproject.toml": _search(
            r'^version\s*=\s*"(\d+\.\d+\.\d+)"', pyproject, "pyproject.toml"
        ),
        "robodata/config.py": _search(
            r'^APP_VERSION\s*=\s*"(\d+\.\d+\.\d+)"', config, "robodata/config.py"
        ),
        "robodata/web.py FastAPI": _search(
            r'FastAPI\([^)]*version="(\d+\.\d+\.\d+)"', web, "robodata/web.py"
        ),
        "robodata/web.py health": _search(
            r'"version": "(\d+\.\d+\.\d+)"', web, "robodata/web.py health"
        ),
        "frontend/package.json": frontend["version"],
        "frontend/src/App.tsx": _search(r"v(\d+\.\d+\.\d+) · React 工作台", app, "App.tsx"),
        "CHANGELOG.md": _search(r"^## v(\d+\.\d+\.\d+)", changelog, "CHANGELOG.md"),
    }


def test_version_chain_agrees() -> None:
    versions = collect_versions()
    unique = set(versions.values())
    assert len(unique) == 1, "版本号不一致：" + "；".join(
        f"{label}={version}" for label, version in versions.items()
    )


def test_latest_git_tag_matches_release_version() -> None:
    if os.environ.get("CHECK_RELEASE_TAG") != "1":
        pytest.skip("仅在发布校验时设置 CHECK_RELEASE_TAG=1")

    version = collect_versions()["robodata/config.py"]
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
