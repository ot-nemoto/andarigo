#!/usr/bin/env python3
"""テキスト RPG。もののふ（最大 store.MAX_HEROES 人）を 1 日分ずつ進め、毎日の終わりに総当たりの番付を決める。

もののふは名簿（world/roster.json）に書いて投入する（登録・引退の操作はない。名簿に足したもののふは、次の毎日の実行で加わる。#328）。世界（MAP・物の怪・依頼）は world/ の下のデータで、
1 日分の進め方は game.py にある。もののふは毎日、決まった回数だけ行動し、町の口入れ屋の依頼をこなしてお金を貯め、道場でスキルを学ぶ。
workflow が動かなかった日があれば、次の実行で最大 CATCH_UP_DAYS 日分までさかのぼって進める。

毎日の実行は、高札（6 時）・糶（12・18・0 時）・行動・番付（2 時）の別々のバッチで動く（--batch。#609・#610）。
ゲームの 1 日は 6 時の高札で始まるので、0〜5 時の実行は前の日付の 1 日に入る（game_today）。

状態は .state/heroes/<id>.json（もののふごとの状態）に保存し、
番付・もののふごとの詳細（能力・スキル・日誌）・絵図は、サイト（scripts/website.py）で見る。
状態は workflow が Cloudflare R2 から取得し、R2 に保存する。
乱数は「日付＋もののふの ID」を種にするので、同じ日に何度実行しても結果は同じ（その日の分が処理済みなら進めない）。

使い方:
  python scripts/rpg.py                          # 高札・糶・行動・番付をまとめて、名簿のもののふを全員 1 日分進める
  python scripts/rpg.py --batch board            # 高札の貼り替えと糶だけ（ほかに auction・act・duel）
  python scripts/rpg.py --dry-run --actions 4    # 記録せずに 1 日分を試す
"""

from __future__ import annotations

import argparse
import copy
import os
import random
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, os.path.dirname(__file__))
import common  # noqa: E402
import game  # noqa: E402
import mapsvg  # noqa: E402
import store  # noqa: E402
import view  # noqa: E402
import world as W  # noqa: E402

CATCH_UP_DAYS = 7  # 実行されなかった日をさかのぼって進める最大の日数
DAY_START_HOUR = 6  # ゲームの 1 日が始まる時刻（JST。高札を貼り替える時刻。#609）
# 毎日の実行のバッチ（#610）。all は全部をまとめて動かす（試すとき・手で動かすとき）
BATCHES = {
  "all": "高札・糶・行動・番付をまとめて",
  "board": "高札の貼り替えと糶（6 時）",
  "auction": "残っている依頼の糶（12・18・0 時）",
  "act": "行動（その日の糶が済んでいなければ、先に糶をする）",
  "duel": "総当たりの番付（2 時）",
}


def load_world() -> dict:
  return W.load_world()


# ---- 確認用の地図 -----------------------------------------------------------------


def write_map_grid(world: dict, out: str) -> int:
  """座標の目盛りと場所の ID を重ねた確認用の地図を out に書き出す（pos を決めるときに使う。コミットしない）。"""
  svg = mapsvg.render(world, store.current_entries(world), grid=True)
  if svg is None:
    raise SystemExit("world/map.json に layout がないので、地図を描けません")
  Path(out).write_text(svg, encoding="utf-8")
  print(f"{out} を書き出しました（ブラウザで開いて、場所の pos を決めるのに使ってください）")
  return 0


# ---- 実行 ---------------------------------------------------------------------------
def pending_days(state: dict, today: date) -> list[date]:
  """進める日の一覧（古い順）。last_date の翌日から today まで、最大 CATCH_UP_DAYS 日。"""
  if state["last_date"] is None:
    return [today]
  first = max(date.fromisoformat(state["last_date"]) + timedelta(days=1), today - timedelta(days=CATCH_UP_DAYS - 1))
  return [first + timedelta(days=i) for i in range((today - first).days + 1)]


def game_today(now: datetime) -> date:
  """now（日時）のゲームの日付。1 日は DAY_START_HOUR 時の高札で始まるので、それより前は前の日付（#609）。"""
  return (now.astimezone(common.JST) - timedelta(hours=DAY_START_HOUR)).date()


def day_order(loaded: dict, day: date, skip=(), every: bool = False) -> list[str]:
  """日付 day に進めるもののふを、その日の順番に混ぜて返す（every なら、進める日に関わらず全員。試すとき）。
  糶と行動で同じ順番にする（高札・行動を別のバッチにしても、まとめたときと同じ結果になるように。#610）。"""
  order = [hid for hid, (_, _, ds) in loaded.items() if (day in ds or every) and hid not in skip]
  random.Random(f"order-{day.isoformat()}").shuffle(order)
  return order


