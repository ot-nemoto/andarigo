"""一騎打ちの戦闘（scripts/battle.py）のテスト。実際に戦わせて勝率を見るテスト（BalanceTest）は、遅いテスト（CRYEPIS_SLOW_TESTS=1）。"""

import math
import os
import random
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import battle as B  # noqa: E402

orig_weaken = B._weaken
import world as W  # noqa: E402

WORLD = W.load_world()
TYPES = {t["name"]: t["stats"] for t in WORLD["season"]["types"].values()}


class FixedRng:
  """いつも同じ値を返す乱数（一撃の振り分けを決めて試す）。"""

  def __init__(self, r: float):
    self.r = r

  def random(self) -> float:
    return self.r


class SeqRng:
  """決めた順に値を返す乱数（尽きたら最後の値を返し続ける）。"""

  def __init__(self, *rs: float):
    self.rs = list(rs)

  def random(self) -> float:
    return self.rs.pop(0) if len(self.rs) > 1 else self.rs[0]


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
    tough = B.fighter(TYPES["剣豪"], arts={"nectar": 0.006})  # 甘露: (15 + 40)÷2 × 0.6% = 16.5% ゆるい
    B._refresh(tough, 10, c)
    self.assertAlmostEqual(tough["s"]["art"], TYPES["剣豪"]["art"] * B.fade(TYPES["剣豪"]["spi"], 10, c, 0.835))

  def test_attack_interval(self):
    f = B.fighter({k: 0 for k in B.STATS} | {"art": 100, "mob": 100})
    self.assertAlmostEqual(f["itv"], 2.4 - 0.519 - 0.731)
    self.assertEqual(B.fighter({k: 0 for k in B.STATS} | {"art": 500})["itv"], 0.6)  # 下限

  def test_guard_floor(self):
    """防御の軽減は guard_min 倍で止まる（#772）。硬い相手にも、一撃の 3 割は通る。"""
    c = B.DEFAULT_COEF | {"ev_max": 1e-9, "gd_max": 1e-9, "crit": 1e-9}  # かわされず、ガードされず、会心もない
    me = B.fighter({k: 50 for k in B.STATS}, coef=c)
    for guard, rate in ((100, 1 - c["mel_guard"] * 100), (500, 0.3)):
      op = B.fighter({k: 50 for k in B.STATS} | {"guard": guard}, coef=c)
      me["cm"] = 0.0
      B._strike(me, op, random.Random(1), c)
      self.assertAlmostEqual(op["hp_max"] - op["hp"], (c["dmg0"] + c["dmg"] * 50) * rate, places=3)

  def test_results_are_pinned(self):
    """戦いの結果（気力版。係数や処理の順を変えたら変わる）。"""
    cases = [
      ("僧兵", "名将", 42, 1, 11.4, 611.757),
      ("侍大将", "猛将", 43, 0, 27.8, 78.226),
      ("名将", "軍師", 45, 0, 11.1, 402.175),
      ("忍び", "侍大将", 47, 1, 9.4, 722.627),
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
    """大物は 1 人だけを狙う。かわさない（見切・機動 0 の）大物なら、狙われていないもののふの HP は減らない
    （引き直さないようにして試す）。"""
    hits = []
    foe = TYPES["侍大将"] | {"sight": 0, "mob": 0}
    once = B.DEFAULT_COEF | {"retarget": 1e9}
    for seed in range(10):
      party = self.party("僧兵", "僧兵")
      r = B.fight_party(party, B.fighter(foe, coef=once), random.Random(seed), once)
      if r["down"] == 0:
        hits.append(sum(f["hp"] < f["hp_max"] for f in party))
    self.assertTrue(hits)
    self.assertTrue(all(n == 1 for n in hits), hits)

  def test_foe_aims_by_taunt(self):
    """大物の狙いは e^(taunt×(防御 + 体力)/100) の重みの抽選。taunt 2（今の値。#681）なら盾が狙われやすく、0 ならランダム。"""
    party = [B.fighter({k: 0 for k in B.STATS}), B.fighter({k: 0 for k in B.STATS} | {"guard": 100, "vit": 100})]
    rng = random.Random(0)
    self.assertEqual(B.DEFAULT_COEF["taunt"], 2)
    picks = [B._aim(party, [0, 1], rng, B.DEFAULT_COEF) for _ in range(2000)]
    self.assertAlmostEqual(picks.count(1) / len(picks), math.exp(4) / (1 + math.exp(4)), delta=0.03)
    even = B.DEFAULT_COEF | {"taunt": 0.0}
    picks = [B._aim(party, [0, 1], rng, even) for _ in range(2000)]
    self.assertAlmostEqual(picks.count(1) / len(picks), 0.5, delta=0.03)
    self.assertEqual(B._aim(party, [0], rng, B.DEFAULT_COEF), 0)  # 倒れた人は選ばない

  def test_foe_retargets_every_few_seconds(self):
    """大物は retarget 秒（3 秒。#693）ごとに狙いを引き直す。引き直す時に、くじを引く。"""
    self.assertEqual(B.DEFAULT_COEF["retarget"], 3)
    calls = []
    real = B._aim

    def spy(party, left, rng, c):
      calls.append(len(left))
      return real(party, left, rng, c)

    foe = TYPES["侍大将"] | {"sight": 0, "mob": 0}
    with mock.patch.object(B, "_aim", side_effect=spy):
      r = B.fight_party(self.party("僧兵", "僧兵"), B.fighter(foe), random.Random(0))
    self.assertEqual(r["down"], 0)  # 倒れずに終わった戦いなら、引いた回数は 1 + 3 秒ごとの回数
    due = 1 + int((r["time"] - 1e-9) // 3)
    self.assertIn(len(calls), (due, due + 1))  # 大物がちょうど 3 秒の倍数で倒れると、その時の分も引く


# 戦法の効き方 → 元の型
ART_OWNER = {
  "undying": "猛将",
  "charge": "猛将",
  "rally": "僧兵",  # 調息を作り直した（#683）
  "parry": "侍大将",
  "afterimage": "忍び",
  "hex": "軍師",  # 看破を作り直した（#683）
  "combo": "剣豪",
  "wall": "名将",
  "barrier": "名将",
  "nectar": "猛将",
  "cover": "侍大将",
  "guile": "兵法者",
  "bind": "軍師",
  "aegis": "僧兵",
  "daze": "兵法者",
  "grit": "名将",
  "bleed": "剣豪",
  "swift": "忍び",
  "leech": "侍大将",
  "dread": "名将",
  "blitz": "剣豪",
  "foxfire": "軍師",
  "discern": "兵法者",
  "torrent": "猛将",
  "pursuit": "剣豪",
  "dream": "忍び",
  "twin": "剣豪",
  "mirror": "軍師",
  "grudge": "僧兵",
  "sunder": "名将",
  "ambush": "兵法者",
  "hydra": "猛将",
  "morph": "忍び",
  "quake": "猛将",
  "sixarm": "剣豪",
  "soar": "忍び",
  "evileye": "兵法者",
  "siege": "侍大将",
  "frenzy": "猛将",
  "omen": "軍師",
  "wisp": "僧兵",
  "dusk": "忍び",
  "thunder": "軍師",
  "mimic": "兵法者",
  "jolt": "剣豪",
  "shell": "名将",
  "steps": "僧兵",
  "giant": "侍大将",
  "tangle": "軍師",
  "chill": "猛将",
  "mire": "軍師",
  "laugh": "兵法者",
  "ascend": "僧兵",
  "gulp": "名将",
  "leaf": "忍び",
  "iron": "名将",
  "bob": "兵法者",
  "hook": "剣豪",
}


class ArtTest(unittest.TestCase):
  """戦法の効き方（#566 の技。#574 で戦法に。#584 で型の要の能力に合わせて作り直し）。"""

  def test_every_art_has_an_owner_type(self):
    """season.json の戦法の効き方は、どれも元の型が決まっている（BalanceTest で、その型に持たせて勝率を比べる）。"""
    self.assertEqual({t["effect"] for t in WORLD["season"]["tactics"]["list"].values()}, set(ART_OWNER))
    self.assertLessEqual(set(ART_OWNER.values()), set(TYPES))

  def test_combine_adds_and_caps(self):
    """同じ効き方は足し合わせ、ART_CAPS で止める（#574）。"""
    self.assertEqual(B.combine([]), {})
    got = B.combine([("wall", 0.008), ("wall", 0.006), ("combo", 0.003)])
    self.assertAlmostEqual(got["wall"], 0.014)
    self.assertEqual(got["combo"], 0.003)
    self.assertEqual(B.combine([("combo", 0.005)] * 3), {"combo": B.ART_CAPS["combo"]})
    self.assertEqual(set(B.ART_CAPS), set(B.ARTS))

  def test_no_arts_changes_nothing(self):
    """戦法がなければ、fx は空で、不屈も残らない。"""
    plain = B.fighter(TYPES["剣豪"])
    self.assertEqual((plain["fx"], plain["guts"]), ({}, 0))

  def test_resolve_scales_with_key_stats(self):
    """効きは持ち主の能力（元の型の要の能力）に比例する。猛進・鉄壁は 40 より下なら効かない（#584）。"""
    st = {"spi": 100, "guard": 90, "might": 50, "art": 100, "vit": 80, "mob": 60, "wit": 50, "sight": 70}
    fx = B.resolve(
      {
        "undying": 0.008,
        "charge": 0.008,
        "parry": 0.004,
        "afterimage": 0.006,
        "combo": 0.003,
        "wall": 0.008,
      },
      st,
    )
    want = {
      "guts": 0.56,
      "dmg_mul": 1.24,
      "parry": 0.36,
      "ctr_mul": 1.42,
      "combo": 0.3,
      "wall": 0.32,
    }
    self.assertEqual(set(fx), set(want))
    for k, v in want.items():
      self.assertAlmostEqual(fx[k], v, msg=k)
    low = dict(st, guard=30, sight=40, vit=20, mob=30)
    self.assertEqual(B.resolve({"charge": 0.008, "wall": 0.008}, low), {"dmg_mul": 1.0, "wall": 0.0})
    huge = dict(st, art=1000, guard=1000, sight=1000)
    fx = B.resolve({"combo": 0.003, "wall": 0.008}, huge)
    self.assertEqual((fx["combo"], fx["wall"]), (B.COMBO_MAX, B.WALL_MAX))

  def test_undying_survives_once(self):
    """不屈: 倒れる一撃を耐え、最大 HP の 30% で踏みとどまる（戦いに 1 度）。"""
    f = B.fighter(TYPES["猛将"], arts={"undying": 0.02})
    self.assertEqual(f["guts"], 1.0)
    B._hurt(f, f["hp"] + 100, random.Random(0))
    self.assertAlmostEqual(f["hp"], f["hp_max"] * B.GUTS_HP)
    B._hurt(f, f["hp"] + 5, random.Random(0))
    self.assertLess(f["hp"], 0)

  def test_undying_never_heals(self):
    """不屈: 一撃を受ける前の HP が最大 HP の 30% より少なければ、その HP のまま踏みとどまる（増えない。#771）。"""
    f = B.fighter(TYPES["猛将"], arts={"undying": 0.02})
    f["hp"] = low = f["hp_max"] * 0.1
    B._hurt(f, low + 100, random.Random(0))
    self.assertEqual((f["hp"], f["guts"]), (low, 0))

  def hit(self, me: dict, op: dict, rng) -> tuple[float, float]:
    """me が op を 1 回攻め、(op が受けたダメージ, me が受けたダメージ)。"""
    me["cm"] = 0.0
    a, b = op["hp"], me["hp"]
    B._strike(me, op, rng, B.DEFAULT_COEF)
    return a - op["hp"], b - me["hp"]

  def rates(self, me: dict, op: dict) -> tuple[float, float, float]:
    """me が op を攻めるときの (かわされる, ガードされる, 読み打ち) の割合。"""
    c, s, o = B.DEFAULT_COEF, me["s"], op["s"]
    ev = c["ev_max"] * (1 - math.exp(-(o["sight"] + c["ev_mob_w"] * o["mob"]) / c["ev_tau"]))
    ev *= math.exp(-s["art"] / c["ev_pt"])
    gd0 = c["gd_max"] * (1 - math.exp(-o["guard"] / c["gd_tau"]))
    gd = gd0 * math.exp(-s["wit"] / c["gd_pt"])
    return ev, gd, gd0 - gd

  def test_charge_makes_strikes_heavier(self):
    """猛進: 一撃が (1 + value×((体力＋機動)÷2 − 40)) 倍。"""
    plain, ch = B.fighter(TYPES["猛将"]), B.fighter(TYPES["猛将"], arts={"charge": 0.008})
    base = self.hit(plain, B.fighter(TYPES["剣豪"]), FixedRng(0.999))[0]
    k = 1 + 0.008 * ((TYPES["猛将"]["vit"] + TYPES["猛将"]["mob"]) / 2 - 40)
    self.assertAlmostEqual(self.hit(ch, B.fighter(TYPES["剣豪"]), FixedRng(0.999))[0], base * k)

  def test_parry_cuts_back_on_guard(self):
    """返刃: 一撃をガードしたら、斬り返す（攻めた側の鉄壁で減る）。ガードでなければ斬り返さない。"""
    me, op = B.fighter(TYPES["剣豪"]), B.fighter(TYPES["侍大将"], arts={"parry": 0.004})
    ev, gd, _ = self.rates(me, op)
    guard = FixedRng(ev + gd / 2)
    c = B.DEFAULT_COEF
    back = (c["dmg0"] + c["dmg"] * B._attack(op["s"], c)) * max(c["guard_min"], 1 - c["mel_guard"] * me["s"]["guard"])
    self.assertAlmostEqual(self.hit(me, op, guard)[1], back * 0.004 * TYPES["侍大将"]["guard"])
    self.assertEqual(self.hit(me, op, FixedRng(0.999))[1], 0)
    walled = B.fighter(dict(TYPES["剣豪"], guard=90, sight=90), arts={"wall": 0.008})
    self.assertLess(
      self.hit(walled, op, guard)[1], self.hit(B.fighter(dict(TYPES["剣豪"], guard=90, sight=90)), op, guard)[1]
    )

  def test_afterimage_makes_counters_heavier(self):
    """残影: かわしたときの反撃が (1 + value×見切) 倍。"""
    me = B.fighter(TYPES["剣豪"])
    base = self.hit(me, B.fighter(TYPES["忍び"]), FixedRng(0.0))[1]
    me = B.fighter(TYPES["剣豪"])
    got = self.hit(me, B.fighter(TYPES["忍び"], arts={"afterimage": 0.006}), FixedRng(0.0))[1]
    self.assertAlmostEqual(got, base * (1 + 0.006 * TYPES["忍び"]["sight"]))

  def test_barrier_makes_hits_lighter(self):
    """結界（#683）: 受ける一撃（ガードして通る分・返刃の斬り返しも）が value×(防御＋見切)÷2 の割合だけ軽い。
    鉄壁と掛け合わせる。防御・見切は上げない。反撃で受ける分は変わらない。"""
    me = TYPES["名将"]
    w = 0.004 * (me["guard"] + me["sight"]) / 2
    plain, ward = B.fighter(me), B.fighter(me, arts={"barrier": 0.004})
    self.assertEqual(ward["s0"], plain["s0"])  # 能力は上げない
    self.assertAlmostEqual(ward["fx"]["ward"], w)
    base = self.hit(B.fighter(TYPES["剣豪"]), plain, SeqRng(0.999, 0.999))[0]
    got = self.hit(B.fighter(TYPES["剣豪"]), ward, SeqRng(0.999, 0.999))[0]
    self.assertAlmostEqual(got, base * (1 - w))
    both = B.fighter(me, arts={"barrier": 0.004, "wall": 0.008})
    self.assertAlmostEqual(
      self.hit(B.fighter(TYPES["剣豪"]), both, SeqRng(0.999, 0.999))[0], base * (1 - w) * (1 - both["fx"]["wall"])
    )
    back = self.hit(B.fighter(TYPES["剣豪"]), plain, FixedRng(0.0))[1]  # かわされた反撃は変わらない
    self.assertAlmostEqual(self.hit(B.fighter(TYPES["剣豪"]), ward, FixedRng(0.0))[1], back)
    huge = dict(me, guard=1000, sight=1000)
    self.assertEqual(B.fighter(huge, arts={"barrier": 0.004})["fx"]["ward"], B.BARRIER_MAX)

  def test_combo_strikes_twice(self):
    """連撃: 当たったら、value×武芸 の割合でもう一撃（同じ重さ）。"""
    plain, cb = B.fighter(TYPES["剣豪"]), B.fighter(TYPES["剣豪"], arts={"combo": 0.003})
    base = self.hit(plain, B.fighter(TYPES["名将"]), SeqRng(0.999, 0.999))[0]
    self.assertAlmostEqual(self.hit(cb, B.fighter(TYPES["名将"]), SeqRng(0.999, 0.999, 0.0))[0], base * 2)
    self.assertAlmostEqual(self.hit(cb, B.fighter(TYPES["名将"]), SeqRng(0.999, 0.999, 0.999))[0], base)

  def test_aura_takes_the_largest_and_does_not_stack(self):
    """禁呪は持ち主の能力で数に直し、組の中で一番大きい効きだけ（#584）。"""
    hi, lo = TYPES["名将"], TYPES["忍び"]
    team = B.aura(
      [(lo, {"barrier": 0.008}), (hi, {"barrier": 0.008, "undying": 0.008}), (TYPES["猛将"], {"nectar": 0.006})]
    )
    g = min(B.BARRIER_MAX, 0.008 * (hi["guard"] + hi["sight"]) / 2)
    x = (TYPES["猛将"]["spi"] + TYPES["猛将"]["vit"]) / 2
    self.assertEqual(set(team), {"barrier", "tenacity", "regen"})
    self.assertAlmostEqual(team["barrier"], g)
    self.assertAlmostEqual(team["tenacity"], 0.006 * x)
    self.assertAlmostEqual(team["regen"], 0.006 / 75 * x)
    f = B.fighter(lo, arts={"barrier": 0.008}, team=team)
    self.assertAlmostEqual(f["fx"]["ward"], g)  # 自分のより大きい組の結界（#683 から、能力は上げない）
    self.assertEqual(f["s0"], {k: lo[k] for k in B.STATS})
    self.assertAlmostEqual(f["fx"]["tenacity"], 0.006 * x)

  def test_hex_weakens_the_foe_only_during_the_fight(self):
    """呪縛（#681）: 相手の武力・武芸を value×(気力＋機動)÷2 の割合だけ下げる。戦いの間だけで、終わったら外す。"""
    me = TYPES["僧兵"]
    h = 0.003 * (me["spi"] + me["mob"]) / 2
    a = B.fighter(me, arts={"hex": 0.003})
    self.assertAlmostEqual(a["fx"]["hex"], h)
    b = B.fighter(TYPES["剣豪"])
    B._weaken(b, a["fx"]["hex"])
    B._refresh(b, 0.0, B.DEFAULT_COEF)
    self.assertAlmostEqual(b["s"]["might"], TYPES["剣豪"]["might"] * (1 - h))
    self.assertAlmostEqual(b["s"]["art"], TYPES["剣豪"]["art"] * (1 - h))
    self.assertAlmostEqual(b["s"]["guard"], TYPES["剣豪"]["guard"])  # ほかの能力は変わらない
    b = B.fighter(TYPES["剣豪"])
    B.fight(a, b, random.Random(0))
    self.assertNotIn("weak", b)  # 戦いの終わりに外す（次の戦いに持ち越さない）
    self.assertNotIn("weak", a)
    big = B.fighter(me | {"spi": 1000, "mob": 1000}, arts={"hex": 0.0075})
    self.assertEqual(big["fx"]["hex"], B.HEX_MAX)

  def test_hex_in_a_party_takes_the_largest(self):
    """組の呪縛は、一番大きい効きだけが大物・主に効く（重ならない）。"""
    lo, hi = TYPES["剣豪"], TYPES["僧兵"]
    members = [(lo, {"hex": 0.003}), (hi, {"hex": 0.003})]
    team = B.aura(members)
    self.assertAlmostEqual(team["hex"], 0.003 * (hi["spi"] + hi["mob"]) / 2)
    party = [B.fighter(s, arts=a, team=team) for s, a in members]
    seen = []
    with mock.patch.object(B, "_weaken", side_effect=lambda f, x: (seen.append(x), orig_weaken(f, x))):
      B.fight_party(party, B.fighter(TYPES["名将"]), random.Random(0))
    self.assertEqual(seen[0], team["hex"])  # 大物・主には一番大きい効き

  def test_hex_works_inside_the_fight(self):
    """呪縛は戦いの中で効く: 同じ乱数でも、呪縛があると相手の武力・武芸が下がったまま戦い、結果が変わる。大物・主の呪縛は組の全員に効く。"""
    seen = []
    orig = B._refresh

    def spy(f, t, c, k=1.0):
      orig(f, t, c, k)
      if t > 5 and f.get("weak"):
        seen.append(
          f["s"]["might"] / (f["s0"]["might"] * B.fade(f["s0"]["spi"], t, c, k * (1 - f["fx"].get("tenacity", 0))))
        )

    a = B.fighter(TYPES["僧兵"], arts={"hex": 0.003})
    with mock.patch.object(B, "_refresh", side_effect=spy):
      B.fight(a, B.fighter(TYPES["剣豪"]), random.Random(0))
    self.assertTrue(seen)
    self.assertTrue(all(abs(x - (1 - a["fx"]["hex"])) < 1e-9 for x in seen))  # 戦いの間ずっと下がっている
    plain = [B.fight(B.fighter(TYPES["僧兵"]), B.fighter(TYPES["剣豪"]), random.Random(i))["time"] for i in range(20)]
    hexed = [
      B.fight(B.fighter(TYPES["僧兵"], arts={"hex": 0.003}), B.fighter(TYPES["剣豪"]), random.Random(i))["time"]
      for i in range(20)
    ]
    self.assertNotEqual(plain, hexed)
    foe = B.fighter(TYPES["名将"], arts={"hex": 0.003})
    party = [B.fighter(TYPES["剣豪"]), B.fighter(TYPES["猛将"])]
    marks = []
    with mock.patch.object(B, "_weaken", side_effect=lambda f, x: (marks.append((f is foe, x)), orig_weaken(f, x))):
      B.fight_party(party, foe, random.Random(0))
    self.assertEqual([x for is_foe, x in marks if not is_foe], [foe["fx"]["hex"]] * 2)  # 大物・主の呪縛は組の全員に

  def test_rally_strengthens_the_whole_party(self):
    """鼓舞（#681）: 組の全員の一撃が (1 + value×(気力＋機動)÷2) 倍。持ち主だけで戦うときも自分に効く。猛進と掛け合わせる。"""
    me = TYPES["猛将"]
    r = 0.002 * (me["spi"] + me["mob"]) / 2
    team = B.aura([(me, {"rally": 0.002}), (TYPES["剣豪"], {})])
    self.assertAlmostEqual(team["rally"], r)
    other = B.fighter(TYPES["剣豪"], team=team)
    self.assertAlmostEqual(other["fx"]["dmg_mul"], 1 + r)
    alone = B.fighter(me, arts={"rally": 0.002, "charge": 0.008})
    charge = 1 + 0.008 * max(0, (me["vit"] + me["mob"]) / 2 - B.LINE)
    self.assertAlmostEqual(alone["fx"]["dmg_mul"], charge * (1 + r))

  def test_cover_grows_as_life_falls(self):
    """仁王（#767）: 受ける一撃が (1 − value×(防御＋体力)÷2 × 減った生命の割合) 倍。満タンなら効かない。鉄壁と掛け合わせる。"""
    st = TYPES["侍大将"]
    x = 0.006 * (st["guard"] + st["vit"]) / 2
    f = B.fighter(st, arts={"cover": 0.006})
    self.assertAlmostEqual(f["fx"]["cover"], x)
    self.assertEqual(B._shield(f), 1)
    base = self.hit(B.fighter(TYPES["剣豪"]), B.fighter(st), FixedRng(0.999))[0]
    f["hp"] = f["hp_max"] / 4
    self.assertAlmostEqual(self.hit(B.fighter(TYPES["剣豪"]), f, FixedRng(0.999))[0], base * (1 - x * 0.75))
    both = B.fighter(TYPES["名将"], arts={"cover": 0.006, "wall": 0.008})
    both["hp"] = both["hp_max"] / 2
    self.assertAlmostEqual(B._shield(both), (1 - both["fx"]["wall"]) * (1 - both["fx"]["cover"] / 2))
    self.assertEqual(B.resolve({"cover": 1.0}, st)["cover"], B.COVER_MAX)

  def test_guile_makes_strikes_harder_to_dodge(self):
    """虚実（#767）: かわされる割合が (1 − value×(武芸＋軍略)÷2) 倍。"""
    st = TYPES["兵法者"]
    me, op = B.fighter(st, arts={"guile": 0.003}), B.fighter(TYPES["忍び"])
    x = 0.003 * (st["art"] + st["wit"]) / 2
    self.assertAlmostEqual(me["fx"]["guile"], x)
    ev = self.rates(me, op)[0]
    near = FixedRng(ev * (1 - x / 2))  # 虚実がなければかわされ、あれば当たる
    self.assertGreater(self.hit(B.fighter(st), B.fighter(TYPES["忍び"]), near)[1], 0)
    dealt, back = self.hit(me, op, near)
    self.assertGreater(dealt, 0)
    self.assertEqual(back, 0)
    self.assertEqual(B.resolve({"guile": 1.0}, st)["guile"], B.GUILE_MAX)

  def test_bind_slows_the_foe_only_during_the_fight(self):
    """影縫（#767）: 相手の攻撃間隔が (1 + value×(気力＋機動)÷2) 倍。戦いの間だけで、組では一番大きいものだけ。"""
    me, op = TYPES["軍師"], TYPES["剣豪"]
    x = 0.006 * (me["spi"] + me["mob"]) / 2
    a, b = B.fighter(me, arts={"bind": 0.006}), B.fighter(op)
    itv = b["itv"]
    B._ready(b, [B.fighter(me, arts={"bind": 0.001}), a])
    B._refresh(b, 0.0, B.DEFAULT_COEF)
    self.assertAlmostEqual(b["itv"], itv * (1 + x))
    b = B.fighter(op)
    B.fight(a, b, random.Random(0))
    self.assertFalse({"slow", "aegis", "cm"} & (set(a) | set(b)))  # 次の戦いに持ち越さない
    self.assertAlmostEqual(B.aura([(me, {"bind": 0.006}), (op, {})])["bind"], x)
    self.assertEqual(B.fighter(me, arts={"bind": 1.0})["fx"]["bind"], B.BIND_MAX)

  def test_daze_turns_guards_into_plain_hits(self):
    """幻惑（#809）: ガードされる割合が (1 − value×(武芸＋軍略)÷2) 倍。減った分は読み打ちにならず、ふつうに当たる。"""
    st = TYPES["兵法者"]
    x = 0.005 * (st["art"] + st["wit"]) / 2
    make = lambda: B.fighter(st, arts={"daze": 0.005})  # noqa: E731
    self.assertAlmostEqual(make()["fx"]["daze"], x)
    ev, gd, rd = self.rates(make(), B.fighter(TYPES["名将"]))[:3]
    guarded = self.hit(B.fighter(st), B.fighter(TYPES["名将"]), FixedRng(ev + gd * 0.999))[0]
    plain = self.hit(B.fighter(st), B.fighter(TYPES["名将"]), FixedRng(0.999))[0]
    self.assertLess(guarded, plain)
    last = FixedRng(ev + gd * (1 - x) + rd + 0.001)  # 読み打ちの割合は増えない
    self.assertAlmostEqual(self.hit(make(), B.fighter(TYPES["名将"]), last)[0], plain)
    self.assertEqual(B.resolve({"daze": 1.0}, st)["daze"], B.DAZE_MAX)

  def test_grit_makes_the_next_strike_heavy(self):
    """反骨（#809）: ガードしたら、次の一撃が (1 + value×(防御＋見切)÷2) 倍。1 回だけで、重ねて貯めない。"""
    st = TYPES["名将"]
    x = 0.009 * (st["guard"] + st["sight"]) / 2
    me, op = B.fighter(st, arts={"grit": 0.009}), B.fighter(TYPES["剣豪"])
    ev = self.rates(op, me)[0]
    for _ in range(2):
      self.hit(op, me, FixedRng(ev + 0.001))  # ガードする
    self.assertAlmostEqual(me["ready"]["grit"], 1 + x)
    base = self.hit(B.fighter(st), B.fighter(TYPES["剣豪"]), FixedRng(0.999))[0]
    self.assertAlmostEqual(self.hit(me, B.fighter(TYPES["剣豪"]), FixedRng(0.999))[0], base * (1 + x))
    self.assertAlmostEqual(self.hit(me, B.fighter(TYPES["剣豪"]), FixedRng(0.999))[0], base)

  def test_bleed_hurts_for_a_while(self):
    """裂傷（#809）: 当たった一撃の value×(武芸＋武力)÷2 の割合を、BLEED_TIME 秒かけて与える。倒れたら、もう攻めない。"""
    st = TYPES["剣豪"]
    x = 0.0035 * (st["art"] + st["might"]) / 2
    me, op = B.fighter(st, arts={"bleed": 0.0035}), B.fighter(TYPES["忍び"])
    op["cm"] = 0.0
    dealt = self.hit(me, op, FixedRng(0.999))[0]
    self.assertAlmostEqual(op["wound"], dealt * x)
    before = op["hp"]
    for _ in range(round(B.BLEED_TIME / 0.1) + 5):
      B._tick(op, 0.1, random.Random(0))
    self.assertAlmostEqual(before - op["hp"], dealt * x)  # ふさがれば、もう減らない
    self.hit(me, op, FixedRng(0.999))
    op["hp"] = 0.001
    B._tick(op, 0.1, random.Random(0))
    self.assertLessEqual(op["hp"], 0)
    self.assertEqual(self.hit(op, B.fighter(st), FixedRng(0.999)), (0, 0))
    B._clear(op)
    self.assertFalse({"wound", "wound_rate"} & set(op))  # 次の戦いに持ち越さない

  def test_bleed_can_decide_a_fight(self):
    """傷だけで倒れても、勝ち負けが正しく決まる（一騎打ちでも、大物・主との戦いでも）。"""
    arts, weak = {"bleed": B.ART_CAPS["bleed"]}, {k: 1 for k in B.STATS}
    for seed in range(20):
      a, b = B.fighter(TYPES["剣豪"], arts=arts), B.fighter(weak)
      self.assertEqual(B.fight(a, b, random.Random(seed))["winner"], 0)
      self.assertEqual(B.fight(B.fighter(weak), B.fighter(TYPES["剣豪"], arts=arts), random.Random(seed))["winner"], 1)
      foe = B.fighter(weak)
      self.assertTrue(B.fight_party([B.fighter(TYPES["剣豪"], arts=arts)], foe, random.Random(seed))["win"])
      self.assertEqual(foe["hp"], 0)

  def test_swift_answers_a_dodge(self):
    """空蝉（#809）: かわしたら、次の一撃までの待ちと、その一撃がかわされる割合が (1 − value×(見切＋機動)÷2) 倍。1 回だけ。"""
    st = TYPES["忍び"]
    x = 0.008 * (st["sight"] + st["mob"]) / 2
    me, op = B.fighter(st, arts={"swift": 0.008}), B.fighter(TYPES["忍び"])
    self.assertAlmostEqual(me["fx"]["swift"], x)
    me["cm"], op["cm"] = 1.0, 0.0
    B._strike(op, me, FixedRng(0.0), B.DEFAULT_COEF)  # かわす
    self.assertAlmostEqual(me["cm"], 1 - x)
    ev = self.rates(me, op)[0]
    near = FixedRng(ev * (1 - x / 2))
    self.assertGreater(self.hit(me, op, near)[0], 0)  # 空蝉のあとの一撃は当たる
    self.assertEqual(self.hit(me, op, near)[0], 0)  # その次は、かわされる
    self.assertEqual(B.resolve({"swift": 1.0}, st)["swift"], B.SWIFT_MAX)

  def test_leech_heals_by_the_damage_dealt(self):
    """禁呪・吸命（#809）: 減らした相手の HP の value×(武力＋防御)÷2 の割合だけ戻る。余ったダメージと、守りが引き受けた分は数えない。"""
    st = TYPES["侍大将"]
    x = 0.005 * (st["might"] + st["guard"]) / 2
    me = B.fighter(st, arts={"leech": 0.005})
    self.assertAlmostEqual(me["fx"]["leech"], x)
    for hp, ward, lost in ((600.0, 0.0, 100.0), (30.0, 0.0, 30.0), (600.0, 40.0, 60.0)):
      op = B.fighter(TYPES["忍び"], hp=hp)
      op["aegis"], me["hp"] = ward, 100.0
      B._land(me, op, 100.0, random.Random(0))
      self.assertAlmostEqual(me["hp"], 100 + lost * x)
    me["hp"] = me["hp_max"]
    B._land(me, B.fighter(TYPES["忍び"]), 100.0, random.Random(0))
    self.assertEqual(me["hp"], me["hp_max"])
    self.assertEqual(B.resolve({"leech": 1.0}, st)["leech"], B.LEECH_MAX)

  def test_dread_softens_the_first_strikes(self):
    """威圧（#828）: 相手の初めの DREAD_HITS 撃が (1 − value×(気力＋見切)÷2) 倍。かわしたものも数え、戦いごとに数え直す。"""
    st = TYPES["名将"]
    x = 0.0035 * (st["spi"] + st["sight"]) / 2
    me, op = B.fighter(st, arts={"dread": 0.0035}), B.fighter(TYPES["剣豪"])
    self.assertAlmostEqual(me["fx"]["dread"], x)
    base = self.hit(B.fighter(TYPES["剣豪"]), B.fighter(st), FixedRng(0.999))[0]
    for _ in range(2):  # 2 回めの戦いでも、また効く
      B._ready(op, [me])
      op["cm"] = 0.0
      B._strike(op, me, FixedRng(0.0), B.DEFAULT_COEF)  # かわされる
      got = [self.hit(op, me, FixedRng(0.999))[0] for _ in range(B.DREAD_HITS)]
      for v in got[:-1]:
        self.assertAlmostEqual(v, base * (1 - x))
      self.assertAlmostEqual(got[-1], base)
      B._clear(op)
      self.assertFalse({"dread", "cowed"} & set(op))
    self.assertEqual(B.resolve({"dread": 1.0}, st)["dread"], B.DREAD_MAX)

  def test_blitz_strikes_before_the_foe_is_near(self):
    """縮地（#828）: 近間に入るのが value×(機動＋武芸)÷2 秒早い。相手は approach 秒まで攻めてこない。"""
    st, c = TYPES["剣豪"], B.DEFAULT_COEF
    x = 0.02 * (st["mob"] + st["art"]) / 2
    self.assertAlmostEqual(B.fighter(st, arts={"blitz": 0.02})["fx"]["blitz"], x)
    self.assertEqual(B.resolve({"blitz": 1.0}, st)["blitz"], B.BLITZ_MAX)
    self.assertLess(B.BLITZ_MAX, c["approach"])
    for party in (False, True):
      first: dict = {}
      me, op = B.fighter(st, arts={"blitz": 0.02}), B.fighter(TYPES["僧兵"])
      clock = {"t": 0.0}
      refresh, strike = B._refresh, B._strike

      def tick(f, t, *a, clock=clock, refresh=refresh):
        clock["t"] = t
        refresh(f, t, *a)

      def spy(a, b, rng, c, first=first, clock=clock, me=me, strike=strike):
        first.setdefault("me" if a is me else "op", clock["t"])
        strike(a, b, rng, c)

      with mock.patch.object(B, "_refresh", tick), mock.patch.object(B, "_strike", spy):
        if party:
          B.fight_party([me], op, random.Random(1))
        else:
          B.fight(me, op, random.Random(1))
      self.assertAlmostEqual(first["me"], c["approach"] - x, delta=0.11)
      self.assertAlmostEqual(first["op"], c["approach"], delta=0.001)
      self.assertNotIn("near", me)  # 次の戦いに持ち越さない

  def test_foxfire_tires_the_foe(self):
    """禁呪・瘴気（#828）: 当たるたびに、相手の疲れ方が value×(気力＋軍略)÷2 ずつ速くなる。ガードされたら増えない。"""
    st = TYPES["軍師"]
    x = 0.0045 * (st["spi"] + st["wit"]) / 2
    me, op = B.fighter(st, arts={"foxfire": 0.0045}), B.fighter(TYPES["剣豪"])
    ev = self.rates(me, op)[0]
    self.hit(me, op, FixedRng(ev + 0.001))  # ガードされる
    self.assertNotIn("tire", op)
    for n in (1, 2):
      self.hit(me, op, FixedRng(0.999))
      self.assertAlmostEqual(op["tire"], n * x)
    B._refresh(op, 6.0, B.DEFAULT_COEF)
    self.assertAlmostEqual(
      op["s"]["might"], op["s0"]["might"] * B.fade(op["s0"]["spi"], 6.0, B.DEFAULT_COEF, 1 + 2 * x)
    )
    op["tire"] = B.TIRE_MAX
    self.hit(me, op, FixedRng(0.999))
    self.assertEqual(op["tire"], B.TIRE_MAX)
    B._clear(op)
    self.assertNotIn("tire", op)

  def test_discern_turns_guards_into_reads(self):
    """看破（#834）: ガードされる割合のうち value×(武芸＋軍略)÷2 が読み打ちに変わる。かわされる割合は変わらない。"""
    st = TYPES["兵法者"]
    x = 0.005 * (st["art"] + st["wit"]) / 2
    plain, me = B.fighter(st), B.fighter(st, arts={"discern": 0.005})
    foe = lambda: B.fighter(TYPES["剣豪"])  # noqa: E731
    self.assertAlmostEqual(me["fx"]["discern"], x)
    ev, gd, _ = self.rates(me, foe())
    just = ev + gd * (1 - x / 2)  # 看破がなければガードされるところ
    hit = self.hit(plain, foe(), FixedRng(0.999))[0]
    self.assertAlmostEqual(self.hit(plain, foe(), FixedRng(just))[0], hit * B.DEFAULT_COEF["gd_through"])
    self.assertAlmostEqual(self.hit(me, foe(), FixedRng(just))[0], hit * B.DEFAULT_COEF["read_mul"] * 2)  # 会心も出る
    self.assertAlmostEqual(self.hit(me, foe(), FixedRng(0.999))[0], hit)  # 読み打ちでない命中は、そのまま
    self.assertEqual(self.hit(me, foe(), FixedRng(ev - 0.001))[0], 0)
    self.assertEqual(B.resolve({"discern": 1.0}, st)["discern"], B.DISCERN_MAX)

  def test_torrent_speeds_up_while_hitting(self):
    """奔流（#834）: 続けて当たるほど次の一撃が早い。ガードされるか、かわされると、数え直す。"""
    st = TYPES["猛将"]
    x = 0.002 * (st["vit"] + st["mob"]) / 2
    me, op = B.fighter(st, arts={"torrent": 0.002}), B.fighter(TYPES["剣豪"])
    ev, gd, _ = self.rates(me, op)
    for miss in (ev - 0.001, ev + gd / 2):  # かわされる・ガードされる
      for n in (1, 2, 3):
        op["hp"] = op["hp_max"]
        self.hit(me, op, FixedRng(0.999))
        self.assertAlmostEqual(me["cm"], me["itv"] * (1 - n * x))
      self.hit(me, op, FixedRng(miss))
      self.assertAlmostEqual(me["cm"], me["itv"])
    for _ in range(40):
      op["hp"] = op["hp_max"]
      self.hit(me, op, FixedRng(0.999))
    self.assertAlmostEqual(me["cm"], me["itv"] * (1 - B.TORRENT_MAX))
    B._clear(me)
    self.assertNotIn("streak", me)

  def test_pursuit_hits_the_weakened_harder(self):
    """追討（#834）: 相手の減った HP の割合 × value×(武力＋武芸)÷2 だけ、一撃が重い。"""
    st = TYPES["剣豪"]
    x = 0.006 * (st["might"] + st["art"]) / 2
    plain, me = B.fighter(st), B.fighter(st, arts={"pursuit": 0.006})
    for left in (1.0, 0.5):
      got = []
      for f in (plain, me):
        op = B.fighter(TYPES["僧兵"])
        op["hp"] = op["hp_max"] * left
        got.append(self.hit(f, op, FixedRng(0.999))[0])
      self.assertAlmostEqual(got[1], got[0] * (1 + (1 - left) * x))

  def test_dream_delays_the_foe_once_per_strike(self):
    """禁呪・夢幻（#834）: 当たると相手の待ちがのびる。眠った相手は、次に攻めるまで重ねて眠らない。ガードされたら眠らない。"""
    st = TYPES["忍び"]
    me, op = B.fighter(st, arts={"dream": 1.0}), B.fighter(TYPES["剣豪"])
    self.assertEqual(me["fx"]["dream"], B.DREAM_MAX)
    self.assertAlmostEqual(B.resolve({"dream": 0.01}, st)["dream"], 0.01 * (st["sight"] + st["mob"]) / 2)
    me["fx"]["dream"] = 1.0  # 必ず眠らせる
    ev, gd, _ = self.rates(me, op)
    op["cm"] = 0.5
    self.hit(me, op, FixedRng(ev + gd / 2))
    self.assertAlmostEqual(op["cm"], 0.5)
    for _ in range(2):
      self.hit(me, op, FixedRng(0.999))
      self.assertAlmostEqual(op["cm"], 0.5 + B.DREAM_DELAY)
    self.hit(op, me, FixedRng(0.0))  # 相手が攻めたので、また眠る
    op["cm"] = 0.5
    self.hit(me, op, FixedRng(0.999))
    self.assertAlmostEqual(op["cm"], 0.5 + B.DREAM_DELAY)
    waits = []
    for asleep in (False, True):  # 近間に入る前（縮地で先に攻めたとき）に眠らせても、最初の一撃が遅れる
      foe = B.fighter(TYPES["剣豪"])
      B._ready(foe, [me])
      if asleep:
        self.hit(me, foe, FixedRng(0.999))
      B._close_in(foe, me, B.DEFAULT_COEF["approach"], B.DEFAULT_COEF)
      waits.append(foe["cm"])
    self.assertAlmostEqual(waits[1], waits[0] + B.DREAM_DELAY)
    B._clear(op)
    self.assertNotIn("asleep", op)

  def test_twin_strikes_again_when_missed(self):
    """禁呪・双腕（#838）: かわされるかガードされると、すぐに打ち直す。打ち直しは、かわされず、ガードされない。"""
    st = TYPES["剣豪"]
    self.assertAlmostEqual(B.resolve({"twin": 0.005}, st)["twin"], 0.005 * (st["might"] + st["art"]) / 2)
    self.assertEqual(B.resolve({"twin": 1.0}, st)["twin"], B.TWIN_MAX)
    me = B.fighter(st, arts={"twin": 1.0})
    foe = lambda: B.fighter(TYPES["侍大将"])  # noqa: E731
    ev, gd, _ = self.rates(me, foe())
    hit = self.hit(B.fighter(st), foe(), FixedRng(0.999))[0]
    for r in (ev - 0.001, ev + gd / 2):  # かわされる・ガードされる
      me["fx"]["twin"] = 1.0  # 必ず打ち直す
      op = foe()
      self.hit(me, op, FixedRng(r))
      self.assertEqual(me["cm"], 0.0)
      left = op["hp"]
      B._strike(me, op, FixedRng(0.999), B.DEFAULT_COEF)
      self.assertAlmostEqual(left - op["hp"], hit)
      self.assertEqual(me["cm"], me["itv"])  # 打ち直しのあとは、いつもの待ちに戻る
      self.hit(me, foe(), FixedRng(r))
      self.assertGreater(self.hit(me, foe(), FixedRng(0.0))[0], 0)  # かわされるはずの乱数でも、当たる
      self.assertEqual(me["cm"], me["itv"])
      me["fx"]["twin"] = 0.0
      self.hit(me, foe(), FixedRng(r))
      self.assertEqual(me["cm"], me["itv"])
    me["fx"]["twin"] = 1.0
    self.hit(me, foe(), FixedRng(0.999))
    self.assertEqual(me["cm"], me["itv"])  # 当たれば、打ち直さない
    me["again"] = True
    B._clear(me)
    self.assertNotIn("again", me)

  def test_mirror_returns_the_lost_hp(self):
    """水鏡（#847）: 一撃で減った HP の value×(軍略＋気力)÷2 を、攻めた相手に返す。倒れたら返さない。"""
    st = TYPES["軍師"]
    x = 0.003 * (st["wit"] + st["spi"]) / 2
    self.assertAlmostEqual(B.resolve({"mirror": 0.003}, st)["mirror"], x)
    self.assertEqual(B.resolve({"mirror": 1.0}, st)["mirror"], B.MIRROR_MAX)
    me, op = B.fighter(TYPES["剣豪"]), B.fighter(st, arts={"mirror": 0.003})
    lost, back = self.hit(me, op, FixedRng(0.999))
    self.assertGreater(lost, 0)
    self.assertAlmostEqual(back, lost * x)
    op["aegis"] = 1e9  # 護法の守りが引き受けた分は、減っていないので返さない
    self.assertEqual(self.hit(me, op, FixedRng(0.999)), (0, 0))
    op["aegis"], op["hp"] = 0.0, 0.1
    self.assertEqual(self.hit(me, op, FixedRng(0.999))[1], 0)
    # 水鏡どうしでも、返したダメージは返らない
    both = B.fighter(TYPES["剣豪"], arts={"mirror": 0.003})
    lost, back = self.hit(both, B.fighter(st, arts={"mirror": 0.003}), FixedRng(0.999))
    self.assertAlmostEqual(back, lost * x)

  def test_combo_stops_when_the_mirror_fells_the_striker(self):
    """水鏡（#847）で攻めた側が倒れたら、連撃のもう一撃は出ない。"""
    arts = {"mirror": 1.0}
    one, two = B.fighter(TYPES["軍師"], arts=arts), B.fighter(TYPES["軍師"], arts=arts)
    alone = self.hit(B.fighter(TYPES["剣豪"]), one, FixedRng(0.999))[0]
    me = B.fighter(TYPES["剣豪"], arts={"combo": 1.0})
    me["fx"]["combo"], me["hp"] = 1.0, 0.1
    self.assertAlmostEqual(self.hit(me, two, FixedRng(0.999))[0], alone)
    self.assertLessEqual(me["hp"], 0)

  def test_grudge_grows_with_own_wounds(self):
    """執念（#847）: 自分の減った HP の割合 × value×(気力＋体力)÷2 だけ、一撃が重い。"""
    st = TYPES["僧兵"]
    x = 0.007 * (st["spi"] + st["vit"]) / 2
    for left in (1.0, 0.5):
      plain, me = B.fighter(st), B.fighter(st, arts={"grudge": 0.007})
      plain["hp"] = me["hp"] = me["hp_max"] * left
      a, b = (self.hit(f, B.fighter(TYPES["剣豪"]), FixedRng(0.999))[0] for f in (plain, me))
      self.assertAlmostEqual(b, a * (1 + x * (1 - left)))

  def test_sunder_wears_the_guard_down(self):
    """破甲（#847）: 当たるたびに、相手の防御が value×(武力＋防御)÷2 ずつ下がる（上限あり）。戦いが終われば戻る。"""
    st, foe = TYPES["名将"], TYPES["侍大将"]
    x = 0.005 * (st["might"] + st["guard"]) / 2
    me, op = B.fighter(st, arts={"sunder": 0.005}), B.fighter(foe)
    ev, gd, _ = self.rates(me, op)
    for miss in (ev - 0.001, ev + gd / 2):  # かわされる・ガードされると、下がらない
      self.hit(me, op, FixedRng(miss))
      self.assertNotIn("rent", op)
    self.hit(me, op, FixedRng(0.999))
    self.assertAlmostEqual(op["rent"], x)
    B._refresh(op, 0.0, B.DEFAULT_COEF)
    self.assertAlmostEqual(op["s"]["guard"], foe["guard"] * (1 - x))
    for _ in range(40):
      op["hp"] = op["hp_max"]
      self.hit(me, op, FixedRng(0.999))
    self.assertEqual(op["rent"], B.SUNDER_MAX)
    B._clear(op)
    self.assertNotIn("rent", op)

  def test_ambush_is_heavy_at_first(self):
    """不意（#847）: 初めの 3 撃が (1 + value×(武芸＋軍略)÷2) 倍。かわされたものも数える。"""
    st = TYPES["兵法者"]
    k = 1 + 0.004 * (st["art"] + st["wit"]) / 2
    base = self.hit(B.fighter(st), B.fighter(TYPES["剣豪"]), FixedRng(0.999))[0]
    me = B.fighter(st, arts={"ambush": 0.004})
    for miss, want in ((False, k), (True, 0), (False, k), (False, 1), (False, 1)):
      op = B.fighter(TYPES["剣豪"])
      got = self.hit(me, op, FixedRng(self.rates(me, op)[0] - 0.001 if miss else 0.999))[0]
      self.assertAlmostEqual(got, base * want)
    B._clear(me)  # 次の戦いでは、また初めから
    self.assertAlmostEqual(self.hit(me, B.fighter(TYPES["剣豪"]), FixedRng(0.999))[0], base * k)

  def test_hydra_grows_with_each_strike(self):
    """禁呪・九首（#847）: 攻めるたびに、一撃が value×(体力＋機動)÷2 ずつ重くなる（9 回ぶんまで。上限あり）。"""
    st = TYPES["猛将"]
    x = 0.001 * (st["vit"] + st["mob"]) / 2
    self.assertAlmostEqual(B.resolve({"hydra": 0.001}, st)["hydra"], x)
    self.assertEqual(B.resolve({"hydra": 1.0}, st)["hydra"], B.HYDRA_MAX)
    base = self.hit(B.fighter(st), B.fighter(TYPES["剣豪"]), FixedRng(0.999))[0]
    me = B.fighter(st, arts={"hydra": 0.001})
    for n in range(12):
      got = self.hit(me, B.fighter(TYPES["剣豪"]), FixedRng(0.999))[0]
      self.assertAlmostEqual(got, base * (1 + x * min(n, B.HYDRA_HEADS)))
    B._clear(me)
    self.assertNotIn("blows", me)

  def test_morph_dodges_after_being_hit(self):
    """化身（#851）: 一撃を受けると、次の一撃を、かわせるはずのない割合のうち value×(見切＋機動)÷2 だけかわす。1 度で使い切る。"""
    st = TYPES["忍び"]
    x = 0.002 * (st["sight"] + st["mob"]) / 2
    self.assertAlmostEqual(B.resolve({"morph": 0.002}, st)["morph"], x)
    self.assertEqual(B.resolve({"morph": 1.0}, st)["morph"], B.MORPH_MAX)
    me, op = B.fighter(TYPES["剣豪"]), B.fighter(st, arts={"morph": 0.002})
    ev, gd, _ = self.rates(me, op)
    more = ev + (1 - ev) * x
    self.assertGreater(self.hit(me, op, FixedRng(ev + 0.001))[0], 0)  # まだ受けていないので、ふだんの割合
    self.assertEqual(op["ready"]["morph"], x)
    self.assertEqual(self.hit(me, op, FixedRng(more - 0.001))[0], 0)
    self.assertNotIn("morph", op["ready"])  # かわしても使い切る
    self.hit(me, op, FixedRng(ev + gd / 2))  # ガードしたときも、受けたうちに入る
    self.assertEqual(op["ready"]["morph"], x)
    self.assertGreater(self.hit(me, op, FixedRng(more + 0.001))[0], 0)  # かわしそこねたら、また姿を変える
    self.assertEqual(op["ready"]["morph"], x)
    B._clear(op)
    self.assertNotIn("ready", op)

  def test_quake_goes_through_the_guard(self):
    """地鳴（#851）: ガードされた一撃が、value×(体力＋武力)÷2 の割合だけ多く通る。ガードされなければ変わらない。"""
    st, foe = TYPES["猛将"], TYPES["名将"]
    x = 0.006 * (st["vit"] + st["might"]) / 2
    self.assertEqual(B.resolve({"quake": 1.0}, st)["quake"], B.QUAKE_MAX)
    plain, me = B.fighter(st), B.fighter(st, arts={"quake": 0.006})
    ev, gd, _ = self.rates(plain, B.fighter(foe))
    a, b = (self.hit(f, B.fighter(foe), FixedRng(ev + gd / 2))[0] for f in (plain, me))
    through = B.DEFAULT_COEF["gd_through"]
    self.assertAlmostEqual(b, a * (through + x) / through)
    a, b = (self.hit(f, B.fighter(foe), FixedRng(0.999))[0] for f in (plain, me))
    self.assertAlmostEqual(b, a)

  def test_sixarm_strikes_hard_every_third(self):
    """六臂（#851）: SIXARM_EVERY 撃ごとに、一撃が (1 + value×(武芸＋体力)÷2) 倍。かわされたものも数える。"""
    st = TYPES["剣豪"]
    k = 1 + 0.009 * (st["art"] + st["vit"]) / 2
    base = self.hit(B.fighter(st), B.fighter(TYPES["軍師"]), FixedRng(0.999))[0]
    me = B.fighter(st, arts={"sixarm": 0.009})
    self.assertEqual(B.SIXARM_EVERY, 3)
    for miss, want in ((True, 0), (False, 1), (False, k), (False, 1), (False, 1), (True, 0), (False, 1)):
      op = B.fighter(TYPES["軍師"])
      got = self.hit(me, op, FixedRng(self.rates(me, op)[0] - 0.001 if miss else 0.999))[0]
      self.assertAlmostEqual(got, base * want)
    B._clear(me)  # 次の戦いでは、また初めから
    self.assertAlmostEqual(self.hit(me, B.fighter(TYPES["軍師"]), FixedRng(0.999))[0], base)

  def test_soar_dodges_a_blow_every_period(self):
    """禁呪・飛翔（#851）: SOAR_PERIOD 秒ごとに、次に当たるはずの一撃を value×(機動＋見切)÷2 の割合でかわす。反撃はしない。"""
    st = TYPES["忍び"]
    x = 0.005 * (st["mob"] + st["sight"]) / 2
    c = B.DEFAULT_COEF
    self.assertAlmostEqual(B.resolve({"soar": 0.005}, st)["soar"], x)
    self.assertEqual(B.resolve({"soar": 1.0}, st)["soar"], B.SOAR_MAX)
    me, op = B.fighter(TYPES["剣豪"]), B.fighter(st, arts={"soar": 0.005})
    B._refresh(op, 0.0, c)
    self.assertNotIn("soar", op.get("ready", {}))  # 戦いの初めは、まだ舞い上がらない
    op["fx"]["soar"] = 1.0
    B._refresh(op, B.SOAR_PERIOD, c)
    self.assertEqual(
      self.hit(me, op, FixedRng(self.rates(me, op)[0] - 0.001))[0], 0
    )  # ふつうにかわしたときは、使わない
    self.assertIn("soar", op["ready"])
    self.assertEqual(self.hit(me, op, FixedRng(0.999)), (0, 0))  # 当たるはずの一撃をかわし、反撃はしない
    self.assertNotIn("soar", op["ready"])
    self.assertGreater(self.hit(me, op, FixedRng(0.999))[0], 0)  # 次の SOAR_PERIOD 秒までは、1 度だけ
    op["fx"]["soar"] = 0.5
    B._refresh(op, B.SOAR_PERIOD * 2, c)
    self.assertGreater(self.hit(me, op, FixedRng(0.999))[0], 0)  # かわしそこねても使い切る
    self.assertNotIn("soar", op["ready"])

  def test_evileye_dulls_the_dodge_and_the_guard(self):
    """禁呪・凶眼（#851）: 1 秒ごとに、相手がかわす・ガードする割合が value×(武芸＋軍略)÷2 ずつ下がる（上限あり）。"""
    st, foe = TYPES["兵法者"], TYPES["名将"]
    x = 0.0004 * (st["art"] + st["wit"]) / 2
    c = B.DEFAULT_COEF
    self.assertAlmostEqual(B.resolve({"evileye": 0.0004}, st)["evileye"], x)
    me = B.fighter(st, arts={"evileye": 0.0004})
    B._refresh(me, 0.9, c)
    self.assertEqual(me["gaze"], 0)
    B._refresh(me, 10.0, c)
    self.assertAlmostEqual(me["gaze"], 10 * x)
    ev, gd, _ = self.rates(me, B.fighter(foe))  # 疲れたあとの、凶眼がないときの割合
    k = 1 - 10 * x
    ev2, gd2 = ev * k, gd * k
    self.assertGreater(self.hit(me, B.fighter(foe), FixedRng(ev2 + gd2 + 0.001))[0], 0)
    full = self.hit(me, B.fighter(foe), FixedRng(0.999))[0]
    self.assertAlmostEqual(self.hit(me, B.fighter(foe), FixedRng(ev2 + gd2 / 2))[0], full * c["gd_through"])
    self.assertAlmostEqual(self.hit(me, B.fighter(foe), FixedRng(ev2 + 0.001))[0], full * c["gd_through"])
    self.assertEqual(self.hit(me, B.fighter(foe), FixedRng(ev2 - 0.001))[0], 0)
    B._refresh(me, 1e6, c)
    self.assertEqual(me["gaze"], B.EVILEYE_MAX)
    B._clear(me)
    self.assertNotIn("gaze", me)

  def test_siege_heals_on_guard(self):
    """籠城（#860）: 相手の一撃をガードするたびに、最大 HP の value×(防御＋体力)÷2 の割合が戻る。倒れていれば戻らない。"""
    st = TYPES["侍大将"]
    x = 0.0008 * (st["guard"] + st["vit"]) / 2
    self.assertAlmostEqual(B.resolve({"siege": 0.0008}, st)["siege"], x)
    self.assertEqual(B.resolve({"siege": 1.0}, st)["siege"], B.SIEGE_MAX)
    me = B.fighter(TYPES["剣豪"])
    for roll, hp, heals in (("guard", 0.5, True), ("hit", 0.5, False), ("guard", 1e-9, False)):
      left = []
      for arts in ({}, {"siege": 0.0008}):
        op = B.fighter(st, arts=arts)
        op["hp"] = op["hp_max"] * hp
        ev, gd, _ = self.rates(me, op)
        self.hit(me, op, FixedRng(ev + gd / 2 if roll == "guard" else 0.999))
        left.append(op["hp"])
      self.assertAlmostEqual(left[1] - left[0], op["hp_max"] * x if heals else 0)
    op = B.fighter(st, arts={"siege": 0.0008})  # 満タンは超えない
    ev, gd, _ = self.rates(me, op)
    op["fx"]["siege"] = 1.0
    self.hit(me, op, FixedRng(ev + gd / 2))
    self.assertEqual(op["hp"], op["hp_max"])

  def test_frenzy_quickens_when_hurt(self):
    """血風（#860）: 自分の HP が減った割合 × value×(体力＋機動)÷2 だけ、攻撃が速い。満タンなら変わらない。"""
    st, c = TYPES["猛将"], B.DEFAULT_COEF
    x = 0.01 * (st["vit"] + st["mob"]) / 2
    plain, me = B.fighter(st), B.fighter(st, arts={"frenzy": 0.01})
    for left in (1.0, 0.25):
      for f in (plain, me):
        f["hp"] = f["hp_max"] * left
        B._refresh(f, 0.0, c)
      self.assertAlmostEqual(plain["itv"] / me["itv"], 1 + (1 - left) * x)

  def test_omen_lowers_the_best_stat(self):
    """妖変（#860）: 戦いの間、相手のいちばん高い能力（気力・体力を除く）が value×(気力＋軍略)÷2 の割合だけ下がる。"""
    st, foe, c = TYPES["軍師"], TYPES["剣豪"], B.DEFAULT_COEF
    x = 0.003 * (st["spi"] + st["wit"]) / 2
    self.assertEqual(B.resolve({"omen": 1.0}, st)["omen"], B.OMEN_MAX)
    plain, op = B.fighter(foe), B.fighter(foe)
    B._ready(op, [B.fighter(st, arts={"omen": 0.003})])
    for t in (0.0, 30.0):  # 疲れても、下がる割合は同じ
      B._refresh(plain, t, c)
      B._refresh(op, t, c)
      top = max(B.FADE, key=lambda k: foe[k])
      for k in B.FADE:
        self.assertAlmostEqual(op["s"][k], plain["s"][k] * (1 - x if k == top else 1))
    B._clear(op)
    self.assertNotIn("jinx", op)

  def test_wisp_grows_with_each_miss(self):
    """怨火（#860）: かわされるかガードされるたびに、次の一撃が value×(気力＋武力)÷2 ずつ重い（WISP_STACK 回まで）。当たると元に戻る。"""
    st = TYPES["僧兵"]
    x = 0.004 * (st["spi"] + st["might"]) / 2
    base = self.hit(B.fighter(st), B.fighter(TYPES["軍師"]), FixedRng(0.999))[0]
    me = B.fighter(st, arts={"wisp": 0.004})
    for misses in (0, 1, 2, B.WISP_STACK, B.WISP_STACK + 2, 0):
      for k in range(misses):
        op, me["hp"] = B.fighter(TYPES["軍師"]), me["hp_max"]  # 反撃で倒れないように
        ev, gd, _ = self.rates(me, op)
        self.hit(me, op, FixedRng(ev + gd / 2 if k % 2 else ev - 0.001))
      got = self.hit(me, B.fighter(TYPES["軍師"]), FixedRng(0.999))[0]
      self.assertAlmostEqual(got, base * (1 + x * min(misses, B.WISP_STACK)))
    B._clear(me)
    self.assertNotIn("missed", me)

  def test_dusk_dodges_the_first_blows(self):
    """夜陰（#860）: 相手の初めの DUSK_HITS 撃は、残りの割合のうち value×(機動＋見切)÷2 が回避に変わる。"""
    st = TYPES["忍び"]
    x = 0.002 * (st["mob"] + st["sight"]) / 2
    self.assertEqual(B.resolve({"dusk": 1.0}, st)["dusk"], B.DUSK_MAX)
    me, op = B.fighter(TYPES["剣豪"]), B.fighter(st, arts={"dusk": 0.002})
    ev, gd, _ = self.rates(me, op)
    more = ev + (1 - ev) * x
    for k in range(B.DUSK_HITS):  # かわしたものも数える
      self.assertEqual(self.hit(me, op, FixedRng(more - 0.001))[0], 0, k)
    self.assertGreater(self.hit(me, op, FixedRng(ev + 0.001))[0], 0)
    me = B.fighter(TYPES["剣豪"])
    self.assertGreater(self.hit(me, op, FixedRng(more + 0.001))[0], 0)  # 別の相手には、また初めから

  def test_thunder_falls_every_period(self):
    """禁呪・八雷（#860）: THUNDER_PERIOD 秒ごとに value×(気力＋軍略)÷2 のダメージ。護法の守りは引き受ける。倒れた側は落とせない。"""
    st = TYPES["軍師"]
    x = 0.9 * (st["spi"] + st["wit"]) / 2
    self.assertAlmostEqual(B.resolve({"thunder": 0.9}, st)["thunder"], x)
    me, op = B.fighter(st, arts={"thunder": 0.9}), B.fighter(TYPES["名将"])
    rng = random.Random(0)
    B._thunder(op, me, rng)  # 持っていなければ、何も起きない
    self.assertEqual(me["hp"], me["hp_max"])
    B._thunder(me, op, rng)
    self.assertAlmostEqual(op["hp"], op["hp_max"] - x)
    op["aegis"], hp = x * 2, op["hp"]
    B._thunder(me, op, rng)
    self.assertEqual(op["hp"], hp)
    op["aegis"], me["hp"] = 0, 0
    B._thunder(me, op, rng)
    self.assertEqual(op["hp"], hp)

  def test_thunder_ends_a_duel(self):
    """一騎打ちで、八雷で倒した相手は、同じ回の一撃をかわして反撃することはない。その場で勝ちになる（#860）。"""
    c = B.DEFAULT_COEF
    down = []  # 一撃のときに、どちらかが倒れていたか

    def note(me, op, *_):
      down.append(min(me["hp"], op["hp"]) <= 0)

    for i in (0, 1):
      pair = [B.fighter(TYPES["軍師"]), B.fighter(TYPES["軍師"])]
      pair[i]["fx"]["thunder"] = 1e6
      with mock.patch.object(B, "_strike", side_effect=note):
        got = B.fight(*pair, random.Random(1), c)
      self.assertEqual((got["winner"], got["time"]), (i, B.THUNDER_PERIOD))
    self.assertTrue(down)
    self.assertNotIn(True, down)

  def test_thunder_ends_a_party_fight(self):
    """八雷で大物・主を倒しても、その場で勝ちになる。大物・主の雷は、組の 1 人に落ちる（#860）。"""
    c = B.DEFAULT_COEF
    me = B.fighter(TYPES["名将"])
    me["fx"]["thunder"] = 1e6
    got = B.fight_party([me], B.fighter(TYPES["名将"]), random.Random(1), c)
    self.assertTrue(got["win"])
    self.assertLessEqual(got["time"], B.THUNDER_PERIOD + c["dt"])
    foe = B.fighter(TYPES["名将"])
    foe["fx"]["thunder"] = 1e6
    self.assertFalse(B.fight_party([B.fighter(TYPES["名将"])], foe, random.Random(1), c)["win"])

  def test_jolt_delays_the_foe_once(self):
    """震天（#861）: 初めて当たった一撃で、相手の次の一撃が value×(武力＋武芸)÷2 秒遅れる。戦いに 1 度だけ。かわされたら、次に持ち越す。"""
    st = TYPES["剣豪"]
    x = 0.03 * (st["might"] + st["art"]) / 2
    self.assertAlmostEqual(B.resolve({"jolt": 0.03}, st)["jolt"], x)
    self.assertEqual(B.resolve({"jolt": 1.0}, st)["jolt"], B.JOLT_MAX)
    me, op = B.fighter(st, arts={"jolt": 0.03}), B.fighter(TYPES["名将"])
    ev, gd, _ = self.rates(me, op)
    for roll, wait in ((ev - 0.001, 1.0), (ev + gd / 2, 1.0), (0.999, 1.0 + x), (0.999, 1.0)):
      op["cm"], op["near"], me["hp"] = 1.0, True, me["hp_max"]
      self.hit(me, op, FixedRng(roll))
      self.assertAlmostEqual(op["cm"], wait)
    B._clear(me)
    self.assertNotIn("jolted", me)

  def test_jolt_before_the_foe_closes_in(self):
    """震天（#861）: 縮地で先に攻めて当てても、遅れは消えず、相手が近間に入ったときの最初の一撃が遅れる。"""
    st, c = TYPES["剣豪"], B.DEFAULT_COEF
    waits = []
    for arts in ({}, {"jolt": 0.03}):
      me, op = B.fighter(st, arts=arts), B.fighter(TYPES["名将"])
      B._ready(op, [me])
      B._refresh(op, 0.0, c)
      self.hit(me, op, FixedRng(0.999))
      B._close_in(op, me, c["approach"], c)
      waits.append(op["cm"])
      self.assertNotIn("numb", op)
    self.assertAlmostEqual(waits[1] - waits[0], 0.03 * (st["might"] + st["art"]) / 2)

  def test_shell_softens_the_counter(self):
    """水甲（#861）: かわされたときの反撃と、返刃で受けるダメージが value×(防御＋見切)÷2 の割合だけ軽い。ふつうの一撃は軽くならない。"""
    st = TYPES["名将"]
    x = 0.006 * (st["guard"] + st["sight"]) / 2
    self.assertEqual(B.resolve({"shell": 1.0}, st)["shell"], B.SHELL_MAX)
    op = B.fighter(TYPES["侍大将"], arts={"parry": 0.004})
    ev, gd, _ = self.rates(B.fighter(st), op)
    for roll in (ev - 0.001, ev + gd / 2):
      plain, me = B.fighter(st), B.fighter(st, arts={"shell": 0.006})
      base, got = (self.hit(f, op, FixedRng(roll))[1] for f in (plain, me))
      self.assertGreater(base, 0)
      self.assertAlmostEqual(got, base * (1 - x))
    foe = B.fighter(TYPES["剣豪"])
    hits = [self.hit(foe, B.fighter(st, arts=a), FixedRng(0.999))[0] for a in ({}, {"shell": 0.006})]
    self.assertAlmostEqual(*hits)

  def test_steps_harden_with_time(self):
    """百段（#861）: 1 秒ごとに、受ける一撃が value×(気力＋体力)÷2 の割合ずつ軽くなる（STEPS_MAX まで）。"""
    st, c = TYPES["僧兵"], B.DEFAULT_COEF
    x = 0.0002 * (st["spi"] + st["vit"]) / 2
    for t, cut in ((0.0, 0), (0.9, 0), (10.0, 10 * x), (1e4, B.STEPS_MAX)):
      got = []
      for arts in ({}, {"steps": 0.0002}):
        op = B.fighter(st, arts=arts)
        B._refresh(op, t, c)
        got.append(self.hit(B.fighter(TYPES["剣豪"]), op, FixedRng(0.999))[0])
      self.assertAlmostEqual(got[1], got[0] * (1 - cut))
    B._clear(op)
    self.assertNotIn("climb", op)

  def test_giant_softens_heavy_blows(self):
    """巨体（#861）: 一撃のうち、最大 HP の GIANT_LINE を超える分が value×(防御＋体力)÷2 の割合だけ軽い。軽い一撃は変わらない。"""
    st = TYPES["侍大将"]
    x = 0.005 * (st["guard"] + st["vit"]) / 2
    self.assertAlmostEqual(B.resolve({"giant": 0.005}, st)["giant"], x)
    self.assertEqual(B.resolve({"giant": 1.0}, st)["giant"], B.GIANT_MAX)
    op = B.fighter(st, arts={"giant": 0.005})
    line = op["hp_max"] * B.GIANT_LINE
    self.assertAlmostEqual(B._bulk(op, line / 2), line / 2)
    self.assertAlmostEqual(B._bulk(op, line * 3), line + line * 2 * (1 - x))
    self.assertAlmostEqual(B._bulk(B.fighter(st), line * 3), line * 3)
    me = B.fighter(TYPES["剣豪"])
    me["fx"]["dmg_mul"] = 5
    base = self.hit(me, B.fighter(st), FixedRng(0.999))[0]
    self.assertAlmostEqual(self.hit(me, op, FixedRng(0.999))[0], line + (base - line) * (1 - x))

  def test_tangle_slows_a_missed_blow(self):
    """髪縛（#861）: かわすかガードするたびに、相手の次の一撃までの待ちが value×(軍略＋機動)÷2 の割合だけのびる。当たれば、のびない。"""
    st = TYPES["軍師"]
    x = 0.012 * (st["wit"] + st["mob"]) / 2
    self.assertEqual(B.resolve({"tangle": 1.0}, st)["tangle"], B.TANGLE_MAX)
    op = B.fighter(st, arts={"tangle": 0.012})
    ev, gd, _ = self.rates(B.fighter(TYPES["名将"]), op)
    for roll, k in ((ev - 0.001, 1 + x), (ev + gd / 2, 1 + x), (0.999, 1)):
      me = B.fighter(TYPES["名将"])
      B._refresh(me, 0.0, B.DEFAULT_COEF)
      self.hit(me, op, FixedRng(roll))
      self.assertAlmostEqual(me["cm"], me["itv"] * k)

  def test_mire_slows_the_foe_down(self):
    """足重（#871）: 相手の機動・見切が value×(気力＋軍略)÷2 の割合だけ下がる（MIRE_MAX まで。その戦いの間だけ）。"""
    st, c = TYPES["軍師"], B.DEFAULT_COEF
    x = 0.003 * (st["spi"] + st["wit"]) / 2
    self.assertAlmostEqual(B.resolve({"mire": 0.003}, st)["mire"], x)
    self.assertEqual(B.resolve({"mire": 1.0}, st)["mire"], B.MIRE_MAX)
    me, plain, op = B.fighter(st, arts={"mire": 0.003}), B.fighter(TYPES["忍び"]), B.fighter(TYPES["忍び"])
    B._ready(op, [me])
    for t in (0.0, 10.0):  # 疲れても、同じ割合だけ下がったまま
      B._refresh(plain, t, c)
      B._refresh(op, t, c)
      for k in B.STATS:
        self.assertAlmostEqual(op["s"][k], plain["s"][k] * (1 - x if k in ("mob", "sight") else 1))
    self.assertLess(self.rates(me, op)[0], self.rates(me, plain)[0])  # かわしにくい
    B._clear(op)
    self.assertNotIn("mired", op)

  def test_laugh_spoils_crits_and_reads(self):
    """哄笑（#871）: 相手の一撃が当たっても、value×(武芸＋軍略)÷2 の割合で、会心にも読み打ちにもならない。ふつうの一撃は変わらない。"""
    st = TYPES["兵法者"]
    self.assertAlmostEqual(B.resolve({"laugh": 0.002}, st)["laugh"], 0.002 * (st["art"] + st["wit"]) / 2)
    self.assertEqual(B.resolve({"laugh": 1.0}, st)["laugh"], B.LAUGH_MAX)
    me = B.fighter(TYPES["軍師"])
    foes = [B.fighter(st, arts=a) for a in ({}, {"laugh": 1.0})]
    ev, gd, rd = self.rates(me, foes[0])
    c = B.DEFAULT_COEF

    class Rolls:
      """決めた順に出る乱数（最後の値を、繰り返す）。"""

      def __init__(self, *xs):
        self.xs = list(xs)

      def random(self):
        return self.xs.pop(0) if len(self.xs) > 1 else self.xs[0]

    normal = self.hit(me, foes[0], Rolls(0.9999, 0.9999))[0]
    read = ev + gd + rd / 2
    for rolls, k in (((0.9999, 0.0), c["crit_mul"]), ((read, 0.9999), c["read_mul"])):
      self.assertAlmostEqual(self.hit(me, foes[0], Rolls(*rolls))[0], normal * k)
      self.assertAlmostEqual(self.hit(me, foes[1], Rolls(*rolls, 0.0))[0], normal)  # 笑い声で、急所を外す
      self.assertAlmostEqual(self.hit(me, foes[1], Rolls(*rolls, 0.9999))[0], normal * k)  # 効かないこともある
    self.assertAlmostEqual(self.hit(me, foes[1], Rolls(0.9999, 0.9999, 0.0))[0], normal)

  def test_iron_blunts_guarded_and_read_hits(self):
    """鉄身（#883）: ガードして通ってくるダメージと読み打ちが、value×(防御＋見切)÷2 の割合（IRON_MAX まで）だけ軽い。"""
    st = TYPES["名将"]
    self.assertAlmostEqual(B.resolve({"iron": 0.005}, st)["iron"], 0.005 * (st["guard"] + st["sight"]) / 2)
    self.assertEqual(B.resolve({"iron": 1.0}, st)["iron"], B.IRON_MAX)
    x = B.fighter(st, arts={"iron": 0.005})["fx"]["iron"]
    c = B.DEFAULT_COEF
    for arts in ({}, {"quake": 0.006}):  # 地鳴で余分に通る分も軽い
      ev, gd, rd = self.rates(B.fighter(TYPES["剣豪"], arts=arts), B.fighter(st))

      def damage(iron: dict, *rolls: float) -> float:
        me, op = B.fighter(TYPES["剣豪"], arts=arts), B.fighter(st, arts=iron)  # noqa: B023
        return self.hit(me, op, mock.Mock(random=mock.Mock(side_effect=[*rolls, 0.9999])))[0]

      normal = damage({}, 0.9999, 0.9999)
      self.assertAlmostEqual(damage({"iron": 0.005}, 0.9999, 0.9999), normal)  # ふつうに当たった一撃は、軽くならない
      guard, read = (ev + gd / 2,), (ev + gd + rd / 2, 0.9999)
      self.assertAlmostEqual(damage({}, *read), normal * c["read_mul"])
      self.assertGreaterEqual(damage({}, *guard), normal * c["gd_through"] - 1e-9)
      for rolls in (guard, read):
        self.assertAlmostEqual(damage({"iron": 0.005}, *rolls), damage({}, *rolls) * (1 - x))

  def test_bob_sharpens_the_next_strike(self):
    """浮沈（#883）: 相手の一撃をかわすかガードすると、次の一撃だけ会心の割合が value×(武芸＋軍略)÷2（BOB_MAX まで）上がる。"""
    st = TYPES["兵法者"]
    x = 0.01 * (st["art"] + st["wit"]) / 2
    self.assertAlmostEqual(B.resolve({"bob": 0.01}, st)["bob"], min(B.BOB_MAX, x))
    self.assertEqual(B.resolve({"bob": 1.0}, st)["bob"], B.BOB_MAX)
    ev, gd, _ = self.rates(B.fighter(TYPES["剣豪"]), B.fighter(st))
    x, crit = 0.005 * (st["art"] + st["wit"]) / 2, B.DEFAULT_COEF["crit"] * st["wit"]

    def rolls(*xs):
      return mock.Mock(random=mock.Mock(side_effect=[*xs, 0.9999]))

    def after(r: float, *crits: float, times: int = 1) -> list[float]:
      """相手の攻め（乱数 r）を times 回受けたあと、続けて攻めたときのダメージ。"""
      me, op = B.fighter(st, arts={"bob": 0.005}), B.fighter(TYPES["剣豪"])
      for _ in range(times):
        self.hit(op, me, rolls(r, 0.9999))
        me["hp"], op["missed"] = me["hp_max"], 0
      out = []
      for y in crits:
        op["hp"] = op["hp_max"]
        out.append(self.hit(me, op, rolls(0.9999, y))[0])
      return out

    mul = B.DEFAULT_COEF["crit_mul"]
    normal = after(0.9999, 0.9999)[0]
    self.assertAlmostEqual(after(0.9999, crit + 0.001)[0], normal)  # 当たったときは、付かない
    for r in (ev / 2, ev + gd / 2):  # かわす・ガードする
      first, second = after(r, crit + x - 0.001, crit + x - 0.001)
      self.assertAlmostEqual(first, normal * mul)
      self.assertAlmostEqual(second, normal)  # 次の一撃だけ
      self.assertAlmostEqual(after(r, crit + x + 0.001, times=2)[0], normal)  # 重ねて貯まらない
    me = B.fighter(st, arts={"bob": 0.005})
    me["hp"] = 0.001
    self.hit(B.fighter(TYPES["剣豪"]), me, rolls(ev + gd / 2))  # ガードしても倒れたら、付かない
    self.assertLess(me["hp"], 0)
    self.assertNotIn("bob", me.get("ready", {}))

  def test_hook_makes_the_next_strike_sure(self):
    """逆鉤（#885）: 一撃が当たると、value×(武芸＋武力)÷2 の割合（HOOK_MAX まで）で、次の一撃がかわされず、ガードもされない。"""
    st = TYPES["剣豪"]
    x = 0.005 * (st["art"] + st["might"]) / 2
    self.assertAlmostEqual(B.resolve({"hook": 0.005}, st)["hook"], x)
    self.assertEqual(B.resolve({"hook": 1.0}, st)["hook"], B.HOOK_MAX)
    ev, gd, rd = self.rates(B.fighter(st), B.fighter(TYPES["兵法者"]))

    def strikes(*turns: tuple, hp: float | None = None) -> list[float]:
      """turns（1 撃ごとの乱数）のとおりに続けて攻めたときの、1 撃ずつのダメージ。"""
      me, op = B.fighter(st, arts={"hook": 0.005}), B.fighter(TYPES["兵法者"])
      out = []
      for t in turns:
        op["hp"], me["hp"] = hp or op["hp_max"], me["hp_max"]
        out.append(self.hit(me, op, mock.Mock(random=mock.Mock(side_effect=[*t, 0.9999])))[0])
      self.assertEqual("hook" in me.get("ready", {}), out[-1] > 0 and op["hp"] > 0)  # 当たって、倒していないとき
      return out

    normal = strikes((0.9999, 0.9999))[0]
    dodge, guard, hit = ev / 2, ev + gd / 2, (0.9999, 0.9999)
    self.assertGreater(guard, rd)  # 捕らえたあとは、この乱数がふつうの一撃になる
    self.assertAlmostEqual(strikes(hit, (x - 0.001, guard, 0.9999))[1], normal)  # ガードされない
    self.assertEqual(strikes(hit, (x + 0.001, dodge))[1], 0)  # 捕らえられないこともある
    self.assertGreater(strikes(hit, (x - 0.001, dodge, 0.9999))[1], 0)  # かわされない
    self.assertEqual(strikes((dodge,), (dodge,)), [0, 0])  # 当たらなければ、捕らえない
    self.assertEqual(strikes(hit, (x + 0.001, dodge), (dodge,))[2], 0)  # 使うのは、次の一撃だけ
    strikes(hit, hp=0.001)  # 倒したら、付かない

  def test_ascend_sharpens_with_time(self):
    """禁呪・験力（#871）: 1 秒ごとに、会心の出る割合が value×(気力＋体力)÷2 ずつ上がる（ASCEND_MAX まで）。"""
    st, c = TYPES["僧兵"], B.DEFAULT_COEF
    x = 0.0002 * (st["spi"] + st["vit"]) / 2
    for t, up in ((0.0, 0), (0.9, 0), (10.0, 10 * x), (1e4, B.ASCEND_MAX)):
      me = B.fighter(st, arts={"ascend": 0.0002})
      B._refresh(me, t, c)
      self.assertAlmostEqual(me["gnosis"], up)
    me, plain, op = B.fighter(st, arts={"ascend": 0.0002}), B.fighter(st), B.fighter(TYPES["剣豪"])
    for f in (me, plain):
      B._refresh(f, 30.0, c)
    crit = c["crit"] * plain["s"]["wit"]

    class Late:
      """当たる一撃（0.9999）のあと、会心の抽選だけ roll になる乱数。"""

      def __init__(self, roll):
        self.xs = [0.9999, roll]

      def random(self):
        return self.xs.pop(0) if len(self.xs) > 1 else self.xs[0]

    base = self.hit(plain, op, Late(0.9999))[0]
    self.assertAlmostEqual(self.hit(plain, op, Late(crit + 15 * x))[0], base)
    self.assertAlmostEqual(self.hit(me, op, Late(crit + 15 * x))[0], base * c["crit_mul"])
    B._clear(me)
    self.assertNotIn("gnosis", me)

  def test_gulp_finishes_a_weak_foe(self):
    """呑舟（#872）: 一撃が当たったとき、相手の残り HP が value×(防御＋見切)÷2 の割合（GULP_MAX まで）以下なら、そのまま倒す。"""
    st = TYPES["名将"]
    self.assertAlmostEqual(B.resolve({"gulp": 0.001}, st)["gulp"], 0.001 * (st["guard"] + st["sight"]) / 2)
    self.assertEqual(B.resolve({"gulp": 1.0}, st)["gulp"], B.GULP_MAX)

    class Same:
      def __init__(self, x):
        self.x = x

      def random(self):
        return self.x

    foe = TYPES["侍大将"]
    plain, me = B.fighter(st), B.fighter(st, arts={"gulp": 1.0})
    op = B.fighter(foe)
    dmg = self.hit(plain, op, Same(0.9999))[0]
    line = op["hp_max"] * B.GULP_MAX
    for hp, me_, left in ((line + dmg + 1, me, line + 1), (line + dmg - 1, me, 0), (line + dmg - 1, plain, line - 1)):
      op = B.fighter(foe)
      op["hp"] = hp
      op["aegis"] = 0.0
      self.hit(me_, op, Same(0.9999))
      self.assertAlmostEqual(op["hp"], left)
    op = B.fighter(foe, arts={"undying": 1.0})  # 不屈なら、耐えることがある
    op["hp"] = line + dmg - 1
    self.hit(me, op, Same(0.9999))
    self.assertGreater(op["hp"], 0)  # 割合は 1 までなので、必ず耐える
    op = B.fighter(foe, arts={"undying": 1.0})  # その一撃だけで倒れるところを不屈で耐えたら、続けて飲み込まれない
    op["hp"] = 5.0
    self.hit(me, op, Same(0.9999))
    self.assertEqual((op["hp"], op["guts"]), (5.0, 0))
    op = B.fighter(foe, arts={"mirror": 1.0})  # 相手の水鏡で自分が倒れたら、飲み込めない
    op["hp"], weak = line + dmg - 1, B.fighter(st, arts={"gulp": 1.0})
    weak["hp"] = 1.0
    self.hit(weak, op, Same(0.9999))
    self.assertLessEqual(weak["hp"], 0)
    self.assertGreater(op["hp"], 0)
    for ward in (100.1, 133.7, 177.3, 199.9):  # 護法の守りが残っていても、必ず倒す
      for hp in (71.3, 88.7, 101.9):
        op = B.fighter(foe)
        op["hp"], op["aegis"] = hp, dmg + ward
        self.hit(me, op, Same(0.9999))
        self.assertLessEqual(op["hp"], 0)
    op = B.fighter(foe)  # かわされたら、飲み込めない
    op["hp"] = 1.0
    self.hit(me, op, Same(0.0))
    self.assertEqual(op["hp"], 1.0)

  def test_leaf_heals_once_at_half(self):
    """葉隠（#872）: HP が半分を切ったとき、最大 HP の value×(見切＋機動)÷2 の割合が戻る（LEAF_MAX まで。戦いに 1 度）。"""
    st, rng = TYPES["忍び"], random.Random(1)
    x = 0.001 * (st["sight"] + st["mob"]) / 2
    self.assertAlmostEqual(B.resolve({"leaf": 0.001}, st)["leaf"], x)
    self.assertEqual(B.resolve({"leaf": 1.0}, st)["leaf"], B.LEAF_MAX)
    f = B.fighter(st, arts={"leaf": 0.001})
    top = f["hp_max"]
    B._hurt(f, top * 0.5, rng)  # ちょうど半分では、まだ効かない
    self.assertAlmostEqual(f["hp"], top * 0.5)
    B._hurt(f, top * 0.1, rng)
    self.assertAlmostEqual(f["hp"], top * (0.4 + x))
    f["hp"] = top * 0.6
    B._hurt(f, top * 0.2, rng)  # 戦いに 1 度だけ
    self.assertAlmostEqual(f["hp"], top * 0.4)
    B._clear(f)
    self.assertNotIn("leafed", f)
    B._hurt(f, top * 0.1, rng)  # 半分より少ない HP で始めた戦いでは、効かない
    self.assertAlmostEqual(f["hp"], top * 0.3)
    # 相手の吸命と自分の水鏡は、戻る前の減った分で数える
    f, me = B.fighter(st, arts={"leaf": 0.001, "mirror": 0.002}), B.fighter(TYPES["侍大将"], arts={"leech": 0.002})
    f["hp"], me["hp"] = top * 0.52, me["hp_max"] * 0.5
    before = me["hp"]
    B._land(me, f, top * 0.1, rng)
    self.assertAlmostEqual(f["hp"], top * (0.42 + x))
    self.assertAlmostEqual(me["hp"], before + top * 0.1 * (me["fx"]["leech"] - f["fx"]["mirror"]))
    f = B.fighter(st, arts={"leaf": 0.001})
    B._hurt(f, top * 2, rng)  # 倒れたら、戻らない
    self.assertLessEqual(f["hp"], 0)

  def test_chill_slows_the_foe_with_each_hit(self):
    """禁呪・霜枯（#861）: 一撃が当たるたびに、相手の攻撃間隔が value×(気力＋体力)÷2 の割合ずつのびる（CHILL_MAX まで）。"""
    st, c = TYPES["猛将"], B.DEFAULT_COEF
    x = 0.006 * (st["spi"] + st["vit"]) / 2
    me, op = B.fighter(st, arts={"chill": 0.006}), B.fighter(TYPES["名将"])
    B._refresh(op, 0.0, c)
    base = op["itv"]
    ev, gd, _ = self.rates(me, op)
    self.hit(me, op, FixedRng(ev + gd / 2))  # ガードされると、のびない
    self.assertNotIn("frost", op)
    for n in range(1, 6):
      op["hp"] = op["hp_max"]
      self.hit(me, op, FixedRng(0.999))
      B._refresh(op, 0.0, c)
      self.assertAlmostEqual(op["itv"], base * (1 + min(B.CHILL_MAX, n * x)))
    B._clear(op)
    self.assertNotIn("frost", op)

  def test_mimic_copies_the_best_stat(self):
    """禁呪・写身（#860）: 相手のいちばん高い能力（気力・体力を除く）の value×(軍略＋武芸)÷2 の割合を、自分の同じ能力に足す。"""
    st, foe, c = TYPES["兵法者"], TYPES["侍大将"], B.DEFAULT_COEF
    x = 0.0035 * (st["wit"] + st["art"]) / 2
    self.assertEqual(B.resolve({"mimic": 1.0}, st)["mimic"], B.MIMIC_MAX)
    plain, me = B.fighter(st), B.fighter(st, arts={"mimic": 0.0035})
    B._ready(me, [B.fighter(foe)])
    top = max(B.FADE, key=lambda k: foe[k])
    B._refresh(plain, 0.0, c)
    B._refresh(me, 0.0, c)
    for k in B.FADE:
      self.assertAlmostEqual(me["s"][k], plain["s"][k] + (foe[k] * x if k == top else 0))
    self.assertEqual(me["hp_max"], plain["hp_max"])
    B._refresh(plain, 40.0, c)
    B._refresh(me, 40.0, c)
    self.assertAlmostEqual(me["s"][top] / plain["s"][top], 1 + foe[top] * x / st[top])  # 疲れは同じように効く
    B._clear(me)
    self.assertNotIn("mimic", me)

  def test_aegis_takes_the_damage_first(self):
    """護法（#767）: 戦いの初めに、最大 HP の value×(気力＋機動)÷2 の守りが付き、ダメージを先に引き受ける。戦いごとに付け直す。"""
    me = TYPES["僧兵"]
    x = 0.001 * (me["spi"] + me["mob"]) / 2
    f = B.fighter(me, arts={"aegis": 0.001})
    B._ready(f, [])
    self.assertAlmostEqual(f["aegis"], x * f["hp_max"])
    ward, top = f["aegis"], f["hp"]
    B._hurt(f, ward / 2, random.Random(0))
    self.assertEqual(f["hp"], top)
    B._hurt(f, ward, random.Random(0))  # 残った守りを超えた分だけ、生命が減る
    self.assertAlmostEqual(f["hp"], top - ward / 2)
    self.assertEqual(f["aegis"], 0)
    B._clear(f)
    self.assertNotIn("aegis", f)
    B._ready(f, [])
    self.assertAlmostEqual(f["aegis"], ward)
    self.assertEqual(B.fighter(me, arts={"aegis": 1.0})["fx"]["aegis"], B.AEGIS_MAX)

  def test_own_aura_works_alone(self):
    """禁呪は、持ち主だけで戦うときも自分に効く。"""
    f = B.fighter(TYPES["名将"], arts={"barrier": 0.004})
    self.assertGreater(f["fx"]["ward"], 0)

  def test_regen_heals_up_to_max(self):
    """甘露の戻り: 1 秒ごとに最大 HP の value÷75×(気力＋体力)÷2 の割合だけ戻る（最大 HP まで）。"""
    f = B.fighter(TYPES["僧兵"], arts={"nectar": 0.006})
    self.assertAlmostEqual(f["fx"]["regen"], 0.006 / 75 * (TYPES["僧兵"]["spi"] + TYPES["僧兵"]["vit"]) / 2)
    f["cm"] = 0.0
    f["hp"] = f["hp_max"] - 1
    for _ in range(100):
      B._tick(f, 0.1, random.Random(0))
    self.assertEqual(f["hp"], f["hp_max"])


class BoonTest(unittest.TestCase):
  """加護の効き方（#684）: 戦いの初めから BOON_PERIOD 秒ごとに 1 度発動する。"""

  hit = ArtTest.hit
  rates = ArtTest.rates

  def test_boons_come_every_period(self):
    c = B.DEFAULT_COEF
    due = [round(k * c["dt"], 1) for k in range(0, 201) if B._due(k * c["dt"], B.BOON_PERIOD, c)]
    self.assertEqual(due, [5.0, 10.0, 15.0, 20.0])  # 0 秒は数えない。回数の上限はない

  def armed(self, kind: str, **boons: float) -> dict:
    """型 kind の fighter に、数に直したあとの加護の効き（{効き方: x}）を持たせる。"""
    f = B.fighter(TYPES[kind])
    f["boons"] = boons
    return f

  def test_boons_scale_with_the_stat_above_the_base(self):
    """効きは value × (道場の能力 − BOON_BASE)。割合のものは 1 まで。BOON_BASE 以下の能力では効かない。"""
    st = dict(TYPES["剣豪"], might=80, sight=200, vit=40)
    got = B.resolve_boons({"power": 0.01, "flow": 0.02, "mend": 0.001}, st)
    self.assertEqual(set(got), {"power", "flow"})
    self.assertAlmostEqual(got["power"], 0.01 * (80 - B.BOON_BASE))
    self.assertEqual(got["flow"], 1.0)
    self.assertAlmostEqual(B.fighter(st, boons={"power": 0.01})["boons"]["power"], 0.01 * (80 - B.BOON_BASE))

  def test_team_boons_take_the_largest(self):
    """疾風・気合は組の中で一番大きい効きだけ。自分の加護より組の効きが大きければ、そちらが効く。"""
    lo, hi = dict(TYPES["剣豪"], mob=60), dict(TYPES["剣豪"], mob=90, might=90)
    team = B.boon_aura([(lo, {"haste": 0.04}), (hi, {"haste": 0.04, "power": 0.01})])
    self.assertEqual(set(team), {"haste"})
    self.assertAlmostEqual(team["haste"], 0.04 * (90 - B.BOON_BASE))
    self.assertAlmostEqual(B.fighter(lo, boons={"haste": 0.04}, team=team)["boons"]["haste"], team["haste"])

  def test_power_makes_the_next_strike_heavier_once(self):
    me = self.armed("剣豪", power=1.0)
    base = self.hit(B.fighter(TYPES["剣豪"]), B.fighter(TYPES["名将"]), FixedRng(0.999))[0]
    B._boon(me)
    self.assertAlmostEqual(self.hit(me, B.fighter(TYPES["名将"]), FixedRng(0.999))[0], base * 2)  # 1 + x 倍
    self.assertAlmostEqual(self.hit(me, B.fighter(TYPES["名将"]), FixedRng(0.999))[0], base)  # 1 回だけ
    B._boon(me)
    B._boon(me)  # 重ねて貯めない
    self.hit(me, B.fighter(TYPES["名将"]), FixedRng(0.999))
    self.assertAlmostEqual(self.hit(me, B.fighter(TYPES["名将"]), FixedRng(0.999))[0], base)

  def test_feint_hits_as_a_read_strike(self):
    """奇策: かわされず、ガードされず、読み打ち（1.36 倍）になる。"""
    me, op = self.armed("軍師", feint=1.0), B.fighter(TYPES["名将"])
    ev, gd, rd = self.rates(me, op)
    read = self.hit(B.fighter(TYPES["軍師"]), op, SeqRng(ev + gd + rd / 2, 0.999))[0]  # 読み打ち、会心なし
    B._boon(me)
    got = self.hit(me, B.fighter(TYPES["名将"]), SeqRng(0.0, 0.0, 0.999))[0]  # かわされるはずの乱数でも
    self.assertAlmostEqual(got, read)
    self.assertEqual(self.hit(me, B.fighter(TYPES["名将"]), FixedRng(0.0))[0], 0)  # 1 回だけ（次はかわされる）

  def test_adamant_cancels_the_next_hit_not_a_dodged_one(self):
    me = self.armed("名将", adamant=1.0)
    B._boon(me)
    self.hit(B.fighter(TYPES["剣豪"]), me, FixedRng(0.0))  # かわした一撃では使わない
    self.assertEqual(self.hit(B.fighter(TYPES["剣豪"]), me, FixedRng(0.999))[0], 0)
    self.assertGreater(self.hit(B.fighter(TYPES["剣豪"]), me, FixedRng(0.999))[0], 0)  # 1 回だけ

  def test_flow_turns_aside_a_hit_and_delays_the_foe(self):
    """流水: かわさなかった一撃を受け流し（反撃はしない）、相手の待ちを FLOW_DELAY 秒のばす。"""
    me, foe = self.armed("忍び", flow=1.0), B.fighter(TYPES["剣豪"])
    B._boon(me)
    self.assertGreater(self.hit(foe, me, FixedRng(0.0))[1], 0)  # かわした一撃では使わない（反撃が入る）
    self.assertIn("flow", me["ready"])
    self.assertEqual(self.hit(foe, me, SeqRng(0.999, 0.0)), (0, 0))  # 当たらず、反撃もない
    self.assertAlmostEqual(foe["cm"], foe["itv"] + B.FLOW_DELAY)
    self.assertNotIn("flow", me["ready"])

  def test_flurry_and_mend(self):
    me = self.armed("僧兵", flurry=1.0)
    B._boon(me)
    self.hit(me, B.fighter(TYPES["名将"]), FixedRng(0.999))
    self.assertEqual(me["cm"], 0)  # この一撃のあと、すぐにもう一撃
    self.hit(me, B.fighter(TYPES["名将"]), FixedRng(0.999))
    self.assertEqual(me["cm"], me["itv"])  # 1 回だけ
    me = self.armed("僧兵", mend=0.05)
    me["hp"] = me["hp_max"] / 2
    B._boon(me)
    self.assertAlmostEqual(me["hp"], me["hp_max"] * 0.55)

  def test_haste_and_spirit_pile_up(self):
    """疾風・気合（#774）: 発動のたびに、攻撃が速く・一撃が重くなっていく。"""
    c, me = B.DEFAULT_COEF, self.armed("僧兵", haste=0.5)
    base = me["itv"]
    for n in (1, 2, 3):
      B._boon(me)
      B._refresh(me, 0.0, c)
      self.assertAlmostEqual(me["itv"], base / (1 + 0.5 * n))
    me = self.armed("僧兵", spirit=0.5)
    base = self.hit(B.fighter(TYPES["僧兵"]), B.fighter(TYPES["名将"]), FixedRng(0.999))[0]
    for n in (1, 2, 3):
      B._boon(me)
      self.assertAlmostEqual(self.hit(me, B.fighter(TYPES["名将"]), FixedRng(0.999))[0], base * (1 + 0.5 * n))

  def test_boons_change_fights_and_do_not_stay(self):
    """加護で戦いの結果が変わり、戦いのあとに残らない（積み重なった疾風・気合も。#774）。"""
    plain = [B.fight(B.fighter(TYPES["剣豪"]), B.fighter(TYPES["名将"]), random.Random(i))["time"] for i in range(20)]
    a = [self.armed("剣豪", power=1.0, haste=0.5, spirit=0.5) for _ in range(20)]
    boon = [B.fight(x, B.fighter(TYPES["名将"]), random.Random(i))["time"] for i, x in enumerate(a)]
    self.assertNotEqual(plain, boon)
    self.assertFalse(any(k in x for x in a for k in ("ready", "haste", "spirit")))
    party = [self.armed("剣豪", haste=0.5, spirit=0.5), self.armed("名将", adamant=1.0, spirit=0.5)]
    B.fight_party(party, B.fighter(TYPES["猛将"]), random.Random(0))
    self.assertFalse(any(k in x for x in party for k in ("ready", "haste", "spirit")))


@unittest.skipUnless(os.environ.get("CRYEPIS_SLOW_TESTS"), "遅いテスト。CRYEPIS_SLOW_TESTS=1 で動かす")
class BalanceTest(unittest.TestCase):
  """強さの調整そのもの（実際に戦わせて勝率を見る）。係数を変えたら変わるので、ふだんの CI では動かさない。
  調整するときに、battle_sim と合わせて CRYEPIS_SLOW_TESTS=1 で動かす。"""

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

  def wins(self, arts: dict, me: str, op: str, n: int = 300) -> int:
    win = 0
    for s in range(n):
      fa, fb = B.fighter(TYPES[me], arts=arts), B.fighter(TYPES[op])
      if s % 2:
        win += B.fight(fa, fb, random.Random(s))["winner"] == 0
      else:
        win += B.fight(fb, fa, random.Random(s))["winner"] == 1
    return win

  def test_each_art_helps_its_type(self):
    """どの戦法も、元の型のもののふが持てば勝ちやすくなる（season.json の値で）。"""
    for t in WORLD["season"]["tactics"]["list"].values():
      me = ART_OWNER[t["effect"]]
      self.assertGreater(self.wins({t["effect"]: t["value"]}, me, "侍大将"), self.wins({}, me, "侍大将"), t["effect"])


if __name__ == "__main__":
  unittest.main()
