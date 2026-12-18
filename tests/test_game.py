"""ゲームの進め方（scripts/game.py）のテスト: 能力とスキル・道場・戦い・依頼と高札・旅・状態の読み書き・総当たりの番付。"""

import collections
import copy
import json
import math
import random
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import battle as B  # noqa: E402
import game  # noqa: E402
import world as W  # noqa: E402

WORLD = W.load_world()
DAY = date(2027, 1, 1)
TOWN = WORLD["starts"][0]


def hero(hid: str = "h1", **change) -> dict:
  state = game.new_state(WORLD, hid, "試し")
  state.update(change)
  return state


def day_of(state: dict, seed: int = 0, guild: dict | None = None) -> game.Day:
  return game.Day(WORLD, state, DAY, random.Random(seed), guild)


def monster(mtype: str = "swordsman") -> dict:
  return next(m for m in WORLD["monsters"].values() if m["type"] == mtype)


def flat(stat: str, value: int) -> dict:
  return {"stat": stat, "kind": "flat", "value": value}


def rate(stat: str, value: int) -> dict:
  return {"stat": stat, "kind": "rate", "value": value}


class StatsTest(unittest.TestCase):
  def test_random_stats_split_the_total(self):
    total = WORLD["season"]["hero"]["total"]
    for hid in ("h1", "h2", "abc"):
      s = game.random_stats(WORLD, hid)
      self.assertEqual(set(s), set(B.STATS))
      self.assertEqual(sum(s.values()), total)
      self.assertTrue(all(type(v) is int and v >= 0 for v in s.values()))
      self.assertTrue(game.stats_ok(WORLD, s))
    self.assertEqual(game.random_stats(WORLD, "h1"), game.random_stats(WORLD, "h1"))  # ID で決まる
    self.assertNotEqual(game.random_stats(WORLD, "h1"), game.random_stats(WORLD, "h2"))

  def test_random_stats_vary(self):
    """配分はばらつく（平均は 50 で、100 を超える能力も、10 に満たない能力も出る）。"""
    values = [v for i in range(200) for v in game.random_stats(WORLD, f"x{i}").values()]
    self.assertAlmostEqual(sum(values) / len(values), 50)
    self.assertTrue(max(values) > 100 and min(values) < 10)

  def test_random_stats_keep_the_cap(self):
    """1 つの能力は hero.stat_max まで。超えた分はほかの能力に配り直し、合計は total のまま。"""
    cap = WORLD["season"]["hero"]["stat_max"]
    for i in range(3000):
      s = game.random_stats(WORLD, f"x{i}")
      self.assertLessEqual(max(s.values()), cap)
      self.assertEqual(sum(s.values()), WORLD["season"]["hero"]["total"])
    world = copy.deepcopy(WORLD)
    world["season"]["hero"]["stat_max"] = 60  # 小さい上限でも配りきれる
    for i in range(300):
      s = game.random_stats(world, f"x{i}")
      self.assertLessEqual(max(s.values()), 60)
      self.assertEqual(sum(s.values()), 400)
    world["season"]["hero"]["stat_max"] = 50  # 8 × 50 = 400: 全部 50
    self.assertEqual(set(game.random_stats(world, "h1").values()), {50})

  def test_stats_ok(self):
    s = game.random_stats(WORLD, "h1")
    self.assertFalse(game.stats_ok(WORLD, {**s, "spi": s["spi"] + 1}))  # 合計が違う
    self.assertFalse(game.stats_ok(WORLD, {k: v for k, v in s.items() if k != "spi"}))
    self.assertFalse(game.stats_ok(WORLD, {**s, "spi": float(s["spi"])}))
    self.assertFalse(game.stats_ok(WORLD, None))

  def test_skills_add_to_the_stats(self):
    state = hero(stats={k: 50 for k in B.STATS})
    state["skills"] += [flat("might", 10), rate("might", 20)]  # 同じ能力も重ねて付く（#576）
    s = game.stats(WORLD, state)
    self.assertEqual(s["might"], 50 + 10 + 10)  # +10 と、もとの 50 の 20%
    self.assertEqual(s["max_hp"], B.max_hp({"vit": 50}))
    state["skills"].append(flat("vit", 20))
    self.assertEqual(game.stats(WORLD, state)["max_hp"], B.max_hp({"vit": 70}))
    self.assertEqual(state["stats"]["might"], 50)  # 状態の能力は変えない

  def test_skill_gain_and_text(self):
    state = hero(stats={k: 50 for k in B.STATS} | {"wit": 20, "sight": 80})
    self.assertEqual(game.skill_gain(state, flat("wit", 15)), 15)
    self.assertEqual(game.skill_gain(state, rate("wit", 30)), 6)
    self.assertEqual(game.skill_gain(state, rate("sight", 30)), 24)
    self.assertEqual(game.skill_gain(state, None), 0)
    self.assertEqual(game.skill_text(WORLD, flat("wit", 15)), "軍略 +15")
    self.assertEqual(game.skill_text(WORLD, rate("sight", 5)), "見切 +5%")

  def test_tactics_do_not_raise_stats_but_reach_the_fighter(self):
    """戦法（#574）は能力を上げず、fighter に入る。禁呪（結界・甘露）は持ち主の能力で決まり、組の全員に効く（#584）。"""
    state = hero(tactics=["barrier", "undying"])
    st = game.stats(WORLD, state)
    self.assertEqual(st["guard"], state["stats"]["guard"])
    self.assertEqual(game.tactic_effects(WORLD, state), {"barrier": 0.008, "undying": 0.008})
    other = hero("h2")
    me, mate = game.team_fighters(WORLD, [state, other])
    g = 0.008 * (st["guard"] + st["sight"]) / 2
    self.assertAlmostEqual(mate["s0"]["guard"], game.stats(WORLD, other)["guard"] * (1 + g))
    self.assertAlmostEqual(me["guts"], min(1.0, 0.008 * (st["vit"] + st["mob"]) / 2))
    self.assertEqual(mate["guts"], 0)

  def test_effects_are_gathered_by_kind(self):
    """戦法の効きは、効き方ごとにまとめる（battle.ART_CAPS で止める）。"""
    self.assertEqual(game.tactic_effects(WORLD, hero(tactics=["wall", "focus"])), {"wall": 0.008, "focus": 0.00008})
    self.assertEqual(game.tactic_effects(WORLD, hero(tactics=["nothing"])), {})

  def test_title_pool_follows_the_stats(self):
    """二つ名の候補: 突出型（top_min 以上）→ 平らな型（flat_max 以下）→ いちばん高い能力の順。"""
    titles = WORLD["season"]["titles"]
    base = dict.fromkeys(B.STATS, 40)
    self.assertEqual(game.title_pool(WORLD, base | {"wit": 140, "spi": 90}), titles["top"]["wit"])  # 突出型が先
    self.assertEqual(game.title_pool(WORLD, base | {"wit": 120, "spi": 130}), titles["stat"]["spi"])
    self.assertEqual(game.title_pool(WORLD, base | {"guard": 70}), titles["flat"])  # 平らな型
    self.assertEqual(game.title_pool(WORLD, base | {"guard": 71}), titles["stat"]["guard"])
    self.assertEqual(game.title_pool(WORLD, base | {"art": 85, "vit": 85}), titles["stat"]["art"])  # 同じ値は能力の順

  def test_hero_titles_do_not_overlap(self):
    """名簿の順に、まだ使われていない最初の候補。手で付けた名（空なら二つ名なし）はそのまま。後ろに足しても前は変わらない。"""
    rows = [{"id": f"h{i}"} for i in range(1, 31)]
    titles = game.hero_titles(WORLD, rows)
    self.assertEqual(len(set(titles.values())), 30)
    for r in rows:
      self.assertIn(titles[r["id"]], game.title_pool(WORLD, game.random_stats(WORLD, r["id"])))
    more = game.hero_titles(WORLD, [*rows, {"id": "h31"}])
    self.assertEqual({k: more[k] for k in titles}, titles)
    first = titles["h1"]
    manual = game.hero_titles(WORLD, [{"id": "h2", "title": first}, {"id": "h1"}, {"id": "h3", "title": ""}])
    self.assertEqual(manual["h2"], first)
    self.assertNotEqual(manual["h1"], first)  # 手で付けた名とも重ならない
    self.assertEqual(manual["h3"], "")
    world = copy.deepcopy(WORLD)  # 候補を使い切ったら、候補を順に繰り返す
    world["season"]["titles"] |= {"top_min": 999, "flat_max": 998}
    world["season"]["titles"]["flat"] = ["甲の", "乙の"]
    same = game.hero_titles(world, [{"id": f"h{i}"} for i in range(1, 6)])
    self.assertEqual(list(same.values()), ["甲の", "乙の", "甲の", "乙の", "甲の"])

  def test_bow_era_state_is_read_as_spirit(self):
    """気力のあったころの状態: 能力・特性の気力を気力に、戦法の連射を不撓に読み替える（値はそのまま。#580）。"""
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / "h1.json"
      state = game.new_state(WORLD, "h1", "アリス")
      old = {("bow" if k == "spi" else k): v for k, v in state["stats"].items()}
      state.update(stats=old, skills=[flat("bow", 5), flat("wit", 5)], tactics=["rapid", "wall"], inbox=["前の知らせ"])
      path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
      got = game.load_state(WORLD, path, "h1")
    self.assertEqual(got["stats"]["spi"], old["bow"])
    self.assertNotIn("bow", got["stats"])
    self.assertEqual(got["skills"], [flat("spi", 5), flat("wit", 5)])
    self.assertEqual(got["tactics"], ["focus", "wall"])  # 連射 → 不撓 → 調息（#584）
    self.assertEqual(got["inbox"][0], "前の知らせ")
    self.assertIn("弓術は気力になり", got["inbox"][1])
    self.assertIn("覚えていた不撓は調息になった", got["inbox"][-1])
    self.assertEqual(got["name"], "アリス")

  def test_old_tactics_are_renamed(self):
    """戦法を作り直す前の状態: 覚えていた戦法を新しい戦法に読み替え、日誌に知らせる（#584）。"""
    self.assertEqual({new for _, new in game.OLD_TACTICS.values()} | {"undying", "wall"}, set(game.tactics(WORLD)))
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / "h1.json"
      state = game.new_state(WORLD, "h1", "アリス")
      state.update(tactics=["awe", "wall", "rally", "command"], inbox=["前の知らせ"])
      path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
      got = game.load_state(WORLD, path, "h1")
      self.assertEqual(got["tactics"], ["parry", "wall", "barrier", "nectar"])
      self.assertEqual(got["inbox"][0], "前の知らせ")
      self.assertIn("覚えていた威圧は受太刀、鼓舞は結界、采配は甘露になった", got["inbox"][-1])
      game.save_state(got, path)
      again = game.load_state(WORLD, path, "h1")
    self.assertEqual(again["tactics"], ["parry", "wall", "barrier", "nectar"])
    self.assertEqual(again["inbox"], got["inbox"])  # 読み替えは 1 度だけ


