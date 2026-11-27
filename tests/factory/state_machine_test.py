import unittest

from factory import state_machine
from proto import config_pb2, task_pb2, test_report_pb2


def _make_config() -> config_pb2.FactoryConfig:
    return config_pb2.FactoryConfig(
        max_implementor_retries=3,
        allow_spec_manager_revise_once=True,
    )


def _make_task(tid: str = "T001") -> task_pb2.Task:
    t = task_pb2.Task(
        id=tid,
        title="Sample task",
        description="Do something",
        status=task_pb2.TASK_STATUS_READY,
    )
    t.acceptance_criteria.add(id="AC1", description="Criterion 1")
    return t


class StateMachineTest(unittest.TestCase):
    def test_validate_queue_detects_cycles_and_missing_deps(self) -> None:
        q = task_pb2.TaskQueue(project_name="test")
        t1 = q.tasks.add(id="T1", title="One", status=task_pb2.TASK_STATUS_READY)
        t1.acceptance_criteria.add(id="AC1", description="c1")
        t1.depends_on.append("T2")
        t2 = q.tasks.add(id="T2", title="Two", status=task_pb2.TASK_STATUS_READY)
        t2.acceptance_criteria.add(id="AC2", description="c2")
        t2.depends_on.append("T1")
        errors = state_machine.validate_queue(q)
        self.assertTrue(any("cycle" in e.lower() for e in errors))

    def test_select_next_task_respects_serial_order_and_deps(self) -> None:
        q = task_pb2.TaskQueue(project_name="test")
        t1 = q.tasks.add(id="T1", title="One", status=task_pb2.TASK_STATUS_DONE)
        t1.acceptance_criteria.add(id="AC1", description="c1")
        t2 = q.tasks.add(id="T2", title="Two", status=task_pb2.TASK_STATUS_READY)
        t2.acceptance_criteria.add(id="AC2", description="c2")
        t2.depends_on.append("T1")
        picked = state_machine.select_next_task(q)
        self.assertIsNotNone(picked)
        self.assertEqual(picked.id, "T2")

    def test_evaluate_test_report_blocks_on_blocking_finding_or_missing_harness(self) -> None:
        task = _make_task()
        task.live_harness.name = "azahar"
        task.live_harness.command = "python3 harness.py"

        report = test_report_pb2.TestReport(
            passed=True,
            bazel_test_passed=True,
            live_harness_ran=False,
        )
        report.criteria_results.add(criterion_id="AC1", passed=True, evidence="ok")
        report.findings.add(
            severity=test_report_pb2.FINDING_SEVERITY_BLOCKING,
            summary="Null pointer crash",
        )
        ok, reasons = state_machine.evaluate_test_report(report, task)
        self.assertFalse(ok)
        self.assertTrue(any("live harness" in r.lower() for r in reasons))
        self.assertTrue(any("BLOCKING" in r for r in reasons))

    def test_evaluate_test_report_allows_non_blocking_nits(self) -> None:
        task = _make_task()
        report = test_report_pb2.TestReport(passed=True, bazel_test_passed=True)
        report.criteria_results.add(criterion_id="AC1", passed=True, evidence="ok")
        report.findings.add(
            severity=test_report_pb2.FINDING_SEVERITY_NON_BLOCKING,
            summary="Consider renaming variable",
        )
        ok, reasons = state_machine.evaluate_test_report(report, task)
        self.assertTrue(ok)
        self.assertEqual(reasons, [])

    def test_retry_then_spec_revise_once_then_blocked(self) -> None:
        cfg = _make_config()
        task = _make_task()
        task.attempts = 1
        self.assertEqual(state_machine.decide_after_failure(task, cfg), "RETRY_IMPLEMENTOR")
        task.attempts = 3
        self.assertEqual(state_machine.decide_after_failure(task, cfg), "SPEC_REVISE")
        task.spec_revisions_used = 1
        self.assertEqual(state_machine.decide_after_failure(task, cfg), "BLOCKED")

    def test_apply_spec_revision_split(self) -> None:
        q = task_pb2.TaskQueue(project_name="test")
        t = q.tasks.add()
        t.CopyFrom(_make_task("T001"))

        action = state_machine.apply_spec_revision(
            q,
            q.tasks[0],
            {
                "action": "SPLIT",
                "reason": "Too big",
                "split_tasks": [
                    {
                        "id": "T001a",
                        "title": "Part A",
                        "description": "First half",
                        "acceptance_criteria": [{"id": "AC1", "description": "A works"}],
                    },
                    {
                        "id": "T001b",
                        "title": "Part B",
                        "description": "Second half",
                        "acceptance_criteria": [{"id": "AC2", "description": "B works"}],
                    },
                ],
            },
        )
        self.assertEqual(action, "SPLIT")
        self.assertEqual(q.tasks[0].status, task_pb2.TASK_STATUS_SUPERSEDED)
        self.assertEqual([x.id for x in q.tasks], ["T001", "T001a", "T001b"])
        self.assertEqual(list(q.tasks[2].depends_on), ["T001a"])

    def test_format_report_filename_scopes_by_spec_revision(self) -> None:
        q = task_pb2.TaskQueue(project_name="test")
        t = q.tasks.add()
        t.CopyFrom(_make_task("T001"))

        pre_rev = state_machine.format_report_filename(t.id, t.spec_revisions_used, 1)
        self.assertEqual(pre_rev, "T001_r0_attempt_1.textproto")

        action = state_machine.apply_spec_revision(
            q,
            q.tasks[0],
            {"action": "REVISE", "reason": "Clarify spec", "revised_description": "Updated"},
        )
        self.assertEqual(action, "REVISE")
        self.assertEqual(q.tasks[0].attempts, 0)
        self.assertEqual(q.tasks[0].spec_revisions_used, 1)

        post_rev = state_machine.format_report_filename(
            q.tasks[0].id, q.tasks[0].spec_revisions_used, 1
        )
        self.assertEqual(post_rev, "T001_r1_attempt_1.textproto")
        self.assertNotEqual(pre_rev, post_rev)

    def test_validate_queue_requires_artifact_dir_under_factory_workspaces(self) -> None:
        bad_dirs = [
            "src/artifacts",
            "tests/e2e/out",
            "tasks/reports/T001",
            "artifacts/T001",
            "/tmp/abs_artifacts",
            ".factory_workspaces/artifacts/../escape",
            ".factory_workspaces/artifacts/",
        ]
        for bad in bad_dirs:
            q = task_pb2.TaskQueue(project_name="test")
            t = q.tasks.add()
            t.CopyFrom(_make_task("T001"))
            t.live_harness.name = "harness"
            t.live_harness.command = "echo ok"
            t.live_harness.artifact_dir = bad
            errors = state_machine.validate_queue(q)
            self.assertTrue(
                any("artifact_dir" in e for e in errors),
                f"Expected artifact_dir error for {bad!r}, got {errors}",
            )

        q_ok = task_pb2.TaskQueue(project_name="test")
        t_ok = q_ok.tasks.add()
        t_ok.CopyFrom(_make_task("T001"))
        t_ok.live_harness.name = "harness"
        t_ok.live_harness.command = "echo ok"
        t_ok.live_harness.artifact_dir = ".factory_workspaces/artifacts/T001"
        self.assertEqual(state_machine.validate_queue(q_ok), [])


if __name__ == "__main__":
    unittest.main()
