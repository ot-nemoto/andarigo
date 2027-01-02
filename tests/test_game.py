"""ゲームの進め方（scripts/game.py）のテスト: 能力とスキル・道場・戦い・依頼と高札・旅・状態の読み書き・総当たりの番付。

調練の型との模擬戦は、ふだんは軽くする（LIGHT_TRIALS）。勝つ割合の高い低いを見るテストだけ、full_trials() の中で
本番の回数にする（#875）。"""

import collections
import copy
import json
import os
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
SWAP_TRIALS, LIGHT_TRIALS = game.SWAP_TRIALS, 5  # 調練の型 1 つと戦う回数（本番・ふだんのテスト）


def setUpModule():
  patcher = mock.patch.object(game, "SWAP_TRIALS", LIGHT_TRIALS)
  patcher.start()
  unittest.addModuleCleanup(patcher.stop)


def full_trials():
  """この中では、本番と同じ回数だけ戦わせる。"""
  return mock.patch.object(game, "SWAP_TRIALS", SWAP_TRIALS)


def hero(hid: str = "h1", **change) -> dict:
  state = game.new_state(WORLD, hid, "試し")
  state.update(change)
  return state


def day_of(state: dict, seed: int = 0, guild: dict | None = None) -> game.Day:
  """新しい糶の回の Day（依頼を受けた・道場で学んだなどの目印を消す。#611）。"""
  state["turn"] = {}
  return game.Day(WORLD, state, DAY, random.Random(seed), guild)


def at(n: int) -> tuple[date, int]:
  """DAY の 1 回目の張り出しから n 回あとの張り出しの (日付, その日の何回目)（#612）。"""
  return game.tick_date(WORLD, game.tick(WORLD, DAY) + n)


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

  def test_untie(self):
    """いちばん高い能力が同点なら 1 だけずらす。合計は変わらず、直したものはもう変わらない（#939）。"""

    def stats(*values):
      return dict(zip(B.STATS, values, strict=True))

    for before, after in (
      ((66, 34, 61, 85, 85, 5, 37, 27), (66, 34, 61, 86, 84, 5, 37, 27)),
      ((90, 90, 90, 50, 40, 20, 10, 10), (91, 89, 90, 50, 40, 20, 10, 10)),
      ((200, 0, 200, 0, 0, 0, 0, 0), (200, 1, 199, 0, 0, 0, 0, 0)),  # 上限なので足せない
      ((60, 50, 50, 50, 50, 50, 50, 40), (60, 50, 50, 50, 50, 50, 50, 40)),
    ):
      self.assertEqual(game.untie(stats(*before), 200), stats(*after))
      self.assertEqual(game.untie(stats(*after), 200), stats(*after))
    tie = stats(66, 34, 61, 85, 85, 5, 37, 27)
    self.assertEqual(game.untie(tie, 200, "vit"), stats(66, 34, 61, 84, 86, 5, 37, 27))  # 高くするほうを選べる
    self.assertEqual(game.untie(tie, 200, "sight"), game.untie(tie, 200))  # 同点でないものは選ばれない

  def test_the_best_stat_is_balanced_for_new_heroes(self):
    """h151 からは、いちばん高い人が少ない能力から埋まる。h150 までは配ったまま（#939）。"""
    total, cap = (WORLD["season"]["hero"][k] for k in ("total", "stat_max"))
    got = [game.random_stats(WORLD, f"h{i}") for i in range(1, 401)]
    for s in got:
      self.assertEqual((sum(s.values()), sorted(s.values())[-2] < max(s.values()) <= cap), (total, True))
    self.assertEqual(got[:150], [game.dealt_stats(total, cap, f"h{i}") for i in range(1, 151)])
    spread = []
    for n in range(150, 401):
      count = collections.Counter(game.best_stat(s) for s in got[:n])
      spread.append(max(count.values()) - min(count[k] for k in B.STATS))
    even = next(i for i, x in enumerate(spread) if x <= 1)  # 差は広がらずに 1 以下になり、そのあとも 1 以下のまま
    self.assertEqual(spread[:even], sorted(spread[:even], reverse=True))
    self.assertLess(even, 50)
    self.assertLessEqual(max(spread[even:]), 1)
    dealt = game.dealt_stats(total, cap, "h151")  # 値は入れ替えるだけ
    self.assertEqual(sorted(got[150].values()), sorted(dealt.values()))
    game._bests.cache_clear()  # 先の番号から聞いても同じ
    self.assertEqual(game.random_stats(WORLD, "h400"), got[399])

  def test_load_state_unties_the_stats(self):
    """同点をなくす前に配った状態は、読むときに能力だけ直す（#939）。"""
    state = game.new_state(WORLD, "h17", "つぐみ")
    old = {**state, "stats": {**state["stats"], "art": 85, "vit": 85}, "goals": None}
    self.assertEqual((state["stats"]["art"], state["stats"]["vit"]), (84, 86))
    with tempfile.TemporaryDirectory() as d:
      path = Path(d) / "h17.json"
      path.write_text(json.dumps(old), encoding="utf-8")
      self.assertEqual(game.load_state(WORLD, path, "h17", "つぐみ"), {**state, "goals": None})

  def test_random_stats_keep_the_cap(self):
    """1 つの能力は hero.stat_max まで。超えた分はほかの能力に配り直し、合計は total のまま。"""
    cap = WORLD["season"]["hero"]["stat_max"]
    free = copy.deepcopy(WORLD)
    free["season"]["hero"]["stat_max"] = free["season"]["hero"]["total"]
    ids = [f"x{i}" for i in range(300)]
    # 上限がなければ上限を超える ID が入っている（配り直しを通る）ことを先に確かめる
    self.assertTrue(any(max(game.random_stats(free, i).values()) > cap for i in ids))
    for i in ids:
      s = game.random_stats(WORLD, i)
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
    state["skills"] += [flat("might", 10), flat("might", 20)]  # 同じ能力も重ねて付く（#576）
    s = game.stats(WORLD, state)
    self.assertEqual(s["might"], 50 + 10 + 20)
    self.assertEqual(s["max_hp"], B.max_hp({"vit": 50}))
    state["skills"].append(flat("vit", 20))
    self.assertEqual(game.stats(WORLD, state)["max_hp"], B.max_hp({"vit": 70}))
    self.assertEqual(state["stats"]["might"], 50)  # 状態の能力は変えない

  def test_old_rate_skills_become_flat(self):
    """前の形式の「+n%」は、読み込むときに、実際に上がっていた量の「+n」に直す（四捨五入。1 に満たなければ 1。#748）。"""
    state = hero(stats={k: 50 for k in B.STATS} | {"wit": 0, "sight": 97, "might": 53})
    state["skills"] = [rate("wit", 20), rate("sight", 20), flat("spi", 20), rate("might", 5)]
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / "h1.json"
      path.write_text(json.dumps(state), encoding="utf-8")
      got = game.load_state(WORLD, path, "h1")
    self.assertEqual(got["skills"], [flat("wit", 1), flat("sight", 19), flat("spi", 20), flat("might", 3)])
    for bad in (
      {"kind": "rate"},
      {"stat": "might", "kind": "rate", "value": "x"},
      None,
    ):  # 壊れた特性は、そのまま捨てる
      self.assertFalse(game.skill_ok(game.flat_skill(state, bad)))

  def test_skill_text(self):
    self.assertEqual(game.skill_text(WORLD, flat("wit", 15)), "軍略 +15")

  def test_tactics_do_not_raise_stats_but_reach_the_fighter(self):
    """戦法（#574）は能力を上げず、fighter に入る。禁呪（結界・甘露）は持ち主の能力で決まり、組の全員に効く（#584）。"""
    state = hero(tactics=["barrier", "undying"])
    st = game.stats(WORLD, state)
    self.assertEqual(st["guard"], state["stats"]["guard"])
    self.assertEqual(game.tactic_effects(WORLD, state), {"barrier": 0.006, "undying": 0.008})
    other = hero("h2")
    me, mate = game.team_fighters(WORLD, [state, other])
    g = min(B.BARRIER_MAX, 0.006 * (st["guard"] + st["sight"]) / 2)
    self.assertAlmostEqual(mate["fx"]["ward"], g)  # 結界は受ける一撃を軽くする（#683）
    self.assertEqual(mate["s0"]["guard"], game.stats(WORLD, other)["guard"])
    self.assertAlmostEqual(me["guts"], min(1.0, 0.008 * (st["vit"] + st["mob"]) / 2))
    self.assertEqual(mate["guts"], 0)

  def test_effects_are_gathered_by_kind(self):
    """戦法の効きは、効き方ごとにまとめる（battle.ART_CAPS で止める）。"""
    self.assertEqual(game.tactic_effects(WORLD, hero(tactics=["wall", "rally"])), {"wall": 0.005, "rally": 0.003})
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
    """候補のうち、まだ使われていない名を、もののふごとにばらけて選ぶ（#785）。手で付けた名（空なら二つ名なし）はそのまま。後ろに足しても前は変わらない。"""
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
    self.assertEqual(sorted(list(same.values()).count(t) for t in ("甲の", "乙の")), [2, 3])  # かたよらずに使う
    self.assertEqual(len(set(list(same.values())[:2])), 2)

  def test_hero_titles_are_spread_and_stable(self):
    """候補の先頭に寄らない。候補を足しても、二つ名は、足した名に変わるか、そのあおりで変わるかのほかは同じ（#785）。"""
    world = copy.deepcopy(WORLD)
    world["season"]["titles"] |= {"top_min": 999, "flat_max": 998}
    pool = world["season"]["titles"]["flat"] = [f"名{i}の" for i in range(16)]
    firsts = {game.hero_titles(world, [{"id": f"h{i}"}])[f"h{i}"] for i in range(1, 41)}
    self.assertGreater(len(firsts), 10)  # 1 人ずつ選んでも、いろいろな名になる
    one = {i: game.hero_titles(world, [{"id": f"h{i}"}])[f"h{i}"] for i in range(1, 41)}
    world["season"]["titles"]["flat"] = ["新しい名の", *pool]
    for i, before in one.items():
      self.assertIn(game.hero_titles(world, [{"id": f"h{i}"}])[f"h{i}"], (before, "新しい名の"))

  def test_title_names_do_not_look_like_other_names(self):
    """二つ名の候補は 3 文字＋「の」で重ならず、スキル・型・物の怪・町の名前と含み合わない（#785）。"""
    titles, season = WORLD["season"]["titles"], WORLD["season"]
    pools = [*titles["top"].values(), *titles["stat"].values(), titles["flat"]]
    names = [t for pool in pools for t in pool]
    self.assertEqual({(len(t), t[-1]) for t in names}, {(4, "の")})
    self.assertEqual(len(set(names)), len(names))
    others = [x["name"] for x in (*game.tactics(WORLD).values(), *game.blessings(WORLD).values())]
    others += [x["name"] for x in season["types"].values()]
    others += [x["name"] for key in ("elites", "bosses", "monsters", "places") for x in WORLD[key].values()]
    self.assertEqual([(t, x) for t in names for x in others if x in t[:-1] or t[:-1] in x], [])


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
    state["skills"] = [flat("guard", 10), flat("guard", 10)]
    state["hero"]["gold"] = 777
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / "h1.json"
      game.save_state(state, path)
      self.assertEqual(game.load_state(WORLD, path, "h1", "試し"), state)
      # 壊れたファイル・ないファイルは test_corrupt_files.py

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

  def test_load_leaves_a_road_that_is_gone(self):
    """旅の途中で道がなくなったら、出た町に戻る（#871 で、広島〜豊後府内の航路を湯築で 2 つに分けた）。"""
    for place, to, kept in (
      ("hiroshima", "funai", False),
      ("hiroshima", "yuzuki", True),
      ("osaka", "shozui", False),  # #872 で、洲本と鞆で 2 つに分けた
      ("bizen_fukuoka", "hiroshima", False),
      ("tomo", "yuzuki", False),  # #883 で、能島と塩飽で 2 つに分けた
      ("tomo", "shozui", False),
      ("tomo", "noshima", True),
    ):
      state = hero()
      state.update(place=place, road={"to": to, "left": 2})
      with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "h1.json"
        path.write_text(json.dumps(state), encoding="utf-8")
        got = game.load_state(WORLD, path, "h1")
      self.assertEqual((got["place"], got["road"]), (place, state["road"] if kept else None))

  def test_old_level_state_is_migrated(self):
    """レベル制のころの状態は、名前・居場所・日にち・日誌だけを引き継ぎ、能力は配り直す（お金・丸薬は捨てる）。"""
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
    self.assertEqual(state["hero"]["potions"], 0)  # 丸薬は引き継がない
    self.assertEqual(state["hero"]["hp"], game.stats(WORLD, state)["max_hp"])
    self.assertEqual((state["day"], state["last_date"]), (120, "2026-12-01"))
    self.assertEqual(state["journal"], old["journal"])
    self.assertIsNone(state["quest"])
    self.assertIsNone(state["season"])  # 昔のシーズンは引き継がない
    self.assertNotIn("inventory", state)
    self.assertNotIn("level", state["hero"])
    self.assertTrue(state["inbox"])  # 次の日の日誌に、決まりが変わったことを書く

  def test_master_state_is_migrated(self):
    """本番（master の v0.6.0）の状態（new_state の形のまま進めたもの）は、migrate() で作り直す。
    作り直した状態は、もう一度読んでも変わらない（読み替えは 1 度だけ）。"""
    old = {
      "id": "h1",
      "name": "古株",
      "trait": "skilled",
      "personality": "wanderer",
      "style": "doto",
      "season": 4,
      "season_day": 12,
      "day": 120,
      "last_date": "2026-12-01",
      "hero": {
        "level": 18,
        "exp": 5,
        "max_hp": 300,
        "hp": 250,
        **{f"base_{k}": 30 for k in ("atk", "def", "spd", "dex")},
        "gold": 4321,
        "potions": 9,
        "stored": 3,
      },
      "inventory": [{"id": "iron_sword", "skill": None}],
      "stones": {"bando": 2},
      "shards": {"bando": 5},
      "renown": {"kofu": 3},
      "storage": [],
      "place": "kofu",
      "home_town": "odawara",
      "road": None,
      "quest": {"type": "hunt", "place": "kofu", "town": "kofu", "rank": 3, "reward": {"exp": 9, "gold": 30}},
      "taken": ["2026-12-01-kofu-0"],
      "stay": {"town": "kofu", "since": "2026-11-30"},
      "season_stats": {"quests_done": 4, "quests_failed": 1, "kills": 30, "deaths": 2, "rares": []},
      "last": {"date": "2026-12-01", "actions": 3, "events": ["昔の話"]},
      "journal": [{"date": "2026-12-01", "actions": 3, "text": "昔の話"}],
      "seasons": [{"season": 3, "rank": 2}],
    }
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / "h1.json"
      path.write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")
      state = game.load_state(WORLD, path, "h1", "古株")
      game.save_state(state, path)
      again = game.load_state(WORLD, path, "h1", "古株")
    want = game.new_state(WORLD, "h1", "古株")
    self.assertEqual(set(state) - {"inbox"}, set(want))  # 今の形式の項目だけ（レベル制の項目は残さない）
    self.assertEqual(set(state["hero"]), set(want["hero"]))
    self.assertEqual(state["stats"], game.random_stats(WORLD, "h1"))
    self.assertEqual((state["place"], state["home_town"]), ("kofu", "odawara"))
    self.assertEqual((state["day"], state["last_date"]), (120, "2026-12-01"))
    self.assertEqual(state["slots"], WORLD["season"]["actions_per_day"])  # 最後に進めた日は済んだものとする
    self.assertEqual(state["journal"], old["journal"])
    self.assertEqual((state["hero"]["gold"], state["hero"]["potions"]), (0, 0))
    self.assertIsNone(state["quest"])
    self.assertEqual(len(state["inbox"]), 1)
    self.assertEqual(again, state)  # 2 度目は作り直さず、知らせも足さない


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

  def test_potion_after_the_fight_not_in_it(self):
    """丸薬は戦いのあと、生命が最大生命の potion_below を下回っていたら使う。戦いの中では使わない（#620）。"""
    cfg = WORLD["season"]
    state = hero(stats={k: 50 for k in B.STATS})
    top = game.stats(WORLD, state)["max_hp"]
    state["hero"]["potions"] = 2
    low = int(top * cfg["prep"]["potion_below"]) - 1

    def hurt(me, foe, rng, c):
      self.assertNotIn("meds", me)  # 戦いの中で使う丸薬は持たせない
      me["hp"] = low
      return {"winner": 0, "time": 5.0, "timeout": False}

    d = day_of(state)
    with mock.patch.object(B, "fight", side_effect=hurt):
      self.assertTrue(d.battle(monster()))
    self.assertEqual(state["hero"]["potions"], 1)
    self.assertEqual(state["hero"]["hp"], low + int(top * cfg["potion"]["heal_rate"]))
    self.assertIn("丸薬を使った", d.events[-1])
    state["hero"]["hp"] = top  # 生命が減っていなければ使わない

    def scratch(me, foe, rng, c):
      me["hp"] = top * cfg["prep"]["potion_below"] + 1
      return {"winner": 0, "time": 90.0, "timeout": True}

    with mock.patch.object(B, "fight", side_effect=scratch):
      d.battle(monster())
    self.assertEqual(state["hero"]["potions"], 1)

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

  def test_real_battle_against_a_monster(self):
    """ふつうのもののふは、物の怪にたいてい勝つ（物の怪は残り HP 80% が目安の強さ）。"""
    wins = 0
    for i in range(40):
      state = hero(f"x{i}")
      wins += day_of(state, i).battle(monster(random.Random(i).choice(list(WORLD["season"]["types"]))))
    self.assertGreater(wins, 30)


