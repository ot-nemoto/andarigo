"""RPG の世界（world/ の下のデータファイル）を読み込み、検証する。

world/
  season.json   戦いの係数・能力の配分の例（型）・スキル・役割・1 日の行動回数など
  map.json      地方（areas）、場所（町・霊場）と道（陸路・航路・霊場への道）、開放した町（open）
  map-base.svg  ベースの地図（地形の絵。map.json の layout.background）
  monsters.json 物の怪（生息地（地方・海域 × 地形）ごとに、型の違う 8 種）と、出番待ちの大物・主（drafts）
  quests.json   口入れ屋の依頼（共通のひな形・町ごとの依頼・報酬・討伐と配達の文）

参照はすべて ID で行う。データに誤りがあれば validate() がその一覧を返し、load_world() は止まる。
"""

from __future__ import annotations

import base64
import heapq
import itertools
import json
import math
import random
from pathlib import Path

import battle
import common

WORLD_DIR = common.ROOT / "world"
PLACE_TYPES = ("town", "dungeon")
# 道の種類: 陸路・航路は町どうしを結び、もののふが通る。霊場への道は地図に描くだけ（第 2 段階で使う）
ROAD_KINDS = ("land", "sea", "trail")
LABEL_SIDES = ("up", "down", "left", "right")  # 地図で場所の名前を置く向き
TERRAINS = ("plain", "forest", "jungle", "desert", "wetland", "snow", "mountain", "volcano", "sea")
TERRAIN_NAMES = {
  "plain": "草原",
  "forest": "森",
  "jungle": "密林",
  "desert": "砂漠",
  "wetland": "湿地",
  "snow": "雪原",
  "mountain": "山",
  "volcano": "火山",
  "sea": "海",
}
HERO_STATS = battle.STATS  # もののふと物の怪の 8 つの能力（気力・防御・武力・武芸・体力・機動・軍略・見切）
TYPE_COUNT = 8  # 生息地ごとの物の怪の種類（型の数）
ENEMY_KINDS = (
  "monster",
  "elite",
  "boss",
)  # 敵の種類（物の怪・大物・主）。能力の合計は combat.standards の total（種類ごとに一律）
# 役割ごとの、特性を入れ替えるときの物差し（game.swap_measure。#682）。役割の ID はこの 3 つ
SWAP_MEASURES = {
  "spear": "調練の型を倒す速さ",
  "shield": "狙われやすさ（防御＋体力）× 倒れずにいられる長さ",
  "banner": "気力＋機動 × 調練の型に勝つ割合",
}
MEASURES = {"hp": "もののふの残り生命（負けは 0）", "win": "勝つ割合"}  # 強さを測る値（combat.standards の measure）
QUEST_TYPES = ("hunt", "deliver", "escort")
# 道を 1 行動進んだときの出来事の表（season.json の road_events。#761）: していること → 書ける出来事
# hunt: 討伐・大物・主の行き帰り / travel: 旅と散策 / deliver: 配達 / escort: 護衛。urgent は緊急依頼（移動中だけ）
ROAD_EVENTS = {
  "hunt": ("battle", "nothing"),
  "travel": ("battle", "nothing", "urgent"),
  "deliver": ("battle", "nothing"),
  "escort": ("battle", "nothing"),
}
SKILL_SIZE_MAX = 8  # 持てる特性の数（skills.size）の上限
SKILL_VALUES_MAX = 6  # 特性の値の段（skills.values）の数の上限（手引きのグラフの色の数。#748）
BACKGROUND_TYPES = {
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".webp": "image/webp",
}
BACKGROUND_MAX_BYTES = 1024 * 1024
BIG = 10**9
# season.json の必須項目: 名前 → (型, 最小, 最大)
SEASON_KEYS = {
  "actions_per_day": (int, 1, 12),  # 1 日の行動の数（7 時から 2 時間ごと。#611）
  "actions_per_auction": (int, 1, 12),  # 糶 1 回ぶんの行動の数（依頼を受ける・道場で学ぶのは、この間に 1 回。#611）
  "fall_rest": (int, 0, 50),  # 力尽きたあと休む行動の数（#611）
  "rest_heal_rate": (float, 0, 1),
  "quest_open_days": (int, 1, 30),
  "deliver_range": (int, 1, BIG),
  "stay_periods": (int, 1, BIG),  # 同じ町にいる張り出しの回の数（過ぎたら旅に出る。全員同じ。#680）
}
HERO_KEYS = {
  "total": (int, 8, BIG),  # 8 つの能力の合計（ランダムに配る）
  "stat_max": (int, 1, BIG),  # もとの能力 1 つの上限（スキルの分は別）
}
PREP_KEYS = {
  "inn_below": (float, 0, 1),  # 旅籠に泊まる生命の割合
  "potion_below": (float, 0, 1),  # 戦いのあと、丸薬を使う生命の割合（#620）
  "hunt_below": (float, 0, 1),  # 数の多い討伐（#749）と、護衛・緊急依頼（#761）を避ける生命の割合
  "hunt_count": (int, 1, BIG),  # そのときに受ける討伐の、いちばん多い数（#749）
}
POTION_KEYS = {  # 丸薬（#620。戦いの外で使う）
  "price": (int, 0, BIG),  # 1 つの値段（文）
  "heal_rate": (float, 0, 1),  # 戻る生命（最大生命の割合）
  "keep": (int, 0, 10),  # 持てる数（町でこの数になるまで買う）
}
INN_KEYS = {"price": (int, 0, BIG)}  # 旅籠の代金（泊まると生命が全回復）
QUEST_REWARD_KEYS = ("action", "kill", "escort")  # 依頼のお金（#558・#588・#761）
# 書けるキー（#629）: オブジェクトの種類 → キー。ここにないキーは、消した項目（宝箱・食料・★ など）や書き間違いとして
# _check_keys が弾く（黙って無視しない）。項目を足したら、ここにも足す
KNOWN_KEYS = {
  "season": (
    *SEASON_KEYS,
    *("hero", "prep", "inn", "potion", "type_rule", "titles", "scenery", "road_events", "urgent"),
    *("terrain_scenery", "types", "skills", "tactics", "blessings", "roles", "dojo", "combat"),
  ),
  "hero": tuple(HERO_KEYS),
  "prep": tuple(PREP_KEYS),
  "inn": tuple(INN_KEYS),
  "potion": tuple(POTION_KEYS),
  "type_rule": ("top",),
  "road_events": tuple(ROAD_EVENTS),
  "urgent": ("count", "reward_rate"),
  "skills": ("price", "size", "values"),
  "dojo": ("stats", "role_weight"),
  "combat": ("coef", "standards", "standard_fights", "party", "duel_bouts"),
  "type": ("name", "monster_name", "text", "stats"),
  "map.json": ("areas", "seas", "layout", "places", "roads", "open", "starts"),
  "layout": ("size", "bounds", "background"),
  "area": ("id", "name", "en"),
  "place": ("id", "type", "name", "area", "alias", "region", "text", "en", "emoji", "pos", "label", "quests_per_day"),
  "road": ("from", "to", "kind", "distance", "terrain", "sea", "path", "closed"),
  "monsters.json": ("monsters", "drafts", "elites", "bosses"),
  "monster": ("id", "name", "type", "terrain", "area", "sea", "text"),
  "draft": ("id", "name", "kind", "home", "dungeon", "terrain"),
  "elite": ("id", "name", "quest", "text", "type", "town", "stats"),
  "boss": ("id", "name", "quest", "text", "type", "town", "dungeon", "stats"),
  "quests.json": ("templates", "reward", "deliveries", "escorts", "hunts", "towns"),
  "template": ("id", "name", "type", "weight", "count"),
  "town_quest": ("id", "name", "type", "to", "monster", "count", "text"),
  "reward": QUEST_REWARD_KEYS,
  "deliveries": ("dangers", "cargo"),
  "danger": ("power", "texts"),
  "escorts": ("who", "texts"),
  "hunts": ("places", "texts"),
}


def read_json(path: Path) -> dict:
  try:
    return json.loads(path.read_text(encoding="utf-8"))
  except FileNotFoundError:
    raise SystemExit(f"{path} がありません") from None
  except json.JSONDecodeError as e:
    raise SystemExit(f"{path} が JSON として読めません: {e}") from e


def _need(data, key: str, file: str):
  """data（ファイルの中身）の key を取る。なければ SystemExit（KeyError のスタックトレースにしない）。"""
  if not isinstance(data, dict) or key not in data:
    raise SystemExit(f"world/{file} に {key} がありません")
  return data[key]


def load_raw(directory: Path | None = None) -> dict:
  d = directory or WORLD_DIR
  mp = read_json(d / "map.json")
  monsters = read_json(d / "monsters.json")
  quests = read_json(d / "quests.json")
  for file, data in (("map.json", mp), ("monsters.json", monsters), ("quests.json", quests)):
    if not isinstance(data, dict):
      raise SystemExit(f"world/{file} は {{ ... }}（辞書）の形にしてください")
  background = None
  name = (mp.get("layout") or {}).get("background") if isinstance(mp.get("layout"), dict) else None
  if isinstance(name, str) and name and "/" not in name and "\\" not in name:
    path = d / name
    background = {"name": name, "bytes": path.read_bytes() if path.is_file() else None}
  return {
    "season": read_json(d / "season.json"),
    "map": mp,
    "background": background,
    "monsters": _need(monsters, "monsters", "monsters.json"),
    "monster_drafts": monsters.get("drafts", []),  # 出番待ちの大物・主（#421。ゲームには出さない）
    "elites": monsters.get("elites", []),  # 大物（町ごとに 1 体。1 人で挑む依頼になる。能力は固定。#726）
    "bosses": monsters.get("bosses", []),  # 主（霊場ごとに 1 体。地方の大物が討たれると目覚め、1 人で挑む依頼になる）
    "quests": _need(quests, "templates", "quests.json"),
    "quest_reward": quests.get("reward"),
    "deliveries": quests.get("deliveries"),
    "escorts": quests.get("escorts"),
    "hunts": quests.get("hunts"),
    "town_quests": quests.get("towns", {}),
    "file_keys": {"monsters.json": list(monsters), "quests.json": list(quests)},  # 知らないキーを弾くため（#629）
  }


def load_world(directory: Path | None = None) -> dict:
  raw = load_raw(directory)
  errors = validate(raw)
  if errors:
    raise SystemExit("world/ のデータに誤りがあります:\n" + "\n".join(f"  - {e}" for e in errors))
  return build(raw)


# ---- 検証 ---------------------------------------------------------------------------
def _range_ok(value) -> bool:
  return (
    isinstance(value, list) and len(value) == 2 and all(isinstance(v, int) for v in value) and 1 <= value[0] <= value[1]
  )


def _point_ok(value) -> bool:
  return isinstance(value, list) and len(value) == 2 and all(_num(v) for v in value)


def _weights_ok(pairs) -> bool:
  return isinstance(pairs, list) and pairs and all(isinstance(p, list) and len(p) == 2 and _num_ok(p[1]) for p in pairs)


def open_towns(mp: dict) -> set:
  """開放した町（もののふが行ける町）。map.json に open がなければ、全部の町。"""
  towns = {
    p.get("id")
    for p in _rows(mp.get("places"))
    if isinstance(p, dict) and p.get("type") == "town" and _hashable(p.get("id"))
  }
  if not isinstance(mp.get("open"), list):
    return towns
  return {t for t in mp["open"] if _hashable(t)} & towns


def road_open(r: dict, opened: set, places: dict) -> bool:
  """道を使うか（両端の町が開放されている。霊場への道は、その町が開放されている）。
  closed が true の道は、両端を開放していても使わない（航路を後で開くときなど。#336）。"""
  if r.get("closed") is True:
    return False
  return all(r.get(e) in opened or places.get(r.get(e), {}).get("type") == "dungeon" for e in ("from", "to"))


def _rows(value) -> list:
  """一覧ならそのまま、そうでなければ空（形の誤りは _check_shape が知らせる）。"""
  return value if isinstance(value, list) else []


def _hashable(value) -> bool:
  try:
    hash(value)
  except TypeError:
    return False
  return True


