"""シーズンの状態（.state/season.json）と、ゲームの初期化（#893）。

初期化は、もののふ・高札・加わった記録をまっさらにして、次の朝（DAY_START_HOUR 時）から新しく始める。
GitHub の Actions の *Reset game*（.github/workflows/reset-game.yml）が動かす。初期化したことのないゲームには season.json がない。"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import UTC, date, datetime, timedelta

sys.path.insert(0, os.path.dirname(__file__))
import common  # noqa: E402
import game  # noqa: E402
import store  # noqa: E402
import world as W  # noqa: E402

SEASON_PATH = common.ROOT / ".state" / "season.json"
OLD_FILES = ("last-run", "heroes.json", "board.json")  # 前の形式の残り（どこからも読まない）。初期化で消す


def load() -> dict | None:
  """シーズンの状態 {"number": 何シーズン目か, "start": その 1 日目の日付（date）}。初期化したことのないゲームは None。"""
  try:
    data = json.loads(SEASON_PATH.read_text(encoding="utf-8"))
    number, start = data["number"], date.fromisoformat(data["start"])
    if type(number) is not int or number < 1:
      raise ValueError(f"number が正しくありません: {number!r}")
  except FileNotFoundError:
    return None
  except (ValueError, KeyError, TypeError) as e:
    raise SystemExit(f"{SEASON_PATH} が正しくありません（R2 のスナップショットから戻してください）: {e}") from e
  return {"number": number, "start": start}


def save(season: dict) -> None:
  SEASON_PATH.parent.mkdir(parents=True, exist_ok=True)
  data = {**season, "start": season["start"].isoformat()}
  SEASON_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def waiting(season: dict | None, today: date) -> bool:
  """初期化したあと、まだ 1 日目になっていないか（この間はゲームを進めない）。"""
  return season is not None and today < season["start"]


def game_today(now: datetime) -> date:
  """now（日時）のゲームの日付。1 日は DAY_START_HOUR 時の高札で始まるので、それより前は前の日付（#609）。"""
  return (now.astimezone(common.JST) - timedelta(hours=game.DAY_START_HOUR)).date()


def next_start(now: datetime) -> date:
  """now（日時）のあと、はじめて来る朝（DAY_START_HOUR 時）に始まるゲームの日付。"""
  return game_today(now) + timedelta(days=1)


def reset(world: dict, now: datetime) -> dict:
  """ゲームを初期化して、新しいシーズンの状態を返す。名簿の全員を最初の状態にし、前の状態は読まない（壊れていても初期化できる）。
  消す前に、新しい状態をすべて作る（名簿の誤りなどで失敗したら、前の状態を変えない）。"""
  roster = store.load_roster(world)
  states = [(row, store.new_state(world, row)) for row in roster]
  season = {"number": 1, "start": next_start(now)}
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
  ap.parse_args()
  season = reset(W.load_world(), datetime.now(UTC))
  print(f"ゲームを初期化しました。{season['start']} の {game.DAY_START_HOUR} 時から始まります")
  return 0


if __name__ == "__main__":
  sys.exit(main())
