"""一騎打ちのリアルタイム戦闘（戦国風オートバトルの軍師調整版）。

能力は 8 つ（弓術・守り・武力・武芸・体力・機動・軍略・見切り）。時間は 0.1 秒刻みで進み、両者はそれぞれ自分の
攻撃間隔で同時に動く。距離は「遠間」と「近間」の 2 段階だけで、遠間では矢を射合い、近間では斬り合う。
弓術が ranged_line 以上のもの（射手）は遠間を保とうとし、それ以外は近間に詰めようとする。
係数は season.json の combat.coef（DEFAULT_COEF と同じ形）。計算式は docs/BATTLE.md を参照。

もののふは HP を戦いのあとも持ち越すので、始まりの HP を渡せる（渡さなければ最大 HP から）。
"""

from __future__ import annotations

import math
import random

STATS = ("bow", "guard", "might", "art", "vit", "mob", "wit", "sight")
STAT_NAMES = {
  "bow": "弓術",
  "guard": "守り",
  "might": "武力",
  "art": "武芸",
  "vit": "体力",
  "mob": "機動",
  "wit": "軍略",
  "sight": "見切り",
}

# 係数（軍師調整版）。season.json の combat.coef も同じキーで書く
DEFAULT_COEF = {
  "hp0": 400,  # HP = 400 + 6.24×体力
  "hp": 6.24,
  "bow_cd": 1.5,  # 矢: 1.5 秒ごと、1.43×弓術
  "bow": 1.43,
  "arrow_ev": 0.006,  # 矢の回避: 0.6%×見切り（上限 75%）
  "arrow_ev_cap": 0.75,
  "arrow_guard": 0.0039,  # 矢の軽減: 0.39%×守り
  "ranged_line": 80,  # 弓術 80 以上は射手
  "close_base": 0.343,  # 詰める確率: 34.3% + 0.4%×機動差（5〜90%）
  "close_k": 0.004,
  "esc_base": 0.227,  # 離れる確率: 22.7% + 0.7%×機動差 + 0.2%×(見切り−50)（5〜85%）
  "esc_k": 0.007,
  "esc_mk": 0.002,
  "approach": 4.0,  # 近接型どうしは 4 秒で近間
  "mel_cd0": 1.8,  # 攻撃間隔 = 1.8 − 0.0049×武芸 − 0.0041×機動（下限 0.6 秒）
  "mel_cd": 0.0049,
  "mel_cd_mob": 0.0041,
  "mel_cd_min": 0.6,
  "first_k": 0.0045,  # 近間に入ったときの先制
  "dmg0": 30,  # 近接ダメージ = 30 + 2.48×武力
  "dmg": 2.48,
  "crit": 0.0052,  # 会心: 0.52%×軍略で 2.5 倍
  "crit_mul": 2.5,
  "ev_max": 0.75,  # 回避と反撃
  "ev_tau": 103,
  "ev_mob_w": 0.25,
  "ev_pt": 150,
  "counter": 0.79,
  "gd_max": 0.9,  # ガードと読み打ち
  "gd_tau": 39.5,
  "gd_pt": 60,
  "gd_through": 0.18,
  "read_mul": 1.6,
  "time_limit": 90,
  "dt": 0.1,
}


def max_hp(stats: dict, coef: dict | None = None) -> int:
  """最大 HP（400 + 6.24×体力 を四捨五入。1 より下にはならない）。"""
  c = coef or DEFAULT_COEF
  return max(1, math.floor(c["hp0"] + c["hp"] * stats["vit"] + 0.5))


def is_ranged(stats: dict, coef: dict | None = None) -> bool:
  """射手か（弓術が ranged_line 以上）。もののふは、スキルで上がる前の能力で決める。"""
  return stats["bow"] >= (coef or DEFAULT_COEF)["ranged_line"]


def fighter(stats: dict, ranged: bool | None = None, hp: float | None = None, coef: dict | None = None) -> dict:
  """戦う者。stats は 8 つの能力（STATS）。ranged を省くと能力で決める。hp を省くと最大 HP から始める。"""
  c = coef or DEFAULT_COEF
  top = c["hp0"] + c["hp"] * stats["vit"]  # 戦いの中は小数のまま（表示と状態は max_hp で四捨五入した値）
  return {
    "s": stats,
    "hp_max": top,
    "hp": top if hp is None else min(hp, top),
    "ranged": is_ranged(stats, c) if ranged is None else ranged,
    "itv": max(c["mel_cd_min"], c["mel_cd0"] - c["mel_cd"] * stats["art"] - c["mel_cd_mob"] * stats["mob"]),
  }


