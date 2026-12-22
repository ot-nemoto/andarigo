"""もののふの文章と表示の部品（scripts/view.py）のテスト。状態は直接作るか、ゲームを少しだけ回して作る。"""

import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import battle  # noqa: E402
import game  # noqa: E402
import view  # noqa: E402
import world as W  # noqa: E402

WORLD = W.load_world()
DAY = date(2026, 12, 1)


def play(days, hero_id="h1"):
  state = game.new_state(WORLD, hero_id)
  for i in range(days):
    game.advance(WORLD, state, DAY + timedelta(days=i))
  return state


def full_state():
  """いろいろ持っているもののふ: 特性も戦法（〔禁呪〕を含む）も枠がいっぱいで、配達の依頼を受けて道の途中、番付があり、
  その日の出来事がいくつもある（ゲームは回さずに作る。#618）。"""
  state = game.new_state(WORLD, "h9", "い" * 8)
  size = game.skill_size(WORLD)
  state["skills"] = [
    {"stat": stat, "kind": ("flat", "rate")[i % 2], "value": 20} for i, stat in enumerate(battle.STATS[:size])
  ]
  table = game.tactics(WORLD)
  forbidden = next(t for t in table if game.tactic_label(WORLD, t) == game.FORBIDDEN)
  usual = next(t for t in table if game.tactic_label(WORLD, t) != game.FORBIDDEN)
  state["tactics"] = [usual, forbidden]
  state["slain"] = {table[t]["foe"]: 1 for t in state["tactics"]}  # 覚えた戦法の元の相手だけ: 枠もいっぱい
  state["blessings"] = ["bando", "pacific"]  # 加護の枠もいっぱい（#660）
  t = next(x for x in WORLD["quests"] if x["type"] == "deliver")
  state["quest"] = game.make_quest(WORLD, t, "edo", game.random.Random(0))
  state["place"] = "edo"
  state["road"] = {"to": next(b if a == "edo" else a for a, b in WORLD["roads"] if "edo" in (a, b)), "left": 1}
  state.update(
    day=90, last_date="2026-12-01", duel={"date": "2026-12-01", "rank": 3, "wins": 20, "losses": 9, "of": 30}
  )
  state["last"] = {
    "date": "2026-12-01",
    "actions": 12,
    "events": ["口入れ屋で依頼を受けた", "物の怪を倒した", "依頼を達成した", "特性に付けた", "旅籠で休んだ"],
  }
  return state


