"""Deterministic state-machine logic for the SW Factory serial task queue."""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import Any

from proto import config_pb2, task_pb2, test_report_pb2

REQUIRED_ARTIFACT_DIR_PREFIX = ".factory_workspaces/artifacts/"


def is_valid_artifact_dir(artifact_dir: str) -> bool:
    """Return True if artifact_dir is a safe relative path under .factory_workspaces/artifacts/."""
    if not artifact_dir or artifact_dir.startswith("/") or artifact_dir.startswith("\\"):
        return False
    posix = artifact_dir.replace("\\", "/")
    parts = PurePosixPath(posix).parts
    if ".." in parts:
        return False
    norm = "/".join(p for p in parts if p != ".")
    return norm.startswith(REQUIRED_ARTIFACT_DIR_PREFIX) and len(norm) > len(
        REQUIRED_ARTIFACT_DIR_PREFIX
    )


def format_report_filename(
    task_id: str, spec_revisions_used: int, attempt: int
) -> str:
    """Return a revision-scoped report filename so REVISE never overwrites prior reports."""
    return f"{task_id}_r{spec_revisions_used}_attempt_{attempt}.textproto"


def validate_queue(queue: task_pb2.TaskQueue) -> list[str]:
    """Validate task IDs, dependencies, cycles, and acceptance criteria."""
    errors: list[str] = []
    by_id: dict[str, task_pb2.Task] = {}

    for t in queue.tasks:
        if not t.id:
            errors.append("Task with empty id found.")
            continue
        if t.id in by_id:
            errors.append(f"Duplicate task id: {t.id}")
        by_id[t.id] = t
        if not t.title:
            errors.append(f"Task {t.id} has empty title.")
        if not t.acceptance_criteria and t.status not in (
            task_pb2.TASK_STATUS_DONE,
            task_pb2.TASK_STATUS_SUPERSEDED,
        ):
            errors.append(f"Task {t.id} has no acceptance_criteria.")
        if t.HasField("live_harness") and t.live_harness.artifact_dir:
            if not is_valid_artifact_dir(t.live_harness.artifact_dir):
                errors.append(
                    f"Task {t.id} has invalid live_harness.artifact_dir "
                    f"'{t.live_harness.artifact_dir}': must be a relative path under "
                    f"'{REQUIRED_ARTIFACT_DIR_PREFIX}'."
                )

    for t in queue.tasks:
        for dep in t.depends_on:
            if dep not in by_id:
                errors.append(f"Task {t.id} depends on unknown task id: {dep}")

    # Cycle detection (DFS)
    visiting: set[str] = set()
    visited: set[str] = set()

    def dfs(tid: str) -> None:
        if tid in visited:
            return
        if tid in visiting:
            errors.append(f"Dependency cycle detected involving task: {tid}")
            return
        visiting.add(tid)
        task = by_id.get(tid)
        if task:
            for dep in task.depends_on:
                if dep in by_id:
                    dfs(dep)
        visiting.remove(tid)
        visited.add(tid)

    for tid in by_id:
        dfs(tid)

    return errors


def select_next_task(queue: task_pb2.TaskQueue) -> task_pb2.Task | None:
    """Pick the first READY (or resumable IN_PROGRESS) task in serial order whose deps are DONE."""
    done_ids = {
        t.id
        for t in queue.tasks
        if t.status in (task_pb2.TASK_STATUS_DONE, task_pb2.TASK_STATUS_SUPERSEDED)
    }
    for task in queue.tasks:
        if task.status in (task_pb2.TASK_STATUS_READY, task_pb2.TASK_STATUS_IN_PROGRESS):
            if all(dep in done_ids for dep in task.depends_on):
                return task
    return None