def fight(a: dict, b: dict, rng: random.Random, coef: dict | None = None) -> dict:
  """a と b（fighter）が戦う。a・b の hp は書き換える（戦いのあとの残り HP）。
  戻り値: {"winner": 0 か 1, "time": 決着の秒, "timeout": 時間切れか}。
  時間切れなら、残り HP の割合が多いほうの勝ち（同じなら抽選）。同じ 0.1 秒の中では a が先に動く。"""
  c = coef or DEFAULT_COEF
  F = [a, b]
  for f in F:
    f["cb"], f["cm"] = 0.3, 0.0
  dt = c["dt"]
  near, tick, t = False, 0.0, 0.0
  both_melee = not a["ranged"] and not b["ranged"]
  approach_left = c["approach"]

  def enter_near() -> None:
    for i in (0, 1):
      me, op = F[i], F[1 - i]
      f = min(1.0, max(0.0, 0.5 - c["first_k"] * (me["s"]["mob"] - op["s"]["mob"])))
      me["cm"] = me["itv"] * f

  def done(i: int) -> dict:
    for f in F:
      f.pop("cb", None)
      f.pop("cm", None)
      f["hp"] = max(0.0, f["hp"])
    return {"winner": i, "time": round(t, 1), "timeout": False}

  while t < c["time_limit"]:
    tick += dt
    if tick >= 1.0:  # 1 秒ごとの間合いの判定（参照実装と同じく、小数の誤差もそのまま）
      tick = 0.0
      for i in (0, 1):
        me, op = F[i], F[1 - i]
        if not near and not me["ranged"] and op["ranged"]:
          p = c["close_base"] + c["close_k"] * (me["s"]["mob"] - op["s"]["mob"])
          if rng.random() < min(0.9, max(0.05, p)):
            near = True
            enter_near()
        elif near and me["ranged"] and not op["ranged"]:
          p = c["esc_base"] + c["esc_k"] * (me["s"]["mob"] - op["s"]["mob"]) + c["esc_mk"] * (me["s"]["sight"] - 50)
          if rng.random() < min(0.85, max(0.05, p)):
            near = False
    if not near and both_melee:
      approach_left -= dt
      if approach_left <= 0:
        near = True
        enter_near()

    for i in (0, 1):
      me, op = F[i], F[1 - i]
      s, o = me["s"], op["s"]
      me["cb"] -= dt
      me["cm"] -= dt
      if not near:  # 遠間: 弓
        if me["cb"] <= 0 and s["bow"] > 0:
          me["cb"] = c["bow_cd"]
          if rng.random() > min(c["arrow_ev_cap"], c["arrow_ev"] * o["sight"]):
            op["hp"] -= c["bow"] * s["bow"] * max(0.0, 1 - c["arrow_guard"] * o["guard"])
      elif me["cm"] <= 0:  # 近間: 回避 → ガード → 読み打ち → 命中
        me["cm"] = me["itv"]
        ev = c["ev_max"] * (1 - math.exp(-(o["sight"] + c["ev_mob_w"] * o["mob"]) / c["ev_tau"]))
        ev *= math.exp(-s["art"] / c["ev_pt"])
        gd0 = c["gd_max"] * (1 - math.exp(-o["guard"] / c["gd_tau"]))
        gd = gd0 * math.exp(-s["wit"] / c["gd_pt"])
        rd = gd0 - gd
        dmg = c["dmg0"] + c["dmg"] * s["might"]
        r = rng.random()
        if r < ev:  # かわされて、反撃を受ける
          me["hp"] -= c["counter"] * (c["dmg0"] + c["dmg"] * o["might"])
        elif r < ev + gd:  # ガード
          op["hp"] -= dmg * c["gd_through"]
        else:
          if rng.random() < c["crit"] * s["wit"]:
            dmg *= c["crit_mul"]
          op["hp"] -= dmg * (c["read_mul"] if r < ev + gd + rd else 1.0)
      if op["hp"] <= 0 and me["hp"] > 0:
        return done(i)
      if me["hp"] <= 0:
        return done(1 - i)
    t += dt

  ra, rb = a["hp"] / a["hp_max"], b["hp"] / b["hp_max"]
  winner = rng.randrange(2) if ra == rb else (0 if ra > rb else 1)
  result = done(winner)
  result["timeout"] = True
  return result


def scaled(stats: dict, k: float) -> dict:
  """能力を k 倍したもの（物の怪の能力を、型の配分 × 倍率で作るとき）。"""
  return {key: stats[key] * k for key in STATS}
