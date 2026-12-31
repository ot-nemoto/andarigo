"""もののふの見た目（カードやページに出す文章・番付の並べ方）。状態を読むだけで、ファイルも API も触らない。
rpg.py（毎日の実行）と website.py（サイト）の両方から使う。"""

from __future__ import annotations

import random

import battle as B
import common
import game
import world as W

# 優先して出す出来事（前ほど優先）
HIGHLIGHTS = (
  "依頼達成",
  "を討ち、",  # はじめて討った大物・主で能力が上がった（#703）
  "の加護（",
  "護摩堂で",
  "指南所で",
  "道場で",
  "力尽きた",
  "依頼失敗",
  "総当たりの番付",
  "目標を果たした",
  "依頼を受けた",
)
TEASERS = ("新しい依頼を探している…", "次の町を目指している…", "腕が鳴る…")
RANKING_TOP = 10  # 記録の番付に出す人数（同じ順位でも 10 人で切る。並びは登録の早い順）
STAT_SHORT = {
  "spi": "気",
  "guard": "防",
  "might": "武",
  "art": "芸",
  "vit": "体",
  "mob": "機",
  "wit": "略",
  "sight": "見",
}


def record(key: str):
  return lambda s: s["record"][key]


RANKINGS = (  # 記録の番付 (見出し, ((カードの見出し, 並べる値, 単位), ...))。総当たりの番付は別に出す
  (
    "依頼達成数",
    (
      ("討伐", record("hunts_done"), "件"),
      ("配達", record("delivers_done"), "件"),
      ("護衛", record("escorts_done"), "件"),
    ),
  ),
  ("大物・主の討伐数", (("大物", record("elites_won"), "体"), ("主", record("bosses_won"), "体"))),
)


def highlight_rank(event: str) -> int:
  """目立つ出来事の順（HIGHLIGHTS の前ほど小さい。当たらなければ len(HIGHLIGHTS)）。"""
  return next((r for r, key in enumerate(HIGHLIGHTS) if key in event), len(HIGHLIGHTS))


def highlights(events: list[str], n: int = 2) -> list[str]:
  """目立つ出来事を n 個選ぶ（依頼達成・スキル・力尽きたなどを優先し、起きた順に並べる）。"""
  return [events[i] for i in sorted(sorted(range(len(events)), key=lambda i: highlight_rank(events[i]))[:n])]


def stat_line(s: dict) -> str:
  """8 つの能力を短い名前で並べる（気52 防40 …）。小数は四捨五入。"""
  return " ".join(f"{name}{W.half_up(s[k])}" for k, name in STAT_SHORT.items())


def skills_text(world: dict, state: dict) -> str:
  """特性を「/」でつなぐ（例:「武力 +5/見切 +10（2/4）」。ひとつもなければ「なし」）。"""
  if not state["skills"]:
    return "なし"
  names = "/".join(game.skill_text(world, sk) for sk in state["skills"])
  return f"{names}（{len(state['skills'])}/{game.skill_size(world)}）"


def tactics_text(world: dict, state: dict) -> str:
  """覚えた戦法を「・」でつなぎ、枠の数を添える（例:「鉄壁・結界〔禁呪〕（戦法 1/4・禁呪 1/2）」。主の戦法には〔禁呪〕。#582・#703）。"""
  table = game.tactics(world)
  names = "・".join(
    table[t]["name"] + (f"〔{game.FORBIDDEN}〕" if game.tactic_label(world, t) == game.FORBIDDEN else "")
    for t in state["tactics"]
  )
  counts = "・".join(
    f"{label} {len(game.held_tactics(world, state, kind))}/{game.tactic_size(world, kind)}"
    for kind, label in (("elite", "戦法"), ("boss", game.FORBIDDEN))
  )
  return f"{names or 'なし'}（{counts}）"


def blessings_text(world: dict, state: dict) -> str:
  """持っている加護を「・」でつなぎ、枠の数を添える（例:「坂東・大海（2/2）」。#660）。"""
  names = "・".join(game.region_name(world, b) for b in state["blessings"])
  return f"{names or 'なし'}（{len(state['blessings'])}/{game.blessing_size(world)}）"


def duel_text(state: dict) -> str:
  """最後の総当たりの番付（まだなければ「—」）。"""
  d = state.get("duel")
  if not d:
    return "番付 —"
  return f"番付 {d['rank']}/{d['of']} 位（{d['wins']} 勝 {d['losses']} 敗）"