class StateTest(unittest.TestCase):
  def test_new_state(self):
    state = hero()
    self.assertEqual(state["skills"], [])
    self.assertEqual(state["hero"]["hp"], game.stats(WORLD, state)["max_hp"])
    self.assertEqual(state["hero"]["gold"], 0)  # お金は 0 から（#588）
    self.assertNotIn("trust", state)
    self.assertIn(state["place"], WORLD["starts"])
    self.assertEqual(state["record"], dict.fromkeys(game.RECORD_KEYS, 0))
    self.assertIsNone(state["duel"])

  def test_save_and_load(self):
    state = hero()
    state["skills"] = [rate("guard", 10), rate("guard", 10)]
    state["hero"]["gold"] = 777
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / "h1.json"
      game.save_state(state, path)
      self.assertEqual(game.load_state(WORLD, path, "h1", "試し"), state)
      self.assertEqual(game.load_state(WORLD, Path(tmp) / "none.json", "h9")["id"], "h9")  # なければ新しく作る
      path.write_text("{", encoding="utf-8")
      with self.assertRaises(SystemExit):
        game.load_state(WORLD, path)

  def test_load_redeals_stats_over_the_cap(self):
    """上限を入れる前に配った能力が上限を超えていたら、読み込むときに配り直す（お金などは引き継ぐ）。"""
    state = hero()
    state["hero"]["gold"] = 321
    state["stats"] = {k: 0 for k in B.STATS} | {"wit": 250, "spi": 150}
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / "h1.json"
      game.save_state(state, path)
      got = game.load_state(WORLD, path, "h1")
    self.assertEqual(got["stats"], game.random_stats(WORLD, state["id"]))
    self.assertEqual(got["hero"]["gold"], 321)
    self.assertIn("能力の上限が 200 になり", got["inbox"][-1])
    self.assertLessEqual(got["hero"]["hp"], game.stats(WORLD, got)["max_hp"])

  def test_load_repairs_broken_parts(self):
    state = hero()
    state["skills"] = [{"stat": "laser", "kind": "flat", "value": 5}, flat("wit", 5), 1, *[flat("spi", 5)] * 5]
    state["record"] = {"kills": 3, "deaths": "x"}
    state["place"] = "moon"
    state["hero"]["hp"] = 10**6
    state["slain"] = {"den_lord": 2, "nue": "x", "yeti": 0}
    state["hero"]["gold"] = -5
    state["tactics"] = ["barrier", "nothing", 3, "barrier", "undying"]
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / "h1.json"
      path.write_text(json.dumps(state), encoding="utf-8")
      got = game.load_state(WORLD, path, "h1")
    self.assertEqual(got["skills"], [flat("wit", 5), flat("spi", 5), flat("spi", 5), flat("spi", 5)])  # 4 つまで
    self.assertEqual((got["record"]["kills"], got["record"]["deaths"]), (3, 0))
    self.assertIn(got["place"], WORLD["towns"])
    self.assertEqual(got["hero"]["hp"], game.stats(WORLD, got)["max_hp"])
    self.assertEqual(got["slain"], {"den_lord": 2})
    self.assertEqual(got["hero"]["gold"], 0)  # 負や整数でないお金は 0
    self.assertEqual(got["tactics"], ["barrier", "undying"])  # 今の world/ にある戦法を 1 つずつ

  def test_slot_skills_become_a_list(self):
    """枠ごとの特性（#576 より前）は、武器・頭・胴・御守の順の一覧になる（空の枠は詰める）。"""
    state = hero()
    state["skills"] = {"charm": flat("wit", 5), "weapon": rate("might", 10), "head": None, "body": flat("vit", 20)}
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / "h1.json"
      path.write_text(json.dumps(state), encoding="utf-8")
      got = game.load_state(WORLD, path, "h1")
    self.assertEqual(got["skills"], [rate("might", 10), flat("vit", 20), flat("wit", 5)])

  def test_trust_state_becomes_gold(self):
    """町ごとの信頼のあったころの状態（#558〜#588）は、信頼を合わせてお金にする（開放していない町の分も、
    正の整数なら足す）。受けている依頼の報酬は同じ額のお金にする。"""
    state = hero()
    del state["hero"]["gold"]
    state["trust"] = {"edo": 120, "kofu": 40, "moon": 3, "nagano": "x", "sado": 0}
    quest = game.make_quest(WORLD, WORLD["quests"][0], TOWN, random.Random(1))
    quest["reward"] = {"trust": 48}
    quest["rank"] = 2
    state["quest"] = quest
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / "h1.json"
      path.write_text(json.dumps(state), encoding="utf-8")
      got = game.load_state(WORLD, path, "h1")
    self.assertEqual(got["hero"]["gold"], 163)
    self.assertNotIn("trust", got)
    self.assertEqual(got["quest"]["reward"], {"gold": 48})
    self.assertNotIn("rank", got["quest"])
    self.assertIn("信頼を合わせて 163 文", got["inbox"][-1])
    with tempfile.TemporaryDirectory() as tmp:  # 2 度目は知らせない
      path = Path(tmp) / "h1.json"
      game.save_state(got, path)
      again = game.load_state(WORLD, path, "h1")
    self.assertEqual(again["hero"]["gold"], 163)
    self.assertEqual(again.get("inbox"), got["inbox"])

  def test_old_level_state_is_migrated(self):
    """レベル制のころの状態は、名前・居場所・丸薬・日にち・日誌だけを引き継ぎ、能力は配り直す（お金は捨てる）。"""
    old = {
      "id": "h1",
      "name": "古株",
      "season": 3,
      "hero": {"level": 18, "exp": 5, "hp": 300, "gold": 4321, "potions": 9, "atk": 30},
      "place": "kofu",
      "home_town": "kofu",
      "road": None,
      "quest": {"type": "hunt", "party": 3},
      "inventory": [{"id": "iron_sword"}],
      "day": 120,
      "last_date": "2026-12-01",
      "journal": [{"date": "2026-12-01", "actions": 3, "text": "昔の話"}],
    }
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / "h1.json"
      path.write_text(json.dumps(old), encoding="utf-8")
      state = game.load_state(WORLD, path, "h1", "古株")
    self.assertEqual(state["stats"], game.random_stats(WORLD, "h1"))
    self.assertEqual((state["name"], state["place"], state["home_town"]), ("古株", "kofu", "kofu"))
    self.assertEqual(state["hero"]["gold"], 0)  # レベル制のころのお金は引き継がない
    self.assertNotIn("potions", state["hero"])
    self.assertEqual(game.food_count(state["hero"]), WORLD["season"]["food"]["carry"])  # 丸薬は食料に、持てる数まで
    self.assertEqual(state["hero"]["hp"], game.stats(WORLD, state)["max_hp"])
    self.assertEqual((state["day"], state["last_date"]), (120, "2026-12-01"))
    self.assertEqual(state["journal"], old["journal"])
    self.assertIsNone(state["quest"])
    for key in ("season", "inventory"):
      self.assertNotIn(key, state)
    self.assertNotIn("level", state["hero"])
    self.assertTrue(state["inbox"])  # 次の日の日誌に、決まりが変わったことを書く


