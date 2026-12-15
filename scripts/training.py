"""調練: 型（season.json の types）どうしの勝率と、敵（物の怪・大物・主）の強さを、戦いを何度も試して測る。
サイトの調練ページ（website.py）と、tools/battle_sim.py が使う。ゲームの状態は変えない。

- 型どうし: 型 A と型 B が HP 満タンから戦い、A が勝つ割合（先に動く側は交互に入れ替える）。
- 敵の強さ（物の怪・大物・主で同じ作り方。season.json の combat.standards）:
  1. 挑むのは型どおりのもののふ（合計 400・スキルなし・HP 満タン）。人数は size（物の怪 1・大物 2・主 3）
  2. 敵の能力は、種類ごとに一律の能力の合計（total。物の怪 185・大物 730・主 920）を乱数で配り、その型が当てはまるもの
     （world.foe_stats）。同じ型でも敵ごとに能力が違うので、型ごとに何体かと戦い、ならす（foes）。
     物の怪は、その型の実際の物の怪（生息地ごとに 1 体ずつ）。大物・主は数が少ないので、同じ作り方の見本 SAMPLES 体。
     値は敵ごとに平均してから、敵どうし同じ重みでならす（trial）
     型ごとの強さの違い（手強い型・やさしい型）と、組み合わせごとの相性は、配分の違いから自然に出るので、調整しない
  3. 型の重なりを許すすべての組み合わせで挑み、組み合わせごとの値（measure: 残り HP か勝つ割合）を出す
  4. 基準の値（score）を目安（goal）と比べる。
     物の怪は、全部の型・全部の組み合わせ（型）をならした平均（目安は target。合わせ直すなら calibrate で total を探す）。
     大物・主は、型ごとのいちばん勝てる組の値（表の「最高」）を、型どうしで平均したもの（目安は best）。大物・主の合計は
     変えず、実際の 1 体ごとに deal で目安に合わせる（下の pick_deal）ので、見本の値は参考
  5. 戦う回数は、敵の型ごとに、全組み合わせ合わせて combat.standard_fights 戦（組み合わせごとに割る）
- 大物・主 1 体ごと: 実際の大物・主の能力で、すべての組み合わせで挑み、いちばん勝てる組の勝つ割合（foe_values）。
  これが目安（standards の best）±BEST_TOLERANCE に入るよう、能力を配る乱数の種を 1 体ごとに選ぶ（pick_deal。monsters.json の deal）。
  町や霊場を開いて大物・主が増えたら、その 1 体の deal も探す
"""

from __future__ import annotations

import hashlib
import itertools
import json
import math
import random
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

import battle as B
import common
import world as W

TRIALS = 1000  # 型どうし: 組み合わせごとに戦う回数
CALIBRATE_STEPS = 12  # 合計の二分探索の回数
SAMPLES = 28  # 大物・主の強さを測るときの、型ごとの見本の数（物の怪の 1 つの型の数にそろえる）
BEST_TRIALS = 1000  # 大物・主 1 体ごと: 組み合わせごとに戦う回数
BEST_TOLERANCE = 0.05  # 大物・主 1 体ごと: いちばん勝てる組の勝つ割合と、目安（best）との差の許し
SCREEN_TRIALS = 200  # pick_deal で、種の候補をふるいにかけるときの、組み合わせごとに戦う回数
DEAL_SEARCH = 500  # pick_deal で試す deal の数（見つからなければ、目安か合計を見直す）


def win_rate(world: dict, a: dict, b: dict, ra: bool | None, rb: bool | None, n: int, seed: str) -> float:
  """能力 a と b のもののふが n 回戦って、a が勝つ割合（偶数回目は a が先、奇数回目は b が先に並ぶ）。"""
  c = world["season"]["combat"]["coef"]
  rng = random.Random(seed)
  wins = 0
  for i in range(n):
    fa, fb = B.fighter(a, ra, None, c), B.fighter(b, rb, None, c)
    if i % 2 == 0:
      wins += B.fight(fa, fb, rng, c)["winner"] == 0
    else:
      wins += B.fight(fb, fa, rng, c)["winner"] == 1
  return wins / n


def type_table(world: dict, n: int = TRIALS) -> dict[str, dict[str, float]]:
  """型どうしの勝率 {A: {B: A が勝つ割合}}（A と B が同じなら 0.5 とせず、測ったまま）。"""
  types = world["season"]["types"]
  return {
    a: {b: win_rate(world, types[a]["stats"], types[b]["stats"], None, None, n, f"type-{a}-{b}") for b in types}
    for a in types
  }


