"""RPG の 1 日分の進行（もののふの状態・口入れ屋の依頼・戦い・道場のスキル・総当たりの番付）。

もののふは毎日、決まった回数だけ行動する。場所は町だけで、町と町は陸路・航路でつながっている。
町の口入れ屋で依頼を受け、討伐なら依頼の道を行き来して物の怪を倒し、配達なら届け先の町へ向かう。
道を 1 行動進むごとに、道の地形に合った物の怪に出会ったり、宝箱を見つけたりする（乱数）。
戦いは一騎打ちのリアルタイム戦闘（battle.py）。HP は戦いのあとも持ち越し、旅籠と丸薬で戻す。

もののふの強さは 8 つの能力（合計 400 をランダムに配る）と、4 つの枠（武器・頭・胴・御守）に付けたスキルで決まる。
レベルはない。物の怪を倒し、依頼をこなしてお金を貯め、町の道場でスキルを学ぶ（中身はランダム）。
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
  "elites_won",  # 討った大物（何人かで討っても、1 人 1 体と数える）
  "bosses_won",  # 討った主
)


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


def slots(world: dict) -> dict[str, str]:
  """スキルの枠（{枠の ID: 名前}。武器・頭・胴・御守）。"""
  return world["season"]["skills"]["slots"]


def skill_ok(skill) -> bool:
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


def skill_text(skill: dict) -> str:
  """スキルの表示（例:「武力 +10」「見切 +15%」）。"""
  unit = "%" if skill["kind"] == "rate" else ""
  return f"{B.STAT_NAMES[skill['stat']]} +{skill['value']}{unit}"


def stats(world: dict, state: dict) -> dict:
  """戦うときの能力: もとの能力 ＋ スキル（小数のまま）と、最大 HP。状態には書かず、その場で作る。"""
  out = {k: float(v) for k, v in state["stats"].items()}
  for skill in state["skills"].values():
    if skill:
      out[skill["stat"]] += skill_gain(state, skill)
  out["max_hp"] = B.max_hp(out, coef(world))
  return out


SWAP_TRIALS = 100  # スキルを付け替えるか決めるとき、調練の型 1 つと戦う回数


def type_power(world: dict, state: dict, skills: dict, seed: str, n: int = SWAP_TRIALS) -> float:
  """スキル skills を付けたもののふが、調練の型（season.json の types。型どおりの配分）と n 回ずつ一騎打ちをして、
  勝つ割合を型どうし平均したもの。HP 満タンから、先に動く側は交互。乱数は seed と型で決まる（比べる 2 つを同じ乱数で戦わせる）。"""
  c, types = coef(world), world["season"]["types"]
  me, ranged = stats(world, {**state, "skills": skills}), is_ranged(world, state)
  wins = 0
  for tid, t in types.items():
    rng = random.Random(f"{seed}-{tid}")
    for i in range(n):
      fa, fb = B.fighter(me, ranged, None, c), B.fighter(t["stats"], None, None, c)
      if i % 2 == 0:
        wins += B.fight(fa, fb, rng, c)["winner"] == 0
      else:
        wins += B.fight(fb, fa, rng, c)["winner"] == 1
  return wins / (n * len(types))


def coef(world: dict) -> dict:
  """戦いの係数（season.json の combat.coef）。"""
  return world["season"]["combat"]["coef"]


def dojo_of(world: dict, town: str) -> tuple[str, str]:
  """町の道場で学べるスキルの (枠, 能力)。能力は町の地方ごと、枠は町ごと（season.json の dojo）。"""
  dojo = world["season"]["dojo"]
  return dojo["slots"][town], dojo["stats"][world["places"][town]["area"]]


def title_pool(world: dict, stats: dict) -> list[str]:
  """もとの能力 stats に合う二つ名の候補（season.json の titles）。次の順で決める。
  1. 突出型: いちばん高い能力が top_min 以上なら、その能力の上位の名（top）
  2. 射手: もとの弓術が射手の線（ranged_line）以上なら、弓術の名（stat.bow）
  3. 平らな型: いちばん高い能力が flat_max 以下なら、平らな型の名（flat）
  4. それ以外は、いちばん高い能力の名（stat。同じ値なら能力の順で先のもの）"""
  titles = world["season"]["titles"]
  best = max(B.STATS, key=lambda k: stats[k])  # 同じ値なら能力の順で先のもの
  if stats[best] >= titles["top_min"]:
    return titles["top"][best]
  if B.is_ranged(stats, coef(world)):
    return titles["stat"]["bow"]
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


def is_ranged(world: dict, state: dict) -> bool:
  """射手か（もとの弓術が ranged_line 以上。スキルで上がっても変わらない）。"""
  return B.is_ranged(state["stats"], coef(world))


# ---- 状態 -----------------------------------------------------------------------------
def new_record() -> dict:
  """これまでの数（倒した物の怪・依頼の達成と失敗・討伐と配達ごとの達成・力尽きた回数・学んだスキル）。"""
  return dict.fromkeys(RECORD_KEYS, 0)


def start_town(world: dict, hero_id: str) -> str:
  """最初の町（もののふごとに、map.json の starts からランダムに決める）。"""
  return random.Random(f"start-{hero_id}").choice(world["starts"])


def new_state(world: dict, hero_id: str = "h1", name: str = "もののふ") -> dict:
  town = start_town(world, hero_id)
  h = world["season"]["hero"]
  state = {
    "id": hero_id,
    "name": name,
    "stats": random_stats(world, hero_id),
    "skills": dict.fromkeys(slots(world)),  # 枠ごとのスキル（{"stat", "kind", "value"} か None）
    "day": 0,
    "last_date": None,
    "hero": {"hp": 0, "gold": h["gold"], "potions": h["potions"]},
    "place": town,
    "home_town": town,
    "road": None,
    "quest": None,
    "taken": [],
    "stay": None,  # 今の町に着いた日 {"town": 町, "since": 日付}（同じ町に stay_days_max 日いたら旅に出る）
    "record": new_record(),
    "slain": {},  # 倒した物の怪・討った大物・主 {ID: 回数}（物の怪は #556 から数える）
    "duel": None,  # 最後の総当たりの番付 {"date", "rank", "wins", "losses", "of"}
    "best_rank": None,
    "last": None,
    "journal": [],
  }
  state["hero"]["hp"] = stats(world, state)["max_hp"]
  return state


def load_state(world: dict, path: Path, hero_id: str = "h1", name: str = "もののふ") -> dict:
  """状態を読む。足りない項目は補い、world/ から消えた場所・依頼の参照は安全な値に戻す。
  前の形式（レベル・武具・シーズンのあった状態）なら、名前・居場所・お金・丸薬・日誌だけを引き継いで作り直す。"""
  try:
    loaded = json.loads(path.read_text(encoding="utf-8"))
  except FileNotFoundError:
    return new_state(world, hero_id, name)
  except json.JSONDecodeError as e:
    raise SystemExit(f"{path} が JSON として読めません（マージ衝突などを確認してください）: {e}") from e
  if not isinstance(loaded, dict):
    return new_state(world, hero_id, name)
  if not stats_ok(world, loaded.get("stats")):  # 前の形式（レベル制）
    return migrate(world, loaded, hero_id, name)
  if max(loaded["stats"].values()) > world["season"]["hero"]["stat_max"]:  # 上限を入れる前に配った能力
    loaded["stats"] = random_stats(world, loaded.get("id", hero_id))
    inbox = loaded.get("inbox") if isinstance(loaded.get("inbox"), list) else []
    loaded["inbox"] = [*inbox, f"能力の上限が {world['season']['hero']['stat_max']} になり、生まれ持った力を配り直した"]
  state = {**new_state(world, hero_id, name), **loaded}
  state["hero"] = {**new_state(world, hero_id, name)["hero"], **state["hero"]}
  skills = state.get("skills") if isinstance(state.get("skills"), dict) else {}
  state["skills"] = {slot: (skills.get(slot) if skill_ok(skills.get(slot)) else None) for slot in slots(world)}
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
  road = state["road"]
  if road and (road.get("to") not in places or (state["place"], road["to"]) not in world["roads"]):
    state["road"] = None
  quest = state["quest"]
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


def migrate(world: dict, old: dict, hero_id: str, name: str) -> dict:
  """前の形式（レベル・武具・シーズン）の状態から、新しい状態を作る。能力はランダムに配り直し、HP は満タンにする。
  引き継ぐのは、名前・居場所（開放した町なら）・お金・丸薬・日にち・日誌。依頼・武具・レベル・シーズンの記録は引き継がない。"""
  state = new_state(world, old.get("id", hero_id), old.get("name", name))
  hero = old.get("hero") if isinstance(old.get("hero"), dict) else {}
  for key in ("gold", "potions"):
    if type(hero.get(key)) is int and hero[key] >= 0:
      state["hero"][key] = hero[key]
  state["hero"]["potions"] = min(state["hero"]["potions"], world["season"]["potion"]["keep"])
  if old.get("place") in world["towns"] and not old.get("road"):
    state["place"] = old["place"]
  if old.get("home_town") in world["towns"]:
    state["home_town"] = old["home_town"]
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
  枠ごとにレアリティ（★〜）を重みで選び、その町の依頼から選ぶ。その町に当たったレアリティの依頼がなければ
  1 つ下に落とす。町の依頼は高札に 1 度に 1 つだけ出て（exclude は高札に残っている町の依頼の ID）、
  足りない枠には共通の依頼（templates）が入る。"""
  ranks = world["quest_ranks"]
  rng = random.Random(f"board-{d.isoformat()}-{town}")
  own = [q for q in world["town_quests"].get(town, []) if q["id"] not in (exclude or set())]
  quests = []
  for i in range(n):
    rank = rng.choices(range(1, len(ranks) + 1), [r["weight"] for r in ranks])[0]
    while True:
      mine = [q for q in own if q["rank"] == rank]
      common = [t for t in world["quests"] if rank <= computed_max(world, t)]
      if mine or common or rank == 1:
        break
      rank -= 1
    if mine and (not common or rng.random() < 0.8):  # 町の依頼を優先する
      q = rng.choice(mine)
      own.remove(q)
      quest = make_town_quest(world, q, town)
    else:
      quest = make_quest(world, rng.choices(common, [t["weight"] for t in common])[0], town, rng, rank)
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
  """高札に貼る大物・主の依頼（町の決まった枠とは別に貼る）。報酬は勝った 1 人ごと。"""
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
    "rank": len(world["quest_ranks"]),  # 高札では、いちばん珍しい依頼と並べる（珍しさの絞り込みは別の「大物・主」）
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


