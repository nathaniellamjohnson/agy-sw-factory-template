"""CLI for inspecting and validating tasks/queue.textproto."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from factory import proto_io, state_machine
from proto import task_pb2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inspect and validate the SW Factory task queue.")
    parser.add_argument(
        "--queue",
        default="tasks/queue.textproto",
        help="Path to queue.textproto",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("validate", help="Validate queue.textproto schema and dependencies.")
    sub.add_parser("status", help="Print serial queue status.")
    args = parser.parse_args(argv)

    queue_path = Path(args.queue)
    if not queue_path.is_absolute():
        ws = os.environ.get("BUILD_WORKSPACE_DIRECTORY")
        if ws:
            queue_path = Path(ws) / queue_path

    queue = proto_io.load_queue(queue_path)
    if args.cmd == "validate":
        errors = state_machine.validate_queue(queue)
        if errors:
            for e in errors:
                print(f"ERROR: {e}", file=sys.stderr)
            return 1
        print(f"OK: {len(queue.tasks)} task(s) validated.")
        return 0

    if args.cmd == "status":
        print(f"Project: {queue.project_name}")
        for t in queue.tasks:
            status_name = task_pb2.TaskStatus.Name(t.status)
            print(f"  [{status_name}] {t.id}: {t.title} (attempts={t.attempts})")
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
