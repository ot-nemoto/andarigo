"""絵図に描く道の線を引く（#903）。

行動回数と道の地形の割合は、roads.py・sea.py の線から計算する。ここで引く線は絵図に描くだけで、ゲームの計算には使わない。

- 32 方向に進めるマス目で、通りにくさの合計が最小の道を求め、線をならす（縦・横・斜め 45 度の線が目立たない）
- 街道は、海岸から離し、高い所を避けて、町・霊場の印と霊場への山道をよける。計算の線より STRETCH 倍を超えて長くなるときは、
  山を避ける強さを弱める
- 航路は、岸から離して沖を通す。町の印の下のほかでは陸を通らない（浜が印の外にある町は、一番近い浜へまっすぐ出る）
- 霊場への山道（絵図ではまっすぐ引く）と、開放していない町の道（絵図に出ない）は引かない
使い方: python lines.py  → .cache/lines.json（先に roads.py と sea.py を動かしておく）
"""

import heapq
import json
import math

import grid
import land
import paths
import roads
import sea
from build_world import OPEN
from places import DRAW_VIA, DUNGEONS, TOWNS, TRAILS, VIA

STEP = grid.STEP
kind, G = paths.kind()
height = paths.terrain()["height"]
GH, GW = len(kind), len(kind[0])
pos = {n: (x, y) for n, x, y in TOWNS + DUNGEONS}

WATER = set(sea.COST)
COST = {
  "plain": 1,
  "steppe": 1,
  "savanna": 1,
  "meadow": 1,
  "grass": 1,
  "beach": 3,
  "forest": 1.25,
  "taiga": 1.3,
  "hill": 2,
  "tundra": 1.5,
  "badland": 1.8,
  "jungle": 1.6,
  "desert": 2,
  "wetland": 1.8,
  "marshwater": 3,
  "river": 3,
  "mount": 6,
  "snowcap": 30,
  "volcano": 5,
  "lava": 60,
}  # 書いていない地形（海・湖・氷）は通れない
HIGH = ("mount", "snowcap", "hill", "volcano")
SHORE = 18  # 街道は、海岸からこれだけ（px）離れるように引く
OFFING = 20  # 航路は、岸からこれだけ（px）離れるように引く
MARK = 13  # 町の印の半径（px）。この下は線が見えない
AVOID = 20  # 街道がよける、ほかの町・霊場の印からの距離（px）
STRETCH = 1.25
EASE = (1, 0.6, 0.35, 0.2, 0.1, 0.05)  # 山を避ける強さ（長くなりすぎたら、順に弱める）
WIGGLE = 0.9  # 平らな所でも線が少し曲がるように、通りにくさに付けるむら

# 進む方向（32 方向）と、通るマス・長さ
MOVES = [
  (
    a,
    b,
    [
      (round(a * t / max(abs(a), abs(b))), round(b * t / max(abs(a), abs(b))))
      for t in range(1, max(abs(a), abs(b)) + 1)
    ],
    math.hypot(a, b),
  )
  for a in range(-3, 4)
  for b in range(-3, 4)
  if math.gcd(a, b) == 1
]


def distances(test):
  """test(地形) が真のマスまでの距離（px。およそ）の表。"""
  far = float(GW + GH) * STEP
  out = [[0.0 if test(k) else far for k in row] for row in kind]
  for dj, columns in ((-1, range(GW)), (1, range(GW - 1, -1, -1))):
    for j in range(GH) if dj < 0 else range(GH - 1, -1, -1):
      for i in columns:
        best = out[j][i]
        for a, b, c in ((dj, 0, 1), (0, dj, 1), (-1, dj, 1.4142), (1, dj, 1.4142)):
          if 0 <= i + a < GW and 0 <= j + b < GH:
            best = min(best, out[j + b][i + a] + c * STEP)
        out[j][i] = best
  return out


def terrain_at(p):
  i, j = G.cell(*p)
  return kind[j][i]


def seg_dist(p, a, b):
  """点 p と線分 a-b の距離。"""
  return sea.clearance([a, b], [p])


def search(start, goal, cost, box):
  """マス start から goal への、通りにくさの合計が最小の道（マスの一覧）。行けなければ None。"""
  x0, y0, x1, y1 = box
  dist, prev, heap = {start: 0.0}, {}, [(0.0, start)]
  while heap:
    d, c = heapq.heappop(heap)
    if c == goal:
      break
    if d > dist[c]:
      continue
    for a, b, cells, length in MOVES:
      n = (c[0] + a, c[1] + b)
      if not (x0 <= n[0] < x1 and y0 <= n[1] < y1):
        continue
      total = 0.0
      for i, j in cells:
        k = cost(c[0] + i, c[1] + j)
        if k is None:
          break
        total += k
      else:
        nd = d + total / len(cells) * length
        if nd < dist.get(n, 1e18):
          dist[n], prev[n] = nd, c
          heapq.heappush(heap, (nd, n))
  if goal not in dist:
    return None
  out = [goal]
  while out[-1] != start:
    out.append(prev[out[-1]])
  return out[::-1]


