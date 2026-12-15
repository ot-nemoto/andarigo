"""戦いを何度も試して、強さを測る（強さの調整に使う。ゲームの状態は変えない）。戦いの処理はゲームと同じ（scripts/battle.py）。

敵（物の怪・大物・主）の強さは、同じ作り方の基準で決める（season.json の combat.standards。決まりは scripts/training.py と
docs/BALANCE.md の「強さの作り方」）。

- 既定: 型（season.json の types）どうしの勝率の表（行の型が列の型に勝つ割合）
- --enemy monster|elite|boss: 型のもののふ（の組み合わせ）が、各型の敵（能力の合計は種類ごとに一律）に挑んだときの値
  （残り HP か勝つ割合）。型ごとの手強さと、組み合わせごとの相性が分かる
- --calibrate monster|elite|boss: 目安になる、一律の能力の合計（standards の total）を探す（物の怪は全部の型・全部の
  組み合わせの平均が target、大物・主は型ごとのいちばん勝てる組の値の平均が best）。大物・主の合計は変えない（730・920）
  ので、大物・主の結果は参考。大物・主は --deal で 1 体ごとに合わせる
- --deal elite|boss: 大物・主ごとに、いちばん勝てる組の勝つ割合が目安（standards の best）±5% になる、能力を配る乱数の種
  （monsters.json の deal）を 0 から順に探す。見つけた値は monsters.json に書く
- --stats: 能力を直に書いたもののふ（「弓術,守り,武力,武芸,体力,機動,軍略,見切り」の 8 つの数）と、型ごとの勝率

使い方:
  python tools/battle_sim.py
  python tools/battle_sim.py --enemy boss
  python tools/battle_sim.py --calibrate elite -j 4
  python tools/battle_sim.py --deal elite -j 4
  python tools/battle_sim.py --stats 40,60,70,50,60,40,40,40
"""

from __future__ import annotations

import argparse
import contextlib
import sys
from multiprocessing import Pool
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import battle as B  # noqa: E402
import training  # noqa: E402
import world as W  # noqa: E402


def short(world: dict, tid: str) -> str:
  return world["season"]["types"][tid]["name"]


def combo_name(world: dict, combo: str) -> str:
  return "+".join(short(world, t) for t in combo.split("+"))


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


def aim_label(world: dict, kind: str) -> str:
  """目安と比べる値の呼び名（全体の平均・いちばん勝てる組の、型の平均）。"""
  return "いちばん勝てる組の、型の平均" if "best" in training.standard(world, kind) else "全体の平均"


def aim_text(world: dict, kind: str) -> str:
  """目安の言葉（例: 全体の平均 80%・いちばん勝てる組の、型の平均 50%）。"""
  return f"{aim_label(world, kind)} {training.goal(world, kind):.0%}"


def heading(world: dict, kind: str, n: int) -> str:
  std = training.standard(world, kind)
  what = W.MEASURES[std["measure"]]
  return (
    f"{std['name']}に {std['size']} 人で挑んだときの{what}（型の組み合わせ {len(training.combos(world, kind))} 通り。"
    f"各 {n} 戦。目安は{aim_text(world, kind)}）"
  )


def print_rows(world: dict, table: dict[str, dict]) -> None:
  print("型\t平均\t最低\t最高")
  for ft, row in table.items():
    print(
      f"{short(world, ft)}\t{row['mean']:.1%}"
      f"\t{row['low']:.1%}（{combo_name(world, row['low_combo'])}）\t{row['high']:.1%}（{combo_name(world, row['high_combo'])}）"
    )
  print(f"全体\t{training.overall(table):.1%}\t\t{training.best_mean(table):.1%}（最高の平均）")


def print_enemy(world: dict, kind: str, n: int, jobs: int) -> None:
  std = training.standard(world, kind)
  print(heading(world, kind, n) + f"。能力の合計 {std['total']:g}（一律）")
  with pool(jobs) as mapper:
    table = training.enemy_table(world, kind, n, None, mapper)
  print_rows(world, table)
  print()
  print("組み合わせ＼型\t" + "\t".join(short(world, ft) for ft in table))
  for combo in training.combos(world, kind):
    print(combo_name(world, combo) + "\t" + "\t".join(f"{row['values'][combo]:.1%}" for row in table.values()))


@contextlib.contextmanager
def pool(jobs: int):
  """jobs が 2 以上なら、型ごとの測定を並べて動かす Pool.imap を渡す（1 なら None: その場で順に測る）。"""
  if jobs < 2:
    yield None
    return
  with Pool(jobs) as p:
    yield p.imap


