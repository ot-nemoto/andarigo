"""調練: 型（season.json の types）どうしの勝率と、型ごとの物の怪との戦いの残り HP を、戦いを何度も試して測る。
サイトの調練ページ（website.py）と、tools/battle_sim.py が使う。ゲームの状態は変えない。

- 型どうし: 型 A と型 B が HP 満タンから戦い、A が勝つ割合（先に動く側は交互に入れ替える）。
- 物の怪: 型のもののふ（能力は型の配分そのまま）が、各型の物の怪（world の monsters の能力。合計は monster_total）と
  HP 満タンから戦ったときの、残り HP の割合の平均（負けは 0、時間切れは残ったまま）。物の怪の強さは、
  7 つの型との平均が target（80%）になるように monster_total を決めている（tools/battle_sim.py --calibrate）。
- 大物・主: 型のもののふ何人か（大物 2 人・主 3 人。型の重なりを許すすべての組み合わせ）が、各型の大物・主と同時に戦って勝つ割合。
  大物・主の強さは、すべての組み合わせの平均が combat.party.win_target（30%）になるように elite_total・boss_total を決めている
  （tools/battle_sim.py --calibrate --party elite）。
"""

from __future__ import annotations

import hashlib
import itertools
import json
import random
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

import battle as B
import common
import world as W

TRIALS = 1000  # 組み合わせごとに戦う回数
TARGET = 0.8  # 物の怪と戦ったあとの残り HP の目安（7 つの型の平均）
PARTY_TRIALS = 200  # 大物・主: 組み合わせごとに戦う回数（組み合わせが多いので少なめ）


def type_fighter(world: dict, tid: str, hp: float | None = None) -> dict:
  """型のもののふ（能力は型の配分そのまま。射手かは弓術で決まる）。"""
  return B.fighter(world["season"]["types"][tid]["stats"], None, hp, world["season"]["combat"]["coef"])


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


def hp_left(world: dict, hero: dict, monster_stats: dict, ranged: bool, n: int, seed: str) -> float:
  """能力 hero のもののふが、能力 monster_stats の物の怪と n 回戦ったときの、残り HP の割合の平均（負けは 0）。"""
  c = world["season"]["combat"]["coef"]
  rng = random.Random(seed)
  total = 0.0
  for _ in range(n):
    me, foe = B.fighter(hero, None, None, c), B.fighter(monster_stats, ranged, None, c)
    B.fight(me, foe, rng, c)
    total += max(0.0, me["hp"]) / me["hp_max"]
  return total / n


def party_combos(world: dict, kind: str) -> list[tuple[str, ...]]:
  """大物（elite）・主（boss）と戦う組の、型の組み合わせ（型の重なりを許す。並びは types の順）。"""
  size = world["season"]["combat"]["party"][kind]["size"]
  return list(itertools.combinations_with_replacement(world["season"]["types"], size))


def party_win(world: dict, party: list[dict], foe: dict, ranged: bool, n: int, seed: str) -> float:
  """能力の一覧 party の何人か（射手かは弓術で決まる）が、能力 foe の大物・主と n 回戦って勝つ割合。
  i 回目は、並びを i 人ずらす（同じ 0.1 秒の中で先に動く人を入れ替える）。"""
  c = world["season"]["combat"]["coef"]
  rng = random.Random(seed)
  wins = 0
  for i in range(n):
    k = i % len(party)
    order = party[k:] + party[:k]
    fighters = [B.fighter(s, None, None, c) for s in order]
    wins += B.fight_party(fighters, B.fighter(foe, ranged, None, c), rng, c)["win"]
  return wins / n


def party_rates(world: dict, kind: str, ft: str, total: float | None = None, n: int = PARTY_TRIALS) -> dict:
  """型 ft の大物・主（能力の合計は total。省くと elite_total・boss_total）と、型の組み合わせごとの勝つ割合
  {"+" でつないだ型: 割合}。"""
  types = world["season"]["types"]
  t = types[ft]
  total = t[f"{kind}_total"] if total is None else total
  foe = B.scaled(t["stats"], total / sum(t["stats"].values()))
  return {
    "+".join(combo): party_win(
      world, [types[h]["stats"] for h in combo], foe, bool(t.get("ranged")), n, f"{kind}-{ft}-{'+'.join(combo)}"
    )
    for combo in party_combos(world, kind)
  }


def party_table(world: dict, kind: str, n: int = PARTY_TRIALS) -> dict[str, dict]:
  """型ごとの大物・主 {型: {"total", "mean", "low", "high", "low_combo", "high_combo", "near"}}。
  near は、勝つ割合が目安の ±10 ポイントに入る組み合わせの割合。"""
  target = world["season"]["combat"]["party"]["win_target"]
  out = {}
  for ft, t in world["season"]["types"].items():
    rates = party_rates(world, kind, ft, None, n)
    low = min(rates, key=rates.get)
    high = max(rates, key=rates.get)
    out[ft] = {
      "total": t[f"{kind}_total"],
      "mean": sum(rates.values()) / len(rates),
      "low": rates[low],
      "low_combo": low,
      "high": rates[high],
      "high_combo": high,
      "near": sum(abs(v - target) <= 0.1 + 1e-9 for v in rates.values()) / len(rates),
    }
  return out


def type_table(world: dict, n: int = TRIALS) -> dict[str, dict[str, float]]:
  """型どうしの勝率 {A: {B: A が勝つ割合}}（A と B が同じなら 0.5 とせず、測ったまま）。"""
  types = world["season"]["types"]
  return {
    a: {b: win_rate(world, types[a]["stats"], types[b]["stats"], None, None, n, f"type-{a}-{b}") for b in types}
    for a in types
  }


def monster_table(world: dict, n: int = TRIALS) -> dict[str, dict[str, float]]:
  """型ごとの物の怪（{物の怪の型: {もののふの型: 残り HP の割合}}）。物の怪の能力は型と monster_total だけで決まるので、型ごとに 1 体で測る。"""
  types = world["season"]["types"]
  out = {}
  for mt, t in types.items():
    stats = W.monster_stats(world["season"], {"type": mt})
    out[mt] = {
      ht: hp_left(world, types[ht]["stats"], stats, bool(t.get("ranged")), n, f"mon-{mt}-{ht}") for ht in types
    }
  return out


def build_report(world: dict, trials: int = TRIALS, party_trials: int = PARTY_TRIALS) -> dict:
  return {
    "trials": trials,
    "target": TARGET,
    "types": type_table(world, trials),
    "monsters": monster_table(world, trials),
    "party_trials": party_trials,
    "party_target": world["season"]["combat"]["party"]["win_target"],
    "elite": party_table(world, "elite", party_trials),
    "boss": party_table(world, "boss", party_trials),
  }


def cache_key(world: dict) -> str:
  """戦闘・型・検証条件の同じ結果だけを再利用する。"""
  root = common.ROOT
  inputs = [root / "scripts" / f"{stem}.py" for stem in ("battle", "training", "world")]
  key = hashlib.sha256(sys.version.encode())
  for path in inputs:
    key.update(path.name.encode())
    key.update(path.read_bytes())
  season = world["season"]
  key.update(json.dumps({"types": season["types"], "combat": season["combat"]}, sort_keys=True).encode())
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
