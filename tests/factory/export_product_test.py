import tempfile
import unittest
from pathlib import Path

from scripts import export_product


class ExportProductTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.src = self.base / "factory_repo"
        self.src.mkdir()

        # Product files
        self._write("BUILD.bazel", "# root\n")
        self._write("MODULE.bazel", 'module(name = "demo")\n')
        self._write(".bazelrc", "common --enable_bzlmod\n")
        self._write(".gitignore", "bazel-*\n")
        self._write("README.md", "# Demo\n")
        self._write("LICENSE", "MIT\n")
        self._write("src/app/BUILD.bazel", "# app\n")
        self._write("src/app/main.py", "print('hi')\n")
        self._write("tests/app/BUILD.bazel", "# app tests\n")
        self._write("tests/app/main_test.py", "assert True\n")

        # Sample files (excluded by default, included with --include-sample)
        self._write("src/sample/greeter.py", "def hi(): return 'hi'\n")
        self._write("tests/sample/greeter_test.py", "assert True\n")

        # Factory & ephemeral files (always excluded)
        self._write("tests/factory/jj_ops_test.py", "assert True\n")
        self._write("factory/driver.py", "# driver\n")
        self._write("proto/task.proto", "syntax = 'proto3';\n")
        self._write("tasks/queue.textproto", 'project_name: "demo"\n')
        self._write("scripts/clean.sh", "#!/bin/bash\n")
        self._write(".agents/skills/sw-factory/SKILL.md", "# skill\n")
        self._write(".factory_workspaces/artifacts/T001/shot.png", "png")
        self._write("src/app/__pycache__/main.cpython-312.pyc", "pyc")
        self._write("src/app/debug.log", "log")
        self._write("src/app/.DS_Store", "ds")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write(self, rel: str, content: str) -> None:
        path = self.src / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def test_dry_run_does_not_create_dest(self) -> None:
        dest = self.base / "out_dry"
        rc = export_product.main(["--source", str(self.src), "--dry-run", str(dest)])
        self.assertEqual(rc, 0)
        self.assertFalse(dest.exists())

    def test_refuses_non_empty_dest_without_force(self) -> None:
        dest = self.base / "non_empty"
        dest.mkdir()
        (dest / "existing.txt").write_text("keep\n", encoding="utf-8")

        rc = export_product.main(["--source", str(self.src), str(dest)])
        self.assertNotEqual(rc, 0)
        self.assertFalse((dest / "src" / "app" / "main.py").exists())

        rc_force = export_product.main(["--source", str(self.src), "--force", str(dest)])
        self.assertEqual(rc_force, 0)
        self.assertTrue((dest / "src" / "app" / "main.py").is_file())

    def test_export_excludes_factory_and_ephemeral_and_preserves_product(self) -> None:
        dest = self.base / "clean_product"
        rc = export_product.main(["--source", str(self.src), str(dest)])
        self.assertEqual(rc, 0)

        exported = {
            p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()
        }
        expected = {
            "BUILD.bazel",
            "MODULE.bazel",
            ".bazelrc",
            ".gitignore",
            "README.md",
            "LICENSE",
            "src/app/BUILD.bazel",
            "src/app/main.py",
            "tests/app/BUILD.bazel",
            "tests/app/main_test.py",
        }
        self.assertEqual(exported, expected)

    def test_include_sample_flag(self) -> None:
        dest = self.base / "with_sample"
        rc = export_product.main(
            ["--source", str(self.src), "--include-sample", str(dest)]
        )
        self.assertEqual(rc, 0)
        self.assertTrue((dest / "src" / "sample" / "greeter.py").is_file())
        self.assertTrue((dest / "tests" / "sample" / "greeter_test.py").is_file())
        self.assertFalse((dest / "tests" / "factory").exists())
        self.assertFalse((dest / "factory").exists())


if __name__ == "__main__":
    unittest.main()
