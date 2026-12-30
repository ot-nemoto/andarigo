"""テストを動かす道具（tools/run_tests.py）のテスト: 時間の警告と、終わりの値（#875）。"""

import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import run_tests  # noqa: E402

CASE = "import unittest\nclass T(unittest.TestCase):\n  def test_it(self):\n    {}\n"


class RunTestsTest(unittest.TestCase):
  def test_warnings_over_the_limits(self):
    one, total = run_tests.TEST_LIMIT, run_tests.TOTAL_LIMIT
    self.assertEqual(run_tests.warnings([("a", one), ("b", 0.1)], total), [])  # ちょうどまでは出さない
    got = run_tests.warnings([("a", one + 1), ("b (m.T.b)\n説明", one + 9), ("c", 1.0)], total + 1)
    self.assertEqual(len(got), 3)
    self.assertTrue(got[0].endswith(": b (m.T.b)"))  # 遅い順。説明の行は入れない（警告は 1 行）
    self.assertTrue(got[1].endswith(": a"))
    self.assertIn("全体", got[2])

  def run_case(self, files: dict) -> subprocess.CompletedProcess:
    with tempfile.TemporaryDirectory() as tmp:
      for name, text in files.items():
        (Path(tmp) / name).write_text(text, encoding="utf-8")
      return subprocess.run(
        [sys.executable, str(ROOT / "tools" / "run_tests.py"), tmp], capture_output=True, text=True, encoding="utf-8"
      )

  def test_exit_code(self):
    """失敗・読み込みのエラー・1 件もないときは 0 以外で終わる。"""
    self.assertEqual(self.run_case({"test_a.py": CASE.format("pass")}).returncode, 0)
    for files in (
      {"test_a.py": CASE.format("self.fail()")},
      {"test_a.py": CASE.format("raise ValueError")},
      {"test_a.py": "import no_such_module\n"},
      {},
    ):
      self.assertNotEqual(self.run_case(files).returncode, 0, files)

  def test_slow_is_only_a_warning(self):
    """遅いだけなら、警告を出して 0 で終わる。遅いテストも動かすときは、警告を出さない。"""
    for slow, count in (("", 1), ("1", 0)):
      result = mock.Mock(collectedDurations=[("a", run_tests.TEST_LIMIT + 1)], testsRun=1)
      result.wasSuccessful.return_value = True
      out = io.StringIO()
      with (
        mock.patch.object(run_tests.unittest, "TextTestRunner") as runner,
        mock.patch.object(run_tests.unittest.defaultTestLoader, "discover"),
        mock.patch.dict(os.environ, {"CRYEPIS_SLOW_TESTS": slow}),
        contextlib.redirect_stdout(out),
      ):
        runner.return_value.run.return_value = result
        self.assertEqual(run_tests.main([]), 0)
      self.assertEqual(out.getvalue().count("::warning"), count)


if __name__ == "__main__":
  unittest.main()
