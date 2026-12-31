import json
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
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
START = date(2027, 1, 10)
DAYS = WORLD["season"]["season_days"]
FIRST = {"number": 1, "start": START}


def pair(n: int, number: int | None = 1, **record) -> tuple[dict, dict]:
  row = {"id": f"h{n}", "name": f"も{n}", "title": ""}
  state = store.new_state(WORLD, row)
  state["record"].update(record)
  if number:
    game.begin_season(WORLD, state, number, START)
  return row, state


def grow(state: dict) -> None:
  """引き継ぐもの・戻すものを、どちらも最初と違う値にする。"""
  elite = next(t for t in WORLD["season"]["tactics"]["list"] if game.tactic_kind(WORLD, t) == "elite")
  state.update(
    skills=[{"stat": "might", "kind": "flat", "value": 9}],
    tactics=[elite],
    goals=game.goal_pool(WORLD)[: game.tactic_size(WORLD, "elite")],
    blessings=["bando"],
    slain={"wild_boar": 41, "nue": 1},
    place="edo",
    day=30,
    journal=[{"date": "2027-02-08", "actions": 12, "text": "旅をした"}],
    duel={"date": "2027-02-08", "rank": 1, "wins": 3, "losses": 1, "of": 3},
    quest={"type": "patrol"},
  )
  state["hero"] = {"hp": 1, "gold": 345, "potions": 2}
  state["record"].update(kills=42, duel_wins=60, duel_losses=30)