def finish_quest(world: dict, quest: dict, town: str) -> dict:
  """必要な行動力と、報酬（1 行動あたりのお金 × 必要な行動力 × レアリティの倍率）をつける（期限はない）。
  討伐も配達も、行動力が同じなら報酬も同じ（討伐は別に、1 体ごとの戦いのお金が入る）。"""
  base, cfg = world["quest_reward"], world["quest_ranks"][quest["rank"] - 1]
  if quest["type"] == "hunt":
    quest["steps"] = hunt_steps()
    quest["away"] = 0  # 町から何行動ぶん離れているか（地図に描く位置）
    cost = sum(n for _, n in quest["steps"])
  else:
    cost = world["dist"][town][quest["place"]]
  rate = base.get("deliver_rate", 1) if quest["type"] == "deliver" else 1
  quest.update(
    town=town,
    progress=0,
    deadline=None,
    cost=cost,
    reward={"gold": round(base["gold"] * cost * cfg["reward"] * rate)},
  )
  return quest


def make_town_quest(world: dict, q: dict, town: str) -> dict:
  """町の依頼（quests.json の towns）から、高札に出す依頼を作る。"""
  if q["type"] == "hunt":
    quest = {"type": "hunt", "place": q["to"], "report": town, "monster": q["monster"], "count": q["count"]}
  else:
    quest = {"type": "deliver", "place": q["to"], "report": q["to"], "monster": None, "count": 1}
  quest.update(template=q["id"], name=q["name"], rank=q["rank"], text=q.get("text", ""))
  return finish_quest(world, quest, town)


