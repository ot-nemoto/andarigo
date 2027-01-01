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
import common  # noqa: E402
import game  # noqa: E402
import rpg  # noqa: E402
import season  # noqa: E402
import store  # noqa: E402
import website  # noqa: E402

WORLD = rpg.load_world()
DAY = date(2026, 12, 1)
CHOOSE_GOALS = game.choose_goals  # 本物（HeroesTest では、模擬戦をしない light_goals に差し替える）


def load(hero_id):
  return game.load_state(WORLD, store.hero_state_path(hero_id))


class ClockTest(unittest.TestCase):
  """毎日の実行の時刻と、進める行動の数。"""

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


def light_goals(world, state):
  """目標の戦法を、模擬戦をせずに決める（選べるものの先頭から）。"""
  return game.goal_pool(world)[: game.tactic_size(world, "elite")]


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
      (season, "SEASON_PATH", self.dir / "season.json"),
      (game, "choose_goals", light_goals),  # 目標の戦法を選ぶ模擬戦は、しない（選び方は test_game。#875）
      (game, "SWAP_TRIALS", 5),  # スキルを付け替えるか決める模擬戦も、少なくする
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

  def test_daily_advances_the_roster(self):
    self.new_game("アリス", title="鉄壁の")
    self.new_game("ボブ")
    self.assertEqual(self.daily(), 0)
    self.assertEqual((load("h1")["day"], load("h2")["day"]), (1, 1))  # 名簿に書いたもののふは、最初の実行から進む

  def test_goals_are_decided_once_a_few_at_a_time(self):
    """目標の戦法は、1 回の実行で GOALS_PER_RUN 人まで、名簿の順に 1 度だけ決める。ほかの育成は変えない（#776）。"""
    for name in ("アリス", "ボブ", "キャロル"):
      self.new_game(name)
    self.run_main(["--batch", "act", "--date", "2026-12-01"])
    for h in ("h1", "h2", "h3"):  # #776 より前の状態にする
      state = load(h)
      self.assertEqual(len(state.pop("goals")), 4)
      state.update(
        tactics=["wall", "nectar"], blessings=["bando"], skills=[{"stat": "might", "kind": "flat", "value": 9}]
      )
      store.hero_state_path(h).write_text(json.dumps(state), encoding="utf-8")
    with (
      mock.patch.object(rpg, "GOALS_PER_RUN", 2),
      mock.patch.object(game, "choose_goals", side_effect=CHOOSE_GOALS) as choose,  # 本物で決める
      mock.patch.object(game, "GOAL_TRIALS", 1),
    ):
      self.run_main(["--batch", "duel", "--date", "2026-12-01"])
      self.assertEqual([bool(load(h)["goals"]) for h in ("h1", "h2", "h3")], [True, True, False])
      first = load("h1")["goals"]
      self.run_main(["--batch", "duel", "--date", "2026-12-01"])
      self.assertEqual([c.args[1]["id"] for c in choose.call_args_list], ["h1", "h2", "h3"])
      self.run_main(["--batch", "duel", "--date", "2026-12-01"])
      self.assertEqual(choose.call_count, 3)
    self.assertEqual(load("h1")["goals"], first)
    for h in ("h1", "h2", "h3"):
      state = load(h)
      self.assertEqual((state["tactics"], state["blessings"], len(state["skills"])), (["wall", "nectar"], ["bando"], 1))

  def test_daily_ends_with_the_round_robin(self):
    for name in ("アリス", "ボブ", "キャロル"):
      self.new_game(name)
    self.daily("2026-12-01")
    duels = [load(f"h{i}")["duel"] for i in (1, 2, 3)]
    bouts = WORLD["season"]["combat"]["duel_bouts"]
    self.assertTrue(all(d["date"] == "2026-12-01" and d["of"] == 3 for d in duels))
    self.assertEqual(sum(d["wins"] for d in duels), 3 * bouts)
    self.assertIn("総当たりの番付", load("h1")["journal"][0]["text"])

  def test_daily_does_not_write_tempers(self):
    """気質はやめた（#680）。毎日の実行で、状態に気質を書かない。"""
    self.new_game("アリス")
    self.daily("2026-12-01")
    self.assertFalse({"temper", "temper_dealt"} & set(load("h1")))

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
    self.assertFalse(store.hero_state_path("h1").exists())  # 新しい状態で作り直さない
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

  def test_reset_starts_the_game_over_from_the_next_morning(self):
    """初期化すると全員が最初の状態に戻り、始まる朝までは進まず、始まったら 1 日目から進む（#893）。"""
    self.write_roster([{**row(1, "アリス"), "start": "oko"}, row(2, "ボブ")])
    self.daily("2026-12-01")
    (self.dir / "last-run").write_text("x")
    current = season.reset(WORLD, datetime(2026, 12, 3, 5, 0, tzinfo=common.JST))  # 6 時の前なら、その日の朝から
    self.assertEqual(current, {"number": 1, "start": date(2026, 12, 3)})
    current = season.reset(WORLD, datetime(2026, 12, 3, 6, 0, tzinfo=common.JST))
    self.assertEqual(season.load(), {"number": 1, "start": date(2026, 12, 4)})
    self.assertEqual(current, season.load())
    for r in store.load_roster(WORLD):
      self.assertEqual(load(r["id"]), game.load_state(WORLD, store.hero_state_path(r["id"])))
      self.assertEqual(load(r["id"])["stats"], game.random_stats(WORLD, r["id"]))
      self.assertEqual((load(r["id"])["day"], load(r["id"])["journal"], load(r["id"])["goals"]), (0, [], None))
    self.assertEqual(load("h1")["place"], "oko")
    self.assertEqual(json.loads(store.MEMBERS_PATH.read_text())["heroes"], {"h1": ["アリス"], "h2": ["ボブ"]})
    self.assertEqual(store.load_guild(), {**game.new_guild(), "areas": {}})
    self.assertFalse((self.dir / "last-run").exists())
    before = {p: p.read_bytes() for p in self.dir.rglob("*.json")}
    for batch in ("act", "duel"):
      self.assertEqual(self.run_main(["--date", "2026-12-03", "--batch", batch]), 0)
    self.assertEqual({p: p.read_bytes() for p in self.dir.rglob("*.json")}, before)
    self.daily("2026-12-04")
    self.assertEqual((load("h1")["day"], load("h2")["day"]), (1, 1))

  def test_reset_with_a_speed(self):
    self.write_roster([row(1, "アリス")])
    now = datetime(2026, 12, 3, 12, 0, tzinfo=common.JST)
    current = season.reset(WORLD, now, 2)
    self.assertEqual(current, {"number": 1, "start": date(2026, 12, 4), "speed": 2, "since": date(2026, 12, 4)})
    self.assertEqual(season.load(), current)
    season.reset(WORLD, now)  # 速さを書かずに初期化すると、ふつうの速さに戻る
    self.assertEqual(season.load(), {"number": 1, "start": date(2026, 12, 4)})

  def test_a_fast_game_takes_its_own_course(self):
    """速く進めるゲーム（開発）は、同じ日付から始まる本番と違う展開になる。1 行動ずつでも、まとめてでも、同じ結果になる（#917）。"""
    self.write_roster([row(n, f"も{n}") for n in range(1, 5)])
    now = datetime(2026, 12, 3, 12, 0, tzinfo=common.JST)

    def play(speed, *runs):
      season.reset(WORLD, now, speed)
      start = [load(f"h{n}") for n in range(1, 5)]
      for argv in runs:
        self.assertEqual(self.run_main(["--date", "2026-12-04", *argv]), 0)
      return start, [load(f"h{n}") for n in range(1, 5)], store.load_guild()

    day = [["--batch", "act"], ["--batch", "duel"]]
    steps = [["--batch", "act", "--hour", str((7 + 2 * i) % 24)] for i in range(12)] + [["--batch", "duel"]]
    real, fast = play(1, *day), play(2, *day)
    self.assertEqual(real[0], fast[0])  # 始まりの状態（能力・最初の町）は同じ
    self.assertNotEqual([s["journal"] for s in real[1]], [s["journal"] for s in fast[1]])
    self.assertNotEqual(real[2]["towns"], fast[2]["towns"])
    self.assertEqual(play(2, *steps), fast)

  def test_a_failed_reset_keeps_the_game(self):
    self.new_game("アリス")
    self.daily("2026-12-01")
    before = {p: p.read_bytes() for p in self.dir.rglob("*.json")}
    self.write_roster([row(1, "アリス"), row(1, "ボブ")])  # 名簿の誤り
    before[store.ROSTER_PATH] = store.ROSTER_PATH.read_bytes()
    with self.assertRaises(SystemExit):
      season.reset(WORLD, datetime(2026, 12, 3, 12, 0, tzinfo=common.JST))
    self.assertEqual({p: p.read_bytes() for p in self.dir.rglob("*.json")}, before)

  def test_a_broken_season_stops_the_daily(self):
    self.new_game("アリス")
    for text in ("{", "[]", '{"number": 1}', '{"number": 0, "start": "2026-12-01"}', '{"number": 1, "start": "x"}'):
      season.SEASON_PATH.write_text(text)
      with self.assertRaises(SystemExit) as e:
        self.daily("2026-12-01")
      self.assertIn("season.json", str(e.exception))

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
    for hid, name in (("h1", "アリス"), ("h2", "ボブ")):
      self.assertRegex(html, rf'<a class="name" href="heroes/{hid}\.html">{name}</a>')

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

  def test_party_fights_are_decided_before_each_action(self):
    """行動の回ごとに、もののふを動かす前に組の戦いを決める。決められなくても、もののふは進む（#606）。"""
    state = game.new_state(WORLD, "h1", "アリス")
    calls = []

    def fights(world, states, day, slot):
      calls.append((day, slot, states["h1"]["slots"] if states["h1"]["last_date"] == day.isoformat() else 0))
      raise RuntimeError("壊れた")

    with mock.patch.object(game, "party_fights", side_effect=fights), mock.patch.object(common, "warn") as warn:
      errors = rpg.advance_heroes(
        WORLD, {"h1": ({"id": "h1"}, state, {date(2026, 12, 1): 3})}, date(2026, 12, 1), None, game.new_guild()
      )
    self.assertEqual(errors, {})
    self.assertEqual(calls, [(date(2026, 12, 1), k, k) for k in range(3)])  # その回の行動の前
    self.assertEqual(state["slots"], 3)
    self.assertIn("組の戦いを決められませんでした", warn.call_args.args[0])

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
    # 依頼は行動ごとの糶で受ける（1 日に 2 つ以上受けたもののふがいる。#611・#612）。
    # 依頼を均等に選ぶようになり（#680）、最後の日だけでは当たらないことがあるので、全部の日誌で確かめる
    self.assertTrue(any(j["text"].count("口入れ屋で依頼を受けた") >= 2 for h in heroes for j in h["journal"]))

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

  def test_board_entries_off_the_current_map_are_dropped_before_the_auction(self):
    """前の版が張り出した、今の地図にない道の討伐が高札に残っていても、糶より前に取り下げて進める（#714）。"""
    for i in range(4):
      self.new_game(f"者{i}")
    self.batch("board", hour=6)
    guild = json.loads(store.GUILD_PATH.read_text(encoding="utf-8"))
    stale = []
    for town, entries in guild["towns"].items():  # 討伐はすべて、つながっていない町との間の道にする
      far = next(t for t in WORLD["towns"] if t != town and (town, t) not in WORLD["roads"])
      for e in entries:
        e.update(type="hunt", report=town, place=far, monster=next(iter(WORLD["monsters"])), steps=[])
        stale.append(e["id"])
    store.save_guild(guild)
    self.assertEqual(self.batch("act", hour=7), 0)  # 取り下げなければ、受けたもののふが道の情報を引けずに失敗する
    ids = {e["id"] for es in json.loads(store.GUILD_PATH.read_text(encoding="utf-8"))["towns"].values() for e in es}
    self.assertFalse(ids & set(stale))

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
    self.assertEqual(season.game_today(datetime(2026, 12, 2, 5, 59, tzinfo=jst)), date(2026, 12, 1))
    self.assertEqual(season.game_today(datetime(2026, 12, 2, 6, 0, tzinfo=jst)), date(2026, 12, 2))
    self.assertEqual(season.game_today(datetime(2026, 12, 1, 17, 17, tzinfo=UTC)), date(2026, 12, 1))  # 2:17 JST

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
    for q in holding:  # もののふが持っている依頼（旅と、達成済みで帰り道のもの（#732）を除く）は、受注中
      if q and q["type"] != "patrol" and not q.get("credited"):
        self.assertIn(q["id"], ids)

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


if __name__ == "__main__":
  unittest.main()
