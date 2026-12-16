"""一騎打ちの戦闘（scripts/battle.py）のテスト。"""

import random
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import battle as B  # noqa: E402
import world as W  # noqa: E402

TYPES = {t["name"]: t["stats"] for t in W.load_world()["season"]["types"].values()}


def duel(a: str, b: str, seed: int) -> tuple[dict, dict, dict]:
  fa, fb = B.fighter(TYPES[a]), B.fighter(TYPES[b])
  return B.fight(fa, fb, random.Random(seed)), fa, fb


class BattleTest(unittest.TestCase):
  def test_max_hp(self):
    self.assertEqual(B.max_hp({"vit": 0}), 400)
    self.assertEqual(B.max_hp({"vit": 100}), 1024)
    self.assertEqual(B.max_hp({"vit": 50}), 712)  # 400 + 312
    self.assertEqual(B.max_hp({"vit": -100}), 1)  # 1 より下にはならない

  def test_archers_shoot_from_afar(self):
    self.assertTrue(B.is_ranged({"bow": 80}))
    self.assertFalse(B.is_ranged({"bow": 79.9}))
    self.assertTrue(B.fighter(TYPES["弓取り"])["ranged"])
    self.assertFalse(B.fighter(TYPES["弓取り"], ranged=False)["ranged"])  # 明示すれば能力によらない

  def test_attack_interval(self):
    f = B.fighter({k: 0 for k in B.STATS} | {"art": 100, "mob": 100})
    self.assertAlmostEqual(f["itv"], 1.8 - 0.49 - 0.41)
    self.assertEqual(B.fighter({k: 0 for k in B.STATS} | {"art": 300})["itv"], 0.6)  # 下限

  def test_results_are_pinned(self):
    """参照実装（軍師調整版）と同じ結果になることを確かめた戦いの結果（係数や処理の順を変えたら変わる）。"""
    cases = [
      ("弓取り", "名将", 42, 0, 12.8, 324.323),
      ("侍大将", "猛将", 43, 0, 8.9, 378.651),
      ("名将", "軍師", 45, 1, 6.1, 347.7),
      ("忍び", "侍大将", 47, 1, 5.3, 718.716),
    ]
    for a, b, seed, winner, time, left in cases:
      with self.subTest(a=a, b=b):
        r, fa, fb = duel(a, b, seed)
        self.assertEqual((r["winner"], r["time"], r["timeout"]), (winner, time, False))
        self.assertAlmostEqual((fa, fb)[winner]["hp"], left, places=3)
        self.assertEqual((fa, fb)[1 - winner]["hp"], 0)
        self.assertNotIn("cb", fa)  # 戦いの途中の値は残さない

  def test_same_seed_same_result(self):
    self.assertEqual(duel("剣豪", "忍び", 7)[0], duel("剣豪", "忍び", 7)[0])

  def test_starting_hp_carries_over(self):
    weak = B.fighter(TYPES["剣豪"], hp=1)
    self.assertEqual(weak["hp"], 1)
    self.assertEqual(B.fighter(TYPES["剣豪"], hp=10**6)["hp"], weak["hp_max"])  # 最大 HP は超えない
    r = B.fight(weak, B.fighter(TYPES["剣豪"]), random.Random(0))
    self.assertEqual(r["winner"], 1)

  def test_timeout_goes_to_the_larger_share_of_hp(self):
    """どちらも攻撃できなければ時間切れで、残り HP の割合が多いほうの勝ち。"""
    zero = {k: 0 for k in B.STATS}
    a, b = B.fighter(zero, ranged=True, hp=300), B.fighter(zero, ranged=True, hp=200)
    r = B.fight(a, b, random.Random(0))
    self.assertEqual((r["winner"], r["timeout"]), (0, True))
    self.assertEqual((a["hp"], b["hp"]), (300, 200))

  def test_scaled(self):
    s = B.scaled(TYPES["軍師"], 0.5)
    self.assertEqual(s["wit"], TYPES["軍師"]["wit"] / 2)
    self.assertEqual(set(s), set(B.STATS))

  def party(self, *names: str) -> list[dict]:
    return [B.fighter(TYPES[n]) for n in names]

  def test_party_fight_is_reproducible(self):
    def once() -> tuple:
      party, foe = self.party("剣豪", "軍師"), B.fighter(B.scaled(TYPES["名将"], 1.5))
      r = B.fight_party(party, foe, random.Random(3))
      return r, [f["hp"] for f in party], foe["hp"]

    first = once()
    self.assertEqual(first, once())
    r, hps, foe_hp = first
    self.assertEqual(r["down"], sum(hp <= 0 for hp in hps))
    self.assertTrue(foe_hp == 0 if r["win"] else all(hp == 0 for hp in hps) or r["timeout"])

  def test_party_fight_cleans_up(self):
    party, foe = self.party("弓取り", "猛将", "忍び"), B.fighter(B.scaled(TYPES["侍大将"], 2))
    B.fight_party(party, foe, random.Random(1))
    for f in (*party, foe):
      self.assertFalse({"cb", "cm", "near", "approach"} & set(f))
      self.assertGreaterEqual(f["hp"], 0)

  def test_party_beats_a_weak_foe_and_loses_to_a_strong_one(self):
    wins = [
      B.fight_party(self.party("名将", "名将"), B.fighter(TYPES["名将"]), random.Random(s))["win"] for s in range(20)
    ]
    self.assertGreaterEqual(sum(wins), 19)  # 同じ強さの相手に 2 人なら、ほぼ勝つ
    strong = B.fighter(B.scaled(TYPES["名将"], 4))
    r = B.fight_party(self.party("名将", "名将"), strong, random.Random(0))
    self.assertEqual((r["win"], r["down"]), (False, 2))

  def test_party_timeout_means_the_foe_escapes(self):
    zero = {k: 0 for k in B.STATS}
    party, foe = [B.fighter(zero, ranged=True), B.fighter(zero, ranged=True)], B.fighter(zero, ranged=True)
    r = B.fight_party(party, foe, random.Random(0))
    self.assertEqual((r["win"], r["timeout"]), (False, True))
    self.assertAlmostEqual(r["time"], 180, delta=0.15)  # 0.1 秒刻みの和なので、端数の誤差がある

  def test_foe_attacks_only_its_target(self):
    """大物は 1 人だけを狙う。狙われていない射手は、遠間から射続けられる（HP は減らない）。"""
    hits = []
    for seed in range(10):
      party = self.party("弓取り", "弓取り")
      r = B.fight_party(party, B.fighter(TYPES["侍大将"]), random.Random(seed))
      if r["down"] == 0:
        hits.append(sum(f["hp"] < f["hp_max"] for f in party))
    self.assertTrue(hits)
    self.assertTrue(all(n == 1 for n in hits), hits)

  def test_win_rates_are_balanced(self):
    """型どうしの勝率の平均は、どの型も 40〜60%（軍師調整版の表は 48〜52%）。"""
    names = list(TYPES)
    for a in names:
      wins = 0
      for b in names:
        for seed in range(40):
          fa, fb = B.fighter(TYPES[a]), B.fighter(TYPES[b])
          rng = random.Random(f"{a}-{b}-{seed}")
          if seed % 2:
            wins += B.fight(fb, fa, rng)["winner"] == 1
          else:
            wins += B.fight(fa, fb, rng)["winner"] == 0
      self.assertTrue(0.4 <= wins / (40 * len(names)) <= 0.6, (a, wins))


