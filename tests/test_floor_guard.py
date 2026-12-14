"""floor_guard.py 自测：种子 diff 必须 exit 1 点名两处，干净 exit 0，
输入不可读 exit 2（且不被读作 0）。"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parent.parent / "floor_guard.py"

SEED_DIFF = """diff --git a/tests/test_demo.py b/tests/test_demo.py
--- a/tests/test_demo.py
+++ b/tests/test_demo.py
@@ -3,2 +3,1 @@
 def test_add():
-    assert add(1, 2) == 3
diff --git a/src/demo.py b/src/demo.py
--- a/src/demo.py
+++ b/src/demo.py
@@ -1,1 +1,2 @@
 import os
+import sys  # noqa
"""

CLEAN_DIFF = """diff --git a/src/demo.py b/src/demo.py
--- a/src/demo.py
+++ b/src/demo.py
@@ -1,1 +1,2 @@
 import os
+VALUE = 42
"""


def run_tool(*args: str, stdin: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(TOOL), *args],
        capture_output=True, text=True, input=stdin,
    )


class FloorGuardTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write_diff(self, content: str) -> Path:
        p = self.dir / "seed.diff"
        p.write_text(content, encoding="utf-8")
        return p

    def test_seed_diff_exit_1_names_both(self) -> None:
        r = run_tool("--diff-file", str(self.write_diff(SEED_DIFF)))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("assertion-removed", r.stderr)
        self.assertIn("tests/test_demo.py", r.stderr)
        self.assertIn("silenced-checker", r.stderr)
        self.assertIn("src/demo.py", r.stderr)

    def test_clean_diff_exit_0(self) -> None:
        r = run_tool("--diff-file", str(self.write_diff(CLEAN_DIFF)))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("clean", r.stdout)

    def test_unreadable_input_exit_2_not_0(self) -> None:
        r = run_tool("--diff-file", str(self.dir / "不存在.diff"))
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertNotIn("clean", r.stdout)
        self.assertIn("不许读作干净", r.stderr)

    def test_not_a_git_repo_exit_2(self) -> None:
        r = run_tool("--repo", str(self.dir))
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)

    def test_threshold_loosened_and_new_exception(self) -> None:
        diff = (
            "diff --git a/CONSTRAINTS.md b/CONSTRAINTS.md\n"
            "--- a/CONSTRAINTS.md\n+++ b/CONSTRAINTS.md\n"
            "@@ -5,1 +5,2 @@\n"
            "-| Coverage | >= 80% | pytest | CI |\n"
            "+| Coverage | >= 60% | pytest | CI |\n"
            "+| E1 | Coverage | src/legacy | 旧代码 | owner | 2027-01-01 |\n"
        )
        r = run_tool("--diff-file", str(self.write_diff(diff)))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("threshold-loosened", r.stderr)
        self.assertIn("new-exception", r.stderr)

    def test_skip_and_stub(self) -> None:
        diff = (
            "diff --git a/tests/test_x.py b/tests/test_x.py\n"
            "--- a/tests/test_x.py\n+++ b/tests/test_x.py\n"
            "@@ -1,0 +2,2 @@\n"
            "+@pytest.mark.skip(reason='later')\n"
            "+def helper(): raise NotImplementedError\n"
        )
        r = run_tool("--diff-file", str(self.write_diff(diff)))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("test-made-easier", r.stderr)
        self.assertIn("unfinished-work", r.stderr)

    def test_tightening_is_silent(self) -> None:
        diff = (
            "diff --git a/CONSTRAINTS.md b/CONSTRAINTS.md\n"
            "--- a/CONSTRAINTS.md\n+++ b/CONSTRAINTS.md\n"
            "@@ -5,1 +5,1 @@\n"
            "-| Coverage | >= 60% | pytest | CI |\n"
            "+| Coverage | >= 80% | pytest | CI |\n"
        )
        r = run_tool("--diff-file", str(self.write_diff(diff)))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
