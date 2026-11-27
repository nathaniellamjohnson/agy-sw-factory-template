import shutil
import tempfile
import unittest
from pathlib import Path

from factory import checkpoint, jj_ops


class CheckpointUnitTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_save_load_and_clear_checkpoint(self) -> None:
        self.assertIsNone(checkpoint.load_checkpoint(self.repo))

        path = checkpoint.save_checkpoint(self.repo, "T001", "chg_impl_1", "chg_test_1")
        self.assertTrue(path.is_file())

        loaded = checkpoint.load_checkpoint(self.repo)
        self.assertEqual(
            loaded,
            {
                "task_id": "T001",
                "implementor_change_id": "chg_impl_1",
                "tester_change_id": "chg_test_1",
            },
        )

        checkpoint.clear_checkpoint(self.repo)
        self.assertIsNone(checkpoint.load_checkpoint(self.repo))
        # Clearing again is a safe no-op.
        checkpoint.clear_checkpoint(self.repo)

    def test_resolve_resumable_changes_from_checkpoint_when_live(self) -> None:
        checkpoint.save_checkpoint(self.repo, "T002", "chg_a", "chg_b")
        live_ids = {"chg_a", "chg_b"}

        impl_id, tester_id, resumed = checkpoint.resolve_resumable_changes(
            self.repo, "T002", "", "", lambda _cwd, cid: cid in live_ids
        )
        self.assertEqual((impl_id, tester_id, resumed), ("chg_a", "chg_b", True))

    def test_resolve_resumable_changes_ignores_stale_or_mismatched_checkpoint(self) -> None:
        checkpoint.save_checkpoint(self.repo, "T002", "chg_a", "chg_b")

        # Different task ID -> ignored
        self.assertEqual(
            checkpoint.resolve_resumable_changes(
                self.repo, "T003", "", "", lambda _cwd, _cid: True
            ),
            ("", "", False),
        )
        # Dead/abandoned change IDs -> ignored
        self.assertEqual(
            checkpoint.resolve_resumable_changes(
                self.repo, "T002", "", "", lambda _cwd, _cid: False
            ),
            ("", "", False),
        )
        # Live impl, dead tester -> keeps impl, drops tester
        self.assertEqual(
            checkpoint.resolve_resumable_changes(
                self.repo, "T002", "", "", lambda _cwd, cid: cid == "chg_a"
            ),
            ("chg_a", "", True),
        )


@unittest.skipUnless(shutil.which("jj"), "jj binary not available in PATH")
class CheckpointJJIntegrationTest(unittest.TestCase):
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
        jj_ops.run_jj(["new", "main"], self.repo)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_auto_resume_detects_live_and_abandoned_jj_changes(self) -> None:
        change_a, _ = jj_ops.create_implementor_change(self.repo, "main", "T001", "Work")
        change_b, _ = jj_ops.create_tester_change(self.repo, change_a, "T001")
        checkpoint.save_checkpoint(self.repo, "T001", change_a, change_b)

        impl_id, tester_id, resumed = checkpoint.resolve_resumable_changes(
            self.repo, "T001", "", "", jj_ops.change_exists
        )
        self.assertEqual((impl_id, tester_id, resumed), (change_a, change_b, True))

        # Abandoning B drops tester_id while keeping live A.
        jj_ops.run_jj(["abandon", change_b], self.repo)
        impl_id, tester_id, resumed = checkpoint.resolve_resumable_changes(
            self.repo, "T001", "", "", jj_ops.change_exists
        )
        self.assertEqual((impl_id, tester_id, resumed), (change_a, "", True))

        # Abandoning A clears both.
        jj_ops.run_jj(["abandon", change_a], self.repo)
        impl_id, tester_id, resumed = checkpoint.resolve_resumable_changes(
            self.repo, "T001", "", "", jj_ops.change_exists
        )
        self.assertEqual((impl_id, tester_id, resumed), ("", "", False))


if __name__ == "__main__":
    unittest.main()
