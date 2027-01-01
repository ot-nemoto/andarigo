"""RPG の 1 日分の進行（もののふの状態・口入れ屋の依頼・戦い・道場のスキル・総当たりの番付）。

もののふは毎日、決まった回数だけ行動する。場所は町だけで、町と町は陸路・航路でつながっている。
町の口入れ屋で依頼を受け、討伐なら依頼の道を行き来して物の怪を倒し、配達なら届け先の町へ向かう。
道を 1 行動進むごとに、道の地形に合った物の怪に出会うことがある（乱数）。
戦いは一騎打ちのリアルタイム戦闘（battle.py）。生命（HP）は戦いのあとも持ち越し、旅籠（野宿）で戻す。戦いのあと生命が減っていれば、持っている丸薬を使う（#620）。

もののふの強さは 8 つの能力（合計 400 をランダムに配る）と、4 つまで付く特性（スキル）・戦法で決まる。
レベルはない。依頼をこなすとお金（文）が入り、どの町でも使える（#588。#558 から #588 までは町ごとの信頼だった）。
お金は、町の道場（スキルを学ぶ。中身はランダム）・旅籠・丸薬の代金に使う。
1 日に 1 回（バッチで動かすときは、その日の 10 回目の行動のあと）、その日を進めた全員の総当たり戦で番付を決める。
乱数は「日付＋もののふの ID」を種にするので、同じ日に何度実行しても結果は同じ。
"""

from __future__ import annotations

import copy
import functools
import json
import math
import random
import re
from collections import Counter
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
  "escorts_done",
  "deaths",
  "skills_learned",
  "elites_won",  # 討った大物（前の形式の組で討っても、1 人 1 体と数える）
  "bosses_won",  # 討った主
  "duel_wins",  # 総当たりの番付で勝った回数（#597 から数える）
  "duel_losses",  # 総当たりの番付で負けた回数
)


# ---- 乱数の種 ---------------------------------------------------------------------------
def seed_key(world: dict, key: str) -> str:
  """ゲームが進むときの乱数の種。key（ゲームの日付・町や ID・行動の回）の頭に、world の seed（環境の印。season.seed。#917）を付ける。
  印のない world では key のまま。環境によらず同じにするもの（もとの能力・最初の町・大物・主へ向かう道など）には使わない。"""
  return world.get("seed", "") + key


# ---- 能力とスキル ------------------------------------------------------------------------
def random_stats(world: dict, hero_id: str) -> dict[str, int]:
  """もののふの 8 つの能力。合計 hero.total（400）を、もののふの ID で決まる乱数で配る（整数。合計はちょうど total）。
  能力ごとの重みはガンマ分布（形 2）で、平均は total / 8。0 の能力も、100 を超える能力も出る。
  1 つの能力は hero.stat_max（200）まで。超えた分は、上限に届いていない能力に、重みの割合で配り直す。
  いちばん高い能力は 1 つだけにする（untie）。h151（BALANCED_FROM）からは、いちばん高い能力が偏らないように、
  番号順で前のもののふ（h1〜）に少ない能力がいちばん高くなるよう、値を入れ替える（#939）。"""
  total, cap = world["season"]["hero"]["total"], world["season"]["hero"]["stat_max"]
  n = int(hero_id[1:]) if re.fullmatch(r"h[1-9][0-9]*", hero_id) else 0
  return balanced_stats(total, cap, n) if n >= BALANCED_FROM else dealt_stats(total, cap, hero_id)


RAISED = {
  "h17": "vit"
}  # 同点のうち、先のものでなくこちらを高くする人（銭六。武芸の人が多く、体力の人が少ないため。#939）
BALANCED_FROM = 151  # いちばん高い能力のつり合いを取り始める番号（前からいる h1〜h150 の能力は変えない）


def dealt_stats(total: int, cap: int, hero_id: str) -> dict[str, int]:
  """ID で決まる乱数で配ったままの能力（同点だけ直す）。"""
  return untie(
    W.whole_stats(W.deal_shares(total, cap, random.Random(f"stats-{hero_id}")), total, cap), cap, RAISED.get(hero_id)
  )


def best_stat(stats: dict) -> str:
  """いちばん高い能力（同じ値なら、能力の順で先のもの）。"""
  return max(B.STATS, key=lambda k: stats[k])


def untie(stats: dict[str, int], cap: int, raised: str | None = None) -> dict[str, int]:
  """いちばん高い能力が 2 つ以上あれば、1 だけずらして 1 つにする（合計は変えない。#939）。同点のうち raised
  （なければ、能力の順で先のもの）を +1、次のものを -1。上限 cap に届いていて足せなければ、そのほかを -1 し、その分を
  いちばん低い能力に足す。"""
  best = best_stat(stats)
  if raised and stats[raised] == stats[best]:
    best = raised
  top, out = stats[best], dict(stats)
  tied = [k for k in B.STATS if stats[k] == top and k != best]
  if tied and top < cap:
    out[best] += 1
    out[tied[0]] -= 1
    return out
  for k in tied:
    low = min(B.STATS, key=lambda x: out[x])
    if out[low] + 1 >= top:  # 足せる能力がない（上限が小さく、ほとんどが上限のとき）
      break
    out[k] -= 1
    out[low] += 1
  return out


@functools.lru_cache(maxsize=4)
def _bests(total: int, cap: int) -> list[str]:
  """h1 から番号順の、いちばん高い能力（balanced_stats が後ろに足していく）。"""
  return [best_stat(dealt_stats(total, cap, f"h{i}")) for i in range(1, BALANCED_FROM)]


def balanced_stats(total: int, cap: int, n: int) -> dict[str, int]:
  """h{n}（BALANCED_FROM から）の能力。h1〜h{n-1} に、いちばん高い人がいちばん少ない能力（同じなら ID で決まる乱数で選ぶ）を、
  いちばん高くする。配った値のうちいちばん高い値を、その能力の値と入れ替える（値の散らばり方は変わらない）。"""
  bests = _bests(total, cap)
  while len(bests) < n:
    count, rng = Counter(bests), random.Random(f"best-h{len(bests) + 1}")
    few = min(count[k] for k in B.STATS)
    bests.append(rng.choice([k for k in B.STATS if count[k] == few]))
  stats, want = dealt_stats(total, cap, f"h{n}"), bests[n - 1]
  best = best_stat(stats)
  stats[best], stats[want] = stats[want], stats[best]
  return stats


def stats_ok(world: dict, value) -> bool:
  """状態の能力が、8 つの能力の 0 以上の整数で、合計が hero.total か（上限 hero.stat_max は見ない）。"""
  return (
    isinstance(value, dict)
    and set(value) == set(B.STATS)
    and all(type(v) is int and v >= 0 for v in value.values())
    and sum(value.values()) == world["season"]["hero"]["total"]
  )


def skill_size(world: dict) -> int:
  """持てる特性の数（season.json の skills.size。#576）。"""
  return world["season"]["skills"]["size"]


def tactics(world: dict) -> dict:
  """戦法の一覧（season.json の tactics.list。{戦法の ID: {name, foe, effect, value, text}}。#574・#578）。"""
  return world["season"]["tactics"]["list"]


RENAMED_TACTICS = {"insight": "hex", "focus": "rally"}  # 作り直した戦法（#683。看破 → 呪縛、調息 → 鼓舞）


def goals(state: dict) -> list[str]:
  """目標の戦法（choose_goals で決めたもの。決まる前は空。#776）。"""
  return state.get("goals") or []


def goal_towns(world: dict, state: dict) -> list[str]:
  """目指す町（#683・#776）: 覚えたい戦法/禁呪（wanted_tactics）を覚えられる町（大物の町の指南所・主の町の護摩堂）。
  開いている町だけ。覚えたいものがなければ空（目指さない）。覚えるのに要る討伐数は見ない。"""
  towns = {tactic_foe(world, tid)["town"] for tid in wanted_tactics(world, state)}
  return [t for t in world["towns"] if t in towns]


def wanted_tactics(world: dict, state: dict) -> list[str]:
  """これから覚えたい戦法/禁呪（#749・#776）: まだ覚えていない目標の戦法。目標がみな済めば、枠の空いている種類（戦法・禁呪）の
  もの。枠も埋まっていれば空。前に断ったもの・入れ替えて外したものは除く（特性が変わるたびに試しに戻ると、旅ばかりになって
  稼げなくなるため。その町に着いたときに、何か変わっていればもう一度試す）。"""
  rest = [t for t in tactics(world) if t not in state["tactics"] and t not in state["tactic_declined"]]
  if aims := [tid for tid in rest if tid in goals(state)]:
    return aims
  free = {kind for kind in PARTY_TYPES if len(held_tactics(world, state, kind)) < tactic_size(world, kind)}
  return [tid for tid in rest if tactic_kind(world, tid) in free]


def wanted_blessings(world: dict, state: dict) -> list[str]:
  """これから受けたい加護（#749）: 枠が空いていれば、持っていないものどれでも。埋まっていれば、効くもので、
  前に断っても外してもいないものだけ（wanted_tactics と同じ）。"""
  free = len(state["blessings"]) < blessing_size(world)
  st = stats(world, state)
  rest = [b for b in blessings(world) if b not in state["blessings"]]
  return [b for b in rest if free or (works(world, st, b) and b not in state["blessing_declined"])]


def needed_types(world: dict, state: dict) -> set[str]:
  """討伐数を集めたい型（#749）: 覚えたい戦法/禁呪の大物・主の型のうち、覚えるのに要る討伐数に足りないもの。"""
  kills = type_kills(world, state)
  foes = {tid: tactic_foe(world, tid)["type"] for tid in wanted_tactics(world, state)}
  return {kind for tid, kind in foes.items() if kills.get(kind, 0) < tactic_need(world, tid)}


def ready_towns(world: dict, state: dict) -> list[str]:
  """覚えたい戦法/禁呪・加護を、着けばすぐ覚えられる町（要る討伐数に足りている。#749）。前に断ったもの
  （wanted_tactics・wanted_blessings）と、今いる町から行けない町は除く。"""
  by_type, by_region = type_kills(world, state), region_kills(world, state)
  towns = {
    tactic_foe(world, tid)["town"]
    for tid in wanted_tactics(world, state)
    if by_type.get(tactic_foe(world, tid)["type"], 0) >= tactic_need(world, tid)
  } | {
    blessing_shrine(world, b)
    for b in wanted_blessings(world, state)
    if by_region.get(b, 0) >= blessing_cfg(world)["kills"]
  }
  near = world["dist"].get(state["place"], {})
  return [t for t in world["towns"] if t in towns and (t == state["place"] or t in near)]


def tactic_foe(world: dict, tid: str) -> dict:
  """戦法の元になった大物・主（#578）。"""
  return (world["elites"] | world["bosses"])[tactics(world)[tid]["foe"]]


def tactic_kind(world: dict, tid: str) -> str:
  """戦法が大物（elite）のものか主（boss）のものか。"""
  return "boss" if tactics(world)[tid]["foe"] in world["bosses"] else "elite"


FORBIDDEN = "禁呪"  # 主の戦法の呼び名（大物の戦法より強い。#582）
GOMADO = "護摩堂"  # 禁呪を授かる場所の呼び名（主の依頼を貼る町にある。#665）
SHINANJO = "指南所"  # 大物の戦法を覚える場所の呼び名（大物のいる町にある。特性は道場で学ぶ。#671）


def tactic_label(world: dict, tid: str) -> str:
  """戦法の呼び名: 主の戦法なら「禁呪」、大物の戦法なら「戦法」（#582）。"""
  return FORBIDDEN if tactic_kind(world, tid) == "boss" else "戦法"


def tactic_need(world: dict, tid: str) -> int:
  """戦法を覚えるのに要る、その型の物の怪の討伐数（tactics.kills。大物 40・主 60。#659）。"""
  return world["season"]["tactics"]["kills"][tactic_kind(world, tid)]


def type_kills(world: dict, state: dict) -> dict[str, int]:
  """型ごとの物の怪の討伐数（{型: 数}。地方・海域は問わない。倒した物の怪 slain から数える。大物・主は数えない）。"""
  out: dict = {}
  for mid, n in state["slain"].items():
    if m := world["monsters"].get(mid):
      out[m["type"]] = out.get(m["type"], 0) + n
  return out


def tactic_size(world: dict, kind: str) -> int:
  """戦法（elite）・禁呪（boss）の枠の数（tactics.size。戦法 4・禁呪 2。最初から空いている。#703）。"""
  return world["season"]["tactics"]["size"][kind]


def held_tactics(world: dict, state: dict, kind: str) -> list[str]:
  """覚えている戦法（elite）か禁呪（boss）の ID（覚えた順）。"""
  return [t for t in state["tactics"] if tactic_kind(world, t) == kind]


def first_kill_gain(world: dict, foe: dict, kind: str) -> dict[str, int]:
  """大物（elite）・主（boss）の foe をはじめて討つと上がる能力（{能力: 上がる量}。型の要の能力 2 つ。#703）。"""
  return dict.fromkeys(W.key_stats(world["season"], foe["type"]), world["season"]["tactics"]["first_kill"][kind])


def first_kill_gains(world: dict, state: dict) -> dict[str, int]:
  """はじめて討った大物・主で上がった能力（{能力: 上がった量}。#703）。討った大物・主ごとに、その型の要の能力 2 つが
  tactics.first_kill（大物 1・主 3）ずつ上がる。同じ相手は何度討っても 1 回。状態には書かず、slain から数える。"""
  out: dict = {}
  for kind, foes in (("elite", world["elites"]), ("boss", world["bosses"])):
    for fid, foe in foes.items():
      if fid in state["slain"]:
        for k, v in first_kill_gain(world, foe, kind).items():
          out[k] = out.get(k, 0) + v
  return out


def tactic_effects(world: dict, state: dict) -> dict:
  """もののふの戦法の効き（{効き方: 効き}。同じ効き方は足し合わせる。battle.fighter の arts）。"""
  table = tactics(world)
  return B.combine([(table[t]["effect"], table[t]["value"]) for t in state["tactics"] if t in table])


# 加護（#660・#684）: 地方・海域ごとに 1 つ。戦いの間に 5 秒ごとに発動する（効き方は battle.BOONS）
def blessing_cfg(world: dict) -> dict:
  """加護の決まり（season.json の blessings。{kills, size, list, shrines}）。"""
  return world["season"]["blessings"]