def hold_auction(world: dict, loaded: dict, day: date, guild: dict, order: list[str]) -> bool:
  """糶: 町にいるもののふが、その日の依頼をくじで決める（#426）。結果は guild["auction"] に日付つきで残す（#610）。
  できなければ結果を消して False（その日は早い者勝ちで進める）。"""
  try:
    game.morning_auction(world, guild, day, {hid: loaded[hid][1] for hid in order}, order)
    return True
  except Exception as e:  # noqa: BLE001  失敗はもののふごとに扱う（糶に出られなかったもののふは、自分の番で失敗する）
    guild.pop("auction", None)
    common.warn(f"{day.isoformat()} の糶ができませんでした（その日は早い者勝ち）: {e}")
    return False


def auction_done(guild: dict, day: date) -> bool:
  """日付 day の糶が済んでいるか（高札・糶のバッチで済ませた結果が残っている）。"""
  auction = guild.get("auction")
  return isinstance(auction, dict) and auction.get("date") == day.isoformat()


def open_board(world: dict, loaded: dict, today: date, guild: dict, repost: bool) -> bool:
  """高札・糶のバッチ。repost なら全部の町の高札を貼り替えてから（6 時）、そうでなければ残っている依頼で（12・18・0 時）糶をする。
  糶に出るのは、今日の分をまだ進めていない、町にいるもののふ。糶ができなければ False。
  今日より前の日をさかのぼって進めるもののふがいれば、何もしない（その日を前の日の高札で進めるよう、行動のバッチに任せる）。"""
  if any(d < today for _, _, ds in loaded.values() for d in ds):
    print("さかのぼって進めるもののふがいるので、高札・糶は行動のバッチでまとめて行います")
    return True
  if repost:
    game.refresh_guild(world, guild, today)
  return hold_auction(world, loaded, today, guild, day_order(loaded, today))


def rank_day(world: dict, states: list[dict], day: date) -> bool:
  """日付 day の総当たりの番付（その日を進めたもののふだけ）。決められなければ False（冒険の進みは残す）。"""
  try:
    game.duel_ranking(world, states, day)
    return True
  except Exception as e:  # noqa: BLE001
    common.warn(f"{day.isoformat()} の総当たりの番付を決められませんでした: {e}")
    return False


def advance_heroes(
  world: dict, loaded: dict, today: date, actions: int | None, guild: dict, batch: str = "all"
) -> dict:
  """もののふたちを 1 日ずつそろえて進める（loaded はもののふの ID → (名簿の行, 状態, 進める日)）。
  口入れ屋の依頼は、もののふを進める前に糶で決める（#426。高札・糶のバッチで済んでいれば、その結果を使う。#610）。
  もののふを進める順番は日ごとに混ぜる。進めた日の総当たりの番付は、batch が all なら毎日、act なら今日より前の日
  （さかのぼって進めた日）だけ決める（今日の番付は番付のバッチ）。
  進められなかったもののふは、その日以降は進めない。戻り値は失敗したもののふの ID → エラー。"""
  errors: dict = {}
  days = sorted({d for _, _, ds in loaded.values() for d in ds})
  if actions is not None:  # 試すとき: 今日の分だけ、指定した回数で進める
    days = [today] if days else []
  for day in days:
    order = day_order(loaded, day, errors, every=actions is not None)
    if not auction_done(guild, day):
      hold_auction(world, loaded, day, guild, order)
    done = []
    for hid in order:
      _, state, _ = loaded[hid]
      before = copy.deepcopy(guild)  # 失敗したら、そのもののふが高札に加えた変更も取り消す
      try:
        game.advance(world, state, day, actions, guild)
        done.append(state)
      except (Exception, SystemExit) as e:  # noqa: BLE001  もののふごとに失敗を隔離する
        errors[hid] = e
        guild.clear()
        guild.update(before)
    if batch == "all" or day < today:
      rank_day(world, done, day)
  return errors