class InnTest(unittest.TestCase):
  """食料はなく、生命は旅籠と野宿と、戦いのあとの丸薬で戻す（#599・#620）。"""

  def test_new_state_has_no_food(self):
    state = hero()
    self.assertEqual(state["hero"]["potions"], 0)
    self.assertEqual(set(state["hero"]), {"hp", "gold", "potions"})

  def test_load_renames_remade_tactics(self):
    """看破は呪縛、調息は鼓舞に読み替える（#683）。"""
    state = hero(tactics=["insight", "wall", "focus", "hex"])
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / "h1.json"
      path.write_text(json.dumps(state), encoding="utf-8")
      self.assertEqual(game.load_state(WORLD, path, "h1")["tactics"], ["hex", "wall", "rally"])

  def test_load_keeps_potions_up_to_the_limit(self):
    keep = WORLD["season"]["potion"]["keep"]
    for value, want in ((2, 2), (keep + 5, keep), (-1, 0), ("x", 0), (None, 0)):
      state = hero()
      state["hero"]["potions"] = value
      with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "h1.json"
        path.write_text(json.dumps(state), encoding="utf-8")
        self.assertEqual(game.load_state(WORLD, path, "h1")["hero"]["potions"], want, value)
    state = hero()
    del state["hero"]["potions"]  # 丸薬のない今の状態（#620 より前）
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / "h1.json"
      path.write_text(json.dumps(state), encoding="utf-8")
      got = game.load_state(WORLD, path, "h1")
    self.assertEqual(got["hero"]["potions"], 0)
    self.assertFalse(got.get("inbox"))  # 知らせることはない

  def test_town_visit_buys_potions_and_leaves_an_inn(self):
    """町に着くと、旅籠 1 泊分を残して、丸薬を持てる数まで買う（#620）。"""
    cfg = WORLD["season"]
    price, inn, keep = cfg["potion"]["price"], cfg["inn"]["price"], cfg["potion"]["keep"]
    state = hero()
    state["hero"]["gold"] = inn + price * 2 + price - 1  # 2 つ買うと、3 つ目は旅籠代を残せない
    d = day_of(state)
    d.visit_town(TOWN)
    self.assertEqual((state["hero"]["potions"], state["hero"]["gold"]), (2, inn + price - 1))
    self.assertIn("の店で丸薬を 2 つ買った", d.events[-1])
    state["hero"].update(gold=1000, potions=keep - 1)
    d = day_of(state)
    d.visit_town(TOWN)
    self.assertEqual(state["hero"]["potions"], keep)  # 持てる数まで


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
    d.learn_skill(TOWN)  # 糶の回ごとに 1 回
    self.assertEqual(state["hero"]["gold"], 2000 - price)

  def test_same_skill_can_stack_up_to_the_size(self):
    """同じ特性も重ねて付く。skills.size（4）までは戦わせずに付ける（#576）。"""
    state = self.rich()
    with mock.patch.object(game, "swap_measure") as power:
      for i in range(4):
        with mock.patch.object(game.Day, "draw_skill", return_value=flat("might", 5)):
          day_of(state, i).learn_skill(TOWN)
      power.assert_not_called()
    self.assertEqual(state["skills"], [flat("might", 5)] * 4)

  def test_full_swaps_the_one_that_helps_most(self):
    """埋まっていれば、1 つずつ入れ替えて物差し（swap_measure）で比べ、いちばん上がる 1 つと入れ替える（#682）。"""
    state = self.rich()
    state["skills"] = [flat("wit", 20), flat("spi", 5), flat("vit", 10), flat("spi", 5)]
    powers = iter(
      [(v, {"物差し": f"{v:.2f}"}) for v in (0.40, 0.41, 0.45, 0.43)]
    )  # 今の自分、0 番・1 番・2 番と入れ替えた自分（3 番は 1 番と同じ特性なので比べない）
    with mock.patch.object(game, "swap_measure", side_effect=lambda *a: next(powers)) as power:
      with mock.patch.object(game.Day, "draw_skill", return_value=flat("might", 5)):
        d = day_of(state)
        d.learn_skill(TOWN)
    self.assertEqual(power.call_count, 4)
    self.assertEqual(state["skills"], [flat("wit", 20), flat("might", 5), flat("vit", 10), flat("spi", 5)])
    self.assertIn("〔気力 +5〕と付け替えた（物差し 0.40 → 0.45）", d.events[-1])

  def test_full_keeps_skills_when_nothing_helps(self):
    state = self.rich()
    state["skills"] = [flat("wit", 20)] * 4
    with mock.patch.object(game, "swap_measure", side_effect=[(0.5, {"物差し": "50"}), (0.45, {"物差し": "45"})]):
      with mock.patch.object(game.Day, "draw_skill", return_value=flat("might", 20)):
        d = day_of(state)
        d.learn_skill(TOWN)
    self.assertEqual(state["skills"], [flat("wit", 20)] * 4)
    self.assertIn("どれと替えても強くならないので、付けなかった（物差し 50）", d.events[-1])
    self.assertEqual(state["record"]["skills_learned"], 1)  # 学んだが付けなかった

  def test_same_stat_with_more_gain_is_taken_without_a_gain_in_fights(self):
    """物差しで上がらなくても、同じ能力で上がる量の少ない特性があれば、そのうち一番少ないものと入れ替える。"""
    state = self.rich()
    state["skills"] = [flat("wit", 10), flat("might", 5), flat("wit", 5), flat("might", 5)]
    with mock.patch.object(game, "swap_measure", return_value=(0.5, {"物差し": "50"})):
      with mock.patch.object(game.Day, "draw_skill", return_value=flat("wit", 20)):
        d = day_of(state)
        d.learn_skill(TOWN)
    self.assertEqual(state["skills"], [flat("wit", 10), flat("might", 5), flat("wit", 20), flat("might", 5)])
    self.assertIn("同じ能力で上がる量の少ない〔軍略 +5〕と付け替えた", d.events[-1])
    with mock.patch.object(game, "swap_measure", return_value=(0.5, {"物差し": "50"})):
      with mock.patch.object(game.Day, "draw_skill", return_value=flat("wit", 5)):  # 軍略のどれよりも多くない
        day_of(state).learn_skill(TOWN)
    self.assertEqual(state["skills"], [flat("wit", 10), flat("might", 5), flat("wit", 20), flat("might", 5)])

  def test_ties_swap_the_smallest_gain(self):
    """物差しが同じなら、上がる量の少ない特性と入れ替える。"""
    state = self.rich()
    state["skills"] = [flat("wit", 20), flat("might", 5), flat("vit", 10), flat("spi", 10)]  # 上がる量 20・5・10・10
    with mock.patch.object(game, "swap_measure", side_effect=[(v, {"物差し": "x"}) for v in (0.4, 0.5, 0.5, 0.5, 0.5)]):
      with mock.patch.object(game.Day, "draw_skill", return_value=flat("sight", 10)):
        day_of(state).learn_skill(TOWN)
    self.assertEqual(state["skills"][1], flat("sight", 10))

  def test_swap_measure_is_the_odds_for_everyone(self):
    """入れ替えの物差しは、だれでも調練の型に勝つ割合（#776）。"""
    for k in B.STATS:
      state = hero(stats=dict.fromkeys(B.STATS, 50) | {k: 60})
      duels = {"fights": 800, "wins": 500, "kills": 1, "time": 1.0, "lost": 1.0}
      with mock.patch.object(game, "type_duels", return_value=duels) as duel:
        self.assertEqual(game.swap_measure(WORLD, state, [], "s"), (0.625, {"調練の型に勝つ割合": "62.5%"}))
      duel.assert_called_once_with(WORLD, state, [], "s")

  def test_swap_by_real_training(self):
    """実際に調練の型と戦わせて、勝つ割合が上がる 1 つと入れ替え、日誌に書く（#776）。気力の高い人も同じ物差し。"""
    state = hero(stats={k: 50 for k in B.STATS} | {"spi": 60})
    state["hero"]["gold"] = 2000
    state["skills"] = [flat("vit", 20), flat("guard", 20), flat("wit", 1), flat("might", 20)]
    with full_trials(), mock.patch.object(game.Day, "draw_skill", return_value=flat("vit", 25)):
      d = day_of(state)
      d.learn_skill(TOWN)
    self.assertEqual(state["skills"], [flat("vit", 20), flat("guard", 20), flat("vit", 25), flat("might", 20)])
    self.assertRegex(d.events[-1], r"〔軍略 \+1〕と付け替えた（調練の型に勝つ割合 [\d.]+% → [\d.]+%）")

  @full_trials()
  def test_type_duels_repeat_with_the_seed(self):
    state = self.rich()
    base = game.type_duels(WORLD, state, state["skills"], "s")
    self.assertEqual(base, game.type_duels(WORLD, state, state["skills"], "s"))  # 同じ種なら同じ
    strong = game.type_duels(WORLD, state, [*state["skills"], flat("might", 60)], "s")
    self.assertGreater(strong["wins"], base["wins"])
    self.assertTrue(0 <= base["wins"] <= base["fights"])
    self.assertEqual(base["fights"], len(WORLD["season"]["types"]) * SWAP_TRIALS)
    few = game.type_duels(WORLD, state, state["skills"], "s", 2)
    self.assertEqual(few["fights"], len(WORLD["season"]["types"]) * 2)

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
    self.assertEqual(
      sk["values"], [[1, 5, 60], [6, 10, 30], [11, 15, 8], [16, 20, 1.6], [21, 25, 0.3], [26, 30, 0.1]]
    )  # #748
    n, seen = 60000, collections.Counter()
    for _ in range(n):
      skill = d.draw_skill(TOWN)
      self.assertTrue(game.skill_ok(skill))
      seen[skill["value"]] += 1
    self.assertLessEqual(set(seen), set(range(1, 31)))
    for low, high, weight in sk["values"]:
      p = weight / 100
      got = sum(seen[v] for v in range(low, high + 1)) / n
      self.assertAlmostEqual(got, p, delta=5 * (p * (1 - p) / n) ** 0.5)
    for v in range(1, 6):  # 段の中は均等
      self.assertAlmostEqual(seen[v] / n, 0.12, delta=0.01)

  def test_dojo_teaches_its_area_stat_or_a_top_stat(self):
    """道場で学ぶ能力は、町の地方の能力か、もとの能力の高い 3 つから 1 つ。1 : top_weight（3）で高い 3 つ（#776）。"""
    dojo, places = WORLD["season"]["dojo"], WORLD["places"]
    for town in WORLD["towns"]:
      for hid in ("h1", "h2", "h3"):
        state = hero(hid)
        own, area = game.top_stats(WORLD, state), dojo["stats"][places[town]["area"]]
        self.assertEqual(len(own), dojo["top"])
        self.assertGreaterEqual(min(state["stats"][k] for k in own), sorted(state["stats"].values())[-dojo["top"]])
        got = {day_of(state, seed).draw_skill(town)["stat"] for seed in range(60)}
        self.assertLessEqual(got, {*own, area})
    state = hero(stats=dict.fromkeys(B.STATS, 40) | {"spi": 60, "mob": 60, "wit": 60})
    day = day_of(state)
    stats = [day.draw_skill("edo")["stat"] for _ in range(4000)]  # 坂東（武力）
    self.assertEqual(set(stats), {"spi", "mob", "wit", "might"})
    self.assertAlmostEqual(stats.count("might") / len(stats), 1 / (1 + dojo["top_weight"]), delta=0.04)
    self.assertAlmostEqual(stats.count("spi") / stats.count("mob"), 1, delta=0.2)  # 高い 3 つはどれも同じ割合
    world = copy.deepcopy(WORLD)
    world["season"]["dojo"]["top_weight"] = 0  # 0 なら地方の能力だけ
    self.assertEqual(
      {game.Day(world, state, DAY, random.Random(i)).draw_skill("edo")["stat"] for i in range(20)}, {"might"}
    )

  def test_top_stats_use_the_first_stats_on_a_tie(self):
    state = hero(stats=dict.fromkeys(B.STATS, 50))
    self.assertEqual(game.top_stats(WORLD, state), list(B.STATS[:3]))
    state["skills"] = [flat(B.STATS[-1], 30)]  # 特性では変わらない
    self.assertEqual(game.top_stats(WORLD, state), list(B.STATS[:3]))

  def test_visit_town_goes_to_the_dojo(self):
    state = self.rich()
    d = day_of(state)
    d.visit_town(TOWN)
    self.assertEqual(state["record"]["skills_learned"], 1)


