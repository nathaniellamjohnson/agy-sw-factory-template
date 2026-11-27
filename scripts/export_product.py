#!/usr/bin/env python3
"""Non-destructive clean product exporter for the SW Factory template.

Copies only the product tree (`src/`, `tests/`, and product root files) into a
destination directory while leaving the factory repository intact.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

PRODUCT_ROOT_FILES: tuple[str, ...] = (
    "BUILD.bazel",
    "MODULE.bazel",
    ".bazelrc",
    ".gitignore",
    "README.md",
    "LICENSE",
)

EXCLUDED_DIR_NAMES: frozenset[str] = frozenset(
    {
        "__pycache__",
        ".git",
        ".jj",
        ".venv",
        ".agents",
        ".factory_workspaces",
    }
)
EXCLUDED_FILE_NAMES: frozenset[str] = frozenset({".DS_Store"})
EXCLUDED_SUFFIXES: tuple[str, ...] = (".pyc", ".pyo", ".log", ".tmp")


def _is_excluded_file(name: str) -> bool:
    if name in EXCLUDED_FILE_NAMES:
        return True
    lower = name.lower()
    return any(lower.endswith(ext) for ext in EXCLUDED_SUFFIXES)


def collect_export_files(
    source_root: Path, include_sample: bool = False
) -> list[Path]:
    """Return sorted relative Paths to export from source_root."""
    src_root = source_root.resolve()
    files: list[Path] = []

    for fname in PRODUCT_ROOT_FILES:
        candidate = src_root / fname
        if candidate.is_file():
            files.append(Path(fname))

    excluded_subtrees: set[Path] = {Path("tests") / "factory"}
    if not include_sample:
        excluded_subtrees.add(Path("src") / "sample")
        excluded_subtrees.add(Path("tests") / "sample")

    for top_dir in ("src", "tests"):
        base = src_root / top_dir
        if not base.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(base, topdown=True, followlinks=False):
            current = Path(dirpath)
            rel_dir = current.relative_to(src_root)

            kept_dirs: list[str] = []
            for d in sorted(dirnames):
                if d in EXCLUDED_DIR_NAMES or d.startswith("bazel-"):
                    continue
                if (rel_dir / d) in excluded_subtrees:
                    continue
                kept_dirs.append(d)
            dirnames[:] = kept_dirs

            for fname in sorted(filenames):
                if _is_excluded_file(fname):
                    continue
                files.append(rel_dir / fname)

    return sorted(files)


def export_product(
    source_root: str | Path,
    dest_dir: str | Path,
    *,
    dry_run: bool = False,
    force: bool = False,
    git_init: bool = False,
    verify: bool = False,
    include_sample: bool = False,
) -> list[Path]:
    """Export the clean standalone product tree from source_root to dest_dir."""
    src = Path(source_root).resolve()
    dest = Path(dest_dir).resolve()

    if dest == src or src in dest.parents:
        raise ValueError(
            f"Destination '{dest}' must not be the same as or inside source '{src}'."
        )

    if dest.exists():
        if not dest.is_dir():
            raise FileExistsError(f"Destination exists and is not a directory: {dest}")
        if any(dest.iterdir()) and not force:
            raise FileExistsError(
                f"Destination '{dest}' is not empty. Pass --force to overwrite."
            )

    rel_files = collect_export_files(src, include_sample=include_sample)
    if dry_run:
        return rel_files

    dest.mkdir(parents=True, exist_ok=True)
    for rel in rel_files:
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src / rel, target)

    if git_init:
        subprocess.run(["git", "init"], cwd=str(dest), check=True)
        subprocess.run(["git", "add", "-A"], cwd=str(dest), check=True)
        subprocess.run(
            ["git", "commit", "-m", "chore: initial product export"],
            cwd=str(dest),
            check=True,
        )

    if verify:
        subprocess.run(["bazel", "test", "//..."], cwd=str(dest), check=True)

    return rel_files


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Export a clean standalone product repository from a SW Factory workspace."
    )
    parser.add_argument("dest", help="Destination directory for the exported product.")
    parser.add_argument(
        "--source",
        default=str(Path(__file__).resolve().parent.parent),
        help="Source SW Factory repository root (defaults to this repository).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="List files that would be exported without writing anything.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Allow exporting into a non-empty destination directory.",
    )
    parser.add_argument(
        "--git-init",
        action="store_true",
        help="Initialize a clean git repository with an initial commit in <dest>.",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Run `bazel test //...` inside <dest> after exporting.",
    )
    parser.add_argument(
        "--include-sample",
        action="store_true",
        help="Include src/sample/ and tests/sample/ in the exported tree.",
    )
    args = parser.parse_args(argv)

    try:
        exported = export_product(
            args.source,
            args.dest,
            dry_run=args.dry_run,
            force=args.force,
            git_init=args.git_init,
            verify=args.verify,
            include_sample=args.include_sample,
        )
    except (FileExistsError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    prefix = "[dry-run] " if args.dry_run else ""
    print(f"{prefix}Exported {len(exported)} file(s) to {Path(args.dest).resolve()}:")
    for rel in exported:
        print(f"  {rel.as_posix()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
