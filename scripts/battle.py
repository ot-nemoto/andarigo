"""一騎打ちのリアルタイム戦闘（気力版。#580）。

能力は 8 つ（気力・防御・武力・武芸・体力・機動・軍略・見切）。時間は 0.1 秒刻みで進み、両者はそれぞれ自分の
攻撃間隔で同時に動く。始まって approach 秒で近間に入り、斬り合う（遠間と射手はない）。
時間がたつと、防御・武力・武芸・機動・軍略・見切が落ちる（疲れ）。気力が高いほど落ち方がゆるい（体力と気力は落ちない）。
係数は season.json の combat.coef（DEFAULT_COEF と同じ形）。計算式は docs/BATTLE.md を参照。

もののふは HP を戦いのあとも持ち越すので、始まりの HP を渡せる（渡さなければ最大 HP から）。

大物・主とは、何人かで同時に戦う（fight_party）。大物・主の HP は foe_hp 倍、疲れ方は party_fade 倍で、
大物の狙いは、倒れていないもののふからランダムに選ぶ（taunt 0。#586）。

戦法の効き方（ARTS。#566 の技を #574 で戦法に）は、fighter の arts（{効き方: 効き}）で渡す。戦法は season.json の tactics
（主の戦法は禁呪。#582）。効きは、元の大物・主の型の要の能力に比例する（#584）。fighter を作るとき、戦い始めの能力で
数に直して fx に持つ。
"""

from __future__ import annotations

import math
import random
from itertools import zip_longest

STATS = ("spi", "guard", "might", "art", "vit", "mob", "wit", "sight")
STAT_NAMES = {
  "spi": "気力",
  "guard": "防御",
  "might": "武力",
  "art": "武芸",
  "vit": "体力",
  "mob": "機動",
  "wit": "軍略",
  "sight": "見切",
}
FADE = ("guard", "might", "art", "mob", "wit", "sight")  # 疲れで落ちる能力（体力と気力は落ちない）

# 戦法の効き方（#584。元の大物・主の型の要の能力に合わせる）。効き（value）の意味（能力は持ち主の、戦い始めの能力）:
#   undying    不屈   戦いに 1 度、倒れる一撃を value×(体力＋機動)÷2 の割合で耐え、最大 HP の 30% で踏みとどまる
#   charge     猛進   一撃が (1 + value×((体力＋機動)÷2 − 40)) 倍（40 より下なら効かない）
#   focus      調息   1 秒ごとに最大 HP の value×気力 の割合だけ戻る
#   parry      受太刀 相手の一撃をガードしたら、自分の一撃（相手の防御で減る）× value×防御 で斬り返す
#   afterimage 残影   かわしたときの反撃が (1 + value×見切) 倍
#   insight    看破   読み打ちの倍率が value×軍略 だけ上がる
#   combo      連撃   一撃が当たったら（ガードされずに）、value×武芸 の割合でもう一撃（同じ重さ。かわされず、ガードもされない）
#   wall       鉄壁   受ける一撃（ガードして通る分・受太刀も）が (1 − value×((防御＋見切)÷2 − 40)) 倍（反撃は変わらない）
#   barrier    結界   組の全員の防御・見切が (1 + value×(防御＋見切)÷2) 倍（禁呪）
#   nectar     甘露   組の全員の疲れ方が value×(気力＋体力)÷2 の割合だけゆるく、1 秒ごとに最大 HP の
#                     value÷75×(気力＋体力)÷2 の割合だけ戻る（禁呪）
# 禁呪（AURA_ARTS）は、大物・主や団体戦では組の全員にも効く。持ち主の能力で数に直し、組の中で一番大きい効きだけ（重ならない）。
ARTS = ("undying", "charge", "focus", "parry", "afterimage", "insight", "combo", "wall", "barrier", "nectar")
AURA_ARTS = ("barrier", "nectar")  # 組の全員に効く効き方
# 同じ効き方の戦法を 2 つ以上持つときは足し合わせ、この上限で止める（#574）
ART_CAPS = {
  "undying": 0.02,
  "charge": 0.02,
  "focus": 0.0002,
  "parry": 0.01,
  "afterimage": 0.015,
  "insight": 0.015,
  "combo": 0.008,
  "wall": 0.02,
  "barrier": 0.02,
  "nectar": 0.015,
}
# 数に直した効きの上限
GUTS_HP = 0.3  # 不屈で踏みとどまる HP（最大 HP の割合）
COMBO_MAX = 0.8  # 連撃の割合
WALL_MAX = 0.6  # 鉄壁で軽くなる割合
TENACITY_MAX = 0.8  # 甘露で疲れ方がゆるくなる割合
NECTAR_REGEN = 75  # 甘露の HP の戻り = 疲れのゆるさの value ÷ 75
LINE = 40  # 猛進・鉄壁が効き始める能力（要の能力の平均）


