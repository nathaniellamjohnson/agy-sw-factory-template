import shutil
import tempfile
import unittest
from pathlib import Path

from factory import jj_ops


@unittest.skipUnless(shutil.which("jj"), "jj binary not available in PATH")
class JJOpsIntegrationTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)
        jj_ops.run_jj(["git", "init", "--colocate"], self.repo)
        jj_ops.run_jj(["config", "set", "--repo", "user.name", "Factory Test"], self.repo)
        jj_ops.run_jj(
            ["config", "set", "--repo", "user.email", "factory@example.com"], self.repo
        )
        (self.repo / "README.md").write_text("init\n", encoding="utf-8")
        jj_ops.run_jj(["describe", "-m", "chore: initial commit"], self.repo)
        jj_ops.ensure_bookmark(self.repo, "main", rev="@")
        # Calling ensure_bookmark again when bookmark already exists must be a no-op.
        jj_ops.ensure_bookmark(self.repo, "main", rev="@")
        jj_ops.run_jj(["new", "main"], self.repo)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_boundary_enforcement(self) -> None:
        violations = jj_ops.check_path_boundaries(
            ["src/foo.py", "tests/foo_test.py", "tasks/queue.textproto"],
            allowed_prefixes=["src/"],
            forbidden_prefixes=["tests/", "tasks/"],
        )
        self.assertEqual(len(violations), 2)
        self.assertEqual(
            jj_ops.check_path_boundaries(["src/foo.py"], ["src/"], ["tests/"]), []
        )

    def test_split_commit_a_b_auto_rebase_and_squash_advance(self) -> None:
        # Commit A (Implementor)
        change_a, _ = jj_ops.create_implementor_change(
            self.repo, "main", "T001", "Add adder"
        )
        (self.repo / "src").mkdir(parents=True, exist_ok=True)
        (self.repo / "src" / "adder.py").write_text("def add(a, b): return a - b\n")
        self.assertEqual(jj_ops.get_changed_files(self.repo, change_a), ["src/adder.py"])

        # Commit B (Tester child commit on top of A)
        change_b, _ = jj_ops.create_tester_change(self.repo, change_a, "T001")
        (self.repo / "tests").mkdir(parents=True, exist_ok=True)
        (self.repo / "tests" / "adder_test.py").write_text("assert add(1, 2) == 3\n")
        self.assertEqual(
            jj_ops.get_changed_files(self.repo, change_b), ["tests/adder_test.py"]
        )

        # Implementor fixes bug in Commit A; jj auto-rebases Commit B on top of A!
        jj_ops.edit_change(self.repo, change_a)
        (self.repo / "src" / "adder.py").write_text("def add(a, b): return a + b\n")
        self.assertEqual(jj_ops.get_changed_files(self.repo, change_a), ["src/adder.py"])
        self.assertEqual(
            jj_ops.get_changed_files(self.repo, change_b), ["tests/adder_test.py"]
        )

        # Squash B into A and advance main
        final_commit = jj_ops.squash_and_advance(
            self.repo,
            change_a,
            change_b,
            "main",
            "feat(sample): add adder function\n\nTask: T001",
        )
        self.assertEqual(jj_ops.get_commit_id(self.repo, "main"), final_commit)
        merged_files = jj_ops.get_changed_files(self.repo, "main")
        self.assertEqual(merged_files, ["src/adder.py", "tests/adder_test.py"])


if __name__ == "__main__":
    unittest.main()
