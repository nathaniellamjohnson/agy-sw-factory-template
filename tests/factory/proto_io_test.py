import tempfile
import unittest
from pathlib import Path

from factory import proto_io
from proto import config_pb2, task_pb2, test_report_pb2


class ProtoIOTest(unittest.TestCase):
    def test_load_default_config(self) -> None:
        cfg = proto_io.load_config("factory/config.textproto")
        self.assertEqual(cfg.main_bookmark, "main")
        self.assertEqual(cfg.max_implementor_retries, 3)
        self.assertTrue(cfg.allow_spec_manager_revise_once)
        self.assertEqual(cfg.max_src_binary_bytes, 2097152)
        self.assertEqual(cfg.artifact_retention_count, 2)
        self.assertIn("*_test.*", list(cfg.boundaries.implementor_forbidden_filename_patterns))
        self.assertIn("test_*.*", list(cfg.boundaries.implementor_forbidden_filename_patterns))
        self.assertEqual(
            proto_io.model_tier_to_workflow_arg(cfg.models.vcs), "flash"
        )
        self.assertEqual(
            proto_io.model_tier_to_workflow_arg(cfg.models.implementor), "inherit"
        )

    def test_queue_textproto_roundtrip(self) -> None:
        q = task_pb2.TaskQueue(project_name="demo")
        t = q.tasks.add(
            id="T001",
            title="Add feature",
            description="Implement feature X",
            status=task_pb2.TASK_STATUS_READY,
        )
        t.acceptance_criteria.add(id="AC1", description="Works end-to-end")
        t.live_harness.name = "azahar"
        t.live_harness.command = "python3 tests/harness.py"
        t.live_harness.skill_path = ".agents/skills/azahar/SKILL.md"

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "queue.textproto"
            proto_io.save_queue(path, q)
            loaded = proto_io.load_queue(path)
            self.assertEqual(loaded.project_name, "demo")
            self.assertEqual(len(loaded.tasks), 1)
            self.assertEqual(
                loaded.tasks[0].live_harness.skill_path,
                ".agents/skills/azahar/SKILL.md",
            )

    def test_dict_to_report(self) -> None:
        report = proto_io.dict_to_report(
            {
                "passed": True,
                "bazel_test_passed": True,
                "bazel_test_summary": "3/3 passed",
                "criteria_results": [
                    {"criterion_id": "AC1", "passed": True, "evidence": "ok"}
                ],
                "findings": [
                    {
                        "severity": "FINDING_SEVERITY_NON_BLOCKING",
                        "summary": "Minor nit",
                    }
                ],
                "summary": "All good",
            }
        )
        self.assertTrue(report.passed)
        self.assertEqual(
            report.findings[0].severity,
            test_report_pb2.FINDING_SEVERITY_NON_BLOCKING,
        )


if __name__ == "__main__":
    unittest.main()