def blessings(world: dict) -> dict[str, dict]:
  """加護の一覧（{地方・海域の ID: {name, effect, value, text}}。並びは season.json のとおり）。"""
  return blessing_cfg(world)["list"]


def blessing_size(world: dict) -> int:
  """持てる加護の数（blessings.size。最初から空いている）。"""
  return blessing_cfg(world)["size"]


def region_name(world: dict, rid: str) -> str:
  """地方・海域の名前。"""
  return (world["areas"] | world["seas"])[rid]["name"]


def blessing_name(world: dict, bid: str) -> str:
  """加護の名前（例:「奥羽の加護」）。"""
  return f"{region_name(world, bid)}の加護"


def blessing_info(world: dict, bid: str) -> dict:
  """加護の中身（season.json の blessings.list。{name, effect, value, text}。#684）。"""
  return blessings(world)[bid]


def blessing_text(world: dict, state: dict, bid: str) -> str:
  """加護の表示（例:「坂東の加護〔剛撃〕」）。"""
  return f"{blessing_name(world, bid)}〔{blessing_info(world, bid)['name']}〕"


def works(world: dict, st: dict, bid: str) -> bool:
  """加護 bid が、能力 st のもののふに効くか（道場の能力が battle.BOON_BASE を超えている。#684）。"""
  return st[world["season"]["dojo"]["stats"][bid]] > B.BOON_BASE


def boons(world: dict, state: dict) -> dict:
  """もののふの加護の効き（{効き方: value}。battle.fighter の boons で、能力で数に直す。#684）。"""
  table = blessings(world)
  return {table[b]["effect"]: table[b]["value"] for b in state.get("blessings", []) if b in table}


def region_of(monster: dict) -> str | None:
  """物の怪の地方（海の物の怪なら海域）。"""
  return monster.get("area") or monster.get("sea")


def region_kills(world: dict, state: dict) -> dict[str, int]:
  """地方・海域ごとの物の怪の討伐数（{地方・海域: 数}。倒した物の怪 slain から数える。大物・主は数えない）。"""
  out: dict = {}
  for mid, n in state["slain"].items():
    if (m := world["monsters"].get(mid)) and (r := region_of(m)):
      out[r] = out.get(r, 0) + n
  return out


def blessing_shrine(world: dict, bid: str) -> str | None:
  """加護を覚える祠のある町（season.json の blessings.shrines。#665）。祠がない、または町が開いていなければ None。"""
  town = blessing_cfg(world).get("shrines", {}).get(bid)
  return town if town in world["towns"] else None


def shrine_blessings(world: dict, town: str) -> list[str]:
  """町の祠で覚えられる加護（season.json の並び）。"""
  return [b for b in blessings(world) if blessing_shrine(world, b) == town]


def skill_ok(skill) -> bool:
  """特性（スキル）の形が正しいか。"""
  return (
    isinstance(skill, dict)
    and skill.get("stat") in B.STATS
    and skill.get("kind") == "flat"
    and type(skill.get("value")) is int
    and skill["value"] > 0
  )


def flat_skill(state: dict, skill):
  """前の形式の特性「+n%」（kind が rate。#748 でなくした）を、実際に上がっていた量の「+n」に直す（四捨五入。1 に満たなければ 1）。
  ほかはそのまま返す。"""
  if not (isinstance(skill, dict) and skill.get("kind") == "rate" and skill_ok({**skill, "kind": "flat"})):
    return skill
  gain = W.half_up(state["stats"][skill["stat"]] * skill["value"] / 100)
  return {**skill, "kind": "flat", "value": max(1, gain)}


def skill_text(world: dict, skill: dict) -> str:
  """スキルの表示（例:「武力 +10」）。"""
  return f"{B.STAT_NAMES[skill['stat']]} +{skill['value']}"


def stats(world: dict, state: dict) -> dict:
  """戦うときの能力: もとの能力 ＋ はじめて討った大物・主で上がった分（#703）＋ スキルと、最大生命。
  状態には書かず、その場で作る。二つ名と道場で出る能力（top_stats）は、もとの能力だけで決まる。"""
  out = {k: float(v) for k, v in state["stats"].items()}
  for k, v in first_kill_gains(world, state).items():
    out[k] += v
  for skill in state["skills"]:
    out[skill["stat"]] += skill["value"]
  out["max_hp"] = B.max_hp(out, coef(world))
  return out


SWAP_TRIALS = 100  # スキルを付け替えるか決めるとき、調練の型 1 つと戦う回数
GOAL_TRIALS = 36  # 目標の戦法を選ぶとき、調練の型 1 つと戦う回数（1 人に、戦法が 38 なら 146 通り。#776）
MARK_HEAD = "4:"  # 戦法/禁呪・加護の入れ替えを断ったときの印の頭（物差しを変えたら進める。#684・#771・#776）


def skill_mark(state: dict) -> str:
  """特性・戦法/禁呪・加護の印（入れ替えを断ったときから、物差しが変わりうるものが変わったかを見る）。
  頭に MARK_HEAD を付ける（物差しを変える前の印と見分ける）。"""
  held = [state["skills"], state["tactics"], state["blessings"]]
  return MARK_HEAD + json.dumps(held, ensure_ascii=False, sort_keys=True)


def fighter(world: dict, state: dict, hp: float | None = None, team: dict | None = None) -> dict:
  """もののふ（状態）の fighter（能力は特性込み、戦法も持つ）。hp を省くと最大生命から。
  team は組の全員に効く戦法（battle.aura）。"""
  return B.fighter(stats(world, state), hp, coef(world), tactic_effects(world, state), team, boons(world, state))


def team_fighters(world: dict, states: list[dict], current: bool = False) -> list[dict]:
  """組（状態の一覧）の fighter。禁呪（結界・甘露。吸命は持ち主だけ）と、組に効く戦法の効き（battle.aura）は組の全員に効く（持ち主の能力で決まる。#584）。
  current なら今の生命から（大物・主の依頼。#606）、そうでなければ最大生命から（調練など）。"""
  team = B.aura([(stats(world, s), tactic_effects(world, s)) for s in states])
  # 組に効く加護（疾風・気合。#684）も
  team |= B.boon_aura([(stats(world, s), boons(world, s)) for s in states])
  return [fighter(world, s, s["hero"]["hp"] if current else None, team) for s in states]


def type_duels(world: dict, state: dict, skills: list, seed: str, n: int | None = None) -> dict:
  """スキル skills を付けたもののふが、調練の型（season.json の types。型どおりの配分）と n 回（なければ SWAP_TRIALS 回）ずつ
  一騎打ちをした合計。
  生命が満タンから、先に動く側は交互。乱数は seed と型で決まる（比べる 2 つを同じ乱数で戦わせる）。
  戻り値: {fights: 戦った数, wins: 勝った数, kills: 時間切れでなく倒して勝った数, time: 戦った秒の合計,
  lost: 減った生命の割合（最大生命に対する）の合計}。"""
  n = SWAP_TRIALS if n is None else n  # 呼ぶときに読む（テストで軽くできるように。#875）
  c, types = coef(world), world["season"]["types"]
  me = {**state, "skills": skills}
  out = {"fights": 0, "wins": 0, "kills": 0, "time": 0.0, "lost": 0.0}
  for tid, t in types.items():
    rng = random.Random(f"{seed}-{tid}")
    for i in range(n):
      fa, fb = fighter(world, me), B.fighter(t["stats"], None, c)
      first = i % 2 == 0
      r = B.fight(fa, fb, rng, c) if first else B.fight(fb, fa, rng, c)
      won = r["winner"] == (0 if first else 1)
      out["fights"] += 1
      out["wins"] += won
      out["kills"] += won and not r["timeout"]
      out["time"] += r["time"]
      out["lost"] += 1 - fa["hp"] / fa["hp_max"]
  return out


def choose_goals(world: dict, state: dict) -> list[str]:
  """目標の戦法（#776）: もとの能力だけのもののふ（特性・戦法・加護・はじめて討った分なし）に、大物の戦法を枠の数（4）まで、
  調練の型に勝つ割合がいちばん高くなるものから 1 つずつ選んで持たせたもの（選んだ順。同じなら season.json の並びで先のもの）。
  開いている町で覚えられるものから選ぶ。主の禁呪は入れない（枠が別）。
  もとの能力は変わらないので、1 度だけ決めて状態に残す（戦法が 38 で、1 人に 30 秒ほどかかる。rpg.GOALS_PER_RUN）。"""
  me = {**state, "skills": [], "blessings": [], "slain": {}}
  rest = goal_pool(world)
  chosen: list[str] = []
  while rest and len(chosen) < tactic_size(world, "elite"):
    seed = f"goal-{state['id']}-{len(chosen)}"
    wins = {t: type_duels(world, {**me, "tactics": [*chosen, t]}, [], seed, GOAL_TRIALS)["wins"] for t in rest}
    best = max(rest, key=wins.get)  # 同じなら先のもの
    chosen.append(best)
    rest.remove(best)
  return chosen


def goal_pool(world: dict) -> list[str]:
  """目標の戦法に選べるもの（開いている町の指南所で覚えられる、大物の戦法）。"""
  return [
    t for t in tactics(world) if tactic_kind(world, t) == "elite" and tactic_foe(world, t)["town"] in world["towns"]
  ]


def goals_ok(world: dict, value) -> bool:
  """状態の目標の戦法が、今の world/ で選べる戦法で、枠の数だけあるか（なければ決め直す）。"""
  pool = goal_pool(world)
  return (
    isinstance(value, list)
    and all(isinstance(t, str) and t in pool for t in value)
    and len(set(value)) == len(value) == min(len(pool), tactic_size(world, "elite"))
  )


def with_goals(world: dict, state: dict) -> dict:
  """戦法の空いている枠に、まだ覚えていない目標の戦法を入れたつもりの状態（特性を比べるとき。#776）。
  先に付けた特性が、あとで覚える戦法に合わなくなるのを防ぐ。"""
  free = max(0, tactic_size(world, "elite") - len(held_tactics(world, state, "elite")))
  rest = [t for t in goals(state) if t not in state["tactics"]]
  return {**state, "tactics": [*state["tactics"], *rest[:free]]}


def odds_text(before: dict, after: dict) -> str:
  """日誌に書く、入れ替える前と後の物差しの数（例:「（調練の型に勝つ割合 52.0% → 53.5%）」）。"""
  return "（" + "・".join(f"{k} {v} → {after[k]}" for k, v in before.items()) + "）"


def swap_measure(world: dict, state: dict, skills: list, seed: str) -> tuple[float, dict]:
  """特性・戦法/禁呪・加護を入れ替えるときの物差し（全員同じ。#776）: 調練の型に勝つ割合（勝った数 ÷ 戦った数）。
  (大きいほど良い値, 日誌に書く数 {名前: 値})。"""
  d = type_duels(world, state, skills, seed)
  v = d["wins"] / d["fights"]
  return v, {"調練の型に勝つ割合": f"{v:.1%}"}


def coef(world: dict) -> dict:
  """戦いの係数（season.json の combat.coef）。"""
  return world["season"]["combat"]["coef"]


def dojo_stat(world: dict, town: str) -> str:
  """町の道場で学べる特性の能力（町の地方ごと。season.json の dojo）。"""
  return world["season"]["dojo"]["stats"][world["places"][town]["area"]]


def top_stats(world: dict, state: dict) -> list[str]:
  """もとの能力の高いほうから dojo.top（3）個（同じ値なら能力の順で先のもの。道場で学びやすい能力。#776）。"""
  return sorted(B.STATS, key=lambda k: -state["stats"].get(k, 0))[: world["season"]["dojo"]["top"]]


def title_pool(world: dict, stats: dict) -> list[str]:
  """もとの能力 stats に合う二つ名の候補（season.json の titles）。次の順で決める。
  1. 突出型: いちばん高い能力が top_min 以上なら、その能力の上位の名（top）
  2. 平らな型: いちばん高い能力が flat_max 以下なら、平らな型の名（flat）
  3. それ以外は、いちばん高い能力の名（stat。同じ値なら能力の順で先のもの）"""
  titles = world["season"]["titles"]
  best = best_stat(stats)
  if stats[best] >= titles["top_min"]:
    return titles["top"][best]
  if stats[best] <= titles["flat_max"]:
    return titles["flat"]
  return titles["stat"][best]


def hero_titles(world: dict, rows: list[dict]) -> dict[str, str]:
  """名簿の行（名簿の順）ごとの二つ名 {ID: 二つ名}。行に title があればそれ（手で付けた名。空なら二つ名なし）。
  なければ、もとの能力に合う候補（title_pool）から、もののふごとにばらけて選ぶ（#785）。名簿の順に、使われた数の少ない名（まだ使われていない名が先）のうち、
  ID と名の組で決まる乱数がいちばん小さいもの。候補を足す・外すときに、ほかのもののふの二つ名がなるべく変わらない。
  もとの能力は変わらないので、二つ名も変わらない。名簿の後ろに行を足しても、前のもののふの二つ名は変わらない
  （ただし、手で付けた title が、前のもののふの二つ名と同じなら、前のもののふの二つ名が次の候補に移る）。"""
  used = Counter(row["title"] for row in rows if isinstance(row.get("title"), str) and row["title"])
  out = {}
  for row in rows:
    if "title" in row:
      out[row["id"]] = row["title"]
      continue
    pool = title_pool(world, random_stats(world, row["id"]))
    title = min(pool, key=lambda t: (used[t], random.Random(f"title-{row['id']}-{t}").random()))
    used[title] += 1
    out[row["id"]] = title
  return out


