"""戦いを何度も試して、強さを測る（強さの調整に使う。ゲームの状態は変えない）。戦いの処理はゲームと同じ（scripts/battle.py）。

敵（物の怪・大物・主）の強さは、同じ作り方の基準で決める（season.json の combat.standards。決まりは scripts/training.py と
docs/BALANCE.md の「強さの作り方」）。

- 既定: 型（season.json の types）どうしの勝率の表（行の型が列の型に勝つ割合）
- --enemy monster|elite|boss: 型のもののふ 1 人が、各型の敵（能力の合計は種類ごとに一律）に挑んだときの値
  （残り HP か勝つ割合）。型ごとの手強さと、型どうしの相性が分かる
- --calibrate monster|elite|boss: 目安になる、一律の能力の合計（standards の total）を探す（物の怪は全部の型の平均が
  target、大物・主は敵の型ごとのいちばん勝てる型の値の平均が best）。大物・主の合計は変えない（700・850）
  ので、大物・主の結果は参考（大物・主の強さは合わせない）
- --stats: 能力を直に書いたもののふ（「気力,防御,武力,武芸,体力,機動,軍略,見切」の 8 つの数）と、型ごとの勝率
- --skills: 戦法・禁呪・加護を、名簿のもののふ（もとの能力）に 1 つずつ付けたときの勝率の上がり幅
  （サイトのスキルのページの「スキルの強さ」と同じ測定。値を直す前と後を比べる。scripts/skill_power.py）

使い方:
  python tools/battle_sim.py
  python tools/battle_sim.py --enemy boss
  python tools/battle_sim.py --calibrate elite -j 4
  python tools/battle_sim.py --stats 40,60,70,50,60,40,40,40
  python tools/battle_sim.py --skills -j 4
"""

from __future__ import annotations

import argparse
import contextlib
import math
import sys
from multiprocessing import Pool
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import battle as B  # noqa: E402
import skill_power  # noqa: E402
import store  # noqa: E402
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
  """目安と比べる値の呼び名（全体の平均・いちばん勝てる型の、平均）。"""
  return "いちばん勝てる型の、平均" if "best" in training.standard(world, kind) else "全体の平均"


def aim_text(world: dict, kind: str) -> str:
  """目安の言葉（例: 全体の平均 80%・いちばん勝てる型の、平均 50%）。"""
  return f"{aim_label(world, kind)} {training.goal(world, kind):.0%}"


def heading(world: dict, kind: str, n: int) -> str:
  std = training.standard(world, kind)
  what = W.MEASURES[std["measure"]]
  return (
    f"{std['name']}に {std['size']} 人で挑んだときの{what}（もののふの型 {len(training.combos(world, kind))} 通り。"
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
  print("もののふ＼型\t" + "\t".join(short(world, ft) for ft in table))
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


def print_skills(world: dict, duels: int, jobs: int) -> None:
  """スキルの強さ（一騎打ちの平均の高い順）。"""
  people = skill_power.base_subjects(world, store.load_roster(world))
  foes = math.ceil(duels * skill_power.FOES / skill_power.DUELS)
  result = skill_power.measure(world, people, duels, foes, jobs)
  names, plain = skill_power.skills(world), result["plain"]
  print(
    f"名簿の {len(people)} 人（もとの能力）に 1 つずつ付けたときの、勝率の上がり幅（ポイント。型ごとに {duels} 戦、大物・主は 1 体ごとに {foes} 戦）。"
    f"付けないとき: 一騎打ち {plain['duel']:.1f}%・大物 {plain['elite']:.1f}%・主 {plain['boss']:.1f}%"
  )
  types = list(world["season"]["types"])
  for kind, label in (("elite", "戦法"), ("boss", "禁呪"), ("blessing", "加護")):
    print(f"\n{label}\t平均\t合わない人\t合う人\t大物\t主\t" + "\t".join(f"対{short(world, t)}" for t in types))
    rows = [(names[sid]["name"], x) for sid, x in result["skills"].items() if names[sid]["kind"] == kind]
    for name, x in sorted(rows, key=lambda row: -row[1]["duel"]["mean"]):
      values = [*(x["duel"][k] for k in ("mean", "low", "high")), x["elite"]["mean"], x["boss"]["mean"]]
      print(name + "\t" + "\t".join(f"{v:+.1f}" for v in [*values, *(x["types"][t] for t in types)]))


def main() -> int:
  ap = argparse.ArgumentParser(description="戦いを何度も試して、強さを測る")
  mode = ap.add_mutually_exclusive_group()
  mode.add_argument("--enemy", choices=W.ENEMY_KINDS, help="型ごとの敵（物の怪・大物・主）に挑んだときの値")
  mode.add_argument(
    "--calibrate",
    choices=W.ENEMY_KINDS,
    help="敵の一律の能力の合計（standards の total）を探す（大物・主は参考。合計は変えない）",
  )
  mode.add_argument("--stats", help="能力を直に書いたもののふと、型ごとの勝率")
  mode.add_argument("--skills", action="store_true", help="戦法・禁呪・加護を 1 つずつ付けたときの、勝率の上がり幅")
  ap.add_argument(
    "-n",
    type=int,
    default=None,
    help=(
      f"組み合わせごとに戦う回数（既定: 型どうしは {training.TRIALS}、敵は standard_fights を割った数、--skills は {skill_power.DUELS}）"
    ),
  )
  ap.add_argument(
    "-j", type=int, default=1, help="--enemy・--calibrate・--skills で、並べて動かすプロセスの数（既定 1）"
  )
  a = ap.parse_args()
  if (a.n is not None and a.n < 1) or a.j < 1:
    ap.error("-n・-j は 1 以上にしてください")
  world = W.load_world()
  types = world["season"]["types"]
  if a.enemy:
    print_enemy(world, a.enemy, a.n or training.per_combo(world, a.enemy), a.j)
  elif a.calibrate:
    run_calibrate(world, a.calibrate, a.n or training.per_combo(world, a.calibrate), a.j)
  elif a.skills:
    print_skills(world, a.n or skill_power.DUELS, a.j)
  elif a.stats:
    me = parse_stats(a.stats)
    coef = world["season"]["combat"]["coef"]
    n = a.n or training.TRIALS
    print(f"能力 {a.stats}（最大 HP {B.max_hp(me, coef)}）の勝率（各 {n} 戦）")
    for tid, t in types.items():
      rate = training.win_rate(world, me, t["stats"], n, f"stats-{tid}")
      print(f"  対 {t['name']}: {rate:.1%}")
  else:
    n = a.n or training.TRIALS
    print(f"行の型が列の型に勝つ割合（各 {n} 戦。先に並ぶ側は交互）")
    print_table(world, training.type_table(world, n), "型＼相手")
  return 0


if __name__ == "__main__":
  sys.exit(main())