def evaluate_test_report(
    report: test_report_pb2.TestReport, task: task_pb2.Task
) -> tuple[bool, list[str]]:
    """Deterministically verify whether a TestReport satisfies all gates for merge."""
    reasons: list[str] = []

    if not report.passed:
        reasons.append("Tester marked report.passed = false.")
    if not report.bazel_test_passed:
        reasons.append(f"Bazel tests failed: {report.bazel_test_summary}")

    if task.HasField("live_harness") and task.live_harness.command:
        if not report.live_harness_ran:
            reasons.append(
                f"Required live harness '{task.live_harness.name}' did not run."
            )
        elif not report.live_harness_passed:
            reasons.append(
                f"Live harness '{task.live_harness.name}' failed: {report.live_harness_summary}"
            )

    results_by_id = {r.criterion_id: r for r in report.criteria_results}
    for criterion in task.acceptance_criteria:
        res = results_by_id.get(criterion.id)
        if res is None:
            reasons.append(f"Missing criterion result for '{criterion.id}'.")
        elif not res.passed:
            reasons.append(
                f"Criterion '{criterion.id}' failed: {res.evidence}"
            )

    for finding in report.findings:
        if finding.severity == test_report_pb2.FINDING_SEVERITY_BLOCKING:
            loc = f"{finding.file_path}:{finding.line}" if finding.file_path else "general"
            reasons.append(f"BLOCKING finding ({loc}): {finding.summary}")

    return (len(reasons) == 0), reasons


def decide_after_failure(
    task: task_pb2.Task, config: config_pb2.FactoryConfig
) -> str:
    """Decide next transition after a failed Tester cycle.

    Returns one of: "RETRY_IMPLEMENTOR", "SPEC_REVISE", "BLOCKED".
    """
    max_attempts = task.max_attempts or config.max_implementor_retries or 3
    if task.attempts < max_attempts:
        return "RETRY_IMPLEMENTOR"
    if config.allow_spec_manager_revise_once and task.spec_revisions_used == 0:
        return "SPEC_REVISE"
    return "BLOCKED"


def apply_spec_revision(
    queue: task_pb2.TaskQueue, task: task_pb2.Task, revision: dict[str, Any]
) -> str:
    """Apply Spec Manager's REVISE / SPLIT / BLOCK decision to the queue.

    Returns the resulting action taken ("REVISE", "SPLIT", or "BLOCK").
    """
    action = revision.get("action", "BLOCK")
    reason = revision.get("reason", "")

    if action == "REVISE":
        if revision.get("revised_description"):
            task.description = revision["revised_description"]
        if revision.get("revised_criteria"):
            del task.acceptance_criteria[:]
            for c in revision["revised_criteria"]:
                crit = task.acceptance_criteria.add()
                crit.id = c["id"]
                crit.description = c["description"]
                crit.verification_hint = c.get("verification_hint", "")
        task.attempts = 0
        task.spec_revisions_used += 1
        task.status = task_pb2.TASK_STATUS_READY
        task.notes.append(f"Spec Manager revised task: {reason}")
        return "REVISE"

    if action == "SPLIT" and revision.get("split_tasks"):
        task.status = task_pb2.TASK_STATUS_SUPERSEDED
        task.spec_revisions_used += 1
        task.notes.append(f"Spec Manager split task: {reason}")

        idx = next(i for i, t in enumerate(queue.tasks) if t.id == task.id)
        existing = list(queue.tasks)
        new_tasks: list[task_pb2.Task] = []
        prev_id: str | None = None
        for st in revision["split_tasks"]:
            nt = task_pb2.Task()
            nt.id = st["id"]
            nt.title = st["title"]
            nt.description = st["description"]
            nt.status = task_pb2.TASK_STATUS_READY
            nt.max_attempts = task.max_attempts
            nt.spec_revisions_used = 1  # Prevent infinite splitting
            if prev_id:
                nt.depends_on.append(prev_id)
            else:
                nt.depends_on.extend(task.depends_on)
            for c in st.get("acceptance_criteria", []):
                crit = nt.acceptance_criteria.add()
                crit.id = c["id"]
                crit.description = c["description"]
                crit.verification_hint = c.get("verification_hint", "")
            nt.bazel_targets.extend(task.bazel_targets)
            if task.HasField("live_harness"):
                nt.live_harness.CopyFrom(task.live_harness)
            new_tasks.append(nt)
            prev_id = nt.id

        rebuilt = existing[: idx + 1] + new_tasks + existing[idx + 1 :]
        del queue.tasks[:]
        queue.tasks.extend(rebuilt)
        return "SPLIT"

    task.status = task_pb2.TASK_STATUS_BLOCKED
    task.blocked_reason = reason or "Spec Manager escalated task to BLOCKED."
    return "BLOCK"