def _index(rows) -> dict:
  """ID → 行。一覧でない・辞書でない行・辞書の鍵にできない ID は飛ばす（そのことは _check_shape が知らせる）。"""
  return {row.get("id"): row for row in _rows(rows) if isinstance(row, dict) and _hashable(row.get("id"))}


class _Check:
  """validate の途中経過（データと、見つけた誤り）。検査の関数（_check_*）がこれを読んで、誤りを err で足す。
  誤りの並びは、検査を呼ぶ順（validate の中）で決まる。"""

  def __init__(self, raw: dict):
    # 形が違うデータでも落ちない（形の誤りは _check_shape が知らせる）。一覧でなければ空、ID が辞書の鍵にできなければ飛ばす
    self.raw = raw
    self.errors: list[str] = []
    season, mp = raw.get("season"), raw.get("map")
    self.season = season if isinstance(season, dict) else {}
    self.mp = mp if isinstance(mp, dict) else {}
    self.places = _index(self.mp.get("places"))
    self.roads = [r for r in _rows(self.mp.get("roads")) if isinstance(r, dict)]
    self.monsters = _index(raw.get("monsters"))
    types = self.season.get("types")
    self.types = types if isinstance(types, dict) else {}
    self.opened: set = set()  # _check_open_and_starts が決める（開放した町）
    self.sea_ids: set | None = None  # _check_seas が決める（海域の ID。map.json に seas がなければ None）

  def err(self, msg: str) -> None:
    self.errors.append(msg)


def _check_shape(c: _Check):
  """各ファイルの形のうち、ほかの検査が前提にしているもの（辞書の一覧であること、辞書の鍵や集合に入れる ID・地形が
  文字列などの鍵にできる値であること）。前提が崩れていたら、そのことを知らせて、ほかの検査はせずに止める
  （形を直してから、続きを調べる）。それ以外の値の誤りは、ほかの検査が個別に知らせる。"""
  err, raw, mp = c.err, c.raw, c.mp

  def rows(where: str, value, required: bool = True) -> list:
    """辞書の一覧。required でなければ、書かなくてよい（なければ空）。"""
    if value is None and not required:
      return []
    if not isinstance(value, list):
      err(f"{where} は、辞書の一覧にしてください")
      return []
    bad = [i for i, r in enumerate(value) if not isinstance(r, dict)]
    if bad:  # どの行か分かるように、番号（0 から。先頭の数件）を添える
      err(f"{where} は、辞書の一覧にしてください（辞書でないのは {', '.join(f'[{i}]' for i in bad[:5])}）")
      return []
    return value

  def keys(where: str, values) -> None:
    """一覧の中身が、辞書の鍵や集合に入れられる値（文字列・数など。一覧や辞書ではない）か。"""
    if isinstance(values, list) and not all(_hashable(v) for v in values):
      err(f"{where} は、文字列の一覧にしてください")

  for name, data in (("season.json", raw.get("season")), ("map.json", raw.get("map"))):
    if not isinstance(data, dict):
      err(f"{name} は {{ ... }}（辞書）の形にしてください")
  rows("map.json の places", mp.get("places"), False)
  for i, r in enumerate(rows("map.json の roads", mp.get("roads"), False)):
    where = f"map.json の roads[{i}]"
    for end in ("from", "to", "sea"):
      if not _hashable(r.get(end)):
        err(f"{where}: {end} は文字列にしてください")
    terrain = r.get("terrain")
    if isinstance(terrain, list) and not all(not isinstance(t, list) or not t or _hashable(t[0]) for t in terrain):
      err(f"{where}: terrain は [地形（文字列）, 重み] の一覧にしてください")
  keys("map.json の open", mp.get("open"))
  keys("map.json の starts", mp.get("starts"))
  for key in ("elites", "bosses"):
    for i, m in enumerate(rows(f"monsters.json の {key}", raw.get(key), False)):
      for k in ("id", "type", "town", "dungeon"):
        if not _hashable(m.get(k)):
          err(f"monsters.json の {key}[{i}]: {k} は文字列にしてください")
  for i, m in enumerate(rows("monsters.json の monsters", raw.get("monsters"))):
    for key in ("terrain", "area", "sea", "type"):
      if not _hashable(m.get(key)):
        err(f"monsters.json の monsters[{i}]: {key} は文字列にしてください")
  rows("quests.json の templates", raw.get("quests"))
  towns = raw.get("town_quests")
  for tid, qs in (towns if isinstance(towns, dict) else {}).items():
    for i, q in enumerate(rows(f"quests.json の towns の {tid}", qs, False)):
      for key in ("monster", "to"):
        if not _hashable(q.get(key)):
          err(f"quests.json の towns の {tid}[{i}]: {key} は文字列にしてください")


def _check_ids(c: _Check):
  """ID の空・重複（places・monsters・quests）。"""
  err, mp, raw = c.err, c.mp, c.raw
  for label, rows in (
    ("map.json の places", _rows(mp.get("places"))),
    ("monsters.json", raw["monsters"]),
    ("quests.json", raw["quests"]),
  ):
    ids = [r.get("id") for r in rows if isinstance(r, dict)]
    for i in sorted({i for i in ids if _hashable(i) and (ids.count(i) > 1 or not i)}, key=str):
      err(f"{label}: ID が空か重複しています: {i!r}")
    for i in ids:
      if not _hashable(i):
        err(f"{label}: ID は文字列にしてください: {i!r}")


def _check_season(c: _Check):
  """season.json の基本の項目（数値の範囲・文章・道の出来事など）。"""
  err, season = c.err, c.season
  for where, obj, spec in (
    ("season.json", season, SEASON_KEYS),
    ("season.json の hero", season.get("hero"), HERO_KEYS),
    ("season.json の prep", season.get("prep"), PREP_KEYS),
    ("season.json の inn", season.get("inn"), INN_KEYS),
    ("season.json の potion", season.get("potion"), POTION_KEYS),
  ):
    if not isinstance(obj, dict):
      err(f"{where} がありません")
      continue
    for key, (kind, low, high) in spec.items():
      value = obj.get(key)
      ok = isinstance(value, int) if kind is int else isinstance(value, (int, float))
      if not ok or isinstance(value, bool) or not low <= value <= high:
        name = "整数" if kind is int else "数"
        err(f"{where}: {key} は {low}〜{high} の{name}にしてください")
  _check_type_rule(season, season.get("type_rule"), err)
  _check_titles(season.get("titles"), err)
  hero = season.get("hero")
  if isinstance(hero, dict) and type(hero.get("total")) is int and type(hero.get("stat_max")) is int:
    if hero["stat_max"] * len(HERO_STATS) < hero["total"]:
      err(f"season.json: hero の stat_max（もとの能力の上限）× {len(HERO_STATS)} が total に届かず、配りきれません")
  texts = season.get("scenery")
  if not isinstance(texts, list) or not texts or not all(isinstance(t, str) and t for t in texts):
    err("season.json: scenery は文字列の一覧（1 つ以上）にしてください")
  events = season.get("road_events")
  for key, kinds in ROAD_EVENTS.items():
    if not _weights_dict_ok(events.get(key) if isinstance(events, dict) else None, kinds):
      err(f"season.json: road_events の {key} は {'/'.join(kinds)} の重み（0 以上、合計が正）にしてください")
  urgent = season.get("urgent")
  if not isinstance(urgent, dict) or not _range_ok(urgent.get("count")):
    err("season.json: urgent の count（緊急依頼で討つ数）は [最小, 最大]（1 以上）にしてください")
  if not isinstance(urgent, dict) or not _num(urgent.get("reward_rate")) or not 0 <= urgent["reward_rate"] <= 1:
    err("season.json: urgent の reward_rate（同じ数の討伐の報酬に対する割合）は 0〜1 の数にしてください")
  scenery = season.get("terrain_scenery", {})
  if not isinstance(scenery, dict):
    err("season.json: terrain_scenery は {地形: 文字列の一覧} にしてください")
    scenery = {}
  for key, texts in scenery.items():
    if key not in TERRAINS or not isinstance(texts, list) or not all(isinstance(t, str) and t for t in texts):
      err(f"season.json: terrain_scenery の {key!r} は地形（{'/'.join(TERRAINS)}）と文字列の一覧にしてください")


def _weights_dict_ok(table, keys) -> bool:
  """{キー: 0 以上の重み} で、キーは keys のどれかで、合計が正。"""
  return (
    isinstance(table, dict)
    and bool(table)
    and all(k in keys and _num(v) and v >= 0 for k, v in table.items())
    and sum(table.values()) > 0
  )


TITLE_WIDTH_MAX = 12  # 二つ名の表示幅（「〜の」まで含める。全角 = 2）


def _title_ok(title) -> bool:
  return (
    isinstance(title, str) and title.isprintable() and title == title.strip() and common.width(title) <= TITLE_WIDTH_MAX
  )


def _check_titles(titles, err) -> None:
  """titles（もとの能力で決まる二つ名の候補。game.hero_titles）。"""
  where = "season.json: titles"
  if not isinstance(titles, dict) or set(titles) != {"top_min", "flat_max", "top", "stat", "flat"}:
    err(f"{where} は {{top_min, flat_max, top, stat, flat}} にしてください")
    return
  if not (
    type(titles["top_min"]) is int and type(titles["flat_max"]) is int and 0 < titles["flat_max"] < titles["top_min"]
  ):
    err(
      f"{where} の top_min（突出型の下限）と flat_max（平らな型の上限）は、0 < flat_max < top_min の整数にしてください"
    )
  pools = [(f"top.{k}", v) for k, v in titles["top"].items()] if isinstance(titles["top"], dict) else []
  pools += [(f"stat.{k}", v) for k, v in titles["stat"].items()] if isinstance(titles["stat"], dict) else []
  for key in ("top", "stat"):
    if not isinstance(titles[key], dict) or set(titles[key]) != set(HERO_STATS):
      err(f"{where} の {key} には、8 つの能力（{'・'.join(HERO_STATS)}）ごとに二つ名の候補を書いてください")
  for name, pool in [*pools, ("flat", titles["flat"])]:
    if not isinstance(pool, list) or not pool or not all(_title_ok(t) and t for t in pool):
      err(f"{where} の {name} は、二つ名（表示幅 {TITLE_WIDTH_MAX} まで）の 1 つ以上の一覧にしてください")
    elif len(set(pool)) != len(pool):
      err(f"{where} の {name} に、同じ二つ名が重なっています")


def _check_type_rule(season: dict, rule, err) -> None:
  """type_rule（物の怪・大物・主の型の条件）と、型の要の能力（key_stats）が決まりどおりか。誤りはまとめて知らせる
  （top が要る検査だけは、top が正しいときに行う）。"""
  types = season.get("types") if isinstance(season.get("types"), dict) else {}
  rule = rule if isinstance(rule, dict) else {}
  top = rule.get("top")
  top_ok = type(top) is int and 2 <= top < len(HERO_STATS)
  if not top_ok:
    err(f"season.json: type_rule の top（要の能力が入る上位の数）は 2〜{len(HERO_STATS) - 1} の整数にしてください")
  bases = {
    tid: t["stats"]
    for tid, t in types.items()
    if isinstance(t, dict)
    and isinstance(t.get("stats"), dict)
    and all(isinstance(t["stats"].get(k), (int, float)) for k in battle.STATS)
  }
  for tid, base in bases.items():
    values = sorted((base[k] for k in battle.STATS), reverse=True)
    if values[1] == values[2]:
      err(f"season.json: types の {tid} は、配分の 2 番目と 3 番目が同じ値で、要の能力が決まりません")
  if not top_ok:
    return
  keys = {tid: set(key_stats(season, tid)) for tid in bases}
  for stats in itertools.combinations(battle.STATS, top):  # 上位 top の能力の組ごとに、当てはまる型の数
    hit = [tid for tid, k in keys.items() if k <= set(stats)]
    if len(hit) > 2:
      err(
        f"season.json: types の {'・'.join(hit)} は、要の能力が上位 {top} つに同時に入り、型が 3 つ以上つきます"
        "（型は 2 つまで。type_rule の top を小さくするか、型の配分を変えてください）"
      )