def run_calibrate(world: dict, kind: str, n: int, jobs: int) -> None:
  std = training.standard(world, kind)
  print("目安になる、一律の能力の合計を探す。" + heading(world, kind, n))
  with pool(jobs) as mapper:
    result = training.calibrate(world, kind, n, mapper=mapper)
  print(f"合計 {result['total']}（今 {std['total']:g}）  {aim_label(world, kind)} {result['score']:.1%}")
  print_rows(world, result["table"])


def _pick_one(args: tuple) -> tuple[str, dict]:
  kind, fid, n = args
  world = W.load_world()
  foe = world["elites" if kind == "elite" else "bosses"][fid]
  return fid, training.pick_deal(world, kind, foe, n)


def run_deal(world: dict, kind: str, n: int, jobs: int) -> None:
  """大物・主ごとに、いちばん勝てる組の勝つ割合が目安に近い deal を探す（monsters.json に書く値）。"""
  std = training.standard(world, kind)
  foes = world["elites" if kind == "elite" else "bosses"]
  print(
    f"{std['name']}ごとに、いちばん勝てる組の勝つ割合が {std['best']:.0%}±{training.BEST_TOLERANCE:.0%} になる deal を探す"
    f"（型の組み合わせ {len(training.combos(world, kind))} 通り。各 {n} 戦。開いた町の{std['name']}だけ）"
  )
  args = [(kind, fid, n) for fid in foes]
  if jobs < 2:
    results = [_pick_one(a) for a in args]
  else:
    with Pool(jobs) as p:
      results = p.map(_pick_one, args)
  print("ID	名前	deal（今）	いちばん勝てる組	全体の平均")
  for fid, r in results:
    print(
      f"{fid}\t{foes[fid]['name']}\t{r['deal']}（{foes[fid].get('deal', 0)}）"
      f"\t{r['best']:.1%}（{combo_name(world, r['best_combo'])}）\t{r['mean']:.1%}"
    )


def main() -> int:
  ap = argparse.ArgumentParser(description="戦いを何度も試して、強さを測る")
  mode = ap.add_mutually_exclusive_group()
  mode.add_argument("--enemy", choices=W.ENEMY_KINDS, help="型ごとの敵（物の怪・大物・主）に挑んだときの値")
  mode.add_argument(
    "--calibrate",
    choices=W.ENEMY_KINDS,
    help="敵の一律の能力の合計（standards の total）を探す（大物・主は参考。合計は変えず --deal で合わせる）",
  )
  mode.add_argument("--stats", help="能力を直に書いたもののふと、型ごとの勝率")
  mode.add_argument(
    "--deal",
    choices=("elite", "boss"),
    help="大物・主ごとに、いちばん勝てる組の勝つ割合が目安（best）になる deal を探す",
  )
  ap.add_argument(
    "-n",
    type=int,
    default=None,
    help=(
      f"組み合わせごとに戦う回数（既定: 型どうしは {training.TRIALS}、敵は standard_fights を割った数、"
      f"--deal は {training.BEST_TRIALS}）"
    ),
  )
  ap.add_argument("-j", type=int, default=1, help="--enemy・--calibrate・--deal で、並べて動かすプロセスの数（既定 1）")
  a = ap.parse_args()
  if (a.n is not None and a.n < 1) or a.j < 1:
    ap.error("-n・-j は 1 以上にしてください")
  world = W.load_world()
  types = world["season"]["types"]
  if a.enemy:
    print_enemy(world, a.enemy, a.n or training.per_combo(world, a.enemy), a.j)
  elif a.calibrate:
    run_calibrate(world, a.calibrate, a.n or training.per_combo(world, a.calibrate), a.j)
  elif a.deal:
    run_deal(world, a.deal, a.n or training.BEST_TRIALS, a.j)
  elif a.stats:
    me = parse_stats(a.stats)
    coef = world["season"]["combat"]["coef"]
    n = a.n or training.TRIALS
    print(
      f"能力 {a.stats}（最大 HP {B.max_hp(me, coef)}、{'射手' if B.is_ranged(me, coef) else '近間'}）の勝率（各 {n} 戦）"
    )
    for tid, t in types.items():
      rate = training.win_rate(world, me, t["stats"], None, None, n, f"stats-{tid}")
      print(f"  対 {t['name']}: {rate:.1%}")
  else:
    n = a.n or training.TRIALS
    print(f"行の型が列の型に勝つ割合（各 {n} 戦。先に並ぶ側は交互）")
    print_table(world, training.type_table(world, n), "型＼相手")
  return 0


if __name__ == "__main__":
  sys.exit(main())
