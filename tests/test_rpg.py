import collections
import copy
import json
import sys
import tempfile
import unittest
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import battle  # noqa: E402
import common  # noqa: E402
import game  # noqa: E402
import rpg  # noqa: E402
import store  # noqa: E402
import view  # noqa: E402
import website  # noqa: E402

WORLD = rpg.load_world()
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


def load(hero_id):
  return game.load_state(WORLD, store.hero_state_path(hero_id))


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
      self.assertTrue(lines[4].startswith("今日: "))
    full = view.build_text(WORLD, states[1]).splitlines()
    self.assertIn("→", full[1])  # 道の途中で
    self.assertIn("へ配達", full[1])  # 依頼を受けている
    self.assertIn(f"（{game.skill_size(WORLD)}/{game.skill_size(WORLD)}）", full[3])  # 特性の枠がいっぱい
    self.assertIn("（2/2 枠）", full[3])  # 戦法の枠もいっぱい
    self.assertIn(f"〔{game.FORBIDDEN}〕", full[3])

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
      ({**hunt, "steps": [["back", 1]], "progress": hunt["count"]}, "（帰り道）（報告へ）"),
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
    self.assertIn("特性: 武力 +10（1/4）  戦法: なし（0/0 枠）", text.splitlines()[3])
    state["tactics"] = ["wall"]
    state["slain"]["rock_golem"] = 1
    text = view.build_text(WORLD, state)
    self.assertIn("戦法: 鉄壁（1/1 枠）", text.splitlines()[3])
    state["tactics"] = ["wall", "barrier"]
    state["slain"]["den_lord"] = 1
    self.assertIn("戦法: 鉄壁・結界〔禁呪〕（2/2 枠）", view.build_text(WORLD, state).splitlines()[3])  # #582

  def test_highlights_prefer_important_events(self):
    events = ["小鬼を倒した", "江戸の道場で〔武力 +5〕を学んだ（-500文）。特性に付けた（1/4）", "依頼達成！x", "景色"]
    self.assertEqual(view.highlights(events), [events[1], "依頼達成！x"])
    self.assertEqual(
      view.highlights(["a", "力尽きた…", "総当たりの番付: 1 位（4 勝 0 敗）"]),
      ["力尽きた…", "総当たりの番付: 1 位（4 勝 0 敗）"],
    )

  def test_pending_days(self):
    full = WORLD["season"]["actions_per_day"]
    state = game.new_state(WORLD)
    self.assertEqual(rpg.pending_days(WORLD, state, DAY), {DAY: full})
    self.assertEqual(rpg.pending_days(WORLD, state, DAY, 4), {DAY: 4})
    self.assertEqual(rpg.pending_days(WORLD, state, DAY, 0), {})
    state.update(last_date=(DAY - timedelta(days=3)).isoformat(), slots=full)
    self.assertEqual(
      rpg.pending_days(WORLD, state, DAY, 4),
      {DAY - timedelta(days=2): full, DAY - timedelta(days=1): full, DAY: 4},
    )
    state["slots"] = 5  # 3 日前の行動が残っている
    self.assertEqual(len(rpg.pending_days(WORLD, state, DAY)), 4)
    state["last_date"] = (DAY - timedelta(days=30)).isoformat()
    self.assertEqual(len(rpg.pending_days(WORLD, state, DAY)), rpg.CATCH_UP_DAYS)
    state.update(last_date=DAY.isoformat(), slots=4)
    self.assertEqual(rpg.pending_days(WORLD, state, DAY, 4), {})
    self.assertEqual(rpg.pending_days(WORLD, state, DAY, 5), {DAY: 5})

  def test_slots_follow_the_clock(self):
    """行動は 7 時から 2 時間ごと（1 日 12 回）。糶は 6・12・18・0 時（#611）。"""
    hours = lambda h: (h - rpg.DAY_START_HOUR) % 24  # noqa: E731
    self.assertEqual(
      [rpg.due_slots(WORLD, hours(h)) for h in (6, 7, 8, 9, 11, 13, 23, 1, 3, 5)], [0, 1, 1, 2, 3, 4, 9, 10, 11, 12]
    )
    self.assertEqual([rpg.posting_at(WORLD, hours(h)) for h in (6, 12, 18, 0)], [0, 1, 2, 3])
    self.assertEqual(game.postings_per_day(WORLD), 4)


def row(n, name, title=""):
  """名簿の 1 行。"""
  return {"id": f"h{n}", "name": name, "title": title}