def _check_types(c: _Check):
  """season.json の types（能力の配分の例。物の怪の型にも使う）。"""
  err, types = c.err, c.season.get("types")
  if not isinstance(types, dict) or len(types) != TYPE_COUNT:
    err(f"season.json: types には、能力の配分の例（型）を {TYPE_COUNT} つ書いてください")
    return
  for tid, t in types.items():
    where = f"season.json の types の {tid}"
    stats = t.get("stats") if isinstance(t, dict) else None
    if not isinstance(t, dict) or not isinstance(t.get("name"), str) or not t["name"]:
      err(f"{where}: name（型の名前）を書いてください")
      continue
    if not isinstance(t.get("monster_name"), str) or not t["monster_name"]:
      err(f"{where}: monster_name（物の怪・大物・主に出す型の名前）を書いてください")
    if (
      not isinstance(stats, dict)
      or set(stats) != set(HERO_STATS)
      or not all(_num(v) and v >= 0 for v in stats.values())
    ):
      err(f"{where}: stats には {'・'.join(HERO_STATS)}（0 以上の数）を書いてください")
    elif not _num_ok(sum(stats.values())):
      err(f"{where}: stats の合計は正の数にしてください")
    if "text" in t and not isinstance(t["text"], str):
      err(f"{where}: text は文字列にしてください")
  monster_names = [t.get("monster_name") for t in types.values() if isinstance(t, dict)]
  dup = sorted({n for n in monster_names if isinstance(n, str) and n and monster_names.count(n) > 1})
  if dup:
    err(f"season.json の types: monster_name が重なっています（{'・'.join(dup)}）")


def _check_skills(c: _Check):
  """season.json の skills（道場で学ぶ特性。値段・持てる数・値の段）。"""
  err, sk = c.err, c.season.get("skills")
  if not isinstance(sk, dict):
    err("season.json: skills（道場で学ぶスキル）がありません")
    return
  if type(sk.get("price")) is not int or sk["price"] < 0:
    err("season.json: skills の price（学ぶ代金）は 0 以上の整数にしてください")
  if type(sk.get("size")) is not int or not 1 <= sk["size"] <= SKILL_SIZE_MAX:
    err(f"season.json: skills の size（持てる特性の数）は 1〜{SKILL_SIZE_MAX} の整数にしてください")
  if not _skill_values_ok(sk.get("values")):
    err(
      f"season.json: skills の values は [値の下, 値の上（どちらも正の整数）, 正の重み] の一覧"
      f"（{SKILL_VALUES_MAX} 段まで。値の小さい順で、段は重ならない）にしてください"
    )


def _skill_values_ok(rows) -> bool:
  """特性の値の段（[[下, 上, 重み], ...]。#748）の形が正しいか。段は値の小さい順で、重ならない。"""
  if not isinstance(rows, list) or not 1 <= len(rows) <= SKILL_VALUES_MAX:
    return False
  last = 0
  for row in rows:
    if not isinstance(row, list) or len(row) != 3 or not all(type(v) is int for v in row[:2]) or not _num_ok(row[2]):
      return False
    if not last < row[0] <= row[1]:
      return False
    last = row[1]
  return True


def _check_tactics(c: _Check) -> None:
  """season.json の tactics（戦法。#574・#578）: 覚えるのに要る討伐の数（kills。大物の戦法 elite・主の戦法 boss）と、
  枠の数（size）・はじめて討ったときに型の要の能力が上がる量（first_kill。#703）と、
  大物・主ごとの戦法の一覧（list）。foe は monsters.json の大物・主の ID で、どの大物・主にも 1 つずつ書く。line は系統（役割の ID。#683）。
  効き方（effect）は battle.ARTS。"""
  err, t = c.err, c.season.get("tactics")
  if not isinstance(t, dict) or set(t) != {"kills", "size", "first_kill", "list"}:
    err(
      "season.json: tactics は {kills（覚えるのに要る、その型の討伐の数）, size（枠の数）,"
      " first_kill（はじめて討ったときに上がる能力の量）, list（戦法の一覧）} にしてください"
    )
    return
  for key, low, what in (("kills", 1, "1 以上"), ("size", 1, "1 以上"), ("first_kill", 0, "0 以上")):
    v = t[key]
    if (
      not isinstance(v, dict) or set(v) != {"elite", "boss"} or not all(type(n) is int and n >= low for n in v.values())
    ):
      err(f"season.json: tactics.{key} は {{elite（大物の戦法）, boss（主の戦法）: {what}の整数}} にしてください")
  if not isinstance(t["list"], dict) or not t["list"]:
    err("season.json: tactics.list は {戦法の ID: 戦法} にしてください")
    return
  foes = _index(c.raw.get("elites")) | _index(c.raw.get("bosses"))
  names: set = set()
  given: dict = {}
  for tid, x in t["list"].items():
    where = f"season.json: tactics.list.{tid}"
    if not isinstance(x, dict) or set(x) != {"line", "name", "foe", "effect", "value", "text"}:
      err(f"{where} には line・name・foe・effect・value・text を書いてください")
      continue
    if not _hashable(x["line"]) or x["line"] not in SWAP_MEASURES:
      err(f"{where}.line（系統。#683）は役割の ID（{'・'.join(SWAP_MEASURES)}）にしてください")
    if not isinstance(x["name"], str) or not x["name"] or x["name"] in names:
      err(f"{where}.name は、ほかの戦法と重ならない名前にしてください")
    names.add(x["name"] if isinstance(x["name"], str) else None)
    if not isinstance(x["text"], str) or not x["text"]:
      err(f"{where}.text（戦法の説明）を書いてください")
    if not _hashable(x["foe"]) or x["foe"] not in foes:
      err(f"{where}.foe は monsters.json の大物・主の ID にしてください")
    elif x["foe"] in given:
      err(f"{where}: {x['foe']} の戦法は 1 つまでです（{given[x['foe']]} と重なっています）")
    else:
      given[x["foe"]] = tid
    if not _hashable(x["effect"]) or x["effect"] not in battle.ARTS:
      err(f"{where}.effect（効き方）は {'・'.join(battle.ARTS)} のどれかにしてください")
    if not (_num(x["value"]) and 0 < x["value"] <= 1):
      err(f"{where}.value（効き）は 0 より大きく 1 以下の数にしてください")
  for fid in foes:
    if fid not in given:
      err(f"season.json: tactics.list に、大物・主 {fid} の戦法を書いてください")


BLESSING_KEYS = ("kills", "size", "list", "shrines")


def _check_blessings(c: _Check, area_ids: set | None) -> None:
  """season.json の blessings（加護。#660）: 覚えるのに要る、その地方・海域の討伐の数（kills）・持てる数（size）・
  地方・海域ごとの加護（list。{name, effect, value, text}。効き方 effect は battle.BOONS で、重ならない。#684）・
  覚える祠のある町（shrines。#665）。"""
  err, b = c.err, c.season.get("blessings")
  if not isinstance(b, dict) or set(b) != set(BLESSING_KEYS):
    err(f"season.json: blessings（加護）は {{{', '.join(BLESSING_KEYS)}}} にしてください")
    return
  for key, low, high in (
    ("kills", 1, BIG),
    ("size", 1, SKILL_SIZE_MAX),
  ):
    if type(b[key]) is not int or not low <= b[key] <= high:
      err(f"season.json: blessings の {key} は {low}〜{high} の整数にしてください")
  regions = (area_ids or set()) | (c.sea_ids or set())
  if not isinstance(b["list"], dict) or not b["list"]:
    err("season.json: blessings の list は {地方・海域の ID: {name, effect, value, text}} にしてください")
    return
  effects: dict = {}
  names: set = set()
  dojo = c.season.get("dojo", {}).get("stats", {}) if isinstance(c.season.get("dojo"), dict) else {}
  for rid, x in b["list"].items():
    where = f"season.json: blessings の list の {rid}"
    if regions and rid not in regions:
      err(f"{where} は、map.json の地方・海域の ID にしてください")
    if isinstance(dojo, dict) and dojo and rid not in dojo:
      err(f"{where}: 加護の役割は道場の能力で決まるので、dojo の stats にも {rid} を書いてください")
    if not isinstance(x, dict) or set(x) != {"name", "effect", "value", "text"}:
      err(f"{where} には name・effect・value・text を書いてください")
      continue
    if not isinstance(x["name"], str) or not x["name"] or x["name"] in names:
      err(f"{where}.name は、ほかの加護と重ならない名前にしてください")
    names.add(x["name"] if isinstance(x["name"], str) else None)
    if not isinstance(x["text"], str) or not x["text"]:
      err(f"{where}.text（加護の説明）を書いてください")
    if not _hashable(x["effect"]) or x["effect"] not in battle.BOONS:
      err(f"{where}.effect（効き方）は {'・'.join(battle.BOONS)} のどれかにしてください")
    elif x["effect"] in effects:
      err(f"{where}.effect は {effects[x['effect']]} と重なっています（効き方は加護ごとに 1 つ）")
    else:
      effects[x["effect"]] = rid
      stat = battle.BOON_STATS[x["effect"]]
      if rid in dojo and dojo[rid] != stat:  # 戦いの効きと、役割・効くかの判定（道場の能力）をそろえる
        err(
          f"{where}.effect は、その地方・海域の道場の能力（{dojo[rid]}）に合う効き方にしてください（{x['effect']} は {stat}）"
        )
    if not (_num(x["value"]) and 0 < x["value"] <= 10):
      err(f"{where}.value（効き）は 0 より大きく 10 以下の数にしてください")
  # 祠（shrines）: {地方・海域の ID: 町の ID}。地方の祠はその地方の町、海域の祠はその海域の航路のある町に置く。
  # 祠のない地方・海域の加護は覚えられない（まだ開いていない地方は、開くときに祠を足す）
  shrines = b["shrines"]
  if not isinstance(shrines, dict):
    err("season.json: blessings の shrines は {地方・海域の ID: 祠のある町の ID} にしてください")
    return
  for rid, tid in shrines.items():
    where = f"season.json: blessings の shrines の {rid}"
    if rid not in b["list"]:
      err(f"{where} は、blessings の list にある地方・海域にしてください")
      continue
    if not _hashable(tid) or c.places.get(tid, {}).get("type") != "town":
      err(f"{where} は、map.json の町の ID にしてください")
      continue
    if tid not in c.opened:  # 開いていない町の祠は、黙って受けられないままになるので、書き間違いとして知らせる
      err(f"{where} の {tid} は、開放した町（open）にしてください（祠は地方を開くときに置く）")
      continue
    if rid in (c.sea_ids or set()):
      ports = {
        e
        for r in c.roads
        if r.get("kind") == "sea" and r.get("sea") == rid and r.get("closed") is not True
        for e in (r.get("from"), r.get("to"))
      }
      if tid not in ports:
        err(f"{where} の {tid} は、その海域の開いた航路のある町にしてください")
    elif c.places[tid].get("area") != rid:
      err(f"{where} の {tid} は、その地方の町にしてください")


def _check_roles(c: _Check) -> None:
  """season.json の roles（もののふの役割。#680）。{ID: {name, text, stats}}。8 つの能力は、どれもちょうど 1 つの役割に入れる
  （役割は、もとの能力のいちばん高い能力で決めるため）。"""
  err, season = c.err, c.season
  rs = season.get("roles")
  if not isinstance(rs, dict) or not rs:
    err("season.json: roles（役割の一覧 {ID: {name, text, stats}}）を書いてください")
    return
  if set(rs) != set(SWAP_MEASURES):
    err(
      f"season.json: roles の ID は {'・'.join(SWAP_MEASURES)} にしてください（特性の入れ替えの物差しが役割ごとに決まっているため。#682）"
    )
  seen: dict = {}
  for rid, r in rs.items():
    where = f"season.json の roles の {rid!r}"
    if not isinstance(r, dict) or set(r) != {"name", "text", "stats"}:
      err(f"{where}: name・text・stats を書いてください")
      continue
    if not isinstance(r["name"], str) or not r["name"] or not isinstance(r["text"], str):
      err(f"{where}: name（表示名）と text（説明）は文字列にしてください")
    if not isinstance(r["stats"], list) or not r["stats"] or not all(k in battle.STATS for k in r["stats"]):
      err(f"{where}: stats は能力（{'・'.join(battle.STATS)}）の一覧にしてください")
      continue
    for k in r["stats"]:
      seen.setdefault(k, []).append(rid)
  if any(len(v) > 1 for v in seen.values()) or (seen and set(seen) != set(battle.STATS)):
    err(
      f"season.json: roles の stats は、8 つの能力（{'・'.join(battle.STATS)}）がどれもちょうど 1 つの役割に入るようにしてください"
    )


