import shutil
import tempfile
import unittest
from pathlib import Path

from factory import cleanup, jj_ops, proto_io
from proto import task_pb2
from scripts import queue_cli


class CleanupTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_prune_rolling_artifacts_keeps_last_n_and_blocked(self) -> None:
        q = task_pb2.TaskQueue(project_name="demo")
        specs = [
            ("T001", task_pb2.TASK_STATUS_DONE),
            ("T002", task_pb2.TASK_STATUS_DONE),
            ("T003", task_pb2.TASK_STATUS_BLOCKED),
            ("T004", task_pb2.TASK_STATUS_DONE),
            ("T005", task_pb2.TASK_STATUS_DONE),
        ]
        artifacts_root = self.repo / ".factory_workspaces" / "artifacts"
        for tid, status in specs:
            t = q.tasks.add(id=tid, title=tid, status=status)
            t.acceptance_criteria.add(id="AC1", description="ok")
            d = artifacts_root / tid
            d.mkdir(parents=True, exist_ok=True)
            (d / "screen.png").write_bytes(b"\x89PNG\r\n")

        pruned = cleanup.prune_rolling_artifacts(self.repo, q, retention_count=2)
        self.assertEqual([p.name for p in pruned], ["T001", "T002"])
        self.assertFalse((artifacts_root / "T001").exists())
        self.assertFalse((artifacts_root / "T002").exists())
        self.assertTrue((artifacts_root / "T003").is_dir())
        self.assertTrue((artifacts_root / "T004").is_dir())
        self.assertTrue((artifacts_root / "T005").is_dir())

    def test_queue_cli_clean_dry_run_blocked_preservation_and_all(self) -> None:
        has_jj = bool(shutil.which("jj"))
        blocked_impl_change = ""
        dangling_empty_change = ""

        if has_jj:
            jj_ops.run_jj(["git", "init", "--colocate"], self.repo)
            jj_ops.run_jj(["config", "set", "--repo", "user.name", "Test"], self.repo)
            jj_ops.run_jj(["config", "set", "--repo", "user.email", "t@example.com"], self.repo)
            (self.repo / "README.md").write_text("init\n", encoding="utf-8")
            jj_ops.run_jj(["describe", "-m", "chore: init"], self.repo)
            jj_ops.ensure_bookmark(self.repo, "main", rev="@")

            # Create a BLOCKED task change (even if empty, it must stay protected).
            jj_ops.run_jj(["new", "main"], self.repo)
            blocked_impl_change = jj_ops.get_change_id(self.repo, "@")

            # Create a dangling empty unnamed sibling commit.
            jj_ops.run_jj(["new", "main"], self.repo)
            dangling_empty_change = jj_ops.get_change_id(self.repo, "@")

            # Leave working copy on a clean new commit on main.
            jj_ops.run_jj(["new", "main"], self.repo)

        q = task_pb2.TaskQueue(project_name="demo")
        t1 = q.tasks.add(id="T001", title="Done", status=task_pb2.TASK_STATUS_DONE)
        t1.acceptance_criteria.add(id="AC1", description="ok")
        t2 = q.tasks.add(
            id="T002",
            title="Blocked",
            status=task_pb2.TASK_STATUS_BLOCKED,
            implementor_change_id=blocked_impl_change,
        )
        t2.acceptance_criteria.add(id="AC1", description="ok")
        proto_io.save_queue(self.repo / "tasks" / "queue.textproto", q)

        art_t1 = self.repo / ".factory_workspaces" / "artifacts" / "T001"
        art_t2 = self.repo / ".factory_workspaces" / "artifacts" / "T002"
        art_t1.mkdir(parents=True, exist_ok=True)
        art_t2.mkdir(parents=True, exist_ok=True)
        (art_t1 / "a.png").write_bytes(b"123")
        (art_t2 / "b.png").write_bytes(b"456")

        pycache_dir = self.repo / "src" / "__pycache__"
        pycache_dir.mkdir(parents=True, exist_ok=True)
        (pycache_dir / "mod.pyc").write_bytes(b"pyc")
        stray_pyc = self.repo / "src" / "stray.pyc"
        stray_pyc.write_bytes(b"pyc")

        # 1. --dry-run must not delete anything.
        rc = queue_cli.main(["--repo-root", str(self.repo), "clean", "--dry-run"])
        self.assertEqual(rc, 0)
        self.assertTrue(art_t1.is_dir())
        self.assertTrue(art_t2.is_dir())
        self.assertTrue(pycache_dir.is_dir())
        self.assertTrue(stray_pyc.is_file())
        if has_jj:
            self.assertTrue(jj_ops.change_exists(self.repo, dangling_empty_change))

        # 2. Default clean removes non-BLOCKED artifacts, pycaches, and dangling empty jj commit,
        # while preserving BLOCKED artifacts and BLOCKED jj change.
        rc = queue_cli.main(["--repo-root", str(self.repo), "clean"])
        self.assertEqual(rc, 0)
        self.assertFalse(art_t1.exists())
        self.assertTrue(art_t2.is_dir())
        self.assertFalse(pycache_dir.exists())
        self.assertFalse(stray_pyc.exists())
        if has_jj:
            self.assertFalse(jj_ops.change_exists(self.repo, dangling_empty_change))
            self.assertTrue(jj_ops.change_exists(self.repo, blocked_impl_change))

        # 3. --all removes BLOCKED artifacts too, while still protecting BLOCKED jj change.
        rc = queue_cli.main(["--repo-root", str(self.repo), "clean", "--all"])
        self.assertEqual(rc, 0)
        self.assertFalse(art_t2.exists())
        if has_jj:
            self.assertTrue(jj_ops.change_exists(self.repo, blocked_impl_change))


if __name__ == "__main__":
    unittest.main()