def hunt_rank(world: dict, count: int) -> int:
  """共通の討伐の ★ の数。倒す数を quests.json の hunt_ranks の区切りと比べる
  （[1, 3] なら 1 体は ★、3 体までは ★★、それより多いと ★★★）。物の怪の強さはどこでも同じなので、数だけで決まる。"""
  return 1 + sum(1 for limit in world["hunt_ranks"] if count > limit)


def rank_hunt(world: dict, t: dict, town: str, rank: int, rng: random.Random) -> dict | None:
  """★ が rank になる共通の討伐（町から出る道の 1 本で、その道に出る物の怪を数体）。道を均等に選び、物の怪は道の重み
  （地方と地形の割合）で選び、数は rank になるものから均等に選ぶ。作れなければ ★ を下げて、それでもなければ上げて探す。"""
  low, high = t["count"]
  top = len(world["hunt_ranks"]) + 1
  for r in [*range(rank, 0, -1), *range(rank + 1, top + 1)]:
    counts = [n for n in range(low, high + 1) if hunt_rank(world, n) == r]
    roads = [o for o in world["neighbors"][town] if world["road_info"][(town, o)]["monsters"]]
    if not counts or not roads:
      continue
    other = rng.choice(roads)
    mids, weights = zip(*world["road_info"][(town, other)]["monsters"], strict=True)
    mid = rng.choices(mids, weights)[0]
    count = rng.choice(counts)
    hs = world.get("hunts") or {}
    places = hs.get("places", {}).get(town, []) + hs.get("places", {}).get("_any", [])
    texts = hs.get("texts", [])
    name = world["monsters"][mid]["name"]
    text = ""
    if places and len(texts) >= r and texts[r - 1]:  # 町の困りごとと、★ ごとの頼み方から説明を作る
      text = rng.choice(texts[r - 1]).format(place=rng.choice(places), monster=name, count=count)
    return {
      "type": "hunt",
      "place": other,
      "report": town,
      "monster": mid,
      "count": count,
      "rank": r,
      "name": f"{name}の討伐",
      "text": text,
    }
  return None


