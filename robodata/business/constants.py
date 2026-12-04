"""Stage tables, timeout profiles, worker paths, and store accessors."""

from __future__ import annotations

import os
from pathlib import Path

from robodata_business import BatchStore

from ..config import PROJECT_ROOT
from ..conversion import CONVERSION_TOOL_ROOT
from ..matching import SOURCE_KIND as MATCHING_SOURCE_KIND

BUSINESS_STAGES = {
    "import": ("copy", "preview", "inventory", "import_registration", "quality", "registration"),
    "quality": ("quality", "registration"),
    "conversion": ("source_verify", "final_quality", "final_registration", "file_validation", "hdf5_validation", "field_mapping", "format_write", "official_verify", "output_quality", "registration"),
    "conversion_so100": ("source_verify", "final_quality", "final_registration", "file_validation", "metadata_upgrade", "field_mapping", "format_write", "official_verify", "output_quality", "registration"),
    "conversion_aloha": ("source_verify", "final_quality", "final_registration", "file_validation", "field_mapping", "format_write", "official_verify", "output_quality", "registration"),
    "conversion_matching_cable": ("source_verify", "final_quality", "final_registration", "file_validation", "matching_validation", "field_mapping", "format_write", "official_verify", "output_quality", "registration"),
    "conversion_lerobot_v21": ("source_verify", "final_quality", "final_registration", "file_validation", "field_mapping", "format_write", "official_verify", "output_quality", "registration"),
    "final_quality_lerobot_v21": ("source_verify", "final_quality", "final_registration", "file_validation", "field_mapping", "format_write", "official_verify", "output_quality", "conversion_registration", "package", "verify", "archive_verify", "registration"),
    "final_quality": ("source_verify", "final_quality", "final_registration", "file_validation", "hdf5_validation", "field_mapping", "format_write", "official_verify", "output_quality", "conversion_registration", "package", "verify", "archive_verify", "registration"),
    "final_quality_so100": ("source_verify", "final_quality", "final_registration", "file_validation", "metadata_upgrade", "field_mapping", "format_write", "official_verify", "output_quality", "conversion_registration", "package", "verify", "archive_verify", "registration"),
    "final_quality_aloha": ("source_verify", "final_quality", "final_registration", "file_validation", "field_mapping", "format_write", "official_verify", "output_quality", "conversion_registration", "package", "verify", "archive_verify", "registration"),
    "final_quality_matching_cable": ("source_verify", "final_quality", "final_registration", "file_validation", "matching_validation", "field_mapping", "format_write", "official_verify", "output_quality", "conversion_registration", "package", "verify", "archive_verify", "registration"),
    "delivery": ("source_verify", "package", "verify", "archive_verify", "registration"),
    "verify_delivery": ("verify", "archive_verify"),
}
BUSINESS_LABELS = {
    "copy": "复制与校验输入",
    "preview": "原始数据预览解析",
    "inventory": "登记前核对清单",
    "import_registration": "登记导入批次",
    "final_quality": "最终数据与标注质检",
    "final_registration": "最终质检证据登记",
    "conversion_registration": "转换产物登记",
    "quality": "批次基础质检",
    "source_verify": "管理副本完整性复核",
    "file_validation": "文件校验",
    "hdf5_validation": "HDF5 结构与数值检查",
    "matching_validation": "Matching Cable 帧序列检查",
    "metadata_upgrade": "SO-100 元数据升级（v2.0 → v2.1）",
    "field_mapping": "审核候选集字段映射",
    "format_write": "官方格式写入",
    "official_verify": "官方加载与全量数值验证",
    "output_quality": "输出质检",
    "package": "生成交付 ZIP",
    "verify": "独立解包与清单校验",
    "archive_verify": "交付包官方离线加载",
    "registration": "结果回写与业务版本核验",
}
BUSINESS_TIMEOUTS = {
    "preview": 120,
    "quality": 300,
    "format_write": 240,
    "metadata_upgrade": 240,
    "final_quality": 300,
    "official_verify": 120,
    "output_quality": 120,
    "archive_verify": 120,
    "package": 120,
    "verify": 120,
}
MATCHING_TIMEOUTS = {
    "preview": 14400,
    "quality": 7200,
    "final_quality": 3600,
    "file_validation": 1200,
    "matching_validation": 1800,
    "field_mapping": 1800,
    "format_write": 3600,
    "official_verify": 1800,
    "output_quality": 2400,
    "package": 3600,
    "verify": 3600,
    "archive_verify": 3600,
}
ALOHA_TIMEOUTS = {
    "preview": 900,
    "quality": 1800,
    "final_quality": 1800,
    "format_write": 7200,
    "official_verify": 1800,
    "output_quality": 1800,
    "package": 1800,
    "verify": 1800,
    "archive_verify": 1800,
}
LEROBOT_V21_TIMEOUTS = {
    "preview": 3600,
    "quality": 3600,
    "final_quality": 3600,
    "file_validation": 1200,
    "field_mapping": 1200,
    "format_write": 7200,
    "official_verify": 3600,
    "output_quality": 3600,
    "package": 3600,
    "verify": 3600,
    "archive_verify": 3600,
}

SO100_WORKER = CONVERSION_TOOL_ROOT / "so100_worker.py"
ALOHA_WORKER = CONVERSION_TOOL_ROOT / "aloha_worker.py"
MATCHING_WORKER = CONVERSION_TOOL_ROOT / "matching_worker.py"
LEROBOT_V21_WORKER = CONVERSION_TOOL_ROOT / "lerobot_v21_worker.py"


def _so100_worker_path() -> Path:
    return SO100_WORKER


def _aloha_worker_path() -> Path:
    return ALOHA_WORKER


def _matching_worker_path() -> Path:
    return MATCHING_WORKER


def _lerobot_v21_worker_path() -> Path:
    return LEROBOT_V21_WORKER


def get_store(root=None) -> BatchStore:
    return BatchStore(root or os.environ.get("ROBODATA_BUSINESS_ROOT") or PROJECT_ROOT / "work" / "business")


def safe_list_batches(root=None) -> dict:
    return get_store(root).safe_list_batches()


FINAL_RULE_VERSION = "final-quality-0.4.0"
FINAL_RULES = (
    "candidate_nonempty",
    "selection_confirmed",
    "basic_coverage",
    "basic_result",
    "task_text",
    "outcome",
    "tags",
    "review_approved",
    "mapping_count",
)


def business_stages(operation, request=None):
    if operation == "conversion" and request and request.get("source_kind") in {"so100", "aloha", "lerobot_v21", MATCHING_SOURCE_KIND}:
        stages = BUSINESS_STAGES[f"conversion_{request['source_kind']}"]
    elif operation == "final_quality" and request and request.get("source_kind") in {"so100", "aloha", "lerobot_v21", MATCHING_SOURCE_KIND}:
        stages = BUSINESS_STAGES[f"final_quality_{request['source_kind']}"]
    else:
        stages = BUSINESS_STAGES[operation]
    if operation in {"conversion", "final_quality"} and request and not request.get("auto_continue", True):
        return stages[:3]
    return stages


def business_nodes(operation, request=None):
    from ..runtime import _node
    return [{**_node(stage), "label": BUSINESS_LABELS[stage]} for stage in business_stages(operation, request)]