def advance_all(world: dict, today: date, actions: int | None, dry_run: bool, batch: str = "all") -> int:
  """名簿のもののふを、batch（BATCHES）のとおりに進めて、状態を保存する（番付・詳細・絵図はサイトで見る）。
  名簿に足したもののふは、ここで状態を作って加える（その日から進む）。
  1 人が失敗しても残りは続け、1 つでも失敗したら終了コード 1。"""
  roster = store.load_roster(world)
  stray = store.stray_states(roster)
  if stray:  # 引退はない。名簿から消すと、そのもののふの依頼や記録の扱いが決まらないので止める
    raise SystemExit(
      f"名簿（world/roster.json）にないもののふの状態があります: {', '.join(stray)}。名簿に戻してください"
    )
  if not roster:
    print("名簿にもののふがいません（world/roster.json に書きます）")
    return 0
  failed, loaded = 0, {}

  def fail(hero: dict, e: BaseException) -> None:
    nonlocal failed
    failed += 1
    common.warn(f"{hero['name']}（{hero['id']}）を進められませんでした: {e}")

  # 加わったもののふ（members）に状態がなければ、作り直さずに失敗にする（取得やマージで消えた。育成を失わない）
  members = store.load_members()
  states = []
  for hero in roster:
    path = store.hero_state_path(hero["id"])
    try:
      if path.exists():
        states.append((hero, game.load_state(world, path, hero["id"], hero["name"])))
      elif hero["id"] in members:
        raise SystemExit(
          f"{path} がありません（加わったもののふの状態が消えています。R2 のスナップショットから戻してください）"
        )
      else:
        states.append((hero, store.new_state(world, hero)))
        print(f"{hero['name']}（{hero['id']}）が名簿から加わりました")
    except (Exception, SystemExit) as e:  # noqa: BLE001
      fail(hero, e)
  # 前の名前を今の名前にする対応（この実行で加わるもののふも入れる。記録に残すのは、状態を保存できたもののふだけ）
  existing = {hero["id"] for hero in roster if store.hero_state_path(hero["id"]).exists()}
  names = copy.deepcopy(members)
  store.record_names(names, roster, {hero["id"] for hero, _ in states})
  rename = store.renamer(names, roster)
  for hero, state in states:
    try:  # 名前は名簿のもの。日誌に残る前の名前も今の名前にする
      store.apply_roster(world, hero, state, rename)
      loaded[hero["id"]] = (hero, state, pending_days(state, today))
    except (Exception, SystemExit) as e:  # noqa: BLE001
      fail(hero, e)
  # 気質を、名簿のもののふの間でそろえて配る（まだ配っていないもののふだけ。#564）
  game.deal_tempers(world, [st for _, st, _ in loaded.values()])
  guild = store.load_guild()
  errors: dict = {}
  if batch in ("board", "auction"):
    failed += not open_board(world, loaded, today, guild, repost=batch == "board")
  elif batch == "duel":
    failed += not rank_day(world, [st for _, st, _ in loaded.values() if st["last_date"] == today.isoformat()], today)
  else:
    errors = advance_heroes(world, loaded, today, actions, guild, batch)
  # 読めなかった・進められなかったもののふの依頼は残す（名簿にない ID が持っていた依頼は、翌日の朝に受付中に戻す）
  game.release_orphans(
    guild,
    {hid: st for hid, (_, st, _) in loaded.items()},
    keep={h["id"] for h in roster if h["id"] not in loaded} | set(errors),
  )
  for hero in roster:
    if hero["id"] not in loaded:
      continue
    if hero["id"] in errors:
      fail(hero, errors[hero["id"]])
      continue
    _, state, days = loaded[hero["id"]]
    if not days and batch in ("all", "act"):
      print(f"{hero['name']}: {today} の分は処理済みのため進めません")
    try:
      if not dry_run:  # 進めていなくても保存する（名簿で変えた名前を状態にも残す）
        game.save_state(state, store.hero_state_path(hero["id"]))
        existing.add(hero["id"])
      if batch in ("all", "act"):
        print(view.build_text(world, state))
    except (Exception, SystemExit) as e:  # noqa: BLE001
      fail(hero, e)
  if not dry_run:
    store.save_guild(guild)
    # 状態があるもののふだけを記録する（失敗したもののふの日誌の前の名前も、次に読んだときに置き換えられる）
    store.record_names(members, roster, existing)
    store.save_members(members)
  return 1 if failed else 0


def main() -> int:
  ap = argparse.ArgumentParser()
  ap.add_argument("--dry-run", action="store_true", help="状態を保存しない")
  ap.add_argument("--date", help=f"進める日付（既定は今のゲームの日付。JST の {DAY_START_HOUR} 時より前は前の日付）")
  ap.add_argument(
    "--batch",
    choices=BATCHES,
    default="all",
    help="動かすバッチ: " + "・".join(f"{k}（{v}）" for k, v in BATCHES.items()),
  )
  ap.add_argument(
    "--actions", type=int, help="その日の行動回数を指定する（試すとき用。ふだんは season.json の actions_per_day）"
  )
  ap.add_argument(
    "--map-grid", metavar="OUT.svg", help="座標の目盛りを重ねた確認用の地図を書き出す（pos を決めるときに使う）"
  )
  a = ap.parse_args()
  if a.map_grid and (a.dry_run or a.date or a.actions is not None or a.batch != "all"):
    ap.error("--map-grid は --dry-run / --date / --actions / --batch と一緒に指定できません")
  if a.actions is not None and a.batch not in ("all", "act"):
    ap.error("--actions は --batch all か act のときだけ指定できます")

  world = load_world()
  if a.map_grid:
    return write_map_grid(world, a.map_grid)
  today = date.fromisoformat(a.date) if a.date else game_today(datetime.now(UTC))
  return advance_all(world, today, a.actions, a.dry_run, a.batch)


if __name__ == "__main__":
  sys.exit(main())
