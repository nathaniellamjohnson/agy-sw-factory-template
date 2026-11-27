"""Deterministic Jujutsu (jj) operations and file-boundary enforcement."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Iterable


class JJError(RuntimeError):
    """Raised when a jj command fails."""


def run_jj(args: list[str], cwd: str | Path) -> str:
    proc = subprocess.run(
        ["jj", "--no-pager", "--color=never", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise JJError(
            f"jj {' '.join(args)} failed (code {proc.returncode}):\n"
            f"stdout: {proc.stdout}\nstderr: {proc.stderr}"
        )
    return proc.stdout.strip()


def get_commit_id(cwd: str | Path, rev: str = "@") -> str:
    return run_jj(["log", "-r", rev, "--no-graph", "-T", "commit_id"], cwd)


def get_change_id(cwd: str | Path, rev: str = "@") -> str:
    return run_jj(["log", "-r", rev, "--no-graph", "-T", "change_id"], cwd)


def get_changed_files(cwd: str | Path, rev: str = "@") -> list[str]:
    out = run_jj(["diff", "-r", rev, "--name-only"], cwd)
    if not out:
        return []
    return sorted(line.strip() for line in out.splitlines() if line.strip())


def get_diff_stat(cwd: str | Path, rev: str = "@") -> str:
    return run_jj(["diff", "-r", rev, "--stat"], cwd)


def check_path_boundaries(
    changed_files: Iterable[str],
    allowed_prefixes: Iterable[str],
    forbidden_prefixes: Iterable[str],
) -> list[str]:
    """Validate that every changed file falls inside allowed_prefixes and outside forbidden_prefixes."""
    allowed = tuple(allowed_prefixes)
    forbidden = tuple(forbidden_prefixes)
    violations: list[str] = []
    for path in changed_files:
        norm = path.lstrip("./")
        if any(norm.startswith(prefix) for prefix in forbidden):
            violations.append(f"Forbidden path modified: {norm}")
        elif allowed and not any(norm.startswith(prefix) for prefix in allowed):
            violations.append(
                f"Path outside allowed prefixes {list(allowed)}: {norm}"
            )
    return violations


def bookmark_exists(cwd: str | Path, bookmark: str) -> bool:
    out = run_jj(["bookmark", "list", bookmark, "-T", 'name ++ "\n"'], cwd)
    return bookmark in [line.strip() for line in out.splitlines() if line.strip()]


def ensure_bookmark(cwd: str | Path, bookmark: str = "main", rev: str = "@-") -> None:
    if not bookmark_exists(cwd, bookmark):
        # If @- is root() and @ has files, fall back to @; otherwise use rev.
        target = rev
        try:
            run_jj(["bookmark", "create", bookmark, "-r", target], cwd)
        except JJError:
            run_jj(["bookmark", "create", bookmark, "-r", "@"], cwd)


def create_implementor_change(
    cwd: str | Path, base_rev: str, task_id: str, title: str
) -> tuple[str, str]:
    """Create commit A on top of base_rev for the Implementor."""
    run_jj(["new", base_rev, "-m", f"wip({task_id}): {title}"], cwd)
    return get_change_id(cwd, "@"), get_commit_id(cwd, "@")


def create_tester_change(
    cwd: str | Path, impl_change_id: str, task_id: str
) -> tuple[str, str]:
    """Create child commit B on top of Implementor's commit A for the Tester."""
    run_jj(["new", impl_change_id, "-m", f"test({task_id}): automated tests"], cwd)
    return get_change_id(cwd, "@"), get_commit_id(cwd, "@")


def edit_change(cwd: str | Path, change_id: str) -> None:
    run_jj(["edit", change_id], cwd)


def squash_and_advance(
    cwd: str | Path,
    impl_change_id: str,
    tester_change_id: str | None,
    main_bookmark: str,
    commit_message: str,
) -> str:
    """Squash tester commit B into implementor commit A, describe with Conventional Commit,
    advance main_bookmark, and open a fresh working copy on main_bookmark.

    Returns the final merged commit ID.
    """
    if tester_change_id:
        tester_files = get_changed_files(cwd, tester_change_id)
        if tester_files:
            run_jj(
                [
                    "squash",
                    "--from",
                    tester_change_id,
                    "--into",
                    impl_change_id,
                    "-m",
                    commit_message,
                ],
                cwd,
            )
        else:
            run_jj(["abandon", tester_change_id], cwd)
            run_jj(["describe", "-r", impl_change_id, "-m", commit_message], cwd)
    else:
        run_jj(["describe", "-r", impl_change_id, "-m", commit_message], cwd)

    run_jj(["bookmark", "set", main_bookmark, "-r", impl_change_id], cwd)
    final_commit_id = get_commit_id(cwd, impl_change_id)
    run_jj(["new", main_bookmark], cwd)
    return final_commit_id
