"""RPG の 1 日分の進行（もののふの状態・口入れ屋の依頼・戦い・道場のスキル・総当たりの番付）。

もののふは毎日、決まった回数だけ行動する。場所は町だけで、町と町は陸路・航路でつながっている。
町の口入れ屋で依頼を受け、討伐なら依頼の道を行き来して物の怪を倒し、配達なら届け先の町へ向かう。
道を 1 行動進むごとに、道の地形に合った物の怪に出会うことがある（乱数）。
戦いは一騎打ちのリアルタイム戦闘（battle.py）。生命（HP）は戦いのあとも持ち越し、旅籠（野宿）と食料で戻す。
満腹は行動・戦いで減り、0 になると生命が削られる。食料は町ごとに土地のものを売っていて、持ち歩ける（#590）。

もののふの強さは 8 つの能力（合計 400 をランダムに配る）と、4 つまで付く特性（スキル）・戦法で決まる。
レベルはない。依頼をこなすとお金（文）が入り、どの町でも使える（#588。#558 から #588 までは町ごとの信頼だった）。
お金は、町の道場（スキルを学ぶ。中身はランダム）・旅籠・食料の代金に使う。
毎日の終わりに、全員の総当たり戦で番付を決める。
乱数は「日付＋もののふの ID」を種にするので、同じ日に何度実行しても結果は同じ。
"""

from __future__ import annotations

import copy
import json
import math
import random
from datetime import date, timedelta
from pathlib import Path

import battle as B
import world as W

JOURNAL_DAYS = 30
RECORD_KEYS = (
  "kills",
  "quests_done",
  "quests_failed",
  "hunts_done",
  "delivers_done",
  "deaths",
  "skills_learned",
  "gathered",  # 採った食料の数（採取に行く・道の途中。#590）
  "elites_won",  # 討った大物（何人かで討っても、1 人 1 体と数える）
  "bosses_won",  # 討った主
  "team_wins",  # 団体戦で、組が勝った回数（#560）
  "team_losses",  # 団体戦で、組が負けた回数
)
TEAM_NAMES = "一二三四五六七八九十"  # 団体戦の組の名前（「一の組」…。11 組目からは数字）


# ---- 能力とスキル ------------------------------------------------------------------------
def random_stats(world: dict, hero_id: str) -> dict[str, int]:
  """もののふの 8 つの能力。合計 hero.total（400）を、もののふの ID で決まる乱数で配る（整数。合計はちょうど total）。
  能力ごとの重みはガンマ分布（形 2）で、平均は total / 8。0 の能力も、100 を超える能力も出る。
  1 つの能力は hero.stat_max（200）まで。超えた分は、上限に届いていない能力に、重みの割合で配り直す。"""
  total, cap = world["season"]["hero"]["total"], world["season"]["hero"]["stat_max"]
  return W.whole_stats(W.deal_shares(total, cap, random.Random(f"stats-{hero_id}")), total, cap)


def stats_ok(world: dict, value) -> bool:
  """状態の能力が、8 つの能力の 0 以上の整数で、合計が hero.total か（上限 hero.stat_max は見ない。超えたときは load_state が配り直す）。"""
  return (
    isinstance(value, dict)
    and set(value) == set(B.STATS)
    and all(type(v) is int and v >= 0 for v in value.values())
    and sum(value.values()) == world["season"]["hero"]["total"]
  )


OLD_SLOTS = ("weapon", "head", "body", "charm")  # #576 より前の特性の枠（古い状態を読むときの並び）


def skill_size(world: dict) -> int:
  """持てる特性の数（season.json の skills.size。#576）。"""
  return world["season"]["skills"]["size"]


def tactics(world: dict) -> dict:
  """戦法の一覧（season.json の tactics.list。{戦法の ID: {name, foe, effect, value, text}}。#574・#578）。"""
  return world["season"]["tactics"]["list"]


def tactic_foe(world: dict, tid: str) -> dict:
  """戦法の元になった大物・主（#578）。"""
  return (world["elites"] | world["bosses"])[tactics(world)[tid]["foe"]]


def tactic_kind(world: dict, tid: str) -> str:
  """戦法が大物（elite）のものか主（boss）のものか。"""
  return "boss" if tactics(world)[tid]["foe"] in world["bosses"] else "elite"


FORBIDDEN = "禁呪"  # 主の戦法の呼び名（大物の戦法より強い。#582）


def tactic_label(world: dict, tid: str) -> str:
  """戦法の呼び名: 主の戦法なら「禁呪」、大物の戦法なら「戦法」（#582）。"""
  return FORBIDDEN if tactic_kind(world, tid) == "boss" else "戦法"


def tactic_need(world: dict, tid: str) -> int:
  """戦法を覚えるのに要る、その型の物の怪の討伐数（tactics.kills。大物 40・主 50）。"""
  return world["season"]["tactics"]["kills"][tactic_kind(world, tid)]


def type_kills(world: dict, state: dict) -> dict[str, int]:
  """型ごとの物の怪の討伐数（{型: 数}。地方・海域は問わない。倒した物の怪 slain から数える。大物・主は数えない）。"""
  out: dict = {}
  for mid, n in state["slain"].items():
    if m := world["monsters"].get(mid):
      out[m["type"]] = out.get(m["type"], 0) + n
  return out


def tactic_slots(world: dict, state: dict) -> int:
  """戦法の枠の数（討ったことのある大物・主の種類の数。同じ相手は何度討っても 1 つ）。"""
  return sum(1 for f in world["elites"] | world["bosses"] if f in state["slain"])


def tactic_progress(world: dict, state: dict) -> list[tuple[str, int]]:
  """まだ覚えていない戦法と、その型の討伐数（[(戦法の ID, 数)]。要る数に近い順。数が 0 のものは出さない）。"""
  kills = type_kills(world, state)
  rows = [(tid, kills.get(tactic_foe(world, tid)["type"], 0)) for tid in tactics(world) if tid not in state["tactics"]]
  return sorted((r for r in rows if r[1] > 0), key=lambda r: -r[1] / tactic_need(world, r[0]))


def tactic_effects(world: dict, state: dict) -> dict:
  """もののふの戦法の効き（{効き方: 効き}。同じ効き方は足し合わせる。battle.fighter の arts）。"""
  table = tactics(world)
  return B.combine([(table[t]["effect"], table[t]["value"]) for t in state["tactics"] if t in table])


def skill_ok(skill) -> bool:
  """特性（スキル）の形が正しいか。"""
  return (
    isinstance(skill, dict)
    and skill.get("stat") in B.STATS
    and skill.get("kind") in W.SKILL_KINDS
    and type(skill.get("value")) is int
    and skill["value"] > 0
  )


def skill_gain(state: dict, skill: dict | None) -> float:
  """スキル 1 つで上がる能力の量（+n はそのまま、+n% はもとの能力 × n%）。スキルどうしを比べるのに使う。"""
  if not skill:
    return 0.0
  if skill["kind"] == "flat":
    return float(skill["value"])
  return state["stats"][skill["stat"]] * skill["value"] / 100


def skill_text(world: dict, skill: dict) -> str:
  """スキルの表示（例:「武力 +10」「見切 +15%」）。"""
  unit = "%" if skill["kind"] == "rate" else ""
  return f"{B.STAT_NAMES[skill['stat']]} +{skill['value']}{unit}"


def stats(world: dict, state: dict) -> dict:
  """戦うときの能力: もとの能力 ＋ スキル（小数のまま）と、最大生命。状態には書かず、その場で作る。"""
  out = {k: float(v) for k, v in state["stats"].items()}
  for skill in state["skills"]:
    out[skill["stat"]] += skill_gain(state, skill)
  out["max_hp"] = B.max_hp(out, coef(world))
  return out


SWAP_TRIALS = 100  # スキルを付け替えるか決めるとき、調練の型 1 つと戦う回数


def fighter(world: dict, state: dict, hp: float | None = None, team: dict | None = None) -> dict:
  """もののふ（状態）の fighter（能力は特性込み、戦法も持つ）。hp を省くと最大生命から。
  team は組の全員に効く戦法（battle.aura）。"""
  return B.fighter(stats(world, state), hp, coef(world), tactic_effects(world, state), team)


def team_fighters(world: dict, states: list[dict]) -> list[dict]:
  """組（状態の一覧）の fighter。禁呪（結界・甘露）は組の全員に効く（持ち主の能力で決まる。#584）。"""
  team = B.aura([(stats(world, s), tactic_effects(world, s)) for s in states])
  return [fighter(world, s, None, team) for s in states]


def type_power(world: dict, state: dict, skills: list, seed: str, n: int = SWAP_TRIALS) -> float:
  """スキル skills を付けたもののふが、調練の型（season.json の types。型どおりの配分）と n 回ずつ一騎打ちをして、
  勝つ割合を型どうし平均したもの。生命が満タンから、先に動く側は交互。乱数は seed と型で決まる（比べる 2 つを同じ乱数で戦わせる）。"""
  c, types = coef(world), world["season"]["types"]
  me = {**state, "skills": skills}
  wins = 0
  for tid, t in types.items():
    rng = random.Random(f"{seed}-{tid}")
    for i in range(n):
      fa, fb = fighter(world, me), B.fighter(t["stats"], None, c)
      if i % 2 == 0:
        wins += B.fight(fa, fb, rng, c)["winner"] == 0
      else:
        wins += B.fight(fb, fa, rng, c)["winner"] == 1
  return wins / (n * len(types))


def coef(world: dict) -> dict:
  """戦いの係数（season.json の combat.coef）。"""
  return world["season"]["combat"]["coef"]


def dojo_stat(world: dict, town: str) -> str:
  """町の道場で学べる特性の能力（町の地方ごと。season.json の dojo）。"""
  return world["season"]["dojo"]["stats"][world["places"][town]["area"]]


def tempers(world: dict) -> dict:
  """気質の一覧（season.json の tempers。#559）。"""
  return world["season"]["tempers"]


def temper_of(world: dict, hero_id: str) -> str:
  """もののふの ID で決まる気質（重みで選ぶ。ID が同じなら、いつも同じ）。"""
  ts = tempers(world)
  return random.Random(f"temper-{hero_id}").choices(list(ts), [t["weight"] for t in ts.values()])[0]


def deal_tempers(world: dict, states: list[dict]) -> list[str]:
  """名簿のもののふの間で、気質の人数をそろえる（#564）。まだ配っていないもののふ（temper_dealt がない）に気質を配る。
  1. 気質ごとの枠: 全員の人数を weight の割合で分ける（端数の分は、今その気質のもののふが多い気質から）
  2. 枠に空きがあれば、今の気質のまま残す（配り直しで変わるもののふを少なくする）
  3. 残りのもののふには、枠に空きのある気質のうち、割合に対していちばん少ない気質を渡す（同じならくじ）
  配る順は、ID で決まるくじ。一度配った気質は変えない。気質が変わったもののふには、日誌のお知らせを入れる。
  配ったもののふの ID を返す。"""
  ts = {k: t for k, t in tempers(world).items() if t["weight"] > 0}
  total_w = sum(t["weight"] for t in ts.values())
  counts = dict.fromkeys(ts, 0)
  for s in states:
    if s.get("temper_dealt") and s.get("temper") in counts:
      counts[s["temper"]] += 1
  todo = sorted((s for s in states if not s.get("temper_dealt")), key=lambda s: s["id"])
  if not todo:
    return []
  random.Random("temper-deal").shuffle(todo)
  n = len(states)
  share = {k: n * ts[k]["weight"] / total_w for k in ts}
  quota = {k: max(counts[k], math.floor(share[k])) for k in ts}
  holders = {k: sum(1 for s in todo if s.get("temper") == k) for k in ts}
  for k in sorted(ts, key=lambda k: (-(share[k] - math.floor(share[k])), -holders[k], k)):
    if sum(quota.values()) >= n:
      break
    quota[k] += 1
  picks = {}
  for s in todo:  # 枠に空きがあれば、今の気質のまま
    if s.get("temper") in quota and counts[s["temper"]] < quota[s["temper"]]:
      picks[s["id"]] = s["temper"]
      counts[s["temper"]] += 1
  for s in todo:  # 残りは、空きのある気質のうち、いちばん少ない気質
    if s["id"] in picks:
      continue
    room = [k for k in ts if counts[k] < quota[k]] or list(ts)
    low = min(counts[k] / ts[k]["weight"] for k in room)
    pick = random.Random(f"temper-{s['id']}").choice([k for k in room if counts[k] / ts[k]["weight"] == low])
    picks[s["id"]] = pick
    counts[pick] += 1
  for s in todo:
    pick = picks[s["id"]]
    if s.get("temper") != pick and s.get("day", 0) > 0:  # 旅をしてきたもののふには、気質が変わったことを知らせる
      s.setdefault("inbox", []).append(f"気質を見直し、{ts[pick]['name']}になった（{ts[pick]['text']}）")
    s["temper"], s["temper_dealt"] = pick, True
  return [s["id"] for s in todo]


