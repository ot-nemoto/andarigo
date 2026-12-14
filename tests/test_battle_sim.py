"""強さの調整用ツール（tools/battle_sim.py）と調練（scripts/training.py）のテスト。
ゲームのデータや戦いの処理を変えたとき、ツールが壊れていないことを確かめる（戦う回数は少なくして、数秒で終わらせる）。"""

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tools"))
import battle_sim as S  # noqa: E402
import training  # noqa: E402
import world as W  # noqa: E402

WORLD = W.load_world()


def run(*argv):
  """battle_sim の main を、引数 argv・標準出力を捕まえて動かす。(終了コード, 出力) を返す。"""
  out = io.StringIO()
  with mock.patch.object(sys, "argv", ["battle_sim", *argv]), contextlib.redirect_stdout(out):
    code = S.main()
  return code, out.getvalue()


class TrainingTest(unittest.TestCase):
  def test_report_has_every_pair_of_types(self):
    report = training.build_report(WORLD, 4)
    types = set(WORLD["season"]["types"])
    self.assertEqual(report["trials"], 4)
    for key in ("types", "monsters"):
      self.assertEqual(set(report[key]), types)
      for row in report[key].values():
        self.assertEqual(set(row), types)
        self.assertTrue(all(0 <= v <= 1 for v in row.values()))

  def test_results_are_reproducible(self):
    self.assertEqual(training.type_table(WORLD, 6), training.type_table(WORLD, 6))

  def test_monsters_leave_about_eighty_percent(self):
    """物の怪の強さ（monster_total）は、7 つの型の残り HP の平均がおよそ 80% になるように決めてある。"""
    for mt, row in training.monster_table(WORLD, 200).items():
      self.assertAlmostEqual(sum(row.values()) / len(row), training.TARGET, delta=0.04, msg=mt)

  def test_cache_is_reused_only_with_the_same_key(self):
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / "cache.json"
      with mock.patch.object(training, "build_report", return_value={"x": 1}) as build:
        self.assertEqual(training.cached_report(WORLD, path), {"x": 1})
        self.assertEqual(training.cached_report(WORLD, path), {"x": 1})
        self.assertEqual(build.call_count, 1)  # 2 回目はキャッシュから
        path.write_text('{"key": "old", "report": {"x": 2}}', encoding="utf-8")
        self.assertEqual(training.cached_report(WORLD, path), {"x": 1})
        self.assertEqual(build.call_count, 2)


class BattleSimTest(unittest.TestCase):
  def test_type_table(self):
    code, out = run("-n", "2")
    self.assertEqual(code, 0)
    self.assertIn("型＼相手", out)
    self.assertEqual(len(out.strip().splitlines()), 2 + len(WORLD["season"]["types"]))

  def test_monster_table(self):
    code, out = run("--monsters", "-n", "2")
    self.assertEqual(code, 0)
    self.assertIn("物の怪＼型", out)

  def test_calibrate(self):
    real = S.calibrate
    with mock.patch.object(S, "calibrate", lambda w, mt, n, target: real(w, mt, n, target, steps=2)):
      code, out = run("--calibrate", "-n", "2")
    self.assertEqual(code, 0)
    self.assertIn("monster_total", out)
    self.assertEqual(out.count("（今 "), len(WORLD["season"]["types"]))

  def test_stats(self):
    code, out = run("--stats", "40,60,70,50,60,40,40,40", "-n", "2")
    self.assertEqual(code, 0)
    self.assertIn("最大 HP 774", out)
    self.assertEqual(out.count("対 "), len(WORLD["season"]["types"]))
    with self.assertRaises(SystemExit):
      run("--stats", "1,2,3")

  def test_bad_trials(self):
    with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
      run("-n", "0")


if __name__ == "__main__":
  unittest.main()
