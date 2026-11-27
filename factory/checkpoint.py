"""Lightweight crash/restart checkpoint persistence for the SW Factory driver."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Callable

DEFAULT_CHECKPOINT_REL_PATH = Path(".factory_workspaces") / "checkpoint.json"


def checkpoint_path(repo_root: str | Path) -> Path:
    return Path(repo_root) / DEFAULT_CHECKPOINT_REL_PATH


def save_checkpoint(
    repo_root: str | Path,
    task_id: str,
    implementor_change_id: str,
    tester_change_id: str = "",
) -> Path:
    """Atomically persist the active task's jj change IDs before awaiting an agent."""
    path = checkpoint_path(repo_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "task_id": task_id,
        "implementor_change_id": implementor_change_id,
        "tester_change_id": tester_change_id,
    }
    tmp_path = path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp_path, path)
    return path


def load_checkpoint(repo_root: str | Path) -> dict[str, str] | None:
    """Load the saved checkpoint if present and valid JSON; otherwise return None."""
    path = checkpoint_path(repo_root)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or not data.get("task_id"):
        return None
    return {
        "task_id": str(data.get("task_id", "")),
        "implementor_change_id": str(data.get("implementor_change_id", "")),
        "tester_change_id": str(data.get("tester_change_id", "")),
    }


def clear_checkpoint(repo_root: str | Path) -> None:
    """Remove the checkpoint file if it exists."""
    path = checkpoint_path(repo_root)
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def resolve_resumable_changes(
    repo_root: str | Path,
    task_id: str,
    task_impl_change_id: str,
    task_tester_change_id: str,
    change_exists_fn: Callable[[str | Path, str], bool],
) -> tuple[str, str, bool]:
    """Resolve live (implementor_change_id, tester_change_id, resumed_from_checkpoint).

    Checks the task's recorded change IDs and any matching checkpoint.json entry,
    verifying each change ID is still live in jj via change_exists_fn.
    """
    ckpt = load_checkpoint(repo_root)
    ckpt_matches = ckpt is not None and ckpt.get("task_id") == task_id

    candidate_impl = task_impl_change_id
    candidate_tester = task_tester_change_id
    resumed_from_ckpt = False

    if not candidate_impl and ckpt_matches and ckpt is not None:
        candidate_impl = ckpt.get("implementor_change_id", "")
        if candidate_impl:
            resumed_from_ckpt = True
    if not candidate_tester and ckpt_matches and ckpt is not None:
        candidate_tester = ckpt.get("tester_change_id", "")
        if candidate_tester:
            resumed_from_ckpt = True

    live_impl = candidate_impl if (candidate_impl and change_exists_fn(repo_root, candidate_impl)) else ""
    if not live_impl:
        return "", "", False

    live_tester = (
        candidate_tester
        if (candidate_tester and change_exists_fn(repo_root, candidate_tester))
        else ""
    )
    return live_impl, live_tester, resumed_from_ckpt
