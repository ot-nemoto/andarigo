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
import battle as B  # noqa: E402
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
    self.assertEqual(len(training.combos(WORLD, "monster")), n)  # 1 人: 7 通り
    self.assertEqual(len(training.combos(WORLD, "elite")), n * (n + 1) // 2)  # 2 人: 28 通り
    self.assertEqual(len(training.combos(WORLD, "boss")), n * (n + 1) * (n + 2) // 6)  # 3 人: 84 通り
    self.assertIn("monk+monk", training.combos(WORLD, "elite"))  # 型の重なりを許す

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
    self.assertEqual(len(training.foes(WORLD, "monster", "monk", 160)), 28)
    world = dict(WORLD, monsters={k: m for k, m in WORLD["monsters"].items() if m["type"] != "monk"})
    self.assertEqual(len(training.foes(world, "monster", "monk", 160)), training.SAMPLES)
    self.assertEqual(len(training.foes(WORLD, "boss", "monk", 550)), training.SAMPLES)

  def test_enemies_meet_their_standard(self):
    """物の怪・大物・主の能力の合計は種類ごとに一律。物の怪は、全部の型・全部の組み合わせの平均が目安（target）に近い。
    大物の合計は変えず、1 体ごとの deal で目安（best）に合わせる（test_every_party_foe_is_near_its_best）。
    型ごとの手強さは揃えない（配分から自然に出る）。"""
    for kind in W.ENEMY_KINDS:
      n = {"monster": 60, "elite": 30, "boss": 12}[kind]
      table = training.enemy_table(WORLD, kind, n)
      if kind == "monster":
        self.assertAlmostEqual(training.score(WORLD, kind, table), training.goal(WORLD, kind), delta=0.05)
      elif kind == "elite":  # 見本の値は参考。大きくずれていないことだけ確かめる（主は #586 で強さを合わせていない）
        self.assertTrue(0.3 <= training.score(WORLD, kind, table) <= 0.7, kind)
      self.assertEqual({row["total"] for row in table.values()}, {training.standard(WORLD, kind)["total"]})

  def test_every_party_foe_is_near_its_best(self):
    """実際の大物は 1 体ごとに、いちばん勝てる組の勝つ割合が目安（best）に近い（monsters.json の deal で選んだ配り方。
    ここでは回数を減らして測るので、幅は広め）。主は #586 で合計を 920 に戻したとき、強さは合わせず、合計と型の決まりだけ
    確かめた（test_party_foes_fit_their_type）。"""
    for kind, group in (("elite", "elites"),):
      best = training.standard(WORLD, kind)["best"]
      for foe in WORLD[group].values():
        values = training.foe_values(WORLD, kind, foe, 200)
        self.assertEqual(len(values), len(training.combos(WORLD, kind)))
        self.assertAlmostEqual(max(values.values()), best, delta=0.12, msg=foe["id"])

  def test_party_foes_fit_their_type(self):
    """大物・主の能力は、合計が種類ごとに一律（730・920）で、その型が当てはまる（要の能力が上位 2 つ）。"""
    for kind, group in (("elite", "elites"), ("boss", "bosses")):
      for foe in WORLD[group].values():
        self.assertEqual(sum(foe["stats"][k] for k in B.STATS), training.standard(WORLD, kind)["total"], foe["id"])
        self.assertIn(foe["type"], W.types_of(WORLD["season"], foe["stats"]), foe["id"])

  def test_pick_deal_takes_the_first_deal_near_the_best(self):
    foe = next(iter(WORLD["elites"].values()))
    with mock.patch.object(training, "BEST_TOLERANCE", 0.5), mock.patch.object(training, "SCREEN_TRIALS", 1):
      r = training.pick_deal(WORLD, "elite", foe, 1, start=3)
    self.assertEqual(r["deal"], 3)  # 目安の幅が広ければ、試した最初の種
    self.assertEqual(r["stats"], W.foe_stats(WORLD["season"], foe["type"], 730, W.deal_seed("elite", foe["id"], 3), "elite"))
    # best は、いちばん勝てる組を別の乱数で測り直した値（mean より低いこともある）
    self.assertTrue(0 <= r["mean"] <= 1 and 0 <= r["best"] <= 1)
    world = W.load_world()
    world["season"]["combat"]["standards"]["elite"]["best"] = 5  # 届かない目安
    with (
      mock.patch.object(training, "DEAL_SEARCH", 2),
      mock.patch.object(training, "SCREEN_TRIALS", 1),
      self.assertRaisesRegex(ValueError, foe["id"]),
    ):
      training.pick_deal(world, "elite", foe, 1)

  def test_types_differ_in_strength(self):
    """合計が同じでも、大物の型によって手強さが違う（古老（名将）は手強く、呪詛（軍師）はやさしい）。"""
    commander = training.measure(WORLD, "elite", "commander", None, 20)
    strategist = training.measure(WORLD, "elite", "strategist", None, 20)
    self.assertLess(sum(commander.values()) + 0.1 * len(commander), sum(strategist.values()))

  def test_score_follows_the_kind(self):
    """物の怪は全体の平均と target、大物・主はいちばん勝てる組の値の平均と best で比べる。"""
    table = {"a": {"mean": 0.2, "high": 0.6}, "b": {"mean": 0.4, "high": 0.4}}
    self.assertAlmostEqual(training.score(WORLD, "monster", table), 0.3)
    self.assertAlmostEqual(training.score(WORLD, "elite", table), 0.5)
    self.assertEqual(training.goal(WORLD, "monster"), 0.8)
    self.assertEqual(training.goal(WORLD, "boss"), 0.5)

  def test_calibrate_finds_one_total_for_every_type(self):
    result = training.calibrate(WORLD, "monster", 10, steps=8)
    self.assertAlmostEqual(result["total"], training.standard(WORLD, "monster")["total"], delta=25)
    self.assertEqual({row["total"] for row in result["table"].values()}, {result["total"]})
    self.assertEqual(result["mean"], training.overall(result["table"]))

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

  def test_enemy(self):
    code, out = run("--enemy", "elite", "-n", "1")
    self.assertEqual(code, 0)
    self.assertIn(
      "大物に 2 人で挑んだときの勝つ割合（型の組み合わせ 28 通り。各 1 戦。目安はいちばん勝てる組の、型の平均 50%）。"
      f"能力の合計 {training.standard(WORLD, 'elite')['total']}（一律）",
      out,
    )
    self.assertIn("組み合わせ＼型", out)
    self.assertIn("僧兵+僧兵\t", out)
    code, out = run("--enemy", "monster", "-n", "1")
    self.assertIn("物の怪に 1 人で挑んだときのもののふの残り生命", out)

  def test_calibrate(self):
    real = training.calibrate
    with mock.patch.object(training, "calibrate", lambda w, k, n, mapper=None: real(w, k, n, steps=1, mapper=mapper)):
      code, out = run("--calibrate", "boss", "-n", "1")
    self.assertEqual(code, 0)
    self.assertIn("一律の能力の合計", out)
    self.assertIn(f"（今 {training.standard(WORLD, 'boss')['total']}）", out)
    self.assertIn("いちばん勝てる組の、型の平均 ", out)
    self.assertIn("（最高の平均）", out)
    _, out = run("--enemy", "monster", "-n", "1")
    self.assertIn("目安は全体の平均 80%", out)

  def test_deal(self):
    found = {"deal": 4, "stats": {}, "best": 0.5, "best_combo": "ninja+ninja+ninja", "mean": 0.2}
    with mock.patch.object(training, "pick_deal", return_value=found):
      code, out = run("--deal", "boss", "-n", "1")
    self.assertEqual(code, 0)
    self.assertIn("いちばん勝てる組の勝つ割合が 50%±5% になる deal を探す", out)
    foe = WORLD["bosses"]["den_lord"]
    self.assertIn(f"den_lord\t酒呑童子\t4（{foe['deal']}）\t50.0%（忍び+忍び+忍び）\t20.0%", out)
    with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
      run("--deal", "monster")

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

  def test_bad_arguments(self):
    for argv in (("-n", "0"), ("-j", "0"), ("--calibrate", "dragon"), ("--enemy", "boss", "--calibrate", "boss")):
      with self.subTest(argv=argv), self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
        run(*argv)


if __name__ == "__main__":
  unittest.main()