class TeamTest(unittest.TestCase):
  """団体戦の同時戦（fight_teams。#560）。"""

  def team(self, *names: str) -> list[dict]:
    return [B.fighter(TYPES[n]) for n in names]

  def test_result_shape_and_hp(self):
    a, b = self.team("剣豪", "弓取り", "名将"), self.team("侍大将", "忍び")
    r = B.fight_teams(a, b, random.Random(0))
    self.assertIn(r["winner"], (0, 1))
    self.assertEqual(set(r), {"winner", "time", "timeout", "down"})
    loser = (a, b)[1 - r["winner"]]
    if not r["timeout"]:
      self.assertTrue(all(f["hp"] == 0 for f in loser))
      self.assertEqual(r["down"][1 - r["winner"]], len(loser))
    for f in (*a, *b):
      self.assertGreaterEqual(f["hp"], 0)
      self.assertFalse({"cb", "cm"} & set(f))

  def test_same_seed_same_result(self):
    def run():
      return B.fight_teams(self.team("剣豪", "猛将"), self.team("軍師", "忍び"), random.Random(5))

    self.assertEqual(run(), run())

  def test_bigger_team_wins_more(self):
    wins = sum(
      B.fight_teams(self.team("名将", "名将", "名将"), self.team("名将"), random.Random(s))["winner"] == 0
      for s in range(20)
    )
    self.assertGreaterEqual(wins, 18)

  def test_mirror_match_is_fair(self):
    """同じ組どうしなら、先に並べた組が勝ちやすくはならない（動く順を毎回入れ替える）。"""
    names = ("剣豪", "弓取り", "名将", "猛将")
    wins = sum(B.fight_teams(self.team(*names), self.team(*names), random.Random(s))["winner"] == 0 for s in range(200))
    self.assertTrue(70 <= wins <= 130, wins)