def computed_max(world: dict, t: dict) -> int:
  """共通の依頼の、いちばん多い ★ の数（★ は計算で決める）。"""
  limits = world["hunt_ranks"] if t["type"] == "hunt" else (world.get("deliveries") or {}).get("ranks", [])
  return len(limits) + 1


def deliver_rank(world: dict, distance: int, danger: int) -> int:
  """配達の ★ の数。点数 = 距離 ×（危なさ + 1）を、quests.json の deliveries の ranks の区切りと比べる。"""
  score = distance * (danger + 1)
  return 1 + sum(1 for limit in world["deliveries"]["ranks"] if score > limit)


def rank_deliver(world: dict, town: str, rank: int, rng: random.Random) -> dict | None:
  """★ が rank になる配達（届け先は season.json の deliver_range 以内の町）。届け先を均等に選び、危なさは
  rank になるものから均等に選ぶ。荷物は、町の荷物とどの町でも使う荷物（_any）のうち、危なさに合うものから選ぶ。"""
  cfg, dist, dv = world["season"], world["dist"][town], world["deliveries"]
  towns = [p for p in world["towns"] if p != town and dist.get(p, cfg["deliver_range"] + 1) <= cfg["deliver_range"]]
  top = len(dv["ranks"]) + 1
  for r in [*range(rank, 0, -1), *range(rank + 1, top + 1)]:
    combos = [(to, d) for to in towns for d in range(len(dv["dangers"])) if deliver_rank(world, dist[to], d) == r]
    if not combos:
      continue
    to = rng.choice(sorted({c[0] for c in combos}))
    danger = rng.choice([d for t, d in combos if t == to])
    cargo = rng.choice(dv["cargo"].get(town, [[]] * len(dv["dangers"]))[danger] + dv["cargo"]["_any"][danger])
    text = rng.choice(dv["dangers"][danger]["texts"]).format(cargo=cargo, to=world["places"][to]["name"])
    quest = {"type": "deliver", "place": to, "report": to, "monster": None, "count": 1, "rank": r}
    quest.update(danger=danger, cargo=cargo, name=f"{cargo}の配達", text=text)
    return quest
  return None


def make_quest(world: dict, t: dict, town: str, rng: random.Random, rank: int | None = None) -> dict | None:
  """共通の依頼。★ は計算で決める（rank はほしい ★）。討伐は数、配達は距離と危なさで決まる。"""
  quest = (
    rank_hunt(world, t, town, rank or 1, rng) if t["type"] == "hunt" else rank_deliver(world, town, rank or 1, rng)
  )
  if not quest:
    return None
  quest["template"] = t["id"]
  return finish_quest(world, quest, town)


def patrol(world: dict, state: dict, rng: random.Random) -> dict:
  """合う依頼がないときの旅（報酬なし）。となりの町のどれかへ向かう。"""
  to = rng.choice(world["neighbors"][state["place"]])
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
  """依頼の表示。レアリティと名前があれば「★★ 砂狐の討伐（〜を 3 体討伐）」の形にする。"""
  detail = quest_detail(world, quest)
  if quest["type"] == "patrol":
    return detail
  if quest["type"] in PARTY_TYPES:
    label = world["season"]["combat"]["standards"][quest["type"]]["name"]
    return f"【{label}】 {quest.get('name', '依頼')}（{detail}）"
  rank = quest.get("rank", 1)
  marks = world["quest_ranks"]
  mark = marks[rank - 1]["mark"] if 1 <= rank <= len(marks) else ""
  return f"{mark} {quest.get('name', '依頼')}（{detail}）"