class HeroesTest(unittest.TestCase):
  """名簿・状態を一時ディレクトリに向けて、main を動かす。"""

  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.dir = Path(tmp.name)
    for module, target, value in (
      (store, "ROSTER_PATH", self.dir / "roster.json"),
      (store, "HERO_DIR", self.dir / "heroes"),
      (store, "GUILD_PATH", self.dir / "guild.json"),
      (store, "MEMBERS_PATH", self.dir / "members.json"),
    ):
      patcher = mock.patch.object(module, target, value)
      patcher.start()
      self.addCleanup(patcher.stop)

  def run_main(self, argv, env=None):
    """rpg.main を動かす。world/ は毎回読み直さず、読み込み済みの WORLD の複製を渡す（読み込みと検証は test_world）。"""
    with (
      mock.patch.object(rpg, "load_world", lambda: copy.deepcopy(WORLD)),
      mock.patch.object(sys, "argv", ["rpg.py", *argv]),
      mock.patch.dict("os.environ", env or {}, clear=True),
      mock.patch("sys.stdout"),
    ):
      return rpg.main()

  def new_game(self, name, **kw):
    """名簿にもののふを足す（状態は次の毎日の実行で作られる）。"""
    rows = json.loads(store.ROSTER_PATH.read_text(encoding="utf-8"))["heroes"] if store.ROSTER_PATH.exists() else []
    rows.append(row(len(rows) + 1, name, **kw))
    self.write_roster(rows)

  def write_roster(self, rows):
    store.ROSTER_PATH.write_text(json.dumps({"heroes": rows}, ensure_ascii=False), encoding="utf-8")

  def daily(self, day="2026-12-01"):
    return self.run_main(["--date", day])

  def test_long_names(self):
    # 表示幅 32 の名前でも、もののふの文章は詰めないので、名前も型・日も全部出る
    name = "あいうえおかきくけこさしすせそた"
    world = WORLD
    state = game.new_state(world, "h1", name)
    game.advance(world, state, DAY)
    head = view.build_text(world, state).splitlines()[0]
    self.assertEqual(head, f"⚔️ {name}  1日目  番付 —")

  def test_daily_advances_the_roster(self):
    self.new_game("アリス", title="鉄壁の")
    self.new_game("ボブ")
    self.assertEqual(self.daily(), 0)
    self.assertEqual((load("h1")["day"], load("h2")["day"]), (1, 1))  # 名簿に書いたもののふは、最初の実行から進む

  def test_daily_ends_with_the_round_robin(self):
    for name in ("アリス", "ボブ", "キャロル"):
      self.new_game(name)
    self.daily("2026-12-01")
    duels = [load(f"h{i}")["duel"] for i in (1, 2, 3)]
    bouts = WORLD["season"]["combat"]["duel_bouts"]
    self.assertTrue(all(d["date"] == "2026-12-01" and d["of"] == 3 for d in duels))
    self.assertEqual(sum(d["wins"] for d in duels), 3 * bouts)
    self.assertIn("総当たりの番付", load("h1")["journal"][0]["text"])

  def test_daily_deals_tempers_evenly(self):
    """気質は、名簿のもののふの間でそろえて配り、一度配ったら変えない（#564）。"""
    for i in range(8):
      self.new_game(f"者{i}")
    self.daily("2026-12-01")
    tempers = {f"h{i}": load(f"h{i}")["temper"] for i in range(1, 9)}
    self.assertEqual(sorted(collections.Counter(tempers.values()).values()), [2, 2, 2, 2])
    self.assertTrue(all(load(f"h{i}")["temper_dealt"] for i in range(1, 9)))
    self.new_game("新入り")
    self.daily("2026-12-02")
    self.assertEqual({f"h{i}": load(f"h{i}")["temper"] for i in range(1, 9)}, tempers)  # 配った気質は変わらない
    self.assertTrue(load("h9")["temper_dealt"])

  def test_heroes_added_to_the_roster_join_on_the_next_daily(self):
    self.new_game("アリス")
    self.daily("2026-12-01")
    self.new_game("ボブ")
    self.assertFalse(store.hero_state_path("h2").exists())  # 名簿に足しただけでは、まだ状態はない
    self.assertEqual([h["id"] for h, _ in store.current_entries(WORLD)], ["h1"])  # サイトにも、まだ出ない
    self.daily("2026-12-02")
    self.assertEqual((load("h1")["day"], load("h2")["day"]), (2, 1))  # 加わった日から進む
    self.assertEqual(load("h2")["stats"], game.random_stats(WORLD, "h2"))  # 能力はもののふの ID で決まる

  def test_roster_changes_rename_and_retrain_heroes(self):
    self.new_game("アリス")
    self.new_game("ボブ")
    self.daily("2026-12-01")
    state = load("h2")
    state["journal"][0]["text"] = "アリス・ボブで大物に挑んだ"
    state["last"]["events"] = ["アリス・ボブで大物に挑んだ"]
    game.save_state(state, store.hero_state_path("h2"))
    self.write_roster([row(1, "千代", "大槌の"), row(2, "権六")])
    entries = dict((h["id"], s) for h, s in store.current_entries(WORLD))  # サイトの書き出しでも、すぐに名簿のとおり
    self.assertEqual(entries["h2"]["journal"][0]["text"], "千代・権六で大物に挑んだ")
    self.assertEqual(entries["h1"]["name"], "千代")
    self.daily("2026-12-02")
    alice, bob = load("h1"), load("h2")
    self.assertEqual(alice["name"], "千代")
    self.assertIn("千代・権六で大物に挑んだ", [e["text"] for e in bob["journal"]])
    self.assertNotIn("アリス", json.dumps(bob, ensure_ascii=False))

  def test_missing_state_file_is_an_error_not_a_reset(self):
    self.new_game("アリス")
    self.new_game("ボブ")
    self.daily("2026-12-01")
    store.hero_state_path("h1").unlink()  # 加わったもののふの状態が消えた（取得やマージの不具合）
    with mock.patch.object(common, "warn") as warn:
      self.assertEqual(self.daily("2026-12-02"), 1)
    warn.assert_called_once()
    self.assertIn("h1.json がありません", warn.call_args.args[0])
    self.assertFalse(store.hero_state_path("h1").exists())  # Lv1 から作り直さない
    self.assertEqual(load("h2")["day"], 2)

  def test_heroes_before_the_roster_count_as_joined(self):
    # #328 より前の状態（members.json がない）は、状態のファイルがあるもののふを、加わったものとして扱う
    store.HERO_DIR.mkdir(parents=True)
    old = game.new_state(WORLD, "h1", "GOLD HILDR")
    old["journal"] = [
      {"date": "2026-11-30", "actions": 6, "text": "GOLD HILDR・ボブで鵺に挑んだ / GOLD HILDRの影を見た"}
    ]
    game.save_state(old, store.hero_state_path("h1"))
    self.new_game("千代")
    self.new_game("ボブ")
    self.daily("2026-12-01")
    self.assertEqual(
      json.loads(store.MEMBERS_PATH.read_text())["heroes"], {"h1": ["GOLD HILDR", "千代"], "h2": ["ボブ"]}
    )
    # 名前の区切り（行の頭・「・」・空白のあとから「・」「で」の前まで）だけを置き換える
    self.assertEqual(load("h1")["journal"][-1]["text"], "千代・ボブで鵺に挑んだ / GOLD HILDRの影を見た")

  def test_names_are_replaced_only_as_whole_names(self):
    members = {"h1": ["太郎", "千代"], "h2": ["太郎丸"]}
    rename = store.renamer(members, [row(1, "千代"), row(2, "太郎丸")])
    self.assertEqual(rename("太郎丸・太郎で鵺に挑んだ"), "太郎丸・千代で鵺に挑んだ")
    self.assertEqual(rename("太郎で浅草へ"), "千代で浅草へ")
    # 前の名前が、別のもののふの今の名前なら置き換えない（どちらか分からない）
    rename = store.renamer({"h1": ["権六", "千代"], "h2": ["権六"]}, [row(1, "千代"), row(2, "権六")])
    self.assertEqual(rename("権六・千代で鵺に挑んだ"), "権六・千代で鵺に挑んだ")

  def test_renames_reach_heroes_that_failed_on_the_day(self):
    self.new_game("アリス")
    self.new_game("ボブ")
    self.daily("2026-12-01")
    bob = load("h2")
    bob["journal"][0]["text"] = "アリス・ボブで鵺に挑んだ"
    game.save_state(bob, store.hero_state_path("h2"))
    self.write_roster([row(1, "千代"), row(2, "ボブ")])
    original = game.load_state

    def fail_bob(world, path, *args):
      if path.stem == "h2":
        raise SystemExit("読めない")
      return original(world, path, *args)

    with mock.patch.object(game, "load_state", side_effect=fail_bob), mock.patch.object(common, "warn"):
      self.assertEqual(self.daily("2026-12-02"), 1)  # アリスは千代になって保存され、ボブは保存されない
    self.assertEqual(load("h1")["name"], "千代")
    self.daily("2026-12-03")
    self.assertIn("千代・ボブで鵺に挑んだ", [e["text"] for e in load("h2")["journal"]])

  def test_a_broken_state_shape_fails_only_that_hero(self):
    self.new_game("アリス")
    self.new_game("ボブ")
    self.daily("2026-12-01")
    self.write_roster([row(1, "千代"), row(2, "ボブ")])
    alice = load("h1")
    alice["last"] = {"date": "2026-12-01"}  # events がない
    game.save_state(alice, store.hero_state_path("h1"))
    with mock.patch.object(common, "warn") as warn:
      self.assertEqual(self.daily("2026-12-02"), 1)
    warn.assert_called_once()
    self.assertEqual(load("h2")["day"], 2)

  def test_a_state_missing_from_the_roster_stops_the_daily(self):
    self.new_game("アリス")
    self.new_game("ボブ")
    self.daily("2026-12-01")
    self.write_roster([row(1, "アリス")])  # 引退はない。名簿から消すと止める
    with self.assertRaises(SystemExit) as e:
      self.daily("2026-12-02")
    self.assertIn("h2", str(e.exception))
    self.assertEqual(load("h1")["day"], 1)

  def test_daily_is_idempotent_and_catches_up(self):
    self.new_game("アリス")
    self.daily("2026-12-01")
    self.daily("2026-12-01")  # 同じ日は進まない
    self.assertEqual(load("h1")["day"], 1)
    self.daily("2026-12-04")  # 3 日空いた
    self.assertEqual(load("h1")["day"], 4)

  def test_one_failing_hero_does_not_stop_the_others(self):
    self.new_game("アリス")
    self.new_game("ボブ")
    store.HERO_DIR.mkdir(parents=True)
    store.hero_state_path("h1").write_text("{壊れた", encoding="utf-8")
    with mock.patch.object(common, "warn") as warn:
      self.assertEqual(self.daily(), 1)
    warn.assert_called_once()
    self.assertEqual(load("h2")["day"], 1)

  def test_a_hero_whose_state_cannot_be_saved_does_not_stop_the_others(self):
    self.new_game("アリス")
    self.new_game("ボブ")
    original = game.save_state

    def save(state, path):
      if state["id"] == "h1":
        raise OSError("ディスクがいっぱい")
      original(state, path)

    with mock.patch.object(game, "save_state", side_effect=save), mock.patch.object(common, "warn") as warn:
      self.assertEqual(self.daily(), 1)  # 失敗したもののふがいる
    warn.assert_called_once()
    self.assertIn("アリス", warn.call_args.args[0])
    self.assertIn("ディスクがいっぱい", warn.call_args.args[0])
    self.assertEqual(load("h2")["day"], 1)  # ボブは進んで、保存された
    self.assertEqual(load("h1")["day"], 0)  # アリスは進んでいない（次の実行でやり直す）

  def test_current_entries_skip_heroes_without_a_state_file(self):
    self.new_game("アリス")
    self.assertEqual(store.current_entries(WORLD), [])  # サイトの書き出しは、状態のないもののふを飛ばす

  def test_hero_that_failed_stays_on_the_heroes_page(self):
    self.new_game("アリス")
    self.new_game("ボブ")
    self.daily("2026-12-01")
    original = game.advance

    def fail_alice(world, state, *args):
      if state["id"] == "h1":
        raise RuntimeError("壊れた")
      return original(world, state, *args)

    with mock.patch.object(game, "advance", side_effect=fail_alice), mock.patch.object(common, "warn"):
      self.assertEqual(self.daily("2026-12-02"), 1)
    world = WORLD
    html = website.build_heroes(world, store.current_entries(world), date(2026, 12, 2))
    # 進められなかったもののふも、保存してある状態でもののふ一覧に載る。
    self.assertIn('<a href="heroes/h1.html">アリス</a>', html)
    self.assertIn('<a href="heroes/h2.html">ボブ</a>', html)

  def test_failed_heros_changes_to_the_guild_are_undone(self):
    guild = game.new_guild()
    state = game.new_state(WORLD, "h1", "アリス")

    def take_then_fail(world, st, day, actions, g):
      game.refresh_guild(world, g, day)
      next(e for es in g["towns"].values() for e in es).update(status="held", holder="h1")
      raise RuntimeError("壊れた")

    with mock.patch.object(game, "advance", side_effect=take_then_fail):
      errors = rpg.advance_heroes(
        WORLD, {"h1": ({"id": "h1"}, state, {date(2026, 12, 1): 12})}, date(2026, 12, 1), None, guild
      )
    self.assertIn("h1", errors)
    # 高札は、糶のために貼った張り出しの高札のまま（もののふが受けた変更は取り消す。#426）
    entries = [e for es in guild["towns"].values() for e in es]
    self.assertTrue(entries)
    self.assertTrue(all(e["status"] == "open" and e["holder"] is None for e in entries))
    self.assertEqual(guild["auction"]["date"], "2026-12-01")  # 糶の結果は日付つきで残す（#610）

  def test_heroes_still_move_when_the_auction_fails(self):
    world = WORLD
    state = game.new_state(world, "h1", "アリス")
    guild = game.new_guild()
    with (
      mock.patch.object(game, "auction_for_slot", side_effect=RuntimeError("壊れた")),
      mock.patch.object(common, "warn") as warn,
    ):
      errors = rpg.advance_heroes(
        world, {"h1": ({"id": "h1"}, state, {date(2026, 12, 1): 3})}, date(2026, 12, 1), None, guild
      )
    self.assertEqual(errors, {})
    self.assertEqual(state["day"], 1)  # 糶ができなくても、その日は早い者勝ちで進める
    self.assertFalse(any(t.endswith("-wait") for t in state["taken"]))  # 糶を待たずに受けた
    self.assertIn("の糶ができませんでした", warn.call_args.args[0])

  def batch(self, name, day="2026-12-01", hour=None):
    return self.run_main(["--date", day, "--batch", name, *(["--hour", str(hour)] if hour is not None else [])])

  def saved(self):
    """保存した状態（もののふごとの状態と高札。糶の結果は除く）。"""
    guild = json.loads(store.GUILD_PATH.read_text(encoding="utf-8"))
    guild.pop("auction", None)
    heroes = {p.name: json.loads(p.read_text(encoding="utf-8")) for p in sorted(store.HERO_DIR.glob("*.json"))}
    return heroes, guild

  # 1 日の実行（JST の時刻）。番付は、まとめたときと日誌の並びをそろえるため、最後にする
  SCHEDULE = [("board", 6), *[("act", h) for h in (7, 9, 11)], ("board", 12), *[("act", h) for h in (13, 15, 17)]]
  SCHEDULE += [("board", 18), *[("act", h) for h in (19, 21, 23)], ("board", 0), *[("act", h) for h in (1, 3, 5)]]

  def test_batches_give_the_same_result_as_all(self):
    """張り出し（6・12・18・0 時）・行動（2 時間ごと 1 行動。行動の前に糶）・番付と別々に動かしても、まとめて動かしたのと同じになる（#610〜#612）。"""
    for i in range(3):
      self.new_game(f"者{i}")
    days = [(DAY + timedelta(days=i)).isoformat() for i in range(2)]
    for day in days:
      self.assertEqual(self.daily(day), 0)
    together = self.saved()
    for path in [*store.HERO_DIR.glob("*.json"), store.GUILD_PATH, store.MEMBERS_PATH]:
      path.unlink()
    for day in days:
      for name, hour in [*self.SCHEDULE, ("duel", 5)]:
        self.assertEqual(self.batch(name, day, hour), 0, (name, hour))
    self.assertEqual(self.saved(), together)
    heroes = together[0].values()
    self.assertTrue(any(h["duel"]["date"] == days[-1] for h in heroes))
    self.assertTrue(all(h["slots"] == 12 and h["journal"][0]["actions"] == 12 for h in heroes))
    # 依頼は行動ごとの糶で受ける（1 日に 2 つ以上受けたもののふがいる。#611・#612）
    self.assertTrue(any(h["journal"][0]["text"].count("口入れ屋で依頼を受けた") >= 2 for h in heroes))

  def test_the_duel_at_two_goes_into_the_middle_of_the_journal(self):
    for i in range(3):
      self.new_game(f"者{i}")
    self.batch("act", "2026-12-01", 1)  # 1 時の行動まで（張り出し・行動のバッチを順に動かしたのと同じ）
    self.assertEqual(self.batch("duel", "2026-12-01", 2), 0)
    self.assertEqual(load("h1")["duel"]["date"], "2026-12-01")
    for hour in (3, 5):
      self.batch("act", "2026-12-01", hour)
    h1 = load("h1")
    self.assertEqual(h1["slots"], 12)
    self.assertIn("総当たりの番付", h1["journal"][0]["text"])

  def test_the_duel_batch_twice_on_a_day_ranks_once(self):
    for i in range(3):
      self.new_game(f"者{i}")
    self.batch("act", "2026-12-01", 1)  # 1 時の行動まで（張り出し・行動のバッチを順に動かしたのと同じ）
    self.assertEqual(self.batch("duel", "2026-12-01", 2), 0)
    before = load("h1")
    self.assertEqual(self.batch("duel", "2026-12-01", 2), 0)  # もう一度動いても決め直さない（#622）
    after = load("h1")
    self.assertEqual(after["journal"][0]["text"].count("総当たりの番付"), 1)
    self.assertEqual(after["duel"], before["duel"])
    self.assertEqual(after["record"]["duel_wins"], before["record"]["duel_wins"])

  def test_a_missed_duel_batch_is_ranked_by_the_next_batch(self):
    """番付のバッチが抜けた日は、次のバッチ（翌日の 6 時の張り出し）が、その日の番付を決める（#645）。"""
    for i in range(3):
      self.new_game(f"者{i}")
    self.batch("act", "2026-12-01", 5)  # 5 時の行動まで動かし、番付のバッチだけ動かさない
    self.assertIsNone(load("h1")["duel"])
    self.assertEqual(self.batch("board", "2026-12-02", 6), 0)
    h1 = load("h1")
    self.assertEqual(h1["duel"]["date"], "2026-12-01")
    self.assertEqual(h1["journal"][0]["date"], "2026-12-01")  # その日の行に足す
    self.assertEqual(h1["journal"][0]["text"].count("総当たりの番付"), 1)
    before = h1["record"]["duel_wins"]
    self.assertEqual(self.batch("act", "2026-12-02", 7), 0)  # 決めた日は、決め直さない
    h1 = load("h1")
    self.assertEqual(h1["record"]["duel_wins"], before)
    self.assertEqual(next(j for j in h1["journal"] if j["date"] == "2026-12-01")["text"].count("総当たりの番付"), 1)

  def test_batches_with_a_hero_behind_give_the_same_result_as_all(self):
    """遅れているもののふがいれば、張り出しのバッチは何もせず、行動のバッチがまとめてさかのぼる（前の日は前の日の高札で進む）。"""
    for i in range(4):
      self.new_game(f"者{i}")
    self.daily("2026-12-01")
    first = {p: p.read_bytes() for p in [*store.HERO_DIR.glob("*.json"), store.GUILD_PATH, store.MEMBERS_PATH]}
    self.daily("2026-12-03")
    together = self.saved()
    for path, data in first.items():
      path.write_bytes(data)
    guild = json.loads(store.GUILD_PATH.read_text(encoding="utf-8"))
    with mock.patch.object(game, "refresh_guild", side_effect=AssertionError("先に貼り替えた")):
      self.assertEqual(self.batch("board", "2026-12-03", 6), 0)
      self.assertEqual(self.batch("board", "2026-12-03", 12), 0)
    self.assertEqual(json.loads(store.GUILD_PATH.read_text(encoding="utf-8"))["towns"], guild["towns"])
    for name in ("act", "duel"):
      self.assertEqual(self.batch(name, "2026-12-03"), 0)
    self.assertEqual(self.saved(), together)

  def test_the_board_batch_posts_without_an_auction(self):
    for i in range(4):
      self.new_game(f"者{i}")
    self.batch("board", hour=6)
    guild = json.loads(store.GUILD_PATH.read_text(encoding="utf-8"))
    self.assertNotIn("auction", guild)  # 糶は行動のバッチでする（#612）
    self.assertEqual(set(guild["refreshed"].values()), {"2026-12-01#0"})
    self.assertTrue(all(load(p.stem)["day"] == 0 for p in store.HERO_DIR.glob("*.json")))  # 張り出しでは進めない
    self.batch("act", hour=11)  # 7・9・11 時の 3 行動
    with mock.patch.object(game, "draw_quests", wraps=game.draw_quests) as draw:
      self.assertEqual(self.batch("board", hour=12), 0)
    self.assertTrue(draw.called)  # 12 時に、空いた枠に貼る
    guild = json.loads(store.GUILD_PATH.read_text(encoding="utf-8"))
    self.assertEqual(set(guild["refreshed"].values()), {"2026-12-01#1"})

  def test_the_act_batch_holds_an_auction_before_each_action(self):
    for i in range(4):
      self.new_game(f"者{i}")
    self.batch("board", hour=6)
    with mock.patch.object(game, "auction_for_slot", wraps=game.auction_for_slot) as auction:
      self.assertEqual(self.batch("act", hour=11), 0)
    self.assertEqual([c.args[-1] for c in auction.call_args_list], [0, 1, 2])  # 行動ごとに糶をした
    self.assertEqual(json.loads(store.GUILD_PATH.read_text(encoding="utf-8"))["auction"]["slot"], 2)

  def test_the_act_batch_holds_the_auction_when_the_board_did_not_run(self):
    for i in range(4):
      self.new_game(f"者{i}")
    self.assertEqual(self.batch("act", hour=7), 0)
    states = [load(f"h{i}") for i in range(1, 5)]
    self.assertTrue(all(s["day"] == 1 for s in states))
    self.assertFalse(any(t.endswith("-wait") for s in states for t in s["taken"]))  # 糶を済ませてから進めた
    self.assertTrue(all(s.get("duel") is None for s in states))  # 今日の番付は番付のバッチで決める

  def test_heroes_back_in_town_take_a_quest_at_the_next_action(self):
    """町に戻ったもののふは、次の行動の前の糶で、また依頼を受ける（張り出しの回ごとに 1 回ではない。#612）。"""
    self.new_game("アリス")
    self.batch("board", hour=6)
    self.batch("act", hour=7)
    h1 = load("h1")
    self.assertIsNotNone(h1["quest"])  # 7 時の行動の前の糶で受けた
    # 依頼を終えて、町に戻ったことにする
    h1.update(quest=None, road=None)
    (store.HERO_DIR / "h1.json").write_text(json.dumps(h1, ensure_ascii=False), encoding="utf-8")
    self.assertEqual(self.batch("act", hour=9), 0)  # 同じ張り出しの回の、次の行動
    h1 = load("h1")
    self.assertIsNotNone(h1["quest"])
    self.assertEqual(h1["journal"][0]["text"].count("口入れ屋で依頼を受けた"), 2)

  def test_the_duel_batch_ranks_only_heroes_who_moved_that_day(self):
    for i in range(3):
      self.new_game(f"者{i}")
    self.batch("act")
    self.assertEqual(self.batch("duel", "2026-11-30"), 0)  # 前の日に進めたもののふはいない
    self.assertIsNone(load("h1").get("duel"))
    self.assertEqual(self.batch("duel"), 0)
    self.assertEqual([load(f"h{i}")["duel"]["of"] for i in (1, 2, 3)], [3, 3, 3])
    self.assertIn("総当たりの番付", load("h1")["journal"][0]["text"])

  def test_missed_runs_are_caught_up_by_the_next_run(self):
    """9・11 時と 12 時の張り出し・13 時が動かなかったら、15 時の実行で 4 行動ぶん進む（#611）。"""
    self.new_game("アリス")
    self.batch("act", hour=7)
    self.assertEqual(load("h1")["slots"], 1)
    self.assertEqual(self.batch("act", hour=15), 0)
    h1 = load("h1")
    self.assertEqual((h1["slots"], h1["journal"][0]["actions"], len(h1["journal"])), (5, 5, 1))
    guild = json.loads(store.GUILD_PATH.read_text(encoding="utf-8"))
    self.assertEqual(guild["auction"]["slot"], 4)  # 行動ごとに糶をした（最後は 5 回目の行動の前）
    self.assertEqual(set(guild["refreshed"].values()), {"2026-12-01#1"})  # 12 時の張り出しもした

  def test_the_act_batch_does_not_rank_a_day_twice(self):
    """2 時の番付のあとに残った行動を、次の朝にさかのぼって進めても、その日の番付はやり直さない。"""
    for i in range(3):
      self.new_game(f"者{i}")
    self.batch("act", hour=1)
    self.batch("duel", hour=2)
    self.batch("act", "2026-12-02", 7)  # 3・5 時が動かなかった
    h1 = load("h1")
    self.assertEqual(h1["journal"][1]["date"], "2026-12-01")
    self.assertEqual(h1["journal"][1]["actions"], 12)
    self.assertEqual(h1["journal"][1]["text"].count("総当たりの番付"), 1)

  def test_the_act_batch_ranks_the_days_it_catches_up(self):
    for i in range(3):
      self.new_game(f"者{i}")
    self.batch("act")
    self.batch("act", "2026-12-03")  # 12-02 の分もさかのぼって進める
    self.assertEqual(load("h1")["day"], 3)
    self.assertEqual(load("h1")["duel"]["date"], "2026-12-02")  # さかのぼった日の番付は行動のバッチで決める

  def test_actions_only_with_the_act_batch(self):
    with self.assertRaises(SystemExit), mock.patch("sys.stderr"):
      self.run_main(["--batch", "duel", "--actions", "2"])
    with self.assertRaises(SystemExit), mock.patch("sys.stderr"):  # 行動 0 回（休養日）はない
      self.run_main(["--dry-run", "--actions", "0"])

  def test_game_today_starts_at_six(self):
    jst = common.JST
    self.assertEqual(rpg.game_today(datetime(2026, 12, 2, 5, 59, tzinfo=jst)), date(2026, 12, 1))
    self.assertEqual(rpg.game_today(datetime(2026, 12, 2, 6, 0, tzinfo=jst)), date(2026, 12, 2))
    self.assertEqual(rpg.game_today(datetime(2026, 12, 1, 17, 17, tzinfo=UTC)), date(2026, 12, 1))  # 2:17 JST

  def test_a_broken_auction_is_dropped(self):
    bad = {"date": "2026-12-01", "slot": 0, "bidders": [], "won": {}, "notes": {"h1": "x"}, "parties": {}}
    for value in ("x", {**bad, "date": "x", "notes": {}}, {"date": "2026-12-01"}, bad):
      store.GUILD_PATH.write_text(json.dumps({"towns": {}, "auction": value}), encoding="utf-8")
      self.assertNotIn("auction", store.load_guild())
    ok = {"date": "2026-12-01", "slot": 0, "bidders": [], "won": {}, "notes": {}, "parties": {}}
    store.GUILD_PATH.write_text(json.dumps({"towns": {}, "auction": ok}), encoding="utf-8")
    self.assertEqual(store.load_guild()["auction"], ok)

  def test_broken_guild_file(self):
    store.GUILD_PATH.write_text("[]", encoding="utf-8")
    self.assertEqual(store.load_guild(), game.new_guild())
    store.GUILD_PATH.write_text("{", encoding="utf-8")
    with self.assertRaises(SystemExit):
      store.load_guild()

  def test_quests_are_held_by_one_hero(self):
    for name in ("アリス", "ボブ", "キャロル", "デイブ", "イブ", "フランク"):
      self.new_game(name)
    for i in range(1, 6):
      self.daily(f"2026-12-0{i}")
    guild = json.loads((self.dir / "guild.json").read_text(encoding="utf-8"))
    held = [e for es in guild["towns"].values() for e in es if e["status"] == "held"]
    self.assertTrue(guild["towns"])
    for e in held:  # 受注中の依頼は、受けたもののふ（大物・主は組のだれか）がちょうどその依頼を持っている
      holders = e["holder"] if isinstance(e["holder"], list) else [e["holder"]]
      self.assertIn(e["id"], [(load(h)["quest"] or {}).get("id") for h in holders])
    ids = [e["id"] for e in held]
    self.assertEqual(len(ids), len(set(ids)))
    holding = [load(f"h{i}")["quest"] for i in range(1, 7)]
    for q in holding:  # もののふが持っている依頼（旅を除く）は、高札で受注中になっている
      if q and q["type"] != "patrol":
        self.assertIn(q["id"], ids)

  def test_broken_guild_areas_count_again(self):
    areas = {"bando": {"elites": "x", "woke": "2026-12-01"}, "tokai": [1], "kinai": {"elites": 2}}
    store.GUILD_PATH.write_text(json.dumps({"towns": {}, "areas": areas}), encoding="utf-8")
    got = store.load_guild()["areas"]
    self.assertEqual(got, {"bando": {"elites": 0, "woke": "2026-12-01"}, "kinai": {"elites": 2}})
    store.GUILD_PATH.write_text(json.dumps({"towns": {}, "areas": 3}), encoding="utf-8")
    self.assertEqual(store.load_guild()["areas"], {})

  def test_guild_from_the_level_days_still_builds_the_site(self):
    """レベル制のころ（master の v0.6.0）の高札（season・★ の rank・日付だけの refreshed）を読んでも、
    ★ とシーズンを捨ててサイトが作れる（#572）。今の world/ にない物の怪の依頼は見せない（次の張り出しではがす。#643）。"""
    for name in ("アリス", "ボブ"):
      self.new_game(name)
    self.daily("2026-12-01")
    raw = json.loads(store.GUILD_PATH.read_text(encoding="utf-8"))
    raw |= {"season": 4, "elite_kills": {"bando": 2}, "awake": {}, "levels": {}}
    raw["refreshed"] = dict.fromkeys(raw["refreshed"], "2026-12-01")
    for es in raw["towns"].values():
      for e in es:
        e["rank"] = 2
    # v0.6.0 にいて、今の world/ にない物の怪の討伐（本番の高札に残っていた。#643）
    town, es = next((t, es) for t, es in raw["towns"].items() if es)
    gone = {**next(e for e in es if e.get("type") not in game.PARTY_TYPES), "id": "old-centaur"}
    gone.update(type="hunt", monster="centaur", count=2, text="消えた物の怪の依頼")
    es.append(gone)
    store.GUILD_PATH.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    guild = store.load_guild()
    self.assertFalse({"season", "elite_kills", "awake", "levels"} & set(guild))
    for es in guild["towns"].values():
      for e in es:
        self.assertNotIn("rank", e)
    world = WORLD
    entries = store.current_entries(world)
    self.assertNotIn("centaur", world["monsters"])
    html = website.build_guild(world, entries, date(2026, 12, 1), guild)  # 張り出しを待たずに作る
    self.assertIn("文", html)
    self.assertNotIn("★", html)
    self.assertNotIn("消えた物の怪の依頼", html)

  def test_old_guild_format_is_reposted(self):
    store.GUILD_PATH.write_text(json.dumps({"taken": {"2026-12-01-aurea-0": "h2"}}), encoding="utf-8")
    self.assertEqual(store.load_guild(), game.new_guild())

  def test_quest_of_an_unknown_hero_goes_back_to_the_board(self):
    self.new_game("アリス")
    self.daily("2026-12-01")
    guild = json.loads(store.GUILD_PATH.read_text(encoding="utf-8"))
    entry = next(e for es in guild["towns"].values() for e in es if e["status"] == "open")
    entry.update(status="held", holder="h9")  # 名簿にいないもののふが持っていた依頼
    store.GUILD_PATH.write_text(json.dumps(guild), encoding="utf-8")
    self.daily("2026-12-02")

    def find():
      towns = json.loads(store.GUILD_PATH.read_text(encoding="utf-8"))["towns"]
      return next(e for es in towns.values() for e in es if e["id"] == entry["id"])

    self.assertEqual(find()["status"], "failed")
    self.batch("board", "2026-12-03", 6)
    self.assertTrue(find()["returned"])  # 次の張り出しで、受付中に戻る

  def test_no_heroes_is_a_noop(self):
    self.write_roster([])
    self.assertEqual(self.daily(), 0)

  def test_map_option_is_gone(self):
    with self.assertRaises(SystemExit), mock.patch("sys.stderr"):  # 地図はサイト（website.py）で書き出す
      self.run_main(["--map"])

  def test_map_grid_writes_a_file_without_advancing(self):
    self.new_game("アリス")
    out = self.dir / "grid.svg"
    self.assertEqual(self.run_main(["--map-grid", str(out)]), 0)
    self.assertIn("kyoto (784, 641)", out.read_text(encoding="utf-8"))  # 確認用: 場所の ID と座標
    self.assertEqual(load("h1")["day"], 0)

  def test_dry_run_writes_nothing(self):
    self.new_game("アリス")
    self.run_main(["--dry-run", "--actions", "1"])
    self.assertEqual(load("h1")["day"], 0)
    self.assertFalse(store.HERO_DIR.exists())