class ArtTest(unittest.TestCase):
  """戦法の効き方（#566 の技。#574 で戦法に）。"""

  def test_combine_adds_and_caps(self):
    """同じ効き方は足し合わせ、ART_CAPS で止める（#574）。"""
    self.assertEqual(B.combine([]), {})
    got = B.combine([("wall", 0.15), ("wall", 0.1), ("awe", 0.1)])
    self.assertAlmostEqual(got["wall"], 0.25)
    self.assertEqual(got["awe"], 0.1)
    self.assertEqual(B.combine([("dazzle", 0.2)] * 3), {"dazzle": B.ART_CAPS["dazzle"]})
    self.assertEqual(set(B.ART_CAPS), set(B.ARTS))

  def test_no_arts_changes_nothing(self):
    """技がなければ、arts は空で、不屈も残らない。"""
    plain = B.fighter(TYPES["剣豪"])
    self.assertEqual((plain["arts"], plain["guts"]), ({}, 0))

  def wins(self, arts: dict, me: str = "名将", op: str = "名将", n: int = 300) -> int:
    win = 0
    for s in range(n):
      fa, fb = B.fighter(TYPES[me], arts=arts), B.fighter(TYPES[op])
      if s % 2:
        win += B.fight(fa, fb, random.Random(s))["winner"] == 0
      else:
        win += B.fight(fb, fa, random.Random(s))["winner"] == 1
    return win

  def test_each_art_helps(self):
    base = self.wins({})
    for aid, v in {
      "undying": 0.5,
      "awe": 0.15,
      "dazzle": 0.1,
      "breath": 0.01,
      "riposte": 0.5,
      "wall": 0.15,
      "rally": 0.1,
    }.items():
      self.assertGreater(self.wins({aid: v}), base, aid)
    self.assertGreater(self.wins({"rapid": 0.3}, "弓取り", "侍大将"), self.wins({}, "弓取り", "侍大将"))

  def test_undying_survives_once(self):
    f = B.fighter(TYPES["名将"], arts={"undying": 1})
    B._hurt(f, f["hp"] + 100, random.Random(0))
    self.assertEqual(f["hp"], 1.0)
    B._hurt(f, 5, random.Random(0))
    self.assertLess(f["hp"], 0)

  def test_swift_and_command(self):
    me, op = B.fighter(TYPES["名将"], arts={"swift": 1}), B.fighter(TYPES["名将"])
    self.assertEqual(B._first_wait(me, op, B.DEFAULT_COEF), 0.0)
    cmd = B.fighter(TYPES["名将"], arts={"command": 0.1})
    self.assertAlmostEqual(cmd["itv"], op["itv"] * 0.9)
    self.assertAlmostEqual(
      B._first_wait(cmd, op, B.DEFAULT_COEF) * 2 / cmd["itv"], B._first_wait(op, op, B.DEFAULT_COEF) / op["itv"]
    )

  def test_aura_takes_the_largest_and_does_not_stack(self):
    team = B.aura([{"rally": 0.1}, {"rally": 0.2, "undying": 1}, {"command": 0.1}])
    self.assertEqual(team, {"rally": 0.2, "command": 0.1})
    f = B.fighter(TYPES["名将"], arts={"rally": 0.1}, team=team)
    self.assertAlmostEqual(f["s"]["might"], TYPES["名将"]["might"] * 1.2)

  def test_breath_heals_up_to_max(self):
    f = B.fighter(TYPES["名将"], arts={"breath": 0.005})
    f["cb"] = f["cm"] = 0.0
    f["hp"] = f["hp_max"] - 1
    for _ in range(100):
      B._tick(f, 0.1)
    self.assertEqual(f["hp"], f["hp_max"])


if __name__ == "__main__":
  unittest.main()
