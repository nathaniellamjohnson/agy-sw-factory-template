"""CLI for inspecting, validating, and cleaning the SW Factory workspace and queue."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

_SCRIPT_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_SCRIPT_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_REPO_ROOT))

from factory.proto_io import bootstrap_sys_path  # noqa: E402

bootstrap_sys_path(_SCRIPT_REPO_ROOT)

from factory import cleanup, proto_io, state_machine  # noqa: E402
from proto import task_pb2  # noqa: E402


def _resolve_repo_root(explicit: str | None = None) -> Path:
    if explicit:
        return Path(explicit).resolve()
    ws = os.environ.get("BUILD_WORKSPACE_DIRECTORY")
    if ws:
        return Path(ws).resolve()
    return _SCRIPT_REPO_ROOT


def _resolve_path(raw: str, repo_root: Path) -> Path:
    p = Path(raw)
    return p if p.is_absolute() else repo_root / p


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Inspect, validate, and clean the SW Factory task queue and workspace."
    )
    parser.add_argument(
        "--queue",
        default="tasks/queue.textproto",
        help="Path to queue.textproto",
    )
    parser.add_argument(
        "--repo-root",
        default=None,
        help="Override repository root directory (defaults to workspace root).",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("validate", help="Validate queue.textproto schema and dependencies.")
    sub.add_parser("status", help="Print serial queue status.")

    clean_parser = sub.add_parser(
        "clean",
        help="Clean ephemeral artifacts, Python caches, and dangling empty unnamed jj commits.",
    )
    clean_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview what would be removed without modifying the filesystem or jj.",
    )
    clean_parser.add_argument(
        "--all",
        action="store_true",
        dest="clean_all",
        help="Also remove .factory_workspaces/artifacts/ for BLOCKED tasks (jj changes stay protected).",
    )

    args = parser.parse_args(argv)
    repo_root = _resolve_repo_root(args.repo_root)
    queue_path = _resolve_path(args.queue, repo_root)

    if args.cmd == "validate":
        queue = proto_io.load_queue(queue_path)
        errors = state_machine.validate_queue(queue)
        if errors:
            for e in errors:
                print(f"ERROR: {e}", file=sys.stderr)
            return 1
        print(f"OK: {len(queue.tasks)} task(s) validated.")
        return 0

    if args.cmd == "status":
        queue = proto_io.load_queue(queue_path)
        print(f"Project: {queue.project_name}")
        for t in queue.tasks:
            status_name = task_pb2.TaskStatus.Name(t.status)
            print(f"  [{status_name}] {t.id}: {t.title} (attempts={t.attempts})")
        return 0

    if args.cmd == "clean":
        queue = proto_io.load_queue(queue_path) if queue_path.is_file() else None
        config_path = repo_root / "factory" / "config.textproto"
        main_bookmark = "main"
        if config_path.is_file():
            try:
                cfg = proto_io.load_config(config_path)
                main_bookmark = cfg.main_bookmark or "main"
            except Exception:
                pass

        summary = cleanup.clean_workspace(
            repo_root,
            queue,
            main_bookmark=main_bookmark,
            dry_run=args.dry_run,
            clean_all=args.clean_all,
        )
        prefix = "[dry-run] " if args.dry_run else ""
        print(
            f"{prefix}Clean complete: "
            f"{len(summary['artifacts'])} artifact path(s), "
            f"{len(summary['pycaches'])} Python cache(s), "
            f"{len(summary['jj_changes'])} dangling jj commit(s)."
        )
        for p in summary["artifacts"]:
            print(f"  {prefix}artifact: {p}")
        for p in summary["pycaches"]:
            print(f"  {prefix}pycache: {p}")
        for cid in summary["jj_changes"]:
            print(f"  {prefix}jj abandon: {cid}")
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
