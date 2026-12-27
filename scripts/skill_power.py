"""スキル（戦法・禁呪・加護）の強さを測る（#821）。もののふに 1 つずつ付けて、付けないときより勝率が何ポイント上がるかを見る。
毎日 1 回のバッチ（.github/workflows/skill-power.yml）が測って R2 に置き、サイトのスキルのページ（website.py）は読むだけ。
tools/battle_sim.py --skills も使う。ゲームの状態は変えない。測り方の理由は docs/BALANCE.md の「スキルの強さの測り方」。

- 測る人（2 通り。結果の views）
  - base: 名簿のもののふのもとの能力だけ（特性・はじめて討った分・戦法・加護なし）。日によって変わらない基準。
    決まり（rules）が前と同じなら、前の結果を使う
  - now: 今のもののふ（全部込み）。もう持っているスキルは、その人では測らない（値は None）
- 相手: 調練の型と一騎打ち（型ごとに DUELS 戦。先に動く側は交互）、大物・主の全員（1 体ごとに FOES 戦）。
  大物・主には、もとの能力のままではほとんど勝てず差が出ないので、能力の合計が GROWN 倍（育ったつもり）になるまで
  全部の能力を同じ割合で伸ばして挑む（もう超えている人はそのまま）
- 付ける・付けないは、人と相手ごとに同じ乱数で戦わせて比べる。並べて動かすプロセスの数で、結果は変わらない
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
from datetime import UTC, datetime
from multiprocessing import Pool
from pathlib import Path

import battle as B
import common
import game
import store
import world as W

DUELS = 40  # 一騎打ち: 型ごとに戦う回数
FOES = 8  # 大物・主: 1 体ごとに戦う回数
GROWN = 1.6  # 大物・主に挑むときの、能力の合計（hero.total の倍率）
EDGE = 6  # 「合う人」「合わない人」は、上と下の 6 分の 1（60 人なら 10 人）
VIEWS = ("base", "now")
FIGHTS = ("duel", "elite", "boss")


# ---- スキル ----------------------------------------------------------------------------------
def skills(world: dict) -> dict[str, dict]:
  """測るスキルの一覧 {ID: {name, kind}}（kind は elite 戦法・boss 禁呪・blessing 加護。並びは season.json のとおり）。"""
  out = {t: {"name": x["name"], "kind": game.tactic_kind(world, t)} for t, x in game.tactics(world).items()}
  return out | {b: {"name": x["name"], "kind": "blessing"} for b, x in game.blessings(world).items()}


def skill_stats(world: dict, sid: str) -> list[str]:
  """スキルの効きを決める能力（1 つずつ変えて、効きの数が変わるもの）。"""
  tactics, blessings = ([], [sid]) if sid in game.blessings(world) else ([sid], [])

  def effect(stats: dict) -> tuple:
    f = _fighter(world, {"stats": stats, "tactics": tactics, "blessings": blessings}, stats)
    return f["fx"], f["boons"]

  # 効きは、能力が低いと 0 のまま、高いと上限で止まることがあるので、いくつかの高さで比べる
  levels = [dict.fromkeys(B.STATS, float(x)) for x in range(0, 201, 10)]
  return [k for k in B.STATS if any(effect({**even, k: even[k] + 10}) != effect(even) for even in levels)]


# ---- 測る ------------------------------------------------------------------------------------
def subject(world: dict, state: dict, name: str) -> dict:
  """測る人 {id, name, stats, tactics, blessings}（能力は特性・はじめて討った分も込み）。"""
  st = game.stats(world, state)
  return {
    "id": state["id"],
    "name": name,
    "stats": {k: st[k] for k in B.STATS},
    "tactics": list(state["tactics"]),
    "blessings": list(state["blessings"]),
  }


def base_subjects(world: dict, roster: list[dict]) -> list[dict]:
  """名簿のもののふの、はじめの状態。"""
  return [subject(world, store.new_state(world, row), store.full_name(row)) for row in roster]


def now_subjects(world: dict, entries: list[tuple[dict, dict]]) -> list[dict]:
  """今のもののふ（store.current_entries の戻り値から）。"""
  return [subject(world, state, store.full_name(row)) for row, state in entries]


def _fighter(world: dict, who: dict, stats: dict) -> dict:
  arts, boons = game.tactic_effects(world, who), game.boons(world, who)
  return B.fighter(stats, None, world["season"]["combat"]["coef"], arts, None, boons)


def rates(world: dict, who: dict, sid: str | None, duels: int, foes: int) -> dict[str, float] | None:
  """who にスキル sid を付けたとき（None は付けない）の、相手ごとの勝率 {型か大物・主の ID: 割合}。
  もう持っているスキルなら None。"""
  if sid:
    slot = "blessings" if sid in game.blessings(world) else "tactics"
    if sid in who[slot]:
      return None
    who = {**who, slot: [*who[slot], sid]}
  c = world["season"]["combat"]["coef"]
  out = {}
  for tid, t in world["season"]["types"].items():
    rng, wins = random.Random(f"skill-{who['id']}-{tid}"), 0
    for i in range(duels):
      me, foe = _fighter(world, who, who["stats"]), B.fighter(t["stats"], None, c)
      first = i % 2 == 0
      r = B.fight(me, foe, rng, c) if first else B.fight(foe, me, rng, c)
      wins += r["winner"] == (0 if first else 1)
    out[tid] = wins / duels
  total = sum(who["stats"].values())
  grown = B.scaled(who["stats"], max(1.0, GROWN * world["season"]["hero"]["total"] / total))
  for fid, foe in (world["elites"] | world["bosses"]).items():
    rng = random.Random(f"skill-{who['id']}-{fid}")
    wins = sum(
      B.fight_party([_fighter(world, who, grown)], B.fighter(foe["stats"], None, c), rng, c)["win"] for _ in range(foes)
    )
    out[fid] = wins / foes
  return out


_WORLD: dict = {}


def _init(world: dict) -> None:
  _WORLD["world"] = world


def _rates(args: tuple) -> dict[str, float] | None:
  return rates(_WORLD["world"], *args)


def _mean(values) -> float:
  values = list(values)
  return sum(values) / len(values)


def _spread(gains: list[float]) -> dict[str, float]:
  """上がり幅（割合）のまとめ {low 合わない人の平均, mean 全員の平均, high 合う人の平均}（ポイント）。"""
  gains = sorted(gains)
  k = max(1, len(gains) // EDGE)
  return {
    "low": round(100 * _mean(gains[:k]), 1),
    "mean": round(100 * _mean(gains), 1),
    "high": round(100 * _mean(gains[-k:]), 1),
  }


def measure(world: dict, people: list[dict], duels: int = DUELS, foes: int = FOES, jobs: int = 1) -> dict:
  """people にスキルを 1 つずつ付けて測った結果。
  {people: [名前], plain: {duel・elite・boss: 付けないときの勝率}, skills: {ID: {people 測った人数,
  duel・elite・boss: _spread, types: {型: 上がり幅の平均}, gains: [一騎打ちの上がり幅（people の順。持っている人は None）],
  stats: [元になる能力の平均（people の順）]}}}。全員がもう持っているスキルは入れない。"""
  table = [None, *skills(world)]
  tasks = [(who, sid, duels, foes) for sid in table for who in people]
  if jobs > 1:
    with Pool(jobs, _init, (world,)) as p:
      results = p.map(_rates, tasks, chunksize=8)
  else:
    results = [rates(world, *t) for t in tasks]
  n = len(people)
  rows = {sid: results[i * n : (i + 1) * n] for i, sid in enumerate(table)}
  foe_ids = {"duel": list(world["season"]["types"]), "elite": list(world["elites"]), "boss": list(world["bosses"])}
  plain = rows[None]
  out = {}
  for sid in table[1:]:
    pairs = [(a, b) for a, b in zip(rows[sid], plain, strict=True) if a is not None]
    if not pairs:
      continue
    keys = skill_stats(world, sid)
    out[sid] = {
      "people": len(pairs),
      **{f: _spread([_mean(a[x] - b[x] for x in ids) for a, b in pairs]) for f, ids in foe_ids.items()},
      "types": {t: round(100 * _mean(a[t] - b[t] for a, b in pairs), 1) for t in foe_ids["duel"]},
      "gains": [
        None if a is None else round(100 * _mean(a[t] - b[t] for t in foe_ids["duel"]), 1)
        for a, b in zip(rows[sid], plain, strict=True)
      ],
      "stats": [round(_mean(who["stats"][k] for k in keys), 1) for who in people],
    }
  return {
    "people": [who["name"] for who in people],
    "plain": {f: round(100 * _mean(r[x] for r in plain for x in ids), 1) for f, ids in foe_ids.items()},
    "skills": out,
  }


def picks(world: dict, view: dict) -> dict[str, int]:
  """全員が、自分の一騎打ちの上がり幅の大きい順に、枠の数（戦法・禁呪・加護ごと）まで選んだときの、スキルごとの人数。
  上がり幅が 0 以下のもの（効かないもの）は選ばない。同じ幅なら season.json の並びで先のもの。"""
  known = skills(world)
  size = {k: game.tactic_size(world, k) for k in ("elite", "boss")} | {"blessing": game.blessing_size(world)}
  out = {sid: 0 for sid in known if sid in view["skills"]}
  for i in range(len(view["people"])):
    gain = {sid: view["skills"][sid]["gains"][i] or 0 for sid in out}
    for kind, n in size.items():
      own = [sid for sid in out if known[sid]["kind"] == kind and gain[sid] > 0]
      for sid in sorted(own, key=gain.get, reverse=True)[:n]:
        out[sid] += 1
  return out


# ---- 結果のファイル ----------------------------------------------------------------------------
def rules(world: dict, roster: list[dict]) -> str:
  """測った決まりの印（戦いの計算と係数・スキルの効き・型・大物と主の能力・名簿のもとの能力。名前や説明の文は入れない）。"""
  season = world["season"]
  data = {
    "types": {t: x["stats"] for t, x in season["types"].items()},
    "coef": season["combat"]["coef"],
    "total": season["hero"]["total"],
    "tactics": {t: [x["effect"], x["value"], game.tactic_kind(world, t)] for t, x in game.tactics(world).items()},
    "blessings": {b: [x["effect"], x["value"]] for b, x in game.blessings(world).items()},
    "foes": {k: {f: x["stats"] for f, x in world[k].items()} for k in ("elites", "bosses")},
    "roster": {who["id"]: who["stats"] for who in base_subjects(world, roster)},
  }
  key = hashlib.sha256(json.dumps(data, sort_keys=True).encode())
  for stem in ("battle", "skill_power"):
    key.update((common.ROOT / "scripts" / f"{stem}.py").read_bytes())
  return key.hexdigest()


def _view_ok(view) -> bool:
  """結果の 1 つの見方（base・now）が、サイトで読める形か。"""
  num = (int, float)
  try:
    n = len(view["people"])
    datetime.fromisoformat(view["measured"])
    return (
      n > 0
      and isinstance(view["rules"], str)
      and all(isinstance(x, str) for x in view["people"])
      and all(isinstance(view["plain"][f], num) for f in FIGHTS)
      and all(
        isinstance(s["people"], int)
        and all(isinstance(s[f][k], num) for f in FIGHTS for k in ("low", "mean", "high"))
        and all(isinstance(v, num) for v in s["types"].values())
        and len(s["gains"]) == len(s["stats"]) == n
        and all(v is None or isinstance(v, num) for v in s["gains"])
        and all(isinstance(v, num) for v in s["stats"])
        for s in view["skills"].values()
      )
    )
  except (KeyError, TypeError, ValueError, AttributeError):
    return False


def load(path: Path | None) -> dict[str, dict]:
  """結果のファイルから、読める見方だけ {base・now: 結果}。ファイルがない・壊れているときは空（公開を止めない）。"""
  try:
    data = json.loads(path.read_text(encoding="utf-8")) if path else {}
  except (OSError, ValueError):
    return {}
  views = data.get("views") if isinstance(data, dict) else None
  return {v: views[v] for v in VIEWS if _view_ok(views.get(v))} if isinstance(views, dict) else {}


def build(
  world: dict, roster: list[dict], entries: list[tuple[dict, dict]], previous: dict, now: datetime, **kw
) -> dict:
  """結果のファイルの中身 {views: {base, now}}。決まりが前（previous。load の戻り値）と同じなら、base は前のものを使う。
  もののふがまだいなければ、now は入れない。"""
  mark = {"measured": now.isoformat(timespec="seconds"), "rules": rules(world, roster)}
  views = {}
  if previous.get("base", {}).get("rules") == mark["rules"]:
    print("はじめの能力: 決まりが前と同じなので、前の結果を使います")
    views["base"] = previous["base"]
  else:
    views["base"] = mark | measure(world, base_subjects(world, roster), **kw)
  if entries:
    views["now"] = mark | measure(world, now_subjects(world, entries), **kw)
  return {"views": views}


def main() -> None:
  ap = argparse.ArgumentParser(description="スキル（戦法・禁呪・加護）の強さを測って、JSON に書く")
  ap.add_argument("out", type=Path, help="結果を書くファイル")
  ap.add_argument("--previous", type=Path, help="前の結果（決まりが同じなら、はじめの能力の分を使い回す）")
  ap.add_argument("-j", type=int, default=1, help="並べて動かすプロセスの数（既定 1）")
  a = ap.parse_args()
  if a.j < 1:
    ap.error("-j は 1 以上にしてください")
  world = W.load_world()
  roster = store.load_roster(world)
  entries = store.current_entries(world, roster)
  now = datetime.now(UTC).astimezone(common.JST)
  report = build(world, roster, entries, load(a.previous), now, jobs=a.j)
  a.out.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
  print(f"{a.out} に書き出しました（{'・'.join(report['views'])}）")


if __name__ == "__main__":
  main()