# ---- 敵の強さ（共通の作り方） -----------------------------------------------------------
def standard(world: dict, kind: str) -> dict:
  """敵の種類 kind（monster・elite・boss）の基準 {name, size, measure, target}。"""
  return world["season"]["combat"]["standards"][kind]


def combos(world: dict, kind: str) -> list[str]:
  """挑む組の、型の組み合わせ（型の重なりを許す。型を "+" でつなぐ。並びは types の順）。"""
  size = standard(world, kind)["size"]
  return ["+".join(c) for c in itertools.combinations_with_replacement(world["season"]["types"], size)]


def per_combo(world: dict, kind: str) -> int:
  """組み合わせごとに戦う回数（全組み合わせ合わせて standard_fights 戦）。"""
  return math.ceil(world["season"]["combat"]["standard_fights"] / len(combos(world, kind)))


def foes(world: dict, kind: str, ft: str, total: float) -> list[dict]:
  """強さを測るときに戦う、型 ft の敵の能力の一覧（能力の合計は total）。
  物の怪は、型 ft の実際の物の怪（合計 total で配り直す。total が一律の合計なら、ゲームの物の怪と同じ能力）。
  大物・主（と、型 ft の物の怪が 1 体もいないとき）は、同じ作り方の見本 SAMPLES 体。"""
  season = world["season"]
  seeds = [f"monster-{m['id']}" for m in world["monsters"].values() if m["type"] == ft] if kind == "monster" else []
  if not seeds:
    seeds = [f"{kind}-{ft}-sample-{j}" for j in range(SAMPLES)]
  return [W.foe_stats(season, ft, total, seed) for seed in seeds]


def trial(world: dict, kind: str, party: list[dict], foe: list[dict], ranged: bool, n: int, seed: str) -> float:
  """能力の一覧 party（射手かは弓術で決まる）が、敵（能力の一覧 foe）と合わせて n 回戦ったときの値の平均。
  値は measure で決まる: hp は、もののふに残る HP の割合（何人かなら全員の平均。負けて倒れた人は 0）、win は勝ったら 1。
  i 回目の敵は foe[i % len(foe)]（n が敵の数より少なければ、一覧から間をあけて n 体）。値は敵ごとに平均してから、
  戦った敵どうし同じ重みでならす（n が敵の数で割り切れなくても、多く戦った敵に寄らない）。
  何人かで戦うときは、その敵と戦うたびに並びを 1 人ずらす（同じ 0.1 秒の中で先に動く人を入れ替える）。"""
  c = world["season"]["combat"]["coef"]
  measure = standard(world, kind)["measure"]
  rng = random.Random(seed)
  sums, counts = [0.0] * len(foe), [0] * len(foe)
  for i in range(n):
    j = i % len(foe) if n >= len(foe) else i * len(foe) // n
    k = counts[j] % len(party)
    me = [B.fighter(s, None, None, c) for s in party[k:] + party[:k]]
    enemy = B.fighter(foe[j], ranged, None, c)
    if len(me) == 1:
      win = B.fight(me[0], enemy, rng, c)["winner"] == 0
    else:
      win = B.fight_party(me, enemy, rng, c)["win"]
    counts[j] += 1
    if measure == "win":
      sums[j] += win
    else:
      sums[j] += sum(max(0.0, f["hp"]) / f["hp_max"] for f in me) / len(me)
  means = [sums[j] / counts[j] for j in range(len(foe)) if counts[j]]
  return sum(means) / len(means)


def measure(world: dict, kind: str, ft: str, total: float | None = None, n: int | None = None) -> dict[str, float]:
  """型 ft の敵（能力の合計は total。省くと、その種類の一律の total）に、型の組み合わせごとに n 回挑んだ値 {組: 値}。"""
  types = world["season"]["types"]
  t = types[ft]
  total = standard(world, kind)["total"] if total is None else total
  n = per_combo(world, kind) if n is None else n
  foe = foes(world, kind, ft, total)
  return {
    combo: trial(
      world, kind, [types[h]["stats"] for h in combo.split("+")], foe, bool(t.get("ranged")), n, f"{kind}-{ft}-{combo}"
    )
    for combo in combos(world, kind)
  }