class RosterTest(unittest.TestCase):
  """名簿（world/roster.json）。"""

  def test_the_roster_is_valid_and_balanced(self):
    rows = store.load_roster(WORLD)
    self.assertEqual(len(rows), store.MAX_HEROES)
    self.assertEqual(store.roster_errors(WORLD, {"heroes": rows}), [])
    # 二つ名は、もとの能力で決まり、重ならない（名簿には書いていない）
    self.assertEqual(
      [r["title"] for r in rows], list(game.hero_titles(WORLD, [{"id": r["id"]} for r in rows]).values())
    )
    self.assertEqual(len({r["title"] for r in rows}), len(rows))
    self.assertEqual(rows[9]["title"] + rows[9]["name"], "万能の甚八")  # いちばん高い能力が 66（平らな型）
    self.assertEqual(rows[26]["title"] + rows[26]["name"], "神算のお竜")  # 軍略 152（突出型）
    # 能力はもののふごとに違い、いちばん高い能力もいろいろ
    stats = [game.random_stats(WORLD, r["id"]) for r in rows]
    self.assertEqual(len({tuple(s.values()) for s in stats}), len(rows))
    self.assertGreater(len({max(s, key=s.get) for s in stats}), 3)
    # 上限（200）に届く能力はなく、上限を入れる前と同じ配分（上限なしで配ったものと同じ）
    free = copy.deepcopy(WORLD)
    free["season"]["hero"]["stat_max"] = free["season"]["hero"]["total"]
    self.assertEqual(stats, [game.random_stats(free, r["id"]) for r in rows])

  def test_errors(self):
    def errors(*rows):
      return store.roster_errors(WORLD, {"heroes": list(rows)})

    self.assertEqual(errors(row(1, "アリス"), row(2, "ボブ")), [])
    self.assertEqual(errors({"id": "h1", "name": "アリス"}), [])  # 二つ名は書かなくてよい（もとの能力で決まる）
    self.assertTrue(errors(row(1, "アリス"), row(1, "ボブ")))  # ID が重なる
    self.assertTrue(errors(row(1, "アリス"), row(2, "アリス")))  # 名前が重なる
    self.assertTrue(errors({**row(1, "アリス"), "id": "x1"}))
    self.assertTrue(errors(row(1, "あいうえお")))  # 名前は表示幅 8 まで
    self.assertTrue(errors(row(1, " アリス")))
    self.assertTrue(errors(row(1, "アリス", title="あいうえおかき")))  # 二つ名は表示幅 12 まで
    self.assertTrue(errors({**row(1, "アリス"), "title": None}))
    self.assertTrue(errors({**row(1, "アリス"), "trait": "strong"}))  # 特性・性格・流派はなくなった
    self.assertTrue(errors({**row(1, "アリス"), "active": True}))  # 知らない項目
    self.assertTrue(errors(*(row(i, f"も{i}") for i in range(1, store.MAX_HEROES + 2))))
    self.assertTrue(store.roster_errors(WORLD, []))
    self.assertTrue(errors(row(1, "千代・霞")))  # 日誌で名前の区切りに使う文字
    # 値の型が違っても、落ちずに誤りとして知らせる
    self.assertTrue(errors({**row(1, "アリス"), "id": [1]}))
    self.assertEqual(len(errors(*(row(i, f"も{i}") for i in range(1, store.MAX_HEROES + 1)))), 0)

  def test_image_errors(self):
    """立ち絵（portrait）と背景（background）は、assets/img にあるものだけ。立ち絵は重ならない（#374）。"""

    def errors(*rows):
      return store.roster_errors(WORLD, {"heroes": list(rows)})

    a = {**row(1, "アリス"), "portrait": "female-01-matsu", "background": "01-pine-crane"}
    b = {**row(2, "ボブ"), "portrait": "male-01-matsu", "background": "01-pine-crane"}  # 背景は重なってよい
    self.assertEqual(errors(a, b), [])
    self.assertEqual(errors(row(1, "アリス")), [])  # 書かなければ絵を出さない
    self.assertTrue(errors(a, {**b, "portrait": "female-01-matsu"}))  # 立ち絵が重なる
    for bad in ("female-99-nope", "../portraits/female-01-matsu", "Female-01-matsu", "", None, ["male-01-matsu"]):
      self.assertTrue(errors({**a, "portrait": bad}), bad)
      self.assertTrue(errors({**a, "background": bad}), bad)
    self.assertTrue(errors({**a, "background": "female-01-matsu"}))  # 立ち絵の名前は背景にならない
    self.assertTrue(errors({**row(1, "アリス"), "background": "01-pine-crane"}))  # 背景だけでは出せない
    self.assertTrue(store.foreground_file("01-pine-crane").is_file())  # 背景と組のオブジェクト（#399）
    with mock.patch.object(store, "foreground_file", lambda name: store.IMG_DIR / "nope.webp"):
      self.assertTrue(errors(a))  # オブジェクトの絵がなければ使えない
    self.assertEqual(len(list((store.IMG_DIR / "portraits").glob("male-*-352.webp"))), 120)  # 男性 120 種・女性 30 種
    self.assertEqual(len(list((store.IMG_DIR / "portraits").glob("female-*-352.webp"))), 30)

  def test_full_name(self):
    self.assertEqual(store.full_name(row(1, "権六", "金剛の")), "金剛の権六")
    self.assertEqual(store.full_name({"id": "h1", "name": "権六"}), "権六")


if __name__ == "__main__":
  unittest.main()