class SeasonTest(unittest.TestCase):
  """シーズンの日数・順位・切り替え（#894）。"""

  def test_calendar(self):
    self.assertEqual(DAYS, 30)
    last = season.end(WORLD, FIRST)
    self.assertEqual(last, date(2027, 2, 8))
    self.assertEqual(season.label(FIRST, START), "第 1 シーズン 第 1 日")
    self.assertEqual(season.label(FIRST, last), "第 1 シーズン 第 30 日")
    self.assertEqual(season.label(FIRST, START - timedelta(days=1)), "")
    self.assertEqual(season.label(None, START), "")
    following = lambda day: season.following(WORLD, FIRST, day)  # noqa: E731
    second = {"number": 2, "start": last + timedelta(days=1)}
    self.assertEqual(following(last + timedelta(days=1)), second)
    self.assertEqual(following(last + timedelta(days=DAYS)), second)
    # まるごと休んだシーズンは数えない
    self.assertEqual(
      following(last + timedelta(days=DAYS + 1)), {"number": 2, "start": second["start"] + timedelta(days=DAYS)}
    )

  def test_the_clock(self):
    at = lambda d, h: datetime(d.year, d.month, d.day, h, 17, tzinfo=common.JST)  # noqa: E731
    fast = {**FIRST, "speed": 2, "since": START}
    for hour in range(24):  # 本番は、実際の時刻のまま
      now = at(START, hour)
      for current in (None, FIRST):
        self.assertEqual(season.game_now(now, current), now)
        self.assertEqual(season.game_today(now, current), START if hour >= 6 else START - timedelta(days=1))
    self.assertTrue(season.waiting(fast, season.game_today(at(START, 5), fast)))
    self.assertEqual(season.game_today(at(START, 6), fast), START)
    self.assertEqual(season.game_today(at(START, 17), fast), START)
    self.assertEqual(season.game_today(at(START, 18), fast), START + timedelta(days=1))
    self.assertEqual(season.game_today(at(START + timedelta(days=15), 6), fast), START + timedelta(days=30))
    with tempfile.TemporaryDirectory() as tmp, mock.patch.object(season, "SEASON_PATH", Path(tmp) / "season.json"):
      season.save(fast)
      self.assertEqual(season.load(), fast)
      for broken in ({"speed": 0}, {"speed": "2"}, {"since": "x"}):
        season.SEASON_PATH.write_text(
          json.dumps({"number": 1, "start": "2027-01-10", "speed": 2, "since": "2027-01-10"} | broken)
        )
        with self.assertRaises(SystemExit):
          season.load()

  def test_standings(self):
    states = [pair(n, duel_wins=w)[1] for n, w in ((1, 5), (2, 9), (3, 5), (4, 5), (5, 0))]
    for state, rank in zip(states, (3, 1, 2, 3, None)):
      state["duel"] = rank and {"rank": rank}
    # 勝ち数 → 最後の番付。どちらも同じなら同じ順位
    self.assertEqual(
      [(r, s["id"]) for r, s in season.standings(states)], [(1, "h2"), (2, "h3"), (3, "h1"), (3, "h4"), (5, "h5")]
    )
    self.assertEqual(season.standings([]), [])

  def test_switch_keeps_what_the_hero_has_learned(self):
    (row, state), other = pair(1), pair(2, duel_wins=10, duel_losses=80)
    row["start"] = "oko"
    grow(state)
    old = json.loads(json.dumps(state))
    second = season.following(WORLD, FIRST, START + timedelta(days=DAYS))
    season.switch(WORLD, [(row, state), other], FIRST, second)
    for key in ("stats", "goals", "skills", "tactics", "blessings", "name"):
      self.assertEqual(state[key], old[key])
    self.assertEqual((state["hero"]["gold"], state["hero"]["potions"]), (345, 2))
    self.assertEqual(state["hero"]["hp"], game.stats(WORLD, state)["max_hp"])
    self.assertEqual((state["slain"], state["record"]), ({}, game.new_record()))
    self.assertEqual((state["place"], state["home_town"], state["day"]), ("oko", "oko", 0))
    self.assertEqual((state["quest"], state["duel"], state["journal"], state["last"]), (None, None, [], None))
    self.assertEqual((state["season"], state["last_date"]), (2, "2027-02-08"))
    self.assertEqual(rpg.pending_days(WORLD, state, second["start"], 1), {second["start"]: 1})
    (done,) = state["seasons"]
    self.assertEqual(
      done,
      {
        **{"number": 1, "start": "2027-01-10", "end": "2027-02-08", "rank": 1, "of": 2},
        **{"record": old["record"], "slain": old["slain"]},
      },
    )
    self.assertEqual(game.total_duels(state), (60, 30))
    state["record"].update(duel_wins=5, duel_losses=1)
    self.assertEqual(game.total_duels(state), (65, 31))
    with tempfile.TemporaryDirectory() as tmp:  # 保存して読んでも変わらない
      path = Path(tmp) / "h1.json"
      game.save_state(state, path)
      self.assertEqual(game.load_state(WORLD, path, "h1"), state)

  def test_broken_results_are_dropped(self):
    _, state = pair(1)
    good = {"number": 1, "start": "2027-01-10", "end": "2027-02-08", "rank": "x", "record": {"kills": 3}}
    state.update(season="x", best_rank=1, seasons=[good, 3, {}, {**good, "number": None}, {**good, "end": "x"}])
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / "h1.json"
      game.save_state(state, path)
      loaded = game.load_state(WORLD, path, "h1")
      self.assertIsNone(loaded["season"])
      self.assertNotIn("best_rank", loaded)
      (done,) = loaded["seasons"]
      self.assertEqual((done["rank"], done["of"], done["slain"], done["record"]["kills"]), (None, None, {}, 3))
      self.assertEqual(set(done["record"]), set(game.RECORD_KEYS))
      game.save_state({**state, "seasons": 3}, path)
      self.assertEqual(game.load_state(WORLD, path, "h1")["seasons"], [])

  def test_pages(self):
    pairs = [pair(n) for n in (1, 2, 3)]
    for n, (_, state) in enumerate(pairs):
      grow(state)
      state["record"]["duel_wins"] += n
    second = season.following(WORLD, FIRST, START + timedelta(days=DAYS))
    season.switch(WORLD, pairs, FIRST, second)
    states = [s for _, s in pairs]
    game.duel_ranking(WORLD, states, second["start"])
    states[0]["record"]["duel_wins"] = 99  # 最後の番付ではなく、シーズン成績の順に並ぶ
    label = season.label(second, second["start"])
    html = website.build_ranking(WORLD, pairs, second["start"], label)
    self.assertIn("第 2 シーズン 第 1 日", html)
    now, past = html.split("<h3>終わったシーズン</h3>")
    table = now.split("<h3>総当たりの番付</h3>")[1].split("</table>")[0]
    self.assertIn("シーズン成績", table)
    self.assertIn("トータル成績", table)
    self.assertEqual(table.index("heroes/h1.html"), min(table.index(f"heroes/h{n}.html") for n in (1, 2, 3)))
    self.assertIn("159 勝", table)  # 99 + 前のシーズンの 60
    self.assertIn("第 1 シーズン（2027-01-10 〜 2027-02-08）", past)
    self.assertLess(past.index("heroes/h3.html"), past.index("heroes/h1.html"))  # 前のシーズンの順位の順
    self.assertNotIn("最高", html)
    self.assertIn(label, website.build_heroes(WORLD, pairs, second["start"], label))
    hero = website.build_hero(WORLD, *pairs[0], label=label)
    for text in (
      label,
      "今のシーズンの成績",
      "総当たりのシーズン成績: 99 勝",
      "。トータル成績: 159 勝",
      "終わったシーズンの成績",
    ):
      self.assertIn(text, hero)
    fresh = website.build_hero(WORLD, *pair(4, None))
    for text in ("終わったシーズン", "シーズン成績"):
      self.assertNotIn(text, fresh)

  def test_shown_day_after_the_switch(self):
    second = season.following(WORLD, FIRST, START + timedelta(days=DAYS))
    entries = [pair(1, 2)]
    entries[0][1]["last_date"] = "2027-02-08"
    self.assertEqual(website.shown_day(entries, second["start"], second), second["start"])
    self.assertEqual(website.shown_day(entries, second["start"] - timedelta(days=1), second), date(2027, 2, 8))