def foe_value(world: dict, kind: str, foe: dict, combo: str, n: int = BEST_TRIALS, salt: str = "") -> float:
  """大物・主 foe（id・stats・ranged）1 体に、型の組み合わせ combo で n 回挑んだ値（salt で乱数を変える）。"""
  types = world["season"]["types"]
  party = [types[h]["stats"] for h in combo.split("+")]
  return trial(world, kind, party, [foe["stats"]], foe["ranged"], n, f"foe-{foe['id']}-{combo}{salt}")


def foe_values(world: dict, kind: str, foe: dict, n: int = BEST_TRIALS) -> dict[str, float]:
  """大物・主 foe 1 体に、型の組み合わせごとに n 回挑んだ値 {組: 値}。"""
  return {combo: foe_value(world, kind, foe, combo, n) for combo in combos(world, kind)}


def pick_deal(world: dict, kind: str, foe: dict, n: int = BEST_TRIALS, start: int = 0) -> dict:
  """大物・主 foe（monsters.json の 1 体）の deal を start から順に試し、いちばん勝てる組の勝つ割合が
  目安（standards の best）±BEST_TOLERANCE に入った最初のもの {deal, stats, best, best_combo, mean}。
  n が SCREEN_TRIALS より多ければ、先に SCREEN_TRIALS 回ずつで測り、目安から遠い候補は n 回で測らない。
  いちばん勝てる組は、組み合わせごとの値の最大なので高めに出る。その組だけ別の乱数で n 回測り直し、それも目安に
  入れば決める（best はこの測り直しの値）。DEAL_SEARCH 個試して見つからなければ ValueError。"""
  season = world["season"]
  target, total = standard(world, kind)["best"], standard(world, kind)["total"]
  ranged = bool(season["types"][foe["type"]].get("ranged"))
  for deal in range(start, min(start + DEAL_SEARCH, W.DEAL_MAX + 1)):
    cand = {"id": foe["id"], "ranged": ranged}
    cand["stats"] = W.foe_stats(season, foe["type"], total, W.deal_seed(kind, foe["id"], deal))
    if (
      n > SCREEN_TRIALS
      and abs(max(foe_values(world, kind, cand, SCREEN_TRIALS).values()) - target) > 3 * BEST_TOLERANCE
    ):
      continue
    values = foe_values(world, kind, cand, n)
    best = max(values, key=values.get)
    if abs(values[best] - target) > BEST_TOLERANCE:
      continue
    again = foe_value(world, kind, cand, best, n, "-again")
    if abs(again - target) <= BEST_TOLERANCE:
      mean = sum(values.values()) / len(values)
      return {"deal": deal, "stats": cand["stats"], "best": again, "best_combo": best, "mean": mean}
  raise ValueError(f"{foe['id']}: deal を {start} から {DEAL_SEARCH} 個試しても、目安に近い配り方が見つからない")


def summary(values: dict[str, float], total: float) -> dict:
  """組み合わせごとの値から、表の 1 行 {total, mean, low, low_combo, high, high_combo, values}。"""
  low, high = min(values, key=values.get), max(values, key=values.get)
  return {
    "total": total,
    "mean": sum(values.values()) / len(values),
    "low": values[low],
    "low_combo": low,
    "high": values[high],
    "high_combo": high,
    "values": values,
  }


def _measure_one(args: tuple) -> tuple[str, dict[str, float]]:
  """measure を、プロセスに分けて動かすための形（world は各プロセスで読み直す）。"""
  kind, ft, total, n = args
  return ft, measure(W.load_world(), kind, ft, total, n)


def enemy_table(
  world: dict, kind: str, n: int | None = None, total: float | None = None, mapper=None
) -> dict[str, dict]:
  """敵の種類 kind の、型ごとの強さ {型: summary}。total を省くと一律の total。
  mapper（Pool.imap など）を渡すと、型ごとの測定を並べて動かす（world はファイルから読み直すので、変えた world は使えない）。"""
  types = world["season"]["types"]
  total = standard(world, kind)["total"] if total is None else total
  if mapper is None:
    values = {ft: measure(world, kind, ft, total, n) for ft in types}
  else:
    values = dict(mapper(_measure_one, [(kind, ft, total, n) for ft in types]))
  return {ft: summary(values[ft], total) for ft in types}


