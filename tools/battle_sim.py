"""戦いを何度も試して、強さを測る（強さの調整に使う。ゲームの状態は変えない）。戦いの処理はゲームと同じ（scripts/battle.py）。

- 既定: 型（season.json の types）どうしの勝率の表（行の型が列の型に勝つ割合）
- --monsters: 型のもののふが、各型の物の怪（能力の合計は monster_total）と戦ったときの残り HP の割合（目安は平均 80%）
- --calibrate: 物の怪の型ごとに、7 つの型との残り HP の平均が --target（既定 80%）になる monster_total を探す
- --stats: 能力を直に書いたもののふ（「弓術,守り,武力,武芸,体力,機動,軍略,見切り」の 8 つの数）と、型ごとの勝率

使い方:
  python tools/battle_sim.py
  python tools/battle_sim.py --monsters -n 2000
  python tools/battle_sim.py --calibrate
  python tools/battle_sim.py --stats 40,60,70,50,60,40,40,40
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import battle as B  # noqa: E402
import training  # noqa: E402
import world as W  # noqa: E402


def short(world: dict, tid: str) -> str:
  return world["season"]["types"][tid]["name"]


def print_table(world: dict, table: dict[str, dict[str, float]], corner: str) -> None:
  """{行: {列: 割合}} を % の表で出す（行と列は型。最後の列は行の平均）。"""
  cols = list(next(iter(table.values())))
  print(corner + "\t" + "\t".join(short(world, c) for c in cols) + "\t平均")
  for row, vals in table.items():
    avg = sum(vals.values()) / len(vals)
    print(short(world, row) + "\t" + "\t".join(f"{vals[c]:.1%}" for c in cols) + f"\t{avg:.1%}")


def parse_stats(text: str) -> dict[str, int]:
  values = [int(x) for x in text.split(",")]
  if len(values) != len(B.STATS) or min(values) < 0:
    raise SystemExit(
      f"--stats には 0 以上の数を {len(B.STATS)} つ、カンマで区切って書いてください（{','.join(B.STAT_NAMES.values())}）"
    )
  return dict(zip(B.STATS, values, strict=True))


def calibrate(world: dict, mt: str, n: int, target: float, steps: int = 12) -> tuple[int, dict[str, float]]:
  """物の怪の型 mt の能力の合計を二分探索で決める（7 つの型の残り HP の平均が target）。(合計, {型: 残り HP})。"""
  types = world["season"]["types"]
  base = types[mt]["stats"]
  ranged = bool(types[mt].get("ranged"))
  lo, hi = 20.0, 2.0 * sum(base.values())

  def measure(total: float) -> dict[str, float]:
    stats = B.scaled(base, total / sum(base.values()))
    return {ht: training.hp_left(world, types[ht]["stats"], stats, ranged, n, f"cal-{mt}-{ht}") for ht in types}

  for _ in range(steps):
    mid = (lo + hi) / 2
    left = measure(mid)
    lo, hi = (mid, hi) if sum(left.values()) / len(left) > target else (lo, mid)
  total = W.half_up((lo + hi) / 2)
  return total, measure(total)


def main() -> int:
  ap = argparse.ArgumentParser(description="戦いを何度も試して、強さを測る")
  mode = ap.add_mutually_exclusive_group()
  mode.add_argument("--monsters", action="store_true", help="型ごとの物の怪と戦ったときの残り HP")
  mode.add_argument("--calibrate", action="store_true", help="物の怪の monster_total を探す")
  mode.add_argument("--stats", help="能力を直に書いたもののふと、型ごとの勝率")
  ap.add_argument("-n", type=int, default=training.TRIALS, help=f"組み合わせごとに戦う回数（既定 {training.TRIALS}）")
  ap.add_argument("--target", type=float, default=training.TARGET, help="--calibrate の残り HP の目安（既定 0.8）")
  a = ap.parse_args()
  if a.n < 1:
    ap.error("-n は 1 以上にしてください")
  world = W.load_world()
  types = world["season"]["types"]
  if a.monsters:
    print(f"物の怪（行）と戦ったあとの、型のもののふ（列）の残り HP の割合（各 {a.n} 戦）")
    print_table(world, training.monster_table(world, a.n), "物の怪＼型")
  elif a.calibrate:
    print(f"残り HP の平均が {a.target:.0%} になる monster_total（各 {a.n} 戦）")
    for mt in types:
      total, left = calibrate(world, mt, a.n, a.target)
      now = types[mt]["monster_total"]
      cells = " ".join(f"{short(world, ht)}{v:.0%}" for ht, v in left.items())
      print(f"{short(world, mt)}: {total}（今 {now}）  {cells}")
  elif a.stats:
    me = parse_stats(a.stats)
    hp = B.max_hp(me, world["season"]["combat"]["coef"])
    print(
      f"能力 {a.stats}（最大 HP {hp}、{'射手' if B.is_ranged(me, world['season']['combat']['coef']) else '近間'}）の勝率（各 {a.n} 戦）"
    )
    for tid, t in types.items():
      rate = training.win_rate(world, me, t["stats"], None, None, a.n, f"stats-{tid}")
      print(f"  対 {t['name']}: {rate:.1%}")
  else:
    print(f"行の型が列の型に勝つ割合（各 {a.n} 戦。先に並ぶ側は交互）")
    print_table(world, training.type_table(world, a.n), "型＼相手")
  return 0


if __name__ == "__main__":
  sys.exit(main())