class RunTest(unittest.TestCase):
  """毎日の実行（rpg.advance_all）でのシーズンの切り替え。行動と番付は軽いものに差し替える。"""

  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.dir = Path(tmp.name)
    self.played, self.ranked, self.broken, self.unranked = [], [], set(), set()

    def advance(world, state, today, actions=None, guild=None, upto=None):
      if state["id"] in self.broken:
        state["hero"]["gold"] = 999  # 途中まで進めて失敗する
        raise ValueError("進められない")
      if state["last_date"] != today.isoformat():
        state.update(day=state["day"] + 1, last_date=today.isoformat(), slots=0)
      state["slots"] = upto
      state["record"]["kills"] += 1
      self.played.append((today, state["season"]))
      return True

    def ranking(world, states, day):
      if day in self.unranked:
        raise ValueError("番付が決まらない")
      self.ranked.append(day)
      for n, state in enumerate(states, 1):
        state["duel"] = {"date": day.isoformat(), "rank": n, "wins": 9 - n, "losses": n, "of": len(states)}
        state["record"]["duel_wins"] += 9 - n

    for module, target, value in (
      (store, "ROSTER_PATH", self.dir / "roster.json"),
      (store, "HERO_DIR", self.dir / "heroes"),
      (store, "GUILD_PATH", self.dir / "guild.json"),
      (store, "MEMBERS_PATH", self.dir / "members.json"),
      (season, "SEASON_PATH", self.dir / "season.json"),
      (game, "choose_goals", lambda world, state: game.goal_pool(world)[: game.tactic_size(world, "elite")]),
      (game, "advance", advance),
      (game, "duel_ranking", ranking),
      (game, "party_fights", lambda *a: None),
    ):
      self.enterContext(mock.patch.object(module, target, value))
    self.roster(2)
    season.save(FIRST)
    for row, state in (pair(1), pair(2)):
      game.save_state(state, store.hero_state_path(row["id"]))
    store.save_members({"h1": ["も1"], "h2": ["も2"]})

  def roster(self, n):
    rows = [{"id": f"h{i}", "name": f"も{i}"} for i in range(1, n + 1)]
    store.ROSTER_PATH.write_text(json.dumps({"heroes": rows}, ensure_ascii=False), encoding="utf-8")

  def run_batch(self, day, batch, hours=23):
    with mock.patch("sys.stdout"), mock.patch("sys.stderr"):
      return rpg.advance_all(WORLD, day, None, False, batch, hours)

  def state(self, n):
    return game.load_state(WORLD, store.hero_state_path(f"h{n}"), f"h{n}")

  def run_hour(self, now):
    """now に動く、開発の実行（Worker は毎時、行動のバッチを動かす）。"""
    current = season.load()
    return self.run_batch(season.game_today(now, current), "act", rpg.hours_into_day(now, current))

  def test_only_a_fast_game_has_its_own_seed(self):
    """乱数の種に環境の印が付くのは、速く進めるゲーム（開発）だけ。本番の種は変わらない（#917）。"""
    self.assertEqual(
      [season.seed(s) for s in (None, FIRST, {**FIRST, "speed": 2, "since": START})], ["", "", "develop-"]
    )
    self.assertEqual(game.seed_key(WORLD, "duel-2027-01-10"), "duel-2027-01-10")
    self.assertEqual(game.seed_key({**WORLD, "seed": "develop-"}, "duel-2027-01-10"), "develop-duel-2027-01-10")

  def test_a_fast_game_plays_two_days_in_a_day(self):
    season.save({**FIRST, "speed": 2, "since": START})
    start = datetime(START.year, START.month, START.day, 6, 17, tzinfo=common.JST)
    boards = []
    refresh = game.refresh_guild
    self.enterContext(
      mock.patch.object(game, "refresh_guild", lambda w, g, d, r, p: (boards.append((d, p)), refresh(w, g, d, r, p))[1])
    )
    self.assertEqual(self.run_hour(start - timedelta(hours=1)), 0)  # まだ始まっていない
    self.assertEqual(self.played, [])
    done = []
    for hour in range(25):
      self.assertEqual(self.run_hour(start + timedelta(hours=hour)), 0)
      done.append(self.state(1)["record"]["kills"])
    self.assertEqual(done, list(range(25)))  # 毎時 1 回、24 時間で 24 回
    self.assertEqual(self.ranked, [START, START + timedelta(days=1)])
    self.assertEqual(len(set(boards)), 8)
    for hour in (30, 31):  # 5 回分が抜けても、次の実行で追いつく
      self.run_hour(start + timedelta(hours=hour))
      self.assertEqual(self.state(1)["record"]["kills"], hour)

  def test_a_fast_game_ends_its_season_in_half_the_time(self):
    season.save({**FIRST, "speed": 2, "since": START})
    self.play_until(season.end(WORLD, FIRST) - timedelta(days=1))
    start = datetime(START.year, START.month, START.day, 6, 17, tzinfo=common.JST) + timedelta(days=14, hours=12)
    for hour in range(14):
      self.assertEqual(self.run_hour(start + timedelta(hours=hour)), 0)
    self.assertEqual(season.load(), {"number": 2, "start": date(2027, 2, 9), "speed": 2, "since": START})
    self.assertEqual((self.state(1)["season"], self.state(1)["slots"]), (2, 1))
    self.assertEqual(self.state(1)["seasons"][0]["record"]["kills"], self.kills(30))

  def play_until(self, last):
    for i in range((last - START).days + 1):
      self.run_batch(START + timedelta(days=i), "all")

  def test_the_season_switches_after_the_last_day(self):
    last = season.end(WORLD, FIRST)
    self.play_until(last)
    self.assertEqual((self.state(1)["season"], self.state(1)["day"]), (1, 30))
    self.assertEqual(len(self.ranked), 30)
    old_guild = store.load_guild()
    self.assertEqual(self.run_batch(last + timedelta(days=1), "board", 0), 0)  # 次の朝 6 時の張り出し
    self.assertEqual(season.load(), {"number": 2, "start": last + timedelta(days=1)})
    self.assertEqual(len(self.ranked), 30)  # 前のシーズンの番付を、新しいシーズンに足さない
    guild = store.load_guild()
    self.assertNotEqual(guild["towns"], old_guild["towns"])
    self.assertTrue(all(e["posted"] == "2027-02-09" for es in guild["towns"].values() for e in es))
    for n in (1, 2):
      state = self.state(n)
      self.assertEqual((state["season"], state["day"], state["seasons"][0]["rank"]), (2, 0, n))
      self.assertEqual(state["seasons"][0]["record"]["kills"], self.kills(30))
    self.run_batch(last + timedelta(days=1), "act", 1)
    self.assertEqual((self.state(1)["day"], self.state(1)["slots"], self.state(1)["record"]["kills"]), (1, 1, 1))
    self.assertEqual(len(self.ranked), 30)

  def test_missed_runs_are_finished_before_the_switch(self):
    last = season.end(WORLD, FIRST)
    self.play_until(last - timedelta(days=2))
    self.played.clear()
    self.ranked.clear()
    self.assertEqual(self.run_batch(last + timedelta(days=2), "act", 1), 0)
    # 残りの行動があった回は、切り替えて保存するところまで（制限時間を超えないように）
    self.assertEqual(sorted({d for d, _ in self.played}), [last - timedelta(days=1), last])
    self.assertEqual((self.state(1)["season"], self.state(1)["day"]), (2, 0))
    self.assertEqual(self.run_batch(last + timedelta(days=2), "act", 1), 0)
    days = [last - timedelta(days=1), last, last + timedelta(days=1), last + timedelta(days=2)]
    self.assertEqual(sorted(set(self.played)), list(zip(days, (1, 1, 2, 2))))
    self.assertEqual(self.ranked, days[:3])  # 今日の番付は、番付のバッチで決める
    self.assertEqual(self.state(1)["seasons"][0]["record"]["kills"], self.kills(30))

  def kills(self, days):
    """advance の呼ばれる回数（1 行動ごとに 1 回）。"""
    return days * WORLD["season"]["actions_per_day"]

  def test_a_hero_that_fails_still_switches(self):
    last = season.end(WORLD, FIRST)
    self.play_until(last - timedelta(days=1))
    self.broken = {"h2"}
    self.assertEqual(self.run_batch(last + timedelta(days=1), "board", 0), 1)
    self.assertEqual([self.state(n)["season"] for n in (1, 2)], [2, 2])
    self.assertEqual([self.state(n)["hero"]["gold"] for n in (1, 2)], [0, 0])  # 途中まで進めた分は取り消す
    self.broken = set()
    # 切り替えのときに読めなかったもののふは、次に読めたときに、順位なしで締める
    _, stale = pair(2, 1, kills=7)
    game.save_state(stale, store.hero_state_path("h2"))
    self.assertEqual(self.run_batch(last + timedelta(days=1), "act", 1), 0)
    (done,) = self.state(2)["seasons"]
    self.assertEqual((done["rank"], done["record"]["kills"], done["end"]), (None, 7, last.isoformat()))
    self.assertEqual((self.state(2)["season"], self.state(2)["day"]), (2, 1))

  def test_a_broken_date_does_not_stop_the_switch(self):
    last = season.end(WORLD, FIRST)
    self.play_until(last)
    state = self.state(2)
    state["last_date"] = "x"
    game.save_state(state, store.hero_state_path("h2"))
    self.assertEqual(self.run_batch(last + timedelta(days=1), "board", 0), 1)
    self.assertEqual(
      [(self.state(n)["season"], self.state(n)["last_date"]) for n in (1, 2)], [(2, last.isoformat())] * 2
    )

  def test_the_season_waits_for_its_last_ranking(self):
    last = season.end(WORLD, FIRST)
    self.play_until(last - timedelta(days=1))
    self.unranked = {last}
    morning = last + timedelta(days=1)
    self.assertEqual(self.run_batch(morning, "board", 0), 1)
    self.assertEqual(season.load(), FIRST)
    self.assertEqual((self.state(1)["season"], self.state(1)["last_date"]), (1, last.isoformat()))  # 行動は保存する
    self.assertEqual(self.run_batch(morning, "act", 1), 1)
    self.assertEqual(self.state(1)["last_date"], last.isoformat())  # 決まるまで、次の日には進まない
    self.unranked = set()
    self.assertEqual(self.run_batch(morning, "act", 3), 0)
    self.assertEqual((self.state(1)["season"], self.state(1)["slots"]), (2, 2))
    self.assertEqual(self.state(1)["seasons"][0]["record"]["duel_wins"], 30 * 8)

  def test_a_new_hero_joins_the_current_season(self):
    self.run_batch(START, "all")
    self.roster(3)
    self.run_batch(START + timedelta(days=1), "all")
    self.assertEqual((self.state(3)["season"], self.state(3)["day"], self.state(3)["seasons"]), (1, 1, []))

  def test_a_game_without_seasons_goes_on(self):
    season.SEASON_PATH.unlink()
    for n in (1, 2):
      row, state = pair(n, None)
      game.save_state(state, store.hero_state_path(row["id"]))
    self.run_batch(START, "all")
    self.run_batch(START + timedelta(days=DAYS), "all")
    self.assertIsNone(self.state(1)["season"])
    self.assertEqual(self.state(1)["seasons"], [])
    self.assertFalse(season.SEASON_PATH.exists())


if __name__ == "__main__":
  unittest.main()