class TacticTest(unittest.TestCase):
  """戦法を、その大物・主の町の指南所（禁呪は護摩堂）で、同じ型の物の怪の討伐数で覚える（#574・#578）。
  その大物・主を討っていなくてもよい（#659）。枠は戦法 4・禁呪 2 で、最初から空いている（#703）。"""

  FORBIDDEN = {
    "barrier",
    "nectar",
    "leech",
    "foxfire",
    "evileye",
    "dream",
    "twin",
    "hydra",
    "soar",
    "thunder",
    "mimic",
    "chill",
    "ascend",
  }
  ELITE, BOSS = WORLD["season"]["tactics"]["kills"]["elite"], WORLD["season"]["tactics"]["kills"]["boss"]

  def trained(self, slain: dict) -> dict:
    state = hero()
    state["slain"] = {"rock_golem": 1, **slain}  # 大物 1 体で枠 1 つ
    return state

  def test_each_elite_and_boss_has_a_tactic_at_its_town(self):
    foes = {t["foe"] for t in game.tactics(WORLD).values()}
    self.assertEqual(foes, set(WORLD["elites"]) | set(WORLD["bosses"]))
    self.assertEqual(game.tactic_foe(WORLD, "parry"), WORLD["elites"][game.tactics(WORLD)["parry"]["foe"]])
    self.assertEqual((game.tactic_need(WORLD, "parry"), game.tactic_need(WORLD, "barrier")), (self.ELITE, self.BOSS))
    towns = collections.Counter(game.tactic_foe(WORLD, tid)["town"] for tid in game.tactics(WORLD))
    # どの町でも覚えられる（大島は #693 で磯撫の仁王を足した）
    self.assertEqual(set(towns), set(WORLD["towns"]))
    self.assertEqual(
      {t for t, n in towns.items() if n == 2},
      {
        "kofu",
        "utsunomiya",
        "kashima",
        "nagano",
        "hida_takayama",
        "kanazawa",
        "nanao",
        "hamamatsu",
        "imaicho",
        "toda",
        "shozui",
        "yuzuki",
        "kumamoto",
      },
    )  # 主の依頼を貼る町は 13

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
    self.assertIn("甲府の指南所で、だいだらぼっちの戦法〔返刃〕を覚えた", d.events[-1])  # #671

  def test_elites_and_bosses_are_not_counted(self):
    state = self.trained({"wild_boar": self.ELITE - 1, "rock_golem": 5})  # だいだらぼっちも剛力
    day_of(state).learn_tactic("kofu")
    self.assertEqual(state["tactics"], [])
    self.assertEqual(game.type_kills(WORLD, state), {"general": self.ELITE - 1})

  def test_boss_tactic_needs_more(self):
    state = self.trained({"earth_drake": self.BOSS - 1, "den_lord": 1})  # 酒呑童子は古老
    day_of(state).learn_tactic("kofu")
    self.assertEqual(state["tactics"], [])  # 主の禁呪は 60 体（#659）
    state["slain"]["iron_beetle"] = 1
    d = day_of(state)
    d.learn_tactic("kofu")
    self.assertEqual(state["tactics"], ["barrier"])
    # 主の戦法は禁呪（#582）。護摩堂で授かる（#665）
    self.assertIn("甲府の護摩堂で、酒呑童子の禁呪〔結界〕を授かった", d.events[-1])

  def test_boss_tactics_are_forbidden(self):
    """主の戦法は禁呪、大物の戦法は戦法と呼ぶ（#582）。"""
    labels = {tid: game.tactic_label(WORLD, tid) for tid in game.tactics(WORLD)}
    self.assertEqual({t for t, x in labels.items() if x == game.FORBIDDEN}, self.FORBIDDEN)
    self.assertEqual({x for t, x in labels.items() if t not in self.FORBIDDEN}, {"戦法"})

  def test_one_per_auction_period(self):
    state = hero()
    state["slain"] = {"wild_boar": self.BOSS, "earth_drake": self.BOSS}  # 大物・主を討っていなくても枠はある（#703）
    d = day_of(state)
    d.learn_tactic("kofu")
    d.learn_tactic("kofu")
    self.assertEqual(state["tactics"], ["parry"])  # 糶の回ごとに 1 つ。season.json の並びで先のもの
    day_of(state).learn_tactic("kofu")
    self.assertEqual(state["tactics"], ["parry", "barrier"])  # 甲府では大物と主の 2 つを覚えられる
    state["slain"]["great_eagle"] = 1
    day_of(state).learn_tactic("kofu")
    self.assertEqual(state["tactics"], ["parry", "barrier"])  # 覚えたものは 2 度覚えない

  def full(self, stats: dict, tactics: list, slain: dict) -> dict:
    """戦法の枠 4 つが埋まったもののふ（比べ方は swap_measure を差し替えて決める）。"""
    state = hero(stats={k: 50 for k in B.STATS} | stats)
    state["tactics"] = list(tactics)
    state["slain"] = slain
    return state

  def test_full_slots_swap_when_stronger(self):
    """戦法の枠（4）が埋まっていれば、1 つずつ入れ替えた自分を物差しで比べ、いちばん強くなる 1 つと入れ替える（#703・#776）。"""
    self.assertEqual((game.tactic_size(WORLD, "elite"), game.tactic_size(WORLD, "boss")), (4, 2))
    state = self.full({"might": 60}, ["wall", "undying", "parry", "cover"], {"mud_golem": self.ELITE})
    value = {"charge": 0.1, "wall": 0.1, "undying": 0.0, "parry": 0.1, "cover": 0.1}

    def power(world, st, skills, seed):
      v = sum(value[t] for t in st["tactics"])
      return v, {"物差し": f"{v:.1f}"}

    with mock.patch.object(game, "swap_measure", side_effect=power):
      d = day_of(state)
      d.learn_tactic("hamamatsu")
    self.assertEqual(state["tactics"], ["wall", "charge", "parry", "cover"])
    self.assertIn(
      "浜松の指南所で、天竜川の大蛇の戦法〔猛進〕を覚えた。〔不屈〕と入れ替えた（物差し 0.3 → 0.4）", d.events[-1]
    )
    self.assertIn("undying", state["tactic_declined"])  # 外したものは、何かが変わるまで試さない

  def test_full_slots_decline_and_wait_for_a_change(self):
    shield = self.full({"guard": 60}, ["wall", "undying", "parry", "cover"], {"mud_golem": self.ELITE})
    with mock.patch.object(game, "swap_measure", return_value=(1.0, {"物差し": "1"})) as measure:
      d = day_of(shield)
      shield["goals"] = ["charge", "wall", "undying", "parry"]
      d.learn_tactic("hamamatsu")
      self.assertEqual(shield["tactics"], ["wall", "undying", "parry", "cover"])  # 目標でも、強くならなければ替えない
      self.assertIn(
        "浜松の指南所で天竜川の大蛇の戦法〔猛進〕を覚えられたが、どれと替えても強くならないので、覚えなかった",
        d.events[-1],
      )
      self.assertIn("charge", shield["tactic_declined"])
      calls = measure.call_count
      day_of(shield).learn_tactic("hamamatsu")
      self.assertEqual(measure.call_count, calls)  # 何も変わっていなければ、もう試さない
      shield["skills"].append({"stat": "might", "kind": "flat", "value": 5})
      day_of(shield).learn_tactic("hamamatsu")
      self.assertGreater(measure.call_count, calls)  # 特性が変われば、もう一度試す

  def test_forbidden_has_its_own_slots(self):
    """禁呪は戦法とは別の枠（2）。戦法の枠が埋まっていても授かる（#703）。"""
    shield = self.full({"guard": 60}, ["wall", "undying", "parry", "cover"], {"earth_drake": self.BOSS})
    d = day_of(shield)
    d.learn_tactic("kofu")
    self.assertEqual(shield["tactics"][-1], "barrier")
    self.assertTrue(d.events[-1].endswith("。1/2）"))
    self.assertEqual(len(game.held_tactics(WORLD, shield, "elite")), 4)

  def test_first_kill_raises_the_key_stats(self):
    """はじめて討った大物・主の型の要の能力 2 つが、大物 +1・主 +3 上がる。道場で学びやすい能力は、もとの能力のまま（#703）。"""
    state = hero(stats={k: 50 for k in B.STATS} | {"might": 52})
    before = game.stats(WORLD, state)
    state["slain"] = {
      "rock_golem": 2,
      "den_lord": 1,
      "wild_boar": 9,
    }  # だいだらぼっち（剛力: 武力・防御）・酒呑童子（古老: 防御・見切）
    self.assertEqual(game.first_kill_gains(WORLD, state), {"might": 1, "guard": 4, "sight": 3})
    self.assertEqual(game.first_kill_gain(WORLD, WORLD["bosses"]["den_lord"], "boss"), {"guard": 3, "sight": 3})
    after = game.stats(WORLD, state)
    self.assertEqual(
      {k: after[k] - before[k] for k in B.STATS if after[k] != before[k]}, {"might": 1, "guard": 4, "sight": 3}
    )
    self.assertEqual(game.top_stats(WORLD, state)[0], "might")  # 防御 54 > 武力 53 でも、もとの能力（武力 52）で決まる

  def test_goals_are_chosen_by_training(self):
    """目標の戦法は、もとの能力だけで、調練に勝つ数がいちばん多くなる大物の戦法を 1 つずつ選ぶ（#776）。"""
    value = {"wall": 5, "rally": 4, "combo": 4, "hex": 3, "barrier": 99}
    state = hero(skills=[flat("might", 20)], tactics=["parry"], blessings=["bando"], slain={"den_lord": 1})
    before = copy.deepcopy(state)

    def duels(world, me, skills, seed, n):
      self.assertEqual((skills, me["skills"], me["blessings"], me["slain"], n), ([], [], [], {}, game.GOAL_TRIALS))
      # 鉄壁と鼓舞は合わない（1 つずつ選ぶので、先に選んだものとの組み合わせで決まる）
      return {"wins": sum(value.get(t, 0) for t in me["tactics"]) - 9 * ({"wall", "rally"} <= set(me["tactics"]))}

    with mock.patch.object(game, "type_duels", side_effect=duels) as calls:
      got = game.choose_goals(WORLD, state)
    self.assertEqual(got[:3], ["wall", "combo", "hex"])
    self.assertEqual(calls.call_count, 45 + 44 + 43 + 42)
    self.assertTrue(game.goals_ok(WORLD, got))  # 4 つ。禁呪は入らない
    self.assertEqual(state, before)  # 状態は変えない

  def test_goals_in_the_state(self):
    """目標のない #776 より前の状態や、壊れた・今の world/ で選べない目標は、まだ決めていないことにする。ほかは変えない。"""
    good = ["wall", "rally", "combo", "hex"]
    state = hero(skills=[flat("might", 9)], tactics=["parry", "barrier"], blessings=["bando"], goals=good)
    bads = (
      None,
      [],
      good[:3],
      [*good[:3], "wall"],
      [*good[:3], "barrier"],
      [*good[:3], "x"],
      [*good[:3], ["hex"]],
      "wall",
    )
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / "h1.json"
      path.write_text(json.dumps(state), encoding="utf-8")
      self.assertEqual(game.load_state(WORLD, path, "h1", "試し"), state)
      for bad in bads:
        path.write_text(json.dumps({**state, "goals": bad}), encoding="utf-8")
        self.assertEqual(game.load_state(WORLD, path, "h1", "試し"), {**state, "goals": None}, bad)
      path.write_text(json.dumps({k: v for k, v in state.items() if k != "goals"}), encoding="utf-8")
      self.assertEqual(game.load_state(WORLD, path, "h1", "試し"), {**state, "goals": None})

  def test_skills_are_compared_with_the_goals(self):
    """特性を比べるときは、戦法の空いている枠に、まだ覚えていない目標の戦法を入れたつもりで戦わせる（#776）。"""
    state = hero(goals=["wall", "rally", "combo", "hex"], tactics=["barrier", "rally", "parry"])
    self.assertEqual(game.with_goals(WORLD, state)["tactics"], ["barrier", "rally", "parry", "wall", "combo"])
    self.assertEqual(state["tactics"], ["barrier", "rally", "parry"])  # もとの状態は変えない
    self.assertEqual(game.with_goals(WORLD, hero())["tactics"], [])  # 決まる前
    state["skills"] = [flat("might", 5) for _ in range(game.skill_size(WORLD))]
    with mock.patch.object(game, "swap_measure", return_value=(0.5, {"物差し": "1"})) as measure:
      day_of(state).attach_skill(flat("guard", 5), "学んだ")
    for call in measure.call_args_list:
      self.assertEqual(call.args[1]["tactics"], ["barrier", "rally", "parry", "wall", "combo"])

  def test_goals_are_learned_first(self):
    """2 つ覚えられれば、目標の戦法を先に覚える。目標でないものも、あとで覚える（#776）。"""
    both = next(
      ts
      for town in WORLD["towns"]
      if len(ts := [t for t in game.tactics(WORLD) if game.tactic_foe(WORLD, t)["town"] == town]) == 2
    )
    town = game.tactic_foe(WORLD, both[0])["town"]
    kinds = {game.tactic_foe(WORLD, t)["type"] for t in both}
    slain = {next(m for m, x in WORLD["monsters"].items() if x["type"] == k): self.BOSS for k in kinds}
    for first, second in (both, both[::-1]):
      state = hero(slain=dict(slain), goals=[first])
      day_of(state).learn_tactic(town)
      self.assertEqual(state["tactics"], [first])
      day_of(state).learn_tactic(town)
      self.assertEqual(state["tactics"], [first, second])

  def test_goal_towns_follow_the_goals(self):
    """目指す町は、まだ覚えていない目標の戦法の町。みな覚えていれば、枠の空いている種類（禁呪）の町（#776）。"""
    state = hero(goals=["rally", "hex", "bind", "wall"])
    town = {t: game.tactic_foe(WORLD, t)["town"] for t in game.tactics(WORLD)}
    order = lambda *ts: [t for t in WORLD["towns"] if t in {town[x] for x in ts}]  # noqa: E731
    self.assertEqual(game.goal_towns(WORLD, state), order("rally", "hex", "bind", "wall"))
    state["tactics"] = ["rally", "wall", "parry"]
    self.assertEqual(game.goal_towns(WORLD, state), order("hex", "bind"))
    state["tactics"] = ["rally", "hex", "bind", "wall"]
    forbidden = (
      "barrier",
      "nectar",
      "leech",
      "foxfire",
      "dream",
      "twin",
      "soar",
      "evileye",
      "hydra",
      "thunder",
      "mimic",
      "chill",
      "ascend",
    )
    self.assertEqual(game.goal_towns(WORLD, state), order(*forbidden))
    state["tactics"] += ["barrier", "nectar"]
    self.assertEqual(game.goal_towns(WORLD, state), [])
    state["tactics"] = ["rally", "hex", "parry", "wall", "barrier", "nectar"]  # 枠が埋まっていても、目標は目指す
    self.assertEqual(game.goal_towns(WORLD, state), order("bind"))
    state["tactic_declined"] = {"bind": game.skill_mark(state)}  # 前に断ったものは、特性が変わっても目指さない
    state["skills"].append(flat("might", 5))
    self.assertEqual(game.goal_towns(WORLD, state), [])
    state["tactic_declined"] = {}
    world = copy.deepcopy(WORLD)
    world["towns"] = [t for t in world["towns"] if t != town["bind"]]  # 開いていない町は目指さない
    self.assertEqual(game.goal_towns(world, state), [])
    self.assertNotIn("bind", game.goal_pool(world))

  def test_names_are_two_characters(self):
    """戦法・禁呪・加護の名前は、どれも 2 文字で、重ならない（#777）。"""
    names = [x["name"] for x in (*game.tactics(WORLD).values(), *game.blessings(WORLD).values())]
    self.assertEqual({len(n) for n in names}, {2})
    self.assertEqual(len(set(names)), len(names))

  def test_visit_town_learns_a_tactic(self):
    state = self.trained({"wild_boar": self.ELITE})
    day_of(state).visit_town("kofu")
    self.assertEqual(state["tactics"], ["parry"])

  def test_learns_without_slaying_the_foe(self):
    """元の大物・主を討っていなくても、討伐数が足りて枠が空いていれば覚える。枠はほかの相手を討って開いたものでよい（#659）。"""
    state = hero()
    state["slain"] = {"sea_monk": 1, "wild_boar": self.ELITE}  # 海坊主で枠 1 つ。剛力は足りている
    d = day_of(state)
    d.learn_tactic("kofu")
    self.assertEqual(state["tactics"], ["parry"])  # だいだらぼっちを討っていなくても覚える
    self.assertIn("甲府の指南所で、だいだらぼっちの戦法〔返刃〕を覚えた", d.events[-1])  # #671

  def test_forbidden_without_slaying_the_boss(self):
    """禁呪も、主を討っていなくても覚える。要る数は 60 体（#659）。"""
    state = hero()
    state["slain"] = {"sea_monk": 1, "earth_drake": 59}  # 海坊主で枠 1 つ。古老は 1 体足りない
    day_of(state).learn_tactic("kofu")
    self.assertEqual(state["tactics"], [])
    state["slain"]["earth_drake"] = 60
    d = day_of(state)
    d.learn_tactic("kofu")
    self.assertEqual(state["tactics"], ["barrier"])  # 酒呑童子を討っていなくても覚える
    self.assertIn("甲府の護摩堂で、酒呑童子の禁呪〔結界〕を授かった", d.events[-1])

  def test_old_state_gets_tactic_declined(self):
    """#703 より前の状態（tactic_declined がない）も読み込める。印の形が違うもの・ない戦法は外す。"""
    state = hero()
    del state["tactic_declined"]
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / "h1.json"
      path.write_text(json.dumps(state), encoding="utf-8")
      self.assertEqual(game.load_state(WORLD, path, "h1", "試し")["tactic_declined"], {})
      state["tactic_declined"] = {"wall": game.MARK_HEAD + "[]", "parry": "[]", "nothing": game.MARK_HEAD}
      path.write_text(json.dumps(state), encoding="utf-8")
      self.assertEqual(game.load_state(WORLD, path, "h1", "試し")["tactic_declined"], {"wall": game.MARK_HEAD + "[]"})


def region_monster(rid: str) -> str:
  """地方・海域 rid の物の怪の ID（大物・主でないもの）。"""
  return next(m for m, x in WORLD["monsters"].items() if game.region_of(x) == rid)


