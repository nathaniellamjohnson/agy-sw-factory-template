---
name: sw-factory
description: >-
  Run the repository's deterministic SW Factory (Spec Manager -> Implementor <->
  Tester -> VCS) using Bazel, Jujutsu (jj), Protobuf .textproto queues, and
  Antigravity `run_workflow`. Activate when the user wants to plan a project
  backlog into `tasks/queue.textproto`, run the autonomous factory driver, or
  triage a BLOCKED task.
---

# SW Factory Skill

This repository uses a two-phase software factory powered by **Bazel**,
**Jujutsu (`jj`)**, **Protobuf (`.textproto`)**, and Antigravity's
`run_workflow` tool.

## Prerequisites (once per clone)

Ensure `.venv` and generated Python protos exist:

```bash
bash scripts/setup.sh
```

## Phase 1: Interactive Spec Manager (Main Chat)

When the user describes a high-level goal or feature set:

1. Clarify open requirements and milestones interactively with the user.
2. Decompose the work into ordered, vertical-slice tasks in `tasks/queue.textproto`
   conforming to `proto/task.proto`:
   - Unique `id` (e.g., `T001`, `T002`)
   - Clear `title`, `description`, and `status: TASK_STATUS_READY`
   - Explicit `depends_on` IDs (validated even though execution is serial)
   - Concrete, testable `acceptance_criteria` with `id`, `description`, and
     `verification_hint`
   - Optional `bazel_targets` (defaults to `//...`)
   - Optional `live_harness` (`name`, `command`, optional `skill_path` pointing
     to a `SKILL.md` for specialized E2E harnesses like an emulator or browser,
     and `artifact_dir` — which **must** be a relative path under
     `.factory_workspaces/artifacts/<task_id>`)
3. Run the **Phase 1 Preflight Checklist** before launching Phase 2:
   - Run `bazel test //...` and confirm it passes cleanly (catches OS/SDK/toolchain
     issues such as macOS Xcode `DEVELOPER_DIR` and missing `MODULE.bazel` deps).
   - Verify any required external binaries, live harness tools, and OS
     permissions (e.g., emulators, browsers, screen recording/accessibility) are
     available and working.
   - Validate the queue:
     ```bash
     bazel run //factory:queue_cli -- validate
     ```
4. Present the task list and preflight results to the user and ask for
   confirmation before starting Phase 2.

## Phase 2: Autonomous Factory Execution (`run_workflow`)

Once `tasks/queue.textproto` is validated and approved, launch the deterministic
Python driver via `run_workflow`:

```text
run_workflow(
    ScriptPath="<absolute_repo_root>/factory/driver.py",
    Description="Run SW Factory serial task queue",
    Args={"max_tasks": 0},
)
```

Set `max_tasks` to `1` to run a single task as a smoke test, or `0` to run until
the queue is empty or a task becomes `BLOCKED`.

### What the Driver Enforces Deterministically

- **Commit A (`src/`):** Implementor edits only `src/` and may not add test
  files (`*_test.*`, `test_*.*`, `*.test.*`, `*.spec.*`) inside `src/`. The
  driver checks `jj diff -r A --name-only` and rejects boundary violations
  automatically, and logs a non-blocking warning if binary blobs in `src/`
  exceed `max_src_binary_bytes` (default 2 MiB).
- **Commit B (`tests/`):** Tester works in a child commit `B` on top of `A`,
  restricted to `tests/`. Ephemeral/junk files (`.log`, `.tmp`, `.DS_Store`,
  `__pycache__/`, `*.pyc`) are rejected in both Commit A and Commit B, and
  stray media/screenshot files (`.png`, `.jpg`, `.mp4`, etc.) under `tests/`
  are rejected unless inside a `testdata/` fixture directory. On rejection,
  Implementor edits `A` and `jj` automatically rebases `B` onto the updated `A`.
- **Verification Gate:** Every acceptance criterion must pass, `bazel test` must
  pass, any configured `live_harness` must run and pass, and zero
  `FINDING_SEVERITY_BLOCKING` findings may remain. Reports are saved to
  `tasks/reports/<task_id>_r<rev>_attempt_<N>.textproto` so spec revisions never
  overwrite earlier reports.
- **Retry, Escalation & Crash Auto-Resume:** Up to 3 Implementor↔Tester cycles
  per task; on the 3rd failure the driver invokes Spec Manager once to `REVISE`,
  `SPLIT`, or `BLOCK`. Active change IDs are checkpointed to
  `.factory_workspaces/checkpoint.json` before awaiting agents so restarts
  auto-resume on Commit A. If still failing, the task is marked `BLOCKED`, `jj`
  changes `A`/`B` are preserved for inspection, and the workflow stops for human
  triage.
- **VCS Merge, Linear Bookkeeping & Rolling Artifact Retention:** Only after
  exact `implementor_commit_id` verification does the driver invoke the VCS
  agent (Conventional Commits) and deterministically squash `B` into `A`,
  advance `main`, commit `tasks/queue.textproto` and `tasks/reports/*.textproto`
  linearly onto `main`, open a clean empty working copy, and prune
  `.factory_workspaces/artifacts/<task_id>` dirs older than the last
  `artifact_retention_count` (default `2`) completed tasks while always
  preserving artifacts for `BLOCKED` tasks.

## Phase 3: Post-Engineering Cleanup, Finalize & Clean Export

When Phase 2 finishes (`status == "DONE"`), the driver prints concise next steps
for local hygiene, optional repo finalization, and standalone product export:

### 1. One-Command Local Hygiene (`scripts/clean.sh`)
Run without spinning up Bazel (avoiding Bazel server lock deadlocks):
```bash
bash scripts/clean.sh --dry-run   # preview cleanup
bash scripts/clean.sh             # remove non-BLOCKED artifacts, __pycache__/*.pyc, dangling empty unnamed jj commits
bash scripts/clean.sh --all       # also clear artifacts for BLOCKED tasks (jj changes remain protected)
bash scripts/clean.sh --bazel     # also run `bazel clean` to remove bazel-* root symlinks
```

### 2. Optional Finalize & De-Scaffold Pass
Before shipping or archiving, you can run a human-triggered cleanup pass to:
- Remove template scaffolding (`src/sample/`, `tests/sample/`).
- Remove any superseded milestone stubs or temporary harness scripts.
- Update `README.md` with product build, test, and usage instructions.

### 3. Non-Destructive Standalone Product Export (`scripts/export_product.py`)
Export a clean standalone product repo (containing only `src/`, `tests/`
excluding `tests/factory/`, and product root files) while keeping the factory
repository intact for future iterations:
```bash
python3 scripts/export_product.py /path/to/clean-product --dry-run
python3 scripts/export_product.py /path/to/clean-product --git-init --verify
```
Supported flags:
- `--dry-run`: preview files to export without writing.
- `--force`: allow exporting into a non-empty `<dest>`.
- `--git-init`: initialize a fresh git repository with an initial commit in `<dest>`.
- `--verify`: run `bazel test //...` inside `<dest>` to confirm zero factory dependencies.
- `--include-sample`: include `src/sample/` and `tests/sample/` in the exported tree.

## Triaging a `BLOCKED` Task

1. Inspect `tasks/queue.textproto` (`blocked_reason`, `implementor_change_id`,
   `tester_change_id`) and the latest `tasks/reports/*.textproto`.
2. Inspect the preserved `jj` commits (`jj log`, `jj diff -r <change_id>`).
3. Either fix/revise the task in `tasks/queue.textproto` (resetting `status:
   TASK_STATUS_READY` and `attempts: 0`) and re-run Phase 2, or complete it
   manually.
