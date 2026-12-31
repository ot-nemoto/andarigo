#!/usr/bin/env python3
"""テキスト RPG。もののふ（最大 store.MAX_HEROES 人）を 1 日分ずつ進め、1 日に 1 回（バッチで動かすときは、その日の 10 回目の行動のあと）総当たりの番付を決める。

もののふは名簿（world/roster.json）に書いて投入する（登録・引退の操作はない。名簿に足したもののふは、次の毎日の実行で加わる。#328）。世界（MAP・物の怪・依頼）は world/ の下のデータで、
1 日分の進め方は game.py にある。もののふは毎日、決まった回数だけ行動し、町の口入れ屋の依頼をこなしてお金を貯め、道場でスキルを学ぶ。
workflow が動かなかった日があれば、次の実行で最大 CATCH_UP_DAYS 日分までさかのぼって進める。

毎日の実行は、高札の張り出し（6・12・18・0 時）・行動（7 時から 2 時間ごと。行動の前に糶をする）・番付（2 時）の別々のバッチで動く（--batch。#609〜#612）。
ゲームの 1 日は 6 時の高札で始まるので、0〜5 時の実行は前の日付の 1 日に入る（game_today）。
行動は 1 日 actions_per_day 回（7・9・…・5 時）で、行動のバッチは、その時刻までに済ませるはずの回まで進める（due_slots）。

状態は .state/heroes/<id>.json（もののふごとの状態）に保存し、
番付・もののふごとの詳細（能力・スキル・日誌）・絵図は、サイト（scripts/website.py）で見る。
状態は workflow が Cloudflare R2 から取得し、R2 に保存する。
乱数は「日付＋もののふの ID」を種にするので、同じ日に何度実行しても結果は同じ（その日の分が処理済みなら進めない）。

使い方:
  python scripts/rpg.py                          # 高札・糶・行動・番付をまとめて、名簿のもののふを全員 1 日分進める
  python scripts/rpg.py --batch board            # 高札の張り出しだけ（ほかに act・duel）
  python scripts/rpg.py --batch act --date 2026-12-01 --hour 13   # その日の 13 時の行動のバッチを試す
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
import season  # noqa: E402
import store  # noqa: E402
import view  # noqa: E402
import world as W  # noqa: E402

CATCH_UP_DAYS = 7  # 実行されなかった日をさかのぼって進める最大の日数
DAY_START_HOUR = game.DAY_START_HOUR  # ゲームの 1 日が始まる時刻（JST。1 回目の張り出し。#609）
SLOT_HOURS = game.SLOT_HOURS  # 行動の間の時間（#611）
# 毎日の実行のバッチ（#610）。all は全部をまとめて動かす（試すとき・手で動かすとき）
BATCHES = {
  "all": "高札・糶・行動・番付をまとめて",
  "board": "高札の張り出し（6・12・18・0 時）",
  "act": "行動（その時刻までの回まで。行動ごとに、先に糶をする）",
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
def pending_days(world: dict, state: dict, today: date, upto: int | None = None) -> dict[date, int]:
  """進める日と、その日の何回目まで進めるか（古い順。#611）。今日は upto 回目まで（省くと 1 日の終わりまで）、
  前の日は終わりまで。last_date の日に残っている行動から、最大 CATCH_UP_DAYS 日。済んでいる日は入れない。"""
  total = world["season"]["actions_per_day"]
  upto = total if upto is None else upto
  if state["last_date"] is None:
    return {today: upto} if upto > 0 else {}
  last = date.fromisoformat(state["last_date"])
  first = last if state["slots"] < total else last + timedelta(days=1)
  first = max(first, today - timedelta(days=CATCH_UP_DAYS - 1))
  days = {}
  for i in range((today - first).days + 1):
    d = first + timedelta(days=i)
    target = upto if d == today else total
    if game.slots_done(state, d) < target:
      days[d] = target
  return days


def hours_into_day(now: datetime, current: dict | None = None) -> int:
  """now（日時）が、ゲームの 1 日の始まり（DAY_START_HOUR 時）から何時間目か（0〜23。ゲームの時計で数える。season.game_now）。"""
  return (season.game_now(now, current) - timedelta(hours=DAY_START_HOUR)).hour


def due_slots(world: dict, hours: int) -> int:
  """1 日の始まりから hours 時間目までに済ませる行動の数（7 時に 1 回目、そのあと SLOT_HOURS 時間ごと。#611）。"""
  return max(0, min(world["season"]["actions_per_day"], (hours - 1) // SLOT_HOURS + 1))


def posting_at(world: dict, hours: int) -> int:
  """1 日の始まりから hours 時間目の張り出しが、その日の何回目（0 から）か。張り出しは 1 回目の行動の前と、そのあと
  actions_per_auction 回の行動ごと（6・12・18・0 時。#612）。"""
  return min(hours // (SLOT_HOURS * game.auction_period(world)), game.postings_per_day(world) - 1)


def day_order(world: dict, loaded: dict, day: date) -> list[str]:
  """日付 day の、もののふを進める順番（名簿の全員を、日ごとに混ぜる）。糶と行動、どのバッチでも同じ順番にする
  （バッチを分けても、まとめたときと同じ結果になるように。#610・#611）。"""
  order = sorted(loaded)
  random.Random(game.seed_key(world, f"order-{day.isoformat()}")).shuffle(order)
  return order


def hold_auction(world: dict, loaded: dict, day: date, guild: dict, order: list[str], slot: int = 0) -> bool:
  """糶: 町にいるもののふが、依頼をくじで決める（#426。行動ごと。#612）。結果は guild["auction"] に日付と行動の回つきで残す。
  できなければ結果を消して False（その行動は早い者勝ちで進める）。"""
  try:
    game.auction_for_slot(world, guild, day, {hid: loaded[hid][1] for hid in order}, order, slot)
    return True
  except Exception as e:  # noqa: BLE001  失敗はもののふごとに扱う（糶に出られなかったもののふは、自分の番で失敗する）
    guild.pop("auction", None)
    common.warn(f"{day.isoformat()} の {slot + 1} 回目の行動の前の糶ができませんでした（その行動は早い者勝ち）: {e}")
    return False


def auction_done(guild: dict, day: date, slot: int = 0) -> bool:
  """日付 day の slot 回目の行動の前の糶が済んでいるか。"""
  auction = guild.get("auction")
  return isinstance(auction, dict) and auction.get("date") == day.isoformat() and auction.get("slot") == slot


def open_board(world: dict, loaded: dict, today: date, guild: dict, period: int) -> bool:
  """張り出しのバッチ（6・12・18・0 時。#612）。全部の町の高札を、その日の period 回目の張り出しにする
  （loaded の進める日は、この張り出しの回の始めまで）。糶は行動のバッチでする。
  この回より前の行動が残るもののふがいれば、何もしない（行動のバッチが、前の回から順に張り出しと行動をまとめて行う。
  前の回を、あとの回の高札で進めないため）。"""
  if any(ds for _, _, ds in loaded.values()):
    print("前の行動が残っているもののふがいるので、張り出しは行動のバッチでまとめて行います")
    return True
  game.refresh_guild(world, guild, today, None, period)
  return True


def rank_day(world: dict, states: list[dict], day: date) -> bool:
  """日付 day の総当たりの番付（その日を進めたもののふだけ）。決められなければ False（冒険の進みは残す）。"""
  try:
    game.duel_ranking(world, states, day)
    return True
  except Exception as e:  # noqa: BLE001
    common.warn(f"{day.isoformat()} の総当たりの番付を決められませんでした: {e}")
    return False


def rank_missed_days(world: dict, loaded: dict, today: date, since: date | None = None) -> bool:
  """前の日の番付が抜けていれば決める（番付のバッチが失敗した・抜けたとき。#645）。
  最後に進めた日が今日より前で、その日の行動が終わっていて、その日の番付がまだのもののふを、その日ごとに番付する
  （行動が残っている日は、行動のバッチがさかのぼって進めたときに決める）。決められなかった日があれば False。
  since（今のシーズンの 1 日目）より前の日は決めない（切り替えた状態は、1 日目の前の日を済ませたことになっている。#894）。"""
  total = world["season"]["actions_per_day"]
  days: dict[str, list[dict]] = {}
  for _, state, _ in loaded.values():
    last = state["last_date"]
    if since and last and last < since.isoformat():
      continue
    if last and last < today.isoformat() and state["slots"] >= total:
      days.setdefault(last, []).append(state)
  ok = True
  for day, states in sorted(days.items()):
    if len(states) < 2 or any((st.get("duel") or {}).get("date") == day for st in states):
      continue
    print(f"{day} の番付が抜けていたので決めます")
    ok = rank_day(world, states, date.fromisoformat(day)) and ok
  return ok


def advance_heroes(
  world: dict, loaded: dict, today: date, actions: int | None, guild: dict, batch: str = "all"
) -> dict:
  """もののふたちを、日と行動の回ごとにそろえて進める（loaded はもののふの ID → (名簿の行, 状態, {進める日: その日の何回目まで})）。
  行動の回ごとに、先に糶で依頼を決める（#426。行動ごと。#612）。
  進めた日の総当たりの番付は、batch が all なら毎日、act なら今日より前の日（さかのぼって進めた日）だけ決める
  （今日の番付は番付のバッチ）。進められなかったもののふは、そのあとは進めない。戻り値は失敗したもののふの ID → エラー。"""
  errors: dict = {}
  days = sorted({d for _, _, ds in loaded.values() for d in ds})
  trial = actions is not None
  if trial:  # 試すとき: 今日の分だけ、指定した回数で進める
    days = [today] if days else []
  total = world["season"]["actions_per_day"] if actions is None else actions
  for day in days:
    target = {hid: (total if trial else ds.get(day, 0)) for hid, (_, _, ds) in loaded.items()}
    for slot in range(total):
      end = slot + 1
      order = [
        hid
        for hid in day_order(world, loaded, day)
        if hid not in errors
        and (day in loaded[hid][2] or trial)
        and game.slots_done(loaded[hid][1], day) < min(end, target[hid])
      ]
      if not order:
        continue
      if not auction_done(guild, day, slot):
        # 糶の前に、その回の張り出しにする
        game.refresh_guild(world, guild, day, None, slot // game.auction_period(world))
        hold_auction(world, loaded, day, guild, order, slot)
      try:  # この行動で「戦い」の段にいる大物・主の組は、組の今の生命で戦う（#606。失敗したら、それぞれひとりで挑む）
        game.party_fights(world, {hid: loaded[hid][1] for hid in order}, day, slot)
      except Exception as e:  # noqa: BLE001
        common.warn(
          f"{day.isoformat()} の {slot + 1} 回目の行動の前に、組の戦いを決められませんでした（ひとりずつ挑む）: {e}"
        )
      for hid in order:
        _, state, _ = loaded[hid]
        before = copy.deepcopy(guild)  # 失敗したら、そのもののふが高札に加えた変更も取り消す
        try:
          game.advance(world, state, day, actions, guild, min(end, target[hid]))
        except (Exception, SystemExit) as e:  # noqa: BLE001  もののふごとに失敗を隔離する
          errors[hid] = e
          guild.clear()
          guild.update(before)
    moved = [st for hid, (_, st, _) in loaded.items() if hid not in errors and st["last_date"] == day.isoformat()]
    # 今日より前の日の番付は、番付のバッチ（2 時）で済んでいなければ決める（日誌に番付の行を 2 つ書かない）
    ranked = any((st.get("duel") or {}).get("date") == day.isoformat() for st in moved)
    if batch == "all" or (day < today and not ranked):
      rank_day(world, moved, day)
  return errors


def close_season(
  world: dict, pairs: list[tuple[dict, dict]], current: dict, today: date, guild: dict
) -> tuple[dict, bool, bool]:
  """終わったシーズン current を締めて、today の入るシーズンに切り替える（#894）。pairs の状態・current・guild を書き換える。
  最後の日までの行動と番付が残っていれば、先に済ませる。残りの行動を進められなかったもののふは、進める前の状態で締める。
  最後の日の番付が決められなければ、切り替えない（次の実行でやり直す。順位が欠けたまま残らないように）。
  戻り値は (進められなかったもののふの ID → エラー, 残りの行動を進めたか, 番付がすべて決まったか)。"""
  last, start = season.end(world, current), current["start"]
  before = [(row, state) for row, state in pairs if state["season"] == current["number"]]
  loaded, errors = {}, {}
  for row, state in before:
    try:
      loaded[row["id"]] = (row, state, pending_days(world, state, last))
    except (Exception, SystemExit) as e:  # noqa: BLE001  もののふごとに失敗を隔離する
      errors[row["id"]] = e
  ok = rank_missed_days(world, loaded, last, start)
  caught_up = any(days for _, _, days in loaded.values())
  if caught_up:
    kept = {hid: copy.deepcopy(state) for hid, (_, state, _) in loaded.items()}
    stopped = advance_heroes(world, loaded, last, None, guild, "act")
    for hid in stopped:
      loaded[hid][1].clear()
      loaded[hid][1].update(kept[hid])
    errors |= stopped
  if not rank_missed_days(world, loaded, last + timedelta(days=1), start):  # 最後の日の番付
    common.warn(f"第 {current['number']} シーズンの最後の番付が決まらないので、切り替えずに次の実行でやり直します")
    return errors, caught_up, False
  new = season.following(world, current, today)
  season.switch(world, before, current, new)
  guild.clear()
  guild.update(game.new_guild())
  print(f"第 {current['number']} シーズンを締め、第 {new['number']} シーズン（{new['start']} から）にしました")
  current.update(new)
  return errors, caught_up, ok


def join_season(world: dict, pairs: list[tuple[dict, dict]], current: dict) -> None:
  """今のシーズンの状態でないもののふを、今のシーズンに入れる（#894）。名簿に足したばかりなら番号を付けるだけ。
  前のシーズンのまま残っていれば（切り替えのときに読めなかった）、順位なしで締める。"""
  for row, state in pairs:
    if state["season"] is None:
      state["season"] = current["number"]
    elif state["season"] < current["number"]:
      days = timedelta(days=world["season"]["season_days"])
      gap = current["number"] - state["season"]
      old = {"number": state["season"], "start": current["start"] - days * gap}
      done = season.result(world, old, state, None, None)
      new = game.next_season(world, state, store.new_state(world, row), done, current["number"], current["start"])
      state.clear()
      state.update(new)


GOALS_PER_RUN = 5  # 1 回の実行で目標の戦法を決める人数（1 人に 30 秒ほど。残りは次の実行で決める。#776・#862）


def advance_all(
  world: dict, today: date, actions: int | None, dry_run: bool, batch: str = "all", hours: int = 23
) -> int:
  """名簿のもののふを、batch（BATCHES）のとおりに進めて、状態を保存する（番付・詳細・絵図はサイトで見る）。
  hours は、ゲームの 1 日の始まりから何時間目の実行か（行動のバッチが進める回と、糶のバッチの回を決める）。
  名簿に足したもののふは、ここで状態を作って加える（その日から進む）。
  1 人が失敗しても残りは続け、1 つでも失敗したら終了コード 1。"""
  current = season.load()
  if season.waiting(current, today):
    print(f"初期化したゲームは {current['start']} の {DAY_START_HOUR} 時から始まるので、まだ進めません")
    return 0
  world = {**world, "seed": season.seed(current)}  # 開発は、本番と違う展開にする（#917）
  roster = store.load_roster(world)
  stray = store.stray_states(roster)
  if stray:  # 引退はない。名簿から消すと、そのもののふの依頼や記録の扱いが決まらないので止める
    raise SystemExit(
      f"名簿（world/roster.json）にないもののふの状態があります: {', '.join(stray)}。名簿に戻してください"
    )
  if not roster:
    print("名簿にもののふがいません（world/roster.json に書きます）")
    return 0
  failed, ready, loaded = 0, [], {}
  period = posting_at(world, hours)
  upto = {  # 進める日の、その日の何回目まで（張り出しは、その回の始めまでに済ませているはずの行動）
    "all": None,
    "act": due_slots(world, hours),
    "board": period * game.auction_period(world),
    "duel": None,
  }[batch]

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
  undecided = [state for _, state in states if state["goals"] is None][:GOALS_PER_RUN]
  for hero, state in states:
    try:  # 名前は名簿のもの。日誌に残る前の名前も今の名前にする
      store.apply_roster(world, hero, state, rename)
      if any(state is x for x in undecided):  # 目標の戦法（もとの能力だけで決まるので、1 度だけ）
        state["goals"] = game.choose_goals(world, state)
      ready.append((hero, state))
    except (Exception, SystemExit) as e:  # noqa: BLE001
      fail(hero, e)
  guild = store.load_guild()
  for eid in game.prune_guild(world, guild):  # 今の地図に合わない依頼は、糶より前に取り下げる（#714）
    print(f"今の決まりに合わない依頼 {eid} を高札から取り下げました")
  closing = False  # シーズンの切り替えだけで終える（残りの行動と今日の行動を 1 回でまとめると、実行の制限時間を超える）
  if current:
    if today > season.end(world, current):
      by_id, number = {hero["id"]: hero for hero, _ in ready}, current["number"]
      stopped, caught_up, ranked = close_season(world, ready, current, today, guild)
      for hid, e in stopped.items():
        fail(by_id[hid], e)
      failed += not ranked
      closing = caught_up or current["number"] == number
    join_season(world, ready, current)
  for hero, state in ready:
    try:
      loaded[hero["id"]] = (hero, state, {} if closing else pending_days(world, state, today, upto))
    except (Exception, SystemExit) as e:  # noqa: BLE001
      fail(hero, e)
  errors: dict = {}
  if actions is None and not closing:  # 前の日の番付が抜けていれば、先に決める（試すときは除く。#645）
    failed += not rank_missed_days(world, loaded, today, current and current["start"])
  if closing:
    print("シーズンの切り替えまでで終えます（今日の分は、次の行動のバッチが進めます）")
  elif batch == "board":
    failed += not open_board(world, loaded, today, guild, period)
  elif batch == "duel":
    moved = [st for _, st, _ in loaded.values() if st["last_date"] == today.isoformat()]
    # その日の番付が済んでいれば決め直さない（日誌に番付の行を 2 つ書かない。#622）
    if any((st.get("duel") or {}).get("date") == today.isoformat() for st in moved):
      print(f"{today} の番付は決めてあります")
    else:
      failed += not rank_day(world, moved, today)
  else:
    errors = advance_heroes(world, loaded, today, actions, guild, batch)
  # 読めなかった・進められなかったもののふの依頼は残す（名簿にない ID が持っていた依頼は、次の張り出しで受付中に戻す）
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
    if not days and not closing and batch in ("all", "act"):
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
    if current:
      season.save(current)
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
    "--hour",
    type=int,
    choices=range(24),
    metavar="0-23",
    help="--date の日の何時（JST）の実行として動かすか（既定は、その日の終わりまで。張り出しは指定する）",
  )
  ap.add_argument(
    "--batch",
    choices=BATCHES,
    default="all",
    help="動かすバッチ: " + "・".join(f"{k}（{v}）" for k, v in BATCHES.items()),
  )
  ap.add_argument(
    "--actions",
    type=int,
    help="その日の行動回数を指定する（1 以上。試すとき用。ふだんは season.json の actions_per_day）",
  )
  ap.add_argument(
    "--map-grid", metavar="OUT.svg", help="座標の目盛りを重ねた確認用の地図を書き出す（pos を決めるときに使う）"
  )
  a = ap.parse_args()
  if a.map_grid and (a.dry_run or a.date or a.actions is not None or a.batch != "all"):
    ap.error("--map-grid は --dry-run / --date / --actions / --batch と一緒に指定できません")
  if a.actions is not None and a.batch not in ("all", "act"):
    ap.error("--actions は --batch all か act のときだけ指定できます")
  if a.actions is not None and a.actions < 1:
    ap.error("--actions は 1 以上にしてください")

  world = load_world()
  if a.map_grid:
    return write_map_grid(world, a.map_grid)
  if a.hour is not None and not a.date:
    ap.error("--hour は --date と一緒に指定します")
  if a.date and a.hour is None and a.batch == "board":
    ap.error("--batch board で --date を指定するときは、--hour（6・12・18・0）も指定します")
  if a.date:
    today = date.fromisoformat(a.date)
    hours = (a.hour - DAY_START_HOUR) % 24 if a.hour is not None else 23
  else:
    now, current = datetime.now(UTC), season.load()
    today, hours = season.game_today(now, current), hours_into_day(now, current)
  return advance_all(world, today, a.actions, a.dry_run, a.batch, hours)


if __name__ == "__main__":
  sys.exit(main())
