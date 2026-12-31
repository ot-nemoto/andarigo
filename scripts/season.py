"""シーズンの状態（.state/season.json）・切り替え（#894）と、ゲームの初期化（#893）。

1 シーズンは season.json（world/）の season_days 日。終わると、次の実行（rpg.advance_all）が成績を締めて次のシーズンにする。
決まりは docs/SEASON.md。

初期化は、もののふ・高札・加わった記録をまっさらにして、次の朝（DAY_START_HOUR 時）から新しく始める。
GitHub の Actions の *Reset game*（.github/workflows/reset-game.yml）が動かす。初期化したことのないゲームには season.json がない。"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import UTC, date, datetime, time, timedelta

sys.path.insert(0, os.path.dirname(__file__))
import common  # noqa: E402
import game  # noqa: E402
import store  # noqa: E402
import world as W  # noqa: E402

SEASON_PATH = common.ROOT / ".state" / "season.json"
OLD_FILES = ("last-run", "heroes.json", "board.json")  # 前の形式の残り（どこからも読まない）。初期化で消す


def load() -> dict | None:
  """シーズンの状態 {"number": 何シーズン目か, "start": その 1 日目の日付（date）}。初期化したことのないゲームは None。
  速く進めるゲーム（開発。#895）には、速さ "speed"（倍）と、実際の時刻とそろえた朝の日付 "since"（date）もある（game_now）。"""
  try:
    data = json.loads(SEASON_PATH.read_text(encoding="utf-8"))
    number, start = data["number"], date.fromisoformat(data["start"])
    if type(number) is not int or number < 1:
      raise ValueError(f"number が正しくありません: {number!r}")
    clock = {}
    if "speed" in data:
      clock = {"speed": data["speed"], "since": date.fromisoformat(data["since"])}
      if type(clock["speed"]) is not int or clock["speed"] < 1:
        raise ValueError(f"speed が正しくありません: {clock['speed']!r}")
  except FileNotFoundError:
    return None
  except (ValueError, KeyError, TypeError) as e:
    raise SystemExit(f"{SEASON_PATH} が正しくありません（R2 のスナップショットから戻してください）: {e}") from e
  return {"number": number, "start": start, **clock}


def save(season: dict) -> None:
  SEASON_PATH.parent.mkdir(parents=True, exist_ok=True)
  data = {k: v.isoformat() if isinstance(v, date) else v for k, v in season.items()}
  SEASON_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def waiting(season: dict | None, today: date) -> bool:
  """初期化したあと、まだ 1 日目になっていないか（この間はゲームを進めない）。"""
  return season is not None and today < season["start"]


def seed(season: dict | None) -> str:
  """乱数の種の頭に付ける、環境の印（game.seed_key）。速く進めるゲーム（開発）だけ "develop-"。本番と同じ日付から始まっても、
  本番と違う展開にし、本番の結果を先に見せない（#917）。ほかのゲーム（本番など）は空で、種は変わらない。"""
  return "develop-" if season and "speed" in season else ""


def game_now(now: datetime, season: dict | None = None) -> datetime:
  """now（日時）の、ゲームの日時（JST）。ふつうは実際の時刻と同じ。速く進めるゲーム（season の speed）では、
  since の朝（DAY_START_HOUR 時）から speed 倍で進む（2 倍なら、朝と夕方の 6 時に 1 日が始まる。#895）。"""
  jst = now.astimezone(common.JST)
  if not season or "speed" not in season:
    return jst
  origin = datetime.combine(season["since"], time(game.DAY_START_HOUR), common.JST)
  return origin + (jst - origin) * season["speed"]


def game_today(now: datetime, season: dict | None = None) -> date:
  """now（日時）のゲームの日付。1 日は DAY_START_HOUR 時の高札で始まるので、それより前は前の日付（#609）。"""
  return (game_now(now, season) - timedelta(hours=game.DAY_START_HOUR)).date()


def next_start(now: datetime) -> date:
  """now（日時）のあと、はじめて来る朝（DAY_START_HOUR 時）に始まるゲームの日付。"""
  return game_today(now) + timedelta(days=1)


def end(world: dict, season: dict) -> date:
  """そのシーズンの最後の日。"""
  return season["start"] + timedelta(days=world["season"]["season_days"] - 1)