class BlessingTest(unittest.TestCase):
  """加護（#660）: 地方・海域の物の怪を blessings.kills 体倒すと、その加護の祠のある町（#665）で受ける。枠は最初から 2 つ。"""

  NEED = WORLD["season"]["blessings"]["kills"]

  def killed(self, **kills) -> dict:
    state = hero()
    state["slain"] = {region_monster(r): n for r, n in kills.items()}
    return state

  def test_each_region_has_a_type_and_a_shrine(self):
    self.assertEqual(game.blessing_text(WORLD, hero(), "bando"), "坂東の加護〔剛撃〕")
    self.assertEqual(game.blessing_shrine(WORLD, "bando"), "odawara")
    self.assertEqual(game.blessing_shrine(WORLD, "tokai"), "ujiyamada")
    self.assertEqual(game.blessing_shrine(WORLD, "pacific"), "oshima")  # 大海の祠は大島
    self.assertEqual(game.blessing_shrine(WORLD, "tosan"), "nagano")
    self.assertEqual(game.blessing_shrine(WORLD, "hokuriku"), "tsuruga")  # #847
    self.assertEqual(game.blessing_shrine(WORLD, "saigoku"), "toda")  # #860
    self.assertIsNone(game.blessing_shrine(WORLD, "shikoku"))  # 四国は開いているが、加護がない（#871）
    self.assertEqual(game.blessing_shrine(WORLD, "kyushu"), "kumamoto")  # #861
    self.assertIsNone(game.blessing_shrine(WORLD, "ou"))  # 祠のない地方
    self.assertEqual(game.shrine_blessings(WORLD, "oshima"), ["pacific"])
    self.assertEqual(game.shrine_blessings(WORLD, "edo"), [])
    self.assertEqual(game.blessing_name(WORLD, "pacific"), "大海の加護")

  def test_learn_at_the_kills_in_the_shrine_town(self):
    state = self.killed(bando=self.NEED - 1)
    day_of(state).learn_blessing("odawara")
    self.assertEqual(state["blessings"], [])  # 1 体足りない
    state["slain"][region_monster("bando")] = self.NEED
    for town in ("edo", "kofu", "nagano", "sumpu"):
      day_of(state).learn_blessing(town)
      self.assertEqual(state["blessings"], [], town)  # 祠のない町では受けない（坂東の町でも。#665）
    d = day_of(state)
    d.learn_blessing("odawara")
    self.assertEqual(state["blessings"], ["bando"])
    self.assertIn("小田原で、坂東の加護〔剛撃〕を受けた", d.events[-1])
    self.assertIn("（1/2）", d.events[-1])

  def test_sea_blessing_at_the_island_shrine(self):
    state = self.killed(pacific=self.NEED)
    for town in ("edo", "ujiyamada"):  # 大海の航路の町でも、祠がなければ受けない
      day_of(state).learn_blessing(town)
      self.assertEqual(state["blessings"], [], town)
    day_of(state).learn_blessing("oshima")
    self.assertEqual(state["blessings"], ["pacific"])

  def test_no_shrine_no_blessing(self):
    """祠のない地方（奥羽）の加護は、どの町でも受けない。"""
    state = self.killed(ou=self.NEED)
    for town in WORLD["towns"]:
      day_of(state).learn_blessing(town)
    self.assertEqual(state["blessings"], [])

  def test_one_per_auction_turn(self):
    state = self.killed(bando=self.NEED, tokai=self.NEED)
    d = day_of(state)
    d.learn_blessing("odawara")
    d.learn_blessing("ujiyamada")
    self.assertEqual(state["blessings"], ["bando"])  # 張り出しの回ごとに 1 つ
    day_of(state).learn_blessing("ujiyamada")
    self.assertEqual(state["blessings"], ["bando", "tokai"])

  def test_boons_reach_the_fighter(self):
    """加護は能力を上げず、fighter の加護の効きに入る（#684）。旗の加護（疾風・気合）は組の全員に効く。"""
    state, plain = hero(), hero()
    for s in (state, plain):
      s["stats"] |= {"might": 80, "mob": 70}
    state["blessings"] = ["bando", "tokai"]
    self.assertEqual(game.stats(WORLD, state), game.stats(WORLD, plain))  # 能力は上げない
    bl = WORLD["season"]["blessings"]["list"]
    value = {"power": bl["bando"]["value"], "haste": bl["tokai"]["value"]}
    self.assertEqual(game.boons(WORLD, state), value)
    x = {"power": value["power"] * (80 - B.BOON_BASE), "haste": value["haste"] * (70 - B.BOON_BASE)}  # 能力で数に直す
    for k, v in game.fighter(WORLD, state)["boons"].items():
      self.assertAlmostEqual(v, x[k])
    mate = hero("h2")
    mate["stats"]["mob"] = 40
    me, other = game.team_fighters(WORLD, [state, mate])
    self.assertEqual(set(me["boons"]), {"power", "haste"})
    self.assertEqual(set(other["boons"]), {"haste"})  # 剛撃は持ち主だけ、疾風は組の全員（持ち主の機動で）
    self.assertAlmostEqual(other["boons"]["haste"], x["haste"])

  def test_full_slots_swap_by_training(self):
    """枠が埋まっていれば、物差しがいちばん高くなる 1 つと入れ替える（#684・#776）。外した加護は、何か変わるまで試さない。"""
    state = self.killed(bando=self.NEED, tokai=self.NEED)
    state["stats"] = dict.fromkeys(B.STATS, 50) | {"might": 60}
    state["blessings"] = ["tokai", "pacific"]

    def power(world, st, skills, seed):  # 加護ごとの上がり幅の和
      v = sum({"tokai": 0.3, "pacific": 0.1, "bando": 0.2}[x] for x in st["blessings"])
      return v, {"物差し": f"{v:.1f}"}

    with mock.patch.object(game, "swap_measure", side_effect=power) as calls:
      d = day_of(state)
      d.learn_blessing("odawara")
      self.assertEqual(state["blessings"], ["tokai", "bando"])
      self.assertIn("大海の加護と入れ替えた（物差し 0.4 → 0.5）", d.events[-1])
      n = calls.call_count
      state["slain"][region_monster("pacific")] = self.NEED
      day_of(state).learn_blessing("oshima")  # 外した大海は受けられるが、何も変わっていないので試さない
      self.assertEqual(calls.call_count, n)
    self.assertEqual(state["blessings"], ["tokai", "bando"])

  def test_no_gain_declines_until_something_changes(self):
    """どれと替えても強くならなければ受けず、特性か加護が変わるまでは比べもしない。"""
    state = self.killed(bando=self.NEED)
    state["stats"] = dict.fromkeys(B.STATS, 50) | {"might": 60, "art": 60, "wit": 60}
    state["blessings"] = ["kinai", "saigoku"]
    with mock.patch.object(game, "swap_measure", return_value=(0.5, {"物差し": "0.5"})) as power:
      d = day_of(state)
      d.learn_blessing("odawara")
      self.assertEqual(state["blessings"], ["kinai", "saigoku"])
      self.assertIn("受けなかった", d.events[-1])
      calls = power.call_count
      day_of(state).learn_blessing("odawara")
      self.assertEqual(power.call_count, calls)  # 何も変わっていないので試さない
      state["tactics"].append("parry")
      day_of(state).learn_blessing("odawara")
      self.assertGreater(power.call_count, calls)  # 戦法/禁呪が変われば試す（特性・加護も同じ）

  def test_old_and_broken_states(self):
    """#660 より前の状態（blessings がない）は空にし、ない加護・重なり・枠を超えた分は外す。"""
    state = hero()
    del state["blessings"], state["blessing_declined"]
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / "h1.json"
      path.write_text(json.dumps(state), encoding="utf-8")
      got = game.load_state(WORLD, path, "h1", "試し")
      self.assertEqual((got["blessings"], got["blessing_declined"]), ([], {}))
      state.update(
        blessings=["bando", "moon", "bando", 3, "tosan", "kyushu"], blessing_declined={"moon": "x", "tosan": 1}
      )
      path.write_text(json.dumps(state), encoding="utf-8")
      got = game.load_state(WORLD, path, "h1", "試し")
      self.assertEqual((got["blessings"], got["blessing_declined"]), (["bando", "tosan"], {}))
      mark = game.MARK_HEAD + "[]"
      state.update(blessings=["bando"], blessing_declined={"tosan": "[[], [], []]", "tokai": mark})
      path.write_text(json.dumps(state), encoding="utf-8")
      got = game.load_state(WORLD, path, "h1", "試し")
      self.assertEqual(got["blessing_declined"], {"tokai": mark})  # 物差しを変える前の印は捨てる


class TravelTest(unittest.TestCase):
  def test_inn(self):
    state = hero()
    top = game.stats(WORLD, state)["max_hp"]
    price = WORLD["season"]["inn"]["price"]
    state["hero"]["hp"] = top // 3
    state["hero"]["gold"] = price  # ちょうど 1 泊分
    d = day_of(state)
    self.assertTrue(d.wants_inn())
    d.rest_at_inn(TOWN)
    self.assertEqual(state["hero"]["hp"], top)  # 旅籠で全部戻る
    self.assertEqual(state["hero"]["gold"], 0)  # お金で払う（#588）
    self.assertIn(f"旅籠で休んだ（-{price}文、生命 {top}/{top}）", d.events[-1])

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

  def test_road_events_follow_what_the_hero_is_doing(self):
    """道の出来事の表は、していることで変わる: 討伐・大物・主 / 配達 / 護衛 / 旅・散策（#761）。"""
    tables = WORLD["season"]["road_events"]
    for kind, name in (
      *((k, "hunt") for k in ("hunt", *game.PARTY_TYPES)),
      *((k, k) for k in ("deliver", "escort")),
      ("patrol", "travel"),
    ):
      state = hero()
      state["quest"] = {"type": kind}
      self.assertEqual(day_of(state).road_table(), tables[name], kind)
    self.assertEqual(day_of(hero()).road_table(), tables["travel"])  # 散策（依頼なし）

  def urgent(self, count: int, hp: float = 1.0, results=(True,)):
    """緊急依頼を 1 つ起こす。results は戦いの結果（True 倒した・None 逃げられた・False 力尽きた）。(Day, 続けられるか)。"""
    state = hero()
    state["hero"]["hp"] = int(game.stats(WORLD, state)["max_hp"] * hp)
    d, results = day_of(state), iter(results)

    def fight(self, monster, power=1.0):
      result = next(results)
      self.state["record"]["kills"] += result is True
      return result is not False

    mid = next(iter(WORLD["monsters"]))
    with (
      mock.patch.object(d.rng, "choices", side_effect=[["urgent"], [mid]]),
      mock.patch.object(d.rng, "randint", return_value=count),
      mock.patch.object(game.Day, "battle", fight),
    ):
      return d, d.road_event(TOWN, WORLD["neighbors"][TOWN][0])

  def test_urgent_quest_pays_half_of_a_hunt(self):
    """緊急依頼（#761）: その場で決まった数を倒し、同じ数の討伐の半分のお金をもらう。討伐の達成に数える。"""
    base = WORLD["quest_reward"]
    for count in (1, 2):
      d, ok = self.urgent(count, results=[True] * count)
      record = d.state["record"]
      self.assertTrue(ok)
      self.assertEqual(d.gold, W.half_up((base["action"] * 3 + base["kill"] * count) / 2))
      self.assertEqual([record[k] for k in ("kills", "quests_done", "hunts_done", "quests_failed")], [count, 1, 1, 0])
      self.assertIsNone(d.state["quest"])

  def test_urgent_quest_fails_or_is_declined(self):
    d, ok = self.urgent(2, results=[True, False])  # 途中で力尽きた: お金はもらえない
    self.assertFalse(ok)
    self.assertEqual((d.gold, d.state["record"]["quests_failed"], d.state["record"]["quests_done"]), (0, 1, 0))
    d, ok = self.urgent(1, results=[None] * 3)  # 逃げられ続けた: 3 倍までであきらめる
    self.assertTrue(ok)
    self.assertEqual((d.gold, d.state["record"]["quests_failed"]), (0, 1))
    d, ok = self.urgent(1, hp=WORLD["season"]["prep"]["hunt_below"] - 0.05, results=[])  # 傷が深い: 見送る
    self.assertTrue(ok)
    self.assertEqual((d.gold, d.state["record"]["quests_failed"], d.state["record"]["quests_done"]), (0, 0, 0))
    self.assertIn("見送った", d.events[-1])

  def test_carriers_rest_in_towns_on_the_way(self):
    """配達・護衛の途中の町では、生命が半分を下回っていたら休んでから進む。旅では休まない（#761）。"""
    goal = next(t for t in WORLD["towns"] if t != TOWN and t not in WORLD["neighbors"][TOWN])
    for kind, rests in (("deliver", True), ("escort", True), ("patrol", False)):
      for hp, low in ((0.4, True), (0.6, False)):
        state = hero()
        state["hero"].update(hp=int(game.stats(WORLD, state)["max_hp"] * hp), gold=100)
        state["quest"] = {"type": kind, "place": goal, "report": goal, "progress": 0, "count": 1}
        with mock.patch.object(game.Day, "road_event", return_value=True):
          day_of(state).act()
        self.assertEqual(state["road"] is None, rests and low, (kind, hp))
        self.assertEqual(state["hero"]["gold"], 100 - WORLD["season"]["inn"]["price"] * (rests and low))
        self.assertEqual(state["quest"]["type"], kind)  # 依頼は続く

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
    state["quest"]["steps"] = [["hunt", 1]]
    with mock.patch.object(B, "fight", return_value={"winner": 0, "time": 90.0, "timeout": True}):
      d.hunt_step(state["quest"])
    self.assertTrue(any("あきらめた" in e for e in d.events))
    self.assertIsNone(state["quest"])  # あきらめたら、その行動で町に戻る（#842）
    self.assertEqual(state["record"]["quests_failed"], 1)


class HuntCreditTest(unittest.TestCase):
  """討伐は、目当ての数を倒したら達成で、その行動で町に戻る（#732・#842）。"""

  def start(self, steps: list, **extra) -> tuple:
    """討伐を 1 つ受けた人の (Day, 高札の依頼, 受けている依頼)。"""
    guild = game.new_guild()
    game.refresh_guild(WORLD, guild, DAY)
    entry = guild["towns"][TOWN][0]
    template = next(x for x in WORLD["quests"] if x["type"] == "hunt")
    entry.update(game.make_quest(WORLD, template, TOWN, random.Random(0)), status="held", holder="h1")
    quest = {k: copy.deepcopy(v) for k, v in entry.items() if k not in game.GUILD_FIELDS}
    quest.update(steps=steps, **extra)
    day = day_of(hero("h1", place=TOWN, home_town=TOWN), guild=guild)
    day.state["quest"] = quest
    return day, entry, quest

  def hunt(self, day, quest: dict, timeout: bool = False) -> None:
    result = {"winner": 0, "time": 9.0, "timeout": timeout}
    with mock.patch.object(B, "fight", return_value=result):
      self.assertTrue(day.hunt_step(quest))

  def back(self, day, quest: dict) -> None:
    """前の形式（#842 より前）の帰り道にいる依頼を進める。道の出来事は起きず、すぐ町に戻る。"""
    with mock.patch.object(game.Day, "road_event", side_effect=AssertionError("帰り道は歩かない")):
      self.assertTrue(day.hunt_step(quest))

  def outcome(self, day) -> tuple:
    rec = day.state["record"]
    return rec["quests_done"], rec["hunts_done"], rec["quests_failed"], day.state["hero"]["gold"]

  def test_credited_when_the_last_one_falls_and_only_once(self):
    for steps in ([["hunt", 1]], [["hunt", 1], ["back", 1]]):  # 後ろは前の形式（#842 より前）。どちらも帰り道は歩かない
      with self.subTest(steps=steps):
        self.check_credited(steps)

  def check_credited(self, steps: list) -> None:
    day, entry, quest = self.start(steps)
    gold = quest["reward"]["gold"]
    with mock.patch.object(game.Day, "buy_potions"), mock.patch.object(game.Day, "learn_skill"):
      self.hunt(day, quest)
    self.assertEqual(entry["status"], "done")
    self.assertIsNone(day.state["quest"])
    self.assertTrue(day.reported)
    self.assertEqual(self.outcome(day), (1, 1, 0, gold))  # 二重に受け取らない
    self.assertEqual(sum("依頼達成！" in e for e in day.events), 1)

  def test_fails_when_falling_before_the_last_one(self):
    for progress in (0, 1):
      day, entry, _ = self.start([["hunt", 1]], progress=progress, count=2)
      day.fall()
      self.assertEqual(self.outcome(day), (0, 0, 1, 0))
      self.assertEqual(entry["status"], "failed")

  def test_giving_up_is_never_credited(self):
    for old in (False, True):  # old: あきらめて帰り道にいた、前の形式の依頼（#842 より前）
      with self.subTest(old=old):
        if old:
          day, entry, quest = self.start([["back", 1]], giveup=True, count=2, progress=2)
          self.back(day, quest)
        else:
          day, entry, quest = self.start([["hunt", 1]])
          self.hunt(day, quest, timeout=True)
        self.assertEqual(self.outcome(day), (0, 0, 1, 0))
        self.assertEqual(entry["status"], "failed")

  def test_old_hunt_on_the_way_back_is_credited(self):
    """公開の時点で帰り道にいた討伐（#842 より前の段取り）は、次の行動ですぐ町に戻る。#732 より前に倒した依頼
    （credited なし）は、そこで達成になり、倒した時点で受け取っていれば（credited）、二重には受け取らない。"""
    for credited in (False, True):
      with self.subTest(credited=credited):
        extra = {"credited": True} if credited else {}
        day, entry, quest = self.start([["back", 1]], count=2, progress=2, **extra)
        self.assertTrue(game.quest_ok(WORLD, quest))  # 読み込みで捨てられない
        with mock.patch.object(game.Day, "buy_potions"), mock.patch.object(game.Day, "learn_skill"):
          self.back(day, quest)
        self.assertIsNone(day.state["quest"])
        if credited:
          self.assertEqual(self.outcome(day), (0, 0, 0, 0))
        else:
          self.assertEqual(self.outcome(day), (1, 1, 0, quest["reward"]["gold"]))
          self.assertEqual(entry["status"], "done")