def temper(world: dict, state: dict) -> dict:
  """もののふの気質の決まり（状態の temper。なければ ID から決める）。"""
  ts = tempers(world)
  return ts.get(state.get("temper")) or ts[temper_of(world, state["id"])]


def seek_stat(world: dict, state: dict) -> str | None:
  """求道の目指す能力: 開いている町の道場で学べる能力のうち、もとの能力がいちばん高いもの（同じなら町の並びで先）。"""
  options = list(dict.fromkeys(dojo_stat(world, t) for t in world["towns"]))
  return max(options, key=lambda st: state["stats"].get(st, 0), default=None)


def goal_towns(world: dict, state: dict) -> list[str]:
  """気質の目指す町（goal）。home は生まれた町（最初の町）、dojo は目指す能力（seek_stat）を学べる道場のある町。
  目指さない気質や、目指す町が開いていなければ空。"""
  goal = temper(world, state)["goal"]
  if goal == "home":
    home = start_town(world, state["id"])
    return [home] if home in world["towns"] else []
  if goal == "dojo":
    stat = seek_stat(world, state)
    return [t for t in world["towns"] if dojo_stat(world, t) == stat]
  return []


def title_pool(world: dict, stats: dict) -> list[str]:
  """もとの能力 stats に合う二つ名の候補（season.json の titles）。次の順で決める。
  1. 突出型: いちばん高い能力が top_min 以上なら、その能力の上位の名（top）
  2. 平らな型: いちばん高い能力が flat_max 以下なら、平らな型の名（flat）
  3. それ以外は、いちばん高い能力の名（stat。同じ値なら能力の順で先のもの）"""
  titles = world["season"]["titles"]
  best = max(B.STATS, key=lambda k: stats[k])  # 同じ値なら能力の順で先のもの
  if stats[best] >= titles["top_min"]:
    return titles["top"][best]
  if stats[best] <= titles["flat_max"]:
    return titles["flat"]
  return titles["stat"][best]


def hero_titles(world: dict, rows: list[dict]) -> dict[str, str]:
  """名簿の行（名簿の順）ごとの二つ名 {ID: 二つ名}。行に title があればそれ（手で付けた名。空なら二つ名なし）。
  なければ、もとの能力に合う候補（title_pool）のうち、名簿の順でまだ使われていない最初の名（使い切ったら候補を繰り返す）。
  もとの能力は変わらないので、二つ名も変わらない。名簿の後ろに行を足しても、前のもののふの二つ名は変わらない
  （ただし、手で付けた title が、前のもののふの二つ名と同じなら、前のもののふの二つ名が次の候補に移る）。"""
  used = {row["title"] for row in rows if isinstance(row.get("title"), str) and row["title"]}
  counts: dict[tuple, int] = {}
  out = {}
  for row in rows:
    if "title" in row:
      out[row["id"]] = row["title"]
      continue
    pool = title_pool(world, random_stats(world, row["id"]))
    free = [t for t in pool if t not in used]
    if free:
      title = free[0]
    else:  # 候補を使い切った: 候補を順に繰り返す
      n = counts.get(tuple(pool), 0)
      counts[tuple(pool)] = n + 1
      title = pool[n % len(pool)]
    used.add(title)
    out[row["id"]] = title
  return out


# ---- 状態 -----------------------------------------------------------------------------
def new_record() -> dict:
  """これまでの数（倒した物の怪・依頼の達成と失敗・討伐と配達ごとの達成・力尽きた回数・学んだスキル）。"""
  return dict.fromkeys(RECORD_KEYS, 0)


def start_town(world: dict, hero_id: str) -> str:
  """最初の町（もののふごとに、map.json の starts からランダムに決める）。"""
  return random.Random(f"start-{hero_id}").choice(world["starts"])


def new_state(world: dict, hero_id: str = "h1", name: str = "もののふ") -> dict:
  town = start_town(world, hero_id)
  state = {
    "id": hero_id,
    "name": name,
    "stats": random_stats(world, hero_id),
    "temper": temper_of(
      world, hero_id
    ),  # 気質（依頼の選び方と町にいる日数が変わる。#559）。名簿では deal_tempers で配り直す
    "temper_dealt": False,  # 名簿のもののふの間で気質を配ったか（配ったら変えない。#564）
    "skills": [],  # 特性（{"stat", "kind", "value"} の一覧。skills.size まで。#576）
    "tactics": [],  # 覚えた戦法の ID（覚えた順。#574）
    "day": 0,
    "last_date": None,
    # gold はお金（文。依頼で入り、どの町でも使う。#588）。full は満腹、food は持っている食料 {食料の ID: 数}（#590）
    "hero": {"hp": 0, "gold": 0, "full": world["season"]["hunger"]["max"], "food": {}},
    "place": town,
    "home_town": town,
    "road": None,
    "quest": None,
    "taken": [],
    "stay": None,  # 今の町に着いた日 {"town": 町, "since": 日付}（同じ町に気質の stay_days 日いたら旅に出る）
    "record": new_record(),
    "slain": {},  # 倒した物の怪・討った大物・主 {ID: 回数}（物の怪は #556 から数える）
    "duel": None,  # 最後の総当たりの番付 {"date", "rank", "wins", "losses", "of"}
    "team": None,  # 最後の団体戦の組と勝敗 {"date", "name", "size", "wins", "losses"}（#560）
    "best_rank": None,
    "last": None,
    "journal": [],
  }
  state["hero"]["hp"] = stats(world, state)["max_hp"]
  return state


def load_state(world: dict, path: Path, hero_id: str = "h1", name: str = "もののふ") -> dict:
  """状態を読む。足りない項目は補い、world/ から消えた場所・依頼の参照は安全な値に戻す。
  前の形式（レベル・武具・シーズンのあった状態）なら、名前・居場所・丸薬（食料に替える）・日誌だけを引き継いで作り直す。"""
  try:
    loaded = json.loads(path.read_text(encoding="utf-8"))
  except FileNotFoundError:
    return new_state(world, hero_id, name)
  except json.JSONDecodeError as e:
    raise SystemExit(f"{path} が JSON として読めません（マージ衝突などを確認してください）: {e}") from e
  if not isinstance(loaded, dict):
    return new_state(world, hero_id, name)
  if bow_era(loaded):  # 弓術のあったころの状態（#580）: 弓術を気力に、連射を不撓に読み替える（値はそのまま）
    inbox = loaded.get("inbox") if isinstance(loaded.get("inbox"), list) else []
    loaded["inbox"] = [
      *inbox,
      "決まりが改まった。弓術は気力になり、矢を射る者はいなくなった。長く戦うほど、気力の差が出る",
    ]
  if renamed := rename_tactics(loaded):  # 戦法を作り直す前の状態（#584）
    inbox = loaded.get("inbox") if isinstance(loaded.get("inbox"), list) else []
    pairs = "、".join(f"{old}は{tactics(world)[new]['name']}" for old, new in renamed if new in tactics(world))
    loaded["inbox"] = [*inbox, f"決まりが改まり、戦法が作り直された。覚えていた{pairs}になった"]
  if not stats_ok(world, loaded.get("stats")):  # 前の形式（レベル制）
    return migrate(world, loaded, hero_id, name)
  if max(loaded["stats"].values()) > world["season"]["hero"]["stat_max"]:  # 上限を入れる前に配った能力
    loaded["stats"] = random_stats(world, loaded.get("id", hero_id))
    inbox = loaded.get("inbox") if isinstance(loaded.get("inbox"), list) else []
    loaded["inbox"] = [*inbox, f"能力の上限が {world['season']['hero']['stat_max']} になり、生まれ持った力を配り直した"]
  state = {**new_state(world, hero_id, name), **loaded}
  state["hero"] = {**new_state(world, hero_id, name)["hero"], **state["hero"]}
  gold = state["hero"].get("gold")
  state["hero"]["gold"] = gold if type(gold) is int and gold >= 0 else 0
  if "trust" in state:  # 町ごとの信頼のあったころの状態（#558〜#588）: 信頼を合わせて、お金にする
    trust = state.pop("trust")
    total = sum(v for v in trust.values() if type(v) is int and v > 0) if isinstance(trust, dict) else 0
    state["hero"]["gold"] += total
    state.setdefault("inbox", []).append(
      f"決まりが改まった。町ごとの信頼はなくなり、どこでも使えるお金になった（信頼を合わせて {total} 文）"
    )
  team = state.get("team")
  if not (isinstance(team, dict) and {"date", "name", "size", "wins", "losses"} <= set(team)):
    state["team"] = None  # 団体戦のなかったころの状態・壊れた記録（#560）
  if state.get("temper") not in tempers(world):  # 気質のなかったころの状態（#559）・world/ から消えた気質
    state["temper"] = temper_of(world, state["id"])
    state["temper_dealt"] = False  # 名簿で配り直す（#564）
  state["temper_dealt"] = state.get("temper_dealt") is True
  skills = state.get("skills")
  if isinstance(skills, dict):  # 枠ごとの特性（#576 より前）: 武器・頭・胴・御守の順に並べる
    skills = [skills.get(k) for k in OLD_SLOTS] + [v for k, v in skills.items() if k not in OLD_SLOTS]
  state["skills"] = [sk for sk in (skills if isinstance(skills, list) else []) if skill_ok(sk)][: skill_size(world)]
  held = state.get("tactics") if isinstance(state.get("tactics"), list) else []
  state["tactics"] = [t for t in dict.fromkeys(x for x in held if isinstance(x, str)) if t in tactics(world)]
  record = state.get("record") if isinstance(state.get("record"), dict) else {}
  state["record"] = {k: record.get(k, 0) if type(record.get(k)) is int else 0 for k in RECORD_KEYS}
  slain = state.get("slain") if isinstance(state.get("slain"), dict) else {}
  state["slain"] = {k: v for k, v in slain.items() if isinstance(k, str) and type(v) is int and v > 0}
  fallback = start_town(world, state["id"])
  places = world["places"]
  if state["place"] not in world["towns"]:
    state.update(place=fallback, road=None)
  if state["home_town"] not in world["towns"]:  # 開放していない町も、戻る町にはしない
    state["home_town"] = fallback
  hero, top = state["hero"], world["season"]["hunger"]["max"]
  hero["full"] = max(0, min(hero["full"], top)) if type(hero.get("full")) is int else top
  food = hero.get("food") if isinstance(hero.get("food"), dict) else {}
  hero["food"] = {}
  old = 0  # 今の world/ にない食料（町で買っていたころの食料など）は、いちばん安い食料に替える
  for fid, n in food.items():  # 正の整数だけ（持てる数まで）
    if type(n) is not int or n <= 0:
      continue
    if fid in food_items(world):
      hero["food"][fid] = hero["food"].get(fid, 0) + min(n, food_room(world, hero))
    else:
      old += n
  if old and food_room(world, hero):
    fid = staple(world)
    hero["food"][fid] = hero["food"].get(fid, 0) + min(old, food_room(world, hero))
  hero["food"] = {k: v for k, v in hero["food"].items() if v > 0}
  if "potions" in hero:  # 丸薬のあったころの状態（#590）: 丸薬を最後に寄った町の食料に替える
    potions_to_food(world, state, hero.pop("potions"))
  road = state["road"]
  if road and (road.get("to") not in places or (state["place"], road["to"]) not in world["roads"]):
    state["road"] = None
  quest = state["quest"]
  if quest:
    renew_reward(quest)
  if quest and not quest_ok(world, quest):
    state["quest"] = None
    if quest.get("name"):  # 黙って消さず、次に進めた日の日誌に残す
      state.setdefault("inbox", []).append(f"受けていた「{quest['name']}」は、決まりが変わったので取り下げられた")
  stay = state.get("stay")
  try:  # 今の町に着いた日（壊れていたら数え直す）
    ok = isinstance(stay, dict) and stay.get("town") == state["place"] and bool(date.fromisoformat(stay["since"]))
  except (KeyError, TypeError, ValueError):
    ok = False
  if not ok:
    state["stay"] = None
  hp_max = stats(world, state)["max_hp"]
  state["hero"]["hp"] = max(0, min(state["hero"]["hp"], hp_max))
  return state