def pick_quest(board: list, state: dict, rng: random.Random, taken=()) -> dict | None:
  """高札（board）から、もののふが選ぶ、ひとりで受ける依頼（なければ None）。受付中で、その日にまだ受けていない依頼から
  均等に選ぶ。大物・主は何人かそろわないと受けられないので、朝の糶（pick_bid）でだけ選ぶ。"""
  entries = [e for e in board if e["status"] == "open" and e["id"] not in taken and e.get("type") not in PARTY_TYPES]
  return rng.choice(entries) if entries else None


def pick_bid(world: dict, board: list, state: dict, rng: random.Random, party: bool) -> dict | None:
  """朝の糶で、もののふが希望する依頼。受付中の大物・主があれば、bid_rate の割合でそれを望む（party が False なら望まない）。"""
  if party:
    foes = [e for e in board if e["status"] == "open" and e.get("type") in PARTY_TYPES]
    for e in foes:
      if rng.random() < party_cfg(world, e["type"])["bid_rate"]:
        return e
  return pick_quest(board, state, rng)


def party_battle(world: dict, foe: dict, members: list[dict], rng: random.Random) -> dict:
  """大物・主と、組の全員（状態。並びの順に動く）が HP 満タンから同時に戦う（battle.fight_party）。
  {"win", "time", "timeout", "hp": {ID: 戦いのあとの HP（整数。倒れたら 0）}}。"""
  c = coef(world)
  fighters = [B.fighter(stats(world, m), is_ranged(world, m), None, c) for m in members]
  result = B.fight_party(fighters, B.fighter(foe["stats"], foe["ranged"], None, c), rng, c)
  hp = {m["id"]: (math.ceil(f["hp"]) if f["hp"] > 0 else 0) for m, f in zip(members, fighters, strict=True)}
  return {"win": result["win"], "time": result["time"], "timeout": result["timeout"], "hp": hp}