def overall(table: dict[str, dict]) -> float:
  """全部の型・全部の組み合わせをならした平均（どの型も組み合わせの数は同じなので、型ごとの平均の平均）。"""
  return sum(row["mean"] for row in table.values()) / len(table)


def best_mean(table: dict[str, dict]) -> float:
  """型ごとの、いちばん勝てる組の値（表の「最高」）を、型どうしで平均したもの。"""
  return sum(row["high"] for row in table.values()) / len(table)


def goal(world: dict, kind: str) -> float:
  """種類 kind の目安: 大物・主は best（いちばん勝てる組の勝つ割合）、物の怪は target（全体の平均）。"""
  std = standard(world, kind)
  return std["best"] if "best" in std else std["target"]


def score(world: dict, kind: str, table: dict[str, dict]) -> float:
  """目安（goal）と比べる、種類 kind の基準の値: 大物・主は best_mean、物の怪は overall。"""
  return best_mean(table) if "best" in standard(world, kind) else overall(table)


def calibrate(world: dict, kind: str, n: int | None = None, steps: int = CALIBRATE_STEPS, mapper=None) -> dict:
  """種類 kind の一律の能力の合計を二分探索で探す（基準の値 score が目安 goal になる合計）。
  {"total": 合計, "score": 基準の値, "mean": 全体の平均, "table": 型ごとの summary} を返す。値は、合計が大きいほど下がる。"""
  target = goal(world, kind)
  lo, hi = 20.0, 8.0 * world["season"]["hero"]["total"]
  for _ in range(steps):
    mid = (lo + hi) / 2
    lo, hi = (mid, hi) if score(world, kind, enemy_table(world, kind, n, mid, mapper)) > target else (lo, mid)
  total = W.half_up((lo + hi) / 2)
  table = enemy_table(world, kind, n, total, mapper)
  return {"total": total, "score": score(world, kind, table), "mean": overall(table), "table": table}


def build_report(world: dict, trials: int = TRIALS, n: int | None = None) -> dict:
  """調練の結果。n を省くと、敵は standard_fights の回数で測る。"""
  standards = {}
  for kind in W.ENEMY_KINDS:
    std = standard(world, kind)
    standards[kind] = {
      **std,
      "combos": len(combos(world, kind)),
      "per_combo": per_combo(world, kind) if n is None else n,
      "table": (table := enemy_table(world, kind, n)),
      "mean": overall(table),
      "score": score(world, kind, table),
    }
  return {"trials": trials, "types": type_table(world, trials), "standards": standards}


def cache_key(world: dict) -> str:
  """戦闘・型・検証条件の同じ結果だけを再利用する。"""
  root = common.ROOT
  inputs = [root / "scripts" / f"{stem}.py" for stem in ("battle", "training", "world")]
  key = hashlib.sha256(sys.version.encode())
  for path in inputs:
    key.update(path.name.encode())
    key.update(path.read_bytes())
  season = world["season"]
  types = {
    t: {"stats": x["stats"], "ranged": bool(x.get("ranged"))} for t, x in season["types"].items()
  }  # 型の名前は戦いに効かない
  monsters = sorted((m["id"], m["type"]) for m in world["monsters"].values())  # 物の怪の能力は ID と型で決まる
  hero = {k: season["hero"][k] for k in ("total", "stat_max")}  # 敵の能力の上限
  key.update(
    json.dumps(
      {
        "types": types,
        "combat": season["combat"],
        "hero": hero,
        "type_rule": season["type_rule"],
        "monsters": monsters,
      },
      sort_keys=True,
    ).encode()
  )
  return f"cryepis-training-{key.hexdigest()}"


def cached_report(world: dict, path: Path | None = None) -> dict:
  if path is None:
    return build_report(world)
  key = cache_key(world)
  try:
    data = json.loads(path.read_text(encoding="utf-8"))
  except (FileNotFoundError, UnicodeDecodeError, json.JSONDecodeError):
    data = None
  if isinstance(data, dict) and data.get("key") == key and isinstance(data.get("report"), dict):
    print("調練の結果をキャッシュから読み込み")
    return data["report"]

  report = build_report(world)
  path.parent.mkdir(parents=True, exist_ok=True)
  with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
    json.dump({"key": key, "report": report}, tmp, ensure_ascii=False)
  Path(tmp.name).replace(path)
  return report


if __name__ == "__main__":
  print(cache_key(W.load_world()))
