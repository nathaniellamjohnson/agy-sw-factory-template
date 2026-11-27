"""Typed Protobuf / .textproto I/O and JSON Schema definitions for the SW Factory."""

from __future__ import annotations

import glob
import os
import sys
from pathlib import Path
from typing import Any, TypeVar

T = TypeVar("T")


def bootstrap_sys_path(repo_root: str | Path) -> None:
    """Ensure local .venv site-packages and factory/proto_gen are importable.

    This is a no-op under Bazel (where proto deps are already on sys.path) and
    enables Antigravity's `run_workflow` system python3 process to import
    `google.protobuf` and generated `*_pb2.py` modules directly.
    """
    root = Path(repo_root).resolve()
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

    proto_gen = root / "factory" / "proto_gen"
    if proto_gen.is_dir() and str(proto_gen) not in sys.path:
        sys.path.insert(0, str(proto_gen))

    for sp in sorted(glob.glob(str(root / ".venv" / "lib" / "python*" / "site-packages"))):
        if sp not in sys.path:
            sys.path.append(sp)


try:
    from google.protobuf import json_format, text_format
    from proto import config_pb2, task_pb2, test_report_pb2
except ImportError:
    bootstrap_sys_path(Path(__file__).resolve().parent.parent)
    sys.modules.pop("proto", None)
    from google.protobuf import json_format, text_format
    from proto import config_pb2, task_pb2, test_report_pb2


def load_textproto(path: str | Path, message_cls: type[T]) -> T:
    msg = message_cls()
    content = Path(path).read_text(encoding="utf-8")
    text_format.Parse(content, msg)
    return msg


def save_textproto(path: str | Path, message: Any) -> None:
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text_format.MessageToString(message), encoding="utf-8")


def load_config(path: str | Path) -> config_pb2.FactoryConfig:
    return load_textproto(path, config_pb2.FactoryConfig)


def load_queue(path: str | Path) -> task_pb2.TaskQueue:
    return load_textproto(path, task_pb2.TaskQueue)


def save_queue(path: str | Path, queue: task_pb2.TaskQueue) -> None:
    save_textproto(path, queue)


def load_report(path: str | Path) -> test_report_pb2.TestReport:
    return load_textproto(path, test_report_pb2.TestReport)


def save_report(path: str | Path, report: test_report_pb2.TestReport) -> None:
    save_textproto(path, report)


def dict_to_report(data: dict[str, Any]) -> test_report_pb2.TestReport:
    report = test_report_pb2.TestReport()
    json_format.ParseDict(data, report, ignore_unknown_fields=False)
    return report


def report_to_dict(report: test_report_pb2.TestReport) -> dict[str, Any]:
    return json_format.MessageToDict(report, preserving_proto_field_name=True)


def model_tier_to_workflow_arg(tier: int) -> str:
    mapping = {
        config_pb2.MODEL_TIER_UNSPECIFIED: "inherit",
        config_pb2.MODEL_TIER_INHERIT: "inherit",
        config_pb2.MODEL_TIER_FLASH_LITE: "flash_lite",
        config_pb2.MODEL_TIER_FLASH: "flash",
        config_pb2.MODEL_TIER_PRO: "pro",
    }
    return mapping.get(tier, "inherit")


IMPLEMENTOR_RESULT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "files_touched": {"type": "array", "items": {"type": "string"}},
        "notes_for_tester": {"type": "string"},
    },
    "required": ["summary", "files_touched"],
}

TESTER_RESULT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "passed": {"type": "boolean"},
        "bazel_test_passed": {"type": "boolean"},
        "bazel_test_summary": {"type": "string"},
        "live_harness_ran": {"type": "boolean"},
        "live_harness_passed": {"type": "boolean"},
        "live_harness_summary": {"type": "string"},
        "criteria_results": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "criterion_id": {"type": "string"},
                    "passed": {"type": "boolean"},
                    "evidence": {"type": "string"},
                },
                "required": ["criterion_id", "passed", "evidence"],
            },
        },
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "severity": {
                        "type": "string",
                        "enum": ["FINDING_SEVERITY_BLOCKING", "FINDING_SEVERITY_NON_BLOCKING"],
                    },
                    "file_path": {"type": "string"},
                    "line": {"type": "integer"},
                    "summary": {"type": "string"},
                    "suggestion": {"type": "string"},
                },
                "required": ["severity", "summary"],
            },
        },
        "screenshot_paths": {"type": "array", "items": {"type": "string"}},
        "log_excerpts": {"type": "array", "items": {"type": "string"}},
        "summary": {"type": "string"},
    },
    "required": [
        "passed",
        "bazel_test_passed",
        "bazel_test_summary",
        "criteria_results",
        "findings",
        "summary",
    ],
}

VCS_COMMIT_MSG_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "commit_message": {
            "type": "string",
            "description": "Conventional Commits formatted message (e.g. feat(scope): summary\\n\\nbody).",
        },
    },
    "required": ["commit_message"],
}

SPEC_REVISION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["REVISE", "SPLIT", "BLOCK"]},
        "reason": {"type": "string"},
        "revised_description": {"type": "string"},
        "revised_criteria": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "description": {"type": "string"},
                    "verification_hint": {"type": "string"},
                },
                "required": ["id", "description"],
            },
        },
        "split_tasks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "title": {"type": "string"},
                    "description": {"type": "string"},
                    "acceptance_criteria": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "id": {"type": "string"},
                                "description": {"type": "string"},
                                "verification_hint": {"type": "string"},
                            },
                            "required": ["id", "description"],
                        },
                    },
                },
                "required": ["id", "title", "description", "acceptance_criteria"],
            },
        },
    },
    "required": ["action", "reason"],
}
