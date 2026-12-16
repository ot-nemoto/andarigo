"""もののふの見た目（カードやページに出す文章・番付の並べ方）。状態を読むだけで、ファイルも API も触らない。
rpg.py（毎日の実行）と website.py（サイト）の両方から使う。"""

from __future__ import annotations

import random
import re

import battle as B
import common
import game
import world as W

# 優先して出す出来事（前ほど優先）
HIGHLIGHTS = (
  "依頼達成",
  "戦法の枠が",
  "道場で",
  "力尽きた",
  "依頼失敗",
  "総当たりの番付",
  "目標を果たした",
  "依頼を受けた",
  "買った",
)
POTIONS_ONLY = re.compile(r"で丸薬\d+個を買った$")  # 丸薬だけを買った日は、目立つ出来事にしない（#382）
TEASERS = ("新しい依頼を探している…", "次の町を目指している…", "腕が鳴る…")
RANKING_TOP = 10  # 記録の番付に出す人数（同じ順位でも 10 人で切る。並びは登録の早い順）
STAT_SHORT = {
  "bow": "弓",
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


RANKINGS = (  # 記録の番付 (見出し, 並べる値, 単位)。総当たりの番付は別に出す
  ("物の怪討伐数", record("kills"), "体"),
  ("依頼達成（討伐）", record("hunts_done"), "件"),
  ("依頼達成（配達）", record("delivers_done"), "件"),
  ("大物討伐", record("elites_won"), "体"),
  ("主討伐", record("bosses_won"), "体"),
  ("学んだ特性", record("skills_learned"), "回"),
)


def highlight_rank(event: str) -> int:
  """目立つ出来事の順（HIGHLIGHTS の前ほど小さい。当たらなければ len(HIGHLIGHTS)）。"""
  if POTIONS_ONLY.search(event):
    return len(HIGHLIGHTS)
  return next((r for r, key in enumerate(HIGHLIGHTS) if key in event), len(HIGHLIGHTS))


def highlights(events: list[str], n: int = 2) -> list[str]:
  """目立つ出来事を n 個選ぶ（依頼達成・スキル・力尽きたなどを優先し、起きた順に並べる）。"""
  return [events[i] for i in sorted(sorted(range(len(events)), key=lambda i: highlight_rank(events[i]))[:n])]


def stat_line(s: dict) -> str:
  """8 つの能力を短い名前で並べる（弓52 防40 …）。小数は四捨五入。"""
  return " ".join(f"{name}{W.half_up(s[k])}" for k, name in STAT_SHORT.items())


def skills_text(world: dict, state: dict) -> str:
  """特性の枠を「/」でつなぐ（空の枠は出さない）。"""
  return (
    "/".join(
      f"{name}〔{game.skill_text(world, sk)}〕"
      for slot, name in game.slots(world).items()
      if (sk := state["skills"].get(slot))
    )
    or "なし"
  )


def tactics_text(world: dict, state: dict) -> str:
  """覚えた戦法を「・」でつなぎ、枠の数を添える（例:「鉄壁・鼓舞（2/3 枠）」）。"""
  table = game.tactics(world)
  names = "・".join(table[t]["name"] for t in state["tactics"])
  return f"{names or 'なし'}（{len(state['tactics'])}/{game.tactic_slots(world, state)} 枠）"


def duel_text(state: dict) -> str:
  """最後の総当たりの番付（まだなければ「—」）。"""
  d = state.get("duel")
  if not d:
    return "番付 —"
  return f"番付 {d['rank']}/{d['of']} 位（{d['wins']} 勝 {d['losses']} 敗）"


def location(world: dict, state: dict) -> str:
  place = world["places"][state["place"]]
  text = f"📍 {place['name']}"
  if state["road"]:
    text += f"→{world['places'][state['road']['to']]['name']}"
  quest = state["quest"]
  if quest:
    if quest["type"] == "hunt":
      phase = {"go": "（狩り場へ）", "hunt": "", "back": "（帰り道）"}[quest["steps"][0][0]] if quest["steps"] else ""
      goal = f"{world['monsters'][quest['monster']]['name']} {quest['progress']}/{quest['count']}{phase}"
    elif quest["type"] in game.PARTY_TYPES:
      phase = {"go": "（向かう）", "fight": "", "back": "（帰り道）"}[quest["steps"][0][0]] if quest["steps"] else ""
      goal = f"{game.foe_of(world, quest)['name']}討伐{phase}"
    elif quest["type"] == "deliver":
      goal = f"{world['places'][quest['place']]['name']}へ配達"
    else:
      goal = f"{world['places'][quest['place']]['name']}へ旅"
    done = quest["report"] and quest["progress"] >= quest["count"]
    text += f" 🎯 {goal}" + ("（報告へ）" if done else "")
  return text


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


def today_text(state: dict) -> str:
  if state["last"] is None:
    return "新たなもののふが旅立とうとしている…"
  if state["last"]["events"]:
    return "、".join(highlights(state["last"]["events"]))
  return random.Random(f"teaser-{state['last_date']}").choice(TEASERS)


def trust_list(world: dict, state: dict) -> list[tuple[str, int]]:
  """町ごとの信頼 [(町の ID, 値)]（開放した町の並び順。0 の町も入れる。#558）。"""
  return [(t, state.get("trust", {}).get(t, 0)) for t in world["towns"]]


def top_trust(world: dict, state: dict) -> tuple[str, int] | None:
  """信頼がいちばん多い町 (町の ID, 値)。どの町の信頼もなければ None（同じ値なら町の並びで先の町）。"""
  best = max(trust_list(world, state), key=lambda tv: tv[1], default=None)
  return best if best and best[1] > 0 else None


def trust_text(world: dict, state: dict) -> str:
  """町ごとの信頼の文（信頼のある町だけ。例「江戸 120・甲府 40」）。どこにもなければ「なし」。"""
  return "・".join(f"{world['places'][t]['name']} {v}" for t, v in trust_list(world, state) if v) or "なし"


def build_text(world: dict, state: dict) -> str:
  """もののふの詳細の文章（毎日の実行のログに出す。幅には詰めない）。
  最初の 5 行は概要（名前と射手か・居場所・HP と能力・スキル・今日の出来事）。"""
  hero, s = state["hero"], game.stats(world, state)
  hp_bar = common.bar(hero["hp"], s["max_hp"], 10).replace(" ", "░")
  lines = [
    f"⚔️ {state['name']}{'（射手）' if game.is_ranged(world, state) else ''}  {state['day']}日目  {duel_text(state)}",
    location(world, state),
    f"HP {hp_bar} {hero['hp']}/{s['max_hp']}  {stat_line(s)}",
    f"特性: {skills_text(world, state)}  戦法: {tactics_text(world, state)}",
    f"今日: {today_text(state)}",
  ]
  rec = state["record"]
  detail = [
    "",
    "── 能力（もと ＋ 特性）──",
    f"最大HP {s['max_hp']}  丸薬: {hero['potions']}",
    f"町の信頼: {trust_text(world, state)}",
    f"気質: {game.temper(world, state)['name']}（{game.temper(world, state)['text']}）",
    "  ".join(
      f"{B.STAT_NAMES[k]} {W.half_up(s[k])}"
      + (f"（もと {state['stats'][k]}）" if W.half_up(s[k]) != state["stats"][k] else "")
      for k in B.STATS
    ),
    "",
    "── 特性 ──",
    *(
      f"{name}: " + (game.skill_text(world, sk) if (sk := state["skills"].get(slot)) else "なし")
      for slot, name in game.slots(world).items()
    ),
    "",
    "── 戦法 ──",
    tactics_text(world, state),
  ]
  quest = state["quest"]
  if quest and quest["type"] != "patrol":
    detail += ["", "── 受けている依頼 ──", game.quest_text(world, quest)]
    if quest.get("text"):
      detail.append(f"「{quest['text']}」（{world['places'][quest['town']]['name']}の口入れ屋）")
    reward = quest["reward"]["trust"]
    detail.append(
      f"進み具合 {quest['progress']}/{quest['count']}  報酬 {world['places'][quest['town']]['name']}の信頼 {reward}"
    )
  best = state.get("best_rank")
  detail += [
    "",
    "── これまでの成績 ──",
    f"依頼達成 {rec['quests_done']}  依頼失敗 {rec['quests_failed']}  倒した物の怪 {rec['kills']}  "
    f"大物討伐 {rec['elites_won']}  主討伐 {rec['bosses_won']}  "
    f"力尽きた回数 {rec['deaths']}  学んだ特性 {rec['skills_learned']}  最高の番付 {best if best else '—'} 位",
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
