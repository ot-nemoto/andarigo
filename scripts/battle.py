"""一騎打ちのリアルタイム戦闘（戦国風オートバトルの軍師調整版）。

能力は 8 つ（弓術・防御・武力・武芸・体力・機動・軍略・見切）。時間は 0.1 秒刻みで進み、両者はそれぞれ自分の
攻撃間隔で同時に動く。距離は「遠間」と「近間」の 2 段階だけで、遠間では矢を射合い、近間では斬り合う。
弓術が ranged_line 以上のもの（射手）は遠間を保とうとし、それ以外は近間に詰めようとする。
係数は season.json の combat.coef（DEFAULT_COEF と同じ形）。計算式は docs/BATTLE.md を参照。

もののふは HP を戦いのあとも持ち越すので、始まりの HP を渡せる（渡さなければ最大 HP から）。

大物・主とは、何人かで同時に戦う（fight_party）。間合いはもののふごとに持ち、大物は 1 人を狙って攻める。

戦法の効き方（ARTS。#566 の技を #574 で戦法に）は、fighter の arts（{効き方: 効き}）に持つ。戦法は season.json の tactics。
"""

from __future__ import annotations

import math
import random
from itertools import zip_longest

STATS = ("bow", "guard", "might", "art", "vit", "mob", "wit", "sight")
STAT_NAMES = {
  "bow": "弓術",
  "guard": "防御",
  "might": "武力",
  "art": "武芸",
  "vit": "体力",
  "mob": "機動",
  "wit": "軍略",
  "sight": "見切",
}

# 戦法の効き方（#566・#574）。効き（value）の意味:
#   undying  不屈     戦いに 1 度、倒れる一撃を value の割合で HP 1 で耐える
#   rapid    連射     矢を射る間隔が value の割合だけ短い
#   awe      威圧     相手の武力・武芸が value の割合だけ下がる（ダメージ・回避・反撃の計算で）
#   swift    先駆け   近間に入ったときの最初の一撃を待たない
#   dazzle   目くらまし 相手の攻撃が value の割合で外れる
#   breath   息吹     1 秒ごとに最大 HP の value の割合だけ戻る
#   riposte  返し刃   かわされたときの反撃を (1 − value) 倍で受け、かわしたときの反撃を (1 + value) 倍で返す
#   wall     鉄壁     近間で受ける一撃（ガードして通る分も）が (1 − value) 倍（反撃は変わらない）
#   rally    鼓舞     能力が (1 + value) 倍。大物・主や団体戦では、組の全員にも効く（組の中で一番大きい値。重ならない）
#   command  采配     攻撃間隔が (1 − value) 倍で、最初の一撃までの待ちが半分。組の全員の攻撃間隔にも効く
ARTS = ("undying", "rapid", "awe", "swift", "dazzle", "breath", "riposte", "wall", "rally", "command")
AURA_ARTS = ("rally", "command")  # 組の全員に効く効き方
# 同じ効き方の戦法を 2 つ以上持つときは足し合わせ、この上限で止める（#574）
ART_CAPS = {
  "undying": 1.0,
  "rapid": 0.6,
  "awe": 0.4,
  "swift": 1.0,
  "dazzle": 0.3,
  "breath": 0.03,
  "riposte": 1.0,
  "wall": 0.4,
  "rally": 0.3,
  "command": 0.3,
}


def combine(effects: list[tuple[str, float]]) -> dict:
  """戦法の効き（[(効き方, 効き)]）を、効き方ごとに足し合わせる（ART_CAPS で止める）。fighter の arts に渡す形。"""
  out: dict = {}
  for aid, v in effects:
    out[aid] = min(ART_CAPS[aid], out.get(aid, 0) + v)
  return out