# ---- 状態 -----------------------------------------------------------------------------
def new_record() -> dict:
  """今のシーズンの数（シーズンのないゲームは、はじめからの通算。倒した物の怪・依頼の達成と失敗・討伐・配達・護衛ごとの達成・力尽きた回数・学んだスキル）。"""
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
    "skills": [],  # 特性（{"stat", "kind", "value"} の一覧。skills.size まで。#576）
    "tactics": [],  # 覚えた戦法の ID（覚えた順。#574）
    "goals": None,  # 目標の戦法の ID（選んだ順。1 度だけ決める。None はまだ決めていない。#776）
    "blessings": [],  # 持っている加護（地方・海域の ID。#660）
    "blessing_declined": {},  # 入れ替えても強くならず、覚えなかった加護（{加護: そのときの特性・加護の印}）
    "tactic_declined": {},  # 入れ替えても強くならず、覚えなかった戦法/禁呪（{戦法: そのときの特性・戦法・加護の印}。#703）
    "day": 0,
    "last_date": None,
    "slots": 0,  # last_date の日に済ませた行動の数（1 日 actions_per_day 回。2 時間ごとに 1 回ずつ進める。#611）
    "turn": {},  # 糶 1 回ぶん（actions_per_auction 回）ごとの決まりの目印（学んだ・戦法を覚えた・報告した・散策した。#611）
    # gold はお金（文。依頼で入り、旅籠・道場・丸薬に使う。#588・#620）。potions は持っている丸薬の数（#620）
    "hero": {"hp": 0, "gold": 0, "potions": 0},
    "place": town,
    "home_town": town,
    "road": None,
    "quest": None,
    "taken": [],
    # 今の町に着いた日と張り出しの回 {"town": 町, "since": 日付, "since_tick": 回}（stay_periods 回の張り出しがたったら旅に出る）
    "stay": None,
    "record": new_record(),
    "slain": {},  # 倒した物の怪・討った大物・主 {ID: 回数}（物の怪は #556 から数える）
    "duel": None,  # 最後の総当たりの番付 {"date", "rank", "wins", "losses", "of"}
    "season": None,  # 何シーズン目の状態か（シーズンのないゲームは None。#894）
    "seasons": [],  # 終わったシーズンの成績 {"number", "start", "end", "rank", "of", "record", "slain"}（古い順。#894）
    "last": None,
    "journal": [],
  }
  state["hero"]["hp"] = stats(world, state)["max_hp"]
  return state


def load_state(world: dict, path: Path, hero_id: str = "h1", name: str = "もののふ") -> dict:
  """状態を読む。足りない項目は補い、world/ から消えた場所・依頼の参照は安全な値に戻す。
  前の形式（レベル・武具・シーズンのあった状態）なら、名前・居場所・日誌だけを引き継いで作り直す。"""
  try:
    loaded = json.loads(path.read_text(encoding="utf-8"))
  except FileNotFoundError:
    return new_state(world, hero_id, name)
  except json.JSONDecodeError as e:
    raise SystemExit(f"{path} が JSON として読めません（マージ衝突などを確認してください）: {e}") from e
  if not isinstance(loaded, dict):
    return new_state(world, hero_id, name)
  if not stats_ok(world, loaded.get("stats")):  # 前の形式（レベル制。master の v0.6.0 の状態）
    return migrate(world, loaded, hero_id, name)
  state = {**new_state(world, hero_id, name), **loaded}
  # 同点をなくす前に配った能力（#939）
  state["stats"] = untie(state["stats"], world["season"]["hero"]["stat_max"], RAISED.get(hero_id))
  state["hero"] = {**new_state(world, hero_id, name)["hero"], **state["hero"]}
  gold = state["hero"].get("gold")
  state["hero"]["gold"] = gold if type(gold) is int and gold >= 0 else 0
  # 気質（#559・#564）と、力尽きたあとの休み（#611）はやめた（#680・#842）。前の状態に残っていれば捨てる
  # 最高の番付（best_rank）は、シーズンを足したときにやめた（#894）
  for key in ("temper", "temper_dealt", "rest", "best_rank"):
    state.pop(key, None)
  if type(state["season"]) is not int:
    state["season"] = None
  state["seasons"] = (
    [clean_result(r) for r in state["seasons"] if result_ok(r)] if isinstance(state["seasons"], list) else []
  )
  # 1 日の行動の進み（#611）。前の形式（1 日分をまとめて進めていた）は、last_date の日を済ませたことにする
  slots = state.get("slots") if "slots" in loaded else None
  total = world["season"]["actions_per_day"]
  state["slots"] = slots if type(slots) is int and 0 <= slots <= total else (total if state["last_date"] else 0)
  turn = state.get("turn")
  state["turn"] = {k: v for k, v in turn.items() if k in TURN_FLAGS and v is True} if isinstance(turn, dict) else {}
  skills = [flat_skill(state, sk) for sk in state["skills"]] if isinstance(state.get("skills"), list) else []
  state["skills"] = [sk for sk in skills if skill_ok(sk)][: skill_size(world)]
  held = state.get("tactics") if isinstance(state.get("tactics"), list) else []
  held = [RENAMED_TACTICS.get(x, x) for x in held if isinstance(x, str)]  # 看破 → 呪縛・調息 → 鼓舞（#683）
  state["tactics"] = [t for t in dict.fromkeys(held) if t in tactics(world)]
  if not goals_ok(world, state.get("goals")):  # #776 より前の状態にはない。進めるときに決める（rpg.advance_all）
    state["goals"] = None
  held = state.get("blessings") if isinstance(state.get("blessings"), list) else []  # #660 より前の状態にはない
  state["blessings"] = [b for b in dict.fromkeys(x for x in held if isinstance(x, str)) if b in blessings(world)][
    : blessing_size(world)
  ]
  declined = state.get("blessing_declined") if isinstance(state.get("blessing_declined"), dict) else {}
  state["blessing_declined"] = {  # 物差しを変える前（#776 より前）の印は捨てる（もう一度試す）
    k: v for k, v in declined.items() if k in blessings(world) and isinstance(v, str) and v.startswith(MARK_HEAD)
  }
  declined = state.get("tactic_declined") if isinstance(state.get("tactic_declined"), dict) else {}  # #703 より前はない
  state["tactic_declined"] = {
    k: v for k, v in declined.items() if k in tactics(world) and isinstance(v, str) and v.startswith(MARK_HEAD)
  }
  state["record"], state["slain"] = clean_record(state.get("record")), clean_slain(state.get("slain"))
  fallback = start_town(world, state["id"])
  places = world["places"]
  if state["place"] not in world["towns"]:
    state.update(place=fallback, road=None)
  if state["home_town"] not in world["towns"]:  # 開放していない町も、戻る町にはしない
    state["home_town"] = fallback
  hero = state["hero"]
  potions = hero.get("potions")  # 丸薬（#620）。数が壊れていたら 0、持てる数を超えたら持てる数まで
  hero["potions"] = min(potions, world["season"]["potion"]["keep"]) if type(potions) is int and potions >= 0 else 0
  road = state["road"]
  if road and (road.get("to") not in places or (state["place"], road["to"]) not in world["roads"]):
    state["road"] = None
  quest = state["quest"]
  if quest:
    drop_rank(quest)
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


def clean_record(record) -> dict:
  """成績の、足りない・壊れた数を 0 にする。"""
  record = record if isinstance(record, dict) else {}
  return {k: record.get(k, 0) if type(record.get(k)) is int else 0 for k in RECORD_KEYS}


def clean_slain(slain) -> dict:
  slain = slain if isinstance(slain, dict) else {}
  return {k: v for k, v in slain.items() if isinstance(k, str) and type(v) is int and v > 0}


def result_ok(result) -> bool:
  """終わったシーズンの成績の形が正しいか（番号と日付が読めるか）。"""
  try:
    return type(result["number"]) is int and bool(
      date.fromisoformat(result["start"]) and date.fromisoformat(result["end"])
    )
  except (KeyError, TypeError, ValueError):
    return False


def clean_result(result: dict) -> dict:
  whole = {k: v if type(v := result.get(k)) is int else None for k in ("rank", "of")}
  return {**result, **whole, "record": clean_record(result.get("record")), "slain": clean_slain(result.get("slain"))}


def begin_season(world: dict, state: dict, number: int, start: date) -> None:
  """状態を、start の朝から始まるシーズンの 1 日目の前にする（1 日目の実行が抜けても、その日から進むように、前の日を済ませたことにする）。"""
  state.update(
    season=number,
    last_date=(start - timedelta(days=1)).isoformat(),
    slots=world["season"]["actions_per_day"],
  )


def next_season(world: dict, state: dict, first: dict, result: dict, number: int, start: date) -> dict:
  """シーズンを切り替えた状態を作る（#894）。result は終わったシーズンの成績、first は最初の状態（store.new_state）。
  引き継ぐのは、もとの能力・目標の戦法・お金・丸薬・特性・戦法/禁呪・加護と、終わったシーズンの成績。ほかは最初に戻す
  （討伐数が 0 に戻るので、はじめて討った大物・主の分の能力も戻る）。"""
  new = {**first, **{k: state[k] for k in ("stats", "goals", "skills", "tactics", "blessings")}}
  new["seasons"] = [*state["seasons"], result]
  new["hero"] = {"hp": stats(world, new)["max_hp"], **{k: state["hero"][k] for k in ("gold", "potions")}}
  begin_season(world, new, number, start)
  rank = f"（前のシーズンは {result['rank']} 位）" if result["rank"] else ""
  new["inbox"] = [f"第 {number} シーズンが始まった{rank}"]
  return new


def total_duels(state: dict) -> tuple[int, int]:
  """総当たりのトータル成績（勝ち, 負け）: 終わったシーズンと、今のシーズンの合計（#894）。"""
  records = [*(r["record"] for r in state["seasons"]), state["record"]]
  return sum(r["duel_wins"] for r in records), sum(r["duel_losses"] for r in records)


def migrate(world: dict, old: dict, hero_id: str, name: str) -> dict:
  """前の形式（レベル・武具・シーズン）の状態から、新しい状態を作る。能力はランダムに配り直し、生命は満タンにする。
  引き継ぐのは、名前・居場所（開放した町なら）・日にち・日誌。
  依頼・武具・レベル・シーズンの記録・お金・丸薬は引き継がない。"""
  state = new_state(world, old.get("id", hero_id), old.get("name", name))
  if old.get("place") in world["towns"] and not old.get("road"):
    state["place"] = old["place"]
  if old.get("home_town") in world["towns"]:
    state["home_town"] = old["home_town"]
  for key in ("day", "last_date"):
    if old.get(key) is not None:
      state[key] = old[key]
  if state["last_date"]:  # 最後に進めた日は済んだものとする（#611）
    state["slots"] = world["season"]["actions_per_day"]
  if isinstance(old.get("journal"), list):
    state["journal"] = old["journal"][:JOURNAL_DAYS]
  state["inbox"] = ["決まりが改まった。レベルと武具は捨て、生まれ持った力と、道場で学ぶ技で道を行く"]
  return state


def save_state(state: dict, path: Path) -> None:
  path.parent.mkdir(parents=True, exist_ok=True)
  path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# ---- 依頼 -----------------------------------------------------------------------------
PARTY_TYPES = ("elite", "boss")  # 大物・主の依頼（1 人で挑む。#726 より前は何人かで組んで挑んだ）
CARRY_TYPES = ("deliver", "escort")  # 別の町へ運ぶ・送る依頼（配達・護衛）
QUEST_TYPES = ("hunt", *CARRY_TYPES, "patrol", *PARTY_TYPES)
DONE_RECORDS = {
  "hunt": "hunts_done",
  "deliver": "delivers_done",
  "escort": "escorts_done",
  "elite": "elites_won",
  "boss": "bosses_won",
}  # 達成の数


def party_cfg(world: dict, kind: str) -> dict:
  """大物・主の依頼の決まり（season.json の combat.party）。"""
  return world["season"]["combat"]["party"][kind]


def foe_of(world: dict, quest: dict) -> dict | None:
  """大物・主の依頼の相手（world の elites・bosses。今の world/ にいなければ None）。"""
  return world["elites" if quest.get("type") == "elite" else "bosses"].get(quest.get("foe"))


def party_quest_ok(world: dict, quest: dict, steps: bool = True) -> bool:
  """大物・主の依頼の参照先（相手・町）が今の world/ にあるか。steps が True なら、もののふが持つ形
  （組の顔ぶれ・段取り・決まっていれば戦いの結果）も確かめる。"""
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
    and len(members) >= 1  # 1 人（#726）。前の形式の 2〜3 人の組も、最後まで進める
    and all(isinstance(h, str) for h in members)
    # 戦いの結果は「戦い」の行動で決まる（#606）。前の形式は、組ができたときに決めた結果を持っている
    and (
      battle is None
      or (isinstance(battle, dict) and isinstance(battle.get("win"), bool) and type(battle.get("hp")) is int)
    )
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


def draw_quests(world: dict, town: str, d: date, n: int, exclude: set | None = None, period: int = 0) -> list[dict]:
  """町 town に、日付 d に新しく出す依頼を n 件まで作る（全員共通。日付と町で決まる）。
  町の依頼は高札に 1 度に 1 つだけ出て（exclude は高札に残っている町の依頼の ID）、枠ごとに 8 割で町の依頼を優先する。
  足りない枠には共通の依頼（templates。重みで選ぶ）が入る。"""
  rng = random.Random(seed_key(world, f"board-{d.isoformat()}{f'-{period}' if period else ''}-{town}"))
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
#   open（受付中）: 誰でも受けられる。誰も受けないまま quest_open_days 回の張り出しがたつと、新しい依頼に入れ替わる
#   held（受注中）: もののふが受けて、こなしている（ほかのもののふは受けられない。期限はない）
#   done（達成）: 次の張り出しで、新しい依頼に入れ替わる
#   failed（失敗）: 次の行動の糶の前に、同じ依頼が受付中に戻る（#806）
GUILD_FIELDS = ("posted", "posted_tick", "status", "holder", "returned")
TURN_FLAGS = (
  "learned",
  "tactic_learned",
  "blessed",
  "reported",
  "strolled",
)  # 糶 1 回ぶんごとの目印（state の turn。#611）


def auction_period(world: dict) -> int:
  """糶 1 回ぶんの行動の数（この数ごとに糶があり、依頼を受ける・道場で学ぶのは、その間に 1 回。#611）。"""
  return world["season"]["actions_per_auction"]


DAY_START_HOUR = 6  # ゲームの 1 日が始まる時刻（JST。1 回目の張り出し。#609）
SLOT_HOURS = 2  # 行動の間の時間（1 回目は DAY_START_HOUR の 1 時間後。#611）


