"""Request builders and run starters for business workflows."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from robodata_business import ConflictError, WorkflowError

from ..config import RULE_VERSION
from .constants import (
    ALOHA_TIMEOUTS,
    BUSINESS_TIMEOUTS,
    LEROBOT_V21_TIMEOUTS,
    MATCHING_SOURCE_KIND,
    MATCHING_TIMEOUTS,
    get_store,
)


def _snapshot_digest(value):
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def _base(operation, business_root=None, **options):
    timeouts = {**BUSINESS_TIMEOUTS}
    if options.get("source_kind") == MATCHING_SOURCE_KIND:
        timeouts.update(MATCHING_TIMEOUTS)
    if options.get("source_kind") == "aloha":
        timeouts.update(ALOHA_TIMEOUTS)
    if options.get("source_kind") == "lerobot_v21":
        timeouts.update(LEROBOT_V21_TIMEOUTS)
    timeouts.update(options.pop("timeouts", {}))
    return {
        "kind": "business",
        "operation": operation,
        "business_root": str(get_store(business_root).root),
        "timeouts": timeouts,
        **options,
    }


def start_import(path, source_kind, label, test_label=None, *, runs_root=None, business_root=None, **options):
    from ..adapters import adapter_ids
    from ..runtime import start_run

    if source_kind not in set(adapter_ids()):
        known = "、".join(adapter_ids())
        raise WorkflowError(f"未知数据源适配器 {source_kind!r}；已注册：{known}")
    if not isinstance(label, str) or not label.strip():
        raise WorkflowError("请填写批次名称")
    if test_label is not None and (not isinstance(test_label, str) or not test_label.strip()):
        raise WorkflowError("故障副本必须填写明确的测试标签")
    return start_run(
        _base(
            "import",
            business_root,
            input_path=str(Path(path).expanduser().resolve()),
            source_kind=source_kind,
            label=label.strip(),
            test_label=test_label,
            **options,
        ),
        runs_root,
    )


def _batch_request(operation, batch_id, expected_revision, business_root=None, **options):
    store = get_store(business_root)
    batch = store.get_batch(batch_id)
    if type(expected_revision) is not int or batch["revision"] != expected_revision:
        raise ConflictError("页面内容已过期，请刷新后再开始处理")
    return _base(
        operation,
        store.root,
        batch_id=batch_id,
        expected_revision=expected_revision,
        content_version=batch["content_version"],
        source=batch["source"],
        source_kind=batch["source"]["kind"],
        input_fingerprint=batch["source"]["input_fingerprint"],
        inventory=[{"episode_index": e["episode_index"], "row_count": e["row_count"]} for e in batch["episodes"]],
        **options,
    )


def start_batch_quality(batch_id, expected_revision, *, runs_root=None, business_root=None, **options):
    from ..runtime import start_run

    request = _batch_request("quality", batch_id, expected_revision, business_root, **options)
    request["rule_version"] = "hdf5-preview-0.4.0" if request["source_kind"] == "hdf5" else RULE_VERSION
    request["snapshot_id"] = _snapshot_digest(
        {k: request[k] for k in ("batch_id", "content_version", "input_fingerprint", "inventory", "rule_version")}
    )
    return start_run(request, runs_root)


def start_batch_conversion(batch_id, expected_revision, *, runs_root=None, business_root=None, **options):
    from ..runtime import start_run

    request = _batch_request("conversion", batch_id, expected_revision, business_root, **options)
    if request["source_kind"] not in {"hdf5", "so100", "aloha", "lerobot_v21", MATCHING_SOURCE_KIND}:
        raise WorkflowError("当前审核候选集转换仅支持 HDF5、SO-100、ALOHA Coffee、LeRobot v2.1 与 Matching Cable 配置")
    request["snapshot"] = get_store(business_root).conversion_spec(batch_id)
    request["batch_snapshot"] = get_store(business_root).get_batch(batch_id)
    request["input_path"] = (
        request["source"]["hdf5_path"] if request["source_kind"] == "hdf5" else request["source"]["data_root"]
    )
    return start_run(request, runs_root)


def _candidate_snapshot(batch):
    kept = [e for e in batch["episodes"] if e["disposition"] == "keep"]
    snapshot = {
        "batch_id": batch["batch_id"],
        "content_version": batch["content_version"],
        "input_fingerprint": batch["source"]["input_fingerprint"],
        "episodes": [
            {
                "source_episode_index": e["episode_index"],
                "output_episode_index": i,
                "row_count": e["row_count"],
                "annotation": e["annotation"],
                "quality_run_id": e["quality"].get("run_id"),
            }
            for i, e in enumerate(kept)
        ],
    }
    snapshot["snapshot_id"] = _snapshot_digest(snapshot)
    return snapshot


def start_final_quality(
    batch_id, expected_revision, *, auto_continue=True, runs_root=None, business_root=None, **options
):
    from ..runtime import start_run

    request = _batch_request(
        "final_quality",
        batch_id,
        expected_revision,
        business_root,
        auto_continue=bool(auto_continue),
        **options,
    )
    batch = get_store(business_root).get_batch(batch_id)
    request.update(snapshot=_candidate_snapshot(batch), batch_snapshot=batch)
    if request["source_kind"] == "hdf5":
        request["input_path"] = request["source"]["hdf5_path"]
    else:
        # SO-100 与 HDF5 共用同一条最终质检与转换链路。
        request["input_path"] = request["source"]["data_root"]
    return start_run(request, runs_root)


def start_delivery(batch_id, output_id, expected_revision, *, runs_root=None, business_root=None, **options):
    from ..runtime import start_run

    request = _batch_request("delivery", batch_id, expected_revision, business_root, **options)
    request["snapshot"] = get_store(business_root).delivery_spec(batch_id, output_id)
    return start_run(request, runs_root)


def start_verify_delivery(archive_path, *, runs_root=None, business_root=None, **options):
    from ..runtime import start_run

    return start_run(
        _base("verify_delivery", business_root, archive_path=str(Path(archive_path).resolve()), **options),
        runs_root,
    )