class BattleTest(unittest.TestCase):
  def test_win_counts_the_kill(self):
    state = hero(stats={k: 50 for k in B.STATS})
    d = day_of(state)
    with mock.patch.object(B, "fight", return_value={"winner": 0, "time": 7.0, "timeout": False}):
      self.assertTrue(d.battle(monster()))
    self.assertEqual(state["hero"]["gold"], 0)  # 物の怪を倒してもお金は入らない（#558）
    self.assertEqual(state["record"]["kills"], 1)
    self.assertEqual(state["slain"], {monster()["id"]: 1})  # 種類ごとの討伐数（#556）
    self.assertIn("を倒した（7秒）", d.events[-1])

  def test_strong_monster(self):
    state = hero()
    d = day_of(state)
    with mock.patch.object(B, "fight", return_value={"winner": 0, "time": 3.0, "timeout": False}) as fight:
      d.battle(monster(), 1.3)
    foe = fight.call_args.args[1]
    self.assertAlmostEqual(foe["s"]["might"], monster()["stats"]["might"] * 1.3)
    self.assertTrue(d.events[-1].startswith("手強い"))
    self.assertEqual(state["slain"], {monster()["id"]: 1})  # 強い物の怪も同じ種類で数える

  def test_loss(self):
    state = hero()

    def lose(a, b, rng, coef):
      a["hp"] = 0.0
      return {"winner": 1, "time": 4.0, "timeout": False}

    d = day_of(state)
    with mock.patch.object(B, "fight", side_effect=lose):
      self.assertFalse(d.battle(monster()))
    self.assertEqual(state["hero"]["hp"], 0)
    self.assertEqual(state["record"]["kills"], 0)
    self.assertEqual(state["slain"], {})

  def test_timeout_means_the_monster_flees(self):
    state = hero()
    d = day_of(state)
    with mock.patch.object(B, "fight", return_value={"winner": 0, "time": 90.0, "timeout": True}):
      self.assertTrue(d.battle(monster()))
    self.assertEqual((state["record"]["kills"], state["slain"]), (0, {}))
    self.assertIn("逃げられた", d.events[-1])

  def test_hp_carries_over_and_food_is_eaten(self):
    """戦いのあと生命が 3 割を下回ったら、生命のよく戻る食料を 1 つ食べる（#590）。戦うと満腹が per_battle 減る。"""
    state = hero()
    top = game.stats(WORLD, state)["max_hp"]
    state["hero"].update(hp=top, full=50, food={"yasou": 1, "kiji": 1})

    def hurt(a, b, rng, coef):
      a["hp"] = top * 0.2
      return {"winner": 0, "time": 9.0, "timeout": False}

    d = day_of(state)
    with mock.patch.object(B, "fight", side_effect=hurt):
      d.battle(monster())
    sushi, hunger = WORLD["season"]["food"]["items"]["kiji"], WORLD["season"]["hunger"]
    self.assertEqual(state["hero"]["food"], {"yasou": 1})  # 生命のよく戻る雉を食べた
    self.assertEqual(state["hero"]["hp"], int(top * 0.2 + 0.999) + int(top * sushi["heal"]))
    self.assertEqual(state["hero"]["full"], 50 - hunger["per_battle"] + sushi["full"])
    self.assertIn("雉を食べた（生命 ", d.events[-1])

  def test_food_over_the_full_is_not_eaten(self):
    """満腹が最大を超える食料は食べない（#590）。"""
    state = hero()
    top = game.stats(WORLD, state)["max_hp"]
    state["hero"].update(hp=top // 10, full=95, food={"kiji": 1})
    d = day_of(state)
    d.eat_after_battle()
    self.assertEqual(state["hero"]["food"], {"kiji": 1})
    self.assertEqual(state["hero"]["hp"], top // 10)

  def test_real_battle_against_a_monster(self):
    """ふつうのもののふは、物の怪にたいてい勝つ（物の怪は残り HP 80% が目安の強さ）。"""
    wins = 0
    for i in range(40):
      state = hero(f"x{i}")
      wins += day_of(state, i).battle(monster(random.Random(i).choice(list(WORLD["season"]["types"]))))
    self.assertGreater(wins, 30)


class FoodTest(unittest.TestCase):
  """食料と満腹（#590）。"""

  def test_new_state_is_full_without_food(self):
    state = hero()
    self.assertEqual((state["hero"]["full"], state["hero"]["food"]), (WORLD["season"]["hunger"]["max"], {}))
    self.assertNotIn("potions", state["hero"])

  def test_hungry_eats_the_most_filling_food(self):
    state = hero()
    state["hero"].update(full=10, food={"yasou": 1, "kiji": 1})
    d = day_of(state)
    d.eat_if_hungry()
    self.assertEqual(state["hero"]["food"], {"kiji": 1})  # 満腹のよく戻る野草
    self.assertEqual(state["hero"]["full"], 10 + WORLD["season"]["food"]["items"]["yasou"]["full"])
    self.assertIn("腹が減ったので、野草を食べた", d.events[-1])
    state["hero"]["full"] = WORLD["season"]["food"]["hungry_below"]  # 下回っていなければ食べない
    d.eat_if_hungry()
    self.assertEqual(state["hero"]["food"], {"kiji": 1})

  def test_starving_cuts_life_but_leaves_one(self):
    state = hero()
    top = game.stats(WORLD, state)["max_hp"]
    hunger = WORLD["season"]["hunger"]
    state["hero"].update(hp=top, full=hunger["per_action"] + 1)
    d = day_of(state)
    d.get_hungry()
    self.assertEqual((state["hero"]["full"], state["hero"]["hp"]), (1, top))  # まだ空腹ではない
    d.get_hungry()
    cut = math.ceil(top * hunger["starve_rate"])
    self.assertEqual((state["hero"]["full"], state["hero"]["hp"]), (0, top - cut))
    d.get_hungry()
    self.assertEqual(sum("生命が削られていく" in e for e in d.events), 1)  # 日誌は 1 日 1 回
    state["hero"]["hp"] = 2
    d.get_hungry()
    self.assertEqual(state["hero"]["hp"], 1)  # 1 は残る
    d.get_hungry()
    self.assertEqual(state["hero"]["hp"], 1)

  def test_gather_trip(self):
    """採取に行く: 1 行動で町から出る道の 1 つへ行き、道の地形の食料を food.gather 個採って、同じ町に戻る。"""
    state = hero()
    food = WORLD["season"]["food"]
    lands = {t for o in WORLD["neighbors"][TOWN] for t in WORLD["road_info"][(TOWN, o)]["terrain"]}
    with mock.patch.dict(WORLD["season"], {"gather_events": {"nothing": 1}}):
      d = day_of(state)
      self.assertTrue(d.gather_trip(TOWN))
    n = game.food_count(state["hero"])
    self.assertTrue(food["gather"][0] <= n <= food["gather"][1])
    self.assertTrue(all(food["items"][f]["terrain"] in lands for f in state["hero"]["food"]))
    self.assertEqual((state["place"], state["road"], state["record"]["gathered"]), (TOWN, None, n))
    self.assertIn("食料を採りに出た", d.events[0])
    self.assertIn(f"を採った（食料 {n}/{food['keep']}）", d.events[-1])

  def test_gather_trip_fights_first(self):
    state = hero()
    with mock.patch.dict(WORLD["season"], {"gather_events": {"battle": 1}}):
      d = day_of(state)
      with mock.patch.object(game.Day, "battle", return_value=False) as fight:
        self.assertFalse(d.gather_trip(TOWN))  # 力尽きたら採らない
      fight.assert_called_once()
    self.assertEqual(state["hero"]["food"], {})

  def test_low_food_gathers_before_the_quest(self):
    """依頼を持たず、食料が food.low 個以下なら、依頼を受ける前に採取に行く。"""
    state = hero()
    d = day_of(state)
    with mock.patch.object(game.Day, "gather_trip", return_value=True) as trip:
      with mock.patch.object(game.Day, "take_quest") as take:
        d.act()
    trip.assert_called_once_with(TOWN)
    take.assert_not_called()
    state["hero"]["food"] = {"yasou": WORLD["season"]["food"]["low"] + 1}
    with mock.patch.object(game.Day, "gather_trip", return_value=True) as trip:
      with mock.patch.object(game.Day, "take_quest", side_effect=lambda t: state["taken"].append("x")):
        d.act()  # 足りていれば依頼を受け（受けたので）、残りの行動で採取に行く
    trip.assert_called_once_with(TOWN)

  def test_auction_win_is_taken_before_gathering(self):
    """朝の糶で依頼が決まっていれば、食料が少なくても先に受ける（採取のあいだに取りこぼさない）。"""
    state = hero()
    guild = game.new_guild()
    guild["auction"] = {"won": {"h1": "q1"}, "bidders": ["h1"], "notes": {}, "parties": {}}
    d = day_of(state, guild=guild)
    with mock.patch.object(game.Day, "gather_trip", return_value=True) as trip:
      with mock.patch.object(game.Day, "take_quest", side_effect=lambda t: state["taken"].append("q1")) as take:
        d.act()
    take.assert_called_once_with(TOWN)
    trip.assert_called_once_with(TOWN)  # 受けたあとの行動（ここでは依頼がないまま）は採取

  def test_sell_the_cheap_food_over_keep(self):
    """町では food.keep を超えた分を、安い食料から売る（生命のよく戻る食料を残す）。"""
    state = hero()
    items, keep = WORLD["season"]["food"]["items"], WORLD["season"]["food"]["keep"]
    state["hero"]["food"] = {"kiji": 3, "yasou": keep}
    d = day_of(state)
    d.sell_food(TOWN)
    self.assertEqual(state["hero"]["food"], {"kiji": 3, "yasou": keep - 3})
    self.assertEqual(state["hero"]["gold"], items["yasou"]["price"] * 3)
    self.assertIn(f"持ちきれない野草3つを売った（+{items['yasou']['price'] * 3}文）", d.events[-1])
    d.sell_food(TOWN)  # keep 個なら売らない
    self.assertEqual(len(d.events), 1)

  def test_gather_on_the_road(self):
    """道の出来事 gather: 道の地形の食料を 1 つ採る。food.carry まで持っていれば、景色。"""
    state = hero()
    other = WORLD["neighbors"][TOWN][0]
    with mock.patch.dict(WORLD["season"], {"road_events": {"gather": 1}}):
      d = day_of(state)
      self.assertTrue(d.road_event(TOWN, other))
      self.assertEqual(game.food_count(state["hero"]), 1)
      self.assertIn("道の途中で", d.events[-1])
      state["hero"]["food"] = {"yasou": WORLD["season"]["food"]["carry"]}
      d.road_event(TOWN, other)
    self.assertEqual(state["hero"]["food"], {"yasou": WORLD["season"]["food"]["carry"]})
    self.assertNotIn("道の途中で", d.events[-1])

  def test_inn_fills_and_camp_eats(self):
    state = hero()
    top = game.stats(WORLD, state)["max_hp"]
    cfg = WORLD["season"]
    state["hero"].update(hp=1, full=10, gold=cfg["inn"]["price"], food={"sansai": 1})
    d = day_of(state)
    d.rest_at_inn(TOWN)
    self.assertEqual((state["hero"]["hp"], state["hero"]["full"]), (top, 10 + cfg["inn"]["full"]))
    state["hero"].update(hp=1, full=10)
    d.rest_at_inn(TOWN)  # お金がないので野宿。持っている山菜を食べる
    soba = cfg["food"]["items"]["sansai"]
    self.assertEqual(state["hero"]["food"], {})
    self.assertEqual(state["hero"]["hp"], 1 + int(top * soba["heal"]) + int(top * cfg["rest_heal_rate"]))
    self.assertEqual(state["hero"]["full"], 10 + soba["full"])
    self.assertTrue(any("野宿の焚き火で、山菜を食べた" in e for e in d.events))

  def test_potions_become_food(self):
    """丸薬のあったころの状態（#590 より前）: 丸薬をいちばん安い食料に替え、日誌で知らせる。満腹は最大から。"""
    state = hero()
    hero_ = state["hero"]
    del hero_["full"], hero_["food"]
    hero_["potions"] = 2
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / "h1.json"
      path.write_text(json.dumps(state), encoding="utf-8")
      got = game.load_state(WORLD, path, "h1")
    self.assertEqual(got["hero"]["food"], {"yasou": 2})
    self.assertEqual(got["hero"]["full"], WORLD["season"]["hunger"]["max"])
    self.assertNotIn("potions", got["hero"])
    self.assertIn("丸薬 2 個を野草 2 個に替えた", got["inbox"][-1])
    with tempfile.TemporaryDirectory() as tmp:  # 2 度目は知らせない
      path = Path(tmp) / "h1.json"
      game.save_state(got, path)
      again = game.load_state(WORLD, path, "h1")
    self.assertEqual(again["inbox"], got["inbox"])

  def test_load_repairs_food(self):
    state = hero()
    state["hero"].update(full=500, food={"kiji": 4, "onigiri": 2, "tai": 3, "kai": "x"})
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / "h1.json"
      path.write_text(json.dumps(state), encoding="utf-8")
      got = game.load_state(WORLD, path, "h1")
    self.assertEqual(got["hero"]["full"], WORLD["season"]["hunger"]["max"])
    # 今の食料はそのまま、前の食料（町で買った握り飯）はいちばん安い野草に替え、持てる数（8）まで
    self.assertEqual(got["hero"]["food"], {"kiji": 4, "tai": 3, "yasou": 1})


class DojoTest(unittest.TestCase):
  def rich(self, gold: int = 2000) -> dict:
    """お金 gold を持つもののふ。"""
    state = hero(stats={k: 50 for k in B.STATS})
    state["hero"]["gold"] = gold
    return state

  def test_learn_into_a_free_slot(self):
    state = self.rich()
    d = day_of(state)
    with mock.patch.object(game.Day, "draw_skill", return_value=flat("might", 10)):
      d.learn_skill(TOWN)
    price = WORLD["season"]["skills"]["price"]
    self.assertEqual(state["skills"], [flat("might", 10)])
    self.assertEqual(state["hero"]["gold"], 2000 - price)  # お金で払う（#588）
    self.assertEqual(state["record"]["skills_learned"], 1)
    self.assertIn("武力 +10", d.events[-1])
    self.assertIn("特性に付けた（1/4）", d.events[-1])
    self.assertIn(f"-{price}文", d.events[-1])
    d.learn_skill(TOWN)  # 1 日 1 回
    self.assertEqual(state["hero"]["gold"], 2000 - price)

  def test_same_skill_can_stack_up_to_the_size(self):
    """同じ特性も重ねて付く。skills.size（4）までは戦わせずに付ける（#576）。"""
    state = self.rich()
    with mock.patch.object(game, "type_power") as power:
      for i in range(4):
        with mock.patch.object(game.Day, "draw_skill", return_value=flat("might", 5)):
          day_of(state, i).learn_skill(TOWN)
      power.assert_not_called()
    self.assertEqual(state["skills"], [flat("might", 5)] * 4)

  def test_full_swaps_the_one_that_helps_most(self):
    """埋まっていれば、1 つずつ入れ替えて戦わせ、いちばん勝つ割合が上がる 1 つと入れ替える。"""
    state = self.rich()
    state["skills"] = [flat("wit", 20), flat("spi", 5), flat("vit", 10), flat("spi", 5)]
    powers = iter(
      [0.40, 0.41, 0.45, 0.43]
    )  # 今の自分、0 番・1 番・2 番と入れ替えた自分（3 番は 1 番と同じ特性なので戦わせない）
    with mock.patch.object(game, "type_power", side_effect=lambda *a: next(powers)) as power:
      with mock.patch.object(game.Day, "draw_skill", return_value=flat("might", 5)):
        d = day_of(state)
        d.learn_skill(TOWN)
    self.assertEqual(power.call_count, 4)
    self.assertEqual(state["skills"], [flat("wit", 20), flat("might", 5), flat("vit", 10), flat("spi", 5)])
    self.assertIn("〔気力 +5〕と付け替えた（調練の型に勝つ割合 40% → 45%）", d.events[-1])

  def test_full_keeps_skills_when_nothing_helps(self):
    state = self.rich()
    state["skills"] = [flat("wit", 20)] * 4
    with mock.patch.object(game, "type_power", side_effect=[0.5, 0.45]):
      with mock.patch.object(game.Day, "draw_skill", return_value=flat("might", 20)):
        d = day_of(state)
        d.learn_skill(TOWN)
    self.assertEqual(state["skills"], [flat("wit", 20)] * 4)
    self.assertIn("どれと替えても強くならないので、付けなかった（調練の型に勝つ割合 50%）", d.events[-1])
    self.assertEqual(state["record"]["skills_learned"], 1)  # 学んだが付けなかった

  def test_same_stat_with_more_gain_is_taken_without_a_gain_in_fights(self):
    """戦わせて上がらなくても、同じ能力で上がる量の少ない特性があれば、そのうち一番少ないものと入れ替える。"""
    state = self.rich()
    state["skills"] = [flat("wit", 10), flat("might", 5), flat("wit", 5), flat("might", 5)]
    with mock.patch.object(game, "type_power", return_value=0.5):
      with mock.patch.object(game.Day, "draw_skill", return_value=flat("wit", 20)):
        d = day_of(state)
        d.learn_skill(TOWN)
    self.assertEqual(state["skills"], [flat("wit", 10), flat("might", 5), flat("wit", 20), flat("might", 5)])
    self.assertIn("同じ能力で上がる量の少ない〔軍略 +5〕と付け替えた", d.events[-1])
    with mock.patch.object(game, "type_power", return_value=0.5):
      with mock.patch.object(game.Day, "draw_skill", return_value=rate("wit", 10)):  # 50 の 10% = 5。どれより少ない
        day_of(state).learn_skill(TOWN)
    self.assertEqual(state["skills"], [flat("wit", 10), flat("might", 5), flat("wit", 20), flat("might", 5)])

  def test_ties_swap_the_smallest_gain(self):
    """勝つ割合が同じなら、上がる量の少ない特性と入れ替える。"""
    state = self.rich()
    state["skills"] = [flat("wit", 20), flat("might", 5), rate("vit", 20), flat("spi", 10)]  # 上がる量 20・5・10・10
    with mock.patch.object(game, "type_power", side_effect=[0.4, 0.5, 0.5, 0.5, 0.5]):
      with mock.patch.object(game.Day, "draw_skill", return_value=flat("sight", 10)):
        day_of(state).learn_skill(TOWN)
    self.assertEqual(state["skills"][1], flat("sight", 10))

  def test_type_power(self):
    state = self.rich()
    base = game.type_power(WORLD, state, state["skills"], "s")
    self.assertEqual(base, game.type_power(WORLD, state, state["skills"], "s"))  # 同じ種なら同じ
    strong = game.type_power(WORLD, state, [*state["skills"], flat("might", 60)], "s")
    self.assertGreater(strong, base)
    self.assertTrue(0 <= base <= 1)

  def test_keep_gold_for_the_inn(self):
    price, inn = WORLD["season"]["skills"]["price"], WORLD["season"]["inn"]["price"]
    state = self.rich(price + inn - 1)
    day_of(state).learn_skill(TOWN)
    self.assertEqual(state["record"]["skills_learned"], 0)
    state["hero"]["gold"] = price + inn
    day_of(state).learn_skill(WORLD["towns"][-1])  # どの町の道場でも、同じお金で学べる
    self.assertEqual((state["record"]["skills_learned"], state["hero"]["gold"]), (1, inn))

  def test_drawn_skills_follow_the_table(self):
    sk = WORLD["season"]["skills"]
    d = day_of(self.rich(), 1)
    seen = {"flat": set(), "rate": set()}
    for _ in range(400):
      skill = d.draw_skill(TOWN)
      self.assertTrue(game.skill_ok(skill))
      seen[skill["kind"]].add(skill["value"])
    self.assertEqual(seen["flat"], {v for v, _ in sk["flat"]})
    self.assertEqual(seen["rate"], {v for v, _ in sk["rate"]})
    self.assertEqual(seen, {"flat": {5, 10, 20}, "rate": {5, 10, 20}})  # 値は 3 つずつ

  def test_dojo_teaches_its_area_stat(self):
    dojo, places = WORLD["season"]["dojo"], WORLD["places"]
    for town in WORLD["towns"]:
      d = day_of(self.rich(), 2)
      for _ in range(20):
        skill = d.draw_skill(town)
        self.assertEqual(skill["stat"], dojo["stats"][places[town]["area"]])
        self.assertTrue(game.skill_ok(skill))
    state = self.rich()
    day_of(state).learn_skill("kofu")  # 甲府（坂東）は武力
    self.assertEqual(state["skills"][0]["stat"], "might")

  def test_visit_town_goes_to_the_dojo(self):
    state = self.rich()
    d = day_of(state)
    d.visit_town(TOWN)
    self.assertEqual(state["record"]["skills_learned"], 1)


class TacticTest(unittest.TestCase):
  """戦法を、その大物・主の町の道場で、同じ型の物の怪の討伐数で覚える（#574・#578）。"""

  ELITE, BOSS = WORLD["season"]["tactics"]["kills"]["elite"], WORLD["season"]["tactics"]["kills"]["boss"]

  def trained(self, slain: dict) -> dict:
    state = hero()
    state["slain"] = {"rock_golem": 1, **slain}  # 大物 1 体で枠 1 つ
    return state

  def test_each_elite_and_boss_has_a_tactic_at_its_town(self):
    foes = {t["foe"] for t in game.tactics(WORLD).values()}
    self.assertEqual(foes, set(WORLD["elites"]) | set(WORLD["bosses"]))
    self.assertEqual((self.ELITE, self.BOSS), (40, 50))
    self.assertEqual(game.tactic_foe(WORLD, "parry")["name"], "だいだらぼっち")
    self.assertEqual((game.tactic_need(WORLD, "parry"), game.tactic_need(WORLD, "barrier")), (40, 50))
    towns = collections.Counter(game.tactic_foe(WORLD, tid)["town"] for tid in game.tactics(WORLD))
    self.assertEqual(set(towns), set(WORLD["towns"]))  # どの町でも覚えられる
    self.assertEqual({t for t, n in towns.items() if n == 2}, {"kofu", "hamamatsu"})  # 主の依頼を貼る町は 2 つ

  def test_learn_by_kills_of_the_type_anywhere(self):
    state = self.trained({"wild_boar": self.ELITE - 2, "jungle_serpent": 1})  # 剛力（坂東と奥羽）
    day_of(state).learn_tactic("kofu")
    self.assertEqual(state["tactics"], [])  # 1 体足りない
    state["slain"]["frost_giant"] = 1  # 同じ型なら、どの地方の物の怪も数える
    day_of(state).learn_tactic("edo")
    self.assertEqual(state["tactics"], [])  # だいだらぼっちの町（甲府）でないと覚えない
    d = day_of(state)
    d.learn_tactic("kofu")
    self.assertEqual(state["tactics"], ["parry"])
    self.assertIn("だいだらぼっちの戦法〔受太刀〕を覚えた", d.events[-1])

  def test_elites_and_bosses_are_not_counted(self):
    state = self.trained({"wild_boar": self.ELITE - 1, "rock_golem": 5})  # だいだらぼっちも剛力
    day_of(state).learn_tactic("kofu")
    self.assertEqual(state["tactics"], [])
    self.assertEqual(game.type_kills(WORLD, state), {"general": self.ELITE - 1})

  def test_boss_tactic_needs_more(self):
    state = self.trained({"earth_drake": self.BOSS - 1})  # 酒呑童子は古老
    day_of(state).learn_tactic("kofu")
    self.assertEqual(state["tactics"], [])  # 主の戦法は 50 体
    state["slain"]["iron_beetle"] = 1
    d = day_of(state)
    d.learn_tactic("kofu")
    self.assertEqual(state["tactics"], ["barrier"])
    self.assertIn("酒呑童子の禁呪〔結界〕を覚えた", d.events[-1])  # 主の戦法は禁呪（#582）

  def test_boss_tactics_are_forbidden(self):
    """主の戦法は禁呪、大物の戦法は戦法と呼ぶ（#582）。"""
    labels = {tid: game.tactic_label(WORLD, tid) for tid in game.tactics(WORLD)}
    self.assertEqual({t for t, x in labels.items() if x == game.FORBIDDEN}, {"barrier", "nectar"})
    self.assertEqual({x for t, x in labels.items() if t not in ("barrier", "nectar")}, {"戦法"})

  def test_needs_a_free_slot_and_one_a_day(self):
    state = hero()
    state["slain"] = {"wild_boar": self.BOSS, "earth_drake": self.BOSS}
    day_of(state).learn_tactic("kofu")
    self.assertEqual(state["tactics"], [])  # 枠がない（条件は残る）
    state["slain"] |= {"rock_golem": 3, "sea_monk": 1}  # 枠 2 つ
    d = day_of(state)
    d.learn_tactic("kofu")
    d.learn_tactic("kofu")
    self.assertEqual(state["tactics"], ["parry"])  # 1 日 1 つ。season.json の並びで先のもの
    day_of(state).learn_tactic("kofu")
    self.assertEqual(state["tactics"], ["parry", "barrier"])  # 甲府では大物と主の 2 つを覚えられる
    state["slain"]["great_eagle"] = 1
    day_of(state).learn_tactic("kofu")
    self.assertEqual(state["tactics"], ["parry", "barrier"])  # 覚えたものは 2 度覚えない

  def test_visit_town_learns_a_tactic(self):
    state = self.trained({"wild_boar": self.ELITE})
    day_of(state).visit_town("kofu")
    self.assertEqual(state["tactics"], ["parry"])

  def test_progress(self):
    state = self.trained({"wild_boar": 20, "griffon": 20, "earth_drake": 30})
    state["tactics"] = ["parry"]
    got = game.tactic_progress(WORLD, state)
    # 古老（牛鬼・酒呑童子）と飛礫（大天狗・秋葉三尺坊）の戦法を、要る数に近い順に。覚えたものは出さない
    self.assertEqual(got, [("wall", 30), ("barrier", 30), ("focus", 20), ("nectar", 20)])


class TravelTest(unittest.TestCase):
  def test_inn(self):
    state = hero()
    top = game.stats(WORLD, state)["max_hp"]
    state["hero"]["hp"] = top // 3
    state["hero"]["gold"] = 100
    d = day_of(state)
    self.assertTrue(d.wants_inn())
    d.rest_at_inn(TOWN)
    self.assertEqual(state["hero"]["hp"], top)
    self.assertEqual(state["hero"]["gold"], 100 - WORLD["season"]["inn"]["price"])  # お金で払う（#588）
    self.assertIn(f"-{WORLD['season']['inn']['price']}文", d.events[-1])
    self.assertIn("旅籠で休んだ", d.events[-1])

  def test_camp_without_gold(self):
    """お金が足りなければ野宿（最大 HP の rest_heal_rate だけ回復。#558）。"""
    state = hero()
    top = game.stats(WORLD, state)["max_hp"]
    state["hero"]["hp"] = 1
    state["hero"]["gold"] = WORLD["season"]["inn"]["price"] - 1
    d = day_of(state)
    self.assertTrue(d.wants_inn())
    d.rest_at_inn(TOWN)
    self.assertEqual(state["hero"]["hp"], 1 + int(top * WORLD["season"]["rest_heal_rate"]))
    self.assertEqual(state["hero"]["gold"], WORLD["season"]["inn"]["price"] - 1)
    self.assertIn("野宿した", d.events[-1])

  def test_fall(self):
    state = hero()
    state.update(home_town=TOWN, place=TOWN, road={"to": WORLD["neighbors"][TOWN][0], "left": 1})
    state["hero"]["hp"] = 0
    d = day_of(state)
    d.fall()
    self.assertEqual((state["place"], state["road"]), (TOWN, None))
    self.assertEqual(state["hero"]["hp"], 1)  # HP 1 で目を覚ます（#558）
    self.assertEqual(state["record"]["deaths"], 1)

  def test_danger_power_while_carrying(self):
    state = hero()
    state["quest"] = {"type": "deliver", "danger": 2, "progress": 0, "count": 1}
    self.assertEqual(day_of(state).danger_power(), WORLD["deliveries"]["dangers"][2]["power"])
    state["quest"]["progress"] = 1  # 届けたあとは普通
    self.assertEqual(day_of(state).danger_power(), 1.0)
    state["quest"] = None
    self.assertEqual(day_of(state).danger_power(), 1.0)

  def test_road_battles_use_the_danger_power(self):
    state = hero()
    state["quest"] = {"type": "deliver", "danger": 2, "progress": 0, "count": 1}
    d = day_of(state)
    with (
      mock.patch.object(d.rng, "choices", side_effect=[["battle"], [next(iter(WORLD["monsters"]))]]),
      mock.patch.object(game.Day, "battle", return_value=True) as battle,
    ):
      d.road_event(TOWN, WORLD["neighbors"][TOWN][0])
    self.assertEqual(battle.call_args.args[1], WORLD["deliveries"]["dangers"][2]["power"])

  def test_hunt_gives_up_when_monsters_keep_fleeing(self):
    state = hero()
    guild = game.new_guild()
    d = day_of(state, guild=guild)
    to = WORLD["neighbors"][TOWN][0]
    mid = next(m for m, _ in WORLD["road_info"][(TOWN, to)]["monsters"])
    quest = {
      "type": "hunt",
      "place": to,
      "report": TOWN,
      "monster": mid,
      "count": 2,
      "name": "試しの討伐",
      "template": "hunt",
    }
    state["quest"] = game.finish_quest(WORLD, quest, TOWN)
    state["quest"]["steps"] = [["hunt", 1], ["back", 1]]
    with mock.patch.object(B, "fight", return_value={"winner": 0, "time": 90.0, "timeout": True}):
      d.hunt_step(state["quest"])
    self.assertTrue(state["quest"]["giveup"])
    self.assertIn("あきらめた", d.events[-1])
    with mock.patch.object(game.Day, "road_event", return_value=True):
      d.hunt_step(state["quest"])
    self.assertIsNone(state["quest"])
    self.assertEqual(state["record"]["quests_failed"], 1)


class QuestTest(unittest.TestCase):
  def test_hunt_reward_is_gold(self):
    """討伐の報酬 = action × 行動力（3）+ kill × 倒す数（お金。★ はない。#558・#588）。"""
    t = next(x for x in WORLD["quests"] if x["type"] == "hunt")
    base = WORLD["quest_reward"]
    counts = set()
    for i in range(40):
      q = game.make_quest(WORLD, t, TOWN, random.Random(i))
      self.assertEqual(set(q["reward"]), {"gold"})
      self.assertNotIn("rank", q)
      self.assertEqual(q["cost"], 2 * game.HUNT_TRIP + 1)
      self.assertEqual(q["reward"]["gold"], round(base["action"] * q["cost"] + base["kill"] * q["count"]))
      counts.add(q["count"])
    self.assertEqual(counts, set(range(t["count"][0], t["count"][1] + 1)))  # 数は範囲から均等に

  def test_deliver_reward_is_gold(self):
    """配達の報酬 = action × 距離 × 危なさの倍率（お金。#588）。"""
    t = next(x for x in WORLD["quests"] if x["type"] == "deliver")
    base, dangers = WORLD["quest_reward"], WORLD["deliveries"]["dangers"]
    seen = set()
    for i in range(60):
      q = game.make_quest(WORLD, t, TOWN, random.Random(i))
      dist = WORLD["dist"][TOWN][q["place"]]
      self.assertEqual(q["cost"], dist)
      self.assertEqual(q["reward"]["gold"], W.half_up(base["action"] * dist * dangers[q["danger"]]["power"]))
      seen.add(q["danger"])
    self.assertEqual(seen, set(range(len(dangers))))

  def test_report_pays_gold(self):
    t = next(x for x in WORLD["quests"] if x["type"] == "deliver")
    state = hero()
    q = game.make_quest(WORLD, t, TOWN, random.Random(0))
    q.update(progress=1)
    state["quest"] = q
    d = day_of(state)
    d.report(q)
    self.assertEqual(state["hero"]["gold"], q["reward"]["gold"])  # 届け先の町の分はない（財布は 1 つ。#588）
    self.assertIn(f"+{q['reward']['gold']}文", d.events[-1])
    self.assertEqual(state["record"]["delivers_done"], 1)

  def test_old_board_rewards_become_gold(self):
    """信頼のあったころの高札: 受付中の依頼は今の式で作り直し、受注中の依頼は同じ額のお金にする（#588）。"""
    guild = game.new_guild()
    game.refresh_guild(WORLD, guild, DAY)
    open_, held = guild["towns"][TOWN][0], guild["towns"][TOWN][1]
    want = open_["reward"]["gold"]
    open_["reward"], open_["rank"] = {"trust": 5}, 3
    held.update(reward={"trust": 77}, rank=2, status="held", holder="h1")
    game.refresh_guild(WORLD, guild, DAY + timedelta(days=1))
    self.assertEqual(open_["reward"], {"gold": want})
    self.assertEqual(held["reward"], {"gold": 77})
    self.assertFalse({"rank"} & (set(open_) | set(held)))

  def test_party_quests_are_dropped(self):
    t = next(x for x in WORLD["quests"] if x["type"] == "hunt")
    q = game.make_quest(WORLD, t, TOWN, random.Random(0))
    self.assertTrue(game.quest_ok(WORLD, q))
    self.assertFalse(game.quest_ok(WORLD, {**q, "party": 3}))

  def test_pick_quest_is_uniform(self):
    board = [{"id": str(i), "status": "open"} for i in range(4)] + [{"id": "x", "status": "held"}]
    picks = {game.pick_quest(board, hero(), random.Random(i))["id"] for i in range(200)}
    self.assertEqual(picks, {"0", "1", "2", "3"})
    self.assertIsNone(game.pick_quest(board, hero(), random.Random(0), taken={"0", "1", "2", "3"}))

  def test_guild_fills_every_town(self):
    guild = game.new_guild()
    game.refresh_guild(WORLD, guild, DAY)
    for town in WORLD["towns"]:
      usual = [e for e in guild["towns"][town] if e.get("type") not in game.PARTY_TYPES]
      self.assertEqual(len(usual), game.quests_per_day(WORLD, town))
      for e in usual:
        self.assertTrue(game.quest_ok(WORLD, e, steps=False))
        self.assertEqual(e["status"], "open")
        self.assertNotIn("★", game.quest_text(WORLD, e))

  def test_morning_auction_gives_different_quests(self):
    states = {f"h{i}": hero(f"h{i}", place=TOWN, home_town=TOWN) for i in range(3)}
    guild = game.new_guild()
    game.morning_auction(WORLD, guild, DAY, states, list(states))
    won = guild["auction"]["won"]
    self.assertEqual(len(set(won.values())), len(won))  # 同じ依頼は 1 人だけ
    self.assertEqual(len(won), min(3, game.quests_per_day(WORLD, TOWN)))


PARTY_TOWN = "kofu"  # 大物（だいだらぼっち）と主（酒呑童子）の依頼が出る町（坂東）


def party_world(**change) -> dict:
  """大物・主の決まりを変えた world（post_chance・bid_rate を 1 にして、必ず貼られ、必ず望まれるようにする）。"""
  world = copy.deepcopy(WORLD)
  for kind in game.PARTY_TYPES:
    world["season"]["combat"]["party"][kind].update(bid_rate=1)
  world["season"]["combat"]["party"]["elite"].update(post_chance=1, **change)
  return world


def board_of(guild: dict, kind: str, town: str = PARTY_TOWN) -> list[dict]:
  return [e for e in guild["towns"][town] if e.get("type") == kind]


class PartyTest(unittest.TestCase):
  """大物（2 人）・主（3 人）の依頼: 貼り方・朝の糶で組になる・戦いの結果・報酬。"""

  def test_elite_is_posted_once_per_town(self):
    world, guild = party_world(), game.new_guild()
    game.refresh_guild(world, guild, DAY)
    for town in world["towns"]:
      elites = board_of(guild, "elite", town)
      self.assertEqual(len(elites), int(any(m["town"] == town for m in world["elites"].values())), town)
    e = board_of(guild, "elite")[0]
    self.assertTrue(game.quest_ok(world, e, steps=False))
    self.assertTrue(game.quest_text(world, e).startswith("【大物】 "))
    self.assertEqual(e["foe"], "rock_golem")
    game.refresh_guild(world, guild, DAY + timedelta(days=1))
    self.assertEqual([x["id"] for x in board_of(guild, "elite")], [e["id"]])  # 貼られている間は、もう 1 枚貼らない

  def test_elite_post_chance(self):
    """大物は、貼られていない朝に post_chance の割合で貼られる（受付が終われば、はがれてまた貼られる）。"""
    guild, days, posted = game.new_guild(), 400, 0
    for k in range(days):
      game.refresh_guild(WORLD, guild, DAY + timedelta(days=k))
      posted += len(board_of(guild, "elite"))
      guild["towns"][PARTY_TOWN] = [e for e in guild["towns"][PARTY_TOWN] if e.get("type") != "elite"]
    chance = WORLD["season"]["combat"]["party"]["elite"]["post_chance"]
    self.assertLess(abs(posted / days - chance), 0.05)

  def test_boss_wakes_after_elites_and_sleeps_again(self):
    guild = game.new_guild()
    guild["areas"] = {"bando": {"elites": WORLD["season"]["combat"]["party"]["boss"]["wake_after"]}}
    game.refresh_guild(WORLD, guild, DAY)
    (boss,) = board_of(guild, "boss")
    self.assertEqual(boss["foe"], "den_lord")
    self.assertTrue(game.quest_text(WORLD, boss).startswith("【主】 "))
    self.assertEqual(guild["areas"]["bando"], {"elites": 0, "woke": DAY.isoformat()})
    days = WORLD["season"]["combat"]["party"]["boss"]["open_days"]
    self.assertEqual(game.last_open_day(WORLD, boss), DAY + timedelta(days=days - 1))
    boss.update(status="failed", holder=["h1", "h2", "h3"])  # 負けても、受付の終わりは延びない
    game.refresh_guild(WORLD, guild, DAY + timedelta(days=2))
    (boss,) = board_of(guild, "boss")
    self.assertEqual((boss["status"], boss["returned"], boss["woke"]), ("open", True, DAY.isoformat()))
    self.assertEqual(game.last_open_day(WORLD, boss), DAY + timedelta(days=days - 1))
    game.refresh_guild(WORLD, guild, DAY + timedelta(days=days))
    self.assertEqual(board_of(guild, "boss"), [])  # 討たれないまま眠った
    self.assertEqual(guild["areas"]["bando"]["elites"], 0)

  def test_auction_forms_a_party(self):
    world = party_world()
    states = {h: hero(h, place=PARTY_TOWN, home_town=PARTY_TOWN) for h in ("h1", "h2", "h3")}
    guild = game.new_guild()
    game.morning_auction(world, guild, DAY, states, list(states))
    auction = guild["auction"]
    (eid,) = auction["parties"]
    party = auction["parties"][eid]
    self.assertEqual(len(party["members"]), 2)
    self.assertEqual(set(party["battle"]["hp"]), set(party["members"]))
    for h in party["members"]:
      self.assertEqual(auction["won"][h], eid)
      self.assertTrue(any("と組んで" in n for n in auction["notes"][h]))
    (left,) = set(states) - set(party["members"])
    self.assertNotEqual(auction["won"].get(left), eid)  # 3 人目はくじに外れ、ひとりの依頼を選び直す
    self.assertTrue(any("くじに外れた" in n for n in auction["notes"][left]))

  def test_one_bidder_cannot_take_a_party_quest(self):
    world = party_world()
    states = {"h1": hero("h1", place=PARTY_TOWN, home_town=PARTY_TOWN)}
    guild = game.new_guild()
    game.morning_auction(world, guild, DAY, states, list(states))
    auction = guild["auction"]
    self.assertEqual(auction["parties"], {})
    self.assertTrue(any("そろわなかった" in n for n in auction["notes"]["h1"]))
    self.assertIn(auction["won"]["h1"], {e["id"] for e in guild["towns"][PARTY_TOWN] if "type" in e})
    self.assertNotIn(guild["auction"]["won"]["h1"], {e["id"] for e in board_of(guild, "elite")})

  def play_party(self, battle: dict, days: int = 1):
    world = party_world()
    states = {h: hero(h, place=PARTY_TOWN, home_town=PARTY_TOWN) for h in ("h1", "h2")}
    for s in states.values():
      s["day"] = 1  # 旅立ちの日の支度（道場）を飛ばす
      s["hero"]["food"] = {"kiji": world["season"]["food"]["keep"]}  # 依頼の前に採取に行かない
    guild = game.new_guild()
    with mock.patch.object(game, "party_battle", return_value=battle):
      for k in range(days):
        d = DAY + timedelta(days=k)
        game.morning_auction(world, guild, d, states, list(states))
        for h in states:
          game.advance(world, states[h], d, None, guild)
        guild.pop("auction", None)
    return world, states, guild

  def test_party_wins_and_each_gets_the_reward(self):
    battle = {"win": True, "time": 80.0, "timeout": False, "hp": {"h1": 30, "h2": 0}}
    world, states, guild = self.play_party(battle)
    reward = world["season"]["combat"]["party"]["elite"]["reward"]
    for h, s in states.items():
      rec = s["record"]
      self.assertEqual((rec["elites_won"], rec["quests_done"], rec["skills_learned"]), (1, 1, 0), h)
      self.assertEqual(s["slain"], {"rock_golem": 1})
      self.assertIsNone(s["quest"])
      self.assertTrue(any("討ち取った" in e for e in s["last"]["events"]))
      self.assertTrue(any("戦法の枠が 1 つ開いた（1 枠）" in e for e in s["last"]["events"]))
      self.assertEqual(game.tactic_slots(world, s), 1)
      self.assertGreater(s["hero"]["gold"], 0)  # お金（#588。町で丸薬を買うと減る）
      self.assertTrue(any(f"+{reward['gold']}文" in e for e in s["last"]["events"]))
    self.assertEqual(states["h2"]["hero"]["hp"], 1)  # 倒れていても、勝てば HP 1 で帰る
    self.assertEqual(guild["areas"]["bando"]["elites"], 1)  # 組で 1 体
    self.assertEqual([e["status"] for e in board_of(guild, "elite")], ["done"])

  def test_slot_opens_only_on_the_first_kill(self):
    """戦法の枠（#574）: はじめて討った大物・主だけ。同じ相手は 2 度目から開かない。昔の依頼の reward（skill・art）も落ちない。"""
    day = day_of(hero(), guild=game.new_guild())
    old = {
      "type": "elite",
      "foe": "rock_golem",
      "town": PARTY_TOWN,
      "reward": {"gold": 60, "skill": "dojo", "art": 0.05},
    }
    with (
      mock.patch.object(day, "settle", return_value=False),
      mock.patch.object(game, "quest_text", return_value="大物"),
    ):
      for _ in range(2):
        day.state["quest"] = dict(old)
        day.report_party(dict(old))
    self.assertEqual(sum("戦法の枠" in e for e in day.events), 1)
    self.assertEqual(game.tactic_slots(WORLD, day.state), 1)
    self.assertEqual(day.state["skills"], [])  # 特性は授からない

  def test_boss_takes_two_days(self):
    """主は 3 人で 2 日（1 日目は霊場へ向かい、2 日目に戦って戻る）。1 日目の終わりも依頼を持ち、高札は受注中のまま。"""
    world = party_world()
    world["season"]["combat"]["party"]["elite"].update(post_chance=0.01)
    states = {h: hero(h, place=PARTY_TOWN, home_town=PARTY_TOWN) for h in ("h1", "h2", "h3")}
    for s in states.values():
      s["day"] = 1
      s["hero"]["food"] = {"kiji": world["season"]["food"]["keep"]}  # 依頼の前に採取に行かない
    guild = game.new_guild()
    guild["areas"] = {"bando": {"elites": world["season"]["combat"]["party"]["boss"]["wake_after"]}}
    battle = {"win": True, "time": 150.0, "timeout": False, "hp": {"h1": 200, "h2": 0, "h3": 90}}
    with mock.patch.object(game, "party_battle", return_value=battle):
      game.morning_auction(world, guild, DAY, states, list(states))
      (eid,) = guild["auction"]["parties"]
      self.assertTrue(eid.endswith("-boss"))
      for h in states:
        game.advance(world, states[h], DAY, None, guild)
      guild.pop("auction")
      for s in states.values():
        self.assertEqual(s["quest"]["id"], eid)  # まだ霊場へ向かっている
      self.assertEqual(game.release_orphans(guild, states), 0)
      self.assertEqual(board_of(guild, "boss")[0]["status"], "held")
      d2 = DAY + timedelta(days=1)
      game.morning_auction(world, guild, d2, states, list(states))
      self.assertFalse(set(guild["auction"]["bidders"]) & set(states))  # 依頼の途中なので糶に出ない
      for h in states:
        game.advance(world, states[h], d2, None, guild)
    for s in states.values():
      self.assertIsNone(s["quest"])
      self.assertEqual((s["record"]["bosses_won"], s["slain"]), (1, {"den_lord": 1}))
      boss = WORLD["season"]["combat"]["party"]["boss"]["reward"]["gold"]
      self.assertTrue(any(f"+{boss}文" in e for e in s["last"]["events"]))
      self.assertTrue(any("戦法の枠が 1 つ開いた" in e for e in s["last"]["events"]))
    self.assertEqual(guild["areas"]["bando"]["elites"], 0)  # 主を討っても、大物の数は増えない

  def test_party_bids_only_in_the_first_round(self):
    """大物・主を望むのは糶の最初の回だけ。そろわなければ、あとの回は 1 人で受ける依頼から選ぶ。"""
    world, board = (
      party_world(),
      [
        {"id": "e", "status": "open", "type": "elite"},
        {"id": "q", "status": "open"},
      ],
    )
    self.assertEqual(game.pick_bid(world, board, hero(), random.Random(0), True)["id"], "e")
    self.assertEqual(game.pick_bid(world, board, hero(), random.Random(0), False)["id"], "q")

  def test_broken_boss_entry_is_dropped(self):
    guild = game.new_guild()
    guild["areas"] = {"bando": {"elites": 3}}
    game.refresh_guild(WORLD, guild, DAY)
    (boss,) = board_of(guild, "boss")
    del boss["woke"]
    self.assertFalse(game.quest_ok(WORLD, boss, steps=False))
    game.refresh_guild(WORLD, guild, DAY + timedelta(days=1))  # 落ちずに、はがす
    self.assertEqual(board_of(guild, "boss"), [])

  def test_party_loses(self):
    battle = {"win": False, "time": 120.0, "timeout": False, "hp": {"h1": 0, "h2": 12}}
    _, states, guild = self.play_party(battle)
    self.assertEqual(states["h1"]["record"]["deaths"], 1)  # 倒れたもののふは力尽きる
    self.assertEqual(states["h2"]["record"]["deaths"], 0)
    self.assertEqual(states["h2"]["record"]["quests_failed"], 1)
    self.assertTrue(any("生きて退いた（生命 12/" in e for e in states["h2"]["last"]["events"]))  # 生命はそのまま
    for s in states.values():
      self.assertEqual(s["record"]["elites_won"], 0)
      self.assertIsNone(s["quest"])
    (e,) = board_of(guild, "elite")
    self.assertEqual(e["status"], "failed")
    game.refresh_guild(party_world(), guild, DAY + timedelta(days=1))
    self.assertEqual((e["status"], e["returned"]), ("open", True))  # 翌朝、受付中に戻る

  def test_release_orphans_with_a_party(self):
    guild = {"towns": {PARTY_TOWN: [{"id": "x", "status": "held", "holder": ["h1", "h2"]}]}}
    states = {"h1": hero("h1"), "h2": hero("h2", quest={"id": "x"})}
    self.assertEqual(game.release_orphans(guild, states), 0)  # 組のだれかがまだ持っている
    self.assertEqual(game.release_orphans(guild, states, keep={"h2"}), 0)
    states["h2"]["quest"] = None
    self.assertEqual(game.release_orphans(guild, states), 1)
    self.assertEqual(guild["towns"][PARTY_TOWN][0]["status"], "failed")


class AdvanceTest(unittest.TestCase):
  def test_advance_once_per_day(self):
    state = hero()
    guild = game.new_guild()
    self.assertTrue(game.advance(WORLD, state, DAY, None, guild))
    self.assertFalse(game.advance(WORLD, state, DAY, None, guild))
    self.assertEqual(state["day"], 1)
    self.assertEqual(state["journal"][0]["date"], DAY.isoformat())
    self.assertEqual(state["last"]["events"], state["journal"][0]["text"].split(" / "))

  def test_rest_day(self):
    state = hero()
    state["hero"]["hp"] = 1
    game.advance(WORLD, state, DAY, 0)
    self.assertGreater(state["hero"]["hp"], 1)

  def test_inbox_goes_to_the_journal(self):
    state = hero()
    state["inbox"] = ["お知らせ"]
    game.advance(WORLD, state, DAY, 0)
    self.assertEqual(state["last"]["events"][0], "お知らせ")
    self.assertNotIn("inbox", state)

  def test_many_heroes_many_days(self):
    """10 人で 30 日進めても壊れず、物の怪を倒し、スキルを学ぶ。"""
    states = {f"h{i}": hero(f"h{i}") for i in range(10)}
    guild = game.new_guild()
    for k in range(30):
      d = DAY + timedelta(days=k)
      order = list(states)
      random.Random(k).shuffle(order)
      game.morning_auction(WORLD, guild, d, states, order)
      for hid in order:
        self.assertTrue(game.advance(WORLD, states[hid], d, None, guild))
      guild.pop("auction", None)
      game.duel_ranking(WORLD, list(states.values()), d)
    for s in states.values():
      top = game.stats(WORLD, s)["max_hp"]
      self.assertTrue(0 <= s["hero"]["hp"] <= top)
      self.assertGreaterEqual(s["hero"]["gold"], 0)
      self.assertEqual(s["duel"]["date"], d.isoformat())
    self.assertGreater(sum(s["record"]["kills"] for s in states.values()), 100)
    self.assertGreater(sum(s["record"]["skills_learned"] for s in states.values()), 5)
    self.assertGreater(sum(s["record"]["quests_done"] for s in states.values()), 50)


def hid_of(temper: str) -> str:
  """気質が temper になる、もののふの ID。"""
  return next(f"t{i}" for i in range(1000) if game.temper_of(WORLD, f"t{i}") == temper)


class TemperTest(unittest.TestCase):
  """もののふの気質（#559）。"""

  def test_temper_is_fixed_by_id(self):
    for tid in game.tempers(WORLD):
      hid = hid_of(tid)
      self.assertEqual(game.new_state(WORLD, hid)["temper"], tid)
      self.assertEqual(game.temper_of(WORLD, hid), tid)

  def test_deal_tempers_evenly(self):
    """名簿のもののふの間で気質の人数をそろえる（#564）。変わるもののふは少なくし、変わったら日誌で知らせる。"""
    states = [hero(f"h{i}", day=10) for i in range(1, 31)]
    before = {s["id"]: s["temper"] for s in states}
    dealt = game.deal_tempers(WORLD, states)
    self.assertEqual(sorted(dealt), sorted(before))
    counts = collections.Counter(s["temper"] for s in states)
    self.assertEqual(sorted(counts.values()), [7, 7, 8, 8])
    changed = [s for s in states if s["temper"] != before[s["id"]]]
    most = max(collections.Counter(before.values()).values())
    self.assertLessEqual(len(changed), most - 7)  # 多すぎた気質の分だけが変わる
    for s in changed:
      self.assertIn(f"気質を見直し、{game.temper(WORLD, s)['name']}になった", s["inbox"][-1])
    self.assertFalse(any(s.get("inbox") for s in states if s not in changed))
    self.assertEqual(game.deal_tempers(WORLD, states), [])  # 一度配ったら、もう配らない
    newcomer = hero("h31")
    game.deal_tempers(WORLD, [*states, newcomer])
    self.assertIn(newcomer["temper"], [k for k, n in counts.items() if n == 7])  # 少ない気質に入る
    self.assertNotIn("inbox", newcomer)  # まだ旅をしていないので、知らせない

  def test_old_state_gets_a_temper(self):
    old = hero("h3")
    del old["temper"]
    del old["temper_dealt"]
    with tempfile.TemporaryDirectory() as d:
      path = Path(d) / "h3.json"
      path.write_text(json.dumps(old), encoding="utf-8")
      self.assertEqual(game.load_state(WORLD, path, "h3")["temper"], game.temper_of(WORLD, "h3"))
      path.write_text(json.dumps({**old, "temper": "gone"}), encoding="utf-8")
      self.assertEqual(game.load_state(WORLD, path, "h3")["temper"], game.temper_of(WORLD, "h3"))

  def board(self, town: str) -> list[dict]:
    guild = game.new_guild()
    game.refresh_guild(WORLD, guild, DAY)
    return [e for e in guild["towns"][town] if e.get("type") not in game.PARTY_TYPES]

  def share(self, state: dict, board: list[dict], pred) -> float:
    picks = [game.pick_quest(board, state, random.Random(i), world=WORLD) for i in range(400)]
    return sum(1 for p in picks if pred(p)) / len(picks)

  def test_local_likes_hunts_and_merchant_likes_deliveries(self):
    town = next(t for t in WORLD["towns"] if {e["type"] for e in self.board(t)} == {"hunt", "deliver"})
    board = self.board(town)
    away = next(t for t in WORLD["towns"] if t != town)  # 生まれた町の外で比べる（地元は帰る配達も好むため）
    local = hero(hid_of("local"), place=town)
    merchant = hero(hid_of("merchant"), place=town)
    with mock.patch.object(game, "start_town", return_value=away):
      local_hunts = self.share(local, board, lambda e: e["type"] == "hunt")
    merchant_hunts = self.share(merchant, board, lambda e: e["type"] == "hunt")
    self.assertGreater(local_hunts, merchant_hunts)

  def test_bold_likes_hard_quests(self):
    easy = {"id": "e", "status": "open", "type": "hunt", "town": TOWN, "place": TOWN, "count": 1}
    hard = {**easy, "id": "h", "count": 5}
    bold = hero(hid_of("bold"))
    self.assertGreater(game.quest_weight(WORLD, bold, hard), game.quest_weight(WORLD, bold, easy))
    merchant = hero(hid_of("merchant"))
    self.assertEqual(game.quest_weight(WORLD, merchant, hard), game.quest_weight(WORLD, merchant, easy))

  def test_goal_towns(self):
    local = hero(hid_of("local"))
    self.assertEqual(game.goal_towns(WORLD, local), [game.start_town(WORLD, local["id"])])
    seeker = hero(hid_of("seeker"))
    goals = game.goal_towns(WORLD, seeker)
    stat = game.seek_stat(WORLD, seeker)
    self.assertTrue(goals)
    self.assertTrue(all(game.dojo_stat(WORLD, t) == stat for t in goals))
    learnable = {game.dojo_stat(WORLD, t) for t in WORLD["towns"]}
    self.assertEqual(stat, max(learnable, key=lambda st: seeker["stats"][st]))
    self.assertEqual(game.goal_towns(WORLD, hero(hid_of("bold"))), [])

  def test_goal_quests_are_preferred(self):
    seeker = hero(hid_of("seeker"))
    goal = game.goal_towns(WORLD, seeker)[0]
    other = next(t for t in WORLD["towns"] if t not in game.goal_towns(WORLD, seeker))
    to_goal = {"id": "g", "status": "open", "type": "deliver", "town": other, "place": goal}
    elsewhere = {**to_goal, "id": "o", "place": next(t for t in WORLD["towns"] if t not in (goal, other))}
    rate = WORLD["season"]["tempers"]["seeker"]["goal_rate"]
    if elsewhere["place"] in game.goal_towns(WORLD, seeker):
      self.skipTest("目指す町の外の届け先がない")
    self.assertEqual(game.quest_weight(WORLD, seeker, to_goal), rate * game.quest_weight(WORLD, seeker, elsewhere))

  def test_patrol_heads_for_the_goal(self):
    local = hero(hid_of("local"))
    home = game.start_town(WORLD, local["id"])
    far = max(WORLD["towns"], key=lambda t: WORLD["dist"][t].get(home, 0))
    local["place"] = far
    best = min(WORLD["dist"].get(o, {}).get(home, W.BIG) for o in WORLD["neighbors"][far])
    for i in range(20):
      to = game.patrol(WORLD, local, random.Random(i))["place"]
      self.assertEqual(WORLD["dist"].get(to, {}).get(home, W.BIG), best)

  def test_stay_days_follow_the_temper(self):
    local = hero(hid_of("local"))
    home = game.start_town(WORLD, local["id"])
    t = WORLD["season"]["tempers"]["local"]
    local.update(place=home, stay={"town": home, "since": DAY.isoformat()})
    self.assertFalse(game.stay_over(WORLD, local, DAY + timedelta(days=t["stay_days"] - 1)))
    self.assertTrue(game.stay_over(WORLD, local, DAY + timedelta(days=t["stay_days"])))
    away = next(x for x in WORLD["towns"] if x != home)
    local.update(place=away, stay={"town": away, "since": DAY.isoformat()})
    self.assertTrue(game.stay_over(WORLD, local, DAY + timedelta(days=t["away_days"])))
    self.assertFalse(game.stay_over(WORLD, local, DAY + timedelta(days=t["away_days"] - 1)))

  def test_stay_in_the_goal_town_when_the_board_is_empty(self):
    local = hero(hid_of("local"))
    home = game.start_town(WORLD, local["id"])
    local["place"] = home
    guild = game.new_guild()
    game.refresh_guild(WORLD, guild, DAY)
    for e in guild["towns"][home]:
      e["status"] = "held"
    day = day_of(local, guild=guild)
    day.take_quest(home)
    self.assertIsNone(local["quest"])
    self.assertIn("離れず", "".join(day.events))
    bold = hero(hid_of("bold"), place=home)
    day = day_of(bold, guild=guild)
    day.take_quest(home)
    self.assertEqual(bold["quest"]["type"], "patrol")


class TeamBattleTest(unittest.TestCase):
  """団体戦（#560）。"""

  def states(self, n: int) -> list[dict]:
    return [hero(f"h{i}") for i in range(1, n + 1)]

  def test_teams_are_even_and_fixed_by_date(self):
    states = self.states(35)
    teams = game.make_teams(WORLD, states, DAY)
    self.assertEqual(sorted(len(t) for t in teams), [8, 9, 9, 9])
    self.assertEqual(sorted(s["id"] for t in teams for s in t), sorted(s["id"] for s in states))
    ids = [[s["id"] for s in t] for t in teams]
    self.assertEqual(ids, [[s["id"] for s in t] for t in game.make_teams(WORLD, list(reversed(states)), DAY)])
    self.assertNotEqual(ids, [[s["id"] for s in t] for t in game.make_teams(WORLD, states, DAY + timedelta(days=1))])
    self.assertEqual(len(game.make_teams(WORLD, self.states(20), DAY)), 2)
    self.assertEqual(sorted(len(t) for t in game.make_teams(WORLD, self.states(11), DAY)), [5, 6])
    self.assertEqual(game.make_teams(WORLD, self.states(10), DAY), [])  # 組が 2 つにならない

  def test_round_robin_and_records(self):
    states = self.states(30)
    for s in states:
      s["last"] = {"date": DAY.isoformat(), "events": ["江戸に着いた"]}
      s["journal"] = [{"date": DAY.isoformat(), "text": "江戸に着いた"}]
    hp = [s["hero"]["hp"] for s in states]
    table = game.team_battle(WORLD, states, DAY)
    self.assertEqual([r["name"] for r in table], ["一の組", "二の組", "三の組"])
    self.assertEqual(sum(r["wins"] for r in table), 3)  # 3 組の総当たりは 3 戦
    self.assertTrue(all(r["wins"] + r["losses"] == 2 for r in table))
    self.assertEqual(hp, [s["hero"]["hp"] for s in states])  # 冒険の HP には響かない
    for s in states:
      row = next(r for r in table if s["id"] in r["members"])
      self.assertEqual(
        s["team"],
        {"date": DAY.isoformat(), "name": row["name"], "size": 10, "wins": row["wins"], "losses": row["losses"]},
      )
      self.assertEqual((s["record"]["team_wins"], s["record"]["team_losses"]), (row["wins"], row["losses"]))
      self.assertIn(f"団体戦: {row['name']}（10 人）で", s["journal"][0]["text"])
    again = self.states(30)
    self.assertEqual(table, game.team_battle(WORLD, again, DAY))  # 同じ日なら同じ結果
    totals = [(s["record"]["team_wins"], s["record"]["team_losses"]) for s in states]
    game.team_battle(WORLD, states, DAY)  # 同じ日をもう一度しても、通算は二重にならない
    self.assertEqual(totals, [(s["record"]["team_wins"], s["record"]["team_losses"]) for s in states])
    game.team_battle(WORLD, states, DAY + timedelta(days=1))
    self.assertTrue(all(s["record"]["team_wins"] + s["record"]["team_losses"] == 4 for s in states))  # 通算

  def test_no_team_battle_for_ten_or_fewer(self):
    states = self.states(10)
    self.assertEqual(game.team_battle(WORLD, states, DAY), [])
    self.assertTrue(all(s["team"] is None for s in states))

  def test_team_names(self):
    self.assertEqual(game.team_name(0), "一の組")
    self.assertEqual(game.team_name(9), "十の組")
    self.assertEqual(game.team_name(10), "11の組")

  def test_old_state_has_no_team(self):
    old = hero("h2")
    del old["team"]
    old["record"].pop("team_wins")
    with tempfile.TemporaryDirectory() as d:
      path = Path(d) / "h2.json"
      path.write_text(json.dumps(old), encoding="utf-8")
      state = game.load_state(WORLD, path, "h2")
      self.assertIsNone(state["team"])
      self.assertEqual(state["record"]["team_wins"], 0)
      path.write_text(json.dumps({**old, "team": {"name": "x"}}), encoding="utf-8")
      self.assertIsNone(game.load_state(WORLD, path, "h2")["team"])


class DuelTest(unittest.TestCase):
  def test_duel_uses_full_hp_and_leaves_state_alone(self):
    a, b = hero("h1"), hero("h2")
    a["hero"]["hp"] = 1
    before = copy.deepcopy((a, b))
    wins = game.duel(WORLD, a, b, random.Random(0))
    self.assertEqual(sum(wins), WORLD["season"]["combat"]["duel_bouts"])
    self.assertEqual((a, b), before)

  def test_stronger_hero_wins(self):
    strong = hero("h1", stats={k: 50 for k in B.STATS})
    strong["skills"] = [rate(stat, 1000) for stat in ("might", "vit", "guard", "sight")]
    weak = hero("h2", stats={k: 50 for k in B.STATS})
    self.assertEqual(game.duel(WORLD, strong, weak, random.Random(0)), (2, 0))

  def test_ranking(self):
    states = [hero(f"h{i}") for i in range(5)]
    for s in states:
      s["last"] = {"date": DAY.isoformat(), "actions": 3, "events": ["旅をした"]}
      s["journal"] = [{"date": DAY.isoformat(), "actions": 3, "text": "旅をした"}]
    rows = game.duel_ranking(WORLD, states, DAY)
    bouts = WORLD["season"]["combat"]["duel_bouts"]
    self.assertEqual(len(rows), 5)
    self.assertEqual(sum(r["wins"] for r in rows), 10 * bouts)  # 10 組
    self.assertEqual([r["wins"] for r in rows], sorted((r["wins"] for r in rows), reverse=True))
    for prev, row in zip(rows, rows[1:]):
      self.assertEqual(row["rank"] == prev["rank"], row["wins"] == prev["wins"])  # 同じ勝ち数は同じ順位
    for s in states:
      d = s["duel"]
      self.assertEqual((d["of"], d["wins"] + d["losses"]), (5, 4 * bouts))
      self.assertEqual(s["best_rank"], d["rank"])
      self.assertIn(f"総当たりの番付: {d['rank']} 位", s["last"]["events"][-1])
      self.assertIn("総当たりの番付", s["journal"][0]["text"])
    self.assertEqual(rows, game.duel_ranking(WORLD, copy.deepcopy(states), DAY))  # 日付で決まる

  def test_best_rank_keeps_the_best(self):
    states = [hero("h1"), hero("h2")]
    states[0]["best_rank"] = 1
    game.duel_ranking(WORLD, states, DAY)
    self.assertEqual(states[0]["best_rank"], 1)

  def test_one_hero_has_no_ranking(self):
    s = hero()
    self.assertEqual(game.duel_ranking(WORLD, [s], DAY), [])
    self.assertIsNone(s["duel"])


if __name__ == "__main__":
  unittest.main()