def goal(world: dict, state: dict) -> str:
  """今の目当て（依頼か旅。例: 狐火 0/2（狩り場へ）、駿府へ配達）。なければ空。
  帰り道の段取りは、#842 より前に受けた依頼にだけ残っている（次の行動で町に戻る）。"""
  quest = state["quest"]
  if not quest:
    return ""
  if quest["type"] == "hunt":
    phase = {"go": "（狩り場へ）", "hunt": "", "back": "（帰り道）"}[quest["steps"][0][0]] if quest["steps"] else ""
    text = f"{world['monsters'][quest['monster']]['name']} {quest['progress']}/{quest['count']}{phase}"
  elif quest["type"] in game.PARTY_TYPES:
    phase = {"go": "（向かう）", "fight": "", "back": "（帰り道）"}[quest["steps"][0][0]] if quest["steps"] else ""
    text = f"{game.foe_of(world, quest)['name']}討伐{phase}"
  else:
    what = {"deliver": "配達", "escort": "護衛"}.get(quest["type"], "旅")
    text = f"{world['places'][quest['place']]['name']}へ{what}"
  # 倒した時点で達成になった討伐・大物・主（credited）は、帰るだけで報告はしない（#606・#732）
  done = quest["report"] and quest["progress"] >= quest["count"] and not quest.get("credited")
  return text + ("（報告へ）" if done else "")


def location(world: dict, state: dict) -> str:
  text = f"📍 {world['places'][state['place']]['name']}"
  if state["road"]:
    text += f"→{world['places'][state['road']['to']]['name']}"
  aim = goal(world, state)
  return text + (f" 🎯 {aim}" if aim else "")


def slain_text(world: dict, state: dict) -> str:
  """討った大物・主（主が先。いまの世界にいないものは出さない）。なければ空。"""
  foes = [f for kind in ("bosses", "elites") for f in world[kind].values() if f["id"] in state["slain"]]
  return "、".join(f["name"] + (f"×{n}" if (n := state["slain"][f["id"]]) > 1 else "") for f in foes)


def slain_breakdown(world: dict, state: dict) -> tuple[list[tuple[str, int]], list[tuple[str, int]]]:
  """討伐の内訳（#570）: 物の怪の型ごと（season.json の types の並び。0 も出す）と、地方・海域ごと
  （map.json の並び。討ったところだけ）の数。大物・主も、その型と地方に数える。今の世界にいないものは数えない。
  ([(型の ID, 数)], [(地方・海域の ID, 数)])。"""
  foes = world["monsters"] | world["elites"] | world["bosses"]
  by_type = dict.fromkeys(world["season"]["types"], 0)
  by_place: dict[str, int] = {}
  for mid, n in state["slain"].items():
    m = foes.get(mid)
    if m is None:
      continue
    if m["type"] in by_type:
      by_type[m["type"]] += n
    place = m.get("sea") or m.get("area")
    if place:
      by_place[place] = by_place.get(place, 0) + n
  order = [*world["areas"], *world.get("seas", {})]
  return list(by_type.items()), [(p, by_place[p]) for p in order if by_place.get(p)]


def slain_rankings(world: dict, entries: list[tuple[dict, dict]]) -> tuple[list[tuple], list[tuple]]:
  """討伐数の番付（#598）: 物の怪の型ごとと、地方・海域ごとの (見出し, 並べる値, 単位) の一覧。
  数え方は討伐の内訳（slain_breakdown）と同じ。地方・海域は、だれかが倒したところだけ（map.json の並び）。"""
  counts = {}
  for _, s in entries:
    by_type, by_place = slain_breakdown(world, s)
    counts[s["id"]] = dict(by_type) | dict(by_place)
  types, places = world["season"]["types"], world["areas"] | world.get("seas", {})
  slain = {p for c in counts.values() for p, n in c.items() if n and p in places}

  def key(k: str):
    return lambda s: counts.get(s["id"], {}).get(k, 0)

  by_type = [(types[t]["monster_name"], key(t), "体") for t in types]
  by_place = [(places[p]["name"], key(p), "体") for p in [*world["areas"], *world.get("seas", {})] if p in slain]
  return by_type, by_place


