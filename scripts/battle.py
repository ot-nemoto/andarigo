"""一騎打ちのリアルタイム戦闘（気力版。#580）。

能力は 8 つ（気力・防御・武力・武芸・体力・機動・軍略・見切）。時間は 0.1 秒刻みで進み、両者はそれぞれ自分の
攻撃間隔で同時に動く。始まって approach 秒で近間に入り、斬り合う（遠間と射手はない）。
時間がたつと、防御・武力・武芸・機動・軍略・見切が落ちる（疲れ）。気力が高いほど落ち方がゆるい（体力と気力は落ちない）。
係数は season.json の combat.coef（DEFAULT_COEF と同じ形）。計算式は docs/BATTLE.md を参照。

もののふは HP を戦いのあとも持ち越すので、始まりの HP を渡せる（渡さなければ最大 HP から）。

大物・主とは、何人かで同時に戦う（fight_party）。大物・主の HP は foe_hp 倍、疲れ方は party_fade 倍で、
大物は守りの固い（防御 + 体力の高い）もののふを狙いやすい。

戦法の効き方（ARTS。#566 の技を #574 で戦法に）は、fighter の arts（{効き方: 効き}）に持つ。戦法は season.json の tactics
（主の戦法は禁呪。#582）。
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

# 戦法の効き方（#566・#574）。効き（value）の意味:
#   undying  不屈     戦いに 1 度、倒れる一撃を value の割合で HP 1 で耐える
#   tenacity 不撓     疲れ方が value の割合だけゆるい（#580 で連射から）
#   awe      威圧     相手の武力・武芸が value の割合だけ下がる（ダメージ・回避・反撃の計算で）
#   swift    先駆け   近間に入ったら、待たずに最初の一撃を打つ。その一撃はかわされず、ガードもされない（#582）
#   dazzle   目くらまし 相手の一撃をかわす割合が value だけ上がる（かわせば反撃する。#582）
#   breath   息吹     1 秒ごとに最大 HP の value の割合だけ戻る
#   riposte  返し刃   かわされたときの反撃を (1 − value) 倍で受け、かわしたときの反撃を (1 + value) 倍で返す
#   wall     鉄壁     近間で受ける一撃（ガードして通る分も）が (1 − value) 倍（反撃は変わらない）
#   rally    鼓舞     能力が (1 + value) 倍。大物・主や団体戦では、組の全員にも効く（組の中で一番大きい値。重ならない）
#   command  采配     一撃が (1 + value) 倍。大物・主や団体戦では、組の全員にも効く（#582 で攻撃間隔から）
ARTS = ("undying", "tenacity", "awe", "swift", "dazzle", "breath", "riposte", "wall", "rally", "command")
AURA_ARTS = ("rally", "command")  # 組の全員に効く効き方
EV_CAP = 0.95  # かわす割合の上限（目くらましで上がっても）
# 同じ効き方の戦法を 2 つ以上持つときは足し合わせ、この上限で止める（#574）
ART_CAPS = {
  "undying": 1.0,
  "tenacity": 0.6,
  "awe": 0.4,
  "swift": 1.0,
  "dazzle": 0.15,
  "breath": 0.03,
  "riposte": 1.0,
  "wall": 0.4,
  "rally": 0.3,
  "command": 0.6,
}


def combine(effects: list[tuple[str, float]]) -> dict:
  """戦法の効き（[(効き方, 効き)]）を、効き方ごとに足し合わせる（ART_CAPS で止める）。fighter の arts に渡す形。"""
  out: dict = {}
  for aid, v in effects:
    out[aid] = min(ART_CAPS[aid], out.get(aid, 0) + v)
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
  "foe_hp": 2.5,  # 大物・主の HP の倍率
  "taunt": 1.0,  # 大物・主の狙い: e^(1.0×(防御 + 体力)/100) の重みの抽選
  "party_fade": 0.7,  # 大物・主との戦いの疲れ方の倍率
  "dt": 0.1,
}


def max_hp(stats: dict, coef: dict | None = None) -> int:
  """最大 HP（600 + 5.98×体力 を四捨五入。1 より下にはならない）。"""
  c = coef or DEFAULT_COEF
  return max(1, math.floor(c["hp0"] + c["hp"] * stats["vit"] + 0.5))


def fade(spi: float, t: float, c: dict, k: float = 1.0) -> float:
  """t 秒たったときの能力の残り（疲れ。気力が高いほどゆるい）。k は疲れ方の倍率（大物・主との戦い・不撓）。"""
  return max(c["fade_min"], 1 - c["fade_rate"] * k * max(0.0, t - c["fade_start"]) * math.exp(-spi / c["fade_tau"]))


def aura(arts_list: list[dict]) -> dict:
  """組の全員に効く戦法（鼓舞・采配）。組の中で一番大きい効き（重ならない）。"""
  out: dict = {}
  for arts in arts_list:
    for aid in AURA_ARTS:
      if arts.get(aid, 0) > out.get(aid, 0):
        out[aid] = arts[aid]
  return out


def fighter(
  stats: dict,
  hp: float | None = None,
  coef: dict | None = None,
  arts: dict | None = None,
  team: dict | None = None,
) -> dict:
  """戦う者。stats は 8 つの能力（STATS）。hp を省くと最大 HP から始める。
  arts は自分の戦法の効き（{効き方: 効き}。combine の戻り値）、team は組の全員に効く戦法（aura の戻り値）。
  s0 は戦い始めの能力、s は疲れで落ちた今の能力（_refresh で毎 0.1 秒決め直す）。"""
  c = coef or DEFAULT_COEF
  arts, team = dict(arts or {}), team or {}
  for aid in AURA_ARTS:  # 自分の戦法と組の戦法は、大きいほうだけ効く
    if max(arts.get(aid, 0), team.get(aid, 0)) > 0:
      arts[aid] = max(arts.get(aid, 0), team.get(aid, 0))
  if arts.get("rally"):
    stats = {k: v * (1 + arts["rally"]) if k in STATS else v for k, v in stats.items()}
  base = {k: stats[k] for k in STATS}
  top = c["hp0"] + c["hp"] * base["vit"]  # 戦いの中は小数のまま（表示と状態は max_hp で四捨五入した値）
  f = {
    "s0": base,
    "s": dict(base),
    "hp_max": top,
    "hp": top if hp is None else min(hp, top),
    "arts": arts,
    "guts": arts.get("undying", 0),  # 不屈で耐える割合（耐えたら 0。戦いに 1 度）
  }
  _refresh(f, 0.0, c)
  return f


def _refresh(f: dict, t: float, c: dict, k: float = 1.0) -> None:
  """t 秒たったときの能力（疲れ）と攻撃間隔を決め直す。k は疲れ方の倍率（不撓でさらにゆるくなる）。"""
  arts = f["arts"]
  m = fade(f["s0"]["spi"], t, c, k * (1 - arts.get("tenacity", 0)))
  for key in FADE:
    f["s"][key] = f["s0"][key] * m
  s = f["s"]
  itv = max(c["mel_cd_min"], c["mel_cd0"] - c["mel_cd"] * s["art"] - c["mel_cd_mob"] * s["mob"])
  f["itv"] = itv


def _hurt(f: dict, dmg: float, rng: random.Random) -> None:
  """f が dmg を受ける。倒れる一撃でも、不屈が残っていれば、その割合で HP 1 で耐える（耐えても耐えなくても、戦いに 1 度）。"""
  f["hp"] -= dmg
  if f["hp"] <= 0 and f.get("guts"):
    if rng.random() < f["guts"]:
      f["hp"] = 1.0
    f["guts"] = 0


def _tick(f: dict, dt: float) -> None:
  """0.1 秒たった: 攻撃の待ちを減らし、息吹があれば HP が戻る。"""
  f["cm"] -= dt
  if (v := f.get("arts", {}).get("breath")) and 0 < f["hp"] < f["hp_max"]:
    f["hp"] = min(f["hp_max"], f["hp"] + f["hp_max"] * v * dt)


def _first_wait(me: dict, op: dict, c: dict) -> float:
  """近間に入ったとき（狙いを選び直したときも）の、最初の一撃までの時間（攻撃間隔 × 0〜1。機動の高いほうが早い）。
  先駆けなら 0 で、その一撃はかわされず、ガードもされない（me の first に印を付ける。#582）。"""
  if me.get("arts", {}).get("swift"):
    me["first"] = True
    return 0.0
  return me["itv"] * min(1.0, max(0.0, 0.5 - c["first_k"] * (me["s"]["mob"] - op["s"]["mob"])))