def stay_over(world: dict, state: dict, d: date) -> bool:
  """今いる町に着いた日から stay_days_max 日たったか（着いた日を 0 日目として数える。数え始めていなければ False。#231）。"""
  stay, limit = state.get("stay"), world["season"].get("stay_days_max")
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
  （挑むときは全員 HP 満タンなので、朝の能力で決まる）。届かなければ組にならない。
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
    self.strolled = False
    self.learned = False  # 今日、道場でスキルを学んだか（1 日 1 回）
    self.reported = False  # 今日、依頼を報告したか（長くいた町から旅に出るのは、次の日の朝にする）
    self.guild = guild if guild is not None else new_guild()  # 全員で共有する高札（None なら、このもののふだけの高札）

  def log(self, text: str) -> None:
    self.events.append(text)

  @property
  def stats(self) -> dict:
    return stats(self.world, self.state)

  # 戦い ----------------------------------------------------------------------------
  def battle(self, monster: dict, power: float = 1.0) -> bool:
    """物の怪と一騎打ちをする（HP は今の HP から）。power は物の怪の能力の倍率（危ない配達・散策の強い物の怪）。
    力尽きたら False。勝てばお金が入る。時間切れで決着がつかなければ、物の怪は逃げる（お金は入らない）。"""
    s = self.stats
    me = B.fighter(s, is_ranged(self.world, self.state), self.hero["hp"], coef(self.world))
    foe = B.fighter(B.scaled(monster["stats"], power), monster["ranged"], None, coef(self.world))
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
    gold = W.half_up(monster["gold"] * power)
    self.hero["gold"] += gold
    self.state["record"]["kills"] += 1
    self.state["slain"][monster["id"]] = self.state["slain"].get(monster["id"], 0) + 1
    self.log(f"{name}を倒した（{result['time']:.0f}秒。+{gold}文）")
    self.use_potion()
    return True

  def potion_heal(self) -> None:
    """丸薬 1 個ぶん回復する（最大 HP の heal_rate。最大 HP は超えない）。"""
    max_hp = self.stats["max_hp"]
    self.hero["hp"] = min(max_hp, self.hero["hp"] + int(max_hp * self.cfg["potion"]["heal_rate"]))

  def find_potion(self) -> None:
    """宝箱の丸薬。持てる数に満たなければ持つ。持ちきれなければ、HP が減っていればその場で使い、減っていなければ捨てる。"""
    hero, max_hp = self.hero, self.stats["max_hp"]
    if hero["potions"] < self.cfg["potion"]["keep"]:
      hero["potions"] += 1
      self.log("宝箱から丸薬を見つけた")
    elif hero["hp"] < max_hp:
      self.potion_heal()
      self.log(f"宝箱から丸薬を見つけた。持ちきれないので、その場で使った（HP {hero['hp']}/{max_hp}）")
    else:
      self.log("宝箱から丸薬を見つけた。持ちきれないので捨てた")

  def use_potion(self) -> None:
    """戦いのあと、HP が最大 HP の prep.potion_below を下回っていたら、丸薬を 1 個使う。"""
    hero, max_hp = self.hero, self.stats["max_hp"]
    if hero["potions"] and 0 < hero["hp"] < max_hp * self.cfg["prep"]["potion_below"]:
      hero["potions"] -= 1
      self.potion_heal()
      self.log(f"丸薬を使った（HP {hero['hp']}/{max_hp}）")

  # 道場 ----------------------------------------------------------------------------
  def draw_skill(self, secret: bool = False, town: str | None = None) -> tuple[str, dict]:
    """学ぶスキル。(枠, スキル)。town の道場なら、能力は町の地方の能力、枠は町の枠（season.json の dojo）。
    town がなければ（大物・主の褒美）、枠と能力もランダム。種類と値はランダムで、secret なら値は秘伝の表（skills.secret）から。"""
    sk, rng = self.cfg["skills"], self.rng
    slot = rng.choice(list(sk["slots"]))
    kinds = list(sk["kinds"])
    kind = rng.choices(kinds, [sk["kinds"][k] for k in kinds])[0]
    values, weights = zip(*(sk["secret"] if secret else sk)[kind], strict=True)
    stat = rng.choice(B.STATS)
    if town is not None:
      slot, stat = dojo_of(self.world, town)
    return slot, {"stat": stat, "kind": kind, "value": rng.choices(values, weights)[0]}

  def learn_skill(self, town: str) -> None:
    """町の道場でスキルを学ぶ（1 日 1 回。行動回数は使わない）。代金（skills.price）を払っても旅籠 1 泊分が残るときだけ。
    学んだスキルは、決まった枠が空いていれば付け、埋まっていれば、今のスキルより能力が多く上がるときだけ付け替える。"""
    price = self.cfg["skills"]["price"]
    if self.learned or self.hero["gold"] < price + self.cfg["inn"]["price"]:
      return
    self.learned = True
    self.hero["gold"] -= price
    self.state["record"]["skills_learned"] += 1
    slot, skill = self.draw_skill(town=town)
    self.attach_skill(
      slot, skill, f"{self.world['places'][town]['name']}の道場で〔{skill_text(skill)}〕を学んだ（-{price}文）"
    )

  def attach_skill(self, slot: str, skill: dict, head: str) -> None:
    """学んだスキルを枠に付ける。空いていれば付ける。埋まっていて、能力が同じなら、多く上がるほう（skill_gain）。
    能力が違えば、今のスキルの自分と付け替えた自分を調練の型と戦わせて（type_power）、勝つ割合が高いほう
    （同じなら、多く上がるほう）。head は日誌の書き出し。"""
    slot_name = slots(self.world)[slot]
    skills = self.state["skills"]
    now = skills.get(slot)
    if now is None:
      skills[slot] = skill
      self.log(f"{head}。{slot_name}の枠に付けた")
      return
    more = skill_gain(self.state, skill) > skill_gain(self.state, now)
    if skill["stat"] == now["stat"]:  # 同じ能力なら、多く上がるほうが強い（戦わせなくてよい）
      if more:
        skills[slot] = skill
        self.log(f"{head}。{slot_name}の枠の〔{skill_text(now)}〕と付け替えた")
      else:
        self.log(f"{head}が、{slot_name}の枠の〔{skill_text(now)}〕より上がらないので、付けなかった")
      return
    seed = f"swap-{self.state['id']}-{self.today.isoformat()}-{slot}"
    before = type_power(self.world, self.state, skills, seed)
    after = type_power(self.world, self.state, {**skills, slot: skill}, seed)
    odds = f"（調練の型に勝つ割合 {before:.0%} → {after:.0%}）"
    if after > before or (after == before and more):
      skills[slot] = skill
      self.log(f"{head}。{slot_name}の枠の〔{skill_text(now)}〕と付け替えた{odds}")
    else:
      self.log(f"{head}が、{slot_name}の枠の〔{skill_text(now)}〕のほうが強いので、付けなかった{odds}")

  # 町 --------------------------------------------------------------------------------
  def visit_town(self, town: str) -> None:
    """町に着いた: 依頼の報告・丸薬を買う・道場（HP は旅籠で休まないと戻らない）。"""
    state = self.state
    state["home_town"] = town
    self.mark_stay(town)
    quest = state["quest"]
    if quest and quest["type"] in ("deliver", "patrol") and quest["place"] == town:
      quest["progress"] = quest["count"]
    if quest and quest["report"] == town and quest["progress"] >= quest["count"]:
      self.report(quest)
    self.buy_potions(town)
    self.learn_skill(town)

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
    self.hero["gold"] += gold
    record = self.state["record"]
    record["quests_done"] += 1
    if quest["type"] in ("hunt", "deliver"):
      record["hunts_done" if quest["type"] == "hunt" else "delivers_done"] += 1
    self.state["quest"] = None
    self.log(f"依頼達成！{quest_text(self.world, quest)}（+{gold}文）")

  def report_party(self, quest: dict) -> None:
    """大物・主を討って帰った: 1 人ごとにお金と、スキル 1 つ（枠・能力はランダム。値は、大物は道場と同じ表、主は秘伝の表）を受け取る。
    大物を討つと、その地方の討たれた大物の数が 1 つ増える（組の最初の 1 人が数える。主が目覚める数）。"""
    self.reported = True
    foe = foe_of(self.world, quest)
    if self.settle(quest, "done") and quest["type"] == "elite" and foe["area"]:
      area = self.guild.setdefault("areas", {}).setdefault(foe["area"], {})
      area["elites"] = area.get("elites", 0) + 1
    reward, record = quest["reward"], self.state["record"]
    self.hero["gold"] += reward["gold"]
    record["quests_done"] += 1
    record["elites_won" if quest["type"] == "elite" else "bosses_won"] += 1
    self.state["slain"][foe["id"]] = self.state["slain"].get(foe["id"], 0) + 1
    self.state["quest"] = None
    self.log(f"依頼達成！{quest_text(self.world, quest)}（+{reward['gold']}文）")
    secret = reward["skill"] == "secret"
    slot, skill = self.draw_skill(secret)
    record["skills_learned"] += 1
    what = "秘伝" if secret else "技"
    self.attach_skill(slot, skill, f"{foe['name']}を討った褒美に、{what}〔{skill_text(skill)}〕を授かった")

  def buy_potions(self, town: str) -> None:
    """町の店で、丸薬を buy 個になるまで買う（旅籠 1 泊分は残す）。"""
    hero, potion = self.hero, self.cfg["potion"]
    before = hero["potions"]
    while (
      hero["potions"] < min(potion["buy"], potion["keep"])
      and hero["gold"] >= potion["price"] + self.cfg["inn"]["price"]
    ):
      hero["gold"] -= potion["price"]
      hero["potions"] += 1
    if hero["potions"] > before:
      self.log(f"{self.world['places'][town]['name']}で丸薬{hero['potions'] - before}個を買った")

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
      entry = pick_quest(board_, self.state, self.rng, self.state["taken"])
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
    else:  # 受けられる依頼がない（ほかのもののふに取られた）ので、旅に出る
      quest = patrol(self.world, self.state, self.rng)
      self.state["taken"].append(f"{self.today.isoformat()}-patrol")  # 旅もその日の 1 回に数える
      self.log(f"{name}の口入れ屋には受けられる依頼がない。{places[quest['place']]['name']}へ旅に出る")
    self.state["quest"] = quest

  def join_party(self, entry: dict, party: dict, town: str) -> None:
    """朝の糶で組になった大物・主の依頼を受ける。戦いの結果は、組ができたときに決まっている（朝の能力で、全員 HP 満タン）。"""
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
    負けて倒れたら False（力尽きる）。負けても倒れなかった（時間切れで逃げられたときも）なら、依頼は失敗で、HP はそのまま。"""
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
          f"{allies}と力を合わせ、{foe['name']}を討ち取った！（{battle['time']:.0f}秒。HP {hero['hp']}/{max_hp}）"
        )
        quest["progress"] = quest["count"]
      elif battle["hp"] <= 0:
        self.log(f"{allies}とともに{foe['name']}に挑んだが、敗れた")
        return False
      else:
        hero["hp"] = min(max_hp, battle["hp"])
        what = "決着がつかず、逃げられた" if battle["timeout"] else "敗れ、生きて退いた"
        self.log(f"{allies}とともに{foe['name']}に挑んだが、{what}（HP {hero['hp']}/{max_hp}）")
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
    dangers = (self.world.get("deliveries") or {}).get("dangers", [])
    danger = quest.get("danger", 0)
    return dangers[danger]["power"] if 0 <= danger < len(dangers) else 1.0

  def road_event(self, a: str, b: str, stroll: bool = False) -> bool:
    """道を 1 行動進んだときの出来事。力尽きたら False。stroll（散策）なら散策の表。
    強い物の怪（strong_battle）は、能力が strong_power 倍の物の怪。"""
    info = self.world["road_info"][(a, b)]
    table = self.cfg["stroll_events" if stroll else "road_events"]
    kind = self.rng.choices(list(table), list(table.values()))[0]
    if kind in ("battle", "strong_battle") and info["monsters"]:
      mids, weights = zip(*info["monsters"], strict=True)
      monster = self.world["monsters"][self.rng.choices(mids, weights)[0]]
      power = self.danger_power() * (self.cfg["strong_power"] if kind == "strong_battle" else 1)
      return self.battle(monster, power)
    if kind == "treasure":
      chances = self.cfg["stroll_treasure" if stroll else "road_treasure"]
      found = self.rng.choices(list(chances), list(chances.values()))[0]
      if found == "potion":
        self.find_potion()
      else:
        gold = self.rng.randint(*self.cfg["treasure_gold"])
        self.hero["gold"] += gold
        self.log(f"宝箱から{gold}文を見つけた")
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
    hero["hp"] = self.stats["max_hp"]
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
    HP は減ったまま次の物の怪へ。逃げられた物の怪は数えない。途中で力尽きても倒した分のお金は残る）。"""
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

  def stroll(self, town: str) -> bool:
    """その日はもう依頼を受けたので、町の周りを散策する（道の出来事だけが起きる。町からは動かない）。"""
    if not self.strolled:
      self.strolled = True
      self.log(f"{self.world['places'][town]['name']}の周りを散策した")
    return self.road_event(town, self.rng.choice(self.world["neighbors"][town]), stroll=True)

  def wants_inn(self) -> bool:
    """HP が最大 HP の prep.inn_below を下回っていて、旅籠代があるか。"""
    return (
      self.hero["hp"] < self.stats["max_hp"] * self.cfg["prep"]["inn_below"]
      and self.hero["gold"] >= self.cfg["inn"]["price"]
    )

  def rest_at_inn(self, town: str) -> bool:
    """旅籠で休む（1 行動と旅籠代で HP が全回復する）。"""
    cost = self.cfg["inn"]["price"]
    self.hero["gold"] -= cost
    self.hero["hp"] = self.stats["max_hp"]
    self.log(f"{self.world['places'][town]['name']}の旅籠で休んだ（-{cost}文、HP 全回復）")
    return True

  def act(self) -> bool:
    """1 行動。力尽きたら False。依頼を受けるのは 1 日 1 回で、受けるのに行動回数は使わない。"""
    state = self.state
    for _ in range(5):  # 町での受注・報告は行動回数を使わない
      if state["road"]:  # 道の途中は、HP が減っても引き返さずに進む
        return self.step(state["road"])
      place, quest = state["place"], state["quest"]
      if quest is None:
        if self.wants_inn():  # 依頼を持っていないときだけ、旅籠で休む
          return self.rest_at_inn(place)
        if state["taken"]:  # 今日はもう依頼を受けた（旅に出た）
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
    if not day.act():
      day.fall()
      break
  state["last"] = {"date": today.isoformat(), "actions": actions, "events": day.events}
  state["journal"] = (
    [{"date": today.isoformat(), "actions": actions, "text": " / ".join(day.events)}] + state["journal"]
  )[:JOURNAL_DAYS]
  return True