class QuestTest(unittest.TestCase):
  def test_hunt_reward_is_gold(self):
    """討伐の報酬 = action × HUNT_PAY（3）+ kill × 倒す数（お金。★ はない。#558・#588）。行動は行きと討伐だけ（#842）。"""
    t = next(x for x in WORLD["quests"] if x["type"] == "hunt")
    base = WORLD["quest_reward"]
    counts = set()
    for i in range(40):
      q = game.make_quest(WORLD, t, TOWN, random.Random(i))
      self.assertEqual(set(q["reward"]), {"gold"})
      self.assertNotIn("rank", q)
      self.assertEqual(q["cost"], game.HUNT_TRIP + 1)
      self.assertEqual(q["reward"]["gold"], round(base["action"] * game.HUNT_PAY + base["kill"] * q["count"]))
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

  def test_escort_goes_as_far_as_deliveries(self):
    """護衛（#761）: 届け先は配達と同じ範囲（隣町より先もある）。報酬 = escort × 距離。届けると護衛の達成に数える。"""
    t = next(x for x in WORLD["quests"] if x["type"] == "escort")
    places = set()
    for i in range(60):
      q = game.make_quest(WORLD, t, TOWN, random.Random(i))
      self.assertTrue(game.quest_ok(WORLD, q))
      self.assertEqual(q["cost"], WORLD["dist"][TOWN][q["place"]])
      self.assertLessEqual(q["cost"], WORLD["season"]["deliver_range"])
      self.assertEqual(q["reward"]["gold"], WORLD["quest_reward"]["escort"] * q["cost"])
      self.assertIn(q["who"], game.quest_text(WORLD, q))
      places.add(q["place"])
    self.assertEqual(places, set(game.far_towns(WORLD, TOWN)))
    self.assertTrue(places - set(WORLD["neighbors"][TOWN]))
    state = hero()
    state["quest"] = q
    day_of(state).visit_town(q["place"])
    self.assertIsNone(state["quest"])
    self.assertEqual((state["record"]["escorts_done"], state["record"]["quests_done"]), (1, 1))

  def test_worn_heroes_avoid_escorts(self):
    """生命が prep.hunt_below を下回っていれば、護衛も避ける（ほかに依頼がなければ受ける。#761）。"""
    escort = {"id": "e", "status": "open", "type": "escort", "reward": {"gold": 320}, "cost": 10}
    deliver = {"id": "d", "status": "open", "type": "deliver", "reward": {"gold": 64}, "cost": 4}
    state = hero()
    pick = lambda board: game.pick_quest(WORLD, state, board, random.Random(0))["id"]  # noqa: E731
    self.assertEqual(pick([escort, deliver]), "e")
    state["hero"]["hp"] = int(game.stats(WORLD, state)["max_hp"] * 0.6)
    self.assertEqual(pick([escort, deliver]), "d")
    self.assertEqual(pick([escort]), "e")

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

  def test_level_era_board_drops_the_rank(self):
    """レベル制のころ（master の v0.6.0）の高札: ★（rank）を捨て、受付中の依頼の報酬は今の式で作り直す。"""
    guild = game.new_guild()
    game.refresh_guild(WORLD, guild, DAY)
    open_, held = guild["towns"][TOWN][0], guild["towns"][TOWN][1]
    want = open_["reward"]["gold"]
    open_["reward"], open_["rank"] = {"exp": 9, "gold": 5, "item": None}, 3
    held.update(rank=2, status="held", holder="h1")
    game.refresh_guild(WORLD, guild, DAY + timedelta(days=1))
    self.assertEqual(open_["reward"], {"gold": want})
    self.assertFalse({"rank"} & (set(open_) | set(held)))

  def test_party_quests_are_dropped(self):
    t = next(x for x in WORLD["quests"] if x["type"] == "hunt")
    q = game.make_quest(WORLD, t, TOWN, random.Random(0))
    self.assertTrue(game.quest_ok(WORLD, q))
    self.assertFalse(game.quest_ok(WORLD, {**q, "party": 3}))

  def test_pick_quest_follows_the_policy(self):
    """依頼は、集めたい型の討伐（数の多いもの）→ 1 行動あたりのお金のよいもの、の順に選ぶ（#749）。"""
    state = hero(stats={k: 50 for k in B.STATS} | {"spi": 60}, goals=["rally", "hex"])  # 法力・呪詛
    self.assertEqual(game.needed_types(WORLD, state), {"monk", "strategist"})
    monster = {t: next(m for m, x in WORLD["monsters"].items() if x["type"] == t) for t in ("monk", "ninja")}

    def hunt(eid: str, kind: str, count: int, gold: int) -> dict:
      e = {"id": eid, "status": "open", "type": "hunt", "monster": monster[kind], "count": count}
      return {**e, "reward": {"gold": gold}, "cost": 3}

    def pick(board: list, seed: int = 0, **kw):
      e = game.pick_quest(WORLD, state, board, random.Random(seed), **kw)
      return e and e["id"]

    rich = [{"id": f"d{i}", "status": "open", "type": "deliver", "reward": {"gold": 200}, "cost": 4} for i in range(2)]
    few, many, other = hunt("few", "monk", 2, 72), hunt("many", "monk", 5, 108), hunt("other", "ninja", 5, 108)
    self.assertEqual(pick([*rich, few, many, other]), "many")
    self.assertEqual(pick([*rich, few, {**many, "status": "held"}, other]), "few")
    picks = collections.Counter(pick([*rich, other], i) for i in range(200))  # 50 文/行動と 36 文/行動
    self.assertEqual(set(picks), {"d0", "d1"})
    self.assertGreater(min(picks.values()), 60)  # 同じ良さなら均等
    self.assertIsNone(pick([few], taken={"few"}))
    state["hero"]["hp"] = int(game.stats(WORLD, state)["max_hp"] * 0.6)  # 生命が減っていれば、数の多い討伐を避ける
    self.assertEqual(pick([*rich, few, many, other]), "few")
    self.assertEqual(pick([many, other]), "many")  # ほかに依頼がなければ受ける
    self.assertEqual(pick([{**few, "id": "gone", "monster": "gone"}]), "gone")  # world から消えた物の怪でも落ちない

  def test_wanted_tactics_and_ready_towns(self):
    """覚えたいのは、目標の戦法 → 空いている枠のもの。討伐数がそろえば、長さを待たずに覚えられる町へ向かう（#749・#776）。"""
    state = hero(stats={k: 50 for k in B.STATS} | {"spi": 60}, place="kiyosu", goals=["rally", "hex", "bind", "aegis"])
    state["stay"] = {"town": "kiyosu", "since": DAY.isoformat()}
    self.assertEqual(game.wanted_tactics(WORLD, state), ["rally", "hex", "bind", "aegis"])
    self.assertEqual(game.ready_towns(WORLD, state), [])
    self.assertFalse(game.stay_over(WORLD, state, DAY))
    curse = next(m for m, x in WORLD["monsters"].items() if x["type"] == "strategist" and x.get("area") == "ou")
    state["slain"] = {curse: game.tactic_need(WORLD, "hex")}
    self.assertNotIn("strategist", game.needed_types(WORLD, state))
    self.assertEqual(
      game.needed_types(WORLD, state),
      {game.tactic_foe(WORLD, t)["type"] for t in state["goals"]} - {"strategist"},
    )
    self.assertEqual(game.ready_towns(WORLD, state), ["sumpu", "miyakejima"])  # 呪縛・影縫
    self.assertTrue(game.stay_over(WORLD, state, DAY))
    d = day_of(state)
    d.take_quest("kiyosu")
    self.assertEqual(state["quest"]["type"], "patrol")
    self.assertIn("駿府で新しいスキルを覚えるため", d.events[-1])
    # 断ったものは、そのために旅はしない（着いたときに、何か変わっていれば試す）
    state["tactic_declined"] = dict.fromkeys(("hex", "bind"), game.skill_mark(state))
    self.assertEqual(game.ready_towns(WORLD, state), [])
    self.assertEqual(game.wanted_tactics(WORLD, state), ["rally", "aegis"])
    state["tactic_declined"] = {}
    state["tactics"] = ["rally", "hex", "nectar"]
    self.assertEqual(game.wanted_tactics(WORLD, state), ["bind", "aegis"])
    state["tactics"] += ["bind", "aegis"]  # 目標がそろえば、空いている枠（禁呪は 2 つまで）のもの
    self.assertEqual(
      game.wanted_tactics(WORLD, state),
      [
        "barrier",
        "leech",
        "foxfire",
        "dream",
        "twin",
        "soar",
        "evileye",
        "hydra",
        "thunder",
        "mimic",
        "chill",
        "ascend",
      ],
    )
    state["tactics"].append("barrier")  # 戦法 4・禁呪 2 が埋まった
    self.assertEqual(game.wanted_tactics(WORLD, state), [])
    self.assertEqual(game.wanted_tactics(WORLD, hero()), list(game.tactics(WORLD)))  # 目標を決める前は、どれでも
    bando = next(m for m, x in WORLD["monsters"].items() if x.get("area") == "bando")
    state["slain"] = {bando: WORLD["season"]["blessings"]["kills"]}
    self.assertEqual(game.ready_towns(WORLD, state), ["odawara"])  # 坂東の加護
    state["blessings"] = [
      "tokai",
      "pacific",
    ]  # 枠が埋まっていれば、効く加護だけ（坂東は武力が 50 を超えていないと効かない）
    self.assertEqual(game.ready_towns(WORLD, state), [])
    state["stats"]["might"] = 59
    self.assertEqual(game.wanted_blessings(WORLD, state)[0], "bando")
    self.assertEqual(game.ready_towns(WORLD, state), ["odawara"])
    state["blessing_declined"] = {"bando": "前の印"}  # 前に断った加護も、枠が埋まっていれば目指さない
    self.assertNotIn("bando", game.wanted_blessings(WORLD, state))
    self.assertEqual(game.ready_towns(WORLD, state), [])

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

  def test_old_refreshed_date_counts_as_the_first_posting(self):
    """前の形式の refreshed（日付だけ）は、その日の 0 回目を済ませたものとする（同じ ID で貼り直さない。#612）。"""
    guild = game.new_guild()
    game.refresh_guild(WORLD, guild, DAY)
    guild["refreshed"] = dict.fromkeys(guild["refreshed"], DAY.isoformat())
    town = WORLD["towns"][0]
    guild["towns"][town][0]["status"] = "done"
    before = [e["id"] for e in guild["towns"][town]]
    game.refresh_guild(WORLD, guild, DAY)
    self.assertEqual([e["id"] for e in guild["towns"][town]], before)  # 貼り直さない
    game.refresh_guild(WORLD, guild, DAY, None, 1)
    ids = [e["id"] for e in guild["towns"][town]]
    self.assertNotIn(before[0], ids)  # 次の回で、達成した依頼をはがす
    self.assertEqual(len(ids), len(set(ids)))

  def test_auction_for_slot_gives_different_quests(self):
    states = {f"h{i}": hero(f"h{i}", place=TOWN, home_town=TOWN) for i in range(3)}
    guild = game.new_guild()
    game.auction_for_slot(WORLD, guild, DAY, states, list(states))
    won = guild["auction"]["won"]
    self.assertEqual(len(set(won.values())), len(won))  # 同じ依頼は 1 人だけ
    self.assertEqual(len(won), min(3, game.quests_per_day(WORLD, TOWN)))


PARTY_TOWN = "kofu"  # 大物（だいだらぼっち）と主（酒呑童子）の依頼が出る町（坂東）


def party_world(road: bool = False, **change) -> dict:
  """大物・主の決まりを変えた world（post_chance を 1 にして、必ず貼られるようにする）。
  road が False なら、道の出来事は「何もない」だけにする（行きの道の戦いで、確かめたいことが変わらないように。#606）。"""
  world = copy.deepcopy(WORLD)
  world["season"]["combat"]["party"]["elite"].update(post_chance=1, **change)
  if not road:
    world["season"]["road_events"] = dict.fromkeys(W.ROAD_EVENTS, {"nothing": 1})
  return world


def play_slots(world: dict, states: dict, guild: dict, d: date, first: int, end: int) -> None:
  """もののふたちを、行動の回ごとにそろえて first 回目から end 回目の手前まで進める（rpg.advance_heroes と同じく、
  行動の前に組の戦いを決める。#606）。"""
  for slot in range(first, end):
    game.party_fights(world, states, d, slot)
    for s in states.values():
      game.advance(world, s, d, None, guild, slot + 1)


def board_of(guild: dict, kind: str, town: str = PARTY_TOWN) -> list[dict]:
  return [e for e in guild["towns"][town] if e.get("type") == kind]


def old_party(world: dict, guild: dict, states: dict, d: date = DAY, slot: int = 0) -> str:
  """#726 より前の形式の組（何人かで 1 つの大物・主に挑む）を、糶の結果に書き込む（公開の時点で組んでいた依頼）。
  糶で 1 人に決まった大物・主の依頼を、states の全員の組にする。依頼の ID を返す。"""
  game.auction_for_slot(world, guild, d, states, list(states), slot)
  auction = guild["auction"]
  (eid,) = auction["parties"]
  members = list(states)
  auction["parties"][eid] = {"members": members, "names": {h: states[h]["name"] for h in members}}
  for h in members:
    auction["won"][h] = eid
  return eid


class SlotTest(unittest.TestCase):
  """1 日 12 回の行動を、2 時間ごとに 1 回ずつ進める（#611）。"""

  def test_one_action_at_a_time_is_the_same_as_the_whole_day(self):
    whole, split = game.new_state(WORLD, "h1"), game.new_state(WORLD, "h1")
    g1, g2 = game.new_guild(), game.new_guild()
    for k in range(3):
      d = DAY + timedelta(days=k)
      game.advance(WORLD, whole, d, None, g1)
      for n in range(1, WORLD["season"]["actions_per_day"] + 1):
        self.assertTrue(game.advance(WORLD, split, d, None, g2, n))
      self.assertFalse(game.advance(WORLD, split, d, None, g2))  # その日は済んだ
    self.assertEqual(split, whole)
    self.assertEqual(g2, g1)
    self.assertEqual(len(whole["journal"]), 3)  # 日誌は 1 日 1 行
    self.assertEqual(whole["journal"][0]["actions"], 12)

  def test_rules_reset_every_auction_period(self):
    state = hero()
    state.update(last_date=DAY.isoformat(), slots=2, turn={"learned": True, "reported": True}, taken=["q"])
    with mock.patch.object(game.Day, "act", return_value=True):
      game.advance(WORLD, state, DAY, None, None, 3)
      # 同じ張り出しの回: 道場の目印は残る。依頼は行動ごとに受けられる（#612）
      self.assertEqual((state["turn"], state["taken"]), ({"learned": True, "reported": True}, []))
      game.advance(WORLD, state, DAY, None, None, 4)
    self.assertEqual((state["turn"], state["taken"]), ({}, []))  # 次の糶の回で、もう 1 回できる

  def test_no_rest_after_falling(self):
    """力尽きても休まず、次の行動からまた動く（#842）。"""
    state = hero()
    acts = []

    def act(day):
      acts.append(day.state["slots"])
      return len(acts) != 1  # 最初の行動で力尽きる

    with mock.patch.object(game.Day, "act", act):
      game.advance(WORLD, state, DAY, None, None, 4)
    self.assertEqual(state["record"]["deaths"], 1)
    self.assertEqual(state["hero"]["hp"], 1)
    self.assertEqual(acts, [0, 1, 2, 3])

  def test_old_states_count_the_last_day_as_done(self):
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / "h1.json"
      old = game.new_state(WORLD, "h1")
      old["last_date"] = DAY.isoformat()
      old["rest"] = 2  # 力尽きて休んでいる途中（#842 より前）。捨てて、次の行動から動く
      for k in ("slots", "turn"):
        del old[k]
      path.write_text(json.dumps(old), encoding="utf-8")
      state = game.load_state(WORLD, path, "h1")
    self.assertEqual((state["slots"], state["turn"]), (12, {}))
    self.assertNotIn("rest", state)