def _attack(s: dict, c: dict, awed: float = 1.0) -> float:
  """攻め（武力と武芸を art_share で合わせたもの）。awed は威圧で下がったあとの割合。"""
  return (s["might"] * (1 - c["art_share"]) + s["art"] * c["art_share"]) * awed


def _strike(me: dict, op: dict, rng: random.Random, c: dict) -> None:
  """me が op を攻める（攻撃の時が来ていれば）。回避 → ガード → 読み打ち → 命中。HP を書き換える。
  戦法（#574・#582）: 先駆け・目くらまし・威圧・返し刃・鉄壁・采配・不屈もここで効かせる。"""
  if me["cm"] > 0:
    return
  me["cm"] = me["itv"]
  first = me.pop("first", False)  # 先駆けの最初の一撃
  s, o = me["s"], op["s"]
  mine, theirs = me.get("arts", {}), op.get("arts", {})
  awed = 1 - theirs.get("awe", 0)  # 相手の威圧で、自分の武力・武芸が下がる
  ev = c["ev_max"] * (1 - math.exp(-(o["sight"] + c["ev_mob_w"] * o["mob"]) / c["ev_tau"]))
  ev *= math.exp(-s["art"] * awed / c["ev_pt"])
  ev = min(EV_CAP, ev + theirs.get("dazzle", 0))  # 相手の目くらましで、かわされやすくなる
  gd0 = c["gd_max"] * (1 - math.exp(-o["guard"] / c["gd_tau"]))
  gd = gd0 * math.exp(-s["wit"] / c["gd_pt"])
  rd = gd0 - gd
  dmg = (c["dmg0"] + c["dmg"] * _attack(s, c, awed)) * max(0.1, 1 - c["mel_guard"] * o["guard"])
  dmg *= (1 - theirs.get("wall", 0)) * (1 + mine.get("command", 0))
  if first:  # 先駆けの最初の一撃: かわされず、ガードもされない（会心・読み打ちはない）
    _hurt(op, dmg, rng)
    return
  r = rng.random()
  if r < ev:  # かわされて、反撃を受ける（自分の機動で減る）
    riposte = (1 - mine.get("riposte", 0)) * (1 + theirs.get("riposte", 0))
    back = c["counter"] * (c["dmg0"] + c["dmg"] * _attack(o, c, 1 - mine.get("awe", 0)))
    _hurt(me, back * max(0.2, 1 - c["ctr_mob"] * s["mob"]) * riposte, rng)
  elif r < ev + gd:  # ガード
    _hurt(op, dmg * c["gd_through"], rng)
  else:
    if rng.random() < c["crit"] * s["wit"]:
      dmg *= c["crit_mul"]
    _hurt(op, dmg * (c["read_mul"] if r < ev + gd + rd else 1.0), rng)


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
      f.pop("first", None)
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
  大物は 1 人（狙い）だけを攻める。狙いは守りの固い（防御 + 体力の高い）もののふほど選ばれやすい抽選で決め、倒れたら残りから選び直す。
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
      f.pop("first", None)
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
      f.pop("first", None)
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
