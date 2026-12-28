"""強さの調整用ツール（tools/battle_sim.py）と調練（scripts/training.py）のテスト。
ゲームのデータや戦いの処理を変えたとき、ツールが壊れていないことを確かめる（戦う回数は少なくして、数秒で終わらせる）。
実際に戦わせて強さの調整そのものを見るテスト（BalanceTest）は、遅いテスト（CRYEPIS_SLOW_TESTS=1）。"""

import contextlib
import copy
import io
import os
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
  def test_report_has_every_type_and_kind(self):
    report = training.build_report(WORLD, 4, 1)
    types = set(WORLD["season"]["types"])
    self.assertEqual(report["trials"], 4)
    self.assertEqual(set(report["types"]), types)
    for row in report["types"].values():
      self.assertEqual(set(row), types)
    self.assertEqual(set(report["standards"]), set(W.ENEMY_KINDS))
    for kind, std in report["standards"].items():
      self.assertEqual(std["per_combo"], 1)
      self.assertEqual(set(std["table"]), types, kind)
      for row in std["table"].values():
        self.assertEqual(len(row["values"]), std["combos"])
        self.assertTrue(0 <= row["low"] <= row["mean"] <= row["high"] <= 1)
        self.assertEqual(row["values"][row["low_combo"]], row["low"])

  def test_results_are_reproducible(self):
    self.assertEqual(training.type_table(WORLD, 6), training.type_table(WORLD, 6))
    self.assertEqual(
      training.measure(WORLD, "elite", "ninja", None, 2), training.measure(WORLD, "elite", "ninja", None, 2)
    )

  def test_combos_follow_the_size(self):
    n = len(WORLD["season"]["types"])
    self.assertEqual(len(training.combos(WORLD, "monster")), n)  # 1 人: 型の数だけ
    self.assertEqual(training.combos(WORLD, "elite"), list(WORLD["season"]["types"]))  # 大物・主も 1 人（#726）
    self.assertEqual(training.combos(WORLD, "boss"), list(WORLD["season"]["types"]))
    world = copy.deepcopy(WORLD)
    world["season"]["combat"]["standards"]["elite"]["size"] = 2
    self.assertEqual(len(training.combos(world, "elite")), n * (n + 1) // 2)  # 2 人なら、重なりを許す 2 つの組み合わせ
    self.assertIn("monk+monk", training.combos(world, "elite"))

  def test_every_kind_fights_about_the_same_number_of_times(self):
    """戦う回数は、全組み合わせ合わせて standard_fights 戦（組み合わせごとに割って切り上げ）。"""
    fights = WORLD["season"]["combat"]["standard_fights"]
    for kind in W.ENEMY_KINDS:
      total = training.per_combo(WORLD, kind) * len(training.combos(WORLD, kind))
      self.assertTrue(fights <= total < fights + len(training.combos(WORLD, kind)), kind)

  def test_measures(self):
    """残り HP は 0〜1 の割合、勝つ割合は勝った回数の割合。弱い敵には勝ち、強い敵には負ける。"""
    weak = {k: 1 for k in training.B.STATS}
    strong = {k: 400 for k in training.B.STATS}
    hero = [WORLD["season"]["types"]["commander"]["stats"]]
    self.assertEqual(training.trial(WORLD, "elite", hero * 2, [weak], 4, "s"), 1.0)
    self.assertEqual(training.trial(WORLD, "elite", hero * 2, [strong], 4, "s"), 0.0)
    self.assertGreater(training.trial(WORLD, "monster", hero, [weak], 4, "s"), 0.9)
    self.assertEqual(training.trial(WORLD, "monster", hero, [strong], 4, "s"), 0.0)

  def test_every_foe_weighs_the_same(self):
    """敵ごとに平均してから、敵どうし同じ重みでならす（3 回を 2 体に分けても、多く戦った敵に寄らない）。"""
    weak = {k: 1 for k in training.B.STATS}
    strong = {k: 400 for k in training.B.STATS}
    hero = [WORLD["season"]["types"]["commander"]["stats"]]
    self.assertEqual(training.trial(WORLD, "elite", hero * 2, [weak, strong], 3, "s"), 0.5)
    # 敵の数より少なければ、間をあけて選ぶ（先頭の 2 体に寄らない）
    self.assertEqual(training.trial(WORLD, "elite", hero * 2, [weak, weak, strong, strong], 2, "s"), 0.5)

  def test_foes_fall_back_to_samples(self):
    """物の怪は、その型の実際の物の怪。1 体もいなければ、大物・主と同じく見本 SAMPLES 体。"""
    monks = [m for m in WORLD["monsters"].values() if m["type"] == "monk"]
    self.assertEqual(len(training.foes(WORLD, "monster", "monk", 160)), len(monks))
    world = dict(WORLD, monsters={k: m for k, m in WORLD["monsters"].items() if m["type"] != "monk"})
    self.assertEqual(len(training.foes(world, "monster", "monk", 160)), training.SAMPLES)
    self.assertEqual(len(training.foes(WORLD, "boss", "monk", 550)), training.SAMPLES)

  def test_score_follows_the_kind(self):
    """物の怪は全体の平均と target、大物・主はいちばん勝てる組の値の平均と best で比べる。"""
    table = {"a": {"mean": 0.2, "high": 0.6}, "b": {"mean": 0.4, "high": 0.4}}
    self.assertAlmostEqual(training.score(WORLD, "monster", table), 0.3)
    self.assertAlmostEqual(training.score(WORLD, "elite", table), 0.5)
    self.assertEqual(training.goal(WORLD, "monster"), training.standard(WORLD, "monster")["target"])
    self.assertEqual(training.goal(WORLD, "boss"), training.standard(WORLD, "boss")["best"])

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

  def test_training_cache_key_ignores_type_names(self):
    world = copy.deepcopy(WORLD)
    world["season"]["types"]["monk"]["monster_name"] = "礫打ち"  # 名前は戦いに効かないので、測り直さない
    world["season"]["types"]["monk"]["name"] = "山伏"
    self.assertEqual(training.cache_key(world), training.cache_key(WORLD))
    world["season"]["types"]["monk"]["stats"]["spi"] += 1
    self.assertNotEqual(training.cache_key(world), training.cache_key(WORLD))

  def test_calibrate_stays_within_the_key_rule(self):
    """大物・主の合計を探すときは、要の下限・それ以外の上限で配りきれる合計（大物 2×250＋6×115）より大きくしない。"""
    seen = []

    def table(world, kind, n, total=None, mapper=None):
      seen.append(total)
      return {"general": {"mean": 0.5}}

    with mock.patch.object(training, "enemy_table", table), mock.patch.object(training, "score", return_value=1.0):
      training.calibrate(WORLD, "elite", 1, steps=6)
    std = training.standard(WORLD, "elite")
    self.assertLessEqual(max(seen), 2 * std["stat_max"] + 6 * std["other_max"])


@unittest.skipUnless(os.environ.get("CRYEPIS_SLOW_TESTS"), "遅いテスト。CRYEPIS_SLOW_TESTS=1 で動かす")
class BalanceTest(unittest.TestCase):
  """強さの調整そのもの（実際に戦わせて、敵の強さ・型の手強さ・calibrate の結果を見る）。係数を変えたら変わるので、
  ふだんの CI では動かさない。調整するときに、battle_sim と合わせて CRYEPIS_SLOW_TESTS=1 で動かす。"""

  def test_enemies_meet_their_standard(self):
    """物の怪・大物・主の能力の合計は種類ごとに一律。物の怪は、全部の型・全部の組み合わせの平均が目安（target）に近い。
    大物は、いちばん勝てる型の勝つ割合の平均が目安（best）の 2/3〜1.5 倍に入る（合計 700 なら、650 や 800 へのずれで外れる幅。#738）。
    主は、勝つ割合が小さく揺れが大きいので、強さは確かめない。
    型ごとの手強さは揃えない（配分から自然に出る）。"""
    for kind in W.ENEMY_KINDS:
      n = {"monster": 60, "elite": 200, "boss": 12}[kind]
      table = training.enemy_table(WORLD, kind, n)
      if kind == "monster":
        self.assertAlmostEqual(training.score(WORLD, kind, table), training.goal(WORLD, kind), delta=0.05)
      elif kind == "elite":
        ratio = training.score(WORLD, kind, table) / training.goal(WORLD, kind)
        self.assertGreater(ratio, 2 / 3)
        self.assertLess(ratio, 1.5)
      self.assertEqual({row["total"] for row in table.values()}, {training.standard(WORLD, kind)["total"]})

  def test_types_differ_in_strength(self):
    """合計が同じでも、大物の型によって手強さが違う（古老（名将）は手強く、呪詛（軍師）はやさしい）。
    勝つ割合は合計で大きく変わるので、差ではなく比で確かめる（呪詛に勝つ割合は、古老の 1.5 倍より大きい。#738・#842）。"""
    commander = training.measure(WORLD, "elite", "commander", None, 200)
    strategist = training.measure(WORLD, "elite", "strategist", None, 200)
    self.assertGreater(sum(strategist.values()), 1.5 * sum(commander.values()))

  def test_calibrate_finds_one_total_for_every_type(self):
    result = training.calibrate(WORLD, "monster", 10, steps=8)
    self.assertAlmostEqual(result["total"], training.standard(WORLD, "monster")["total"], delta=25)
    self.assertEqual({row["total"] for row in result["table"].values()}, {result["total"]})
    self.assertEqual(result["mean"], training.overall(result["table"]))


class BattleSimTest(unittest.TestCase):
  def test_type_table(self):
    code, out = run("-n", "2")
    self.assertEqual(code, 0)
    self.assertIn("型＼相手", out)
    self.assertEqual(len(out.strip().splitlines()), 2 + len(WORLD["season"]["types"]))

  def test_enemy(self):
    code, out = run("--enemy", "elite", "-n", "1")
    self.assertEqual(code, 0)
    self.assertIn(
      f"大物に 1 人で挑んだときの勝つ割合（もののふの型 {len(WORLD['season']['types'])} 通り。各 1 戦。"
      f"目安はいちばん勝てる型の、平均 {training.goal(WORLD, 'elite'):.0%}）。"
      f"能力の合計 {training.standard(WORLD, 'elite')['total']}（一律）",
      out,
    )
    self.assertIn("もののふ＼型", out)
    self.assertIn("\n僧兵\t", out)
    code, out = run("--enemy", "monster", "-n", "1")
    self.assertIn("物の怪に 1 人で挑んだときのもののふの残り生命", out)

  def test_calibrate(self):
    real = training.calibrate
    with mock.patch.object(training, "calibrate", lambda w, k, n, mapper=None: real(w, k, n, steps=1, mapper=mapper)):
      code, out = run("--calibrate", "boss", "-n", "1")
    self.assertEqual(code, 0)
    self.assertIn("一律の能力の合計", out)
    self.assertIn(f"（今 {training.standard(WORLD, 'boss')['total']}）", out)
    self.assertIn("いちばん勝てる型の、平均 ", out)
    self.assertIn("（最高の平均）", out)
    _, out = run("--enemy", "monster", "-n", "1")
    self.assertIn(f"目安は全体の平均 {training.goal(WORLD, 'monster'):.0%}", out)

  def test_parallel_jobs_give_the_same_table(self):
    _, one = run("--enemy", "monster", "-n", "2")
    _, two = run("--enemy", "monster", "-n", "2", "-j", "2")
    self.assertEqual(one, two)

  def test_stats(self):
    code, out = run("--stats", "40,60,70,50,60,40,40,40", "-n", "2")
    self.assertEqual(code, 0)
    self.assertIn("最大 HP 959", out)
    self.assertEqual(out.count("対 "), len(WORLD["season"]["types"]))
    with self.assertRaises(SystemExit):
      run("--stats", "1,2,3")

  def test_skills(self):
    people = S.skill_power.base_subjects(WORLD, S.store.load_roster(WORLD)[:1])
    with mock.patch.object(S.skill_power, "base_subjects", return_value=people):
      code, out = run("--skills", "-n", "1")
    self.assertEqual(code, 0)
    self.assertIn("名簿の 1 人（もとの能力）に 1 つずつ付けたとき", out)
    for x in S.skill_power.skills(WORLD).values():
      self.assertIn(f"\n{x['name']}\t", out)

  def test_bad_arguments(self):
    for argv in (("-n", "0"), ("-j", "0"), ("--calibrate", "dragon"), ("--enemy", "boss", "--calibrate", "boss")):
      with self.subTest(argv=argv), self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
        run(*argv)


if __name__ == "__main__":
  unittest.main()