def combine(effects: list[tuple[str, float]]) -> dict:
  """戦法の効き（[(効き方, 効き)]）を、効き方ごとに足し合わせる（ART_CAPS で止める）。fighter の arts に渡す形。"""
  out: dict = {}
  for aid, v in effects:
    out[aid] = min(ART_CAPS[aid], out.get(aid, 0) + v)
  return out


def _avg(stats: dict, *keys: str) -> float:
  return sum(stats[k] for k in keys) / len(keys)


def resolve(arts: dict, stats: dict) -> dict:
  """自分だけに効く戦法（arts）を、持ち主の能力 stats で数に直す（{guts, dmg_mul, regen, parry, ctr_mul, read_add,
  combo, wall}。効かないものは入れない）。"""
  fx: dict = {}
  if v := arts.get("undying"):
    fx["guts"] = min(1.0, v * _avg(stats, "vit", "mob"))
  if v := arts.get("charge"):
    fx["dmg_mul"] = 1 + v * max(0.0, _avg(stats, "vit", "mob") - LINE)
  if v := arts.get("focus"):
    fx["regen"] = v * stats["spi"]
  if v := arts.get("parry"):
    fx["parry"] = v * stats["guard"]
  if v := arts.get("afterimage"):
    fx["ctr_mul"] = 1 + v * stats["sight"]
  if v := arts.get("insight"):
    fx["read_add"] = v * stats["wit"]
  if v := arts.get("combo"):
    fx["combo"] = min(COMBO_MAX, v * stats["art"])
  if v := arts.get("wall"):
    fx["wall"] = min(WALL_MAX, v * max(0.0, _avg(stats, "guard", "sight") - LINE))
  return fx


def _aura_of(arts: dict, stats: dict) -> dict:
  """禁呪（組の全員に効く戦法）を、持ち主の能力 stats で数に直す（{barrier, tenacity, regen}）。"""
  out: dict = {}
  if v := arts.get("barrier"):
    out["barrier"] = v * _avg(stats, "guard", "sight")
  if v := arts.get("nectar"):
    x = _avg(stats, "spi", "vit")
    out["tenacity"] = min(TENACITY_MAX, v * x)
    out["regen"] = v / NECTAR_REGEN * x
  return out


def _larger(dicts) -> dict:
  out: dict = {}
  for d in dicts:
    for k, v in d.items():
      out[k] = max(out.get(k, 0), v)
  return out


# 係数（気力版。#580）。season.json の combat.coef も同じキーで書く
DEFAULT_COEF = {
  "hp0": 600,  # HP = 600 + 5.98×体力
  "hp": 5.98,
  "approach": 4.0,  # 4 秒で近間
  "mel_cd0": 2.4,  # 攻撃間隔 = 2.4 − 0.00519×武芸 − 0.00731×機動（下限 0.6 秒）
  "mel_cd": 0.00519,
  "mel_cd_mob": 0.00731,
  "mel_cd_min": 0.6,
  "first_k": 0.00556,  # 近間に入ったときの先制
  "art_share": 0.289,  # 攻め = 武力×(1 − 0.289) + 武芸×0.289
  "dmg0": 90,  # 一撃 = 90 + 2.44×攻め
  "dmg": 2.44,
  "mel_guard": 0.00533,  # 一撃の軽減: ×(1 − 0.533%×相手の防御)（0.1 倍まで）
  "crit": 0.006,  # 会心: 0.6%×軍略で 2 倍
  "crit_mul": 2.0,
  "ev_max": 0.821,  # 回避と反撃
  "ev_tau": 161,
  "ev_mob_w": 0.535,
  "ev_pt": 190,
  "counter": 1.67,
  "ctr_mob": 0.00239,  # 反撃の軽減: ×(1 − 0.239%×自分の機動)（0.2 倍まで）
  "gd_max": 0.87,  # ガードと読み打ち
  "gd_tau": 38.6,
  "gd_pt": 88.1,
  "gd_through": 0.169,
  "read_mul": 1.36,
  "fade_rate": 0.0686,  # 疲れ: 能力の残り = 1 − 6.86%×(経った秒 − 4)×e^(−気力/71.8)（下限 18.5%）
  "fade_tau": 71.8,
  "fade_min": 0.185,
  "fade_start": 4.0,
  "time_limit": 90,
  "party_time_limit": 180,  # 何人かで戦うときの時間切れ（大物・主が逃げる）
  "foe_hp": 1.0,  # 大物・主の HP の倍率
  "taunt": 0.0,  # 大物・主の狙い: e^(taunt×(防御 + 体力)/100) の重みの抽選（0 ならランダム。#586）
  "party_fade": 1.0,  # 大物・主との戦いの疲れ方の倍率
  "dt": 0.1,
}