class PartyTest(unittest.TestCase):
  """大物・主の依頼: 貼り方・糶で 1 人に決まる（#726）・戦いの結果・報酬。前の形式の組（2〜3 人）が最後まで進むこと。"""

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
    game.refresh_guild(world, guild, DAY, None, 1)  # 次の張り出し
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
    self.assertEqual(
      guild["areas"]["bando"], {"elites": 0, "woke": DAY.isoformat(), "bosses": {"den_lord": DAY.isoformat()}}
    )
    n = WORLD["season"]["combat"]["party"]["boss"]["open_days"]  # 張り出しの回で数える（#612）
    self.assertEqual(game.last_open_tick(WORLD, boss), game.tick(WORLD, DAY) + n - 1)
    boss.update(status="failed", holder=["h1", "h2", "h3"])  # 挑まずに宙に浮いた依頼が戻っても、受付の終わりは延びない
    game.refresh_guild(WORLD, guild, at(2)[0], None, at(2)[1])
    (boss,) = board_of(guild, "boss")
    self.assertEqual((boss["status"], boss["returned"], boss["woke"]), ("open", True, DAY.isoformat()))
    self.assertEqual(game.last_open_tick(WORLD, boss), game.tick(WORLD, DAY) + n - 1)
    game.refresh_guild(WORLD, guild, at(n)[0], None, at(n)[1])
    self.assertEqual(board_of(guild, "boss"), [])  # 討たれないまま眠った
    self.assertEqual(guild["areas"]["bando"]["elites"], 0)

  def test_bosses_of_an_area_take_turns(self):
    """主が何体もいる地方では、大物が wake_after 体討たれるたびに、長く眠っているほうから 1 体だけ目覚める（#828。3 体目の夜刀神は #851）。"""
    need = WORLD["season"]["combat"]["party"]["boss"]["wake_after"]
    towns = {b["id"]: b["town"] for b in WORLD["bosses"].values() if b["area"] == "bando"}
    self.assertEqual(set(towns), {"den_lord", "kyubi", "yato_no_kami"})
    guild, got = game.new_guild(), []
    guild["areas"] = {"bando": {"elites": need, "woke": "2026-12-01"}}  # 前の形式（主ごとの日がない）
    for k in range(4):
      day = DAY + timedelta(days=10 * k)
      game.refresh_guild(WORLD, guild, day)
      now = [e["foe"] for t in towns.values() for e in board_of(guild, "boss", t)]
      self.assertEqual(len(now), 1)
      got += now
      self.assertEqual(guild["areas"]["bando"]["elites"], 0)
      self.assertEqual(guild["areas"]["bando"]["bosses"][now[0]], day.isoformat())
      guild["areas"]["bando"]["elites"] = need
    self.assertEqual(got, ["den_lord", "kyubi", "yato_no_kami", "den_lord"])

  def test_auction_gives_a_party_quest_to_one_by_lot(self):
    """何人かが大物を望んだら、くじで 1 人に決まる。外れた人は、ほかの依頼を選び直す（#726）。"""
    world = party_world()
    states = {h: hero(h, place=PARTY_TOWN, home_town=PARTY_TOWN) for h in ("h1", "h2", "h3")}
    guild = game.new_guild()
    game.auction_for_slot(world, guild, DAY, states, list(states))
    auction = guild["auction"]
    (eid,) = auction["parties"]
    party = auction["parties"][eid]
    (winner,) = party["members"]
    self.assertEqual(party["names"], {winner: states[winner]["name"]})
    self.assertNotIn("battle", party)  # 戦いは「戦い」の行動のときに決める（#606）
    self.assertEqual(auction["won"][winner], eid)
    self.assertTrue(any("3 人で取り合い、くじに当たった" in n for n in auction["notes"][winner]))
    others = set(states) - {winner}
    self.assertEqual(len(others), 2)
    for h in others:  # くじに外れ、ひとりの依頼を選び直す
      self.assertNotEqual(auction["won"].get(h), eid)
      self.assertIn(auction["won"][h], {e["id"] for e in guild["towns"][PARTY_TOWN] if "type" in e})
    for h in states:
      game.advance(world, states[h], DAY, None, guild, 1)
    self.assertEqual(states[winner]["quest"]["members"], [winner])
    self.assertTrue(game.quest_text(world, states[winner]["quest"]).endswith("の近くでだいだらぼっちを討つ）"))
    old = states[winner]["quest"] | {"members": ["h1", "h2"]}  # 前の形式の組（#726 より前）
    self.assertTrue(game.quest_text(world, old).endswith("の近くでだいだらぼっちを 2 人で討つ）"))
    self.assertEqual(states[winner]["quest"]["allies"], [])
    self.assertEqual(board_of(guild, "elite")[0]["holder"], [winner])
    self.assertTrue(any("ひとりで、だいだらぼっちの待つ" in e for e in states[winner]["last"]["events"]))

  def test_a_hero_who_will_rest_skips_the_auction(self):
    """その行動で旅籠か野宿で休むもののふ（生命が prep.inn_below 未満）は糶に出ない。決まった依頼や組を空けないため。
    休んだ次の行動の糶には出る（#653）。"""
    world = party_world()
    states = {h: hero(h, place=PARTY_TOWN, home_town=PARTY_TOWN) for h in ("h1", "h2", "h3")}
    for s in states.values():
      s["day"] = 1
    states["h1"]["hero"].update(hp=1, gold=world["season"]["inn"]["price"])  # 旅籠に泊まれば全回復する
    self.assertTrue(game.wants_inn(world, states["h1"]))
    self.assertFalse(game.wants_inn(world, states["h2"]))
    guild = game.new_guild()
    game.auction_for_slot(world, guild, DAY, states, list(states))
    auction = guild["auction"]
    self.assertEqual(auction["bidders"], ["h2", "h3"])
    (party,) = auction["parties"].values()
    (winner,) = party["members"]
    self.assertIn(winner, ("h2", "h3"))  # 大物は、糶に出た 2 人のどちらか
    for h in states:
      game.advance(world, states[h], DAY, None, guild, 1)
    self.assertIsNone(states["h1"]["quest"])
    self.assertTrue(any("旅籠で休んだ" in e for e in states["h1"]["last"]["events"]))
    self.assertFalse(game.wants_inn(world, states["h1"]))
    self.assertIn(states[winner]["quest"]["type"], game.PARTY_TYPES)
    game.auction_for_slot(world, guild, DAY, states, list(states), 1)
    self.assertEqual(guild["auction"]["bidders"], ["h1"])  # 休んだあとは糶に出る

  def test_one_bidder_takes_a_party_quest(self):
    """1 人だけが望んでも、大物の依頼が決まる（人数がそろわず不成立になる決まりはない。#726）。"""
    world = party_world()
    states = {"h1": hero("h1", place=PARTY_TOWN, home_town=PARTY_TOWN)}
    guild = game.new_guild()
    game.auction_for_slot(world, guild, DAY, states, list(states))
    auction = guild["auction"]
    (eid,) = auction["parties"]
    self.assertEqual(auction["parties"][eid]["members"], ["h1"])
    self.assertEqual(auction["won"]["h1"], eid)
    self.assertIn(eid, {e["id"] for e in board_of(guild, "elite")})
    self.assertTrue(any("望みの" in n for n in auction["notes"]["h1"]))

  def play_party(self, battle: dict, heroes: tuple = ("h1",), old: bool = False):
    """大物の依頼を、受けてから終わるまで（2 行動）進める。old なら、heroes の全員で前の形式の組を作る（#726）。"""
    world = party_world()
    states = {h: hero(h, place=PARTY_TOWN, home_town=PARTY_TOWN) for h in heroes}
    for s in states.values():
      s["day"] = 1  # 旅立ちの日の支度（道場）を飛ばす
    guild = game.new_guild()
    with mock.patch.object(game, "party_battle", return_value=battle):
      if old:
        old_party(world, guild, states)
      else:
        game.auction_for_slot(world, guild, DAY, states, list(states))
      play_slots(world, states, guild, DAY, 0, 2)  # 行き 1・戦い 1
      guild.pop("auction", None)
    return world, states, guild

  def test_party_wins_and_gets_the_reward(self):
    """1 人で大物を討つと、報酬・初討伐で上がる能力・地方の大物の数が付く。倒れていても、勝てば HP 1 で帰る。"""
    battle = {"win": True, "time": 80.0, "timeout": False, "hp": {"h1": 0}}
    world, states, guild = self.play_party(battle)
    s = states["h1"]
    rec = s["record"]
    self.assertEqual((rec["elites_won"], rec["quests_done"], rec["skills_learned"]), (1, 1, 0))
    self.assertEqual(s["slain"], {"rock_golem": 1})
    self.assertIsNone(s["quest"])
    self.assertTrue(any("ひとりでだいだらぼっちを討ち取った" in e for e in s["last"]["events"]))
    self.assertTrue(any("はじめてだいだらぼっちを討ち、武力・防御が +1 上がった" in e for e in s["last"]["events"]))
    reward = world["season"]["combat"]["party"]["elite"]["reward"]
    self.assertTrue(any(f"+{reward['gold']}文" in e for e in s["last"]["events"]))
    self.assertEqual(s["hero"]["hp"], 1)
    self.assertEqual(guild["areas"]["bando"]["elites"], 1)
    self.assertEqual([e["status"] for e in board_of(guild, "elite")], ["done"])

  def test_old_party_wins_and_each_gets_the_reward(self):
    """前の形式の組（#726 より前の 2 人）は、組の全員で戦い、1 人ずつ報酬を受け取る。地方の大物の数は組で 1 体。"""
    battle = {"win": True, "time": 80.0, "timeout": False, "hp": {"h1": 30, "h2": 0}}
    world, states, guild = self.play_party(battle, ("h1", "h2"), old=True)
    reward = world["season"]["combat"]["party"]["elite"]["reward"]
    for h, s in states.items():
      rec = s["record"]
      self.assertEqual((rec["elites_won"], rec["quests_done"], rec["skills_learned"]), (1, 1, 0), h)
      self.assertEqual(s["slain"], {"rock_golem": 1})
      self.assertIsNone(s["quest"])
      self.assertTrue(any("討ち取った" in e for e in s["last"]["events"]))
      self.assertTrue(
        any("はじめてだいだらぼっちを討ち、武力・防御が +1 上がった" in e for e in s["last"]["events"])
      )  # #703
      self.assertGreater(s["hero"]["gold"], 0)  # お金（#588）
      self.assertTrue(any(f"+{reward['gold']}文" in e for e in s["last"]["events"]))
    self.assertEqual(states["h2"]["hero"]["hp"], 1)  # 倒れていても、勝てば HP 1 で帰る
    self.assertEqual(guild["areas"]["bando"]["elites"], 1)  # 組で 1 体
    self.assertEqual([e["status"] for e in board_of(guild, "elite")], ["done"])

  def test_stats_rise_only_on_the_first_kill(self):
    """はじめて討った大物・主だけ、型の要の能力が上がる（#703）。同じ相手は 2 度目から上がらない。昔の依頼の reward（skill・art）も落ちない。"""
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
        day.report(dict(old))
    self.assertEqual(sum("はじめて" in e for e in day.events), 1)
    self.assertEqual(game.first_kill_gains(WORLD, day.state), {"might": 1, "guard": 1})
    self.assertEqual(day.state["skills"], [])  # 特性は授からない

  def test_boss_takes_the_way_there_and_the_fight(self):
    """主は、山道を行き（4 行動。#686）、着いて戦い、その行動で町に戻る（#842）。途中は糶に出ない。"""
    world = party_world()
    world["season"]["combat"]["party"]["elite"].update(post_chance=0.01)
    states = {"h1": hero("h1", place=PARTY_TOWN, home_town=PARTY_TOWN)}
    for s in states.values():
      s["day"] = 1
    guild = game.new_guild()
    guild["areas"] = {"bando": {"elites": world["season"]["combat"]["party"]["boss"]["wake_after"]}}
    battle = {"win": True, "time": 150.0, "timeout": False, "hp": {"h1": 200}}
    with mock.patch.object(game, "party_battle", return_value=battle):
      game.auction_for_slot(world, guild, DAY, states, list(states))
      (eid,) = guild["auction"]["parties"]
      self.assertTrue(eid.endswith("-boss"))
      size = game.auction_period(world)
      play_slots(world, states, guild, DAY, 0, size)
      guild.pop("auction")
      for s in states.values():
        self.assertEqual(s["quest"]["steps"], [["go", 1], ["fight", 1]])  # まだ霊場へ向かう途中
        self.assertEqual(s["record"]["bosses_won"], 0)
      game.auction_for_slot(world, guild, DAY, states, list(states), 1)
      self.assertFalse(set(guild["auction"]["bidders"]) & set(states))  # 依頼の途中なので糶に出ない
      play_slots(world, states, guild, DAY, size, 5)
      self.assertEqual(game.release_orphans(guild, states), 0)
      self.assertEqual(board_of(guild, "boss")[0]["status"], "done")
    for s in states.values():
      self.assertIsNone(s["quest"])
      self.assertEqual((s["record"]["bosses_won"], s["slain"]), (1, {"den_lord": 1}))
      boss = WORLD["season"]["combat"]["party"]["boss"]["reward"]["gold"]
      self.assertTrue(any(f"+{boss}文" in e for e in s["last"]["events"]))
      self.assertTrue(any("はじめて酒呑童子を討ち、防御・見切が +3 上がった" in e for e in s["last"]["events"]))  # #703
    self.assertEqual(guild["areas"]["bando"]["elites"], 0)  # 主を討っても、大物の数は増えない

  def test_boss_quest_with_the_old_steps_finishes(self):
    """前の段取り（行き 3・戦い 1・帰り 1）で受けた途中の主の依頼は、依頼の中の行き・戦いのまま進み、帰り道は歩かずに終わる（#604・#842）。
    組ができたときに決めた戦いの結果を持っていれば（#606 より前）、その結果のとおりに戦う。3 人の組（#726 より前）のまま。"""
    world = party_world()
    world["season"]["combat"]["party"]["elite"].update(post_chance=0.01)
    states = {h: hero(h, place=PARTY_TOWN, home_town=PARTY_TOWN) for h in ("h1", "h2", "h3")}
    for s in states.values():
      s["day"] = 1
    guild = game.new_guild()
    guild["areas"] = {"bando": {"elites": world["season"]["combat"]["party"]["boss"]["wake_after"]}}
    battle = {"win": True, "time": 150.0, "timeout": False, "hp": {"h1": 200, "h2": 0, "h3": 90}}
    with mock.patch.object(game, "party_battle", return_value=battle):
      old_party(world, guild, states)
      for h in states:
        game.advance(world, states[h], DAY, None, guild, 1)
        states[h]["quest"]["steps"] = [["go", 2], ["fight", 1], ["back", 1]]  # 前の段取りで 1 行動進んだところ
        states[h]["quest"]["battle"] = {"win": True, "time": 150.0, "timeout": False, "hp": 90}  # 前の形式
      guild.pop("auction")
    with mock.patch.object(game, "party_battle", side_effect=AssertionError("決め直さない")):
      for h in states:
        game.advance(world, states[h], DAY, None, guild, 3)
        self.assertEqual(states[h]["quest"]["steps"], [["fight", 1], ["back", 1]])  # 3 行動目まで向かう
        game.advance(world, states[h], DAY, None, guild, 4)
    for s in states.values():
      self.assertIsNone(s["quest"])
      self.assertEqual((s["record"]["bosses_won"], s["slain"]), (1, {"den_lord": 1}))

  def test_party_meets_road_events_on_the_way(self):
    """大物の行きの 1 行動ごとに、道の出来事が起きる（帰り道はない。#842）。通るのは、町から出る道の 1 つ（#606）。"""
    world = party_world(road=True)
    world["season"]["road_events"] = dict.fromkeys(W.ROAD_EVENTS, {"battle": 1})
    states = {"h1": hero("h1", place=PARTY_TOWN, home_town=PARTY_TOWN)}
    for s in states.values():
      s["day"] = 1
    guild = game.new_guild()
    seen = []

    def fight(self, monster, power=1.0):
      seen.append((self.state["id"], monster["id"]))
      return True

    battle = {"win": True, "time": 80.0, "timeout": False, "hp": {"h1": 30}}
    with mock.patch.object(game, "party_battle", return_value=battle), mock.patch.object(game.Day, "battle", fight):
      game.auction_for_slot(world, guild, DAY, states, list(states))
      (eid,) = guild["auction"]["parties"]
      quest = board_of(guild, "elite")[0]
      town, via = game.party_road(world, quest)
      self.assertEqual(town, PARTY_TOWN)
      play_slots(world, states, guild, DAY, 0, 2)  # 行き 1・戦い 1
    pool = {m for m, _ in world["road_info"][(town, via)]["monsters"]}
    self.assertEqual([h for h, _ in seen], ["h1"])  # 行きに 1 回
    self.assertLessEqual({m for _, m in seen}, pool)
    for s in states.values():
      self.assertEqual(s["record"]["elites_won"], 1)

  def test_boss_walks_the_trail_to_the_dungeon(self):
    """主の行きは、霊場への山道（trail_info）の物の怪が出る（#606）。"""
    boss = next(b for b in WORLD["bosses"].values() if b["town"] == PARTY_TOWN)
    quest = {"id": "q", "type": "boss", "foe": boss["id"], "town": PARTY_TOWN}
    self.assertEqual(game.party_road(WORLD, quest), (PARTY_TOWN, boss["dungeon"]))
    for a, b in ((PARTY_TOWN, boss["dungeon"]), (boss["dungeon"], PARTY_TOWN)):
      info = game.road_info(WORLD, a, b)
      self.assertIs(info, WORLD["trail_info"][(a, b)])
      self.assertTrue(info["monsters"])

  def test_party_fights_with_the_members_left_and_their_hp(self):
    """前の形式の組（#726 より前）: 戦いは「戦い」の行動の前に、その時点で依頼を持っている組の人が、今の生命で戦って決まる。
    行きで力尽きた人は抜け、高札は残りの人が続ける。最後の 1 人が負けたら、高札の依頼は終わる（#606・#842）。"""
    world = party_world()
    states = {h: hero(h, place=PARTY_TOWN, home_town=PARTY_TOWN) for h in ("h1", "h2")}
    for s in states.values():
      s["day"] = 1
    guild = game.new_guild()
    old_party(world, guild, states)
    real = game.Day.road_event
    with mock.patch.object(game.Day, "road_event", lambda self, a, b, stroll=False: self.state["id"] != "h1"):
      play_slots(world, states, guild, DAY, 0, 1)  # 行き: h1 だけ道で力尽きる
    self.assertIsNone(states["h1"]["quest"])
    self.assertEqual(states["h1"]["record"]["deaths"], 1)
    (entry,) = board_of(guild, "elite")
    self.assertEqual((entry["status"], game.holders_of(entry)), ("held", ["h2"]))  # h2 が続ける
    self.assertIs(game.Day.road_event, real)
    states["h2"]["hero"]["hp"] = 123
    calls = []

    def battle(world_, foe, members, rng, current=False):
      calls.append(([m["id"] for m in members], [m["hero"]["hp"] for m in members], current))
      return {"win": False, "time": 60.0, "timeout": False, "hp": {"h2": 50}}

    with mock.patch.object(game, "party_battle", battle):
      self.assertEqual(game.party_fights(world, states, DAY, 1), 1)
      self.assertEqual(game.party_fights(world, states, DAY, 1), 0)  # 決まっていれば決め直さない
      play_slots(world, states, guild, DAY, 1, 2)
    self.assertEqual(calls, [(["h2"], [123], True)])
    self.assertEqual(states["h2"]["hero"]["hp"], 50)
    self.assertIsNone(states["h2"]["quest"])
    self.assertTrue(
      any(f"ひとりで{world['elites'][entry['foe']]['name']}に挑んだが" in e for e in states["h2"]["last"]["events"])
    )
    self.assertEqual(entry["status"], "done")  # 最後の 1 人が負けた

  def test_whole_party_loses_and_the_board_entry_is_over(self):
    """前の形式の組の全員が同じ回に負けたら、1 人ずつ高札から抜け、最後の 1 人が抜けたときに高札の依頼が終わる（#606・#842）。"""
    battle = {"win": False, "time": 180.0, "timeout": True, "hp": {"h1": 30, "h2": 40}}
    world, states, guild = self.play_party(battle, ("h1", "h2"), old=True)
    (entry,) = board_of(guild, "elite")
    self.assertEqual(entry["status"], "done")
    for s in states.values():
      self.assertIsNone(s["quest"])
      self.assertEqual(s["record"]["quests_failed"], 1)

  def test_party_without_a_road_skips_road_events(self):
    """通れる道がなければ、行きに道の出来事は起きず、依頼は止まらずに進む（#606）。"""
    world = party_world(road=True)
    world["season"]["road_events"] = dict.fromkeys(W.ROAD_EVENTS, {"battle": 1})
    for o in world["neighbors"][PARTY_TOWN]:
      world["road_info"][(PARTY_TOWN, o)] = {**world["road_info"][(PARTY_TOWN, o)], "monsters": []}
    states = {"h1": hero("h1", place=PARTY_TOWN, home_town=PARTY_TOWN)}
    for s in states.values():
      s["day"] = 1
    guild = game.new_guild()
    battle = {"win": True, "time": 80.0, "timeout": False, "hp": {"h1": 30}}
    with mock.patch.object(game, "party_battle", return_value=battle):
      game.auction_for_slot(world, guild, DAY, states, list(states))
      self.assertIsNone(game.party_road(world, board_of(guild, "elite")[0]))
      play_slots(world, states, guild, DAY, 0, 2)
    for s in states.values():
      self.assertEqual((s["record"]["elites_won"], s["record"]["kills"]), (1, 0))

  def test_batch_fights_the_party_together(self):
    """行動のバッチ（rpg.advance_heroes）で、大物の依頼を受けた 1 人が、今の生命で戦う（#606・#726）。"""
    import rpg  # noqa: PLC0415

    world = party_world()
    states = {h: hero(h, place=PARTY_TOWN, home_town=PARTY_TOWN) for h in ("h1", "h2")}
    for s in states.values():
      s["day"] = 1
    calls = []

    def battle(world_, foe, members, rng, current=False):
      if members[0]["quest"]:  # 望むかを決める試しの戦い（#749）は、依頼を受ける前なので数えない
        calls.append(([m["id"] for m in members], members[0]["quest"]["members"], current))
      return {"win": True, "time": 80.0, "timeout": False, "hp": {m["id"]: 50 for m in members}}

    guild = game.new_guild()
    loaded = {h: ({"id": h}, s, {DAY: 3}) for h, s in states.items()}
    with mock.patch.object(game, "party_battle", battle), mock.patch.object(rpg, "rank_day"):
      self.assertEqual(rpg.advance_heroes(world, loaded, DAY, None, guild, "act"), {})
    self.assertEqual(len(calls), 1)
    members, order, current = calls[0]
    self.assertEqual((len(members), members, current), (1, order, True))
    self.assertEqual(sorted(s["record"]["elites_won"] for s in states.values()), [0, 1])

  def test_old_party_quests_survive_loading(self):
    """公開の時点で前の形式の組（#726 より前の 3 人）で挑んでいる主の依頼は、行き・戦いのどこで読み込んでも
    捨てられず（load_state）、最後まで進む。"""
    world = party_world()
    world["season"]["combat"]["party"]["elite"].update(post_chance=0.01)
    states = {h: hero(h, place=PARTY_TOWN, home_town=PARTY_TOWN) for h in ("h1", "h2", "h3")}
    for s in states.values():
      s["day"] = 1
    guild = game.new_guild()
    guild["areas"] = {"bando": {"elites": world["season"]["combat"]["party"]["boss"]["wake_after"]}}
    battle = {"win": True, "time": 150.0, "timeout": False, "hp": {"h1": 200, "h2": 0, "h3": 90}}
    phases = set()
    with tempfile.TemporaryDirectory() as tmp, mock.patch.object(game, "party_battle", return_value=battle):
      eid = old_party(world, guild, states)
      self.assertTrue(eid.endswith("-boss"))
      slot = 0
      while any(s["quest"] for s in states.values()) or slot == 0:
        play_slots(world, states, guild, DAY, slot, slot + 1)
        slot += 1
        for h, s in list(states.items()):
          if not s["quest"]:
            continue
          phases.add(s["quest"]["steps"][0][0])
          path = Path(tmp) / f"{h}.json"
          game.save_state(s, path)
          states[h] = game.load_state(world, path, h, s["name"])
          self.assertEqual(states[h]["quest"]["id"], eid, (slot, h))
          self.assertEqual(states[h]["quest"]["members"], ["h1", "h2", "h3"])
        self.assertLess(slot, 12)
    self.assertEqual(phases, {"go", "fight"})
    for s in states.values():
      self.assertEqual((s["record"]["bosses_won"], s["record"]["quests_done"], s["slain"]), (1, 1, {"den_lord": 1}))

  def test_old_party_fights_together(self):
    """前の形式の組（#726 より前）は、「戦い」の行動の前に、組の並びの順に一緒に戦う（party_fights）。"""
    world = party_world()
    states = {h: hero(h, place=PARTY_TOWN, home_town=PARTY_TOWN) for h in ("h1", "h2", "h3")}
    for s in states.values():
      s["day"] = 1
    guild = game.new_guild()
    old_party(world, guild, states)
    play_slots(world, states, guild, DAY, 0, 1)  # 行き
    calls = []

    def battle(world_, foe, members, rng, current=False):
      calls.append([m["id"] for m in members])
      return {"win": True, "time": 80.0, "timeout": False, "hp": {m["id"]: 50 for m in members}}

    with mock.patch.object(game, "party_battle", battle):
      play_slots(world, states, guild, DAY, 1, 2)  # 戦い
    self.assertEqual(calls, [["h1", "h2", "h3"]])
    for s in states.values():
      self.assertEqual((s["record"]["elites_won"], s["record"]["quests_done"]), (1, 1))
      self.assertTrue(any("と力を合わせ、だいだらぼっちを討ち取った" in e for e in s["last"]["events"]))
    self.assertEqual(guild["areas"]["bando"]["elites"], 1)  # 組で 1 体

  def test_old_won_quest_goes_home_at_once(self):
    """公開の時点で帰り道にいた大物の依頼（#842 より前の段取り）は、次の行動ですぐ町に戻って終わる。
    #606 より前に勝った依頼（credited なし）は、そこで討った扱いになる。"""
    world = party_world()
    elite = next(e for e in world["elites"].values() if e["town"] == PARTY_TOWN)
    guild = game.new_guild()
    entry = game.party_entry(world, "elite", elite, DAY)
    entry.update(status="held", holder=["h1", "h2"])
    guild["towns"][PARTY_TOWN] = [entry]
    day = day_of(hero("h1", place=PARTY_TOWN, home_town=PARTY_TOWN), guild=guild)
    quest = {k: v for k, v in entry.items() if k not in game.GUILD_FIELDS}
    quest.update(
      members=["h1", "h2"],
      allies=["二"],
      steps=[["back", 4]],
      progress=1,
      battle={"win": True, "time": 80.0, "timeout": False, "hp": 30},
    )
    day.state["quest"] = quest
    with mock.patch.object(game.Day, "road_event", side_effect=AssertionError("帰り道は歩かない")):
      self.assertTrue(day.party_step(quest))
    self.assertIsNone(day.state["quest"])
    rec = day.state["record"]
    self.assertEqual((rec["elites_won"], rec["quests_done"], rec["quests_failed"]), (1, 1, 0))
    self.assertEqual(entry["status"], "done")

  def test_team_fighters_can_start_from_the_current_hp(self):
    s = hero()
    s["hero"]["hp"] = 123
    self.assertEqual(game.team_fighters(WORLD, [s], current=True)[0]["hp"], 123)
    self.assertEqual(game.team_fighters(WORLD, [s])[0]["hp"], game.fighter(WORLD, s)["hp"])  # 調練などは満タンから

  def test_party_bids_only_in_the_first_round(self):
    """大物・主を望むのは糶の最初の回だけ。くじに外れたら、あとの回はふつうの依頼から選ぶ。"""
    world, board, state = party_world(), self.bid_board(), hero()
    self.assertEqual(game.pick_bid(world, state, board, random.Random(0), True)["id"], "e")
    self.assertEqual(game.pick_bid(world, state, board, random.Random(0), False)["id"], "q")

  @staticmethod
  def bid_board() -> list:
    return [
      {"id": "e", "status": "open", "type": "elite", "foe": "rock_golem"},
      {"id": "b", "status": "open", "type": "boss", "foe": "den_lord"},
      {"id": "q", "status": "open", "type": "deliver", "reward": {"gold": 64}, "cost": 4},
    ]

  def test_party_bids_do_not_need_a_chance_to_win(self):
    """大物・主があれば、勝てる見込みに関係なく望む（#842）。2 つ以上あれば、試しに戦わせて勝つ割合の高いほう（#749）。"""
    state, board = hero(), self.bid_board()
    before = copy.deepcopy(state)
    for elite, boss, want in ((0.0, 0.0, "e"), (0.0, 0.01, "b"), (0.6, 0.7, "b"), (0.6, 0.6, "e")):
      with mock.patch.object(game, "win_odds", side_effect=[elite, boss]):
        self.assertEqual(game.pick_bid(WORLD, state, board, random.Random(0), True)["id"], want)
    with mock.patch.object(game, "win_odds", side_effect=AssertionError("1 つなら試さない")):
      self.assertEqual(game.pick_bid(WORLD, state, board[1:], random.Random(0), True)["id"], "b")
      taken = [{**board[0], "status": "held"}, {**board[1], "status": "done"}, board[2]]
      self.assertEqual(game.pick_bid(WORLD, state, taken, random.Random(0), True)["id"], "q")
    weak = {**state, "hero": {**state["hero"], "hp": 1}}
    self.assertEqual(game.win_odds(WORLD, weak, WORLD["bosses"]["den_lord"], random.Random(0)), 0)  # 今の生命で測る
    god = {**state, "stats": {k: 900 for k in B.STATS}}
    god["hero"] = {**state["hero"], "hp": game.stats(WORLD, god)["max_hp"]}
    self.assertEqual(game.win_odds(WORLD, god, WORLD["bosses"]["den_lord"], random.Random(0)), 1)
    game.win_odds(WORLD, state, WORLD["elites"]["rock_golem"], random.Random(0))
    self.assertEqual(state, before)  # 試しでは、生命も記録も変わらない

  def test_foes_use_their_own_tactics(self):
    """大物は自分の戦法を、主は自分の禁呪を 1 つ使う。効きは相手自身の能力で決まる（#842）。ふつうの物の怪は使わない。"""
    known = game.tactics(WORLD)
    foes = {**WORLD["elites"], **WORLD["bosses"]}
    self.assertEqual(sorted(t["foe"] for t in known.values()), sorted(foes))  # 1 体に 1 つ
    for tid, t in known.items():
      foe = foes[t["foe"]]
      effects = game.foe_effects(WORLD, foe)
      self.assertEqual(effects, B.combine([(t["effect"], t["value"])]), tid)
      want = B.fighter(foe["stats"], None, game.coef(WORLD), effects)
      self.assertEqual(game.foe_fighter(WORLD, foe), want)
    seen = []

    def fight_party(party, foe, rng, c):
      seen.append(foe)
      return {"win": True, "time": 1.0, "timeout": False}

    with mock.patch.object(B, "fight_party", fight_party):
      game.party_battle(WORLD, foes["den_lord"], [hero()], random.Random(0))
    self.assertEqual(seen, [game.foe_fighter(WORLD, foes["den_lord"])])

  def test_lost_party_quest_is_not_reopened(self):
    """挑めるのは 1 回だけ。負けても、行きの道で力尽きても、次の行動でも受付中に戻らず、次の張り出しではがす（#842）。
    状態が読めなくなったなど、挑まずに宙に浮いた依頼は、いまと同じく受付中に戻る。"""
    world = party_world()
    lose = {"win": False, "time": 60.0, "timeout": False, "hp": {"h1": 0}}
    for how in ("fight", "road", "orphan"):
      with self.subTest(how=how):
        states = {"h1": hero("h1", place=PARTY_TOWN, home_town=PARTY_TOWN, day=1)}
        guild = game.new_guild()
        with (
          mock.patch.object(game, "party_battle", return_value=lose),
          mock.patch.object(game.Day, "road_event", return_value=how != "road"),
        ):
          game.auction_for_slot(world, guild, DAY, states, ["h1"])
          play_slots(world, states, guild, DAY, 0, 1 if how == "orphan" else 2)
        guild.pop("auction", None)
        (e,) = board_of(guild, "elite")
        if how == "orphan":
          self.assertEqual(game.release_orphans(guild, {}), 1)
        else:
          self.assertGreaterEqual(states["h1"]["record"]["quests_failed"], 1)
        self.assertEqual(e["status"], "failed" if how == "orphan" else "done")
        game.reopen_failed(world, guild, DAY, 0)
        self.assertEqual(e["status"], "open" if how == "orphan" else "done")
        game.refresh_guild(world, guild, DAY, None, 1)
        self.assertEqual(e["id"] in {x["id"] for x in board_of(guild, "elite")}, how == "orphan")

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
    """負けたら依頼は失敗で、次の張り出しではがす（#842）。その行動で町に戻る。倒れたら力尽き、倒れなければ生命はそのまま（#726 も同じ）。"""
    for hp, deaths in ((0, 1), (12, 0)):
      with self.subTest(hp=hp):
        battle = {"win": False, "time": 120.0, "timeout": False, "hp": {"h1": hp}}
        _, states, guild = self.play_party(battle)
        rec = states["h1"]["record"]
        self.assertEqual((rec["deaths"], rec["quests_failed"], rec["elites_won"]), (deaths, 1, 0))
        self.assertIsNone(states["h1"]["quest"])
        (e,) = board_of(guild, "elite")
        self.assertEqual(e["status"], "done")
        if not deaths:
          self.assertTrue(
            any(f"{WORLD['places'][PARTY_TOWN]['name']}に戻った" in x for x in states["h1"]["last"]["events"])
          )

  def test_old_party_loses(self):
    """前の形式の組（#726 より前）が負けたとき: 倒れた人は力尽き、倒れなかった人は生命のまま退く。"""
    battle = {"win": False, "time": 120.0, "timeout": False, "hp": {"h1": 0, "h2": 12}}
    _, states, guild = self.play_party(battle, ("h1", "h2"), old=True)
    self.assertEqual(states["h1"]["record"]["deaths"], 1)  # 倒れたもののふは力尽きる
    self.assertEqual(states["h2"]["record"]["deaths"], 0)
    self.assertEqual(states["h2"]["record"]["quests_failed"], 1)
    self.assertTrue(any("生きて退いた（生命 12/" in e for e in states["h2"]["last"]["events"]))  # 生命はそのまま
    for s in states.values():
      self.assertEqual(s["record"]["elites_won"], 0)
      self.assertIsNone(s["quest"])
    (e,) = board_of(guild, "elite")
    self.assertEqual(e["status"], "done")  # 受付中に戻らない（#842）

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

  def test_inbox_goes_to_the_journal(self):
    state = hero()
    state["inbox"] = ["お知らせ"]
    game.advance(WORLD, state, DAY, 1)
    self.assertEqual(state["last"]["events"][0], "お知らせ")
    self.assertNotIn("inbox", state)

  def test_many_heroes_many_days(self):
    """10 人で 8 日（96 行動。1 日 3 行動のころの 30 日ほど。#618）進めても壊れず、物の怪を倒し、スキルを学ぶ。"""
    states = {f"h{i}": hero(f"h{i}") for i in range(10)}
    guild = game.new_guild()
    for k in range(8):
      d = DAY + timedelta(days=k)
      order = list(states)
      random.Random(k).shuffle(order)
      game.auction_for_slot(WORLD, guild, d, states, order)
      for hid in order:
        self.assertTrue(game.advance(WORLD, states[hid], d, None, guild))
        # 出来事は 1 つずつ 1 行（改行を含むと、日誌や概要の行が崩れる。#618）
        self.assertFalse([e for e in states[hid]["last"]["events"] if "\n" in e])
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