# ---- 総当たりの番付 -------------------------------------------------------------------
def duel(world: dict, a: dict, b: dict, rng: random.Random) -> tuple[int, int]:
  """もののふ a と b（状態）が、combat.duel_bouts 回戦う（どちらも HP は満タンから。先に動く側を交互に入れ替える）。
  (a の勝ち数, b の勝ち数)。もののふの HP は変えない。"""
  c = coef(world)
  sa, sb = stats(world, a), stats(world, b)
  wins = [0, 0]
  for k in range(world["season"]["combat"]["duel_bouts"]):
    fa = B.fighter(sa, is_ranged(world, a), None, c)
    fb = B.fighter(sb, is_ranged(world, b), None, c)
    if k % 2 == 0:
      wins[B.fight(fa, fb, rng, c)["winner"]] += 1
    else:
      wins[1 - B.fight(fb, fa, rng, c)["winner"]] += 1
  return wins[0], wins[1]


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
    text = f"総当たりの番付: {row['rank']} 位（{row['wins']} 勝 {row['losses']} 敗）"
    last = s.get("last") or {}
    if last.get("date") == d.isoformat():
      last["events"] = [*last.get("events", []), text]
      if s.get("journal") and s["journal"][0].get("date") == d.isoformat():
        s["journal"][0]["text"] = " / ".join(last["events"])
  return rows