def max_hp(stats: dict, coef: dict | None = None) -> int:
  """最大 HP（600 + 5.98×体力 を四捨五入。1 より下にはならない）。"""
  c = coef or DEFAULT_COEF
  return max(1, math.floor(c["hp0"] + c["hp"] * stats["vit"] + 0.5))


def fade(spi: float, t: float, c: dict, k: float = 1.0) -> float:
  """t 秒たったときの能力の残り（疲れ。気力が高いほどゆるい）。k は疲れ方の倍率（大物・主との戦い・甘露）。"""
  return max(c["fade_min"], 1 - c["fade_rate"] * k * max(0.0, t - c["fade_start"]) * math.exp(-spi / c["fade_tau"]))


def aura(members: list[tuple[dict, dict]]) -> dict:
  """組の全員に効く禁呪（結界・甘露）。members は組の [(能力, 戦法の効き)]。持ち主の能力で数に直し、
  組の中で一番大きい効きだけ（重ならない）。fighter の team に渡す形。"""
  return _larger(_aura_of(arts, stats) for stats, arts in members)


def fighter(
  stats: dict,
  hp: float | None = None,
  coef: dict | None = None,
  arts: dict | None = None,
  team: dict | None = None,
) -> dict:
  """戦う者。stats は 8 つの能力（STATS）。hp を省くと最大 HP から始める。
  arts は自分の戦法の効き（{効き方: 効き}。combine の戻り値）、team は組の全員に効く禁呪（aura の戻り値）。
  戦法は stats（結界で上がる前）で数に直して fx に持つ。自分の禁呪と組の禁呪は、大きいほうだけ効く。
  s0 は戦い始めの能力、s は疲れで落ちた今の能力（_refresh で毎 0.1 秒決め直す）。"""
  c = coef or DEFAULT_COEF
  arts = arts or {}
  fx = resolve(arts, stats)
  tm = _larger([_aura_of(arts, stats), team or {}])
  if g := tm.get("barrier"):
    stats = {k: v * (1 + g) if k in ("guard", "sight") else v for k, v in stats.items()}
  if tm.get("tenacity"):
    fx["tenacity"] = tm["tenacity"]
  if tm.get("regen"):
    fx["regen"] = fx.get("regen", 0) + tm["regen"]
  base = {k: stats[k] for k in STATS}
  top = c["hp0"] + c["hp"] * base["vit"]  # 戦いの中は小数のまま（表示と状態は max_hp で四捨五入した値）
  f = {
    "s0": base,
    "s": dict(base),
    "hp_max": top,
    "hp": top if hp is None else min(hp, top),
    "fx": fx,
    "guts": fx.get("guts", 0),  # 不屈で耐える割合（耐えたら 0。戦いに 1 度）
  }
  _refresh(f, 0.0, c)
  return f


def _refresh(f: dict, t: float, c: dict, k: float = 1.0) -> None:
  """t 秒たったときの能力（疲れ）と攻撃間隔を決め直す。k は疲れ方の倍率（甘露でさらにゆるくなる）。"""
  m = fade(f["s0"]["spi"], t, c, k * (1 - f["fx"].get("tenacity", 0)))
  for key in FADE:
    f["s"][key] = f["s0"][key] * m
  s = f["s"]
  itv = max(c["mel_cd_min"], c["mel_cd0"] - c["mel_cd"] * s["art"] - c["mel_cd_mob"] * s["mob"])
  f["itv"] = itv