# 係数（軍師調整版）。season.json の combat.coef も同じキーで書く
DEFAULT_COEF = {
  "hp0": 400,  # HP = 400 + 6.24×体力
  "hp": 6.24,
  "bow_cd": 1.5,  # 矢: 1.5 秒ごと、1.43×弓術
  "bow": 1.43,
  "arrow_ev": 0.006,  # 矢の回避: 0.6%×見切（上限 75%）
  "arrow_ev_cap": 0.75,
  "arrow_guard": 0.0039,  # 矢の軽減: 0.39%×防御
  "ranged_line": 80,  # 弓術 80 以上は射手
  "close_base": 0.343,  # 詰める確率: 34.3% + 0.4%×機動差（5〜90%）
  "close_k": 0.004,
  "esc_base": 0.227,  # 離れる確率: 22.7% + 0.7%×機動差 + 0.2%×(見切−50)（5〜85%）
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
  "party_time_limit": 180,  # 何人かで戦うときの時間切れ（大物・主が逃げる）
  "dt": 0.1,
}


def max_hp(stats: dict, coef: dict | None = None) -> int:
  """最大 HP（400 + 6.24×体力 を四捨五入。1 より下にはならない）。"""
  c = coef or DEFAULT_COEF
  return max(1, math.floor(c["hp0"] + c["hp"] * stats["vit"] + 0.5))


def is_ranged(stats: dict, coef: dict | None = None) -> bool:
  """射手か（弓術が ranged_line 以上）。もののふは、スキルで上がる前の能力で決める。"""
  return stats["bow"] >= (coef or DEFAULT_COEF)["ranged_line"]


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
  ranged: bool | None = None,
  hp: float | None = None,
  coef: dict | None = None,
  arts: dict | None = None,
  team: dict | None = None,
) -> dict:
  """戦う者。stats は 8 つの能力（STATS）。ranged を省くと能力で決める。hp を省くと最大 HP から始める。
  arts は自分の戦法の効き（{効き方: 効き}。combine の戻り値）、team は組の全員に効く戦法（aura の戻り値）。"""
  c = coef or DEFAULT_COEF
  arts, team = dict(arts or {}), team or {}
  for aid in AURA_ARTS:  # 自分の戦法と組の戦法は、大きいほうだけ効く
    if max(arts.get(aid, 0), team.get(aid, 0)) > 0:
      arts[aid] = max(arts.get(aid, 0), team.get(aid, 0))
  if arts.get("rally"):
    stats = {k: v * (1 + arts["rally"]) if k in STATS else v for k, v in stats.items()}
  top = c["hp0"] + c["hp"] * stats["vit"]  # 戦いの中は小数のまま（表示と状態は max_hp で四捨五入した値）
  itv = max(c["mel_cd_min"], c["mel_cd0"] - c["mel_cd"] * stats["art"] - c["mel_cd_mob"] * stats["mob"])
  return {
    "s": stats,
    "hp_max": top,
    "hp": top if hp is None else min(hp, top),
    "ranged": is_ranged(stats, c) if ranged is None else ranged,
    "itv": itv * (1 - arts.get("command", 0)),
    "arts": arts,
    "guts": arts.get("undying", 0),  # 不屈で耐える割合（耐えたら 0。戦いに 1 度）
  }


def _hurt(f: dict, dmg: float, rng: random.Random) -> None:
  """f が dmg を受ける。倒れる一撃でも、不屈が残っていれば、その割合で HP 1 で耐える（耐えても耐えなくても、戦いに 1 度）。"""
  f["hp"] -= dmg
  if f["hp"] <= 0 and f.get("guts"):
    if rng.random() < f["guts"]:
      f["hp"] = 1.0
    f["guts"] = 0


def _tick(f: dict, dt: float) -> None:
  """0.1 秒たった: 攻撃の待ちを減らし、息吹があれば HP が戻る。"""
  f["cb"] -= dt
  f["cm"] -= dt
  if (v := f.get("arts", {}).get("breath")) and 0 < f["hp"] < f["hp_max"]:
    f["hp"] = min(f["hp_max"], f["hp"] + f["hp_max"] * v * dt)


def _first_wait(me: dict, op: dict, c: dict) -> float:
  """近間に入ったときの、最初の一撃までの時間（攻撃間隔 × 0〜1。機動の高いほうが早い。先駆けは 0、采配は半分）。"""
  arts = me.get("arts", {})
  if arts.get("swift"):
    return 0.0
  wait = me["itv"] * min(1.0, max(0.0, 0.5 - c["first_k"] * (me["s"]["mob"] - op["s"]["mob"])))
  return wait / 2 if arts.get("command") else wait