def following(world: dict, season: dict, today: date) -> dict:
  """season の次の、today が入るシーズン。間のシーズンをまるごと休んでいたら、その分は番号を進めない。"""
  days = world["season"]["season_days"]
  first = season["start"] + timedelta(days=days)
  return {"number": season["number"] + 1, "start": first + timedelta(days=(today - first).days // days * days)}


def label(season: dict | None, day: date) -> str:
  """「第 1 シーズン 第 12 日」（シーズンのないゲームと、始まる前は空）。"""
  if season is None or day < season["start"]:
    return ""
  return f"第 {season['number']} シーズン 第 {(day - season['start']).days + 1} 日"


def standings(states: list[dict]) -> list[tuple[int, dict]]:
  """今のシーズンの順位の順に (順位, 状態)。総当たりの勝ち数の多い順で、同じなら最後の番付が上の人が上。それも同じなら同じ順位。"""

  def key(state: dict) -> tuple:
    return -state["record"]["duel_wins"], (state.get("duel") or {}).get("rank", len(states) + 1)

  rows: list[tuple[int, dict]] = []
  for n, state in enumerate(sorted(states, key=key), 1):  # 同じ順位の中は、渡された順（名簿の順）
    rows.append((rows[-1][0] if rows and key(rows[-1][1]) == key(state) else n, state))
  return rows


def result(world: dict, season: dict, state: dict, rank: int | None, of: int | None) -> dict:
  """終わったシーズンの、もののふ 1 人の成績（状態の seasons に積む）。"""
  dates = {"start": season["start"].isoformat(), "end": end(world, season).isoformat()}
  return {
    "number": season["number"],
    **dates,
    "rank": rank,
    "of": of,
    "record": state["record"],
    "slain": state["slain"],
  }


def switch(world: dict, pairs: list[tuple[dict, dict]], old: dict, new: dict) -> None:
  """(名簿の行, 状態) の状態を、old のシーズンの成績を締めて、new のシーズンのものに書き換える。"""
  ranks = {state["id"]: rank for rank, state in standings([state for _, state in pairs])}
  for row, state in pairs:
    done = result(world, old, state, ranks[state["id"]], len(pairs))
    state_new = game.next_season(world, state, store.new_state(world, row), done, new["number"], new["start"])
    state.clear()
    state.update(state_new)


def reset(world: dict, now: datetime, speed: int = 1) -> dict:
  """ゲームを初期化して、新しいシーズンの状態を返す。名簿の全員を最初の状態にし、前の状態は読まない（壊れていても初期化できる）。
  消す前に、新しい状態をすべて作る（名簿の誤りなどで失敗したら、前の状態を変えない）。
  speed は、実際の時間の何倍で進めるか（#895。1 なら season.json に書かない）。"""
  roster = store.load_roster(world)
  states = [(row, store.new_state(world, row)) for row in roster]
  season = {"number": 1, "start": next_start(now)}
  if speed != 1:
    season |= {"speed": speed, "since": season["start"]}
  for _, state in states:
    game.begin_season(world, state, season["number"], season["start"])
  if store.HERO_DIR.is_dir():
    for path in store.HERO_DIR.glob("*.json"):
      path.unlink()
  for name in OLD_FILES:
    (SEASON_PATH.parent / name).unlink(missing_ok=True)
  for row, state in states:
    game.save_state(state, store.hero_state_path(row["id"]))
  store.save_members({row["id"]: [row["name"]] for row in roster})
  store.save_guild(game.new_guild())
  save(season)
  return season


def main() -> int:
  ap = argparse.ArgumentParser(description="ゲームを初期化する（.state/ のもののふ・高札をすべて最初に戻す）")
  ap.add_argument("--reset", action="store_true", required=True, help="初期化する（元に戻せないので、必ず付ける）")
  ap.add_argument("--speed", type=int, default=1, help="実際の時間の何倍で進めるか（既定は 1。開発は 2）")
  a = ap.parse_args()
  if a.speed < 1:
    ap.error("--speed は 1 以上にしてください")
  season = reset(W.load_world(), datetime.now(UTC), a.speed)
  print(
    f"ゲームを初期化しました。{season['start']} の {game.DAY_START_HOUR} 時から{f'、{a.speed} 倍の速さで' if a.speed > 1 else ''}始まります"
  )
  return 0


if __name__ == "__main__":
  sys.exit(main())
