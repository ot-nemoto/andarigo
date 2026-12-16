#!/usr/bin/env python3
"""テキスト RPG。もののふ（最大 store.MAX_HEROES 人）を 1 日分ずつ進め、毎日の終わりに総当たりの番付を決める。

もののふは名簿（world/roster.json）に書いて投入する（登録・引退の操作はない。名簿に足したもののふは、次の毎日の実行で加わる。#328）。世界（MAP・物の怪・依頼）は world/ の下のデータで、
1 日分の進め方は game.py にある。もののふは毎日、決まった回数だけ行動し、町の口入れ屋の依頼をこなしてお金を貯め、道場でスキルを学ぶ。
workflow が動かなかった日があれば、次の実行で最大 CATCH_UP_DAYS 日分までさかのぼって進める。

状態は .state/heroes/<id>.json（もののふごとの状態）に保存し、
番付・もののふごとの詳細（能力・スキル・日誌）・絵図は、サイト（scripts/website.py）で見る。
状態は workflow が Cloudflare R2 から取得し、R2 に保存する。
乱数は「日付＋もののふの ID」を種にするので、同じ日に何度実行しても結果は同じ（その日の分が処理済みなら進めない）。

使い方:
  python scripts/rpg.py                          # 名簿のもののふを全員 1 日分進める（毎日の workflow）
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


def advance_heroes(world: dict, loaded: dict, today: date, actions: int | None, guild: dict) -> dict:
  """もののふたちを 1 日ずつそろえて進める（loaded はもののふの ID → (名簿の行, 状態, 進める日)）。
  口入れ屋の依頼は、毎朝、もののふを進める前に糶で決める（#426）。もののふを進める順番は日ごとに混ぜる。
  その日を進め終えたら、全員の総当たりで番付を決める（その日に進めたもののふだけ）。
  進められなかったもののふは、その日以降は進めない。戻り値は失敗したもののふの ID → エラー。"""
  errors: dict = {}
  days = sorted({d for _, _, ds in loaded.values() for d in ds})
  if actions is not None:  # 試すとき: 今日の分だけ、指定した回数で進める
    days = [today] if days else []
  for day in days:
    order = [hid for hid, (_, _, ds) in loaded.items() if (day in ds or actions is not None) and hid not in errors]
    random.Random(f"order-{day.isoformat()}").shuffle(order)
    try:  # 朝の糶: 町にいるもののふが、その日の依頼をくじで決める（#426）
      game.morning_auction(world, guild, day, {hid: loaded[hid][1] for hid in order}, order)
    except Exception as e:  # noqa: BLE001  糶ができなくても、その日は早い者勝ちで進める（失敗はもののふごとに扱う）
      guild.pop("auction", None)
      common.warn(f"{day.isoformat()} の朝の糶ができませんでした（その日は早い者勝ち）: {e}")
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
    try:
      game.duel_ranking(world, done, day)
    except Exception as e:  # noqa: BLE001  番付が決められなくても、冒険の進みは残す
      common.warn(f"{day.isoformat()} の総当たりの番付を決められませんでした: {e}")
    try:
      game.team_battle(world, done, day)
    except Exception as e:  # noqa: BLE001  団体戦ができなくても、冒険の進みは残す
      common.warn(f"{day.isoformat()} の団体戦ができませんでした: {e}")
  guild.pop("auction", None)  # 朝の糶の結果は保存しない（#426）
  return errors


def advance_all(world: dict, today: date, actions: int | None, dry_run: bool) -> int:
  """名簿のもののふを全員進めて、状態を保存する（番付・詳細・絵図はサイトで見る）。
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
  errors = advance_heroes(world, loaded, today, actions, guild)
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
    if not days:
      print(f"{hero['name']}: {today} の分は処理済みのため進めません")
    try:
      if not dry_run:  # 進めていなくても保存する（名簿で変えた名前を状態にも残す）
        game.save_state(state, store.hero_state_path(hero["id"]))
        existing.add(hero["id"])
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
  ap.add_argument("--date", help="進める日付（既定は今日の JST）")
  ap.add_argument(
    "--actions", type=int, help="その日の行動回数を指定する（試すとき用。ふだんは season.json の actions_per_day）"
  )
  ap.add_argument(
    "--map-grid", metavar="OUT.svg", help="座標の目盛りを重ねた確認用の地図を書き出す（pos を決めるときに使う）"
  )
  a = ap.parse_args()
  if a.map_grid and (a.dry_run or a.date or a.actions is not None):
    ap.error("--map-grid は --dry-run / --date / --actions と一緒に指定できません")

  world = load_world()
  if a.map_grid:
    return write_map_grid(world, a.map_grid)
  today = date.fromisoformat(a.date) if a.date else datetime.now(UTC).astimezone(common.JST).date()
  return advance_all(world, today, a.actions, a.dry_run)


if __name__ == "__main__":
  sys.exit(main())
