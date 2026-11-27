"""Rolling artifact retention and workspace cleanup helpers for the SW Factory."""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

from factory import jj_ops
from proto import task_pb2

DEFAULT_ARTIFACT_RETENTION_COUNT = 2
ARTIFACTS_REL_DIR = Path(".factory_workspaces") / "artifacts"
_WALK_SKIP_DIRS = frozenset({".venv", ".git", ".jj"})


def _remove_path(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink(missing_ok=True)
    elif path.is_dir():
        shutil.rmtree(path)


def prune_rolling_artifacts(
    repo_root: str | Path,
    queue: task_pb2.TaskQueue,
    retention_count: int = 0,
    dry_run: bool = False,
) -> list[Path]:
    """Prune .factory_workspaces/artifacts/<task_id> dirs older than the last N completed tasks,
    while always preserving artifacts for BLOCKED and active in-flight tasks.
    """
    keep_n = retention_count if retention_count > 0 else DEFAULT_ARTIFACT_RETENTION_COUNT
    artifacts_dir = Path(repo_root) / ARTIFACTS_REL_DIR
    if not artifacts_dir.is_dir():
        return []

    done_ids = [t.id for t in queue.tasks if t.status == task_pb2.TASK_STATUS_DONE]
    keep_ids: set[str] = set(done_ids[-keep_n:])
    for t in queue.tasks:
        if t.status in (
            task_pb2.TASK_STATUS_BLOCKED,
            task_pb2.TASK_STATUS_IN_PROGRESS,
            task_pb2.TASK_STATUS_IN_TEST,
            task_pb2.TASK_STATUS_VCS_MERGE,
        ):
            keep_ids.add(t.id)

    pruned: list[Path] = []
    for entry in sorted(artifacts_dir.iterdir(), key=lambda p: p.name):
        if entry.name in keep_ids:
            continue
        pruned.append(entry)
        if not dry_run:
            _remove_path(entry)
    return pruned


def _find_dangling_empty_jj_changes(
    repo_root: Path,
    main_bookmark: str,
    protected_change_ids: set[str],
) -> list[str]:
    if not (repo_root / ".jj").is_dir() or not shutil.which("jj"):
        return []
    revset = (
        f'empty() & description(exact:"") & ~@ & ~::{main_bookmark} & ~root()'
        if jj_ops.bookmark_exists(repo_root, main_bookmark)
        else 'empty() & description(exact:"") & ~@ & ~root()'
    )
    try:
        out = jj_ops.run_jj(
            ["log", "-r", revset, "--no-graph", "-T", 'change_id ++ "\n"'],
            repo_root,
        )
    except jj_ops.JJError:
        return []
    changes = [line.strip() for line in out.splitlines() if line.strip()]
    return sorted(cid for cid in set(changes) if cid not in protected_change_ids)


def clean_workspace(
    repo_root: str | Path,
    queue: task_pb2.TaskQueue | None,
    main_bookmark: str = "main",
    dry_run: bool = False,
    clean_all: bool = False,
    run_jj_cleanup: bool = True,
) -> dict[str, list[str]]:
    """Clean ephemeral artifacts, Python caches, and dangling empty unnamed jj commits.

    By default, preserves artifacts and jj changes belonging to BLOCKED tasks unless
    clean_all=True (BLOCKED jj changes are always protected).
    """
    root = Path(repo_root).resolve()
    blocked_ids: set[str] = set()
    protected_jj_changes: set[str] = set()
    if queue is not None:
        for t in queue.tasks:
            if t.status == task_pb2.TASK_STATUS_BLOCKED:
                blocked_ids.add(t.id)
                if t.implementor_change_id:
                    protected_jj_changes.add(t.implementor_change_id)
                if t.tester_change_id:
                    protected_jj_changes.add(t.tester_change_id)

    removed_artifacts: list[str] = []
    artifacts_dir = root / ARTIFACTS_REL_DIR
    if artifacts_dir.is_dir():
        for entry in sorted(artifacts_dir.iterdir(), key=lambda p: p.name):
            if not clean_all and entry.name in blocked_ids:
                continue
            removed_artifacts.append(str(entry.relative_to(root)))
            if not dry_run:
                _remove_path(entry)

    removed_pycaches: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
        current = Path(dirpath)
        # Skip VCS, virtualenv, and bazel-* symlink/output directories.
        pruned_dirs: list[str] = []
        for d in sorted(dirnames):
            full_d = current / d
            if d in _WALK_SKIP_DIRS or d.startswith("bazel-") or full_d.is_symlink():
                continue
            if d == "__pycache__":
                removed_pycaches.append(str(full_d.relative_to(root)))
                if not dry_run:
                    shutil.rmtree(full_d)
                continue
            pruned_dirs.append(d)
        dirnames[:] = pruned_dirs

        for fname in sorted(filenames):
            if fname.endswith(".pyc"):
                full_f = current / fname
                removed_pycaches.append(str(full_f.relative_to(root)))
                if not dry_run:
                    full_f.unlink(missing_ok=True)

    abandoned_jj: list[str] = []
    if run_jj_cleanup:
        dangling = _find_dangling_empty_jj_changes(root, main_bookmark, protected_jj_changes)
        for cid in dangling:
            abandoned_jj.append(cid)
            if not dry_run:
                jj_ops.run_jj(["abandon", cid], root)

    return {
        "artifacts": removed_artifacts,
        "pycaches": removed_pycaches,
        "jj_changes": abandoned_jj,
    }


def format_done_next_steps() -> list[str]:
    """Return the concise post-engineering next steps shown when the queue finishes."""
    return [
        "1. Inspect the latest retained E2E artifacts in `.factory_workspaces/artifacts/`.",
        "2. Run `bash scripts/clean.sh` (or `bash scripts/clean.sh --bazel`) for instant local hygiene.",
        "3. Optionally run a Phase 3 Finalize & De-Scaffold pass (remove `src/sample/`, `tests/sample/`, superseded stubs, and update `README.md`).",
        "4. Export a clean standalone product repo via `python3 scripts/export_product.py <dest>`.",
    ]