def _check_dojo(c: _Check, area_ids: set | None) -> None:
  """season.json の dojo（町の道場で学べる特性）。stats は地方 → 能力（開いた町の地方には必ず書く。町のある海域も書ける。#669・#696）。
  role_weight は役割の能力が出る重み（地方の能力を 1 として。#682）。道場ごとの枠（slots）はやめた（#576）。"""
  err, places = c.err, c.places
  dojo = c.season.get("dojo")
  if not isinstance(dojo, dict) or "stats" not in dojo:
    err("season.json: dojo（道場で学べる特性）は {stats: {地方: 能力}, role_weight: 役割の能力の重み} にしてください")
    return
  rw = dojo.get("role_weight")
  if isinstance(rw, bool) or not isinstance(rw, (int, float)) or not math.isfinite(rw) or rw < 0:
    err("season.json: dojo の role_weight（役割の能力が出る重み。地方の能力を 1 として）は 0 以上の数にしてください")
  stats = dojo["stats"]
  if not isinstance(stats, dict) or not all(isinstance(v, str) and v in HERO_STATS for v in stats.values()):
    err(f"season.json: dojo の stats は {{地方: 能力（{'・'.join(HERO_STATS)}）}} にしてください")
  elif area_ids is not None and not set(stats) <= area_ids | {
    p.get("area") for p in places.values() if p.get("type") == "town" and p.get("area") in (c.sea_ids or set())
  }:
    err("season.json: dojo の stats は、地方か、町のある海域の ID にしてください")
  # 開いていない地方の能力は、書かなくてよい（その地方を開くときに決める。#696）
  for town in sorted(getattr(c, "opened", None) or []):
    area = places.get(town, {}).get("area")
    if isinstance(stats, dict) and (not isinstance(area, str) or area not in stats):
      err(f"season.json: dojo の stats に、開放した町 {town} の地方（{area}）の能力を書いてください")


def _check_areas(c: _Check) -> set | None:
  """map.json の areas（地方）。地方の ID の集合を返す（areas がなければ None）。"""
  err, mp, places = c.err, c.mp, c.places
  has_areas = "areas" in mp
  areas = mp.get("areas")
  area_ids = set()
  if has_areas:
    if not isinstance(areas, list) or not areas:
      err("map.json: areas（地方）は {id, name, en} の一覧（1 つ以上）にしてください")
      areas = []
    for i, a in enumerate(areas):
      if (
        not isinstance(a, dict)
        or not isinstance(a.get("id"), str)
        or not a["id"]
        or not isinstance(a.get("name"), str)
        or not a["name"]
        or a["id"] in area_ids
      ):
        err(f"map.json の areas[{i}]: id（重複しない文字列）と name（文字列）を書いてください")
        continue
      if a["id"].startswith("_") or a["id"] in places:  # サイトで、町・霊場の ID と区別するため
        err(f"map.json の areas[{i}]: id は _ で始めず、町・霊場の ID と違うものにしてください")
      if "en" in a and (not isinstance(a["en"], str) or not a["en"]):
        err(f"map.json の areas[{i}]: en（英語名）は空でない文字列にしてください")
      area_ids.add(a["id"])
  return area_ids if has_areas else None


def _check_seas(c: _Check, area_ids: set | None) -> None:
  """map.json の seas（海域。#347）。航路と海の物の怪の区分。島の町（大島）は、海域を地方にもつ（#669）。ID の集合を c.sea_ids に置く。"""
  err, mp, places = c.err, c.mp, c.places
  if "seas" not in mp:
    return
  seas = mp["seas"]
  sea_ids: set = set()
  if not isinstance(seas, list) or not seas:
    err("map.json: seas（海域）は {id, name, en} の一覧（1 つ以上）にしてください")
    seas = []
  for i, s in enumerate(seas):
    if (
      not isinstance(s, dict)
      or not isinstance(s.get("id"), str)
      or not s["id"]
      or not isinstance(s.get("name"), str)
      or not s["name"]
      or s["id"] in sea_ids
    ):
      err(f"map.json の seas[{i}]: id（重複しない文字列）と name（文字列）を書いてください")
      continue
    if s["id"].startswith("_") or s["id"] in places or s["id"] in (area_ids or set()):
      err(f"map.json の seas[{i}]: id は _ で始めず、町・霊場・地方の ID と違うものにしてください")
    if "en" in s and (not isinstance(s["en"], str) or not s["en"]):
      err(f"map.json の seas[{i}]: en（英語名）は空でない文字列にしてください")
    sea_ids.add(s["id"])
  c.sea_ids = sea_ids


def _check_open_and_starts(c: _Check) -> str | None:
  """map.json の open（開放した町）と starts（最初の町の候補）。開放した町を c.opened に決め、最初の町を返す。"""
  err, mp, places = c.err, c.mp, c.places
  c.opened = opened = open_towns(mp)
  if "open" in mp:
    if not isinstance(mp["open"], list) or not mp["open"]:
      err("map.json: open（開放した町）は町の ID の一覧（1 つ以上）にしてください")
    else:
      for tid in mp["open"]:
        if places.get(tid, {}).get("type") != "town":
          err(f"map.json: open の {tid!r} は町の ID にしてください")
  starts = mp.get("starts")
  if not isinstance(starts, list) or not starts:
    err("map.json: starts（最初の町の候補）は町の ID の一覧（1 つ以上）にしてください")
    starts = []
  for sid in starts:
    if places.get(sid, {}).get("type") != "town":
      err(f"map.json: starts の {sid!r} は町の ID にしてください")
    elif sid not in opened:
      err(f"map.json: starts の {sid!r} は開放した町（open）にしてください")
  start = starts[0] if starts else None
  return start


def _check_places(c: _Check, area_ids: set | None):
  """map.json の places（名前・地方・座標・口入れ屋の規模）。area_ids が None なら、地方は調べない。"""
  err, places = c.err, c.places
  for pid, p in places.items():
    where = f"map.json の {pid}"
    if p.get("type") not in PLACE_TYPES:
      err(f"{where}: type は {'/'.join(PLACE_TYPES)} のどれかにしてください")
    if not p.get("name"):
      err(f"{where}: name がありません")
    # 町は、海域を地方にもてる（島の町。#669）。霊場は陸の地方だけ
    allowed = (area_ids or set()) | ((c.sea_ids or set()) if p.get("type") == "town" else set())
    if area_ids is not None and (not isinstance(p.get("area"), str) or p["area"] not in allowed):
      err(f"{where}: area（地方）は areas の ID（町なら seas の ID も）にしてください")
    for key in ("alias", "region", "text", "en"):
      if key in p and (not isinstance(p[key], str) or not p[key]):
        err(f"{where}: {key} は空でない文字列にしてください")
    if "pos" in p and not _point_ok(p["pos"]):
      err(f"{where}: pos（地図の座標）は [x, y] の数にしてください")
    if "quests_per_day" in p and (
      not isinstance(p["quests_per_day"], int)
      or isinstance(p["quests_per_day"], bool)
      or not 1 <= p["quests_per_day"] <= 50
    ):
      err(f"{where}: quests_per_day（口入れ屋の規模。高札の依頼の枠の数）は 1〜50 の整数にしてください")
    if "label" in p and p["label"] not in LABEL_SIDES:
      err(f"{where}: label（名前を置く向き）は {'/'.join(LABEL_SIDES)} のどれかにしてください")
    if p.get("type") == "town":
      if "quests_per_day" not in p:
        err(f"{where}: quests_per_day（口入れ屋の規模。高札の依頼の枠の数）を書いてください")


def _check_layout(c: _Check):
  """map.json の layout（最初に見せる範囲の大きさ・地図の全体の範囲・ベースの地図）。"""
  err, mp, places, raw = c.err, c.mp, c.places, c.raw
  layout = mp.get("layout")
  if layout is not None:
    for pid, p in places.items():  # 地図を描くなら、どの場所にも座標がいる（道の線がない道は、両端の座標を結ぶ）
      if "pos" not in p:
        err(f"map.json の {pid}: layout（地図）があるときは pos（地図の座標）を書いてください")
    if not isinstance(layout, dict) or not _point_ok(layout.get("size")):
      err("map.json: layout には size（[幅, 高さ]）を書いてください")
    else:
      w, h = layout["size"]
      bounds = layout.get("bounds")
      if bounds is not None and not (
        isinstance(bounds, list)
        and len(bounds) == 4
        and all(_num(v) for v in bounds)
        and bounds[0] <= 0
        and bounds[1] <= 0
        and bounds[2] >= w
        and bounds[3] >= h
      ):
        err(
          "map.json: layout.bounds は [x0, y0, x1, y1]（地図の全体の範囲。size の範囲 0〜幅・0〜高さを含む）にしてください"
        )
      name = layout.get("background")
      if name is not None:
        bg = raw.get("background")
        ext = Path(name).suffix.lower() if isinstance(name, str) else ""
        if not isinstance(name, str) or not name or "/" in name or "\\" in name:
          err("map.json: layout.background は world/ の中のファイル名だけを書いてください（例: map-base.svg）")
        elif ext not in BACKGROUND_TYPES:
          err(f"map.json: layout.background の形式は {'/'.join(BACKGROUND_TYPES)} のどれかにしてください")
        elif not bg or bg["bytes"] is None:
          err(f"map.json: layout.background の world/{name} がありません")
        elif len(bg["bytes"]) > BACKGROUND_MAX_BYTES:
          err(
            f"map.json: world/{name} が {len(bg['bytes']) // 1024}KB あります"
            f"（{BACKGROUND_MAX_BYTES // 1024}KB 以下にしてください。目安は 300KB 以下）"
          )


def _check_roads(c: _Check):
  """map.json の roads（種類・両端・距離・地形の割合・線）。"""
  err, places, monsters = c.err, c.places, c.monsters
  # 海域の物の怪は航路だけ（#347）
  homes = {(m.get("area"), m.get("terrain")) for m in monsters.values() if "sea" not in m}
  sea_homes = {m.get("sea") for m in monsters.values() if "sea" in m}
  for i, r in enumerate(c.roads):
    where = f"map.json の roads[{i}]"
    kind = r.get("kind", "land")
    if kind not in ROAD_KINDS:
      err(f"{where}: kind は {'/'.join(ROAD_KINDS)} のどれかにしてください")
      continue
    for end in ("from", "to"):
      if r.get(end) not in places:
        err(f"{where}: {end} の {r.get(end)!r} が places にありません")
    if r.get("from") == r.get("to"):
      err(f"{where}: 同じ場所どうしをつないでいます")
    ends = sorted(str(places.get(r.get(e), {}).get("type") or "") for e in ("from", "to"))
    if kind == "trail" and ends != ["dungeon", "town"]:
      err(f"{where}: 霊場への道（trail）は町と霊場を結んでください")
    if kind != "trail" and ends != ["town", "town"]:
      err(f"{where}: 陸路・航路は町どうしを結んでください")
    if "closed" in r and not isinstance(r["closed"], bool):
      err(f"{where}: closed（両端を開放していても閉じておく道）は true / false にしてください")
    if not isinstance(r.get("distance"), int) or r["distance"] < 1:
      err(f"{where}: distance（移動にかかる行動回数）は 1 以上の整数にしてください")
    if kind == "sea" and c.sea_ids is not None and r.get("sea") not in c.sea_ids:
      err(f"{where}: 航路には sea（海域。map.json の seas の ID）を書いてください")
    elif kind != "sea" and "sea" in r:
      err(f"{where}: sea（海域）は航路にだけ書いてください")
    terrain = r.get("terrain")
    if (
      kind == "trail" and terrain is None
    ):  # 霊場への山道の地形は、主の依頼の行き帰りの物の怪に使う（#606）。なくてもよい
      pass
    elif not _weights_ok(terrain) or any(t not in TERRAINS for t, _ in terrain):
      err(f"{where}: terrain は [地形, 正の重み] の一覧にしてください（地形は {'/'.join(TERRAINS)}）")
    elif "sea" in r:
      if any(t != "sea" for t, _ in terrain):  # 航路は海域の物の怪だけが出るので、地形も海だけ（#347）
        err(f"{where}: 海域（sea）を書いた航路の terrain は sea だけにしてください")
      if r["sea"] not in sea_homes:
        err(f"{where}: 海域（{r['sea']}）に、道の物の怪がいません（monsters.json の sea）")
    elif not {(places.get(r.get(e), {}).get("area"), t) for e in ("from", "to") for t, _ in terrain} & homes:
      err(f"{where}: 両端の町の地方に、terrain のどの地形にも住む物の怪がいません（monsters.json）")
    path = r.get("path")
    if path is not None and (not isinstance(path, list) or len(path) < 2 or not all(_point_ok(p) for p in path)):
      err(f"{where}: path（地図に描く線）は [x, y] の一覧（2 点以上）にしてください")