RENAMED_STAT = ("bow", "spi")  # 弓術 → 気力（#580）
RENAMED_TACTIC = ("rapid", "tenacity")  # 連射 → 不撓（#580）
# 作り直す前の戦法（#584）: {前の ID: (前の名前, 新しい ID)}
OLD_TACTICS = {
  "tenacity": ("不撓", "focus"),
  "awe": ("威圧", "parry"),
  "swift": ("先駆け", "afterimage"),
  "dazzle": ("目くらまし", "insight"),
  "breath": ("息吹", "charge"),
  "riposte": ("返し刃", "combo"),
  "rally": ("鼓舞", "barrier"),
  "command": ("采配", "nectar"),
}


def bow_era(loaded: dict) -> bool:
  """弓術のあったころの状態なら、能力・特性の弓術を気力に、戦法の連射を不撓に読み替えて True（値はそのまま。loaded を書き換える）。"""
  old, new = RENAMED_STAT
  st = loaded.get("stats")
  if not (isinstance(st, dict) and old in st and new not in st):
    return False
  loaded["stats"] = {(new if k == old else k): v for k, v in st.items()}
  if isinstance(loaded.get("skills"), list):
    loaded["skills"] = [
      sk | {"stat": new} if isinstance(sk, dict) and sk.get("stat") == old else sk for sk in loaded["skills"]
    ]
  elif isinstance(loaded.get("skills"), dict):  # 枠ごとの特性（#576 より前）
    loaded["skills"] = {
      k: sk | {"stat": new} if isinstance(sk, dict) and sk.get("stat") == old else sk
      for k, sk in loaded["skills"].items()
    }
  if isinstance(loaded.get("tactics"), list):
    loaded["tactics"] = [RENAMED_TACTIC[1] if t == RENAMED_TACTIC[0] else t for t in loaded["tactics"]]
  return True


def rename_tactics(loaded: dict) -> list[tuple[str, str]]:
  """覚えている戦法のうち、作り直す前の戦法を新しい戦法に読み替える（loaded を書き換える。#584）。
  戻り値は読み替えた [(前の名前, 新しい ID)]（なければ空）。"""
  held = loaded.get("tactics")
  if not isinstance(held, list):
    return []
  renamed = [OLD_TACTICS[t] for t in held if isinstance(t, str) and t in OLD_TACTICS]
  loaded["tactics"] = [OLD_TACTICS[t][1] if isinstance(t, str) and t in OLD_TACTICS else t for t in held]
  return renamed


def food_items(world: dict) -> dict:
  """食料の品 {食料の ID: {name, terrain, price, heal, full}}（season.json の food.items。#590）。
  土地（terrain）で採れ、町で price 文で売れる。"""
  return world["season"]["food"]["items"]


def terrain_foods(world: dict, terrain: str) -> list[str]:
  """土地 terrain で採れる食料の ID（food.items の並び）。"""
  return [f for f, v in food_items(world).items() if v["terrain"] == terrain]


def staple(world: dict) -> str:
  """いちばん安い食料（同じ値段なら food.items の並びで先）。前の丸薬・食料を替えるのに使う。"""
  items = food_items(world)
  return min(items, key=lambda f: items[f]["price"])


def food_count(hero: dict) -> int:
  """持っている食料の数（品は問わない）。"""
  return sum(hero.get("food", {}).values())


def food_room(world: dict, hero: dict) -> int:
  """あといくつ食料を持てるか（food.carry まで）。"""
  return max(0, world["season"]["food"]["carry"] - food_count(hero))


def potions_to_food(world: dict, state: dict, potions) -> None:
  """丸薬のあったころ（#590 より前）の丸薬を、いちばん安い食料に替える（持てる数まで）。
  日誌で知らせる（丸薬がなければ、なくなったことだけ知らせる）。"""
  n = min(potions if type(potions) is int and potions > 0 else 0, food_room(world, state["hero"]))
  note = (
    "決まりが改まった。丸薬はなくなり、生命は山や海で採った食料で戻す（あふれた食料は町で売れる）。"
    "満腹が 0 になると生命が削られる"
  )
  if n:
    fid = staple(world)
    state["hero"]["food"][fid] = state["hero"]["food"].get(fid, 0) + n
    note += f"（丸薬 {n} 個を{food_items(world)[fid]['name']} {n} 個に替えた）"
  state.setdefault("inbox", []).append(note)


def migrate(world: dict, old: dict, hero_id: str, name: str) -> dict:
  """前の形式（レベル・武具・シーズン）の状態から、新しい状態を作る。能力はランダムに配り直し、生命は満タンにする。
  引き継ぐのは、名前・居場所（開放した町なら）・丸薬（食料に替える。#590）・日にち・日誌。
  依頼・武具・レベル・シーズンの記録・お金は引き継がない。"""
  state = new_state(world, old.get("id", hero_id), old.get("name", name))
  hero = old.get("hero") if isinstance(old.get("hero"), dict) else {}
  if old.get("place") in world["towns"] and not old.get("road"):
    state["place"] = old["place"]
  if old.get("home_town") in world["towns"]:
    state["home_town"] = old["home_town"]
  potions_to_food(world, state, hero.get("potions"))
  for key in ("day", "last_date"):
    if old.get(key) is not None:
      state[key] = old[key]
  if isinstance(old.get("journal"), list):
    state["journal"] = old["journal"][:JOURNAL_DAYS]
  state["inbox"] = ["決まりが改まった。レベルと武具は捨て、生まれ持った力と、道場で学ぶ技で道を行く"]
  return state


def save_state(state: dict, path: Path) -> None:
  path.parent.mkdir(parents=True, exist_ok=True)
  path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# ---- 依頼 -----------------------------------------------------------------------------
PARTY_TYPES = ("elite", "boss")  # 何人かで挑む依頼（大物・主）
QUEST_TYPES = ("hunt", "deliver", "patrol", *PARTY_TYPES)


def party_cfg(world: dict, kind: str) -> dict:
  """大物・主の依頼の決まり（season.json の combat.party）。"""
  return world["season"]["combat"]["party"][kind]


def party_size(world: dict, kind: str) -> int:
  """大物・主に挑む人数（combat.standards の size）。"""
  return world["season"]["combat"]["standards"][kind]["size"]


def foe_of(world: dict, quest: dict) -> dict | None:
  """大物・主の依頼の相手（world の elites・bosses。今の world/ にいなければ None）。"""
  return world["elites" if quest.get("type") == "elite" else "bosses"].get(quest.get("foe"))


def party_quest_ok(world: dict, quest: dict, steps: bool = True) -> bool:
  """大物・主の依頼の参照先（相手・町）が今の world/ にあるか。steps が True なら、もののふが持つ形
  （組の顔ぶれ・段取り・朝に決まった戦いの結果）も確かめる。"""
  foe = foe_of(world, quest)
  if foe is None or foe["town"] != quest.get("town") or quest.get("place") != quest["town"]:
    return False
  if quest["type"] == "boss" and "members" not in quest:  # 高札の主は、目覚めた日（受付の始まり）が読めること
    try:
      date.fromisoformat(quest.get("woke"))
    except (TypeError, ValueError):
      return False
  if not steps:
    return True
  members, battle, path = quest.get("members"), quest.get("battle"), quest.get("steps")
  return (
    isinstance(members, list)
    and len(members) == party_size(world, quest["type"])
    and isinstance(battle, dict)
    and isinstance(battle.get("win"), bool)
    and type(battle.get("hp")) is int
    and isinstance(path, list)
    and bool(path)
    and all(isinstance(p, list) and len(p) == 2 and p[0] in ("go", "fight", "back") and type(p[1]) is int for p in path)
  )


def renew_quest_texts(world: dict, quest: dict) -> None:
  """町の決まった依頼の名前・説明を、quests.json の今の言葉に合わせる。"""
  template = next(
    (q for q in world["town_quests"].get(quest.get("town"), []) if q["id"] == quest.get("template")), None
  )
  if template is not None:
    quest.update(name=template["name"], text=template.get("text", ""))


def hunt_steps_ok(quest: dict) -> bool:
  """討伐の段取りが、進み（progress）と合っているか（段取りが空なのに倒し終えていない、などは壊れている）。"""
  steps, progress, count = quest.get("steps"), quest.get("progress", 0), quest.get("count")
  if not isinstance(steps, list) or not steps or not isinstance(count, int) or not isinstance(progress, int):
    return False
  if not all(isinstance(p, list) and len(p) == 2 and isinstance(p[1], int) and p[1] > 0 for p in steps):
    return False
  hunting = any(phase == "hunt" for phase, _ in steps)
  return progress < count if hunting else progress >= count


def quest_ok(world: dict, quest: dict, steps: bool = True) -> bool:
  """依頼の参照先が今の world/ にあるか（行き先・報告先・依頼を出した町は開放した町、討伐は報告先からの道と物の怪）。
  steps が True なら、討伐の段取りが壊れていないかも確かめる。前の形式の何人かで受ける依頼（party が 2 以上）は捨てる。"""
  towns = set(world["towns"])
  if quest.get("type") not in QUEST_TYPES or quest.get("place") not in towns or quest.get("party", 1) > 1:
    return False
  if quest["type"] in PARTY_TYPES:
    return party_quest_ok(world, quest, steps)
  for key in ("report", "town"):
    if quest.get(key) is not None and quest[key] not in towns:
      return False
  if quest["type"] == "hunt":
    return (
      quest.get("monster") in world["monsters"]
      and (quest.get("report"), quest["place"]) in world["roads"]
      and (hunt_steps_ok(quest) if steps else isinstance(quest.get("steps"), list))
    )
  return True


def board(world: dict, town: str, d: date) -> list[dict]:
  """町 town に、日付 d に新しく出る依頼（枠をすべて埋めるとき）。"""
  return draw_quests(world, town, d, quests_per_day(world, town))


def draw_quests(world: dict, town: str, d: date, n: int, exclude: set | None = None) -> list[dict]:
  """町 town に、日付 d に新しく出す依頼を n 件まで作る（全員共通。日付と町で決まる）。
  町の依頼は高札に 1 度に 1 つだけ出て（exclude は高札に残っている町の依頼の ID）、枠ごとに 8 割で町の依頼を優先する。
  足りない枠には共通の依頼（templates。重みで選ぶ）が入る。"""
  rng = random.Random(f"board-{d.isoformat()}-{town}")
  own = [q for q in world["town_quests"].get(town, []) if q["id"] not in (exclude or set())]
  quests = []
  for i in range(n):
    if own and rng.random() < 0.8:  # 町の依頼を優先する
      q = rng.choice(own)
      own.remove(q)
      quest = make_town_quest(world, q, town)
    else:
      quest = make_quest(world, rng.choices(world["quests"], [t["weight"] for t in world["quests"]])[0], town, rng)
    if quest:
      quest["id"] = f"{d.isoformat()}-{town}-{i}"
      quests.append(quest)
  return quests


def quests_per_day(world: dict, town: str) -> int:
  """町の口入れ屋の規模（高札の依頼の枠の数。map.json の quests_per_day）。"""
  return world["places"][town]["quests_per_day"]


# ---- 口入れ屋の高札（全員で共有。.state/guild.json に保存して、日をまたいで持ち越す）----------------------
# 高札の依頼は、町ごとの枠（quests_per_day）に貼られ、次のどれかの状態になる:
#   open（受付中）: 誰でも受けられる。誰も受けないまま quest_open_days 日たつと、新しい依頼に入れ替わる
#   held（受注中）: もののふが受けて、こなしている（ほかのもののふは受けられない。期限はない）
#   done（達成）/ failed（失敗）: 翌日の朝、達成なら新しい依頼に入れ替わり、失敗なら同じ依頼が受付中に戻る
GUILD_FIELDS = ("posted", "status", "holder", "returned")


def new_guild() -> dict:
  return {"towns": {}, "refreshed": {}}


def last_open_day(world: dict, entry: dict) -> date:
  """受付中の依頼を受けられる最後の日（貼られた日から quest_open_days 日。主は目覚めた日から open_days 日で、
  失敗して受付中に戻っても延びない）。"""
  if entry.get("type") == "boss":
    return date.fromisoformat(entry["woke"]) + timedelta(days=party_cfg(world, "boss")["open_days"] - 1)
  return date.fromisoformat(entry["posted"]) + timedelta(days=world["season"]["quest_open_days"] - 1)


