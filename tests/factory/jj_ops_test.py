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

    def test_boundary_rejects_test_files_inside_src(self) -> None:
        bad_files = [
            "src/tools/foo_test.py",
            "src/core/test_foo.c",
            "src/web/app.test.ts",
            "src/web/app.spec.js",
        ]
        violations = jj_ops.check_path_boundaries(
            ["src/tools/foo.py", *bad_files],
            allowed_prefixes=["src/"],
            forbidden_prefixes=["tests/"],
            forbidden_filename_patterns=jj_ops.DEFAULT_TEST_FILENAME_PATTERNS,
        )
        self.assertEqual(len(violations), 4)
        for path in bad_files:
            self.assertTrue(any(path in v for v in violations), f"Expected violation for {path}")

        # Tester boundaries (no filename pattern restriction) must still allow test files in tests/.
        self.assertEqual(
            jj_ops.check_path_boundaries(
                ["tests/foo_test.py", "tests/test_bar.c"],
                allowed_prefixes=["tests/"],
                forbidden_prefixes=["src/"],
            ),
            [],
        )

    def test_boundary_blocks_ephemeral_and_stray_media_files(self) -> None:
        ephemeral_src = [
            "src/debug.log",
            "src/scratch.tmp",
            "src/.DS_Store",
            "src/__pycache__/mod.cpython-312.pyc",
            "src/mod.pyc",
        ]
        src_violations = jj_ops.check_path_boundaries(
            ["src/assets/logo.png", *ephemeral_src],
            allowed_prefixes=["src/"],
            forbidden_prefixes=["tests/"],
            forbidden_filename_patterns=jj_ops.DEFAULT_TEST_FILENAME_PATTERNS,
        )
        self.assertEqual(len(src_violations), len(ephemeral_src))
        # Product image assets under src/ must be allowed.
        self.assertFalse(any("logo.png" in v for v in src_violations))

        tester_files = [
            "tests/e2e/run.log",
            "tests/e2e/shot.png",
            "tests/e2e/clip.mp4",
            "tests/e2e/testdata/golden.png",
            "tests/e2e/e2e_test.py",
        ]
        tester_violations = jj_ops.check_path_boundaries(
            tester_files,
            allowed_prefixes=["tests/"],
            forbidden_prefixes=["src/"],
            forbid_media_outside_testdata=True,
        )
        self.assertEqual(len(tester_violations), 3)
        self.assertTrue(any("run.log" in v for v in tester_violations))
        self.assertTrue(any("shot.png" in v for v in tester_violations))
        self.assertTrue(any("clip.mp4" in v for v in tester_violations))
        self.assertFalse(any("golden.png" in v for v in tester_violations))

    def test_check_large_binaries(self) -> None:
        src_dir = self.repo / "src"
        src_dir.mkdir(parents=True, exist_ok=True)
        (src_dir / "big_text.txt").write_text("a" * 4096, encoding="utf-8")
        (src_dir / "small.bin").write_bytes(b"\x00\x01" * 100)
        (src_dir / "large.bin").write_bytes(b"\x00\x01" * 1024)

        # Text files are ignored; small binary is under 1024-byte budget.
        self.assertIsNone(
            jj_ops.check_large_binaries(
                self.repo, ["src/big_text.txt", "src/small.bin"], max_total_bytes=1024
            )
        )
        # Large binary exceeds 1024-byte budget.
        warning = jj_ops.check_large_binaries(
            self.repo, ["src/large.bin"], max_total_bytes=1024
        )
        self.assertIsNotNone(warning)
        self.assertIn("src/large.bin", warning or "")
        # Negative budget disables check.
        self.assertIsNone(
            jj_ops.check_large_binaries(
                self.repo, ["src/large.bin"], max_total_bytes=-1
            )
        )

    def test_linear_bookkeeping_commits_zero_orphans_and_preserves_reports(self) -> None:
        # Task 1: implement, squash into main, then commit queue + report linearly onto main.
        c1_a, _ = jj_ops.create_implementor_change(self.repo, "main", "T001", "Task one")
        (self.repo / "src").mkdir(parents=True, exist_ok=True)
        (self.repo / "src" / "one.py").write_text("x = 1\n", encoding="utf-8")
        c1_b, _ = jj_ops.create_tester_change(self.repo, c1_a, "T001")
        (self.repo / "tests").mkdir(parents=True, exist_ok=True)
        (self.repo / "tests" / "one_test.py").write_text("assert True\n", encoding="utf-8")
        jj_ops.squash_and_advance(self.repo, c1_a, c1_b, "main", "feat: task one")

        def write_t1_bookkeeping() -> None:
            reports = self.repo / "tasks" / "reports"
            reports.mkdir(parents=True, exist_ok=True)
            (reports / "T001_r0_attempt_1.textproto").write_text("passed: true\n", encoding="utf-8")
            (self.repo / "tasks" / "queue.textproto").write_text("project_name: \"t\"\n", encoding="utf-8")

        bk1 = jj_ops.commit_bookkeeping_and_advance(
            self.repo, "main", "chore(factory): record T001 status and report", write_t1_bookkeeping
        )
        self.assertIsNotNone(bk1)
        self.assertEqual(jj_ops.get_commit_id(self.repo, "main"), bk1)

        # Task 2: starts on main, triggers a REVISE bookkeeping commit on main, then rebases A/B onto main and merges.
        c2_a, _ = jj_ops.create_implementor_change(self.repo, "main", "T002", "Task two")
        (self.repo / "src" / "two.py").write_text("y = 1\n", encoding="utf-8")
        c2_b, _ = jj_ops.create_tester_change(self.repo, c2_a, "T002")
        (self.repo / "tests" / "two_test.py").write_text("assert True\n", encoding="utf-8")

        def write_t2_revise_bookkeeping() -> None:
            reports = self.repo / "tasks" / "reports"
            reports.mkdir(parents=True, exist_ok=True)
            (reports / "T002_r0_attempt_1.textproto").write_text("passed: false\n", encoding="utf-8")
            (self.repo / "tasks" / "queue.textproto").write_text("project_name: \"t-rev\"\n", encoding="utf-8")

        bk2_rev = jj_ops.commit_bookkeeping_and_advance(
            self.repo, "main", "chore(factory): record T002 spec revise and report", write_t2_revise_bookkeeping
        )
        self.assertIsNotNone(bk2_rev)

        # Rebase preserved A (and child B) onto the updated main before retrying.
        jj_ops.rebase_onto_main(self.repo, c2_a, "main")
        jj_ops.edit_change(self.repo, c2_a)
        (self.repo / "src" / "two.py").write_text("y = 2\n", encoding="utf-8")
        jj_ops.squash_and_advance(self.repo, c2_a, c2_b, "main", "feat: task two")

        def write_t2_done_bookkeeping() -> None:
            reports = self.repo / "tasks" / "reports"
            reports.mkdir(parents=True, exist_ok=True)
            (reports / "T002_r1_attempt_1.textproto").write_text("passed: true\n", encoding="utf-8")
            (self.repo / "tasks" / "queue.textproto").write_text("project_name: \"t-done\"\n", encoding="utf-8")

        bk2_done = jj_ops.commit_bookkeeping_and_advance(
            self.repo, "main", "chore(factory): record T002 status and report", write_t2_done_bookkeeping
        )
        self.assertIsNotNone(bk2_done)
        self.assertEqual(jj_ops.get_commit_id(self.repo, "main"), bk2_done)

        # Zero orphaned/dangling sibling commits outside main's linear history and current clean @.
        orphans = jj_ops.run_jj(
            ["log", "-r", "all() ~ ::main ~ @ ~ root()", "--no-graph", "-T", 'change_id ++ "\n"'],
            self.repo,
        )
        self.assertEqual(orphans, "")
        self.assertEqual(jj_ops.get_changed_files(self.repo, "@"), [])

        # All reports from both tasks and both revisions are preserved in main!
        self.assertTrue((self.repo / "tasks" / "reports" / "T001_r0_attempt_1.textproto").is_file())
        self.assertTrue((self.repo / "tasks" / "reports" / "T002_r0_attempt_1.textproto").is_file())
        self.assertTrue((self.repo / "tasks" / "reports" / "T002_r1_attempt_1.textproto").is_file())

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