def _check_connectivity(c: _Check, start: str | None):
  """最初の町から、開放した町すべてに陸路・航路で行けるか。"""
  err, places, opened = c.err, c.places, c.opened
  if start in places:
    adj: dict = {pid: set() for pid in places}
    for r in c.roads:
      if (
        r.get("kind", "land") != "trail"
        and r.get("from") in places
        and r.get("to") in places
        and road_open(r, opened, places)
      ):
        adj[r["from"]].add(r["to"])
        adj[r["to"]].add(r["from"])
    seen, todo = {start}, [start]
    while todo:
      for nxt in adj[todo.pop()] - seen:
        seen.add(nxt)
        todo.append(nxt)
    for pid in sorted(opened - seen):
      err(f"map.json: {pid} に最初の町から行けません（開放した町どうしの陸路・航路がつながっていません）")


def _check_monster_drafts(c: _Check, area_ids: set | None):
  """monsters.json の drafts（出番待ちの大物・主。#421）。名前を取っておく一覧で、world の monsters には入れない
  （道・依頼・霊場・サイトに出ない）。出すときに、能力・依頼・報酬を決める。"""
  err, places, monsters = c.err, c.places, c.monsters
  drafts = c.raw.get("monster_drafts", [])
  if not isinstance(drafts, list):
    err("monsters.json: drafts は、辞書の一覧にしてください")
    return
  homes = (area_ids or set()) | (c.sea_ids or set())
  names = {m.get("name") for m in monsters.values()}
  seen: set = set()
  for i, d in enumerate(drafts):
    if not isinstance(d, dict):
      err(f"monsters.json の drafts[{i}]: 辞書にしてください")
      continue
    did = d.get("id")
    where = f"monsters.json の drafts の {did}" if isinstance(did, str) and did else f"monsters.json の drafts[{i}]"
    if not isinstance(did, str) or not did or did in monsters or did in seen:
      err(f"{where}: id は、monsters・drafts のほかの物の怪と重ならない文字列にしてください")
    if not isinstance(d.get("name"), str) or not d["name"] or d["name"] in names:
      err(f"{where}: name は、ほかの物の怪と重ならない名前にしてください")
    seen.add(did if _hashable(did) else None)
    names.add(d.get("name") if _hashable(d.get("name")) else None)
    if d.get("kind") not in ("elite", "boss"):
      err(f"{where}: kind は elite（大物）か boss（主）にしてください")
    home = d.get("home") if _hashable(d.get("home")) else None
    if "home" in d and area_ids is not None and home not in homes:
      err(f"{where}: home（もとの地方・海域）は map.json の areas か seas の ID にしてください")
    elif home is not None and (home in (c.sea_ids or set())) != (d.get("terrain") == "sea"):
      err(f"{where}: terrain は、home が海域なら sea、地方なら sea 以外にしてください")
    dungeon = d.get("dungeon") if _hashable(d.get("dungeon")) else None
    if "dungeon" in d and (d.get("kind") != "boss" or places.get(dungeon, {}).get("type") != "dungeon"):
      err(f"{where}: dungeon は主（kind が boss）だけに、霊場の ID で書いてください")
    if d.get("terrain") not in TERRAINS:
      err(f"{where}: terrain は {'/'.join(TERRAINS)} のどれかにしてください")


def _check_monsters(c: _Check, area_ids: set | None):
  """monsters.json の物の怪（名前・型・地形・地方か海域）。生息地（地方・海域 × 地形）ごとに、型の違う 8 種にする。
  area_ids が None（map.json に areas がない）なら、地方は調べない。"""
  err, places, monsters, types = c.err, c.places, c.monsters, c.types
  area_terrains: dict = {}  # 地方ごとの、町につながる陸路・航路の地形（開放していない道も入れる）
  for r in c.roads:
    if r.get("kind", "land") != "trail" and _weights_ok(r.get("terrain")):
      for e in ("from", "to"):
        area_terrains.setdefault(places.get(r.get(e), {}).get("area"), set()).update(t for t, _ in r["terrain"])
  habitats: dict = {}
  for mid, m in monsters.items():
    where = f"monsters.json の {mid}"
    if not m.get("name"):
      err(f"{where}: name がありません")
    if m.get("type") not in types:
      err(f"{where}: type は season.json の types の ID（{'/'.join(types)}）にしてください")
    if m.get("terrain") not in TERRAINS:
      err(f"{where}: terrain は {'/'.join(TERRAINS)} のどれかにしてください")
    if "sea" in m:  # 海域の物の怪（#347。航路だけに出る）
      if c.sea_ids is not None and m["sea"] not in c.sea_ids:
        err(f"{where}: sea（航路で出会う海域）は map.json の seas の ID にしてください")
      if "area" in m:
        err(f"{where}: area と sea の両方は書けません（海の物の怪は sea だけ）")
      if m.get("terrain") != "sea":
        err(f"{where}: 海域の物の怪の terrain は sea にしてください")
    elif c.sea_ids is not None and m.get("terrain") == "sea":
      err(f"{where}: 海に住む物の怪は、地方（area）ではなく海域（sea）に入れてください（#347）")
    elif area_ids is not None and m.get("area") not in area_ids:
      err(f"{where}: area（道で出会う地方）は map.json の areas の ID にしてください")
    elif m.get("terrain") in TERRAINS and m.get("terrain") not in area_terrains.get(m.get("area"), set()):
      err(
        f"{where}: terrain の {m['terrain']!r} は、その地方（{m.get('area')}）の町につながる陸路・航路にない地形です"
        "（その地方にある地形の物の怪にしてください）"
      )
    if "text" in m and (not isinstance(m["text"], str) or not m["text"]):
      err(f"{where}: text は空でない文字列にしてください")
    habitats.setdefault((m.get("sea", m.get("area")), m.get("terrain")), []).append(m.get("type"))
  for (home, terrain), kinds in habitats.items():
    if sorted(map(str, kinds)) != sorted(types):
      err(f"monsters.json: 生息地（{home}・{terrain}）の物の怪は、型（types）を 1 種ずつ {len(types)} 種にしてください")


def _check_quest_reward(c: _Check):
  """quests.json の reward（依頼のお金。討伐 = action × 3 行動 + kill × 倒す数、配達 = action × 距離 × 危なさの倍率、護衛 = escort × 距離）。"""
  err, raw = c.err, c.raw
  base = raw.get("quest_reward")
  if not isinstance(base, dict) or not all(_num(base.get(k)) for k in QUEST_REWARD_KEYS):
    err(
      "quests.json: reward は {action（1 行動あたりのお金）, kill（討伐の 1 体あたりのお金）, "
      "escort（護衛の 1 行動あたりのお金）} にしてください"
    )
  elif any(base[k] < 0 for k in QUEST_REWARD_KEYS):
    err(f"quests.json: reward の {'・'.join(QUEST_REWARD_KEYS)} は 0 以上にしてください")


def _check_quest_templates(c: _Check):
  """quests.json の共通の依頼（templates）。"""
  err, raw = c.err, c.raw
  for q in raw["quests"]:
    where = f"quests.json の {q.get('id')}"
    if q.get("type") not in QUEST_TYPES:
      err(f"{where}: type は {'/'.join(QUEST_TYPES)} のどれかにしてください")
    if not _num_ok(q.get("weight")):
      err(f"{where}: weight は正の数にしてください")
    if q.get("type") == "hunt" and not _range_ok(q.get("count")):
      err(f"{where}: count は [最小, 最大]（1 以上）にしてください")
  if not raw["quests"]:
    err("quests.json: 共通の依頼（templates）を 1 つ以上書いてください（高札の空いた枠に入る）")


def _check_deliveries(c: _Check):
  """quests.json の deliveries（配達の危なさ・荷物）。"""
  err, places, raw = c.err, c.places, c.raw
  # 配達（quests.json の deliveries）: 危なさごとの物の怪の強さの倍率・説明の文、町ごとの荷物
  if any(q.get("type") == "deliver" for q in raw["quests"]):
    deliveries_ok(raw.get("deliveries"), places, err)


def _check_escorts(c: _Check):
  """quests.json の escorts（護衛で送る人と、頼み方の文。#761）。"""
  raw = c.raw
  if not any(q.get("type") == "escort" for q in raw["quests"]):
    return
  es = raw.get("escorts") if isinstance(raw.get("escorts"), dict) else {}
  who, texts = es.get("who"), es.get("texts")
  if not isinstance(who, list) or not who or not all(isinstance(x, str) and x for x in who):
    c.err("quests.json: escorts の who（護衛で送る人）は文字列の一覧（1 つ以上）にしてください")
  if (
    not isinstance(texts, list)
    or not texts
    or not all(isinstance(t, str) and "{who}" in t and "{to}" in t and format_ok(t, who="x", to="x") for t in texts)
  ):
    c.err("quests.json: escorts の texts は {who} と {to} を入れた文の一覧にしてください（ほかの {…} は使えない）")


def _check_hunt_texts(c: _Check):
  """quests.json の hunts（討伐の説明の文）。"""
  err, places, raw = c.err, c.places, c.raw
  # 討伐の説明（quests.json の hunts）: 町ごとの困りごとと、倒す数の段階ごとの頼み方（少ない順）
  hs = raw.get("hunts")
  if hs is not None:
    hp, ht = (hs.get("places"), hs.get("texts")) if isinstance(hs, dict) else (None, None)
    if not isinstance(hp, dict) or not all(
      isinstance(v, list) and all(isinstance(x, str) and x for x in v) for v in hp.values()
    ):
      err("quests.json: hunts の places は {町の ID か _any: [困りごと, ...]} にしてください")
    else:
      for key in hp:
        if key != "_any" and key not in places:
          err(f"quests.json: hunts の places の {key!r} は map.json にない場所です")
    if not isinstance(ht, list) or not all(
      isinstance(x, list)
      and x
      and all(
        isinstance(t, str) and "{monster}" in t and "{place}" in t and format_ok(t, place="x", monster="x", count=1)
        for t in x
      )
      for x in ht
    ):
      err(
        "quests.json: hunts の texts は倒す数の段階ごと（少ない順）に、{place} と {monster} を入れた文の一覧にしてください"
        "（ほかに使えるのは {count} だけ）"
      )