class DisplayTest(unittest.TestCase):
  def test_text_starts_with_five_summary_lines(self):
    """概要の 5 行は、もののふの状態によらず同じ形（状態は直接作る。ゲームは回さない。#618）。"""
    states = [game.new_state(WORLD, "h1", "あ" * 8), full_state()]
    for state in states:
      lines = view.build_text(WORLD, state).splitlines()
      self.assertEqual(lines[5], "")  # 概要の 5 行のあとに詳細が続く
      self.assertTrue(lines[0].startswith("⚔️ "))
      self.assertTrue(lines[1].startswith("📍 "))
      self.assertTrue(lines[3].startswith("特性: "))
      self.assertIn("  戦法: ", lines[3])
      self.assertIn("  加護: ", lines[3])
      self.assertTrue(lines[4].startswith("今日: "))
    full = view.build_text(WORLD, states[1]).splitlines()
    self.assertIn("→", full[1])  # 道の途中で
    self.assertIn("へ配達", full[1])  # 依頼を受けている
    self.assertIn(f"（{game.skill_size(WORLD)}/{game.skill_size(WORLD)}）", full[3])  # 特性の枠がいっぱい
    self.assertIn("（戦法 1/4・禁呪 1/2）", full[3])  # 戦法と禁呪の枠は別（#703）
    self.assertIn(f"〔{game.FORBIDDEN}〕", full[3])
    self.assertIn("加護: 坂東・大海（2/2）", full[3])
    self.assertIn(
      "坂東の加護〔剛撃〕、大海の加護〔受け流し〕", view.build_text(WORLD, states[1])
    )  # 詳細には名も出す（#684）

  def test_location_shows_each_quest_and_its_step(self):
    """居場所の行に、依頼の種類と段取りを出す（状態は直接作る。#618）。"""
    state = game.new_state(WORLD, "h1", "アリス")
    state["place"] = "edo"
    elite, boss = next(iter(WORLD["elites"])), next(iter(WORLD["bosses"]))
    hunt = next(x for x in WORLD["quests"] if x["type"] == "hunt")
    hunt = game.make_quest(WORLD, hunt, "edo", game.random.Random(0))
    monster = WORLD["monsters"][hunt["monster"]]["name"]
    cases = [
      ({**hunt, "steps": [["go", 1]]}, f"{monster} 0/{hunt['count']}（狩り場へ）"),
      ({**hunt, "steps": [["hunt", 1]]}, f"{monster} 0/{hunt['count']}"),
      ({**hunt, "steps": [["back", 1]], "progress": hunt["count"]}, "（帰り道）（報告へ）"),  # #732 より前に倒した討伐
      (
        {"type": "patrol", "place": "odawara", "report": None, "progress": 0, "count": 1},
        f"{WORLD['places']['odawara']['name']}へ旅",
      ),
    ]
    for kind, foe in (("elite", elite), ("boss", boss)):
      name = WORLD["elites" if kind == "elite" else "bosses"][foe]["name"]
      quest = {"type": kind, "foe": foe, "report": "edo", "progress": 0, "count": 1}
      for step, phase in (("go", "（向かう）"), ("fight", ""), ("back", "（帰り道）")):
        cases.append(({**quest, "steps": [[step, 1]]}, f"🎯 {name}討伐{phase}"))
    for quest, text in cases:
      state["quest"] = quest
      line = view.location(WORLD, state)
      self.assertIn(text, line, quest)
      self.assertNotIn("\n", line)
    # 倒した時点で達成になった討伐は、帰るだけ（報告はしない。#732）
    state["quest"] = {**hunt, "steps": [["back", 1]], "progress": hunt["count"], "credited": True}
    self.assertTrue(view.location(WORLD, state).endswith("（帰り道）"))

  def test_detail_shows_the_current_quest(self):
    state = play(1)
    t = next(x for x in WORLD["quests"] if x["type"] == "hunt")
    q = game.make_quest(WORLD, t, "edo", game.random.Random(0))
    state["quest"] = q
    text = view.build_text(WORLD, state)
    self.assertIn("── 受けている依頼 ──", text)
    self.assertIn(q["text"], text)
    self.assertIn(f"報酬 {q['reward']['gold']}文", text)
    state["hero"]["gold"] = 35
    self.assertIn("お金: 35文", view.build_text(WORLD, state))

  def test_card_before_the_journey(self):
    state = game.new_state(WORLD, "h1", "アリス")
    lines = view.build_text(WORLD, state).splitlines()
    self.assertEqual(lines[0], "⚔️ アリス  0日目  番付 —")
    self.assertIn("旅立とうとしている", lines[4])

  def test_ranked_shares_rank_on_ties(self):
    rows = [({"name": n}, {"v": v}) for n, v in (("a", 5), ("b", 7), ("c", 5), ("d", 1))]
    self.assertEqual(
      [(r, h["name"]) for r, h, _ in view.ranked(rows, lambda s: s["v"])], [(1, "b"), (2, "a"), (2, "c"), (4, "d")]
    )

  def test_detail_lists_stats_skills_and_record(self):
    state = play(3)
    state["skills"] = [{"stat": "might", "kind": "flat", "value": 10}]
    state["duel"] = {"date": "2026-12-03", "rank": 2, "wins": 5, "losses": 3, "of": 5}
    state["best_rank"] = 1
    text = view.build_text(WORLD, state)
    self.assertIn("── 特性 ──\n武力 +10（1/4）", text)
    self.assertIn(f"武力 {state['stats']['might'] + 10}（もと {state['stats']['might']}）", text)
    self.assertIn("番付 2/5 位（5 勝 3 敗）", text.splitlines()[0])
    self.assertIn("最高の番付 1 位", text)
    self.assertIn("特性: 武力 +10（1/4）  戦法: なし（戦法 0/4・禁呪 0/2）", text.splitlines()[3])
    state["tactics"] = ["wall"]
    state["slain"]["rock_golem"] = 1
    text = view.build_text(WORLD, state)
    self.assertIn("戦法: 鉄壁（戦法 1/4・禁呪 0/2）", text.splitlines()[3])
    state["tactics"] = ["wall", "barrier"]
    state["slain"]["den_lord"] = 1
    self.assertIn(
      "戦法: 鉄壁・結界〔禁呪〕（戦法 1/4・禁呪 1/2）", view.build_text(WORLD, state).splitlines()[3]
    )  # #582

  def test_highlights_prefer_important_events(self):
    events = ["小鬼を倒した", "江戸の道場で〔武力 +5〕を学んだ（-500文）。特性に付けた（1/4）", "依頼達成！x", "景色"]
    self.assertEqual(view.highlights(events), [events[1], "依頼達成！x"])
    self.assertEqual(
      view.highlights(["a", "力尽きた…", "総当たりの番付: 1 位（4 勝 0 敗）"]),
      ["力尽きた…", "総当たりの番付: 1 位（4 勝 0 敗）"],
    )
    gomado = "甲府の護摩堂で、酒呑童子の禁呪〔結界〕を授かった（…）"  # 禁呪も目立たせる（#665）
    self.assertEqual(view.highlights(["小鬼を倒した", gomado, "景色"], 1), [gomado])
    shinanjo = "江戸の指南所で、海坊主の戦法〔不屈〕を覚えた（…）"  # 戦法は特性より目立たせる（#671）
    self.assertEqual(view.highlights([events[1], shinanjo, gomado], 2), [shinanjo, gomado])
    self.assertEqual(view.highlights([events[1], shinanjo], 1), [shinanjo])
    self.assertEqual(view.highlights([shinanjo, gomado], 1), [gomado])  # 禁呪は戦法より目立たせる

  def test_long_names(self):
    # 表示幅 32 の名前でも、もののふの文章は詰めないので、名前も型・日も全部出る
    name = "あいうえおかきくけこさしすせそた"
    state = game.new_state(WORLD, "h1", name)
    game.advance(WORLD, state, DAY)
    head = view.build_text(WORLD, state).splitlines()[0]
    self.assertEqual(head, f"⚔️ {name}  1日目  番付 —")

  def test_slain_text_shows_only_elites_and_bosses(self):
    elite, boss = next(iter(WORLD["elites"])), next(iter(WORLD["bosses"]))
    mon = next(iter(WORLD["monsters"]))
    state = {"slain": {mon: 5, elite: 2, boss: 1}}  # 物の怪も数えるが、「討った大物・主」には出さない（#556）
    text = view.slain_text(WORLD, state)
    self.assertEqual(text, f"{WORLD['bosses'][boss]['name']}、{WORLD['elites'][elite]['name']}×2")
    self.assertEqual(view.slain_text(WORLD, {"slain": {mon: 3}}), "")

  def test_slain_breakdown_counts_by_type_and_place(self):
    """討伐の内訳（#570）: 型ごと（全部の型。0 も出す）と、地方・海域ごと（討ったところだけ、map.json の並び）。
    大物・主もその型と地方に数え、今の世界にいないものは数えない。"""
    sea = next(m for m in WORLD["monsters"].values() if m.get("sea"))
    land = next(m for m in WORLD["monsters"].values() if m.get("area") and m["type"] != sea["type"])
    elite = next(iter(WORLD["elites"].values()))
    state = {"slain": {sea["id"]: 3, land["id"]: 2, elite["id"]: 1, "gone": 9}}
    by_type, by_place = view.slain_breakdown(WORLD, state)
    self.assertEqual([t for t, _ in by_type], list(WORLD["season"]["types"]))
    want = {t: 0 for t in WORLD["season"]["types"]}
    for m, n in ((sea, 3), (land, 2), (elite, 1)):
      want[m["type"]] += n
    self.assertEqual(dict(by_type), want)
    places = {sea["sea"]: 3}
    for m, n in ((land, 2), (elite, 1)):
      places[m["area"]] = places.get(m["area"], 0) + n
    order = [*WORLD["areas"], *WORLD["seas"]]
    self.assertEqual(by_place, sorted(places.items(), key=lambda p: order.index(p[0])))


if __name__ == "__main__":
  unittest.main()