def party_entry(world: dict, kind: str, foe: dict, d: date) -> dict:
  """高札に貼る大物・主の依頼（町の決まった枠とは別に貼る）。報酬（お金と戦法の枠）は勝った 1 人ごと。"""
  cfg = party_cfg(world, kind)
  entry = {
    "id": f"{d.isoformat()}-{foe['town']}-{kind}",
    "type": kind,
    "foe": foe["id"],
    "name": foe["quest"],
    "text": foe.get("text", ""),
    "town": foe["town"],
    "place": foe["town"],
    "report": foe["town"],
    "monster": None,
    "count": 1,
    "progress": 0,
    "deadline": None,
    "cost": sum(n for _, n in cfg["steps"]),
    "reward": dict(cfg["reward"]),
    "posted": d.isoformat(),
    "status": "open",
    "holder": None,
    "returned": False,
  }
  if kind == "boss":
    entry["woke"] = d.isoformat()
  return entry


def post_party_quests(world: dict, guild: dict, town: str, kept: list[dict], d: date) -> list[dict]:
  """町 town の朝に貼る大物・主の依頼。大物は、その町の大物が貼られていなければ post_chance の割合で貼る。
  主は、霊場の地方で討たれた大物の数（guild の areas）が wake_after に届いていれば目覚めて貼り、数え直す。"""
  new = []
  kinds = {e.get("type") for e in kept}
  elite = next((m for m in world["elites"].values() if m["town"] == town), None)
  rng = random.Random(f"elite-{d.isoformat()}-{town}")
  if elite and "elite" not in kinds and rng.random() < party_cfg(world, "elite")["post_chance"]:
    new.append(party_entry(world, "elite", elite, d))
  areas = guild.setdefault("areas", {})
  for boss in world["bosses"].values():
    count = areas.get(boss["area"], {}).get("elites", 0)
    if boss["town"] == town and "boss" not in kinds and count >= party_cfg(world, "boss")["wake_after"]:
      areas[boss["area"]] = {"elites": 0, "woke": d.isoformat()}
      new.append(party_entry(world, "boss", boss, d))
  return new


def refresh_guild(world: dict, guild: dict, d: date, towns: list[str] | None = None) -> None:
  """日付 d の朝の高札にする（towns を省くと全部の町。町ごとに、その日の最初の 1 回だけ）。
  達成された依頼と、受付が終わった依頼をはがし、失敗した依頼は受付中に戻して、空いた枠に新しい依頼を貼る。
  高札より前の日（遅れているもののふがさかのぼって進めるとき）は貼り替えない。"""
  boards, refreshed = guild.setdefault("towns", {}), guild.setdefault("refreshed", {})
  for town in [t for t in boards if t not in world["towns"]]:
    del boards[town]
    refreshed.pop(town, None)
  for town in towns or world["towns"]:
    if refreshed.get(town, "") >= d.isoformat():
      continue
    kept = []
    for e in boards.get(town, []):
      renew_reward(e)  # 信頼のあったころの依頼は、同じ額のお金にする（#588）
      if e.get("status") == "open" and e.get("type") not in PARTY_TYPES and quest_ok(world, e, steps=False):
        finish_quest(world, e, e["town"])  # 受付中の依頼の報酬は、今の式で作り直す
      elif e.get("status") == "open" and e.get("type") in PARTY_TYPES:
        e["reward"] = dict(party_cfg(world, e["type"])["reward"])
      if e.get("status") == "failed":
        e.update(status="open", holder=None, posted=d.isoformat(), returned=True)
        if e.get("type") not in PARTY_TYPES and quest_ok(world, e, steps=False):
          finish_quest(world, e, e["town"])  # 受付に戻すときは、段取り・行動力・報酬を最初の状態に作り直す
      if e.get("status") not in ("open", "held") or not quest_ok(world, e, steps=False):
        continue  # 達成された依頼（と、world/ から消えた依頼）ははがす
      if e["status"] == "open" and last_open_day(world, e) < d:
        continue  # 誰も受けないまま受付が終わった
      if e.get("type") in PARTY_TYPES:  # 大物・主の名前・説明は、monsters.json の今の言葉にする
        foe = foe_of(world, e)
        e.update(name=foe["quest"], text=foe.get("text", ""))
      else:
        renew_quest_texts(world, e)
      kept.append(e)
    usual = [e for e in kept if e.get("type") not in PARTY_TYPES]  # 大物・主は、町の枠の外に貼る
    exclude = {e.get("template") for e in usual}
    new = draw_quests(world, town, d, max(0, quests_per_day(world, town) - len(usual)), exclude)
    for i, q in enumerate(new):
      q["id"] = f"{d.isoformat()}-{town}-{i}"
      q.update(posted=d.isoformat(), status="open", holder=None, returned=False)
    boards[town] = kept + new + post_party_quests(world, guild, town, kept, d)
    refreshed[town] = d.isoformat()


def guild_entry(guild: dict, quest: dict) -> dict | None:
  """もののふが持っている依頼の、高札の上の依頼。"""
  return next((e for e in guild.get("towns", {}).get(quest.get("town"), []) if e["id"] == quest.get("id")), None)


def release_orphans(guild: dict, states: dict[str, dict], keep: set | frozenset = frozenset()) -> int:
  """受注中なのに、受けたもののふがもうその依頼を持っていない依頼を失敗にする（翌日、受付中に戻る）。
  states はもののふの ID → 状態。keep のもののふ（状態を読めなかったなど）の依頼はそのまま。戻した件数を返す。"""
  n = 0
  for entries in guild.get("towns", {}).values():
    for e in entries:
      if e.get("status") != "held":
        continue
      holders = holders_of(e)
      if any(h in keep for h in holders):
        continue
      if not any(((states.get(h) or {}).get("quest") or {}).get("id") == e["id"] for h in holders):
        e["status"] = "failed"
        n += 1
  return n


def holders_of(entry: dict) -> list:
  """高札の依頼を受けているもののふの ID の一覧（大物・主は組の全員。ふつうの依頼は 1 人）。"""
  holder = entry.get("holder")
  if isinstance(holder, list):
    return [h for h in holder if isinstance(h, str)]
  return [holder] if isinstance(holder, str) else []


HUNT_TRIP = 1  # 討伐の狩り場までの行動回数（狩り場は町の近く。道の長さによらず 1。#297）


def hunt_steps() -> list[list]:
  """討伐の段取り: 行き（狩り場まで）→ 討伐（何体いても 1 行動で連戦）→ 帰り。[[段取り, 残りの行動力], ...]。"""
  return [["go", HUNT_TRIP], ["hunt", 1], ["back", HUNT_TRIP]]


def danger_rate(world: dict, quest: dict) -> float:
  """配達の危なさの倍率（quests.json の deliveries の dangers の power。危なさのない依頼は 1）。"""
  dangers = (world.get("deliveries") or {}).get("dangers") or []
  danger = quest.get("danger", 0)
  return dangers[danger]["power"] if isinstance(danger, int) and 0 <= danger < len(dangers) else 1.0


def finish_quest(world: dict, quest: dict, town: str) -> dict:
  """必要な行動力と、報酬（お金。#588）をつける（期限はない。#558）。
  討伐は action × 行動力（3）+ kill × 倒す数、配達は action × 行動力（距離）× 危なさの倍率。"""
  base = world["quest_reward"]
  if quest["type"] == "hunt":
    quest["steps"] = hunt_steps()
    quest["away"] = 0  # 町から何行動ぶん離れているか（地図に描く位置）
    cost = sum(n for _, n in quest["steps"])
    gold = base["action"] * cost + base["kill"] * quest["count"]
  else:
    cost = world["dist"][town][quest["place"]]
    gold = base["action"] * cost * danger_rate(world, quest)
  quest.update(town=town, progress=0, deadline=None, cost=cost, reward={"gold": W.half_up(gold)})
  quest.pop("rank", None)
  return quest


def renew_reward(quest: dict) -> None:
  """信頼のあったころの依頼（#558〜#588）の報酬を、同じ額のお金に読み替える（★ も捨てる）。"""
  reward = quest.get("reward")
  if isinstance(reward, dict) and "trust" in reward:
    reward["gold"] = reward.pop("trust")
  quest.pop("rank", None)


def make_town_quest(world: dict, q: dict, town: str) -> dict:
  """町の依頼（quests.json の towns）から、高札に出す依頼を作る。"""
  if q["type"] == "hunt":
    quest = {"type": "hunt", "place": q["to"], "report": town, "monster": q["monster"], "count": q["count"]}
  else:
    quest = {"type": "deliver", "place": q["to"], "report": q["to"], "monster": None, "count": 1}
  quest.update(template=q["id"], name=q["name"], text=q.get("text", ""))
  return finish_quest(world, quest, town)