def _check_town_quests(c: _Check):
  """quests.json の towns（町の依頼）。"""
  err, places, monsters, opened, raw = c.err, c.places, c.monsters, c.opened, c.raw
  # 町の依頼: 討伐は町から出る道（陸路・航路）と、その道に出る物の怪。配達・護衛は別の町へ
  road_foes = {}
  for r in c.roads:
    if r.get("kind", "land") != "trail" and road_open(r, opened, places):
      foes = {mid for mid, _ in road_monsters(r, places, list(monsters.values()))}
      road_foes[(r.get("from"), r.get("to"))] = road_foes[(r.get("to"), r.get("from"))] = foes
  town_quests = raw.get("town_quests") or {}
  if not isinstance(town_quests, dict):
    err("quests.json: towns は {町の ID: 依頼の一覧} にしてください")
    town_quests = {}
  seen_ids = [q.get("id") for q in raw["quests"]]
  for tid, qs in town_quests.items():
    if places.get(tid, {}).get("type") != "town":
      err(f"quests.json の towns: {tid!r} は町の ID にしてください")
      continue
    if tid not in opened:
      err(f"quests.json の towns: {tid!r} は開放した町（open）ではありません（依頼は開放した町だけに書いてください）")
      continue
    for q in qs if isinstance(qs, list) else []:
      where = f"quests.json の {tid} の {q.get('id')}"
      if not q.get("id") or q["id"] in seen_ids:
        err(f"{where}: id が空か重複しています")
      seen_ids.append(q.get("id"))
      if not q.get("name"):
        err(f"{where}: name がありません")
      to = q.get("to")
      if q.get("type") == "hunt":
        if (tid, to) not in road_foes:
          err(f"{where}: to の {to!r} は、{tid} から陸路・航路で直接つながる開放した町にしてください")
        elif q.get("monster") not in road_foes[(tid, to)]:
          err(f"{where}: monster の {q.get('monster')!r} は、その道に出る物の怪にしてください")
        if not isinstance(q.get("count"), int) or q["count"] < 1:
          err(f"{where}: count は 1 以上の整数にしてください")
      elif q.get("type") in ("deliver", "escort"):
        if to == tid or to not in opened:
          err(f"{where}: to は開放した別の町の ID にしてください")
      else:
        err(f"{where}: type は {'/'.join(QUEST_TYPES)} のどれかにしてください")


def _run(c: _Check, check, *args):
  """検査を 1 つ動かす。形の検査で拾えなかった想定外のデータで落ちても、スタックトレースにせず、
  どの検査かを添えた誤りとして知らせる（そのあとの検査は続ける）。落ちたときは None を返す。"""
  try:
    return check(c, *args)
  except Exception as e:  # noqa: BLE001
    label = (check.__doc__ or check.__name__).split("。")[0]
    c.err(f"{label}: データの形が想定と違うため、調べきれませんでした（{type(e).__name__}: {e}）")
    return None


def _num_ok(value, low: float = 0.0) -> bool:
  """low より大きい有限の数（真偽値は数にしない。JSON の Infinity・NaN も通さない）。
  小数にできないほど大きな整数（400 桁ほど）も通さない。計算に使えず、math.isfinite も OverflowError になるため（#460）。"""
  return _num(value) and value > low


def _check_combat(c: _Check):
  """season.json の combat（戦いの計算の係数と、総当たりの番付の戦う回数）。"""
  err, combat = c.err, c.season.get("combat")
  if not isinstance(combat, dict):
    err("season.json: combat がありません（coef と duel_bouts）")
    return
  coef = combat.get("coef")
  keys = list(battle.DEFAULT_COEF)
  zero_ok = ("taunt",)  # 0 でもよい係数（大物・主の狙い。0 ならランダム。#586）

  def ok(k: str) -> bool:
    v = coef.get(k)
    return _num_ok(v) or (k in zero_ok and _num(v) and v == 0)

  if not isinstance(coef, dict) or set(coef) != set(keys) or any(not ok(k) for k in keys):
    err(f"season.json: combat.coef には {'・'.join(keys)}（正の数。taunt は 0 でもよい）を書いてください")
  elif coef["dt"] >= coef["time_limit"]:
    err("season.json: combat.coef の dt（時間の刻み）は time_limit（時間切れ）より小さくしてください")
  elif coef["dt"] >= coef["party_time_limit"]:
    err(
      "season.json: combat.coef の dt（時間の刻み）は party_time_limit（何人かで戦うときの時間切れ）より小さくしてください"
    )
  standards = combat.get("standards")
  if not isinstance(standards, dict) or set(standards) != set(ENEMY_KINDS):
    err(f"season.json: combat.standards には {'・'.join(ENEMY_KINDS)}（強さの作り方の基準）を書いてください")
  else:
    for kind, v in standards.items():
      ok = (
        isinstance(v, dict)
        and set(v) - {"stat_max", "key_min", "other_max"}
        == {"name", "size", "total", "measure", "target" if kind == "monster" else "best"}
        and _num_ok(v["total"])
        and ("stat_max" not in v or (type(v["stat_max"]) is int and v["stat_max"] * len(battle.STATS) >= v["total"]))
        and ("key_min" in v) == ("other_max" in v)
        and (
          "key_min" not in v
          or (
            type(v["key_min"]) is int
            and type(v["other_max"]) is int
            and 0 <= v["other_max"] < v["key_min"] <= v.get("stat_max", v["total"])
            and 2 * v["key_min"]
            <= v["total"]
            <= 2 * v.get("stat_max", v["total"]) + (len(battle.STATS) - 2) * v["other_max"]
          )
        )
        and isinstance(v["name"], str)
        and v["name"]
        and type(v["size"]) is int
        and v["size"] == 1  # 大物・主も 1 人で挑む（#726）
        and v["measure"] in MEASURES
        and (kind != "monster" or (_num_ok(v["target"]) and v["target"] < 1))
        and (kind == "monster" or (v["measure"] == "win" and _num_ok(v["best"]) and v["best"] < 1))
      )
      if not ok:
        aim = (
          "target（全体の平均の目安。0〜1）"
          if kind == "monster"
          else "best（いちばん勝てる組の勝つ割合の目安。0〜1。measure は win）"
        )
        err(
          f"season.json: combat.standards.{kind} は {{name（呼び名）, size（挑む人数。1）, total（能力の合計。正の数）, "
          f"measure（{' か '.join(MEASURES)}）, {aim}}} にしてください（stat_max（能力 1 つの上限。整数で、"
          f"× {len(battle.STATS)} が total に届く値）と、key_min・other_max（型の要の 2 つの下限と、それ以外の上限。"
          "2 つそろえて書く整数で、その条件で total を配りきれる値）は書いても書かなくてもよい）"
        )
  fights = combat.get("standard_fights")
  if type(fights) is not int or not 100 <= fights <= 1_000_000:
    err(
      "season.json: combat.standard_fights（強さを測るときに、全組み合わせ合わせて戦う回数）は 100〜1000000 の整数にしてください"
    )
  _check_party(c, combat.get("party"))
  bouts = combat.get("duel_bouts")
  if type(bouts) is not int or not 1 <= bouts <= 20:
    err("season.json: combat.duel_bouts（番付の総当たりで、1 組が戦う回数）は 1〜20 の整数にしてください")


def _check_party(c: _Check, party) -> None:
  """season.json の combat.party（大物・主の依頼の出し方と報酬）。"""
  err = c.err
  if not isinstance(party, dict) or set(party) != {"elite", "boss"}:
    err("season.json: combat.party には elite（大物）と boss（主）の依頼の決まりを書いてください")
    return
  need = {
    "elite": {"post_chance", "bid_win", "steps", "reward"},
    "boss": {"wake_after", "open_days", "bid_win", "steps", "reward"},
  }
  for kind, v in party.items():
    where = f"season.json: combat.party.{kind}"
    if not isinstance(v, dict) or set(v) != need[kind]:
      err(f"{where} には {'・'.join(sorted(need[kind]))} を書いてください")
      continue
    if "post_chance" in v and not (_num(v["post_chance"]) and 0 < v["post_chance"] <= 1):
      err(f"{where}.post_chance は 0 より大きく 1 以下の数にしてください")
    if not (_num(v["bid_win"]) and 0 <= v["bid_win"] <= 1):
      err(f"{where}.bid_win（望むのに要る、試しに戦って勝つ割合。#749）は 0〜1 の数にしてください")
    for key in ("wake_after", "open_days"):
      if key in v and (type(v[key]) is not int or v[key] < 1):
        err(f"{where}.{key} は 1 以上の整数にしてください")
    steps = v["steps"]
    trail = kind == "boss"  # 主の行き帰りは、霊場への山道の道のり（"trail"）にもできる（#686）

    if (
      not isinstance(steps, list)
      or [p[0] if isinstance(p, list) and p else None for p in steps] != ["go", "fight", "back"]
      or not all(len(p) == 2 and ((type(p[1]) is int and p[1] >= 1) or (trail and p[1] == "trail")) for p in steps)
      or steps[1][1] != 1
    ):
      what = '行動 か "trail"（霊場への山道の道のり）' if trail else "行動"
      err(f'{where}.steps は [["go", {what}], ["fight", 1], ["back", {what}]] にしてください')
    reward = v["reward"]
    if (
      not isinstance(reward, dict)
      or set(reward) != {"gold"}
      or type(reward.get("gold")) is not int
      or reward["gold"] < 0
    ):
      err(
        f"{where}.reward は {{gold（お金。0 以上の整数）}} にしてください（褒美はお金だけ。はじめて討つと型の能力が上がる。#574・#703）"
      )


def _check_party_foes(c: _Check):
  """monsters.json の elites（大物。町ごとに 1 体まで）と bosses（主。霊場ごとに 1 体、地方ごとに 1 体まで）。"""
  err, places, monsters = c.err, c.places, c.monsters
  types = c.season.get("types") if isinstance(c.season.get("types"), dict) else {}
  names = {m.get("name") for m in monsters.values()}
  ids: set = set(monsters)
  towns: set = set()
  areas: set = set()
  for key in ("elites", "bosses"):
    for i, m in enumerate(c.raw.get(key) or []):
      mid = m.get("id")
      where = f"monsters.json の {key} の {mid}" if isinstance(mid, str) and mid else f"monsters.json の {key}[{i}]"
      if not isinstance(mid, str) or not mid or mid in ids:
        err(f"{where}: id は、ほかの物の怪と重ならない文字列にしてください")
      ids.add(mid)
      for k in ("name", "quest"):
        if not isinstance(m.get(k), str) or not m[k]:
          err(f"{where}: {k}（{'名前' if k == 'name' else '依頼の名前'}）を書いてください")
      if m.get("name") in names:
        err(f"{where}: name は、ほかの物の怪と重ならない名前にしてください")
      names.add(m.get("name") if _hashable(m.get("name")) else None)
      if "text" in m and not isinstance(m["text"], str):
        err(f"{where}: text は文字列にしてください")
      if m.get("type") not in types:
        err(f"{where}: type は season.json の types の型にしてください")
      _check_foe_stats(c, where, m, "elite" if key == "elites" else "boss")
      town = m.get("town")
      if places.get(town, {}).get("type") != "town":
        err(f"{where}: town（依頼を出す町）は町の ID にしてください")
      if key == "elites":
        if town in towns:
          err(f"{where}: 大物は 1 つの町に 1 体までです（{town}）")
        towns.add(town)
      else:
        dungeon = m.get("dungeon")
        if places.get(dungeon, {}).get("type") != "dungeon":
          err(f"{where}: dungeon は霊場の ID にしてください")
        else:
          area = places[dungeon].get("area")
          if places.get(town, {}).get("area") != area:
            err(f"{where}: town は、霊場と同じ地方の町にしてください")
          if area in areas:
            err(f"{where}: 主は 1 つの地方に 1 体までです（{area}）")
          areas.add(area)
          if not any(
            r.get("kind") == "trail" and r.get("closed") is not True and {r.get("from"), r.get("to")} == {town, dungeon}
            for r in c.roads
          ):
            err(
              f"{where}: town と dungeon は、閉じていない霊場への山道（map.json の roads の kind が trail）でつないでください"
            )


