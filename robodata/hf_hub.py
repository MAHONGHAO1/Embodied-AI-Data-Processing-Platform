"""Fetch and cache LeRobot v2/v3 datasets directly from HuggingFace Hub for CLI checks."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import time
from typing import Callable
from urllib.parse import quote

import requests

from .config import parse_episode_range
from .dataset import GENERIC_MARKER, episode_camera_paths, episode_paths, load_metadata
from .source import MANIFEST_NAME

REPO_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*$")
DEFAULT_ENDPOINT = "https://huggingface.co"


def default_cache_base() -> Path:
    override = os.environ.get("ROBODATA_CACHE_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return (Path.home() / ".cache" / "robodata" / "hf").resolve()


def _validate_repo_id(repo_id: str) -> str:
    cleaned = (repo_id or "").strip().strip("/")
    if not REPO_ID_PATTERN.match(cleaned) or ".." in cleaned:
        raise ValueError(f"Invalid HuggingFace dataset repo_id: {repo_id!r} (expected 'owner/dataset')")
    return cleaned


def _safe_relpath(rel: str) -> str:
    norm = rel.replace("\\", "/").lstrip("/")
    parts = [part for part in norm.split("/") if part]
    if not parts or any(part in {".", ".."} for part in parts):
        raise ValueError(f"Unsafe relative path in remote dataset tree: {rel!r}")
    return "/".join(parts)


def _session(proxy: str | None = None) -> requests.Session:
    session = requests.Session()
    token = os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN")
    if token:
        session.headers["Authorization"] = f"Bearer {token.strip()}"
    if proxy:
        session.proxies = {"http": proxy, "https": proxy}
    return session


def _resolve_repo_info(
    session: requests.Session,
    endpoint: str,
    repo_id: str,
    revision: str,
) -> dict:
    base = endpoint.rstrip("/")
    encoded_rev = quote(revision, safe="")
    url = (
        f"{base}/api/datasets/{repo_id}"
        if revision == "main"
        else f"{base}/api/datasets/{repo_id}/revision/{encoded_rev}"
    )
    response = session.get(url, timeout=30)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict) or not payload.get("sha"):
        raise ValueError(f"HuggingFace API did not return a commit SHA for {repo_id}@{revision}")
    return payload


def _list_repo_files(
    session: requests.Session,
    endpoint: str,
    repo_id: str,
    commit_sha: str,
) -> dict[str, int]:
    base = endpoint.rstrip("/")
    tree_base = f"{base}/api/datasets/{repo_id}/tree/{quote(commit_sha, safe='')}"
    url: str | None = f"{tree_base}?recursive=true"
    files: dict[str, int] = {}
    seen_urls: set[str] = set()
    while url:
        if url in seen_urls:
            break
        seen_urls.add(url)
        response = session.get(url, timeout=30)
        response.raise_for_status()
        entries = response.json()
        if not isinstance(entries, list):
            raise ValueError(f"Unexpected tree response for {repo_id}@{commit_sha}")
        for item in entries:
            if not isinstance(item, dict) or item.get("type") != "file":
                continue
            rel = _safe_relpath(str(item.get("path", "")))
            if rel == ".gitattributes":
                continue
            files[rel] = int(item.get("size") or 0)
        links = getattr(response, "links", None) or {}
        next_entry = links.get("next") if isinstance(links, dict) else None
        next_url = next_entry.get("url") if isinstance(next_entry, dict) else None
        if next_url and not str(next_url).startswith(base + "/"):
            raise ValueError(f"Unexpected pagination URL for {repo_id}@{commit_sha}: {next_url}")
        url = str(next_url) if next_url else None
    return files


def _download_one(
    session: requests.Session,
    endpoint: str,
    repo_id: str,
    commit_sha: str,
    rel: str,
    expected_size: int,
    dest_root: Path,
) -> tuple[int, bool]:
    target = dest_root / rel
    if not target.resolve().is_relative_to(dest_root.resolve()):
        raise ValueError(f"Refusing path outside cache directory: {rel}")
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file() and expected_size > 0 and target.stat().st_size == expected_size:
        return target.stat().st_size, False

    encoded_rel = quote(rel, safe="/")
    url = f"{endpoint.rstrip('/')}/datasets/{repo_id}/resolve/{quote(commit_sha, safe='')}/{encoded_rel}"
    last_exc: Exception | None = None
    for attempt in range(4):
        try:
            with session.get(url, stream=True, timeout=120) as stream:
                stream.raise_for_status()
                tmp = target.with_suffix(target.suffix + ".part")
                with tmp.open("wb") as handle:
                    for chunk in stream.iter_content(chunk_size=1024 * 1024):
                        if chunk:
                            handle.write(chunk)
                tmp.replace(target)
            last_exc = None
            break
        except requests.RequestException as exc:
            last_exc = exc
            time.sleep(1.2 * (attempt + 1))
    if last_exc is not None:
        raise last_exc
    return target.stat().st_size, True


def fetch_hf_dataset(
    repo_id: str,
    *,
    revision: str = "main",
    cache_dir: Path | None = None,
    endpoint: str | None = None,
    proxy: str | None = None,
    episodes: str | None = None,
    max_episodes: int | None = None,
    skip_video: bool = False,
    progress: Callable[[str], None] | None = None,
) -> dict:
    """Resolve commit SHA, fetch metadata + selected episode shards, and return local cache info."""
    repo = _validate_repo_id(repo_id)
    if max_episodes is not None and max_episodes < 1:
        raise ValueError("--max-episodes must be >= 1")
    endpoint = (endpoint or os.environ.get("HF_ENDPOINT") or DEFAULT_ENDPOINT).strip().rstrip("/")

    session = _session(proxy)
    try:
        return _fetch_hf_dataset_with_session(
            session,
            repo=repo,
            revision=revision,
            cache_dir=cache_dir,
            endpoint=endpoint,
            episodes=episodes,
            max_episodes=max_episodes,
            skip_video=skip_video,
            progress=progress,
        )
    finally:
        close_fn = getattr(session, "close", None)
        if callable(close_fn):
            close_fn()


def _fetch_hf_dataset_with_session(
    session: requests.Session,
    *,
    repo: str,
    revision: str,
    cache_dir: Path | None,
    endpoint: str,
    episodes: str | None,
    max_episodes: int | None,
    skip_video: bool,
    progress: Callable[[str], None] | None,
) -> dict:
    repo_info = _resolve_repo_info(session, endpoint, repo, revision)
    commit_sha = str(repo_info["sha"])
    card_data = repo_info.get("cardData") if isinstance(repo_info.get("cardData"), dict) else {}
    license_name = str(card_data.get("license") or "Declared by upstream HuggingFace dataset card")

    slug = repo.replace("/", "__") + f"__{commit_sha[:12]}"
    dest_root = (Path(cache_dir).expanduser().resolve() / slug
                 if cache_dir is not None else default_cache_base() / slug)
    dest_root.mkdir(parents=True, exist_ok=True)

    remote_files = _list_repo_files(session, endpoint, repo, commit_sha)
    meta_paths = sorted(path for path in remote_files if path.startswith("meta/") or path == "README.md")
    if "meta/info.json" not in remote_files:
        raise ValueError(f"{repo}@{commit_sha[:8]} has no meta/info.json (not a LeRobot dataset)")

    if progress:
        progress(f"[hf] Resolved {repo}@{commit_sha[:12]} ({len(remote_files)} files in repo)")

    downloaded_bytes = 0
    downloaded_count = 0
    for rel in meta_paths:
        size, fetched = _download_one(session, endpoint, repo, commit_sha, rel, remote_files[rel], dest_root)
        if fetched:
            downloaded_bytes += size
            downloaded_count += 1

    info = json.loads((dest_root / "meta" / "info.json").read_text(encoding="utf-8"))
    codebase_version = str(info.get("codebase_version") or "")
    robot_type = str(info.get("robot_type") or "unknown")

    if codebase_version != "v3.0":
        marker_path = dest_root / GENERIC_MARKER
        if not marker_path.is_file():
            marker_path.write_text(
                json.dumps({"kind": "lerobot_v21"}, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )

    manifest_payload = {
        "fetched_via": "hf_hub",
        "source": {
            "repo_id": repo,
            "revision": commit_sha,
            "url": f"{endpoint.rstrip('/')}/datasets/{repo}/tree/{commit_sha}",
            "license": license_name,
            "robot": robot_type,
        },
        "files": [],
        "synced_files": [],
    }
    (dest_root / MANIFEST_NAME).write_text(
        json.dumps(manifest_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    metadata = load_metadata(dest_root)
    all_indices = list(metadata["episode_indices"])
    if episodes:
        selected = parse_episode_range(episodes, all_indices)
        missing_idx = [idx for idx in selected if idx not in set(all_indices)]
        if missing_idx:
            raise ValueError(f"Requested episode(s) not in {repo}: {missing_idx[:10]}")
    else:
        selected = all_indices
    if max_episodes is not None:
        selected = selected[:max_episodes]
    if not selected:
        raise ValueError(f"No episodes selected in {repo}")

    needed_paths: set[str] = set()
    for idx in selected:
        data_file, _ = episode_paths(dest_root, metadata, idx)
        needed_paths.add(data_file.relative_to(dest_root).as_posix())
        if not skip_video:
            for cam_file in episode_camera_paths(dest_root, metadata, idx).values():
                needed_paths.add(cam_file.relative_to(dest_root).as_posix())

    ordered_needed = sorted(needed_paths)
    manifest_payload["synced_files"] = ordered_needed
    (dest_root / MANIFEST_NAME).write_text(
        json.dumps(manifest_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    if progress:
        progress(
            f"[hf] Syncing {len(ordered_needed)} shard file(s) for {len(selected)}/{len(all_indices)} episode(s)"
            + (" (--skip-video)" if skip_video else "")
        )

    for rel in ordered_needed:
        if rel not in remote_files:
            # Missing shard on remote: leave absent on disk so quality gate reports load_failure/video_decode!
            continue
        size, fetched = _download_one(session, endpoint, repo, commit_sha, rel, remote_files[rel], dest_root)
        if fetched:
            downloaded_bytes += size
            downloaded_count += 1

    return {
        "data_root": dest_root,
        "repo_id": repo,
        "revision": commit_sha,
        "codebase_version": codebase_version,
        "robot_type": robot_type,
        "episode_indices": selected,
        "total_episodes_in_repo": len(all_indices),
        "downloaded_files": downloaded_count,
        "downloaded_bytes": downloaded_bytes,
    }