def _close_p(me: dict, op: dict, c: dict) -> float:
  """近接の me が、射手の op に詰める確率（1 秒ごと）。"""
  return min(0.9, max(0.05, c["close_base"] + c["close_k"] * (me["s"]["mob"] - op["s"]["mob"])))


def _escape_p(me: dict, op: dict, c: dict) -> float:
  """射手の me が、近接の op から離れる確率（1 秒ごと）。"""
  p = c["esc_base"] + c["esc_k"] * (me["s"]["mob"] - op["s"]["mob"]) + c["esc_mk"] * (me["s"]["sight"] - 50)
  return min(0.85, max(0.05, p))


def _strike(me: dict, op: dict, near: bool, rng: random.Random, c: dict) -> None:
  """me が op を攻める（攻撃の時が来ていれば）。遠間は矢、近間は回避 → ガード → 読み打ち → 命中。HP を書き換える。
  戦法（#574）: 目くらまし（外れる）・連射・威圧・返し刃・鉄壁・不屈もここで効かせる。"""
  s, o = me["s"], op["s"]
  mine, theirs = me.get("arts", {}), op.get("arts", {})
  if not near:  # 遠間: 弓
    if me["cb"] <= 0 and s["bow"] > 0:
      me["cb"] = c["bow_cd"] * (1 - mine.get("rapid", 0))
      if theirs.get("dazzle") and rng.random() < theirs["dazzle"]:
        return
      if rng.random() > min(c["arrow_ev_cap"], c["arrow_ev"] * o["sight"]):
        _hurt(op, c["bow"] * s["bow"] * max(0.0, 1 - c["arrow_guard"] * o["guard"]), rng)
  elif me["cm"] <= 0:  # 近間: 回避 → ガード → 読み打ち → 命中
    me["cm"] = me["itv"]
    if theirs.get("dazzle") and rng.random() < theirs["dazzle"]:
      return
    awed = 1 - theirs.get("awe", 0)  # 相手の威圧で、自分の武力・武芸が下がる
    s_art, s_might = s["art"] * awed, s["might"] * awed
    ev = c["ev_max"] * (1 - math.exp(-(o["sight"] + c["ev_mob_w"] * o["mob"]) / c["ev_tau"]))
    ev *= math.exp(-s_art / c["ev_pt"])
    gd0 = c["gd_max"] * (1 - math.exp(-o["guard"] / c["gd_tau"]))
    gd = gd0 * math.exp(-s["wit"] / c["gd_pt"])
    rd = gd0 - gd
    dmg = (c["dmg0"] + c["dmg"] * s_might) * (1 - theirs.get("wall", 0))
    r = rng.random()
    if r < ev:  # かわされて、反撃を受ける
      o_might = o["might"] * (1 - mine.get("awe", 0))
      riposte = (1 - mine.get("riposte", 0)) * (1 + theirs.get("riposte", 0))
      _hurt(me, c["counter"] * (c["dmg0"] + c["dmg"] * o_might) * riposte, rng)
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
  for f in F:
    f["cb"], f["cm"] = 0.3, 0.0
  dt = c["dt"]
  near, tick, t = False, 0.0, 0.0
  both_melee = not a["ranged"] and not b["ranged"]
  approach_left = c["approach"]

  def enter_near() -> None:
    for i in (0, 1):
      F[i]["cm"] = _first_wait(F[i], F[1 - i], c)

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
          if rng.random() < _close_p(me, op, c):
            near = True
            enter_near()
        elif near and me["ranged"] and not op["ranged"]:
          if rng.random() < _escape_p(me, op, c):
            near = False
    if not near and both_melee:
      approach_left -= dt
      if approach_left <= 0:
        near = True
        enter_near()

    for i in (0, 1):
      me, op = F[i], F[1 - i]
      _tick(me, dt)
      _strike(me, op, near, rng, c)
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


