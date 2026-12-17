"""一騎打ちの戦闘（scripts/battle.py）のテスト。"""

import math
import random
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import battle as B  # noqa: E402
import world as W  # noqa: E402

TYPES = {t["name"]: t["stats"] for t in W.load_world()["season"]["types"].values()}


class FixedRng:
  """いつも同じ値を返す乱数（一撃の振り分けを決めて試す）。"""

  def __init__(self, r: float):
    self.r = r

  def random(self) -> float:
    return self.r


def duel(a: str, b: str, seed: int) -> tuple[dict, dict, dict]:
  fa, fb = B.fighter(TYPES[a]), B.fighter(TYPES[b])
  return B.fight(fa, fb, random.Random(seed)), fa, fb


class BattleTest(unittest.TestCase):
  def test_max_hp(self):
    self.assertEqual(B.max_hp({"vit": 0}), 600)
    self.assertEqual(B.max_hp({"vit": 100}), 1198)
    self.assertEqual(B.max_hp({"vit": 50}), 899)  # 600 + 299
    self.assertEqual(B.max_hp({"vit": -200}), 1)  # 1 より下にはならない

  def test_fatigue(self):
    """疲れ: fade_start 秒までは落ちない。気力が高いほど落ち方がゆるく、下限で止まる（#580）。"""
    c = B.DEFAULT_COEF
    self.assertEqual(B.fade(0, 4, c), 1.0)
    self.assertAlmostEqual(B.fade(0, 5, c), 1 - c["fade_rate"])
    self.assertGreater(B.fade(100, 10, c), B.fade(50, 10, c))
    self.assertGreater(B.fade(0, 10, c, 0.7), B.fade(0, 10, c))  # 倍率が小さいほどゆるい
    self.assertEqual(B.fade(0, 1000, c), c["fade_min"])
    f = B.fighter(TYPES["剣豪"])
    B._refresh(f, 10, c)
    m = B.fade(TYPES["剣豪"]["spi"], 10, c)
    self.assertAlmostEqual(f["s"]["art"], TYPES["剣豪"]["art"] * m)
    self.assertEqual(
      (f["s"]["vit"], f["s"]["spi"]), (TYPES["剣豪"]["vit"], TYPES["剣豪"]["spi"])
    )  # 体力と気力は落ちない
    self.assertEqual(f["s0"], TYPES["剣豪"])
    tough = B.fighter(TYPES["剣豪"], arts={"tenacity": 0.3})
    B._refresh(tough, 10, c)
    self.assertAlmostEqual(tough["s"]["art"], TYPES["剣豪"]["art"] * B.fade(TYPES["剣豪"]["spi"], 10, c, 0.7))

  def test_attack_interval(self):
    f = B.fighter({k: 0 for k in B.STATS} | {"art": 100, "mob": 100})
    self.assertAlmostEqual(f["itv"], 2.4 - 0.519 - 0.731)
    self.assertEqual(B.fighter({k: 0 for k in B.STATS} | {"art": 500})["itv"], 0.6)  # 下限

  def test_results_are_pinned(self):
    """戦いの結果（気力版。係数や処理の順を変えたら変わる）。"""
    cases = [
      ("僧兵", "名将", 42, 0, 13.9, 220.21),
      ("侍大将", "猛将", 43, 0, 19.2, 559.585),
      ("名将", "軍師", 45, 0, 5.3, 629.9),
      ("忍び", "侍大将", 47, 1, 7.7, 896.856),
    ]
    for a, b, seed, winner, time, left in cases:
      with self.subTest(a=a, b=b):
        r, fa, fb = duel(a, b, seed)
        self.assertEqual((r["winner"], r["time"], r["timeout"]), (winner, time, False))
        self.assertAlmostEqual((fa, fb)[winner]["hp"], left, places=3)
        self.assertEqual((fa, fb)[1 - winner]["hp"], 0)
        self.assertNotIn("cm", fa)  # 戦いの途中の値は残さない

  def test_same_seed_same_result(self):
    self.assertEqual(duel("剣豪", "忍び", 7)[0], duel("剣豪", "忍び", 7)[0])

  def test_starting_hp_carries_over(self):
    weak = B.fighter(TYPES["剣豪"], hp=1)
    self.assertEqual(weak["hp"], 1)
    self.assertEqual(B.fighter(TYPES["剣豪"], hp=10**6)["hp"], weak["hp_max"])  # 最大 HP は超えない
    r = B.fight(weak, B.fighter(TYPES["剣豪"]), random.Random(0))
    self.assertEqual(r["winner"], 1)

  def test_timeout_goes_to_the_larger_share_of_hp(self):
    """どちらも倒れなければ時間切れで、残り HP の割合が多いほうの勝ち。"""
    tough = {k: 0 for k in B.STATS} | {"vit": 10**7}
    a = B.fighter(tough)
    b = B.fighter(tough, hp=a["hp_max"] / 2)
    r = B.fight(a, b, random.Random(0))
    self.assertEqual((r["winner"], r["timeout"]), (0, True))
    self.assertGreater(a["hp"] / a["hp_max"], b["hp"] / b["hp_max"])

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
    party, foe = self.party("僧兵", "猛将", "忍び"), B.fighter(B.scaled(TYPES["侍大将"], 2))
    B.fight_party(party, foe, random.Random(1))
    for f in (*party, foe):
      self.assertNotIn("cm", f)
      self.assertGreaterEqual(f["hp"], 0)

  def test_party_beats_a_weak_foe_and_loses_to_a_strong_one(self):
    wins = [
      B.fight_party(self.party("名将", "名将"), B.fighter(B.scaled(TYPES["名将"], 0.6)), random.Random(s))["win"]
      for s in range(20)
    ]
    self.assertGreaterEqual(sum(wins), 19)  # 弱い相手に 2 人なら、ほぼ勝つ
    strong = B.fighter(B.scaled(TYPES["名将"], 4))
    r = B.fight_party(self.party("名将", "名将"), strong, random.Random(0))
    self.assertEqual((r["win"], r["down"]), (False, 2))

  def test_foe_hp_is_multiplied(self):
    foe = B.fighter(TYPES["名将"])
    top = foe["hp_max"]
    B.fight_party(self.party("名将", "名将"), foe, random.Random(0))
    self.assertAlmostEqual(foe["hp_max"], top * B.DEFAULT_COEF["foe_hp"])

  def test_party_timeout_means_the_foe_escapes(self):
    tough = {k: 0 for k in B.STATS} | {"vit": 10**7}
    party, foe = [B.fighter(tough), B.fighter(tough)], B.fighter(tough)
    r = B.fight_party(party, foe, random.Random(0))
    self.assertEqual((r["win"], r["timeout"]), (False, True))
    self.assertAlmostEqual(r["time"], 180, delta=0.15)  # 0.1 秒刻みの和なので、端数の誤差がある

  def test_foe_attacks_only_its_target(self):
    """大物は 1 人だけを狙う。かわさない（見切・機動 0 の）大物なら、狙われていないもののふの HP は減らない。"""
    hits = []
    foe = TYPES["侍大将"] | {"sight": 0, "mob": 0}
    for seed in range(10):
      party = self.party("僧兵", "僧兵")
      r = B.fight_party(party, B.fighter(foe), random.Random(seed))
      if r["down"] == 0:
        hits.append(sum(f["hp"] < f["hp_max"] for f in party))
    self.assertTrue(hits)
    self.assertTrue(all(n == 1 for n in hits), hits)

  def test_foe_aims_at_the_sturdy(self):
    """大物の狙いは、防御 + 体力の高いもののふほど選ばれやすい（e^(taunt×(防御 + 体力)/100) の重み）。"""
    party = [B.fighter({k: 0 for k in B.STATS}), B.fighter({k: 0 for k in B.STATS} | {"guard": 100, "vit": 100})]
    rng = random.Random(0)
    picks = [B._aim(party, [0, 1], rng, B.DEFAULT_COEF) for _ in range(2000)]
    share = picks.count(1) / len(picks)
    self.assertAlmostEqual(share, math.exp(2) / (1 + math.exp(2)), delta=0.03)
    self.assertEqual(B._aim(party, [0], rng, B.DEFAULT_COEF), 0)  # 倒れた人は選ばない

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
    a, b = self.team("剣豪", "僧兵", "名将"), self.team("侍大将", "忍び")
    r = B.fight_teams(a, b, random.Random(0))
    self.assertIn(r["winner"], (0, 1))
    self.assertEqual(set(r), {"winner", "time", "timeout", "down"})
    loser = (a, b)[1 - r["winner"]]
    if not r["timeout"]:
      self.assertTrue(all(f["hp"] == 0 for f in loser))
      self.assertEqual(r["down"][1 - r["winner"]], len(loser))
    for f in (*a, *b):
      self.assertGreaterEqual(f["hp"], 0)
      self.assertNotIn("cm", f)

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
    names = ("剣豪", "僧兵", "名将", "猛将")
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
      "awe": 0.2,
      "swift": 1,
      "dazzle": 0.05,
      "breath": 0.01,
      "riposte": 0.2,
      "wall": 0.2,
      "rally": 0.1,
      "command": 0.35,
    }.items():
      self.assertGreater(self.wins({aid: v}), base, aid)
    self.assertGreater(self.wins({"tenacity": 0.3}, "剣豪", "僧兵"), self.wins({}, "剣豪", "僧兵"))

  def test_undying_survives_once(self):
    f = B.fighter(TYPES["名将"], arts={"undying": 1})
    B._hurt(f, f["hp"] + 100, random.Random(0))
    self.assertEqual(f["hp"], 1.0)
    B._hurt(f, 5, random.Random(0))
    self.assertLess(f["hp"], 0)

  def hit(self, me: dict, op: dict, r: float) -> float:
    """me が op を 1 回攻め、op が受けたダメージ（乱数は r に固定）。"""
    me["cm"] = 0.0
    before = op["hp"]
    B._strike(me, op, FixedRng(r), B.DEFAULT_COEF)
    return before - op["hp"]

  def test_swift_first_strike_is_sure(self):
    """先駆け: 近間に入ったら待たずに打ち、最初の一撃はかわされず、ガードもされない（#582）。"""
    wall = dict(TYPES["名将"], guard=1000, sight=1000)
    me, op = B.fighter(TYPES["剣豪"], arts={"swift": 1}), B.fighter(wall)
    self.assertEqual(B._first_wait(me, op, B.DEFAULT_COEF), 0.0)
    c = B.DEFAULT_COEF
    full = (c["dmg0"] + c["dmg"] * B._attack(me["s"], c)) * max(0.1, 1 - c["mel_guard"] * 1000)
    self.assertAlmostEqual(self.hit(me, op, 0.0), full)  # r = 0 でもかわされない
    self.assertEqual(self.hit(me, op, 0.0), 0)  # 2 度目からはふつう（かわされる）
    plain = B.fighter(TYPES["剣豪"])
    self.assertGreater(B._first_wait(plain, op, c), 0)
    self.assertNotIn("first", plain)

  def test_dazzle_raises_evasion(self):
    """目くらまし: 相手の一撃をかわす割合が value だけ上がる（#582）。"""
    c = B.DEFAULT_COEF
    me = B.fighter(TYPES["剣豪"])
    o = B.fighter(TYPES["名将"])["s"]
    ev = c["ev_max"] * (1 - math.exp(-(o["sight"] + c["ev_mob_w"] * o["mob"]) / c["ev_tau"]))
    ev *= math.exp(-me["s"]["art"] / c["ev_pt"])
    r = ev + 0.03  # かわされない乱数でも、目くらましがあればかわされる
    self.assertGreater(self.hit(me, B.fighter(TYPES["名将"]), r), 0)
    self.assertEqual(self.hit(me, B.fighter(TYPES["名将"], arts={"dazzle": 0.05}), r), 0)

  def test_command_makes_strikes_heavier(self):
    """采配: 一撃が (1 + value) 倍。攻撃間隔は変わらない（#582）。"""
    plain, cmd = B.fighter(TYPES["名将"]), B.fighter(TYPES["名将"], arts={"command": 0.35})
    self.assertEqual(cmd["itv"], plain["itv"])
    base = self.hit(plain, B.fighter(TYPES["剣豪"]), 0.999)
    self.assertAlmostEqual(self.hit(cmd, B.fighter(TYPES["剣豪"]), 0.999), base * 1.35)

  def test_aura_takes_the_largest_and_does_not_stack(self):
    team = B.aura([{"rally": 0.1}, {"rally": 0.2, "undying": 1}, {"command": 0.1}])
    self.assertEqual(team, {"rally": 0.2, "command": 0.1})
    f = B.fighter(TYPES["名将"], arts={"rally": 0.1}, team=team)
    self.assertAlmostEqual(f["s"]["might"], TYPES["名将"]["might"] * 1.2)

  def test_breath_heals_up_to_max(self):
    f = B.fighter(TYPES["名将"], arts={"breath": 0.005})
    f["cm"] = 0.0
    f["hp"] = f["hp_max"] - 1
    for _ in range(100):
      B._tick(f, 0.1)
    self.assertEqual(f["hp"], f["hp_max"])


if __name__ == "__main__":
  unittest.main()
