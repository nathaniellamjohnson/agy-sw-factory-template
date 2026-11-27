"""Deterministic Jujutsu (jj) operations and file-boundary enforcement."""

from __future__ import annotations

import fnmatch
import subprocess
from pathlib import Path
from typing import Callable, Iterable

DEFAULT_TEST_FILENAME_PATTERNS: tuple[str, ...] = (
    "*_test.*",
    "test_*.*",
    "*.test.*",
    "*.spec.*",
)
DEFAULT_MAX_SRC_BINARY_BYTES: int = 2 * 1024 * 1024  # 2 MiB
EPHEMERAL_SUFFIXES: tuple[str, ...] = (".log", ".tmp", ".pyc")
EPHEMERAL_FILENAMES: frozenset[str] = frozenset({".DS_Store"})
EPHEMERAL_DIR_NAMES: frozenset[str] = frozenset({"__pycache__"})
MEDIA_SUFFIXES: tuple[str, ...] = (".png", ".jpg", ".jpeg", ".webp", ".mp4", ".mov")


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
    forbidden_filename_patterns: Iterable[str] = (),
    forbid_ephemeral_files: bool = True,
    forbid_media_outside_testdata: bool = False,
) -> list[str]:
    """Validate that every changed file falls inside allowed_prefixes, outside forbidden_prefixes,
    does not match any forbidden_filename_patterns (e.g. test files inside src/),
    is not an ephemeral/junk file, and (when enabled) is not a stray media output outside testdata/.
    """
    allowed = tuple(allowed_prefixes)
    forbidden = tuple(forbidden_prefixes)
    filename_patterns = tuple(forbidden_filename_patterns)
    violations: list[str] = []
    for path in changed_files:
        norm = path.lstrip("./")
        p = Path(norm)
        basename = p.name
        parts = p.parts
        lower_name = basename.lower()

        if forbid_ephemeral_files and (
            basename in EPHEMERAL_FILENAMES
            or any(part in EPHEMERAL_DIR_NAMES for part in parts)
            or any(lower_name.endswith(ext) for ext in EPHEMERAL_SUFFIXES)
        ):
            violations.append(f"Ephemeral/junk file modified: {norm}")
            continue

        if any(norm.startswith(prefix) for prefix in forbidden):
            violations.append(f"Forbidden path modified: {norm}")
        elif allowed and not any(norm.startswith(prefix) for prefix in allowed):
            violations.append(
                f"Path outside allowed prefixes {list(allowed)}: {norm}"
            )
        elif forbid_media_outside_testdata and (
            any(lower_name.endswith(ext) for ext in MEDIA_SUFFIXES)
            and "testdata" not in parts[:-1]
        ):
            violations.append(
                f"Stray media/screenshot file outside testdata/: {norm}"
            )
        elif filename_patterns:
            matched = next(
                (pat for pat in filename_patterns if fnmatch.fnmatch(basename, pat)),
                None,
            )
            if matched is not None:
                violations.append(
                    f"Forbidden test/pattern filename '{basename}' (matches '{matched}'): {norm}"
                )
    return violations


def check_large_binaries(
    cwd: str | Path,
    changed_files: Iterable[str],
    max_total_bytes: int = DEFAULT_MAX_SRC_BINARY_BYTES,
) -> str | None:
    """Return a non-blocking warning if changed binary files exceed max_total_bytes.

    A negative max_total_bytes disables the check; 0 falls back to DEFAULT_MAX_SRC_BINARY_BYTES.
    """
    if max_total_bytes < 0:
        return None
    budget = max_total_bytes if max_total_bytes > 0 else DEFAULT_MAX_SRC_BINARY_BYTES
    root = Path(cwd)
    binaries: list[tuple[str, int]] = []
    for rel in changed_files:
        file_path = root / rel
        if not file_path.is_file():
            continue
        try:
            with file_path.open("rb") as fh:
                head = fh.read(8192)
        except OSError:
            continue
        if b"\x00" in head:
            binaries.append((rel, file_path.stat().st_size))

    total_bytes = sum(size for _, size in binaries)
    if total_bytes <= budget:
        return None

    mib = total_bytes / (1024 * 1024)
    budget_mib = budget / (1024 * 1024)
    details = ", ".join(
        f"{path} ({size / (1024 * 1024):.2f} MiB)"
        for path, size in sorted(binaries, key=lambda item: item[1], reverse=True)
    )
    return (
        f"Large binary blobs in src/: {mib:.2f} MiB exceeds soft budget "
        f"{budget_mib:.2f} MiB ({details}). Consider an explicit size budget "
        f"or external/cached fetching instead of committing large binaries."
    )


def change_exists(cwd: str | Path, change_id: str) -> bool:
    """Return True if change_id resolves to a live commit in jj."""
    if not change_id:
        return False
    try:
        return bool(get_commit_id(cwd, change_id))
    except JJError:
        return False


def rebase_onto_main(cwd: str | Path, change_id: str, main_bookmark: str) -> None:
    """Rebase change_id (and any descendants such as Tester commit B) onto main_bookmark."""
    run_jj(["rebase", "-s", change_id, "-d", main_bookmark], cwd)


def commit_bookkeeping_and_advance(
    cwd: str | Path,
    main_bookmark: str,
    commit_message: str,
    write_fn: Callable[[], None],
) -> str | None:
    """Commit factory bookkeeping (queue + reports) linearly onto main_bookmark
    and open a clean empty working copy on top of the updated main_bookmark.

    Returns the new main commit ID, or None if write_fn produced no file changes.
    """
    run_jj(["new", main_bookmark, "-m", commit_message], cwd)
    write_fn()
    changed = get_changed_files(cwd, "@")
    if not changed:
        run_jj(["abandon", "@"], cwd)
        return None
    run_jj(["bookmark", "set", main_bookmark, "-r", "@"], cwd)
    commit_id = get_commit_id(cwd, "@")
    run_jj(["new", main_bookmark], cwd)
    return commit_id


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