def _check_foe_stats(c: _Check, where: str, m: dict, kind: str) -> None:
  """大物・主の能力（monsters.json の stats。1 体ずつ固定で書く。#726）: 8 つの能力がそろった正の整数で、合計が
  combat.standards の total と同じで、stat_max 以下、型の条件（types_of・key_min・other_max）に合うこと。"""
  err, stats = c.err, m.get("stats")
  names = {k: f"{battle.STAT_NAMES[k]}（{k}）" for k in battle.STATS}
  if not isinstance(stats, dict):
    err(f"{where}: stats（能力）に {'・'.join(battle.STATS)} の 8 つを、正の整数で書いてください")
    return
  missing = [names[k] for k in battle.STATS if k not in stats]
  extra = sorted((str(k) for k in stats if k not in battle.STATS), key=str)
  bad = [names[k] for k in battle.STATS if k in stats and (type(stats[k]) is not int or stats[k] <= 0)]
  if missing:
    err(f"{where}: stats に {'・'.join(missing)} がありません")
  if extra:
    err(f"{where}: stats の {'・'.join(extra)} は能力ではありません")
  if bad:
    err(f"{where}: stats の {'・'.join(bad)} は正の整数にしてください")
  if missing or extra or bad:
    return
  combat = c.season.get("combat")
  std = (
    combat.get("standards", {}).get(kind)
    if isinstance(combat, dict) and isinstance(combat.get("standards"), dict)
    else None
  )
  if not isinstance(std, dict):  # 基準の誤りは _check_combat が知らせる
    return
  total = sum(stats.values())
  if _num(std.get("total")) and total != std["total"]:
    err(f"{where}: stats の合計 {total} が、season.json の combat.standards.{kind}.total（{std['total']:g}）と違います")
  cap = std.get("stat_max")
  if type(cap) is int:
    over = [names[k] for k in battle.STATS if stats[k] > cap]
    if over:
      err(f"{where}: stats の {'・'.join(over)} が stat_max（{cap}）を超えています")
  tid = m.get("type")
  try:
    keys = key_stats(c.season, tid)
    fits = tid in types_of(c.season, stats)
  except (AttributeError, IndexError, KeyError, TypeError):  # 型・type_rule の誤りは、ほかの検査が知らせる
    return
  if not fits:
    err(
      f"{where}: stats が型 {tid} に当てはまりません（型の要の {'・'.join(names[k] for k in keys)} が、どちらも"
      f"能力の上位 {c.season['type_rule']['top']} つに入るようにしてください）"
    )
  if type(std.get("key_min")) is int and type(std.get("other_max")) is int:
    low = [names[k] for k in keys if stats[k] < std["key_min"]]
    high = [names[k] for k in battle.STATS if k not in keys and stats[k] > std["other_max"]]
    if low:
      err(f"{where}: stats の型の要の {'・'.join(low)} が key_min（{std['key_min']}）より小さいです")
    if high:
      err(f"{where}: stats の {'・'.join(high)} が other_max（{std['other_max']}）を超えています")


def _check_keys(c: _Check):
  """知らないキー（KNOWN_KEYS にないもの）。消した項目や書き間違いを、黙って無視しないで知らせる（#629）。"""
  err, raw, season, mp = c.err, c.raw, c.season, c.mp

  def known(where: str, obj, kind: str) -> None:
    if isinstance(obj, dict):
      for key in sorted(set(obj) - set(KNOWN_KEYS[kind]), key=str):
        err(f"{where}: {key} は書けません")

  def named(file: str, group: str, i: int, row) -> str:
    """一覧の行の場所（ID があれば ID、なければ番号）。"""
    rid = row.get("id") if isinstance(row, dict) else None
    return f"{file} の {group} の {rid}" if isinstance(rid, str) and rid else f"{file} の {group}[{i}]"

  known("season.json", season, "season")
  for key in ("hero", "prep", "inn", "potion", "type_rule", "road_events", "urgent", "skills", "dojo", "combat"):
    known(f"season.json の {key}", season.get(key), key)
  events = season.get("road_events")
  for name, table in (events if isinstance(events, dict) else {}).items():
    if name in ROAD_EVENTS and isinstance(table, dict):
      for key in sorted(set(table) - set(ROAD_EVENTS[name]), key=str):
        err(f"season.json の road_events の {name}: {key} は書けません")
  for tid, t in (season.get("types") if isinstance(season.get("types"), dict) else {}).items():
    known(f"season.json の types の {tid}", t, "type")
  known("map.json", mp, "map.json")
  known("map.json の layout", mp.get("layout"), "layout")
  for group in ("areas", "seas"):
    for i, a in enumerate(_rows(mp.get(group))):
      known(f"map.json の {group}[{i}]", a, "area")
  for i, p in enumerate(_rows(mp.get("places"))):
    known(named("map.json", "places", i, p), p, "place")
  for i, r in enumerate(_rows(mp.get("roads"))):
    known(f"map.json の roads[{i}]", r, "road")
  file_keys = raw.get("file_keys")
  for file in ("monsters.json", "quests.json"):
    keys = file_keys.get(file) if isinstance(file_keys, dict) else None
    known(file, dict.fromkeys(k for k in keys if _hashable(k)) if isinstance(keys, list) else None, file)
  for key, kind in (("monsters", "monster"), ("monster_drafts", "draft"), ("elites", "elite"), ("bosses", "boss")):
    group = "drafts" if key == "monster_drafts" else key
    for i, m in enumerate(_rows(raw.get(key))):
      known(named("monsters.json", group, i, m), m, kind)
  for i, q in enumerate(_rows(raw.get("quests"))):
    known(named("quests.json", "templates", i, q), q, "template")
  towns = raw.get("town_quests")
  for tid, qs in (towns if isinstance(towns, dict) else {}).items():
    for i, q in enumerate(_rows(qs)):
      known(named("quests.json", f"towns の {tid}", i, q), q, "town_quest")
  known("quests.json の reward", raw.get("quest_reward"), "reward")
  dv = raw.get("deliveries")
  known("quests.json の deliveries", dv, "deliveries")
  for i, dg in enumerate(_rows(dv.get("dangers") if isinstance(dv, dict) else None)):
    known(f"quests.json の deliveries の dangers[{i}]", dg, "danger")
  known("quests.json の escorts", raw.get("escorts"), "escorts")
  known("quests.json の hunts", raw.get("hunts"), "hunts")


def validate(raw: dict) -> list[str]:
  """データの誤りの一覧（空なら問題なし）。データがどんな形でも、例外ではなく誤りの一覧を返す。"""
  c = _Check(raw)
  _check_shape(c)
  if c.errors:  # 形が違うと、ほかの検査は前提が崩れる。先に形を直してもらう
    return c.errors
  _run(c, _check_ids)
  _run(c, _check_season)
  _run(c, _check_types)
  _run(c, _check_skills)
  _run(c, _check_tactics)
  area_ids = _run(c, _check_areas)
  _run(c, _check_seas, area_ids)
  start = _run(c, _check_open_and_starts)
  _run(c, _check_places, area_ids)
  _run(c, _check_layout)
  _run(c, _check_roads)
  _run(c, _check_connectivity, start)
  _run(c, _check_dojo, area_ids)
  _run(c, _check_blessings, area_ids)
  _run(c, _check_roles)
  _run(c, _check_monsters, area_ids)
  _run(c, _check_monster_drafts, area_ids)
  _run(c, _check_party_foes)
  _run(c, _check_quest_reward)
  _run(c, _check_quest_templates)
  _run(c, _check_deliveries)
  _run(c, _check_escorts)
  _run(c, _check_hunt_texts)
  _run(c, _check_town_quests)
  _run(c, _check_combat)
  _run(c, _check_keys)
  return c.errors


# ---- 組み立て -------------------------------------------------------------------------
def background_uri(bg: dict | None) -> str | None:
  """ベースの地図を、SVG に埋め込める data URI にする（GitHub は SVG の中から別のファイルを読めないため）。"""
  if not bg or bg["bytes"] is None:
    return None
  mime = BACKGROUND_TYPES[Path(bg["name"]).suffix.lower()]
  return f"data:{mime};base64,{base64.b64encode(bg['bytes']).decode()}"


def road_monsters(road: dict, places: dict, monsters: list[dict]) -> list[tuple[str, float]]:
  """道に出る物の怪と重み。陸路は、両端の町の地方（#265）の物の怪のうち、道の地形に住む物の怪（#267）。
  地方をまたぐ道は、どちらの地方も半分ずつ（道の地形に住む物の怪のいない地方は入れない）。地方の中は、道の地形の割合を
  （その地方の物の怪が住む地形だけで分け直して）、その地形の物の怪の数で分ける。
  航路（sea を書いた道）は、その海域の物の怪だけを同じ重みで（両端の町の地方からは選ばない。#347）。terrain の形が崩れていれば空。"""
  if not _weights_ok(road.get("terrain")):
    return []
  if road.get("sea") is not None:
    ids = [m["id"] for m in monsters if m.get("sea") == road["sea"]]
    return [(mid, 1 / len(ids)) for mid in ids]
  homes: dict = {}  # (地方, 地形) → 物の怪（海域の物の怪は陸路には出ない）
  for m in monsters:
    if "sea" not in m:
      homes.setdefault((m.get("area"), m.get("terrain")), []).append(m["id"])
  areas = [
    a
    for a in dict.fromkeys(places.get(road.get(e), {}).get("area") for e in ("from", "to"))
    if any((a, t) in homes for t, _ in road["terrain"])
  ]
  pool = []
  for area in areas:
    here = [(t, w) for t, w in road["terrain"] if (area, t) in homes]
    total = sum(w for _, w in here)
    for t, w in here:
      pool += [(mid, w / total / len(areas) / len(homes[(area, t)])) for mid in homes[(area, t)]]
  return pool


def format_ok(text: str, **values) -> bool:
  """説明の文に、values のほかの {…} がなく、{ } の書き方が正しいか（依頼を作るときに落ちないように）。"""
  try:
    text.format(**values)
  except (KeyError, IndexError, ValueError):
    return False
  return True


def deliveries_ok(dv, places: dict, err) -> None:
  """quests.json の deliveries を確かめる（誤りは err に渡す）。"""
  if not isinstance(dv, dict):
    err("quests.json: deliveries（配達の危なさ・荷物）を書いてください")
    return
  dangers = dv.get("dangers")
  if not isinstance(dangers, list) or not dangers:
    err("quests.json: deliveries の dangers（危なさの段階）を 1 つ以上書いてください")
    dangers = []
  for n, dg in enumerate(dangers):
    where = f"quests.json の deliveries の dangers[{n}]"
    if not isinstance(dg, dict) or not _num_ok(dg.get("power")):
      err(f"{where}: power（運ぶあいだに出会う物の怪の強さの倍率。正の数）を書いてください")
    texts = dg.get("texts") if isinstance(dg, dict) else None
    if (
      not isinstance(texts, list)
      or not texts
      or not all(
        isinstance(t, str) and "{cargo}" in t and "{to}" in t and format_ok(t, cargo="x", to="x") for t in texts
      )
    ):
      err(f"{where}: texts は {{cargo}} と {{to}} を入れた文の一覧にしてください（ほかの {{…}} は使えない）")
  cargo = dv.get("cargo")
  if not isinstance(cargo, dict) or "_any" not in cargo:
    err("quests.json: deliveries の cargo に、どの町でも使う荷物（_any）を書いてください")
    return
  for key, lists in cargo.items():
    where = f"quests.json の deliveries の cargo の {key}"
    if key != "_any" and key not in places:
      err(f"{where}: {key!r} は map.json にない場所です")
    if (
      not isinstance(lists, list)
      or len(lists) != len(dangers)
      or not all(isinstance(x, list) and all(isinstance(c, str) and c for c in x) for x in lists)
    ):
      err(f"{where}: 危なさの段階ごと（{len(dangers)} 個）に、荷物の名前の一覧を書いてください")
    elif key == "_any" and not all(lists):
      err(f"{where}: どの危なさにも、荷物を 1 つ以上書いてください")


def _num(v) -> bool:
  """有限の数（真偽値は数にしない）。JSON の Infinity・NaN と、小数にできないほど大きな整数も通さない（#460）。"""
  if not isinstance(v, (int, float)) or isinstance(v, bool):
    return False
  try:
    return math.isfinite(v)
  except OverflowError:
    return False


def half_up(x: float) -> int:
  """四捨五入（0.5 は切り上げ。Python の round は 0.5 を偶数に寄せるので使わない）。"""
  return math.floor(x + 0.5)


DEAL_TRIES = 1000  # 敵の能力を、型の条件に合うまで配り直す回数の上限（合わなければ、型の基準値をのばしたもの）