def search_box(pts, margin):
  """点の一覧のまわり margin マスまでの、探す範囲（マス）。"""
  cells = [G.cell(*p) for p in pts]
  xs, ys = [i for i, _ in cells], [j for _, j in cells]
  return max(0, min(xs) - margin), max(0, min(ys) - margin), min(GW, max(xs) + margin), min(GH, max(ys) + margin)


def resample(pts, gap):
  """線の上に、gap px ごとの点を置き直す（両端は残す）。"""
  out, left = [pts[0]], gap
  for a, b in zip(pts, pts[1:]):
    length = math.dist(a, b)
    at = left
    while at <= length:
      out.append((a[0] + (b[0] - a[0]) * at / length, a[1] + (b[1] - a[1]) * at / length))
      at += gap
    left = at - length
  if len(out) > 1 and math.dist(out[-1], pts[-1]) < gap * 0.6:
    out.pop()
  return [*out, pts[-1]]


def relax(pts, ok, times):
  """折れをならす（となりの点との平均に寄せる）。ok(点) が偽になる所へは動かさない。両端は動かさない。"""
  for _ in range(times):
    moved = [tuple((p[k] + 2 * q[k] + r[k]) / 4 for k in (0, 1)) for p, q, r in zip(pts, pts[1:], pts[2:])]
    pts = [pts[0], *(m if ok(m) else q for m, q in zip(moved, pts[1:-1])), pts[-1]]
  return pts


def uncover(pts, first=MARK, last=MARK):
  """両端から first・last px 以内の点を除く（既定は町の印の下。印から出てすぐの、細かい折れをなくす）。"""
  inner = [p for p in pts[1:-1] if math.dist(p, pts[0]) > first and math.dist(p, pts[-1]) > last]
  return [pts[0], *inner, pts[-1]]


def length(pts):
  return sum(math.dist(a, b) for a, b in zip(pts, pts[1:]))


def curve(pts, n=12):
  """絵図に描かれる線（scripts/mapsvg.py の smooth と同じ曲線）の上の点。"""
  out = []
  for i in range(len(pts) - 1):
    p0, p1, p2, p3 = pts[max(i - 1, 0)], pts[i], pts[i + 1], pts[min(i + 2, len(pts) - 1)]
    c1 = [p1[k] + (p2[k] - p0[k]) / 6 for k in (0, 1)]
    c2 = [p2[k] - (p3[k] - p1[k]) / 6 for k in (0, 1)]
    for s in range(n):
      t = s / n
      w = ((1 - t) ** 3, 3 * (1 - t) ** 2 * t, 3 * (1 - t) * t * t, t**3)
      out.append(tuple(w[0] * p1[k] + w[1] * c1[k] + w[2] * c2[k] + w[3] * p2[k] for k in (0, 1)))
  return [*out, tuple(pts[-1])]


def land_line(a, b, shore, base):
  """街道 a〜b の絵図の線。shore は海までの距離の表、base は計算の線（長さの目安）。"""
  for ease in EASE:
    pts = land_try(a, b, shore, ease)
    if length(pts) <= STRETCH * length(base):
      break
  return pts


def land_try(a, b, shore, ease):
  noise = land.Noise("road-1")
  start, goal = pos[a], pos[b]
  via = DRAW_VIA.get((a, b)) or VIA.get((a, b), [])
  stops = [start, *via, goal]
  box = search_box(stops, 45)
  others = [p for n, p in pos.items() if n not in (a, b)]
  trails = [(pos[u], pos[v]) for u, v in TRAILS]
  memo = {}

  def cost(i, j):
    if (i, j) in memo:
      return memo[i, j]
    k, p = kind[j][i], (G.cx(i), G.cy(j))
    c = COST.get(k)
    if c is None:
      c = roads.STRAIT_COST if k == "shallow" and (i, j) in roads.STRAIT_CELLS else None
    else:
      if k in HIGH:
        c = 1 + (c - 1) * ease
      c += 5 * ease * height[j][i]
      if shore[j][i] < SHORE:
        c += 5 * ((SHORE - shore[j][i]) / SHORE) ** 2
      c = max(0.25, c * (1 + WIGGLE * noise.fbm(p[0] / 26, p[1] / 26, 2)))
      for o in others:
        if (d := math.dist(p, o)) < AVOID:
          c += 2 + 8 * (AVOID - d) / AVOID
      if min(math.dist(p, start), math.dist(p, goal)) > MARK:
        c += 2 * sum(seg_dist(p, u, v) < 5 for u, v in trails)
    memo[i, j] = c
    return c

  cells = []
  for u, v in zip(stops, stops[1:]):
    part = search(G.cell(*u), G.cell(*v), cost, box)
    if part is None:
      raise SystemExit(f"{a} から {b} へ、絵図の線を陸で引けません")
    cells = cells[:-1] + part
  pts = [start, *((G.cx(i), G.cy(j)) for i, j in cells[1:-1]), goal]

  def ok(p):
    i, j = G.cell(*p)
    return kind[j][i] not in WATER and shore[j][i] >= 2 * STEP

  return roads.simplify(relax(uncover(resample(pts, 5)), ok, 16), 0.8)