def today_text(state: dict) -> str:
  if state["last"] is None:
    return "新たなもののふが旅立とうとしている…"
  if state["last"]["events"]:
    return "、".join(highlights(state["last"]["events"]))
  return random.Random(f"teaser-{state['last_date']}").choice(TEASERS)


def build_text(world: dict, state: dict) -> str:
  """もののふの詳細の文章（毎日の実行のログに出す。幅には詰めない）。
  最初の 5 行は概要（名前・居場所・生命と能力・スキル・今日の出来事）。"""
  hero, s = state["hero"], game.stats(world, state)
  hp_bar = common.bar(hero["hp"], s["max_hp"], 10).replace(" ", "░")
  lines = [
    f"⚔️ {state['name']}  {state['day']}日目  {duel_text(state)}",
    location(world, state),
    f"生命 {hp_bar} {hero['hp']}/{s['max_hp']}  {stat_line(s)}",
    f"特性: {skills_text(world, state)}  戦法: {tactics_text(world, state)}  加護: {blessings_text(world, state)}",
    f"今日: {today_text(state)}",
  ]
  rec = state["record"]
  detail = [
    "",
    "── 能力（もと ＋ はじめて討った大物・主 ＋ 特性）──",
    f"最大生命 {s['max_hp']}  お金: {hero['gold']}文  丸薬: {hero['potions']}",
    f"目標の戦法: {'・'.join(game.tactics(world)[t]['name'] for t in game.goals(state)) or 'まだ決めていない'}",
    "  ".join(
      f"{B.STAT_NAMES[k]} {W.half_up(s[k])}"
      + (f"（もと {state['stats'][k]}）" if W.half_up(s[k]) != state["stats"][k] else "")
      for k in B.STATS
    ),
    "",
    "── 特性 ──",
    skills_text(world, state),
    "",
    "── 戦法/禁呪 ──",
    tactics_text(world, state),
    "",
    "── 加護 ──",
    "、".join(game.blessing_text(world, state, b) for b in state["blessings"]) or "なし",
  ]
  quest = state["quest"]
  if quest and quest["type"] != "patrol":
    detail += ["", "── 受けている依頼 ──", game.quest_text(world, quest)]
    if quest.get("text"):
      detail.append(f"「{quest['text']}」（{world['places'][quest['town']]['name']}の口入れ屋）")
    detail.append(f"進み具合 {quest['progress']}/{quest['count']}  報酬 {quest['reward']['gold']}文")
  wins, losses = game.total_duels(state)
  detail += [
    "",
    f"── {'今のシーズンの' if state['season'] else 'これまでの'}成績 ──",
    f"依頼達成 {rec['quests_done']}  依頼失敗 {rec['quests_failed']}  倒した物の怪 {rec['kills']}  "
    f"大物討伐 {rec['elites_won']}  主討伐 {rec['bosses_won']}  "
    f"力尽きた回数 {rec['deaths']}  学んだ特性 {rec['skills_learned']}  総当たりのトータル {wins} 勝 {losses} 敗",
  ]
  if slain := slain_text(world, state):
    detail.append(f"討った大物・主: {slain}")
  detail += ["", "── 冒険の記録（日付は進めた日、カッコ内は行動回数）──"]
  detail += [f"{j['date']} ({j['actions']}回) {j['text']}" for j in state["journal"]]
  return "\n".join(lines + detail) + "\n"


def ranked(entries: list[tuple[dict, dict]], key) -> list[tuple[int, dict, dict]]:
  """(順位, もののふ, 状態) の一覧。同じ値は同じ順位（登録が早い順に並べる）。"""
  rows = sorted(entries, key=lambda e: key(e[1]), reverse=True)
  out, prev, rank = [], None, 0
  for i, (hero, state) in enumerate(rows, 1):
    if key(state) != prev:
      rank, prev = i, key(state)
    out.append((rank, hero, state))
  return out


def duel_table(entries: list[tuple[dict, dict]]) -> list[tuple[dict, dict]]:
  """総当たりの番付の順（最後の番付の順位の順。まだ番付のないもののふは最後に、登録の順）。"""
  rows = [(i, h, s) for i, (h, s) in enumerate(entries)]
  rows.sort(key=lambda r: (r[2].get("duel") is None, (r[2].get("duel") or {}).get("rank", 0), r[0]))
  return [(h, s) for _, h, s in rows]