def _hurt(f: dict, dmg: float, rng: random.Random) -> None:
  """f が dmg を受ける。倒れる一撃でも、不屈が残っていれば、その割合で最大 HP の GUTS_HP で踏みとどまる
  （耐えても耐えなくても、戦いに 1 度）。そのあと、薬を持っていれば使う（_medicate）。"""
  f["hp"] -= dmg
  if f["hp"] <= 0 and f.get("guts"):
    if rng.random() < f["guts"]:
      f["hp"] = f["hp_max"] * GUTS_HP
    f["guts"] = 0
  _medicate(f)


def _medicate(f: dict) -> None:
  """薬（f["meds"]: 戻る割合の一覧。先頭から使う）を持っていて、倒れておらず、HP が最大 HP の f["med_below"] を
  下回っていたら、1 つ使って最大 HP のその割合だけ戻す（#594。持たせるのはゲームの側）。"""
  meds = f.get("meds")
  if meds and 0 < f["hp"] < f["hp_max"] * f["med_below"]:
    f["hp"] = min(f["hp_max"], f["hp"] + f["hp_max"] * meds.pop(0))


def _tick(f: dict, dt: float) -> None:
  """0.1 秒たった: 攻撃の待ちを減らし、調息・甘露があれば HP が戻る。"""
  f["cm"] -= dt
  if (v := f["fx"].get("regen")) and 0 < f["hp"] < f["hp_max"]:
    f["hp"] = min(f["hp_max"], f["hp"] + f["hp_max"] * v * dt)


def _first_wait(me: dict, op: dict, c: dict) -> float:
  """近間に入ったとき（狙いを選び直したときも）の、最初の一撃までの時間（攻撃間隔 × 0〜1。機動の高いほうが早い）。"""
  return me["itv"] * min(1.0, max(0.0, 0.5 - c["first_k"] * (me["s"]["mob"] - op["s"]["mob"])))


def _attack(s: dict, c: dict) -> float:
  """攻め（武力と武芸を art_share で合わせたもの）。"""
  return s["might"] * (1 - c["art_share"]) + s["art"] * c["art_share"]


def _strike(me: dict, op: dict, rng: random.Random, c: dict) -> None:
  """me が op を攻める（攻撃の時が来ていれば）。回避 → ガード → 読み打ち → 命中。HP を書き換える。
  戦法（#584）: 猛進・受太刀・残影・看破・連撃・鉄壁・不屈もここで効かせる。"""
  if me["cm"] > 0:
    return
  me["cm"] = me["itv"]
  s, o = me["s"], op["s"]
  mx, ox = me["fx"], op["fx"]
  ev = c["ev_max"] * (1 - math.exp(-(o["sight"] + c["ev_mob_w"] * o["mob"]) / c["ev_tau"]))
  ev *= math.exp(-s["art"] / c["ev_pt"])
  gd0 = c["gd_max"] * (1 - math.exp(-o["guard"] / c["gd_tau"]))
  gd = gd0 * math.exp(-s["wit"] / c["gd_pt"])
  rd = gd0 - gd
  dmg = (c["dmg0"] + c["dmg"] * _attack(s, c)) * max(0.1, 1 - c["mel_guard"] * o["guard"])
  dmg *= (1 - ox.get("wall", 0)) * mx.get("dmg_mul", 1)
  r = rng.random()
  if r < ev:  # かわされて、反撃を受ける（自分の機動で減る。相手の残影で重い）
    back = c["counter"] * (c["dmg0"] + c["dmg"] * _attack(o, c))
    _hurt(me, back * max(0.2, 1 - c["ctr_mob"] * s["mob"]) * ox.get("ctr_mul", 1), rng)
  elif r < ev + gd:  # ガード（相手の受太刀なら、斬り返される）
    _hurt(op, dmg * c["gd_through"], rng)
    if p := ox.get("parry"):
      back = (c["dmg0"] + c["dmg"] * _attack(o, c)) * max(0.1, 1 - c["mel_guard"] * s["guard"])
      _hurt(me, back * p * (1 - mx.get("wall", 0)), rng)
  else:
    if rng.random() < c["crit"] * s["wit"]:
      dmg *= c["crit_mul"]
    _hurt(op, dmg * (c["read_mul"] + mx.get("read_add", 0) if r < ev + gd + rd else 1.0), rng)
    if (k := mx.get("combo")) and op["hp"] > 0 and rng.random() < k:  # 連撃: もう一撃
      _hurt(op, dmg, rng)