class PartyStepsTest(unittest.TestCase):
  """主の行きは、霊場への山道の道のりで決まる（#686）。大物は season.json の値のまま。"""

  def test_boss_steps_follow_the_trail(self):
    for foe in WORLD["bosses"].values():
      road = next(t["distance"] for t in WORLD["trails"] if {t["from"], t["to"]} == {foe["town"], foe["dungeon"]})
      self.assertEqual(game.party_steps(WORLD, "boss", foe), [["go", road], ["fight", 1]])
      self.assertEqual(game.party_entry(WORLD, "boss", foe, DAY)["cost"], road + 1)

  def test_longer_trail_means_longer_trip(self):
    world = copy.deepcopy(WORLD)
    foe = next(iter(world["bosses"].values()))
    trail = next(t for t in world["trails"] if {t["from"], t["to"]} == {foe["town"], foe["dungeon"]})
    trail["distance"] = 7
    self.assertEqual(game.party_steps(world, "boss", foe), [["go", 7], ["fight", 1]])

  def test_elite_steps_stay_as_written(self):
    foe = next(iter(WORLD["elites"].values()))
    self.assertEqual(game.party_steps(WORLD, "elite", foe), WORLD["season"]["combat"]["party"]["elite"]["steps"])


class GoalTravelTest(unittest.TestCase):
  """旅の行き先と、町にいる長さ。気質（#559）と役割（#680）はやめた。"""

  def test_old_state_drops_the_temper(self):
    old = {**hero("h3"), "temper": "local", "temper_dealt": True}
    with tempfile.TemporaryDirectory() as d:
      path = Path(d) / "h3.json"
      path.write_text(json.dumps(old), encoding="utf-8")
      state = game.load_state(WORLD, path, "h3")
    self.assertNotIn("temper", state)
    self.assertNotIn("temper_dealt", state)
    self.assertNotIn("temper", game.new_state(WORLD, "h3"))

  def test_stay_periods_are_the_same_for_everyone(self):
    n = WORLD["season"]["stay_periods"]
    for hid in ("h1", "h2", "h3"):
      s = hero(hid)
      s.update(stay={"town": s["place"], "since": DAY.isoformat()})  # 町にいる長さは張り出しの回で数える（#612）
      self.assertFalse(game.stay_over(WORLD, s, *at(n - 1)))
      self.assertTrue(game.stay_over(WORLD, s, *at(n)))

  def test_patrol_goes_to_a_neighbor(self):
    s = hero()
    s["tactics"] = ["rally", "hex", "bind", "aegis", "barrier", "nectar"]
    places = {game.patrol(WORLD, s, random.Random(i))["place"] for i in range(40)}
    self.assertEqual(places, set(WORLD["neighbors"][s["place"]]))  # 目指す町がなければ、となりの町のどれか

  def test_patrol_heads_for_the_goal_towns(self):
    """目指す町（goal_towns）の外にいれば、目指す町にいちばん近づくとなりの町へ向かう。中にいれば、となりのどれか（#683）。"""
    s = hero(goals=["rally", "hex"])
    s["tactics"] = ["rally", "nectar"]  # 残りは呪縛（駿府）
    s["place"] = "kiyosu"
    dist = WORLD["dist"]
    for i in range(20):
      to = game.patrol(WORLD, s, random.Random(i))["place"]
      self.assertEqual(dist[to]["sumpu"], min(dist[o]["sumpu"] for o in WORLD["neighbors"]["kiyosu"]))
    s["place"] = "sumpu"
    places = {game.patrol(WORLD, s, random.Random(i))["place"] for i in range(40)}
    self.assertEqual(places, set(WORLD["neighbors"]["sumpu"]))

  def test_empty_board_sends_everyone_on_a_trip(self):
    s = hero()
    guild = game.new_guild()
    game.refresh_guild(WORLD, guild, DAY)
    for e in guild["towns"][s["place"]]:
      e["status"] = "held"
    day_of(s, guild=guild).take_quest(s["place"])
    self.assertEqual(s["quest"]["type"], "patrol")

  def board(self, **opens) -> dict:
    """受付中のふつうの依頼を、町ごとに opens の数だけにした高札（ほかの町は、みな受注中）。"""
    guild = game.new_guild()
    game.refresh_guild(WORLD, guild, DAY)
    for town, entries in guild["towns"].items():
      guild["towns"][town] = usual = [e for e in entries if e.get("type") not in game.PARTY_TYPES]
      for i, e in enumerate(usual):
        e["status"] = "open" if i < opens.get(town, 0) else "held"
    return guild

  def test_trip_goes_where_quests_are_left(self):
    """依頼がなければ、となりの町のうち、依頼の余りがいちばん多い町へ向かう。続けて出る人の分も引く（#806）。"""
    # 甲府のとなりは江戸・長野・駿府。目指す町（駿府の呪縛）より、余りの多い町を選ぶ
    states = {h: hero(h, place="kofu", goals=["hex"]) for h in ("h1", "h2", "h3")}
    guild = self.board(nagano=3, edo=1)
    game.auction_for_slot(WORLD, guild, DAY, states, list(states))
    trips = guild["auction"]["trips"]
    self.assertEqual((trips["h1"], trips["h2"]), ("nagano", "nagano"))  # 余りは 3 → 2 → 1
    self.assertIn(trips["h3"], ("nagano", "edo"))  # どちらも余りは 1
    for s in states.values():
      day_of(s, guild=guild).take_quest("kofu")
      self.assertEqual((s["quest"]["type"], s["quest"]["place"]), ("patrol", trips[s["id"]]))

  def test_trip_counts_people_there_and_on_the_way(self):
    """その町にいる人・向かっている人の数を、依頼の余りから引く（#806）。"""
    guild = self.board(nagano=2, edo=2)
    there = hero("h2", place="nagano")
    coming = hero("h3", place="edo")
    coming["quest"] = game.patrol(WORLD, hero("h3", place="kofu"), random.Random(0), "nagano")
    states = {"h1": hero("h1", place="kofu"), "h2": there, "h3": coming}
    spare = game.spare_quests(WORLD, guild, states, {})
    self.assertEqual((spare["nagano"], spare["edo"], spare["kofu"]), (0, 2, -1))
    self.assertEqual(game.trip_town(WORLD, states["h1"], spare, random.Random(0)), "edo")

  def test_trip_breaks_ties_by_the_goal_and_yields_to_ready_towns(self):
    s = hero(place="kofu", goals=["hex"])
    flat_spare = dict.fromkeys(WORLD["towns"], 0)
    self.assertEqual({game.trip_town(WORLD, s, flat_spare, random.Random(i)) for i in range(20)}, {"sumpu"})
    with mock.patch.object(game, "ready_towns", return_value=["edo"]):
      self.assertIsNone(game.trip_town(WORLD, s, flat_spare | {"nagano": 5}, random.Random(0)))

  def test_failed_quest_is_open_again_at_the_next_action(self):
    """失敗した依頼は、張り出しを待たず、次の行動の糶で受けられる。達成した依頼の枠は、次の張り出しまで変わらない（#806）。"""
    guild = self.board()
    failed, done = guild["towns"]["kofu"][:2]
    failed.update(status="failed", holder="h9", progress=1)
    done.update(status="done", holder="h8")
    before = [e["id"] for e in guild["towns"]["kofu"]]
    states = {"h1": hero("h1", place="kofu", last_date=DAY.isoformat(), slots=1)}
    game.auction_for_slot(WORLD, guild, DAY, states, ["h1"], 1)
    self.assertEqual([e["id"] for e in guild["towns"]["kofu"]], before)
    self.assertEqual(
      (failed["status"], failed["holder"], failed["returned"], failed["progress"]), ("open", None, True, 0)
    )
    self.assertEqual(done["status"], "done")
    self.assertEqual(guild["auction"]["won"], {"h1": failed["id"]})

  def test_failed_boss_does_not_come_back_after_its_last_posting(self):
    guild = game.new_guild()
    guild["areas"] = {"bando": {"elites": WORLD["season"]["combat"]["party"]["boss"]["wake_after"]}}
    game.refresh_guild(WORLD, guild, DAY)
    (boss,) = board_of(guild, "boss")
    n = WORLD["season"]["combat"]["party"]["boss"]["open_days"]
    for k, status in ((n - 1, "open"), (n, "failed")):
      boss.update(status="failed", holder=["h1"])
      game.reopen_failed(WORLD, guild, *at(k))
      self.assertEqual(boss["status"], status)

  def test_failed_quest_on_a_newer_board_is_left_alone(self):
    """遅れているもののふがさかのぼって進めるとき、先の回の高札の失敗は戻さない。"""
    guild = self.board()
    guild["towns"]["kofu"][0].update(status="failed", holder="h9")
    game.reopen_failed(WORLD, guild, DAY - timedelta(days=1), 0)
    self.assertEqual(guild["towns"]["kofu"][0]["status"], "failed")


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
    strong["skills"] = [flat(stat, 1000) for stat in ("might", "vit", "guard", "sight")]
    weak = hero("h2", stats={k: 50 for k in B.STATS})
    self.assertEqual(game.duel(WORLD, strong, weak, random.Random(0)), (WORLD["season"]["combat"]["duel_bouts"], 0))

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
      self.assertIn(f"総当たりの番付: {d['rank']} 位", s["last"]["events"][-1])
      self.assertIn("総当たりの番付", s["journal"][0]["text"])
    self.assertEqual(rows, game.duel_ranking(WORLD, copy.deepcopy(states), DAY))  # 日付で決まる

  def test_ranking_adds_up_the_record(self):
    """総当たりの勝敗を、成績の通算（duel_wins・duel_losses）に毎日足す。同じ日をもう一度しても二重にならない（#597）。"""
    states = [hero(f"h{i}") for i in range(4)]
    bouts = WORLD["season"]["combat"]["duel_bouts"]
    game.duel_ranking(WORLD, states, DAY)
    for s in states:
      self.assertEqual((s["record"]["duel_wins"], s["record"]["duel_losses"]), (s["duel"]["wins"], s["duel"]["losses"]))
    totals = [(s["record"]["duel_wins"], s["record"]["duel_losses"]) for s in states]
    game.duel_ranking(WORLD, states, DAY)
    self.assertEqual(totals, [(s["record"]["duel_wins"], s["record"]["duel_losses"]) for s in states])
    game.duel_ranking(WORLD, states, DAY + timedelta(days=1))
    self.assertTrue(all(s["record"]["duel_wins"] + s["record"]["duel_losses"] == 2 * 3 * bouts for s in states))

  def test_one_hero_has_no_ranking(self):
    s = hero()
    self.assertEqual(game.duel_ranking(WORLD, [s], DAY), [])
    self.assertIsNone(s["duel"])


@unittest.skipUnless(os.environ.get("CRYEPIS_SLOW_TESTS"), "遅いテスト。CRYEPIS_SLOW_TESTS=1 で動かす")
class BalanceTest(unittest.TestCase):
  """強さの調整そのもの（本番の回数だけ戦わせて、選ばれるものを見る）。戦法や係数を変えたら変わるので、ふだんの CI では
  動かさない。選ぶ手順は TacticTest.test_goals_are_chosen_by_training が確かめる（#875）。"""

  def test_goals_really_fit_the_hero(self):
    """残影（見切）は、見切の高い人の目標になり、見切のない人の目標にはならない（#776）。"""
    quick = hero(stats=dict.fromkeys(B.STATS, 35) | {"sight": 155})
    slow = hero(stats=dict.fromkeys(B.STATS, 57) | {"sight": 1})
    self.assertIn("afterimage", game.choose_goals(WORLD, quick))
    self.assertNotIn("afterimage", game.choose_goals(WORLD, slow))


if __name__ == "__main__":
  unittest.main()