def deal_shares(total: float, cap: float, rng: random.Random) -> list[float]:
  """合計 total を 8 つの能力に、乱数 rng で配った値（小数）。能力ごとの重みはガンマ分布（形 2）で、平均は total / 8。
  1 つの能力は cap まで。超えた分は、上限に届いていない能力に、重みの割合で配り直す。"""
  weights = [rng.gammavariate(2.0, 1.0) for _ in battle.STATS]
  shares = [0.0] * len(weights)
  free = set(range(len(weights)))  # まだ上限に届いていない能力
  left = float(total)
  while free and left > 1e-9:
    w = sum(weights[i] for i in free)
    for i in free:
      shares[i] += left * weights[i] / w
    left = sum(max(0.0, x - cap) for x in shares)
    for i in [i for i in free if shares[i] >= cap]:
      shares[i] = float(cap)
      free.discard(i)
  return shares


def whole_stats(shares: list[float], total: int, cap: float) -> dict[str, int]:
  """deal_shares の値を整数にした能力（合計はちょうど total）。端数の大きい順に 1 ずつ足す（上限の能力には足さない）。"""
  out = [math.floor(x) for x in shares]
  short = [i for i in sorted(range(len(out)), key=lambda i: (out[i] - shares[i], i)) if out[i] + 1 <= cap]
  for i in short[: total - sum(out)]:
    out[i] += 1
  return dict(zip(battle.STATS, out, strict=True))


def stat_cap(season: dict, total: float, kind: str | None = None) -> float:
  """敵の種類 kind の能力 1 つの上限: combat.standards の stat_max。書いていなければ（kind がなければ）、
  hero.stat_max を合計 total の比でのばした値。"""
  std = season["combat"]["standards"].get(kind, {}) if kind else {}
  if "stat_max" in std:
    return std["stat_max"]
  hero = season["hero"]
  return hero["stat_max"] * total / hero["total"]


def deal_stats(season: dict, total: float, seed: str, kind: str | None = None) -> dict:
  """合計 total の能力を、seed で決まる乱数で配る。1 つの能力の上限は stat_cap（敵の種類 kind の stat_max か、
  hero.stat_max を合計の比でのばした値）。
  total が整数なら整数の能力（合計はちょうど total）、そうでなければ小数（調練で合計を探すとき）。"""
  cap = stat_cap(season, total, kind)
  shares = deal_shares(total, cap, random.Random(seed))
  if float(total).is_integer():
    return whole_stats(shares, int(total), cap)
  return dict(zip(battle.STATS, shares, strict=True))


def key_stats(season: dict, tid: str) -> list[str]:
  """型の要の能力（基準値の上位 2 つ。2 位と 3 位が同じ値にならないよう season を検査する）。"""
  base = season["types"][tid]["stats"]
  return sorted(battle.STATS, key=lambda k: (-base[k], battle.STATS.index(k)))[:2]


def types_of(season: dict, stats: dict) -> list[str]:
  """能力が当てはまる型の ID（season.json の type_rule。並びは型の順。当てはまらなければ空）。物の怪・大物・主の能力を作るときに使う
  （foe_stats。もののふには型をつけない）。型の要の能力の 2 つが、どちらも能力の上位 top に入る型（すべて）。
  上位 top の境目で同じ値が並ぶ能力は、上位に入れない。top が 2 なら、当てはまる型は 1 つまで（#580）。"""
  edge = sorted((stats[k] for k in battle.STATS), reverse=True)[season["type_rule"]["top"]]  # 上位 top のすぐ下の値
  return [tid for tid in season["types"] if all(stats[k] > edge for k in key_stats(season, tid))]


def fits_type(season: dict, tid: str, stats: dict, kind: str | None = None) -> bool:
  """能力 stats が型 tid の条件に合うか: types_of に入り、敵の種類 kind の standards に key_min・other_max があれば、
  型の要の 2 つがどちらも key_min 以上、それ以外の能力がどれも other_max 以下。"""
  if tid not in types_of(season, stats):
    return False
  std = season["combat"]["standards"].get(kind, {}) if kind else {}
  if "key_min" not in std:
    return True
  keys = key_stats(season, tid)
  return all(stats[k] >= std["key_min"] if k in keys else stats[k] <= std["other_max"] for k in battle.STATS)


def foe_stats(season: dict, tid: str, total: float, seed: str, kind: str | None = None) -> dict:
  """型 tid の敵の能力: 合計 total を seed で決まる乱数で配り、型 tid の条件に合う（fits_type）まで配り直したもの。
  1 つの能力の上限は、敵の種類 kind の stat_cap。DEAL_TRIES 回で合わなければ、型の基準値を合計 total にのばしたもの
  （kind に key_min・other_max があれば、その条件と上限に収める。fitted_base）。"""
  for i in range(DEAL_TRIES):
    stats = deal_stats(season, total, f"{seed}-{i}", kind)
    if fits_type(season, tid, stats, kind):
      return stats
  return fitted_base(season, tid, total, kind)


def fitted_base(season: dict, tid: str, total: float, kind: str | None = None) -> dict:
  """型 tid の基準値を合計 total にのばしたもの。敵の種類 kind の standards に key_min・other_max があれば、
  能力ごとに範囲（要の 2 つは key_min〜上限、それ以外は 0〜other_max と上限の小さいほう）に収め、合計が total に
  なるよう、範囲に余裕のある能力へ比で配り直す（total が整数なら整数にする）。範囲で total を配りきれることは
  season.json の検査で確かめてある。"""
  base = season["types"][tid]["stats"]
  stats = battle.scaled(base, total / sum(base.values()))
  std = season["combat"]["standards"].get(kind, {}) if kind else {}
  if "key_min" not in std:
    return stats
  cap = stat_cap(season, total, kind)
  keys = key_stats(season, tid)
  low = {k: std["key_min"] if k in keys else 0.0 for k in battle.STATS}
  high = {k: cap if k in keys else min(cap, std["other_max"]) for k in battle.STATS}
  x = {k: min(high[k], max(low[k], stats[k])) for k in battle.STATS}
  for _ in range(len(battle.STATS) + 1):  # 足りない分（余る分）を、余裕のある能力に比で配る
    gap = total - sum(x.values())
    room = {k: (high[k] - x[k]) if gap > 0 else (x[k] - low[k]) for k in battle.STATS}
    space = sum(room.values())
    if abs(gap) < 1e-9 or space <= 0:
      break
    for k in battle.STATS:
      x[k] += gap * room[k] / space if abs(gap) <= space else (room[k] if gap > 0 else -room[k])
  if not float(total).is_integer():
    return x
  out = {k: math.floor(x[k] + 1e-9) for k in battle.STATS}
  for k in sorted(battle.STATS, key=lambda k: (out[k] - x[k], battle.STATS.index(k))):  # 端数の大きい能力から 1 ずつ
    if sum(out.values()) >= int(total):
      break
    if out[k] + 1 <= high[k]:
      out[k] += 1
  return out


def deal_seed(kind: str, mid: str) -> str:
  """敵の能力を配る乱数の種（敵の種類と ID で決まる）。"""
  return f"{kind}-{mid}"


def monster_stats(season: dict, monster: dict, kind: str = "monster") -> dict:
  """敵の 8 つの能力: 敵の種類 kind の一律の合計 total（combat.standards）を、敵の種類と ID で
  決まる乱数で配り、その敵の型の条件に合うまで配り直したもの（foe_stats）。同じ型でも、敵ごとに能力は違う。
  ゲームで使うのは物の怪だけ（大物・主は monsters.json に 1 体ずつ固定で書く。#726）。"""
  total = season["combat"]["standards"][kind]["total"]
  return foe_stats(season, monster["type"], total, deal_seed(kind, monster["id"]), kind)


def party_foe(season: dict, places: dict, m: dict, kind: str) -> dict:
  """大物・主の、ゲームで使う形（能力・種類・地方。地方は、大物は町の、主は霊場の地方）。
  能力は monsters.json に書いた固定の値（#726。乱数では作らない）。"""
  where = m.get("dungeon") or m["town"]
  return m | {
    "kind": kind,
    "stats": dict(m["stats"]),
    "area": places[where].get("area"),
  }


def build(raw: dict) -> dict:
  mp, season = raw["map"], raw["season"]
  places = {p["id"]: p for p in mp["places"]}
  opened = open_towns(mp)
  towns = [pid for pid, p in places.items() if p["type"] == "town" and pid in opened]  # もののふが行ける町だけ
  order = {pid: i for i, pid in enumerate(places)}
  roads, info, trails, trail_info = {}, {}, [], {}
  for r in mp["roads"]:
    if not road_open(r, opened, places):  # 開放していない町への道は使わず、地図にも描かない
      continue
    kind = r.get("kind", "land")
    if (
      kind == "trail"
    ):  # 霊場への山道は、主の依頼の行き帰りだけで通る（経路には入れない。物の怪はほかの道と同じ決め方。#606）
      trails.append(r)
      pool = road_monsters(r, places, raw["monsters"])
      for a, b in ((r["from"], r["to"]), (r["to"], r["from"])):
        terrain = [t for t, _ in r["terrain"]] if _weights_ok(r.get("terrain")) else []
        trail_info[(a, b)] = {"kind": kind, "sea": None, "terrain": terrain, "monsters": pool}
      continue
    pool = road_monsters(r, places, raw["monsters"])
    for a, b in ((r["from"], r["to"]), (r["to"], r["from"])):
      roads[(a, b)] = r["distance"]
      path = r.get("path")
      info[(a, b)] = {
        "kind": kind,
        "sea": r.get("sea"),  # 航路の海域（#347。陸路は None）
        "terrain": [t for t, _ in r["terrain"]],
        "monsters": pool,
        "path": path if a == r["from"] or not path else path[::-1],
      }
  adj: dict[str, list[tuple[str, int]]] = {pid: [] for pid in towns}
  for (a, b), d in roads.items():
    adj[a].append((b, d))
  dist: dict[str, dict[str, int]] = {}
  nxt: dict[str, dict[str, str]] = {}
  for src in towns:  # 町ごとに最短経路（同じ距離なら places の並び順が先の道を選ぶ）
    d, first = {src: 0}, {src: src}
    heap = [(0, order[src], src)]
    while heap:
      du, _, u = heapq.heappop(heap)
      if du > d[u]:
        continue
      for v, w in sorted(adj[u], key=lambda e: order[e[0]]):
        if v not in d or du + w < d[v]:
          d[v] = du + w
          first[v] = v if u == src else first[u]
          heapq.heappush(heap, (d[v], order[v], v))
    dist[src], nxt[src] = d, first
  return {
    "season": season,
    "starts": list(mp["starts"]),
    "layout": mp.get("layout"),
    "background": background_uri(raw.get("background")),
    "areas": {a["id"]: a for a in mp.get("areas") or []},
    "seas": {s["id"]: s for s in mp.get("seas") or []},
    "places": places,
    "towns": towns,
    "dungeons": [pid for pid, p in places.items() if p["type"] == "dungeon"],
    "roads": roads,
    "road_info": info,
    "trails": trails,
    "trail_info": trail_info,  # 霊場への山道の (端, 端) → 地形・物の怪（road_info と同じ形。path はない）
    "neighbors": {t: sorted((b for (a, b) in roads if a == t), key=lambda b: order[b]) for t in towns},
    "dist": dist,
    "next": nxt,
    "monsters": {m["id"]: m | {"stats": monster_stats(season, m)} for m in raw["monsters"]},
    "elites": {  # 開放した町の大物だけ（町 → 大物の ID は elite_of）
      m["id"]: party_foe(season, places, m, "elite") for m in raw.get("elites") or [] if m["town"] in towns
    },
    "bosses": {m["id"]: party_foe(season, places, m, "boss") for m in raw.get("bosses") or [] if m["town"] in towns},
    "quests": raw["quests"],
    "quest_reward": raw["quest_reward"],
    "deliveries": raw.get("deliveries"),
    "escorts": raw.get("escorts"),
    "hunts": raw.get("hunts"),
    "town_quests": raw.get("town_quests", {}),
  }