def fight(a: dict, b: dict, rng: random.Random, coef: dict | None = None) -> dict:
  """a と b（fighter）が戦う。a・b の hp は書き換える（戦いのあとの残り HP）。
  戻り値: {"winner": 0 か 1, "time": 決着の秒, "timeout": 時間切れか}。
  時間切れなら、残り HP の割合が多いほうの勝ち（同じなら抽選）。同じ 0.1 秒の中では a が先に動く。"""
  c = coef or DEFAULT_COEF
  F = [a, b]
  dt = c["dt"]
  near, t = False, 0.0

  def done(i: int, timeout: bool = False) -> dict:
    for f in F:
      f.pop("cm", None)
      f["hp"] = max(0.0, f["hp"])
    return {"winner": i, "time": round(t, 1), "timeout": timeout}

  for f in F:
    f["cm"] = 0.0
  while t < c["time_limit"]:
    for f in F:
      _refresh(f, t, c)
    if not near and t >= c["approach"] - 1e-9:
      near = True
      for i in (0, 1):
        F[i]["cm"] = _first_wait(F[i], F[1 - i], c)
    for i in (0, 1):
      me, op = F[i], F[1 - i]
      _tick(me, dt)
      if near:
        _strike(me, op, rng, c)
      if op["hp"] <= 0 and me["hp"] > 0:
        return done(i)
      if me["hp"] <= 0:
        return done(1 - i)
    t += dt

  ra, rb = a["hp"] / a["hp_max"], b["hp"] / b["hp_max"]
  return done(rng.randrange(2) if ra == rb else (0 if ra > rb else 1), timeout=True)


def _aim(party: list[dict], left: list[int], rng: random.Random, c: dict) -> int:
  """大物・主の狙い: 倒れていないもののふ（left の番号）から、e^(taunt×(防御 + 体力)/100) の重みで抽選する。"""
  v = [c["taunt"] * (party[i]["s0"]["guard"] + party[i]["s0"]["vit"]) / 100 for i in left]
  w = [math.exp(x - max(v)) for x in v]  # いちばん大きい重みを 1 にそろえる（大きな能力でもあふれない）
  r = rng.random() * sum(w)
  for i, x in zip(left, w):
    if r < x:
      return i
    r -= x
  return left[-1]


def fight_party(party: list[dict], foe: dict, rng: random.Random, coef: dict | None = None) -> dict:
  """何人か（party。fighter の一覧）が、大物・主（foe）と同時に戦う。HP は書き換える。
  大物・主の HP は foe_hp 倍（満タンから）、全員の疲れ方は party_fade 倍。approach 秒で全員が近間に入る。
  大物は 1 人（狙い）だけを攻める。狙いは e^(taunt×(防御 + 体力)/100) の重みの抽選で決め（taunt 0 ならランダム）、倒れたら残りから選び直す。
  同じ 0.1 秒の中では、party の順に動き、大物が最後に動く。party_time_limit 秒で決着がつかなければ、大物が逃げる（負け）。
  戻り値: {"win": もののふが勝ったか, "time": 決着の秒, "timeout": 時間切れか, "down": 倒れた人数}。"""
  c = coef or DEFAULT_COEF
  dt, k = c["dt"], c["party_fade"]
  foe["hp_max"] *= c["foe_hp"]
  foe["hp"] = foe["hp_max"]
  everyone = [*party, foe]
  for f in everyone:
    f["cm"] = 0.0
  target = _aim(party, list(range(len(party))), rng, c)
  near, t = False, 0.0

  def done(win: bool, timeout: bool = False) -> dict:
    for f in everyone:
      f.pop("cm", None)
      f["hp"] = max(0.0, f["hp"])
    return {"win": win, "time": round(t, 1), "timeout": timeout, "down": sum(f["hp"] <= 0 for f in party)}

  while t < c["party_time_limit"]:
    for f in everyone:
      _refresh(f, t, c, k)
    if not near and t >= c["approach"] - 1e-9:
      near = True
      for h in party:
        h["cm"] = _first_wait(h, foe, c)
      foe["cm"] = _first_wait(foe, party[target], c)
    for h in party:
      if h["hp"] <= 0:
        continue
      _tick(h, dt)
      if near:
        _strike(h, foe, rng, c)
      if foe["hp"] <= 0:
        return done(True)
    if party[target]["hp"] <= 0:
      left = [i for i, h in enumerate(party) if h["hp"] > 0]
      if not left:
        return done(False)
      target = _aim(party, left, rng, c)
    _tick(foe, dt)
    if near:
      _strike(foe, party[target], rng, c)
    if foe["hp"] <= 0:  # 反撃で倒れた
      return done(True)
    if all(h["hp"] <= 0 for h in party):
      return done(False)
    t += dt
  return done(False, timeout=True)


