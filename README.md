# Antigravity SW Factory Template

A reusable, project-agnostic monorepo template for running a deterministic
software factory inside the **Antigravity Desktop App** using:

- **Bazel (Bzlmod)** for hermetic multi-language builds & tests
- **Jujutsu (`jj`, colocated with Git)** for automatic snapshotting, split
  Implementor/Tester commits (`A` + `B`), and hard file-boundary enforcement
- **Protocol Buffers (`.proto` / `.textproto`)** for typed configuration,
  serial task queues, and test reports
- **Antigravity `.agents/` + `run_workflow`** bundled right in the repo

## Quickstart

```bash
# 1. One-time setup: creates .venv with protobuf and generates factory/proto_gen/*_pb2.py
bash scripts/setup.sh

# 2. Verify Bazel build & tests
bazel test //...

# 3. Validate the task queue
bazel run //factory:queue_cli -- validate
```

## How It Works

1. **Interactive Spec Manager (Main Chat):** Use the bundled `sw-factory` skill
   (`.agents/skills/sw-factory/SKILL.md`) to plan milestones and write
   `tasks/queue.textproto`.
2. **Autonomous Factory (`run_workflow`):** Run `factory/driver.py` via
   Antigravity's `run_workflow` tool. For each `READY` task:
   - **Implementor** edits `src/` on `jj` commit `A` (driver rejects any edit
     outside `src/`).
   - **Tester / Reviewer** writes tests under `tests/` on child commit `B`,
     runs `bazel test` + any configured `live_harness` (supporting a linked
     `SKILL.md`), and writes `tasks/reports/<id>_attempt_<N>.textproto`.
   - On failure: Implementor edits `A` (`jj` auto-rebases `B` onto `A`), up to
     3 attempts → 1 Spec Manager `REVISE`/`SPLIT` triage → `BLOCKED` (commits
     preserved for human inspection).
   - On pass: Driver verifies exact `implementor_commit_id`, calls the VCS
     agent (`flash` tier) for a Conventional Commit message, squashes `B` into
     `A`, advances `main`, and moves to the next task.