def fight_party(party: list[dict], foe: dict, rng: random.Random, coef: dict | None = None) -> dict:
  """何人か（party。fighter の一覧）が、大物・主（foe）と同時に戦う。HP は書き換える。
  間合いはもののふごとに持つ（近接どうしは 4 秒で近間。射手と近接は 1 秒ごとに詰める・離れるを判定）。
  大物は 1 人（狙い）だけを攻め、狙いとの間合いだけを動かす。狙いは始めに抽選し、倒れたら残りから選び直す。
  同じ 0.1 秒の中では、party の順に動き、大物が最後に動く。party_time_limit 秒で決着がつかなければ、大物が逃げる（負け）。
  戻り値: {"win": もののふが勝ったか, "time": 決着の秒, "timeout": 時間切れか, "down": 倒れた人数}。"""
  c = coef or DEFAULT_COEF
  dt = c["dt"]
  foe["cb"], foe["cm"] = 0.3, 0.0
  for f in party:
    f["cb"], f["cm"], f["near"], f["approach"] = 0.3, 0.0, False, c["approach"]
  target = rng.randrange(len(party))
  tick, t = 0.0, 0.0

  def enter_near(h: dict) -> None:
    h["near"] = True
    h["cm"] = _first_wait(h, foe, c)
    if h is party[target]:
      foe["cm"] = _first_wait(foe, h, c)

  def done(win: bool, timeout: bool = False) -> dict:
    for f in (*party, foe):
      for key in ("cb", "cm", "near", "approach"):
        f.pop(key, None)
      f["hp"] = max(0.0, f["hp"])
    return {"win": win, "time": round(t, 1), "timeout": timeout, "down": sum(f["hp"] <= 0 for f in party)}

  while t < c["party_time_limit"]:
    tick += dt
    alive = [h for h in party if h["hp"] > 0]
    if tick >= 1.0:  # 1 秒ごとの間合いの判定
      tick = 0.0
      for h in alive:
        aimed = h is party[target]
        if not h["near"]:
          if (not h["ranged"] and foe["ranged"] and rng.random() < _close_p(h, foe, c)) or (
            aimed and not foe["ranged"] and h["ranged"] and rng.random() < _close_p(foe, h, c)
          ):
            enter_near(h)
        elif (h["ranged"] and not foe["ranged"] and rng.random() < _escape_p(h, foe, c)) or (
          aimed and foe["ranged"] and not h["ranged"] and rng.random() < _escape_p(foe, h, c)
        ):
          h["near"] = False
    if not foe["ranged"]:
      for h in alive:
        if not h["near"] and not h["ranged"]:
          h["approach"] -= dt
          if h["approach"] <= 0:
            enter_near(h)
    for h in alive:
      _tick(h, dt)
      _strike(h, foe, h["near"], rng, c)
      if foe["hp"] <= 0:
        return done(True)
    if party[target]["hp"] <= 0:
      left = [i for i, h in enumerate(party) if h["hp"] > 0]
      if not left:
        return done(False)
      target = rng.choice(left)
    _tick(foe, dt)
    aim = party[target]
    _strike(foe, aim, aim["near"], rng, c)
    if foe["hp"] <= 0:  # 反撃で倒れた
      return done(True)
    if all(h["hp"] <= 0 for h in party):
      return done(False)
    t += dt
  return done(False, timeout=True)