def clock(d: date, hour: int) -> tuple[date, int]:
  """ゲームの日 d の hour 時（24 以上なら次の日）を、暦の (日付, 時) にする。"""
  return d + timedelta(days=hour // 24), hour % 24


def action_time(d: date, n: int) -> tuple[date, int]:
  """ゲームの日 d の n 回目（1 から）の行動の、暦の (日付, 時)（JST。1 回目は 7 時、10〜12 回目は次の暦の日。#765）。"""
  return clock(d, DAY_START_HOUR + 1 + (n - 1) * SLOT_HOURS)


def postings_per_day(world: dict) -> int:
  """1 日の高札の張り出しの回数（6・12・18・0 時。actions_per_auction 行動ごと。#612）。"""
  return -(-world["season"]["actions_per_day"] // auction_period(world))


def tick(world: dict, d: date, period: int = 0) -> int:
  """日付 d の period 回目（0 から）の張り出しの通し番号。受付・町にいる長さは、この差（張り出しの回）で数える（#612）。"""
  return d.toordinal() * postings_per_day(world) + period


def tick_date(world: dict, t: int) -> tuple[date, int]:
  """通し番号 t の (日付, その日の何回目)。"""
  return date.fromordinal(t // postings_per_day(world)), t % postings_per_day(world)


def stamp(d: date, period: int) -> str:
  """張り出しの回の印（高札の refreshed・依頼の ID に使う。文字列で比べても前後がわかる）。"""
  return f"{d.isoformat()}#{period}"


def entry_tick(world: dict, entry: dict, key: str) -> int:
  """依頼の posted・woke（日付）の張り出しの通し番号（<key>_tick。ない依頼は、その日の 1 回目）。"""
  t = entry.get(f"{key}_tick")
  return t if type(t) is int else tick(world, date.fromisoformat(entry[key]))


def slots_done(state: dict, d: date) -> int:
  """日付 d の行動を、いくつ済ませたか（d より後まで進んでいれば、その日は全部済んだものとして大きな数）。"""
  last = state["last_date"]
  if not last or last < d.isoformat():
    return 0
  return state["slots"] if last == d.isoformat() else 10**9


def new_guild() -> dict:
  return {"towns": {}, "refreshed": {}}


def prune_guild(world: dict, guild: dict) -> list[str]:
  """高札から、今の world/ に合わない依頼（もうない道の討伐など）を取り下げ、取り下げた依頼の ID を返す。
  張り出し（refresh_guild）を待たずに、読み込んだときに外す（地図を変えた版の最初の糶で取ると、進められない。#714）。"""
  dropped = []
  for town, entries in guild.get("towns", {}).items():
    if not isinstance(entries, list):
      continue
    kept = []
    for e in entries:
      if not isinstance(e, dict) or quest_ok(world, e, steps=False):
        kept.append(e)
      else:
        dropped.append(e.get("id"))
    guild["towns"][town] = kept
  return dropped


def last_open_tick(world: dict, entry: dict) -> int:
  """受付中の依頼を受けられる最後の張り出しの回の通し番号（貼られた回から quest_open_days 回。主は目覚めた回から open_days 回で、
  失敗して受付中に戻っても延びない。#612 から、日ではなく張り出しの回で数える）。"""
  if entry.get("type") == "boss":
    return entry_tick(world, entry, "woke") + party_cfg(world, "boss")["open_days"] - 1
  return entry_tick(world, entry, "posted") + world["season"]["quest_open_days"] - 1


def trail_actions(world: dict, a: str, b: str) -> int | None:
  """霊場への山道（map.json の trail）a〜b の行動回数（distance）。なければ None。"""
  return next((t["distance"] for t in world.get("trails", []) if {t["from"], t["to"]} == {a, b}), None)


def party_steps(world: dict, kind: str, foe: dict) -> list[list]:
  """大物・主の依頼の段取り [[段取り, 行動], ...]（season.json の combat.party の steps。行き → 戦い。帰り道はない。#842）。行動が "trail" の段取りは、
  相手の町から霊場までの山道の行動回数にする（主の行き。#686。山道がなければ 1）。"""
  road = trail_actions(world, foe["town"], foe.get("dungeon", "")) or 1
  return [[k, road if n == "trail" else n] for k, n in party_cfg(world, kind)["steps"]]


def party_entry(world: dict, kind: str, foe: dict, d: date, period: int = 0) -> dict:
  """高札に貼る大物・主の依頼（町の決まった枠とは別に貼る）。報酬（お金。はじめて討つと型の能力も上がる。#703）は勝った 1 人ごと。"""
  cfg = party_cfg(world, kind)
  entry = {
    "id": f"{d.isoformat()}{f'-{period}' if period else ''}-{foe['town']}-{kind}",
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
    "cost": sum(n for _, n in party_steps(world, kind, foe)),
    "reward": dict(cfg["reward"]),
    "posted": d.isoformat(),
    "posted_tick": tick(world, d, period),
    "status": "open",
    "holder": None,
    "returned": False,
  }
  if kind == "boss":
    entry.update(woke=d.isoformat(), woke_tick=tick(world, d, period))
  return entry


def next_boss(world: dict, guild: dict, area: str) -> str | None:
  """地方 area で次に目覚める主の ID（いちばん長く眠っている主。まだ目覚めたことがなければ先、同じなら monsters.json の並びで先。#828）。"""
  woke = guild.get("areas", {}).get(area, {}).get("bosses", {})
  return min(
    (b["id"] for b in world["bosses"].values() if b["area"] == area), key=lambda x: woke.get(x, ""), default=None
  )


def post_party_quests(world: dict, guild: dict, town: str, kept: list[dict], d: date, period: int = 0) -> list[dict]:
  """町 town の張り出し（日付 d の period 回目）で貼る大物・主の依頼。大物は、その町の大物が貼られていなければ、張り出しごとに post_chance の割合で貼る。
  主は、霊場の地方で討たれた大物の数（guild の areas）が wake_after に届いていれば目覚めて貼り、数え直す。
  主が何体もいる地方では、長く眠っているほうから 1 体ずつ目覚める（next_boss）。"""
  new = []
  kinds = {e.get("type") for e in kept}
  elite = next((m for m in world["elites"].values() if m["town"] == town), None)
  rng = random.Random(seed_key(world, f"elite-{d.isoformat()}{f'-{period}' if period else ''}-{town}"))
  if elite and "elite" not in kinds and rng.random() < party_cfg(world, "elite")["post_chance"]:
    new.append(party_entry(world, "elite", elite, d, period))
  areas = guild.setdefault("areas", {})
  for boss in world["bosses"].values():
    area = areas.get(boss["area"], {})
    ready = area.get("elites", 0) >= party_cfg(world, "boss")["wake_after"]
    if boss["town"] == town and "boss" not in kinds and ready and next_boss(world, guild, boss["area"]) == boss["id"]:
      bosses = {**area.get("bosses", {}), boss["id"]: d.isoformat()}
      areas[boss["area"]] = {"elites": 0, "woke": d.isoformat(), "bosses": bosses}
      new.append(party_entry(world, "boss", boss, d, period))
  return new


def reopen(world: dict, e: dict, d: date, period: int) -> None:
  """失敗した依頼を、日付 d の period 回目の張り出しの回の受付中に戻す（受付はこの回から数え直す。主は延びない）。
  大物・主は、挑んだら戻らない（Day.settle。#842）。戻るのは、もののふの状態が読めないなど、挑まずに宙に浮いた依頼だけ。"""
  e.update(status="open", holder=None, posted=d.isoformat(), posted_tick=tick(world, d, period), returned=True)
  if e.get("type") not in PARTY_TYPES and quest_ok(world, e, steps=False):
    finish_quest(world, e, e["town"])  # 段取り・行動力・報酬を最初の状態に作り直す


def reopen_failed(world: dict, guild: dict, d: date, period: int) -> None:
  """失敗した依頼を、張り出しを待たずに受付中に戻す（#806。糶の前。達成した依頼の枠は、次の張り出しまでそのまま）。
  受付の終わった主と、今の world/ に合わない依頼は戻さない（次の張り出しではがす）。
  もう先の回の張り出しになっている町（遅れているもののふがさかのぼって進めるとき）は、そのままにする。"""
  for town, entries in guild.get("towns", {}).items():
    if guild.get("refreshed", {}).get(town, "") > stamp(d, period):
      continue
    for e in entries:
      if e.get("status") != "failed" or not quest_ok(world, e, steps=False):
        continue
      if e.get("type") == "boss" and last_open_tick(world, e) < tick(world, d, period):
        continue
      reopen(world, e, d, period)


def refresh_guild(world: dict, guild: dict, d: date, towns: list[str] | None = None, period: int = 0) -> None:
  """日付 d の period 回目（0 から。6・12・18・0 時。#612）の張り出しにする（towns を省くと全部の町。町ごとに、その回の最初の 1 回だけ）。
  達成された依頼と、受付が終わった依頼をはがし、空いた枠に新しい依頼を貼る（失敗した依頼が残っていれば、受付中に戻す）。
  高札より前の日（遅れているもののふがさかのぼって進めるとき）は貼り替えない。"""
  boards, refreshed = guild.setdefault("towns", {}), guild.setdefault("refreshed", {})
  for town in [t for t in boards if t not in world["towns"]]:
    del boards[town]
    refreshed.pop(town, None)
  for town in towns or world["towns"]:
    now, done = stamp(d, period), refreshed.get(town, "")
    if (
      done and "#" not in done
    ):  # 前の形式（#612 より前。日付だけ）: その日の 0 回目を済ませたものとする（同じ ID で貼り直さない）
      done = stamp(date.fromisoformat(done), 0)
    if done >= now:
      continue
    kept = []
    for e in boards.get(town, []):
      drop_rank(e)  # レベル制のころ（master の v0.6.0）の依頼の ★ は捨てる
      if e.get("status") == "open" and e.get("type") not in PARTY_TYPES and quest_ok(world, e, steps=False):
        finish_quest(world, e, e["town"])  # 受付中の依頼の報酬は、今の式で作り直す
      elif e.get("status") == "open" and e.get("type") in PARTY_TYPES:
        e["reward"] = dict(party_cfg(world, e["type"])["reward"])
      if e.get("status") == "failed":
        reopen(world, e, d, period)
      if e.get("status") not in ("open", "held") or not quest_ok(world, e, steps=False):
        continue  # 達成された依頼（と、world/ から消えた依頼）ははがす
      if e["status"] == "open" and last_open_tick(world, e) < tick(world, d, period):
        continue  # 誰も受けないまま受付が終わった
      if e.get("type") in PARTY_TYPES:  # 大物・主の名前・説明は、monsters.json の今の言葉にする
        foe = foe_of(world, e)
        e.update(name=foe["quest"], text=foe.get("text", ""))
      else:
        renew_quest_texts(world, e)
      kept.append(e)
    usual = [e for e in kept if e.get("type") not in PARTY_TYPES]  # 大物・主は、町の枠の外に貼る
    exclude = {e.get("template") for e in usual}
    new = draw_quests(world, town, d, max(0, quests_per_day(world, town) - len(usual)), exclude, period)
    for i, q in enumerate(new):
      q["id"] = f"{d.isoformat()}{f'-{period}' if period else ''}-{town}-{i}"
      q.update(posted=d.isoformat(), posted_tick=tick(world, d, period), status="open", holder=None, returned=False)
    boards[town] = kept + new + post_party_quests(world, guild, town, kept, d, period)
    refreshed[town] = now


def guild_entry(guild: dict, quest: dict) -> dict | None:
  """もののふが持っている依頼の、高札の上の依頼。"""
  return next((e for e in guild.get("towns", {}).get(quest.get("town"), []) if e["id"] == quest.get("id")), None)


def release_orphans(guild: dict, states: dict[str, dict], keep: set | frozenset = frozenset()) -> int:
  """受注中なのに、受けたもののふがもうその依頼を持っていない依頼を失敗にする（次の糶の前に、受付中に戻る）。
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
  """討伐の段取り: 行き（狩り場まで）→ 討伐（何体いても 1 行動で連戦）。[[段取り, 残りの行動力], ...]。
  終わったら、その行動で町に戻る（帰り道はない。#842）。"""
  return [["go", HUNT_TRIP], ["hunt", 1]]


HUNT_PAY = 3  # 討伐の報酬に数える行動回数（帰り道のあったころのまま。#842 で行動が 1 つ減っても、報酬は変えない）


def danger_rate(world: dict, quest: dict) -> float:
  """配達の危なさの倍率（quests.json の deliveries の dangers の power。危なさのない依頼は 1）。"""
  dangers = (world.get("deliveries") or {}).get("dangers") or []
  danger = quest.get("danger", 0)
  return dangers[danger]["power"] if isinstance(danger, int) and 0 <= danger < len(dangers) else 1.0


def finish_quest(world: dict, quest: dict, town: str) -> dict:
  """必要な行動力と、報酬（お金。#588）をつける（期限はない。#558）。
  討伐は action × HUNT_PAY + kill × 倒す数、配達は action × 行動力（距離）× 危なさの倍率、
  護衛は escort × 行動力（距離。#761）。"""
  base = world["quest_reward"]
  if quest["type"] == "hunt":
    quest["steps"] = hunt_steps()
    quest["away"] = 0  # 町から何行動ぶん離れているか（地図に描く位置）
    cost = sum(n for _, n in quest["steps"])
    gold = base["action"] * HUNT_PAY + base["kill"] * quest["count"]
  else:
    cost = world["dist"][town][quest["place"]]
    gold = base["escort"] * cost if quest["type"] == "escort" else base["action"] * cost * danger_rate(world, quest)
  quest.update(town=town, progress=0, deadline=None, cost=cost, reward={"gold": W.half_up(gold)})
  quest.pop("rank", None)
  return quest


def drop_rank(quest: dict) -> None:
  """レベル制のころ（master の v0.6.0）の依頼の ★（rank）を捨てる。"""
  quest.pop("rank", None)


def make_town_quest(world: dict, q: dict, town: str) -> dict:
  """町の依頼（quests.json の towns）から、高札に出す依頼を作る。"""
  if q["type"] == "hunt":
    quest = {"type": "hunt", "place": q["to"], "report": town, "monster": q["monster"], "count": q["count"]}
  else:
    quest = {"type": q["type"], "place": q["to"], "report": q["to"], "monster": None, "count": 1}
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


def far_towns(world: dict, town: str) -> list[str]:
  """配達・護衛の届け先になる町（season.json の deliver_range 以内。隣町より先もある）。"""
  top, dist = world["season"]["deliver_range"], world["dist"][town]
  return [p for p in world["towns"] if p != town and dist.get(p, top + 1) <= top]


def common_deliver(world: dict, town: str, rng: random.Random) -> dict | None:
  """共通の配達（届け先は season.json の deliver_range 以内の町）。届け先と危なさを均等に選ぶ。
  荷物は、町の荷物とどの町でも使う荷物（_any）のうち、危なさに合うものから選ぶ。"""
  dv, towns = world["deliveries"], far_towns(world, town)
  if not towns:
    return None
  to = rng.choice(towns)
  danger = rng.randrange(len(dv["dangers"]))
  cargo = rng.choice(dv["cargo"].get(town, [[]] * len(dv["dangers"]))[danger] + dv["cargo"]["_any"][danger])
  text = rng.choice(dv["dangers"][danger]["texts"]).format(cargo=cargo, to=world["places"][to]["name"])
  quest = {"type": "deliver", "place": to, "report": to, "monster": None, "count": 1}
  quest.update(danger=danger, cargo=cargo, name=f"{cargo}の配達", text=text)
  return quest


def common_escort(world: dict, town: str, rng: random.Random) -> dict | None:
  """共通の護衛（#761）。届け先は配達と同じ範囲から、送る人と頼み方の文は quests.json の escorts から、均等に選ぶ。"""
  if not (towns := far_towns(world, town)):
    return None
  to, who = rng.choice(towns), rng.choice(world["escorts"]["who"])
  text = rng.choice(world["escorts"]["texts"]).format(who=who, to=world["places"][to]["name"])
  quest = {"type": "escort", "place": to, "report": to, "monster": None, "count": 1}
  quest.update(who=who, name=f"{who}の護衛", text=text)
  return quest


def make_quest(world: dict, t: dict, town: str, rng: random.Random) -> dict | None:
  """共通の依頼（討伐・配達・護衛）。"""
  if t["type"] == "hunt":
    quest = common_hunt(world, t, town, rng)
  else:
    quest = (common_escort if t["type"] == "escort" else common_deliver)(world, town, rng)
  if not quest:
    return None
  quest["template"] = t["id"]
  return finish_quest(world, quest, town)


def bound_for(state: dict) -> str | None:
  """もののふが次に依頼を探す町（#806）: 依頼や旅の途中なら、終わったあとにいる町。なければ今いる町。"""
  quest = state.get("quest")
  if isinstance(quest, dict):
    return quest.get("report") or quest.get("place")
  return state.get("place")  # 壊れた状態のもののふがいても、ほかのもののふの糶は続ける


def spare_quests(world: dict, guild: dict, states: dict[str, dict], won: dict[str, str]) -> dict[str, int]:
  """糶（won: もののふの ID → 決まった依頼の ID）のあとの、町ごとの依頼の余り（#806）: 受付中のふつうの依頼の数から、
  そこで次に依頼を探すもののふ（bound_for。いる人・向かっている人）の数を引いたもの。足りなければ負の数。"""
  taken = set(won.values())
  spare = {
    t: sum(
      e["status"] == "open" and e["id"] not in taken and e.get("type") not in PARTY_TYPES
      for e in guild["towns"].get(t, [])
    )
    for t in world["towns"]
  }
  goes = {e["id"]: e.get("report") for entries in guild["towns"].values() for e in entries if e["id"] in taken}
  for hid, state in states.items():
    town = goes[won[hid]] if hid in won else bound_for(state)
    if town in spare:
      spare[town] -= 1
  return spare


def trip_town(world: dict, state: dict, spare: dict[str, int], rng: random.Random) -> str | None:
  """糶で依頼が決まらなかったもののふの、旅の行き先（#806）: となりの町のうち、依頼の余り（spare）がいちばん多い町。
  同じなら、目指す町（goal_towns）にいちばん近い町、それも同じならどれか。
  すぐ覚えられる戦法/禁呪・加護（ready_towns）があれば None（patrol が、覚えられる町へ向かわせる）。"""
  if ready_towns(world, state):
    return None
  options = world["neighbors"][state["place"]]
  most = max(spare.get(o, 0) for o in options)
  options = [o for o in options if spare.get(o, 0) == most]
  return rng.choice(nearest(world, options, goal_towns(world, state)))


def nearest(world: dict, options: list[str], goals: list[str]) -> list[str]:
  """町 options のうち、goals のどれかにいちばん近いもの（goals がなければ options のまま）。"""
  if not goals:
    return options
  near = {o: min(world["dist"].get(o, {}).get(g, W.BIG) for g in goals) for o in options}
  return [o for o in options if near[o] == min(near.values())]


def patrol(world: dict, state: dict, rng: random.Random, to: str | None = None) -> dict:
  """合う依頼がないとき・町に居ついたときの旅（報酬なし）。となりの町のどれかへ向かう。目指す町（すぐ覚えられる
  ready_towns（#749）、なければ goal_towns（#683・#776））があり、その外にいれば、目指す町にいちばん近づくとなりの町へ向かう。
  to は、糶で決めた行き先（trip_town。#806）。となりの町でなければ使わない。"""
  options = world["neighbors"][state["place"]]
  goals = ready_towns(world, state) or goal_towns(world, state)
  if state["place"] not in goals:
    options = nearest(world, options, goals)
  if to not in world["neighbors"][state["place"]]:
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
    members = quest.get("members") or []
    together = f" {len(members)} 人で" if len(members) > 1 else ""  # 前の形式の組（#726 より前）
    return f"{where}で{foe['name']}を{together}討つ"
  if quest["type"] == "hunt":
    return (
      f"{places[quest['report']]['name']}と{place}の間の道で"
      f"{world['monsters'][quest['monster']]['name']}を{quest['count']}体討伐"
    )
  if quest["type"] == "deliver":
    return f"{place}へ{quest.get('cargo', '荷物')}を届ける"
  if quest["type"] == "escort":
    return f"{place}へ{quest.get('who', '旅人')}を送る"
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


BID_TRIALS = 40  # 大物と主のどちらを望むか決めるとき、試しに戦わせる回数（#749）


def win_odds(world: dict, state: dict, foe: dict, rng: random.Random) -> float:
  """もののふが、今の生命と能力で大物・主の foe に 1 人で挑んだときの、勝つ割合（BID_TRIALS 回の試し。状態は変えない。#749）。"""
  return sum(party_battle(world, foe, [state], rng, current=True)["win"] for _ in range(BID_TRIALS)) / BID_TRIALS


def worn(world: dict, state: dict) -> bool:
  """生命が最大生命の prep.hunt_below を下回っているか（数の多い討伐・護衛・緊急依頼を避ける。#749・#761）。"""
  return state["hero"]["hp"] < stats(world, state)["max_hp"] * world["season"]["prep"]["hunt_below"]


def pick_quest(world: dict, state: dict, board: list, rng: random.Random, taken=()) -> dict | None:
  """高札（board）から、もののふが選ぶ、ひとりで受ける依頼（なければ None）。受付中で、この行動でまだ受けていない依頼から、
  行動指針（#749）のとおりに選ぶ。同じ良さの依頼が並べば、その中から均等に選ぶ。大物・主は pick_bid で選ぶ。
  1. 生命が prep.hunt_below を下回っていれば、prep.hunt_count 体より多い討伐と護衛（#761）を除く（ほかに依頼がなければ除かない）
  2. 覚えたい戦法/禁呪に討伐数の足りない型（needed_types）の討伐があれば、数の多いもの
  3. なければ、1 行動あたりのお金のよいもの"""
  entries = [e for e in board if e["status"] == "open" and e["id"] not in taken and e.get("type") not in PARTY_TYPES]
  if worn(world, state):
    most = world["season"]["prep"]["hunt_count"]
    entries = [e for e in entries if e["type"] != "escort" and (e["type"] != "hunt" or e["count"] <= most)] or entries
  if not entries:
    return None
  types, monsters = needed_types(world, state), world["monsters"]
  if hunts := [e for e in entries if e["type"] == "hunt" and monsters.get(e["monster"], {}).get("type") in types]:
    most = max(e["count"] for e in hunts)
    return rng.choice([e for e in hunts if e["count"] == most])
  pay = {e["id"]: e["reward"]["gold"] / e["cost"] for e in entries}
  best = max(pay.values())
  return rng.choice([e for e in entries if pay[e["id"]] == best])


def pick_bid(world: dict, state: dict, board: list, rng: random.Random, party: bool) -> dict | None:
  """糶で、もののふが希望する依頼。受付中の大物・主があれば、勝てる見込みに関係なく望む（#842。party が False なら望まない）。
  いくつかあれば、試しに戦わせて、いちばん勝てそうなもの（同じなら高札に先に並んだもの）。なければ pick_quest。"""
  foes = [e for e in board if party and e["status"] == "open" and e.get("type") in PARTY_TYPES and foe_of(world, e)]
  if len(foes) > 1:
    return max(foes, key=lambda e: win_odds(world, state, foe_of(world, e), rng))
  return foes[0] if foes else pick_quest(world, state, board, rng)


def foe_effects(world: dict, foe: dict) -> dict:
  """大物・主が使う、自分の戦法（主は禁呪）の効き（#842）。その相手から覚える戦法と同じもので、効きは相手の能力で決まる。"""
  return B.combine([(t["effect"], t["value"]) for t in tactics(world).values() if t["foe"] == foe["id"]])


def foe_fighter(world: dict, foe: dict) -> dict:
  """大物・主の fighter（生命は満タン。自分の戦法/禁呪を使う）。"""
  return B.fighter(foe["stats"], None, coef(world), foe_effects(world, foe))


def party_battle(world: dict, foe: dict, members: list[dict], rng: random.Random, current: bool = False) -> dict:
  """大物・主と、組の全員（状態。並びの順に動く）が同時に戦う（battle.fight_party）。current なら今の生命から、
  そうでなければ生命が満タンから。{"win", "time", "timeout", "hp": {ID: 戦いのあとの生命（整数。倒れたら 0）}}。"""
  c = coef(world)
  fighters = team_fighters(world, members, current)
  result = B.fight_party(fighters, foe_fighter(world, foe), rng, c)
  hp = {m["id"]: (math.ceil(f["hp"]) if f["hp"] > 0 else 0) for m, f in zip(members, fighters, strict=True)}
  return {"win": result["win"], "time": result["time"], "timeout": result["timeout"], "hp": hp}


def stay_over(world: dict, state: dict, d: date, period: int = 0) -> bool:
  """今いる町に着いた張り出しの回から、season.json の stay_periods 回たったか（日付 d の period 回目の時点。全員同じ。#680）。
  着いた回を 0 回目として数える。数え始めていなければ False（#231。#612 から、日ではなく張り出しの回で数える）。
  すぐ覚えられる戦法/禁呪・加護がほかの町にだけあれば、長さを待たずに True（#749）。"""
  if (ready := ready_towns(world, state)) and state["place"] not in ready:
    return True
  stay, limit = state.get("stay"), world["season"]["stay_periods"]
  try:
    since = entry_tick(world, stay, "since") if stay.get("town") == state["place"] else None
  except (AttributeError, KeyError, TypeError, ValueError):
    since = None
  return bool(limit) and since is not None and tick(world, d, period) - since >= limit


def wants_inn(world: dict, state: dict) -> bool:
  """生命が最大生命の prep.inn_below を下回っているか（依頼を持っていなければ、その行動で休む。旅籠代がなければ野宿）。"""
  return state["hero"]["hp"] < stats(world, state)["max_hp"] * world["season"]["prep"]["inn_below"]


def auction_bidder(state: dict, d: date, world: dict, slot: int = 0) -> bool:
  """日付 d の slot 回目（0 から）の行動の前の糶に出るか（糶は行動ごと。#612）。その行動の前まで済ませていて、町にいて、道の途中でなく、
  依頼を持たず、その行動で旅籠か野宿で休むのでなく（決まった依頼を受けないため。#653）、
  同じ町に長くいて旅に出るのでない。"""
  start = slot
  last = state["last_date"]
  if last == d.isoformat():
    if state["slots"] != start:  # この行動より前か後にいる
      return False
  elif (last and last > d.isoformat()) or start != 0:
    return False
  elif last and state["slots"] < world["season"]["actions_per_day"]:  # 前の日の行動が残っている
    return False
  quest = state["quest"]
  trip_done = bool(quest) and quest.get("report") is None and quest.get("progress", 0) >= quest.get("count", 1)
  return not (
    state["place"] not in world["towns"]
    or state["road"]
    or (quest is not None and not trip_done)  # 着き終えた旅は、次の行動で片付くので、依頼を持っていないのと同じ
    or wants_inn(world, state)  # Day.act は依頼を受ける前に休む
    or stay_over(world, state, d, slot // auction_period(world))
  )


def auction_for_slot(
  world: dict, guild: dict, d: date, states: dict[str, dict], order: list[str], slot: int = 0
) -> None:
  """日付 d の slot 回目（0 から）の行動の前の糶（#426。行動ごと。#612）。町ごとに、糶に出るもののふが 1 つずつ希望を出し、重なった依頼はくじで決める。
  外れたもののふは、残りの依頼から選び直す（受けられる依頼がなくなるまで）。決まった依頼は guild["auction"] に日付つきで入れ、
  そのもののふの番に受ける（高札と一緒に保存し、あとの行動のバッチで受ける。#610）。糶に出なかったもののふは、その糶の回は依頼を受けない。
  糶の前に、失敗した依頼を受付中に戻す。依頼が決まらなかったもののふには、旅の行き先を順に決める（同じ町に集まらないように、
  決めるたびに余りを 1 つ減らす。guild["auction"] の trips。#806）。"""
  towns: dict[str, list[str]] = {}
  for hid in order:
    try:
      ok = auction_bidder(states[hid], d, world, slot)
    except Exception:  # noqa: BLE001  そのもののふは、自分の番で失敗として扱う（ほかのもののふの糶は続ける）
      ok = False
    if ok:
      towns.setdefault(states[hid]["place"], []).append(hid)
  auction: dict = {
    "date": d.isoformat(),
    "slot": slot,
    "bidders": [hid for hids in towns.values() for hid in hids],
    "won": {},
    "notes": {},
    "parties": {},
    "trips": {},
  }
  guild["auction"] = auction
  reopen_failed(world, guild, d, slot // auction_period(world))
  if not towns:
    return
  refresh_guild(world, guild, d, sorted(towns), slot // auction_period(world))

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
        rng = random.Random(seed_key(world, f"auction-{d.isoformat()}-{slot}-{hid}-{rnd}"))
        # 大物・主を望むのは最初の回だけ（外れたもののふは、あとの回でふつうの依頼から選び直す）
        e = pick_bid(world, states[hid], [e for e in board_ if e["id"] in free], rng, rnd == 1)
        if e is not None:
          bids.setdefault(e["id"], []).append(hid)
        elif hid in lost:
          note(hid, f"{name}の糶で、くじに外れ続け、受けられる依頼がなくなった")
      left = []
      rng = random.Random(seed_key(world, f"auction-{d.isoformat()}-{slot}-{town}-{rnd}"))
      for eid, bidders in bids.items():
        e = next(x for x in board_ if x["id"] == eid)
        rng.shuffle(bidders)
        winner = bidders[0]
        free.discard(eid)
        auction["won"][winner] = eid
        # 大物・主も 1 人で受ける（#726）。受ける人は、依頼を受ける番に join_party で受ける
        if e.get("type") in PARTY_TYPES:
          auction["parties"][eid] = {"members": [winner], "names": {winner: states[winner]["name"]}}
        if len(bidders) > 1:
          note(winner, f"{name}の糶で、{e['name']}を {len(bidders)} 人で取り合い、くじに当たった")
        elif winner in lost:
          note(winner, f"{name}の糶で、くじに外れ、{e['name']}にした")
        else:
          note(winner, f"{name}の糶で、望みの{e['name']}に決まった")
        for h in bidders[1:]:
          lost.add(h)
          left.append(h)

  spare = spare_quests(world, guild, states, auction["won"])
  for hid in auction["bidders"]:
    if hid in auction["won"]:
      continue
    to = trip_town(world, states[hid], spare, random.Random(seed_key(world, f"trip-{d.isoformat()}-{slot}-{hid}")))
    if to is not None:
      auction["trips"][hid] = to
      spare[to] -= 1


def with_text(allies: list[str]) -> str:
  """日誌の「〇〇・〇〇とともに」（組の仲間がいなければ「ひとりで」）。"""
  return f"{'・'.join(allies)}とともに" if allies else "ひとりで"


def road_info(world: dict, a: str, b: str) -> dict:
  """道 (a, b) の地形・物の怪（町どうしの道は road_info、霊場への山道は trail_info。#606）。"""
  return world["road_info"].get((a, b)) or world["trail_info"][(a, b)]


def party_road_info(world: dict, quest: dict) -> tuple[str, str] | None:
  """大物・主の依頼で通る道（party_road）。通れる道がなければ None（道の出来事は起きない）。"""
  road = party_road(world, quest)
  return road if road and (road in world["road_info"] or road in world.get("trail_info", {})) else None


def party_road(world: dict, quest: dict) -> tuple[str, str] | None:
  """大物・主の依頼で通る道の (町, 向こうの端)。主は霊場への山道。大物は、町から出る道（物の怪の出る道）のうち、
  依頼の ID で決まる 1 つ（組の全員が同じ道を通る。#606）。物の怪の出る道がなければ None。"""
  town, foe = quest["town"], foe_of(world, quest)
  if quest["type"] == "boss":
    return town, foe["dungeon"]
  roads = sorted(o for o in world["neighbors"].get(town, []) if world["road_info"][(town, o)]["monsters"])
  return (town, random.Random(f"party-road-{quest['id']}").choice(roads)) if roads else None


def party_fights_of(world: dict, quest: dict, members: list[dict], d: date) -> dict[str, dict]:
  """組の members（状態）が、大物・主と今の生命で戦った結果（もののふの ID → 依頼に持つ battle）。"""
  rng = random.Random(seed_key(world, f"party-{d.isoformat()}-{quest['id']}"))
  result = party_battle(world, foe_of(world, quest), members, rng, current=True)
  names = {m["id"]: m["name"] for m in members}
  return {
    m["id"]: {
      "win": result["win"],
      "time": result["time"],
      "timeout": result["timeout"],
      "hp": result["hp"][m["id"]],
      "allies": [names[h] for h in names if h != m["id"]],
    }
    for m in members
  }


def party_fights(world: dict, states: dict[str, dict], d: date, slot: int) -> int:
  """日付 d の slot 回目（0 から）の行動の前に、その行動で「戦い」の段にいる大物・主の組の戦いを決める（#606）。
  戦うのは、その時点でその依頼を持っている組の人（行きで力尽きた人は抜けている）で、生命はその時点の生命から。
  結果は、それぞれの依頼の battle に入れる（決まっていれば決め直さない）。決めた組の数を返す。"""
  groups: dict[str, list[dict]] = {}
  for state in states.values():
    quest = state.get("quest")
    if (
      isinstance(quest, dict)
      and quest.get("type") in PARTY_TYPES
      and not isinstance(quest.get("battle"), dict)
      and quest.get("steps")
      and quest["steps"][0][0] == "fight"
      and slots_done(state, d) == slot
    ):
      groups.setdefault(quest["id"], []).append(state)
  for members in groups.values():
    order = members[0]["quest"].get("members") or []
    members.sort(key=lambda m: order.index(m["id"]) if m["id"] in order else len(order))  # 組の並び（くじの順）に動く
    results = party_fights_of(world, members[0]["quest"], members, d)
    for m in members:
      m["quest"]["battle"] = results[m["id"]]
  return len(groups)


# ---- 1 日分を進める -------------------------------------------------------------------
class Day:
  """1 日分の出来事を記録しながら進める。"""

  def __init__(self, world: dict, state: dict, today: date, rng: random.Random, guild: dict | None = None):
    self.world, self.state, self.today, self.rng = world, state, today, rng
    self.cfg = world["season"]
    self.hero = state["hero"]
    self.events: list[str] = []
    # 糶 1 回ぶん（actions_per_auction 回の行動）ごとの目印は、状態の turn に置く（2 時間ごとの実行をまたぐ。#611）:
    # learned（道場で特性を学んだ）・tactic_learned（戦法を覚えた。#574）・reported（依頼を報告した。長くいた町から
    # 旅に出るのは次の糶の回にする）・strolled（散策した）
    self.guild = guild if guild is not None else new_guild()  # 全員で共有する高札（None なら、このもののふだけの高札）

  def log(self, text: str) -> None:
    self.events.append(text)

  @property
  def period(self) -> int:
    """今の行動が、その日の何回目の張り出しの回か（0 から）。"""
    return self.state["slots"] // auction_period(self.world)

  def _flag(name: str):  # noqa: N805  turn の目印を属性として読み書きする
    return property(
      lambda self: self.state["turn"].get(name, False),
      lambda self, v: self.state["turn"].__setitem__(name, bool(v)),
    )

  learned = _flag("learned")
  tactic_learned = _flag("tactic_learned")
  blessed = _flag("blessed")
  reported = _flag("reported")
  strolled = _flag("strolled")
  del _flag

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
    """物の怪と一騎打ちをする（生命は今の生命から）。power は物の怪の能力の倍率（危ない配達）。
    力尽きたら False。時間切れで決着がつかなければ、物の怪は逃げる（倒した数に入らない）。"""
    s = self.stats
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
      self.use_potion()
      return True
    self.state["record"]["kills"] += 1
    self.state["slain"][monster["id"]] = self.state["slain"].get(monster["id"], 0) + 1
    self.log(f"{name}を倒した（{result['time']:.0f}秒）")
    self.use_potion()
    return True

  def use_potion(self) -> None:
    """戦いのあと（戦いの中では使わない）、生命が最大生命の prep.potion_below を下回っていたら、丸薬を 1 つ使い、
    最大生命の potion.heal_rate だけ戻る（行動回数は使わない。#620）。"""
    hero, max_hp = self.hero, self.stats["max_hp"]
    if hero["potions"] and 0 < hero["hp"] < max_hp * self.cfg["prep"]["potion_below"]:
      hero["potions"] -= 1
      hero["hp"] = min(max_hp, hero["hp"] + int(max_hp * self.cfg["potion"]["heal_rate"]))
      self.log(f"丸薬を使った（{self.life_text()}、残り {hero['potions']} つ）")

  def buy_potions(self, town: str) -> None:
    """町の店で、丸薬を持てる数（potion.keep）になるまで買う。旅籠 1 泊分のお金は残す（#620）。"""
    hero, potion, inn = self.hero, self.cfg["potion"], self.cfg["inn"]["price"]
    before = hero["potions"]
    while hero["potions"] < potion["keep"] and self.gold >= potion["price"] + inn:
      self.add_gold(-potion["price"])
      hero["potions"] += 1
    if bought := hero["potions"] - before:
      self.log(f"{self.town_name(town)}の店で丸薬を {bought} つ買った（-{bought * potion['price']}文）")

  def life_text(self) -> str:
    return f"生命 {self.hero['hp']}/{self.stats['max_hp']}"

  # 道場 ----------------------------------------------------------------------------
  def draw_skill(self, town: str) -> dict:
    """town の道場で学ぶ特性。能力は、町の地方の能力（season.json の dojo.stats）と、自分のもとの能力の高い 3 つ（top_stats）から 1 つ
    （どれも同じ割合）のどちらかで、1 : dojo.top_weight の割合で高い 3 つから（#682・#776）。
    地方の能力が高い 3 つにも入っていれば、その能力が出やすい。値は、段（skills.values）を重みで選び、
    段の中から均等に選ぶ（#748）。"""
    sk, rng = self.cfg["skills"], self.rng
    own, w = top_stats(self.world, self.state), self.cfg["dojo"]["top_weight"]
    stat = rng.choice(own) if rng.random() < w / (1 + w) else dojo_stat(self.world, town)
    low, high, _ = rng.choices(sk["values"], [w for *_, w in sk["values"]])[0]
    return {"stat": stat, "kind": "flat", "value": rng.randint(low, high)}

  def learn_skill(self, town: str) -> None:
    """町の道場でスキルを学ぶ（糶 1 回ぶんごとに 1 回。行動回数は使わない）。代金（skills.price）はお金で払い、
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
    埋まっていれば、今の自分と、今の特性 1 つずつと入れ替えた自分を物差し（swap_measure。#776）で比べ、
    いちばん高くなる 1 つと入れ替える（同じなら、上がる量の少ない特性と）。今より上がらなければ、
    同じ能力で上がる量の少ない特性があれば、そのうちいちばん少ないものと入れ替え、なければ付けない。
    比べるときは、まだ覚えていない目標の戦法も持っているつもりで戦わせる（with_goals。#776）。head は日誌の書き出し。"""
    skills, size = self.state["skills"], skill_size(self.world)
    if len(skills) < size:
      skills.append(skill)
      self.log(f"{head}。特性に付けた（{len(skills)}/{size}）")
      return
    seed = seed_key(self.world, f"swap-{self.state['id']}-{self.today.isoformat()}")
    me = with_goals(self.world, self.state)
    before, shown = swap_measure(self.world, me, skills, seed)
    tried: dict = {}  # 同じ特性と入れ替えるときは 1 度だけ比べる
    best = None
    for i, now in enumerate(skills):
      key = (now["stat"], now["kind"], now["value"])
      if key not in tried:
        tried[key] = swap_measure(self.world, me, [*skills[:i], skill, *skills[i + 1 :]], seed)
      rank = (tried[key][0], -now["value"])
      if best is None or rank > best[0]:
        best = (rank, i, tried[key][1])
    (after, _), i, then = best
    odds = odds_text(shown, then)
    weaker = [j for j, now in enumerate(skills) if now["stat"] == skill["stat"] and now["value"] < skill["value"]]
    if after > before:
      now_text = skill_text(self.world, skills[i])
      skills[i] = skill
      self.log(f"{head}。〔{now_text}〕と付け替えた{odds}")
    elif weaker:  # 戦わせて差が出なくても、同じ能力で上がる量が少ない特性より強い
      j = min(weaker, key=lambda j: skills[j]["value"])
      now_text = skill_text(self.world, skills[j])
      skills[j] = skill
      self.log(f"{head}。同じ能力で上がる量の少ない〔{now_text}〕と付け替えた")
    else:
      now = "・".join(f"{k} {v}" for k, v in shown.items())
      self.log(f"{head}が、どれと替えても強くならないので、付けなかった（{now}）")

  def swap_in(self, new: str, key: str, slots: list[int], declined: dict, seed: str) -> tuple[str | None, str]:
    """枠が埋まっているときに、新しい戦法/禁呪・加護 new を、今持っているもの（状態の key〔tactics・blessings〕。書き換える）の slots 番目のどれか 1 つと
    入れ替える。入れ替えた自分を物差し（swap_measure）で比べ、今より上がるときだけ、いちばん高くなる 1 つと
    （同じなら先のものと）替える。断ったものと外したものは、そのときの印（skill_mark）を declined に付ける
    （印が変わるまでは試さない）。(外したもの。入れ替えなければ None, 日誌に書く数) を返す。"""
    held = self.state[key]

    def rank(items: list) -> tuple[float, dict]:
      return swap_measure(self.world, {**self.state, key: items}, self.state["skills"], seed)

    before, shown = rank(held)
    tried = [(rank([*held[:i], new, *held[i + 1 :]]), i) for i in slots]
    (after, then), i = max(tried, key=lambda t: (t[0][0], -t[1]))
    odds = odds_text(shown, then)
    if after <= before:
      declined[new] = skill_mark(self.state)
      return None, odds
    out, held[i] = held[i], new
    declined.pop(new, None)
    declined[out] = skill_mark(self.state)
    return out, odds

  def learn_tactic(self, town: str) -> None:
    """町の指南所で戦法を覚え、護摩堂で禁呪を授かる（糶 1 回ぶんごとに 1 回。お金は使わない。#574・#578）。町で覚えられるのは、その町の大物の戦法と、
    その町に依頼を貼る主の禁呪。その大物・主の型の物の怪を tactics.kills（大物 40・主 60）体倒していれば覚える
    （その大物・主を討っていなくてもよい。#659）。2 つ覚えられれば、目標の戦法（goals。#776）、同じなら season.json の並びで先のもの。
    目標でないものも覚える。枠（tactics.size。戦法 4・禁呪 2。#703）に空きがあれば覚える。埋まっていれば、加護と同じく
    1 つずつ入れ替えた自分を物差し（swap_measure。目標かどうかは見ない）で比べ、いちばん高くなる 1 つと入れ替える。
    どれと替えても上がらなければ覚えず、特性・戦法/禁呪・加護が変わるまでは試さない。入れ替えて外したものも同じ。"""
    state = self.state
    if self.tactic_learned:
      return
    kills = type_kills(self.world, state)
    aims = goals(state)
    mark = skill_mark(self.state)
    for tid, t in sorted(tactics(self.world).items(), key=lambda kv: kv[0] not in aims):
      foe = tactic_foe(self.world, tid)
      if (
        tid in state["tactics"]
        or foe["town"] != town
        or kills.get(foe["type"], 0) < tactic_need(self.world, tid)
        or state["tactic_declined"].get(tid) == mark
      ):
        continue
      self.tactic_learned = True
      label, kind = tactic_label(self.world, tid), tactic_kind(self.world, tid)
      where = f"{self.town_name(town)}の{GOMADO if label == FORBIDDEN else SHINANJO}"  # 禁呪は護摩堂で授かる（#665）
      what = f"{foe['name']}の{label}〔{t['name']}〕"
      verb = "授かった" if label == FORBIDDEN else "覚えた"
      same, size = held_tactics(self.world, state, kind), tactic_size(self.world, kind)
      if len(same) < size:
        state["tactics"].append(tid)
        self.log(f"{where}で、{what}を{verb}（{t['text']}。{len(same) + 1}/{size}）")
        return
      seed = seed_key(self.world, f"tactic-{state['id']}-{self.today.isoformat()}")
      slots = [i for i, x in enumerate(state["tactics"]) if x in same]
      out, odds = self.swap_in(tid, "tactics", slots, state["tactic_declined"], seed)
      if out:
        self.log(f"{where}で、{what}を{verb}。〔{tactics(self.world)[out]['name']}〕と入れ替えた{odds}")
      else:
        can, nope = ("授かれた", "授からなかった") if label == FORBIDDEN else ("覚えられた", "覚えなかった")
        self.log(f"{where}で{what}を{can}が、どれと替えても強くならないので、{nope}{odds}")
      return

  def learn_blessing(self, town: str) -> None:
    """加護を覚える（糶 1 回ぶんごとに 1 つまで。お金は使わない。#660）。その地方・海域の物の怪を blessings.kills 体
    倒していて、その加護の祠のある町（blessings.shrines。#665）に着いたとき。2 つ覚えられれば season.json の並びで先のもの。
    枠（blessings.size）に空きがあれば覚える。埋まっていれば、1 つずつ入れ替えた自分を物差し（swap_measure。#776）で
    比べ、いちばん高くなる 1 つと入れ替える。どれと替えても上がらなければ覚えず、
    特性・戦法/禁呪・加護が変わるまでは試さない。入れ替えて外した加護も、同じく変わるまでは試さない（調練の揺れで行ったり来たりしないため）。"""
    state = self.state
    if self.blessed:
      return
    held, size, need = state["blessings"], blessing_size(self.world), blessing_cfg(self.world)["kills"]
    kills = region_kills(self.world, state)
    mark = skill_mark(self.state)
    for bid in blessings(self.world):
      if (
        bid in held
        or blessing_shrine(self.world, bid) != town
        or kills.get(bid, 0) < need
        or state["blessing_declined"].get(bid) == mark
      ):
        continue
      self.blessed = True
      head = f"{self.town_name(town)}で、{blessing_text(self.world, state, bid)}を受けた"
      if len(held) < size:
        held.append(bid)
        self.log(f"{head}（{len(held)}/{size}）")
        return
      seed = seed_key(self.world, f"bless-{state['id']}-{self.today.isoformat()}")
      out, odds = self.swap_in(bid, "blessings", list(range(len(held))), state["blessing_declined"], seed)
      if out:
        self.log(f"{head}。{blessing_name(self.world, out)}と入れ替えた{odds}")
      else:
        name = blessing_name(self.world, bid)
        self.log(f"{self.town_name(town)}で{name}を受けられたが、どれと替えても強くならないので、受けなかった{odds}")
      return

  # 町 --------------------------------------------------------------------------------
  def visit_town(self, town: str) -> None:
    """町に着いた: 依頼の報告・丸薬を買う・道場・指南所と護摩堂・祠（町に着いただけでは生命は戻らない）。"""
    state = self.state
    state["home_town"] = town
    self.mark_stay(town)
    quest = state["quest"]
    if quest and quest["type"] in (*CARRY_TYPES, "patrol") and quest["place"] == town:
      quest["progress"] = quest["count"]
    if quest and quest["report"] == town and quest["progress"] >= quest["count"]:
      self.report(quest)
    self.buy_potions(town)
    self.learn_skill(town)
    self.learn_tactic(town)
    self.learn_blessing(town)

  def settle(self, quest: dict, status: str) -> bool:
    """高札の依頼を、達成（done。次の張り出しで入れ替わる）か失敗（failed。次の糶の前に受付中に戻る）にする。
    大物・主は、挑むのは 1 回だけなので、失敗でも done にして、受付中に戻さない（#842）。
    変えたら True（大物・主は、組のうち最初に報告した 1 人だけが変える。失敗は、組の最後の 1 人が抜けたとき）。"""
    entry = guild_entry(self.guild, quest)
    hid = self.state["id"]
    if not (entry and entry["status"] == "held" and hid in holders_of(entry)):
      return False
    if (
      status == "failed" and len(holders_of(entry)) > 1
    ):  # 組の 1 人が抜けた: 残りが続ける（最後の 1 人が抜けたら失敗。#606）
      entry["holder"] = [h for h in holders_of(entry) if h != hid]
      return False
    entry["status"] = "done" if quest["type"] in PARTY_TYPES else status
    return True

  def report(self, quest: dict) -> None:
    """依頼を終えて町に帰った。討伐と大物・主は、倒した時点で達成にしてある（credit。#606・#732）ので、片づけるだけ。
    まだなら（配達・護衛。#606・#732 より前に倒して帰り道にいた依頼も）、ここで達成にする。"""
    self.reported = True
    if not quest.get("credited"):
      self.credit(quest)
    self.state["quest"] = None

  def credit(self, quest: dict) -> None:
    """依頼を達成にする: 高札を達成にし、お金を受け取り、記録を付ける。討伐と大物・主は倒した時点
    （#606・#732）、配達・護衛は届け先の町に着いたとき。大物・主なら、討った記録も付ける（credit_foe）。"""
    quest["credited"] = True
    settled = self.settle(quest, "done")
    gold, record = quest["reward"]["gold"], self.state["record"]
    self.add_gold(gold)
    record["quests_done"] += 1
    if key := DONE_RECORDS.get(quest["type"]):
      record[key] += 1
    self.log(f"依頼達成！{quest_text(self.world, quest)}（+{gold}文）")
    if quest["type"] in PARTY_TYPES:
      self.credit_foe(quest, settled)

  def credit_foe(self, quest: dict, settled: bool) -> None:
    """大物・主を討った記録を付ける。はじめて討った相手なら、その型の要の能力が上がる（#703。前は戦法/禁呪の枠が開いた）。
    大物を討つと、その地方の討たれた大物の数（主が目覚める数）が 1 つ増える（settled: 高札を達成に変えた人だけが数える。
    前の形式の組なら、最初の 1 人）。"""
    foe, slain = foe_of(self.world, quest), self.state["slain"]
    if settled and quest["type"] == "elite" and foe["area"]:
      area = self.guild.setdefault("areas", {}).setdefault(foe["area"], {})
      area["elites"] = area.get("elites", 0) + 1
    if foe["id"] not in slain:
      up = self.world["season"]["tactics"]["first_kill"][quest["type"]]
      keys = "・".join(B.STAT_NAMES[k] for k in W.key_stats(self.world["season"], foe["type"]))
      self.log(f"はじめて{foe['name']}を討ち、{keys}が +{up} 上がった")
    slain[foe["id"]] = slain.get(foe["id"], 0) + 1

  def mark_stay(self, town: str) -> None:
    """町にいる長さ（張り出しの回）を数え始める（別の町に着いたときだけ。同じ町に戻っても数え直さない）。"""
    stay = self.state.get("stay")
    try:
      ok = isinstance(stay, dict) and stay.get("town") == town and bool(date.fromisoformat(stay["since"]))
    except (KeyError, TypeError, ValueError):  # 着いた日が壊れていたら、今の張り出しの回から数え直す
      ok = False
    if not ok:
      self.state["stay"] = {
        "town": town,
        "since": self.today.isoformat(),
        "since_tick": tick(self.world, self.today, self.period),
      }

  def take_quest(self, town: str) -> None:
    self.mark_stay(town)
    places = self.world["places"]
    if stay_over(self.world, self.state, self.today, self.period):  # 居ついたので、依頼を受けずに旅に出る
      ready = ready_towns(self.world, self.state)
      away = bool(ready) and town not in ready  # 新しいスキルを覚えに、ほかの町へ
      if self.reported and not away:  # この糶の回に依頼から帰ってきたばかり: 残りの行動をして、旅は次の糶の回
        self.state["taken"].append(f"{self.today.isoformat()}-back")
        return
      quest = patrol(self.world, self.state, self.rng)
      self.state["taken"].append(f"{self.today.isoformat()}-patrol")
      if away:
        goal = min(ready, key=lambda t: self.world["dist"][town][t])
        why = f"{places[goal]['name']}で新しいスキルを覚えるため"
      else:
        why = f"{places[town]['name']}に長くいたので"
      self.log(f"{why}、{places[quest['place']]['name']}へ旅に出る")
      self.state["quest"] = quest
      return
    refresh_guild(self.world, self.guild, self.today, [town], self.period)
    board_, auction, name = self.guild["towns"].get(town, []), self.guild.get("auction"), places[town]["name"]
    this = (self.today.isoformat(), self.state["slots"])
    if auction is not None and (auction.get("date"), auction.get("slot")) != this:
      auction = None  # この行動の前の糶の結果ではない（その糶ができなかった）: 早い者勝ち（#611・#612）
    if auction is None:  # 糶をしないとき（もののふを 1 人ずつ動かすテストなど）は、早い者勝ち
      entry = pick_quest(self.world, self.state, board_, self.rng, self.state["taken"])
    else:  # 依頼は糶で決まる（#426。糶の回ごと。#611）
      hid = self.state["id"]
      if hid not in auction["bidders"]:  # 糶に出ていない（糶の回の途中で帰ってきた、など）: 次の糶まで受けない
        self.state["taken"].append(f"{self.today.isoformat()}-wait")
        self.log(f"{name}の口入れ屋の糶はもう終わっていた。次の糶を待つ")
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
    else:  # 受けられる依頼がない（ほかのもののふに取られた）ので、旅に出る
      to = auction.get("trips", {}).get(self.state["id"]) if auction else None
      quest = patrol(self.world, self.state, self.rng, to)
      self.state["taken"].append(f"{self.today.isoformat()}-patrol")  # 旅もこの行動で受けた 1 回に数える
      self.log(f"{name}の口入れ屋には受けられる依頼がない。{places[quest['place']]['name']}へ旅に出る")
    self.state["quest"] = quest

  def join_party(self, entry: dict, party: dict, town: str) -> None:
    """糶で組になった大物・主の依頼を受ける。戦いは「戦い」の行動のときに決める（party_fights。#606）。"""
    hid = self.state["id"]
    # 組のうち最初に受けた 1 人が、高札を受注中にする（ほかの人が先に戦い終え、高札が片づいていることもある）
    if entry["status"] == "open":
      entry.update(status="held", holder=list(party["members"]))
    quest = copy.deepcopy({k: v for k, v in entry.items() if k not in (*GUILD_FIELDS, "woke", "woke_tick")})
    quest.update(
      members=list(party["members"]),
      allies=[party["names"][h] for h in party["members"] if h != hid],
      steps=party_steps(self.world, entry["type"], foe_of(self.world, entry)),
    )
    self.state["taken"].append(quest["id"])
    self.state["quest"] = quest
    self.log(f"{self.world['places'][town]['name']}の口入れ屋で依頼を受けた: {quest_text(self.world, quest)}")

  def party_step(self, quest: dict) -> bool:
    """大物・主の依頼を 1 行動ぶん進める（行き → 戦い）。行きは 1 行動ごとに道の出来事が起きる（大物は町から出る道、
    主は霊場への山道。#606）。戦いが終われば、勝っても負けても、その行動で町に戻る（#842）。戦いは、その行動の前に
    party_fights が組の今の生命で決めた結果のとおり（決まっていなければ、ひとりで挑む）。力尽きたら False（依頼は失敗。行きなら組から抜ける）。負けても倒れなかった（時間切れで逃げられたときも）なら、
    依頼は失敗で、生命はそのまま。"""
    foe, places = foe_of(self.world, quest), self.world["places"]
    where = places[foe["dungeon"]]["name"] if quest["type"] == "boss" else f"{places[quest['town']]['name']}の近く"
    road = party_road_info(self.world, quest)
    phase = quest["steps"][0]
    if phase[0] == "go":
      if not quest.get("away"):
        self.log(f"{with_text(quest['allies'])}、{foe['name']}の待つ{where}へ向かった")
      else:
        self.log(f"{where}への道を進んだ")
      if road and not self.road_event(*road):
        return False
      quest["away"] = quest.get("away", 0) + 1
    elif phase[0] == "fight":
      if not isinstance(quest.get("battle"), dict):  # 組の戦いが決まっていない（1 人ずつ進めたときなど）: ひとりで挑む
        quest["battle"] = party_fights_of(self.world, quest, [self.state], self.today)[self.state["id"]]
      battle, hero = quest["battle"], self.hero
      allies = battle.get("allies", quest["allies"])  # 前の形式は、組の全員で戦った
      max_hp = self.stats["max_hp"]
      if battle["win"]:
        hero["hp"] = max(1, min(max_hp, battle["hp"]))
        together = f"{'・'.join(allies)}と力を合わせ、" if allies else "ひとりで"
        self.log(f"{together}{foe['name']}を討ち取った！（{battle['time']:.0f}秒。生命 {hero['hp']}/{max_hp}）")
        quest["progress"] = quest["count"]
        if not quest.get("credited"):  # 段取りが壊れて戦いの段が 2 度来ても、二重に受け取らない
          self.credit(quest)
      elif battle["hp"] <= 0:
        self.log(f"{with_text(allies)}{foe['name']}に挑んだが、敗れた")
        return False
      else:
        hero["hp"] = min(max_hp, battle["hp"])
        what = "決着がつかず、逃げられた" if battle["timeout"] else "敗れ、生きて退いた"
        self.log(f"{with_text(allies)}{foe['name']}に挑んだが、{what}（生命 {hero['hp']}/{max_hp}）")
        self.fail_quest(f"{foe['name']}を討てなかった")
    phase[1] -= 1
    if phase[1] <= 0:
      quest["steps"].pop(0)
    if phase[0] != "go":  # 戦いが終わった。前の形式（#842 より前）の帰り道の段取りは、残っていても歩かない
      quest["steps"] = []
    if not quest["steps"]:
      quest["away"] = 0
      self.log(f"{places[quest['town']]['name']}に戻った")
      self.visit_town(quest["town"])
    return True

  def fail_quest(self, why: str) -> None:
    """依頼を失敗にする。"""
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

  def road_table(self) -> dict:
    """道の出来事の割合（season.json の road_events。#761）: 討伐・大物・主（hunt）、配達、護衛、それ以外の移動と散策（travel）。"""
    kind = (self.state["quest"] or {}).get("type")
    name = "hunt" if kind in ("hunt", *PARTY_TYPES) else kind if kind in CARRY_TYPES else "travel"
    return self.cfg["road_events"][name]

  def road_event(self, a: str, b: str) -> bool:
    """道を 1 行動進んだ（町の周りを散策した）ときの出来事。力尽きたら False。"""
    info, table = road_info(self.world, a, b), self.road_table()
    kind = self.rng.choices(list(table), list(table.values()))[0]
    if kind != "nothing" and info["monsters"]:
      mids, weights = zip(*info["monsters"], strict=True)
      monster = self.world["monsters"][self.rng.choices(mids, weights)[0]]
      return self.urgent(monster) if kind == "urgent" else self.battle(monster, self.danger_power())
    texts = [t for k in info["terrain"] for t in self.cfg.get("terrain_scenery", {}).get(k, [])]
    self.log(self.rng.choice(texts or self.cfg["scenery"]))
    return True

  def beat(self, monster: dict, count: int) -> int | None:
    """同じ物の怪 count 体と、1 体ずつ続けて戦う。倒した数を返す（逃げられた物の怪は数えない）。力尽きたら None。
    逃げられ続けても止まるように、戦うのは count の 3 倍まで。"""
    record = self.state["record"]
    start = record["kills"]
    for _ in range(count * 3):
      if record["kills"] - start >= count:
        break
      if not self.battle(monster):
        return None
    return record["kills"] - start

  def urgent(self, monster: dict) -> bool:
    """緊急依頼（#761）: 移動中に頼まれた討伐を、その場で果たす（移動なし。行動はこの 1 回だけ）。力尽きたら False。
    討つ数は season.json の urgent の count から均等に選び、報酬は同じ数の討伐の依頼の reward_rate 倍。
    生命が prep.hunt_below を下回っていれば見送る。達成・失敗は、討伐の依頼と同じく記録に数える。"""
    cfg, base, record = self.cfg["urgent"], self.world["quest_reward"], self.state["record"]
    count = self.rng.randint(*cfg["count"])
    name = f"{monster['name']} {count} 体の討伐"
    if worn(self.world, self.state):
      self.log(f"緊急依頼を見送った（傷が深い）: {name}")
      return True
    self.log(f"緊急依頼を受けた: {name}")
    beaten = self.beat(monster, count)
    if beaten is None or beaten < count:
      record["quests_failed"] += 1
      self.log(f"緊急依頼失敗（{'力尽きた' if beaten is None else '物の怪に逃げられた'}）: {name}")
      return beaten is not None
    gold = W.half_up((base["action"] * HUNT_PAY + base["kill"] * count) * cfg["reward_rate"])
    self.add_gold(gold)
    record["quests_done"] += 1
    record["hunts_done"] += 1
    self.log(f"緊急依頼達成！{name}（+{gold}文）")
    return True

  def fall(self) -> None:
    state, hero = self.state, self.hero
    state["record"]["deaths"] += 1
    state.update(place=state["home_town"], road=None)
    town = self.world["places"][state["home_town"]]["name"]
    self.log(f"力尽きた… {town}で目を覚ました")
    self.fail_quest("力尽きた")
    hero["hp"] = 1  # 生命 1 で目を覚ます（旅籠か野宿で戻す。#558）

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
    """討伐の依頼を 1 行動ぶん進める（行きは道の出来事。終われば、その行動で町に戻る。#842）。討伐は 1 行動で、残りの目的の物の怪と
    1 体ずつ連戦する（生命は減ったまま次の物の怪へ。逃げられた物の怪は数えない。途中で力尽きても倒した分のお金は残る）。"""
    if not quest.get("steps"):  # 段取りが壊れている（読み込みで捨てるので、ふつうは起きない）。止まらずに失敗にする
      self.fail_quest("段取りが壊れていた")
      return True
    phase = quest["steps"][0]
    if phase[0] == "hunt":
      monster = self.world["monsters"][quest["monster"]]
      left = quest["count"] - quest["progress"]
      if left > 1:
        self.log(f"{monster['name']}が{left}体現れた")
      beaten = self.beat(monster, left)
      if beaten is None:
        return False
      quest["progress"] += beaten
      if quest["progress"] >= quest["count"]:
        self.log(f"討伐の目標を果たした（{quest['count']}体）")
        self.credit(quest)
      else:  # 逃げられ続けた: 倒した数のまま、残りはあきらめて帰る（達成にはならない）
        self.log("物の怪に逃げられ続け、討伐をあきらめた")
        quest["giveup"] = True
        quest["progress"] = quest["count"]
      phase[1] = 1
    elif phase[0] == "go":
      if not self.road_event(quest["report"], quest["place"]):
        return False
      quest["away"] += 1
    phase[1] -= 1
    if phase[1] <= 0:
      quest["steps"].pop(0)
    if phase[0] != "go":  # 討伐が終わった。前の形式（#842 より前）の帰り道の段取りは、残っていても歩かない
      quest["steps"] = []
    if not quest["steps"]:  # 町に帰ってきた
      quest["away"] = 0
      self.log(f"{self.world['places'][quest['report']]['name']}に戻った")
      if quest.get("giveup"):
        self.fail_quest("物の怪に逃げられた")
      self.visit_town(quest["report"])
    return True

  def stroll(self, town: str) -> bool:
    """この行動ではもう依頼を受けた（旅に出た・糶を待つなど）ので、町の周りを散策する（道の出来事だけが起きる。町からは動かない）。"""
    if not self.strolled:
      self.strolled = True
      self.log(f"{self.world['places'][town]['name']}の周りを散策した")
    return self.road_event(town, self.rng.choice(self.world["neighbors"][town]))

  def wants_inn(self) -> bool:
    """生命が最大生命の prep.inn_below を下回っているか（休む。旅籠代がなければ野宿。糶に出るかも同じ式。#653）。"""
    return wants_inn(self.world, self.state)

  def rest_at_inn(self, town: str) -> bool:
    """1 行動休む。お金で旅籠代が払えれば旅籠で生命が全回復する。
    払えなければ野宿で、最大生命の rest_heal_rate だけ回復する（#558）。"""
    max_hp, cost = self.stats["max_hp"], self.cfg["inn"]["price"]
    if self.gold >= cost:
      self.add_gold(-cost)
      self.hero["hp"] = max_hp
      self.log(f"{self.town_name(town)}の旅籠で休んだ（-{cost}文、{self.life_text()}）")
      return True
    self.hero["hp"] = min(max_hp, self.hero["hp"] + int(max_hp * self.cfg["rest_heal_rate"]))
    self.log(f"{self.town_name(town)}の外れで野宿した（{self.life_text()}）")
    return True

  def act(self) -> bool:
    """1 行動。力尽きたら False。依頼は行動の前の糶で決まり、受けるのに行動回数は使わない（#612）。"""
    state = self.state
    for _ in range(5):  # 町での受注・報告は行動回数を使わない
      if state["road"]:  # 道の途中は、生命が減っても引き返さずに進む
        return self.step(state["road"])
      place, quest = state["place"], state["quest"]
      if quest is None:
        if self.wants_inn():  # 依頼を持っていないときだけ、旅籠で休む
          return self.rest_at_inn(place)
        if state["taken"]:  # この行動で、もう依頼を受けた（旅に出た・糶を待つなど）
          return self.stroll(place)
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
      if quest["type"] in CARRY_TYPES and self.wants_inn():  # 配達・護衛の途中の町では、休んでから進む（#761）
        return self.rest_at_inn(place)
      return self.move_toward(quest["place"])
    return True


def advance(
  world: dict,
  state: dict,
  today: date,
  actions: int | None = None,
  guild: dict | None = None,
  upto: int | None = None,
) -> bool:
  """today の行動を、その日の upto 回目まで進める（upto を省くと、その日の終わりまで。#611）。
  actions はその日の行動回数（省くと season.json の actions_per_day。試すとき用）。
  1 行動ごとに乱数の種を変えるので、2 時間ごとに 1 行動ずつ進めても、まとめて進めても同じになる。
  糶 1 回ぶん（actions_per_auction 回）の始めに、依頼を受けた・道場で学んだなどの目印を消す。
  進めることがなければ（今日の upto 回目まで済んでいる・もっと後の日まで進んでいる）何もせず False。"""
  total = world["season"]["actions_per_day"] if actions is None else actions
  upto = total if upto is None else min(upto, total)
  iso = today.isoformat()
  if state["last_date"] and (iso < state["last_date"] or (iso == state["last_date"] and state["slots"] >= upto)):
    return False
  new_day = state["last_date"] != iso
  if new_day:
    state.update(day=state["day"] + 1, last_date=iso, slots=0)
    state["last"] = {"date": iso, "actions": 0, "events": list(state.pop("inbox", None) or [])}
    state["journal"] = ([{"date": iso, "actions": 0, "text": ""}] + state["journal"])[:JOURNAL_DAYS]
  elif (
    not isinstance(state.get("last"), dict) or state["last"].get("date") != iso
  ):  # その日の記録がない（壊れた状態など）
    state["last"] = {"date": iso, "actions": state["slots"], "events": []}
  day = Day(world, state, today, random.Random(seed_key(world, f"{iso}-{state['id']}")), guild)
  day.events = state["last"]["events"]
  if new_day and state["day"] == 1 and not state["road"]:
    day.visit_town(state["place"])  # 旅立ちの日は最初の町で支度する
  period = auction_period(world)
  for slot in range(state["slots"], upto):
    # 張り出しの回の高札にする（済んでいれば何もしない。前の回の達成は、ここで入れ替わる）
    if guild is not None:
      refresh_guild(world, guild, today, None, slot // period)
    state["taken"] = []  # 依頼は行動ごとに受けられる（#612）
    if slot % period == 0:  # 張り出しの回の始め: 道場で学ぶのは、この回にもう 1 回できる
      state["turn"] = {}
    day.rng = random.Random(seed_key(world, f"{iso}-{state['id']}-{slot}"))
    if not day.act():
      day.fall()
    state["slots"] = slot + 1
  state["last"]["actions"] = state["slots"]
  if state["journal"] and state["journal"][0].get("date") == iso:
    state["journal"][0].update(actions=state["slots"], text=" / ".join(day.events))
  return True


# ---- 総当たりの番付 -------------------------------------------------------------------
def duel(world: dict, a: dict, b: dict, rng: random.Random) -> tuple[int, int]:
  """もののふ a と b（状態）が、combat.duel_bouts 回戦う（どちらも生命は満タンから。2 回以上なら、先に動く側を交互に入れ替える）。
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


def add_journal_line(state: dict, d: date, text: str) -> None:
  """日付 d の日誌（last と、journal の先頭）の最後に 1 行足す（その日に進めていなければ足さない）。"""
  last = state.get("last") or {}
  if last.get("date") == d.isoformat():
    last["events"] = [*last.get("events", []), text]
    if state.get("journal") and state["journal"][0].get("date") == d.isoformat():
      state["journal"][0]["text"] = " / ".join(last["events"])


def duel_ranking(world: dict, states: list[dict], d: date) -> list[dict]:
  """日付 d の総当たりの番付。全員がほかの全員と duel で戦い、勝ち数の多い順に並べる（同じ勝ち数は同じ順位）。
  各もののふの状態の duel と、今のシーズンの成績の勝敗（duel_wins・duel_losses。#597）を書き換え
  （同じ日をもう一度すると、前の結果を引いてから足すので、二重にならない）、
  その日の日誌の最後に順位を足す。番付の表（順位の順）を返す。"""
  if len(states) < 2:
    return []
  rng = random.Random(seed_key(world, f"duel-{d.isoformat()}"))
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
    old = s.get("duel")
    if isinstance(old, dict) and old.get("date") == d.isoformat():  # 同じ日をもう一度: 前の結果を引く
      s["record"]["duel_wins"] = max(0, s["record"]["duel_wins"] - old.get("wins", 0))
      s["record"]["duel_losses"] = max(0, s["record"]["duel_losses"] - old.get("losses", 0))
    s["record"]["duel_wins"] += row["wins"]
    s["record"]["duel_losses"] += row["losses"]
    s["duel"] = {
      "date": d.isoformat(),
      "rank": row["rank"],
      "wins": row["wins"],
      "losses": row["losses"],
      "of": len(rows),
    }
    add_journal_line(s, d, f"総当たりの番付: {row['rank']} 位（{row['wins']} 勝 {row['losses']} 敗）")
  return rows