def fight_teams(a: list[dict], b: list[dict], rng: random.Random, coef: dict | None = None) -> dict:
  """2 つの組（a・b。fighter の一覧）が同時に戦う（団体戦。#560）。HP は書き換える。
  それぞれが相手の組の生きている 1 人を狙いに抽選し、狙いが倒れたら選び直す。approach 秒で全員が近間に入る
  （近間に入ったあとに狙いを選び直したら、最初の一撃までの時間をとり直す）。疲れ方は一騎打ちと同じ。
  同じ 0.1 秒の中では、両方の組を交互に並べて動き、先に動く組は毎回入れ替える。
  party_time_limit 秒で決着がつかなければ、残り HP の割合（組の合計）が多いほうの勝ち（同じなら抽選）。
  戻り値: {"winner": 0（a）か 1（b）, "time": 決着の秒, "timeout": 時間切れか, "down": [a の倒れた人数, b の倒れた人数]}。"""
  c = coef or DEFAULT_COEF
  dt = c["dt"]
  teams = (a, b)
  everyone = [*a, *b]
  for f in everyone:
    f["cm"] = 0.0
  side = {id(f): 0 for f in a} | {id(f): 1 for f in b}
  target: dict[int, dict] = {}
  near = False

  def aim(f: dict) -> dict | None:
    """f の狙い（倒れていれば、相手の組の生きている人から選び直す）。"""
    o = target.get(id(f))
    if o is None or o["hp"] <= 0:
      left = [x for x in teams[1 - side[id(f)]] if x["hp"] > 0]
      if not left:
        return None
      o = target[id(f)] = rng.choice(left)
      if near:
        f["cm"] = _first_wait(f, o, c)
    return o

  def done(winner: int, timeout: bool = False) -> dict:
    for f in everyone:
      f.pop("cm", None)
      f["hp"] = max(0.0, f["hp"])
    return {
      "winner": winner,
      "time": round(t, 1),
      "timeout": timeout,
      "down": [sum(f["hp"] <= 0 for f in team) for team in teams],
    }

  for f in everyone:
    aim(f)
  t, turn = 0.0, 0
  while t < c["party_time_limit"]:
    first, second = (a, b) if turn % 2 == 0 else (b, a)
    turn += 1
    order = [f for pair in zip_longest(first, second) for f in pair if f is not None]
    for f in everyone:
      _refresh(f, t, c)
    if not near and t >= c["approach"] - 1e-9:
      near = True
      for f in order:
        if f["hp"] > 0 and (o := aim(f)) is not None:
          f["cm"] = _first_wait(f, o, c)
    for f in order:
      if f["hp"] <= 0:
        continue
      o = aim(f)
      if o is None:
        break
      _tick(f, dt)
      if near:
        _strike(f, o, rng, c)
    alive = [any(f["hp"] > 0 for f in team) for team in teams]
    if not all(alive):
      return done(0 if alive[0] else 1) if any(alive) else done(rng.randrange(2))
    t += dt
  ra, rb = (sum(max(0.0, f["hp"]) for f in team) / sum(f["hp_max"] for f in team) for team in teams)
  return done(rng.randrange(2) if ra == rb else (0 if ra > rb else 1), timeout=True)


def scaled(stats: dict, k: float) -> dict:
  """能力を k 倍したもの（物の怪の能力を、型の配分 × 倍率で作るとき）。"""
  return {key: stats[key] * k for key in STATS}
