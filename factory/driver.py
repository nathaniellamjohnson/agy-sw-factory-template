"""Antigravity `run_workflow` deterministic state-machine driver.

Execute via Antigravity's `run_workflow` tool:
    run_workflow(
        ScriptPath="<repo>/factory/driver.py",
        Description="Run SW Factory serial task queue",
        Args={"max_tasks": 0},  # 0 = run until queue is empty or BLOCKED
    )
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

REPO_ROOT = Path(os.getcwd()).resolve()
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from factory.proto_io import bootstrap_sys_path  # noqa: E402

bootstrap_sys_path(REPO_ROOT)

from factory import checkpoint, cleanup, jj_ops, proto_io, state_machine  # noqa: E402
from proto import config_pb2, task_pb2  # noqa: E402


def _read_prompt(name: str) -> str:
    return (REPO_ROOT / "factory" / "prompts" / f"{name}.md").read_text(encoding="utf-8")


def _format_task_brief(task: task_pb2.Task, config: config_pb2.FactoryConfig) -> str:
    criteria_lines = "\n".join(
        f"  - [{c.id}] {c.description}"
        + (f" (hint: {c.verification_hint})" if c.verification_hint else "")
        for c in task.acceptance_criteria
    )
    targets = list(task.bazel_targets) or [config.default_bazel_test_target or "//..."]
    harness_block = ""
    harness = (
        task.live_harness
        if task.HasField("live_harness") and task.live_harness.command
        else (
            config.default_live_harness
            if config.HasField("default_live_harness") and config.default_live_harness.command
            else None
        )
    )
    if harness is not None:
        harness_block = (
            f"\nLive E2E Harness:\n"
            f"  - name: {harness.name}\n"
            f"  - command: `{harness.command}`\n"
            + (
                f"  - skill_path: `{harness.skill_path}` (READ THIS SKILL.md BEFORE RUNNING THE HARNESS)\n"
                if harness.skill_path
                else ""
            )
            + (f"  - artifact_dir: `{harness.artifact_dir}`\n" if harness.artifact_dir else "")
        )
    return (
        f"Task ID: {task.id}\n"
        f"Title: {task.title}\n"
        f"Description:\n{task.description}\n\n"
        f"Acceptance Criteria:\n{criteria_lines}\n\n"
        f"Bazel Targets: {', '.join(targets)}"
        f"{harness_block}\n"
    )


async def run_factory() -> dict:
    config_path = REPO_ROOT / "factory" / "config.textproto"
    queue_path = REPO_ROOT / "tasks" / "queue.textproto"

    config = proto_io.load_config(config_path)
    queue = proto_io.load_queue(queue_path)

    errors = state_machine.validate_queue(queue)
    if errors:
        raise RuntimeError("Invalid tasks/queue.textproto:\n" + "\n".join(errors))

    main_bookmark = config.main_bookmark or "main"
    jj_ops.ensure_bookmark(REPO_ROOT, main_bookmark)
    impl_forbidden_patterns = (
        list(config.boundaries.implementor_forbidden_filename_patterns)
        or list(jj_ops.DEFAULT_TEST_FILENAME_PATTERNS)
    )
    max_src_binary_bytes = config.max_src_binary_bytes

    impl_model = proto_io.model_tier_to_workflow_arg(config.models.implementor)
    tester_model = proto_io.model_tier_to_workflow_arg(config.models.tester)
    vcs_model = proto_io.model_tier_to_workflow_arg(config.models.vcs)
    spec_model = proto_io.model_tier_to_workflow_arg(config.models.spec_manager)

    max_tasks = int((args or {}).get("max_tasks", 0))  # noqa: F821
    completed_ids: list[str] = []

    while True:
        if max_tasks > 0 and len(completed_ids) >= max_tasks:
            log(f"Reached max_tasks={max_tasks}; stopping cleanly.")  # noqa: F821
            break

        task = state_machine.select_next_task(queue)
        if task is None:
            log("No remaining READY tasks in queue.")  # noqa: F821
            break

        phase(f"Task {task.id}: {task.title}")  # noqa: F821
        task.status = task_pb2.TASK_STATUS_IN_PROGRESS
        staging_reports_dir = REPO_ROOT / ".factory_workspaces" / "reports"
        staging_reports_dir.mkdir(parents=True, exist_ok=True)
        staged_reports: list[Path] = []

        # Commit A: Implementor change on top of main_bookmark (auto-resume if live)
        impl_change_id, tester_change_id, resumed_from_ckpt = (
            checkpoint.resolve_resumable_changes(
                REPO_ROOT,
                task.id,
                task.implementor_change_id,
                task.tester_change_id,
                jj_ops.change_exists,
            )
        )
        if impl_change_id:
            if resumed_from_ckpt:
                log(  # noqa: F821
                    f"[{task.id}] Auto-resuming from checkpoint: "
                    f"A={impl_change_id} B={tester_change_id or '(none)'}"
                )
            jj_ops.rebase_onto_main(REPO_ROOT, impl_change_id, main_bookmark)
            jj_ops.edit_change(REPO_ROOT, impl_change_id)
            task.implementor_change_id = impl_change_id
            task.tester_change_id = tester_change_id
        else:
            impl_change_id, _ = jj_ops.create_implementor_change(
                REPO_ROOT, main_bookmark, task.id, task.title
            )
            task.implementor_change_id = impl_change_id
            task.tester_change_id = ""
            tester_change_id = ""
        checkpoint.save_checkpoint(REPO_ROOT, task.id, impl_change_id, tester_change_id)

        impl_agent = agent(  # noqa: F821
            prompt=_read_prompt("implementor"),
            role=f"Implementor ({task.id})",
            model=impl_model,
        )
        tester_agent = agent(  # noqa: F821
            prompt=_read_prompt("tester"),
            role=f"Tester ({task.id})",
            model=tester_model,
        )

        brief = _format_task_brief(task, config)
        feedback = ""
        merged = False

        def _persist_queue_and_reports(reason: str = "status and report") -> None:
            def _write_files() -> None:
                for sr in staged_reports:
                    dest = REPO_ROOT / "tasks" / "reports" / sr.name
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_text(sr.read_text(encoding="utf-8"), encoding="utf-8")
                proto_io.save_queue(queue_path, queue)

            jj_ops.commit_bookkeeping_and_advance(
                REPO_ROOT,
                main_bookmark,
                f"chore(factory): record {task.id} {reason}",
                _write_files,
            )
            staged_reports.clear()

        try:
            while True:
                task.attempts += 1
                log(f"[{task.id}] Attempt {task.attempts}: Implementor turn")  # noqa: F821

                # Ensure working copy is on Implementor commit A
                jj_ops.edit_change(REPO_ROOT, impl_change_id)
                impl_prompt = (
                    f"Implement the following task in `src/` only.\n\n{brief}"
                    if not feedback
                    else f"Your previous attempt was rejected. Fix these issues in `src/` only:\n\n{feedback}"
                )
                impl_res = await impl_agent(impl_prompt, proto_io.IMPLEMENTOR_RESULT_SCHEMA)

                # Hard boundary enforcement on Implementor commit A
                impl_files = jj_ops.get_changed_files(REPO_ROOT, impl_change_id)
                violations = jj_ops.check_path_boundaries(
                    impl_files,
                    config.boundaries.implementor_allowed_prefixes,
                    config.boundaries.implementor_forbidden_prefixes,
                    forbidden_filename_patterns=impl_forbidden_patterns,
                )
                if violations:
                    log(f"[{task.id}] Implementor boundary violation: {violations}")  # noqa: F821
                    feedback = (
                        "BOUNDARY VIOLATION — revert edits outside allowed prefixes:\n"
                        + "\n".join(f"- {v}" for v in violations)
                    )
                    decision = state_machine.decide_after_failure(task, config)
                    if decision == "RETRY_IMPLEMENTOR":
                        continue
                    task.status = task_pb2.TASK_STATUS_BLOCKED
                    task.blocked_reason = feedback
                    _persist_queue_and_reports("BLOCKED status and report")
                    checkpoint.clear_checkpoint(REPO_ROOT)
                    return {"status": "BLOCKED", "task_id": task.id, "completed": completed_ids}

                binary_warning = jj_ops.check_large_binaries(
                    REPO_ROOT, impl_files, max_src_binary_bytes
                )
                if binary_warning:
                    log(f"[{task.id}] WARNING: {binary_warning}")  # noqa: F821

                impl_commit_id = jj_ops.get_commit_id(REPO_ROOT, impl_change_id)
                task.latest_commit_id = impl_commit_id
                task.status = task_pb2.TASK_STATUS_IN_TEST

                # Switch to Tester child commit B (jj auto-rebases B onto updated A)
                if not tester_change_id:
                    tester_change_id, _ = jj_ops.create_tester_change(
                        REPO_ROOT, impl_change_id, task.id
                    )
                    task.tester_change_id = tester_change_id
                    checkpoint.save_checkpoint(
                        REPO_ROOT, task.id, impl_change_id, tester_change_id
                    )
                else:
                    jj_ops.edit_change(REPO_ROOT, tester_change_id)

                log(f"[{task.id}] Attempt {task.attempts}: Tester turn (impl commit {impl_commit_id[:12]})")  # noqa: F821
                binary_note = (
                    f"\nNon-blocking size-budget note: {binary_warning}\n"
                    if binary_warning
                    else ""
                )
                tester_prompt = (
                    f"Verify and review the implementation for:\n\n{brief}\n"
                    f"Implementor summary: {impl_res.get('summary', '')}\n"
                    f"Implementor files: {impl_files}\n"
                    f"{binary_note}"
                    f"Write/update automated tests under `tests/` only, run Bazel tests "
                    f"(and live harness if configured), and return the structured report."
                )
                tester_dict = await tester_agent(tester_prompt, proto_io.TESTER_RESULT_SCHEMA)

                # Hard boundary enforcement on Tester commit B
                tester_files = jj_ops.get_changed_files(REPO_ROOT, tester_change_id)
                tester_violations = jj_ops.check_path_boundaries(
                    tester_files,
                    config.boundaries.tester_allowed_prefixes,
                    config.boundaries.tester_forbidden_prefixes,
                    forbid_media_outside_testdata=True,
                )
                if tester_violations:
                    raise RuntimeError(
                        f"Tester violated path boundaries on {task.id}: {tester_violations}"
                    )

                tester_commit_id = jj_ops.get_commit_id(REPO_ROOT, tester_change_id)
                report = proto_io.dict_to_report(tester_dict)
                report.task_id = task.id
                report.attempt = task.attempts
                report.implementor_commit_id = impl_commit_id
                report.tester_commit_id = tester_commit_id

                report_name = state_machine.format_report_filename(
                    task.id, task.spec_revisions_used, task.attempts
                )
                staged_path = staging_reports_dir / report_name
                proto_io.save_report(staged_path, report)
                staged_reports.append(staged_path)
                task.latest_report_path = f"tasks/reports/{report_name}"

                ok, reasons = state_machine.evaluate_test_report(report, task)
                if ok:
                    # Verify exact HEAD commit ID before VCS merge
                    current_impl_commit = jj_ops.get_commit_id(REPO_ROOT, impl_change_id)
                    if current_impl_commit != report.implementor_commit_id:
                        raise RuntimeError(
                            f"Commit SHA mismatch before VCS merge: "
                            f"{current_impl_commit} != {report.implementor_commit_id}"
                        )

                    task.status = task_pb2.TASK_STATUS_VCS_MERGE

                    log(f"[{task.id}] Passed all gates; generating Conventional Commit message")  # noqa: F821
                    diff_stat = jj_ops.get_diff_stat(REPO_ROOT, impl_change_id)
                    tester_stat = jj_ops.get_diff_stat(REPO_ROOT, tester_change_id)
                    vcs_res = await agent(  # noqa: F821
                        prompt=(
                            f"{_read_prompt('vcs')}\n\n"
                            f"Task ID: {task.id}\nTitle: {task.title}\n"
                            f"Implementor summary: {impl_res.get('summary', '')}\n"
                            f"Tester summary: {report.summary}\n"
                            f"Implementor diff stat:\n{diff_stat}\n"
                            f"Tester diff stat:\n{tester_stat}\n"
                        ),
                        schema=proto_io.VCS_COMMIT_MSG_SCHEMA,
                        role=f"VCS ({task.id})",
                        model=vcs_model,
                    )
                    final_commit = jj_ops.squash_and_advance(
                        REPO_ROOT,
                        impl_change_id,
                        tester_change_id,
                        main_bookmark,
                        vcs_res["commit_message"],
                    )
                    task.status = task_pb2.TASK_STATUS_DONE
                    task.latest_commit_id = final_commit
                    _persist_queue_and_reports("status and report")
                    checkpoint.clear_checkpoint(REPO_ROOT)
                    pruned = cleanup.prune_rolling_artifacts(
                        REPO_ROOT, queue, config.artifact_retention_count
                    )
                    if pruned:
                        log(  # noqa: F821
                            f"[{task.id}] Pruned old artifact dirs: {[p.name for p in pruned]}"
                        )
                    completed_ids.append(task.id)
                    log(f"[{task.id}] Merged to {main_bookmark} at {final_commit[:12]}")  # noqa: F821
                    merged = True
                    break

                # Failure path
                feedback = "\n".join(f"- {r}" for r in reasons)
                log(f"[{task.id}] Attempt {task.attempts} failed:\n{feedback}")  # noqa: F821
                decision = state_machine.decide_after_failure(task, config)
                if decision == "RETRY_IMPLEMENTOR":
                    task.status = task_pb2.TASK_STATUS_IN_PROGRESS
                    continue

                if decision == "SPEC_REVISE":
                    log(f"[{task.id}] Max retries reached; invoking Spec Manager once to revise/split")  # noqa: F821
                    rev = await agent(  # noqa: F821
                        prompt=(
                            f"{_read_prompt('spec_manager')}\n\n"
                            f"The following task failed {task.attempts} attempts.\n"
                            f"Decide whether to REVISE, SPLIT, or BLOCK it.\n\n"
                            f"{brief}\nLast failure reasons:\n{feedback}"
                        ),
                        schema=proto_io.SPEC_REVISION_SCHEMA,
                        role=f"Spec Manager Triage ({task.id})",
                        model=spec_model,
                    )
                    action = state_machine.apply_spec_revision(queue, task, rev)
                    _persist_queue_and_reports(f"spec {action.lower()} and report")
                    checkpoint.clear_checkpoint(REPO_ROOT)
                    log(f"[{task.id}] Spec Manager action: {action} ({rev.get('reason', '')})")  # noqa: F821
                    if action == "BLOCK":
                        return {
                            "status": "BLOCKED",
                            "task_id": task.id,
                            "reason": task.blocked_reason,
                            "completed": completed_ids,
                        }
                    # Re-enter outer queue loop with revised or split tasks
                    break

                # BLOCKED
                task.status = task_pb2.TASK_STATUS_BLOCKED
                task.blocked_reason = feedback
                _persist_queue_and_reports("BLOCKED status and report")
                checkpoint.clear_checkpoint(REPO_ROOT)
                log(  # noqa: F821
                    f"[{task.id}] BLOCKED. Preserving jj changes "
                    f"A={impl_change_id} B={tester_change_id} for human inspection."
                )
                return {
                    "status": "BLOCKED",
                    "task_id": task.id,
                    "reason": feedback,
                    "completed": completed_ids,
                }
        finally:
            del impl_agent
            del tester_agent

        if not merged:
            # Spec Manager revised/split the task; continue outer loop.
            continue

    next_steps = cleanup.format_done_next_steps()
    log("Queue complete! Suggested next steps:\n" + "\n".join(next_steps))  # noqa: F821
    return {"status": "DONE", "completed": completed_ids, "next_steps": next_steps}


result = await run_factory()  # noqa: F704
print(result)