def common_hunt(world: dict, t: dict, town: str, rng: random.Random) -> dict | None:
  """共通の討伐（町から出る道の 1 本で、その道に出る物の怪を数体）。道を均等に選び、物の怪は道の重み
  （地方と地形の割合）で選び、数は count の範囲から均等に選ぶ。頼み方の文は、倒す数の段階（少ない順）で選ぶ。"""
  roads = [o for o in world["neighbors"][town] if world["road_info"][(town, o)]["monsters"]]
  if not roads:
    return None
  low, high = t["count"]
  other = rng.choice(roads)
  mids, weights = zip(*world["road_info"][(town, other)]["monsters"], strict=True)
  mid = rng.choices(mids, weights)[0]
  count = rng.randint(low, high)
  hs = world.get("hunts") or {}
  places = hs.get("places", {}).get(town, []) + hs.get("places", {}).get("_any", [])
  texts = hs.get("texts", [])
  name = world["monsters"][mid]["name"]
  text = ""
  if places and texts:  # 町の困りごとと、倒す数の段階ごとの頼み方から説明を作る
    tier = min(len(texts) - 1, (count - low) * len(texts) // (high - low + 1))
    text = rng.choice(texts[tier]).format(place=rng.choice(places), monster=name, count=count)
  return {
    "type": "hunt",
    "place": other,
    "report": town,
    "monster": mid,
    "count": count,
    "name": f"{name}の討伐",
    "text": text,
  }


def common_deliver(world: dict, town: str, rng: random.Random) -> dict | None:
  """共通の配達（届け先は season.json の deliver_range 以内の町）。届け先と危なさを均等に選ぶ。
  荷物は、町の荷物とどの町でも使う荷物（_any）のうち、危なさに合うものから選ぶ。"""
  cfg, dist, dv = world["season"], world["dist"][town], world["deliveries"]
  towns = [p for p in world["towns"] if p != town and dist.get(p, cfg["deliver_range"] + 1) <= cfg["deliver_range"]]
  if not towns:
    return None
  to = rng.choice(towns)
  danger = rng.randrange(len(dv["dangers"]))
  cargo = rng.choice(dv["cargo"].get(town, [[]] * len(dv["dangers"]))[danger] + dv["cargo"]["_any"][danger])
  text = rng.choice(dv["dangers"][danger]["texts"]).format(cargo=cargo, to=world["places"][to]["name"])
  quest = {"type": "deliver", "place": to, "report": to, "monster": None, "count": 1}
  quest.update(danger=danger, cargo=cargo, name=f"{cargo}の配達", text=text)
  return quest


def make_quest(world: dict, t: dict, town: str, rng: random.Random) -> dict | None:
  """共通の依頼（討伐か配達）。"""
  quest = common_hunt(world, t, town, rng) if t["type"] == "hunt" else common_deliver(world, town, rng)
  if not quest:
    return None
  quest["template"] = t["id"]
  return finish_quest(world, quest, town)


def patrol(world: dict, state: dict, rng: random.Random) -> dict:
  """合う依頼がないときの旅（報酬なし）。となりの町のどれかへ向かう。目指す町のある気質は、その外にいれば、
  目指す町にいちばん近づくとなりの町へ向かう（#559）。"""
  options = world["neighbors"][state["place"]]
  goals = goal_towns(world, state)
  if goals and state["place"] not in goals:
    near = {o: min(world["dist"].get(o, {}).get(g, W.BIG) for g in goals) for o in options}
    options = [o for o in options if near[o] == min(near.values())]
  to = rng.choice(options)
  return {
    "type": "patrol",
    "name": "旅",
    "template": None,
    "town": None,
    "place": to,
    "report": None,
    "monster": None,
    "count": 1,
    "progress": 0,
    "deadline": None,
    "reward": None,
    "cost": world["roads"][(state["place"], to)],
  }


def quest_detail(world: dict, quest: dict) -> str:
  places = world["places"]
  place = places[quest["place"]]["name"]
  if quest["type"] in PARTY_TYPES:
    foe = foe_of(world, quest)
    where = places[foe["dungeon"]]["name"] if quest["type"] == "boss" else f"{place}の近く"
    return f"{where}で{foe['name']}を {party_size(world, quest['type'])} 人で討つ"
  if quest["type"] == "hunt":
    return (
      f"{places[quest['report']]['name']}と{place}の間の道で"
      f"{world['monsters'][quest['monster']]['name']}を{quest['count']}体討伐"
    )
  if quest["type"] == "deliver":
    return f"{place}へ{quest.get('cargo', '荷物')}を届ける"
  return f"{place}へ旅をする"


def quest_text(world: dict, quest: dict) -> str:
  """依頼の表示。名前があれば「砂狐の討伐（〜を 3 体討伐）」の形にする。"""
  detail = quest_detail(world, quest)
  if quest["type"] == "patrol":
    return detail
  if quest["type"] in PARTY_TYPES:
    label = world["season"]["combat"]["standards"][quest["type"]]["name"]
    return f"【{label}】 {quest.get('name', '依頼')}（{detail}）"
  return f"{quest.get('name', '依頼')}（{detail}）"


def hardness(world: dict, quest: dict) -> float:
  """依頼の手強さ（0〜1）。討伐は倒す数（共通の討伐の数の範囲で）、配達は危なさ（危なさのない町の配達は 0）。"""
  if quest.get("type") == "hunt":
    low, high = next((t["count"] for t in world["quests"] if t["type"] == "hunt"), (1, 1))
    return min(1.0, max(0.0, (quest.get("count", low) - low) / (high - low))) if high > low else 0.0
  n = len((world.get("deliveries") or {}).get("dangers") or [])
  danger = quest.get("danger")
  return danger / (n - 1) if isinstance(danger, int) and n > 1 and 0 <= danger < n else 0.0


def quest_weight(world: dict, state: dict, quest: dict) -> float:
  """気質で決まる、依頼の選びやすさ（#559）。種類の重み（hunt・deliver）×（1 ＋ bold × 手強さ）。
  目指す町（goal_towns）の討伐・目指す町への配達は goal_rate 倍にする。"""
  t = temper(world, state)
  kind = quest.get("type")
  weight = (t[kind] if kind in ("hunt", "deliver") else 1) * (1 + t["bold"] * hardness(world, quest))
  goals = goal_towns(world, state)
  if goals and quest.get("town" if kind == "hunt" else "place") in goals:
    weight *= t["goal_rate"]
  return weight


def pick_quest(board: list, state: dict, rng: random.Random, taken=(), world: dict | None = None) -> dict | None:
  """高札（board）から、もののふが選ぶ、ひとりで受ける依頼（なければ None）。受付中で、その日にまだ受けていない依頼から
  気質の重み（quest_weight）で選ぶ（world を省くと均等）。大物・主は何人かそろわないと受けられないので、朝の糶（pick_bid）でだけ選ぶ。"""
  entries = [e for e in board if e["status"] == "open" and e["id"] not in taken and e.get("type") not in PARTY_TYPES]
  if not entries:
    return None
  if world is None:
    return rng.choice(entries)
  return rng.choices(entries, [quest_weight(world, state, e) for e in entries])[0]


def pick_bid(world: dict, board: list, state: dict, rng: random.Random, party: bool) -> dict | None:
  """朝の糶で、もののふが希望する依頼。受付中の大物・主があれば、bid_rate の割合でそれを望む（party が False なら望まない）。"""
  if party:
    foes = [e for e in board if e["status"] == "open" and e.get("type") in PARTY_TYPES]
    for e in foes:
      if rng.random() < party_cfg(world, e["type"])["bid_rate"]:
        return e
  return pick_quest(board, state, rng, world=world)


def party_battle(world: dict, foe: dict, members: list[dict], rng: random.Random) -> dict:
  """大物・主と、組の全員（状態。並びの順に動く）が生命が満タンから同時に戦う（battle.fight_party）。
  {"win", "time", "timeout", "hp": {ID: 戦いのあとの生命（整数。倒れたら 0）}}。"""
  c = coef(world)
  fighters = team_fighters(world, members)
  result = B.fight_party(fighters, B.fighter(foe["stats"], None, c), rng, c)
  hp = {m["id"]: (math.ceil(f["hp"]) if f["hp"] > 0 else 0) for m, f in zip(members, fighters, strict=True)}
  return {"win": result["win"], "time": result["time"], "timeout": result["timeout"], "hp": hp}


def stay_over(world: dict, state: dict, d: date) -> bool:
  """今いる町に着いた日から、気質の stay_days 日（目指す町の外では away_days 日）たったか（着いた日を 0 日目として数える。数え始めていなければ False。#231）。"""
  t, goals = temper(world, state), goal_towns(world, state)
  stay, limit = state.get("stay"), t["away_days"] if goals and state["place"] not in goals else t["stay_days"]
  try:
    since = date.fromisoformat(stay["since"]) if stay.get("town") == state["place"] else None
  except (AttributeError, KeyError, TypeError, ValueError):
    since = None
  return bool(limit) and since is not None and (d - since).days >= limit


def auction_bidder(state: dict, d: date, world: dict) -> bool:
  """朝の糶に出るか。町にいて、道の途中でなく、依頼を持たず、その日に力尽きて休むのでなく、同じ町に長くいて旅に出るのでない。"""
  if state["last_date"] and d.isoformat() <= state["last_date"]:  # もう進めた日
    return False
  quest = state["quest"]
  trip_done = bool(quest) and quest.get("report") is None and quest.get("progress", 0) >= quest.get("count", 1)
  return not (
    state["place"] not in world["towns"]
    or state["road"]
    or (quest is not None and not trip_done)  # 着き終えた旅は、次の行動で片付くので、依頼を持っていないのと同じ
    or stay_over(world, state, d)
  )


def morning_auction(world: dict, guild: dict, d: date, states: dict[str, dict], order: list[str]) -> None:
  """毎朝の糶（#426）。町ごとに、糶に出るもののふが 1 つずつ希望を出し、重なった依頼はくじで決める。
  外れたもののふは、残りの依頼から選び直す（受けられる依頼がなくなるまで）。決まった依頼は guild["auction"] に入れ、
  そのもののふの番に受ける（その日だけで、保存しない）。糶に出なかったもののふは、その日は依頼を受けない。"""
  towns: dict[str, list[str]] = {}
  for hid in order:
    try:
      ok = auction_bidder(states[hid], d, world)
    except Exception:  # noqa: BLE001  そのもののふは、自分の番で失敗として扱う（ほかのもののふの糶は続ける）
      ok = False
    if ok:
      towns.setdefault(states[hid]["place"], []).append(hid)
  auction: dict = {"bidders": [hid for hids in towns.values() for hid in hids], "won": {}, "notes": {}, "parties": {}}
  guild["auction"] = auction
  if not towns:
    return
  refresh_guild(world, guild, d, sorted(towns))

  def note(hid: str, text: str) -> None:
    auction["notes"].setdefault(hid, []).append(text)

  for town, hids in towns.items():
    name = world["places"][town]["name"]
    board_ = guild["towns"].get(town, [])
    free = {e["id"] for e in board_ if e["status"] == "open"}
    left, lost, rnd = list(hids), set(), 0
    while left:
      rnd += 1
      bids: dict[str, list[str]] = {}
      for hid in left:
        rng = random.Random(f"auction-{d.isoformat()}-{hid}-{rnd}")
        # 大物・主を望むのは最初の回だけ（回をまたいで希望者を合わせないので、あとの回は 1 人で受ける依頼から選ぶ）
        e = pick_bid(world, [e for e in board_ if e["id"] in free], states[hid], rng, rnd == 1)
        if e is not None:
          bids.setdefault(e["id"], []).append(hid)
        elif hid in lost:
          note(hid, f"{name}の糶で、くじに外れ続け、受けられる依頼がなくなった")
      left = []
      rng = random.Random(f"auction-{d.isoformat()}-{town}-{rnd}")
      for eid, bidders in bids.items():
        e = next(x for x in board_ if x["id"] == eid)
        rng.shuffle(bidders)
        if e.get("type") in PARTY_TYPES:
          left += form_party(world, auction, e, bidders, states, d, name)
          if e["id"] in auction["parties"]:
            free.discard(eid)
          continue
        winner = bidders[0]
        free.discard(eid)
        auction["won"][winner] = eid
        if len(bidders) > 1:
          note(winner, f"{name}の糶で、{e['name']}を {len(bidders)} 人で取り合い、くじに当たった")
        elif winner in lost:
          note(winner, f"{name}の糶で、くじに外れ、{e['name']}にした")
        else:
          note(winner, f"{name}の糶で、望みの{e['name']}に決まった")
        for h in bidders[1:]:
          lost.add(h)
          left.append(h)


def form_party(world: dict, auction: dict, e: dict, bidders: list[str], states: dict, d: date, town: str) -> list[str]:
  """大物・主の依頼の組を作る。希望者（くじの順）が人数に届けば、先頭から人数分で組になり、その場で戦いの結果を決める
  （挑むときは全員生命が満タンなので、朝の能力で決まる）。届かなければ組にならない。
  組に入れなかったもののふを返す（ひとりで受ける依頼を選び直す）。"""
  size = party_size(world, e["type"])
  foe = foe_of(world, e)
  if len(bidders) < size:
    for hid in bidders:
      auction["notes"].setdefault(hid, []).append(f"{town}の糶で{e['name']}を望んだが、{size} 人そろわなかった")
    return bidders
  members = bidders[:size]
  rng = random.Random(f"party-{d.isoformat()}-{e['id']}")
  battle = party_battle(world, foe, [states[h] for h in members], rng)
  names = {h: states[h]["name"] for h in members}
  auction["parties"][e["id"]] = {"members": members, "names": names, "battle": battle}
  for hid in members:
    auction["won"][hid] = e["id"]
    others = "・".join(names[h] for h in members if h != hid)
    auction["notes"].setdefault(hid, []).append(f"{town}の糶で、{others}と組んで{e['name']}に挑むことになった")
  for hid in bidders[size:]:
    auction["notes"].setdefault(hid, []).append(f"{town}の糶で{e['name']}を望んだが、くじに外れた")
  return bidders[size:]


# ---- 1 日分を進める -------------------------------------------------------------------
class Day:
  """1 日分の出来事を記録しながら進める。"""

  def __init__(self, world: dict, state: dict, today: date, rng: random.Random, guild: dict | None = None):
    self.world, self.state, self.today, self.rng = world, state, today, rng
    self.cfg = world["season"]
    self.hero = state["hero"]
    self.events: list[str] = []
    self.fallen = False
    self.learned = False  # 今日、道場で特性を学んだか（1 日 1 回）
    self.starved = False  # 今日、空腹で生命が削られたと日誌に書いたか（1 日 1 回。#590）
    self.tactic_learned = False  # 今日、道場で戦法を覚えたか（1 日 1 回。#574）
    self.reported = False  # 今日、依頼を報告したか（長くいた町から旅に出るのは、次の日の朝にする）
    self.guild = guild if guild is not None else new_guild()  # 全員で共有する高札（None なら、このもののふだけの高札）

  def log(self, text: str) -> None:
    self.events.append(text)

  @property
  def stats(self) -> dict:
    return stats(self.world, self.state)

  @property
  def gold(self) -> int:
    """持っているお金（文。どの町でも使える。#588）。"""
    return self.hero["gold"]

  def add_gold(self, n: int) -> None:
    """お金を n 増やす（負なら使う）。"""
    self.hero["gold"] += n

  def town_name(self, town: str) -> str:
    return self.world["places"][town]["name"]

  # 戦い ----------------------------------------------------------------------------
  def battle(self, monster: dict, power: float = 1.0) -> bool:
    """物の怪と一騎打ちをする（生命は今の生命から。戦うと満腹が hunger.per_battle 減る）。power は物の怪の能力の倍率（危ない配達・散策の強い物の怪）。
    力尽きたら False。時間切れで決着がつかなければ、物の怪は逃げる（倒した数に入らない）。"""
    s = self.stats
    self.hero["full"] = max(0, self.hero["full"] - self.cfg["hunger"]["per_battle"])
    me = fighter(self.world, self.state, self.hero["hp"])
    foe = B.fighter(B.scaled(monster["stats"], power), None, coef(self.world))
    result = B.fight(me, foe, self.rng, coef(self.world))
    self.hero["hp"] = min(s["max_hp"], math.ceil(me["hp"])) if me["hp"] > 0 else 0
    name = monster["name"] if power == 1 else f"手強い{monster['name']}"
    if self.hero["hp"] <= 0:
      self.log(f"{name}に敗れた")
      return False
    if result["timeout"]:
      self.log(f"{name}と決着がつかず、逃げられた")
      self.eat_after_battle()
      return True
    self.state["record"]["kills"] += 1
    self.state["slain"][monster["id"]] = self.state["slain"].get(monster["id"], 0) + 1
    self.log(f"{name}を倒した（{result['time']:.0f}秒）")
    self.eat_after_battle()
    return True

  # 食料と満腹（#590） ---------------------------------------------------------------------
  def life_text(self) -> str:
    return f"生命 {self.hero['hp']}/{self.stats['max_hp']}・満腹 {self.hero['full']}"

  def can_eat(self, fid: str) -> bool:
    """食料 fid を持っていて、食べても満腹が hunger.max を超えないか。"""
    item = food_items(self.world)[fid]
    return self.hero["food"].get(fid, 0) > 0 and self.hero["full"] + item["full"] <= self.cfg["hunger"]["max"]

  def eat(self, fid: str, why: str = "") -> None:
    """食料 fid を 1 つ食べる（生命は最大生命の heal、満腹は full だけ戻る。どちらも最大を超えない）。"""
    hero, item, max_hp = self.hero, food_items(self.world)[fid], self.stats["max_hp"]
    hero["food"][fid] -= 1
    if not hero["food"][fid]:
      del hero["food"][fid]
    hero["hp"] = min(max_hp, hero["hp"] + int(max_hp * item["heal"]))
    hero["full"] = min(self.cfg["hunger"]["max"], hero["full"] + item["full"])
    self.log(f"{why}{item['name']}を食べた（{self.life_text()}）")

  def best_food(self, key: str) -> str | None:
    """持っていて今食べられる食料のうち、key（heal か full）がいちばん多いもの（同じなら安いもの）。なければ None。"""
    items = food_items(self.world)
    ok = [f for f in self.hero["food"] if self.can_eat(f)]
    return max(ok, key=lambda f: (items[f][key], -items[f]["price"]), default=None)

  def eat_after_battle(self) -> None:
    """戦いのあと、生命が最大生命の food.eat_below を下回っていたら、生命のよく戻る食料を 1 つ食べる。"""
    if 0 < self.hero["hp"] < self.stats["max_hp"] * self.cfg["food"]["eat_below"]:
      if fid := self.best_food("heal"):
        self.eat(fid)

  def eat_if_hungry(self) -> None:
    """満腹が food.hungry_below を下回っていたら、満腹のよく戻る食料を 1 つ食べる（行動の前に）。"""
    if self.hero["full"] < self.cfg["food"]["hungry_below"]:
      if fid := self.best_food("full"):
        self.eat(fid, "腹が減ったので、")

  def get_hungry(self) -> None:
    """1 行動ぶん満腹が減る（hunger.per_action）。満腹が 0 なら、生命が最大生命の starve_rate だけ削られる（1 は残す）。"""
    hero, hunger = self.hero, self.cfg["hunger"]
    hero["full"] = max(0, hero["full"] - hunger["per_action"])
    if hero["full"] == 0 and hero["hp"] > 1:
      hero["hp"] = max(1, hero["hp"] - math.ceil(self.stats["max_hp"] * hunger["starve_rate"]))
      if not self.starved:
        self.starved = True
        self.log(f"腹が減って、生命が削られていく（{self.life_text()}）")

  # 道場 ----------------------------------------------------------------------------
  def draw_skill(self, town: str) -> dict:
    """town の道場で学ぶ特性。能力は町の地方の能力（season.json の dojo）。種類と値はランダム。"""
    sk, rng = self.cfg["skills"], self.rng
    kinds = list(sk["kinds"])
    kind = rng.choices(kinds, [sk["kinds"][k] for k in kinds])[0]
    values, weights = zip(*sk[kind], strict=True)
    return {"stat": dojo_stat(self.world, town), "kind": kind, "value": rng.choices(values, weights)[0]}

  def learn_skill(self, town: str) -> None:
    """町の道場でスキルを学ぶ（1 日 1 回。行動回数は使わない）。代金（skills.price）はお金で払い、
    払っても旅籠 1 泊分のお金が残るときだけ学ぶ。
    学んだ特性は、空きがあれば付け、埋まっていれば、付け替えて強くなるときだけ付け替える（attach_skill）。"""
    price = self.cfg["skills"]["price"]
    if self.learned or self.gold < price + self.cfg["inn"]["price"]:
      return
    self.learned = True
    self.add_gold(-price)
    self.state["record"]["skills_learned"] += 1
    skill = self.draw_skill(town)
    self.attach_skill(skill, f"{self.town_name(town)}の道場で〔{skill_text(self.world, skill)}〕を学んだ（-{price}文）")

  def attach_skill(self, skill: dict, head: str) -> None:
    """学んだ特性を付ける（#576）。skills.size に満たなければ、そのまま付ける（同じ能力が重なってもよい）。
    埋まっていれば、今の自分と、今の特性 1 つずつと入れ替えた自分を調練の型と戦わせて（type_power）、
    勝つ割合がいちばん高くなる 1 つと入れ替える（同じなら、上がる量の少ない特性と）。今より上がらなければ、
    同じ能力で上がる量の少ない特性があれば、そのうちいちばん少ないものと入れ替え、なければ付けない。head は日誌の書き出し。"""
    skills, size = self.state["skills"], skill_size(self.world)
    if len(skills) < size:
      skills.append(skill)
      self.log(f"{head}。特性に付けた（{len(skills)}/{size}）")
      return
    seed = f"swap-{self.state['id']}-{self.today.isoformat()}"
    before = type_power(self.world, self.state, skills, seed)
    tried: dict = {}  # 同じ特性と入れ替えるときは 1 度だけ戦わせる
    best = None
    for i, now in enumerate(skills):
      key = (now["stat"], now["kind"], now["value"])
      if key not in tried:
        tried[key] = type_power(self.world, self.state, [*skills[:i], skill, *skills[i + 1 :]], seed)
      rank = (tried[key], -skill_gain(self.state, now))
      if best is None or rank > best[0]:
        best = (rank, i)
    (after, _), i = best
    odds = f"（調練の型に勝つ割合 {before:.0%} → {after:.0%}）"
    gain = skill_gain(self.state, skill)
    weaker = [j for j, now in enumerate(skills) if now["stat"] == skill["stat"] and skill_gain(self.state, now) < gain]
    if after > before:
      now_text = skill_text(self.world, skills[i])
      skills[i] = skill
      self.log(f"{head}。〔{now_text}〕と付け替えた{odds}")
    elif weaker:  # 戦わせて差が出なくても、同じ能力で上がる量が少ない特性より強い
      j = min(weaker, key=lambda j: skill_gain(self.state, skills[j]))
      now_text = skill_text(self.world, skills[j])
      skills[j] = skill
      self.log(f"{head}。同じ能力で上がる量の少ない〔{now_text}〕と付け替えた")
    else:
      self.log(f"{head}が、どれと替えても強くならないので、付けなかった（調練の型に勝つ割合 {before:.0%}）")

  def learn_tactic(self, town: str) -> None:
    """町の道場で戦法を覚える（1 日 1 回。お金は使わない。#574・#578）。町で覚えられるのは、その町の大物の戦法と、
    その町に依頼を貼る主の戦法。その大物・主の型の物の怪を tactics.kills（大物 40・主 50）体倒していて、
    戦法の枠（討ったことのある大物・主の種類の数）に空きがあるとき覚える。2 つ覚えられれば、season.json の並びで先のもの。"""
    state = self.state
    if self.tactic_learned or len(state["tactics"]) >= tactic_slots(self.world, state):
      return
    kills = type_kills(self.world, state)
    for tid, t in tactics(self.world).items():
      foe = tactic_foe(self.world, tid)
      if tid in state["tactics"] or foe["town"] != town or kills.get(foe["type"], 0) < tactic_need(self.world, tid):
        continue
      self.tactic_learned = True
      state["tactics"].append(tid)
      label = tactic_label(self.world, tid)
      self.log(f"{self.town_name(town)}の道場で、{foe['name']}の{label}〔{t['name']}〕を覚えた（{t['text']}）")
      return

  # 町 --------------------------------------------------------------------------------
  def visit_town(self, town: str) -> None:
    """町に着いた: 依頼の報告・あふれた食料を売る・道場（生命は旅籠で休むか、食料を食べないと戻らない）。"""
    state = self.state
    state["home_town"] = town
    self.mark_stay(town)
    quest = state["quest"]
    if quest and quest["type"] in ("deliver", "patrol") and quest["place"] == town:
      quest["progress"] = quest["count"]
    if quest and quest["report"] == town and quest["progress"] >= quest["count"]:
      self.report(quest)
    self.sell_food(town)
    self.learn_skill(town)
    self.learn_tactic(town)

  def settle(self, quest: dict, status: str) -> bool:
    """高札の依頼を、達成（done）か失敗（failed）にする（翌日の朝に入れ替わる・受付中に戻る）。
    変えたら True（大物・主は、組のうち最初に報告した 1 人だけが変える）。"""
    entry = guild_entry(self.guild, quest)
    if entry and entry["status"] == "held" and self.state["id"] in holders_of(entry):
      entry["status"] = status
      return True
    return False

  def report(self, quest: dict) -> None:
    if quest["type"] in PARTY_TYPES:
      self.report_party(quest)
      return
    self.reported = True
    self.settle(quest, "done")
    gold = quest["reward"]["gold"]
    self.add_gold(gold)
    record = self.state["record"]
    record["quests_done"] += 1
    if quest["type"] in ("hunt", "deliver"):
      record["hunts_done" if quest["type"] == "hunt" else "delivers_done"] += 1
    self.state["quest"] = None
    self.log(f"依頼達成！{quest_text(self.world, quest)}（+{gold}文）")

  def report_party(self, quest: dict) -> None:
    """大物・主を討って帰った: 1 人ごとに、お金を受け取る。はじめて討った相手なら、戦法の枠が 1 つ開く（#574）。
    大物を討つと、その地方の討たれた大物の数が 1 つ増える（組の最初の 1 人が数える。主が目覚める数）。"""
    self.reported = True
    foe = foe_of(self.world, quest)
    if self.settle(quest, "done") and quest["type"] == "elite" and foe["area"]:
      area = self.guild.setdefault("areas", {}).setdefault(foe["area"], {})
      area["elites"] = area.get("elites", 0) + 1
    reward, record = quest["reward"], self.state["record"]
    self.add_gold(reward["gold"])
    record["quests_done"] += 1
    record["elites_won" if quest["type"] == "elite" else "bosses_won"] += 1
    first = foe["id"] not in self.state["slain"]
    self.state["slain"][foe["id"]] = self.state["slain"].get(foe["id"], 0) + 1
    self.state["quest"] = None
    self.log(f"依頼達成！{quest_text(self.world, quest)}（+{reward['gold']}文）")
    if first:
      self.log(f"はじめて{foe['name']}を討ち、戦法の枠が 1 つ開いた（{tactic_slots(self.world, self.state)} 枠）")

  def sell_food(self, town: str) -> None:
    """持っている食料が food.keep より多ければ、安い順に売って keep 個にする（生命のよく戻る食料を残す。#590）。"""
    items, sold, gold = food_items(self.world), {}, 0
    while food_count(self.hero) > self.cfg["food"]["keep"]:
      fid = min(self.hero["food"], key=lambda f: (items[f]["price"], list(items).index(f)))
      self.hero["food"][fid] -= 1
      if not self.hero["food"][fid]:
        del self.hero["food"][fid]
      sold[fid] = sold.get(fid, 0) + 1
      gold += items[fid]["price"]
    if sold:
      self.add_gold(gold)
      text = "・".join(f"{items[f]['name']}{n}つ" for f, n in sold.items())
      self.log(f"{self.town_name(town)}で、持ちきれない{text}を売った（+{gold}文）")

  def gather(self, terrains: list[str], n: int) -> list[str]:
    """土地 terrains（道の地形）から食料を n 個採る（1 個ずつ、採れる土地と品はランダム。food.carry まで）。
    採った食料の名前の一覧を返す（その土地で採れるものがない・持ちきれないなら少ない）。"""
    lands = [t for t in terrains if terrain_foods(self.world, t)]
    got = []
    for _ in range(n):
      if not lands or not food_room(self.world, self.hero):
        break
      fid = self.rng.choice(terrain_foods(self.world, self.rng.choice(lands)))
      self.hero["food"][fid] = self.hero["food"].get(fid, 0) + 1
      self.state["record"]["gathered"] += 1
      got.append(food_items(self.world)[fid]["name"])
    return got

  def gather_trip(self, town: str) -> bool:
    """1 行動で、町から出る道の 1 つへ採取に行き、同じ町に戻る（#590）。gather_events の出来事が起き
    （物の怪に出会えば戦う）、力尽きなければ道の地形の食料を food.gather 個採る。あふれた食料は町で売る。力尽きたら False。"""
    other = self.rng.choice(self.world["neighbors"][town])
    info, name = self.world["road_info"][(town, other)], self.town_name(town)
    self.log(f"{name}から{self.town_name(other)}への道へ、食料を採りに出た")
    table = self.cfg["gather_events"]
    kind = self.rng.choices(list(table), list(table.values()))[0]
    if kind in ("battle", "strong_battle") and info["monsters"]:
      mids, weights = zip(*info["monsters"], strict=True)
      monster = self.world["monsters"][self.rng.choices(mids, weights)[0]]
      if not self.battle(monster, self.cfg["strong_power"] if kind == "strong_battle" else 1):
        return False
    got = self.gather(info["terrain"], self.rng.randint(*self.cfg["food"]["gather"]))
    keep = self.cfg["food"]["keep"]
    self.log(f"{'・'.join(got)}を採った（食料 {food_count(self.hero)}/{keep}）" if got else "何も採れなかった")
    self.sell_food(town)
    return True

  def mark_stay(self, town: str) -> None:
    """町にいる日を数え始める（別の町に着いたときだけ。同じ町に戻っても数え直さない）。"""
    stay = self.state.get("stay")
    try:
      ok = isinstance(stay, dict) and stay.get("town") == town and bool(date.fromisoformat(stay["since"]))
    except (KeyError, TypeError, ValueError):  # 着いた日が壊れていたら、今日から数え直す
      ok = False
    if not ok:
      self.state["stay"] = {"town": town, "since": self.today.isoformat()}

  def take_quest(self, town: str) -> None:
    self.mark_stay(town)
    places = self.world["places"]
    if stay_over(self.world, self.state, self.today):  # 居ついたので、依頼を受けずに旅に出る
      if self.reported:  # 今日、依頼から帰ってきたばかり: 今日は残りの行動をして、旅は次の日の朝
        self.state["taken"].append(f"{self.today.isoformat()}-back")
        return
      quest = patrol(self.world, self.state, self.rng)
      self.state["taken"].append(f"{self.today.isoformat()}-patrol")
      self.log(f"{places[town]['name']}に長くいたので、{places[quest['place']]['name']}へ旅に出る")
      self.state["quest"] = quest
      return
    refresh_guild(self.world, self.guild, self.today, [town])
    board_, auction, name = self.guild["towns"].get(town, []), self.guild.get("auction"), places[town]["name"]
    if auction is None:  # 糶をしないとき（もののふを 1 人ずつ動かすテストなど）は、早い者勝ち
      entry = pick_quest(board_, self.state, self.rng, self.state["taken"], self.world)
    else:  # 依頼は毎朝の糶で決まる（#426）
      hid = self.state["id"]
      if hid not in auction["bidders"]:  # 朝の糶に出ていない（1 日の途中で帰ってきた、など）: 次の朝まで受けない
        self.state["taken"].append(f"{self.today.isoformat()}-wait")
        self.log(f"{name}の口入れ屋の糶は朝のうちに終わっていた。次の朝の糶を待つ")
        return
      for note in auction["notes"].get(hid, []):
        self.log(note)
      won = auction["won"].get(hid)
      entry = next(
        (e for e in board_ if e["id"] == won and (e["status"] == "open" or hid in holders_of(e))),
        None,
      )
      if entry and entry.get("type") in PARTY_TYPES:
        self.join_party(entry, auction["parties"][entry["id"]], town)
        return
    if entry:
      entry.update(status="held", holder=self.state["id"])
      # 深く写す（高札の依頼と段取りの一覧を共有しない）。段取り・進み・行動力・報酬は最初の状態から作り直す
      quest = finish_quest(self.world, copy.deepcopy({k: v for k, v in entry.items() if k not in GUILD_FIELDS}), town)
      self.state["taken"].append(quest["id"])
      self.log(f"{name}の口入れ屋で依頼を受けた: {quest_text(self.world, quest)}（行動力 {quest['cost']}）")
    elif town in goal_towns(self.world, self.state):  # 目指す町にいる気質は、旅に出ずに町にとどまる（#559）
      self.state["taken"].append(f"{self.today.isoformat()}-stay")
      self.log(f"{name}の口入れ屋には受けられる依頼がない。{name}を離れず、まわりで食料を採る")
      return
    else:  # 受けられる依頼がない（ほかのもののふに取られた）ので、旅に出る
      quest = patrol(self.world, self.state, self.rng)
      self.state["taken"].append(f"{self.today.isoformat()}-patrol")  # 旅もその日の 1 回に数える
      self.log(f"{name}の口入れ屋には受けられる依頼がない。{places[quest['place']]['name']}へ旅に出る")
    self.state["quest"] = quest

  def join_party(self, entry: dict, party: dict, town: str) -> None:
    """朝の糶で組になった大物・主の依頼を受ける。戦いの結果は、組ができたときに決まっている（朝の能力で、全員生命が満タン）。"""
    hid = self.state["id"]
    # 組のうち最初に受けた 1 人が、高札を受注中にする（ほかの人が先に戦い終え、高札が片づいていることもある）
    if entry["status"] == "open":
      entry.update(status="held", holder=list(party["members"]))
    quest = copy.deepcopy({k: v for k, v in entry.items() if k not in (*GUILD_FIELDS, "woke")})
    battle = party["battle"]
    quest.update(
      members=list(party["members"]),
      allies=[party["names"][h] for h in party["members"] if h != hid],
      battle={"win": battle["win"], "time": battle["time"], "timeout": battle["timeout"], "hp": battle["hp"][hid]},
      steps=copy.deepcopy(party_cfg(self.world, entry["type"])["steps"]),
    )
    self.state["taken"].append(quest["id"])
    self.state["quest"] = quest
    self.log(f"{self.world['places'][town]['name']}の口入れ屋で依頼を受けた: {quest_text(self.world, quest)}")

  def party_step(self, quest: dict) -> bool:
    """大物・主の依頼を 1 行動ぶん進める（行き → 戦い → 帰り。道の出来事は起きない）。戦いは朝に決まった結果のとおり。
    負けて倒れたら False（力尽きる）。負けても倒れなかった（時間切れで逃げられたときも）なら、依頼は失敗で、生命はそのまま。"""
    foe, places = foe_of(self.world, quest), self.world["places"]
    allies = "・".join(quest["allies"])
    where = places[foe["dungeon"]]["name"] if quest["type"] == "boss" else f"{places[quest['town']]['name']}の近く"
    phase = quest["steps"][0]
    if phase[0] == "go":
      if not quest.get("away"):
        self.log(f"{allies}とともに、{foe['name']}の待つ{where}へ向かった")
      else:
        self.log(f"{where}への道を進んだ")
      quest["away"] = quest.get("away", 0) + 1
    elif phase[0] == "fight":
      battle, hero = quest["battle"], self.hero
      max_hp = self.stats["max_hp"]
      if battle["win"]:
        hero["hp"] = max(1, min(max_hp, battle["hp"]))
        self.log(
          f"{allies}と力を合わせ、{foe['name']}を討ち取った！（{battle['time']:.0f}秒。生命 {hero['hp']}/{max_hp}）"
        )
        quest["progress"] = quest["count"]
      elif battle["hp"] <= 0:
        self.log(f"{allies}とともに{foe['name']}に挑んだが、敗れた")
        return False
      else:
        hero["hp"] = min(max_hp, battle["hp"])
        what = "決着がつかず、逃げられた" if battle["timeout"] else "敗れ、生きて退いた"
        self.log(f"{allies}とともに{foe['name']}に挑んだが、{what}（生命 {hero['hp']}/{max_hp}）")
        self.fail_quest(f"{foe['name']}を討てなかった")
        return True
    else:
      quest["away"] = max(0, quest.get("away", 0) - 1)
    phase[1] -= 1
    if phase[1] <= 0:
      quest["steps"].pop(0)
    if not quest["steps"]:
      quest["away"] = 0
      self.log(f"{places[quest['town']]['name']}に戻った")
      self.visit_town(quest["town"])
    return True

  def fail_quest(self, why: str) -> None:
    quest = self.state["quest"]
    self.state["quest"] = None
    if quest and quest["type"] != "patrol":
      self.settle(quest, "failed")
      self.state["record"]["quests_failed"] += 1
      self.log(f"依頼失敗（{why}）: {quest_text(self.world, quest)}")

  # 道 --------------------------------------------------------------------------------
  def danger_power(self) -> float:
    """配達を運んでいる途中なら、その配達の危なさで決まる、道で出会う物の怪の強さの倍率（quests.json の deliveries）。"""
    quest = self.state["quest"]
    if not quest or quest.get("type") != "deliver" or quest.get("progress", 0) >= quest.get("count", 1):
      return 1.0
    return danger_rate(self.world, quest)

  def road_event(self, a: str, b: str) -> bool:
    """道を 1 行動進んだときの出来事（road_events）。力尽きたら False。
    gather なら道の地形の食料を 1 つ採る（持ちきれなければ景色。#590）。"""
    info = self.world["road_info"][(a, b)]
    table = self.cfg["road_events"]
    kind = self.rng.choices(list(table), list(table.values()))[0]
    if kind == "battle" and info["monsters"]:
      mids, weights = zip(*info["monsters"], strict=True)
      monster = self.world["monsters"][self.rng.choices(mids, weights)[0]]
      return self.battle(monster, self.danger_power())
    if kind == "gather" and (got := self.gather(info["terrain"], 1)):
      self.log(f"道の途中で{got[0]}を採った（食料 {food_count(self.hero)}）")
      return True
    texts = [t for k in info["terrain"] for t in self.cfg.get("terrain_scenery", {}).get(k, [])]
    self.log(self.rng.choice(texts or self.cfg["scenery"]))
    return True

  def fall(self) -> None:
    state, hero = self.state, self.hero
    state["record"]["deaths"] += 1
    state.update(place=state["home_town"], road=None)
    town = self.world["places"][state["home_town"]]["name"]
    self.log(f"力尽きた… {town}で目を覚ました")
    self.fail_quest("力尽きた")
    hero["hp"] = 1  # 生命 1 で目を覚ます（旅籠か野宿で戻す。#558）
    self.fallen = True

  # 行動 --------------------------------------------------------------------------------
  def step(self, road: dict) -> bool:
    """今の道を 1 行動ぶん進む（出来事が起き、残りが 0 なら町に着く）。力尽きたら False。"""
    state = self.state
    origin = state["place"]
    road["left"] -= 1
    state["road"] = road
    if not self.road_event(origin, road["to"]):
      return False
    if road["left"] > 0:  # まだ道の途中
      return True
    state.update(place=road["to"], road=None)
    self.log(f"{self.world['places'][road['to']]['name']}に着いた")
    self.visit_town(road["to"])
    return True

  def go(self, to: str) -> bool:
    """となりの町 to への道に出て、1 行動ぶん進む。"""
    return self.step({"to": to, "left": self.world["roads"][(self.state["place"], to)]})

  def move_toward(self, target: str) -> bool:
    """target へ最短経路で 1 行動ぶん進む。"""
    if self.state["road"]:
      return self.step(self.state["road"])
    return self.go(self.world["next"][self.state["place"]][target])

  def hunt_step(self, quest: dict) -> bool:
    """討伐の依頼を 1 行動ぶん進める（行き・帰りは道の出来事。討伐は 1 行動で、残りの目的の物の怪と 1 体ずつ連戦する。
    生命は減ったまま次の物の怪へ。逃げられた物の怪は数えない。途中で力尽きても倒した分のお金は残る）。"""
    if not quest.get("steps"):  # 段取りが壊れている（読み込みで捨てるので、ふつうは起きない）。止まらずに失敗にする
      self.fail_quest("段取りが壊れていた")
      return True
    phase = quest["steps"][0]
    if phase[0] == "hunt":
      monster = self.world["monsters"][quest["monster"]]
      left = quest["count"] - quest["progress"]
      if left > 1:
        self.log(f"{monster['name']}が{left}体現れた")
      for _ in range(left * 3):  # 逃げられ続けても止まるように、戦うのは残りの 3 倍まで
        if quest["progress"] >= quest["count"]:
          break
        kills = self.state["record"]["kills"]
        if not self.battle(monster):
          return False
        quest["progress"] += self.state["record"]["kills"] - kills
      if quest["progress"] >= quest["count"]:
        self.log(f"討伐の目標を果たした（{quest['count']}体）")
      else:  # 逃げられ続けた: 倒した数のまま、残りはあきらめて帰る（達成にはならない）
        self.log("物の怪に逃げられ続け、討伐をあきらめた")
        quest["giveup"] = True
        quest["progress"] = quest["count"]
      phase[1] = 1
    else:
      if not self.road_event(quest["report"], quest["place"]):
        return False
      quest["away"] += 1 if phase[0] == "go" else -1
    phase[1] -= 1
    if phase[1] <= 0:
      quest["steps"].pop(0)
    if not quest["steps"]:  # 町に帰ってきた
      quest["away"] = 0
      self.log(f"{self.world['places'][quest['report']]['name']}に戻った")
      if quest.get("giveup"):
        self.fail_quest("物の怪に逃げられた")
      self.visit_town(quest["report"])
    return True

  def wants_inn(self) -> bool:
    """生命が最大生命の prep.inn_below を下回っているか（休む。旅籠代がなければ野宿）。"""
    return self.hero["hp"] < self.stats["max_hp"] * self.cfg["prep"]["inn_below"]

  def rest_at_inn(self, town: str) -> bool:
    """1 行動休む。お金で旅籠代が払えれば旅籠で生命が全回復し、満腹も inn.full だけ戻る（#590）。
    払えなければ野宿で、持っている食料を 1 つ食べ（生命のよく戻るもの）、最大生命の rest_heal_rate だけ回復する（#558）。"""
    max_hp, cost = self.stats["max_hp"], self.cfg["inn"]["price"]
    if self.gold >= cost:
      self.add_gold(-cost)
      self.hero["hp"] = max_hp
      self.hero["full"] = min(self.cfg["hunger"]["max"], self.hero["full"] + self.cfg["inn"]["full"])
      self.log(f"{self.town_name(town)}の旅籠で休んだ（-{cost}文、{self.life_text()}）")
      return True
    if fid := self.best_food("heal"):
      self.eat(fid, "野宿の焚き火で、")
    self.hero["hp"] = min(max_hp, self.hero["hp"] + int(max_hp * self.cfg["rest_heal_rate"]))
    self.log(f"{self.town_name(town)}の外れで野宿した（{self.life_text()}）")
    return True

  def act(self) -> bool:
    """1 行動。力尽きたら False。依頼を受けるのは 1 日 1 回で、受けるのに行動回数は使わない。"""
    state = self.state
    for _ in range(5):  # 町での受注・報告は行動回数を使わない
      if state["road"]:  # 道の途中は、生命が減っても引き返さずに進む
        return self.step(state["road"])
      place, quest = state["place"], state["quest"]
      if quest is None:
        if self.wants_inn():  # 依頼を持っていないときだけ、旅籠で休む
          return self.rest_at_inn(place)
        # 今日はもう依頼を受けた（旅に出た）か、食料が food.low 個以下なら、依頼の前に採取に行く（#590）。
        # 朝の糶で依頼が決まっていれば、先に受ける（決まった依頼・組を、採取のあいだに取りこぼさない）
        auction = self.guild.get("auction")
        won = bool(auction and auction["won"].get(state["id"]))
        if state["taken"] or (food_count(self.hero) <= self.cfg["food"]["low"] and not won):
          return self.gather_trip(place)
        self.take_quest(place)
        continue
      if quest["type"] == "hunt":
        return self.hunt_step(quest)
      if quest["type"] in PARTY_TYPES:
        return self.party_step(quest)
      if quest["progress"] >= quest["count"]:
        if quest["report"] is None:  # 旅は報告しない
          state["quest"] = None
          continue
        if place == quest["report"]:
          self.visit_town(place)
          continue
        return self.move_toward(quest["report"])
      if place == quest["place"]:  # もう目的の町にいる（地図が変わって町に戻されたときなど）
        self.visit_town(place)
        continue
      return self.move_toward(quest["place"])
    return True


def advance(world: dict, state: dict, today: date, actions: int | None = None, guild: dict | None = None) -> bool:
  """today の分を進める（actions を省くと season.json の actions_per_day）。処理済み（last_date 以前の日付）なら何もせず False。"""
  if state["last_date"] and today.isoformat() <= state["last_date"]:
    return False
  rng = random.Random(f"{today.isoformat()}-{state['id']}")
  state["day"] += 1
  state["last_date"] = today.isoformat()
  state["taken"] = []
  if guild is not None:  # 朝の高札にする（前の日の達成・失敗は、ここで入れ替わる・受付中に戻る）
    refresh_guild(world, guild, today)
  day = Day(world, state, today, rng, guild)
  day.events.extend(state.pop("inbox", None) or [])
  if actions is None:
    actions = world["season"]["actions_per_day"]
  town = state["place"]
  if state["day"] == 1 and not state["road"]:
    day.visit_town(town)  # 旅立ちの日は最初の町で支度する
  if actions == 0:
    hero = state["hero"]
    hero["hp"] = min(day.stats["max_hp"], hero["hp"] + int(day.stats["max_hp"] * world["season"]["rest_heal_rate"]))
    day.log(rng.choice(world["season"]["rest"]))
  for _ in range(actions):
    day.eat_if_hungry()
    if not day.act():
      day.fall()
      break
    day.get_hungry()
  state["last"] = {"date": today.isoformat(), "actions": actions, "events": day.events}
  state["journal"] = (
    [{"date": today.isoformat(), "actions": actions, "text": " / ".join(day.events)}] + state["journal"]
  )[:JOURNAL_DAYS]
  return True


# ---- 総当たりの番付 -------------------------------------------------------------------
def duel(world: dict, a: dict, b: dict, rng: random.Random) -> tuple[int, int]:
  """もののふ a と b（状態）が、combat.duel_bouts 回戦う（どちらも生命は満タンから。先に動く側を交互に入れ替える）。
  (a の勝ち数, b の勝ち数)。もののふの生命は変えない。"""
  c = coef(world)
  wins = [0, 0]
  for k in range(world["season"]["combat"]["duel_bouts"]):
    fa, fb = fighter(world, a), fighter(world, b)
    if k % 2 == 0:
      wins[B.fight(fa, fb, rng, c)["winner"]] += 1
    else:
      wins[1 - B.fight(fb, fa, rng, c)["winner"]] += 1
  return wins[0], wins[1]


def team_name(n: int) -> str:
  """団体戦の n 番目（0 から）の組の名前。"""
  return f"{TEAM_NAMES[n]}の組" if n < len(TEAM_NAMES) else f"{n + 1}の組"


def make_teams(world: dict, states: list[dict], d: date) -> list[list[dict]]:
  """日付 d の団体戦の組（#560）。日付で決まる乱数で並べ、組の数 = 人数 ÷ combat.team.size（切り上げ）にして順に配る
  （人数はなるべくそろう。35 人なら 9・9・9・8）。組が 2 つにならないときは空。"""
  size = world["season"]["combat"]["team"]["size"]
  ordered = sorted(states, key=lambda s: s["id"])
  random.Random(f"team-{d.isoformat()}").shuffle(ordered)
  n = math.ceil(len(ordered) / size)
  if n < 2:
    return []
  return [ordered[i::n] for i in range(n)]


def team_battle(world: dict, states: list[dict], d: date) -> list[dict]:
  """日付 d の団体戦（#560）。その日の組（make_teams）どうしが総当たりで 1 回ずつ同時戦をする（生命は満タンから。
  冒険の生命には響かない）。もののふの状態の team（その日の組と勝敗）と record の team_wins・team_losses を書き換え
  （同じ日をもう一度すると、前の結果を引いてから足すので、通算は変わらない）、
  その日の日誌の最後に結果を足す。組ごとの表 [{"name", "members", "wins", "losses"}] を返す（組が 2 つなければ空）。"""
  teams = make_teams(world, states, d)
  if not teams:
    return []
  c = coef(world)
  rng = random.Random(f"team-battle-{d.isoformat()}")
  table = [
    {"name": team_name(i), "members": [s["id"] for s in team], "wins": 0, "losses": 0} for i, team in enumerate(teams)
  ]
  for i in range(len(teams)):
    for j in range(i + 1, len(teams)):
      fa, fb = team_fighters(world, teams[i]), team_fighters(world, teams[j])
      win, lose = (i, j) if B.fight_teams(fa, fb, rng, c)["winner"] == 0 else (j, i)
      table[win]["wins"] += 1
      table[lose]["losses"] += 1
  for row, team in zip(table, teams, strict=True):
    for s in team:
      old = s.get("team")
      if isinstance(old, dict) and old.get("date") == d.isoformat():  # 同じ日をもう一度: 前の結果を通算から引く
        s["record"]["team_wins"] = max(0, s["record"]["team_wins"] - old.get("wins", 0))
        s["record"]["team_losses"] = max(0, s["record"]["team_losses"] - old.get("losses", 0))
      s["team"] = {
        "date": d.isoformat(),
        "name": row["name"],
        "size": len(team),
        "wins": row["wins"],
        "losses": row["losses"],
      }
      s["record"]["team_wins"] += row["wins"]
      s["record"]["team_losses"] += row["losses"]
      add_journal_line(s, d, f"団体戦: {row['name']}（{len(team)} 人）で {row['wins']} 勝 {row['losses']} 敗")
  return table


def add_journal_line(state: dict, d: date, text: str) -> None:
  """日付 d の日誌（last と、journal の先頭）の最後に 1 行足す（その日に進めていなければ足さない）。"""
  last = state.get("last") or {}
  if last.get("date") == d.isoformat():
    last["events"] = [*last.get("events", []), text]
    if state.get("journal") and state["journal"][0].get("date") == d.isoformat():
      state["journal"][0]["text"] = " / ".join(last["events"])


def duel_ranking(world: dict, states: list[dict], d: date) -> list[dict]:
  """日付 d の総当たりの番付。全員がほかの全員と duel で戦い、勝ち数の多い順に並べる（同じ勝ち数は同じ順位）。
  各もののふの状態の duel・best_rank を書き換え、その日の日誌の最後に順位を足す。番付の表（順位の順）を返す。"""
  if len(states) < 2:
    return []
  rng = random.Random(f"duel-{d.isoformat()}")
  ordered = sorted(states, key=lambda s: s["id"])
  table = {s["id"]: {"id": s["id"], "wins": 0, "losses": 0} for s in ordered}
  for i, a in enumerate(ordered):
    for b in ordered[i + 1 :]:
      wa, wb = duel(world, a, b, rng)
      table[a["id"]]["wins"] += wa
      table[a["id"]]["losses"] += wb
      table[b["id"]]["wins"] += wb
      table[b["id"]]["losses"] += wa
  rows = sorted(table.values(), key=lambda r: (-r["wins"], r["id"]))
  for n, row in enumerate(rows):
    row["rank"] = rows[n - 1]["rank"] if n and row["wins"] == rows[n - 1]["wins"] else n + 1
  for s in ordered:
    row = table[s["id"]]
    s["duel"] = {
      "date": d.isoformat(),
      "rank": row["rank"],
      "wins": row["wins"],
      "losses": row["losses"],
      "of": len(rows),
    }
    if s.get("best_rank") is None or row["rank"] < s["best_rank"]:
      s["best_rank"] = row["rank"]
    add_journal_line(s, d, f"総当たりの番付: {row['rank']} 位（{row['wins']} 勝 {row['losses']} 敗）")
  return rows