def fight_teams(a: list[dict], b: list[dict], rng: random.Random, coef: dict | None = None) -> dict:
  """2 つの組（a・b。fighter の一覧）が同時に戦う（団体戦。#560）。HP は書き換える。
  それぞれが相手の組の生きている 1 人を狙いに抽選し、狙いが倒れたら選び直す。間合いは「狙う人と狙われる人」の組ごとに持ち、
  決まりは一騎打ちと同じ（近接どうしは approach 秒で近間、射手と近接は 1 秒ごとに詰める・離れるを判定）。
  同じ 0.1 秒の中では、両方の組を交互に並べて動き、先に動く組は毎回入れ替える。
  party_time_limit 秒で決着がつかなければ、残り HP の割合（組の合計）が多いほうの勝ち（同じなら抽選）。
  戻り値: {"winner": 0（a）か 1（b）, "time": 決着の秒, "timeout": 時間切れか, "down": [a の倒れた人数, b の倒れた人数]}。"""
  c = coef or DEFAULT_COEF
  dt = c["dt"]
  teams = (a, b)
  everyone = [*a, *b]
  for f in everyone:
    f["cb"], f["cm"] = 0.3, 0.0
  near: dict[tuple[int, int], bool] = {}  # 間合い（fighter の id の組。小さいほうが先）
  approach: dict[tuple[int, int], float] = {}
  side = {id(f): 0 for f in a} | {id(f): 1 for f in b}
  target: dict[int, dict] = {}

  def key(x: dict, y: dict) -> tuple[int, int]:
    return (id(x), id(y)) if id(x) < id(y) else (id(y), id(x))

  def aim(f: dict) -> dict | None:
    """f の狙い（倒れていれば、相手の組の生きている人から選び直す）。"""
    t = target.get(id(f))
    if t is None or t["hp"] <= 0:
      left = [o for o in teams[1 - side[id(f)]] if o["hp"] > 0]
      if not left:
        return None
      t = target[id(f)] = rng.choice(left)
      k = key(f, t)
      if near.get(k):  # すでに近間（相手がこちらを狙っていた）なら、最初の一撃までの時間をとる
        f["cm"] = _first_wait(f, t, c)
    return t

  def enter_near(x: dict, y: dict) -> None:
    near[key(x, y)] = True
    x["cm"] = _first_wait(x, y, c)
    if target.get(id(y)) is x:
      y["cm"] = _first_wait(y, x, c)

  def done(winner: int, timeout: bool = False) -> dict:
    for f in everyone:
      for k in ("cb", "cm"):
        f.pop(k, None)
      f["hp"] = max(0.0, f["hp"])
    return {
      "winner": winner,
      "time": round(t, 1),
      "timeout": timeout,
      "down": [sum(f["hp"] <= 0 for f in team) for team in teams],
    }

  for f in everyone:
    aim(f)
  tick, t, turn = 0.0, 0.0, 0
  while t < c["party_time_limit"]:
    tick += dt
    first, second = (a, b) if turn % 2 == 0 else (b, a)
    turn += 1
    order = [f for pair in zip_longest(first, second) for f in pair if f is not None]
    if tick >= 1.0:  # 1 秒ごとの間合いの判定（狙う人と狙われる人の組ごと）
      tick = 0.0
      for f in order:
        if f["hp"] <= 0 or (o := aim(f)) is None:
          continue
        k = key(f, o)
        if not near.get(k):
          if not f["ranged"] and o["ranged"] and rng.random() < _close_p(f, o, c):
            enter_near(f, o)
        elif f["ranged"] and not o["ranged"] and rng.random() < _escape_p(f, o, c):
          near[k] = False
    for f in order:  # 近接どうしは、approach 秒で近間に入る
      if f["hp"] <= 0 or (o := aim(f)) is None:
        continue
      k = key(f, o)
      if not near.get(k) and not f["ranged"] and not o["ranged"]:
        approach[k] = approach.get(k, c["approach"]) - dt
        if approach[k] <= 0:
          enter_near(f, o)
    for f in order:
      if f["hp"] <= 0:
        continue
      o = aim(f)
      if o is None:
        break
      _tick(f, dt)
      _strike(f, o, near.get(key(f, o), False), rng, c)
    alive = [any(f["hp"] > 0 for f in team) for team in teams]
    if not all(alive):
      return done(0 if alive[0] else 1) if any(alive) else done(rng.randrange(2))
    t += dt
  ra, rb = (sum(max(0.0, f["hp"]) for f in team) / sum(f["hp_max"] for f in team) for team in teams)
  return done(rng.randrange(2) if ra == rb else (0 if ra > rb else 1), timeout=True)


def scaled(stats: dict, k: float) -> dict:
  """能力を k 倍したもの（物の怪の能力を、型の配分 × 倍率で作るとき）。"""
  return {key: stats[key] * k for key in STATS}