def sea_line(a, b, coast):
  """航路 a〜b の絵図の線。coast は陸までの距離の表。"""
  start, goal = pos[a], pos[b]
  others = [p for n, p in pos.items() if n not in (a, b)]
  ends = []  # 両端の (海に出るマス, その座標, 浜が町の印の外か)
  for p in (start, goal):
    c = sea.nearest_water(*p)
    q = (G.cx(c[0]), G.cy(c[1]))
    ends.append((c, q, math.dist(p, q) > MARK))
  under = [p for p, (_, _, far) in zip((start, goal), ends) if not far]  # 印の下の陸を通してよい町
  memo = {}

  def cost(i, j):
    if (i, j) in memo:
      return memo[i, j]
    p, c = (G.cx(i), G.cy(j)), None
    if (i, j) in sea.OCEAN:
      near = min(math.dist(p, start), math.dist(p, goal))
      c = 1.0
      if coast[j][i] < OFFING:
        c += (6 if near > 30 else 1.5) * ((OFFING - coast[j][i]) / OFFING) ** 2
      # 途中の町には寄らない（港の出入りのあたりは、近くに別の町があっても通す）
      if min(math.dist(p, q) for _, q, _ in ends) > sea.CLEAR + STEP:
        if any(math.dist(p, o) <= sea.CLEAR + STEP for o in others):
          c = None
    elif any(math.dist(p, t) <= MARK for t in under):
      c = 2.5
    memo[i, j] = c
    return c

  first, last = (c if far else G.cell(*p) for p, (c, _, far) in zip((start, goal), ends))
  cells = search(first, last, cost, search_box([start, goal], 70))
  if cells is None:
    raise SystemExit(f"航路 {a}-{b} の絵図の線が、途中の町を避けると海でつながりません")
  pts = [start, *((G.cx(i), G.cy(j)) for i, j in cells), goal]

  # 浜が印の外にある町は、浜まで 1 本の線で出る
  reach = [max(MARK, math.dist(p, q) - 1) for p, (_, q, _) in zip((start, goal), ends)]

  def ok(p):
    i, j = G.cell(*p)
    return kind[j][i] in WATER and coast[j][i] >= 2 * STEP

  return roads.simplify(relax(uncover(resample(pts, 6), *reach), ok, 12), 0.7)


def misplaced(pts, water):
  """絵図に描かれる線のうち、通ってはいけない所にある点。

  街道（water=False）は海の上（海峡のほか）、航路（water=True）は陸の上。町の印の下と、航路が一番近い浜へ出るまでは除く。"""
  reach = [MARK, MARK]
  if water:
    shores = [sea.nearest_water(*p) for p in (pts[0], pts[-1])]
    reach = [max(MARK, math.dist(p, (G.cx(i), G.cy(j)))) for p, (i, j) in zip((pts[0], pts[-1]), shores)]
  out = []
  for p in curve(pts):
    if math.dist(p, pts[0]) <= reach[0] + 2 or math.dist(p, pts[-1]) <= reach[1] + 2:
      continue
    if (terrain_at(p) in WATER) != water and G.cell(*p) not in roads.STRAIT_CELLS:
      out.append(p)
  return out


def main():
  opened = set(OPEN)
  shore, coast = distances(lambda k: k in WATER), distances(lambda k: k not in WATER)
  out = []
  for path, water in ((paths.ROADS, False), (paths.SEA, True)):
    with open(path, encoding="utf-8") as f:
      routes = json.load(f)
    for r in routes:
      a, b = r["from"], r["to"]
      if r.get("kind") == "trail" or not {a, b} <= opened:
        continue
      pts = sea_line(a, b, coast) if water else land_line(a, b, shore, r["path"])
      pts = [(round(x), round(y)) for x, y in pts]
      bad = misplaced(pts, water)
      assert not bad, f"絵図の線 {a}〜{b} が{'陸' if water else '海'}の上を通っています: {bad[:3]}"
      out.append({"from": a, "to": b, "path": pts})
  with open(paths.LINES, "w", encoding="utf-8") as f:
    json.dump(out, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
  main()
