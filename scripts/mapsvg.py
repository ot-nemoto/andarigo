"""世界の地図を SVG 画像にする（標準ライブラリだけで描く）。

world/map.json の layout（最初に見せる範囲・地図の全体・ベースの地図）と、場所ごとの pos（座標）、道ごとの path（線）を使う。
layout.background にベースの地図（world/ の中の画像）があれば、地図の全体（layout.bounds）に一番下に敷く。
SVG の viewBox は最初に見せる範囲（layout.size と余白）で、地図の全体の範囲は data-full に書く（サイトで縮小・移動して見る。#695）。
陸路・航路・霊場への道を描き、道の途中に移動にかかる行動回数の札を出す（町や名前に重なるときは道に沿ってずらす）。
霊場への道は町からまっすぐ引き、行動回数は霊場の名前の下に添える（#340）。
もののふがいる町（道の途中なら、進んだ分だけ道の上）には、名前の札を出す。
grid=True にすると、座標の目盛りと場所の ID を重ねた確認用の画像になる（pos を決めるときに使う）。
"""

from __future__ import annotations

import math
import unicodedata
from xml.sax.saxutils import escape

PAD_X, PAD_TOP, PAD_BOTTOM = 24, 76, 56  # 地図の周りの余白（見出し・凡例を置く）
FONT = (
  "'Hiragino Sans','Hiragino Kaku Gothic ProN','Noto Sans CJK JP','Yu Gothic',Meiryo,sans-serif,"
  "'Apple Color Emoji','Segoe UI Emoji','Noto Color Emoji'"
)
HALO = "paint-order:stroke;stroke:#fffdf5;stroke-width:3.5px;stroke-linejoin:round"
ROAD_STYLE = {  # 道の種類ごとの線
  "land": 'stroke="#7a5530" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"',
  "sea": 'stroke="#2f4f6f" stroke-width="2.5" stroke-dasharray="9 6" stroke-linecap="round"',
  "trail": 'stroke="#5a1f1f" stroke-width="3" stroke-dasharray="3 5" stroke-linecap="round"',
}
BADGE_COLORS = {"land": ("#fff6e0", "#7a5530"), "sea": ("#e8f0f6", "#2f4f6f"), "trail": ("#fff6e0", "#5a1f1f")}


BADGE_R = 7  # 行動回数の札の半径（短い山道にも収まるよう小さめ。#342）


def badge(x: float, y: float, actions: int, kind: str = "land", cls: str = "road-cost") -> str:
  """道の上に置く、移動にかかる行動回数の札（凡例の見本は cls を変える）。2 桁は字を小さくして札に収める（#673）。"""
  fill, stroke = BADGE_COLORS[kind]
  return (
    f'<g class="{cls}"><circle cx="{x:.1f}" cy="{y:.1f}" r="{BADGE_R}" fill="{fill}" stroke="{stroke}" '
    f'stroke-width="1.5"/><text x="{x:.1f}" y="{y + 3.5:.1f}" text-anchor="middle" font-size="{8 if actions >= 10 else 10}" '
    f'font-weight="bold" fill="{stroke}">{actions}</text></g>'
  )


def smooth(pts: list) -> str:
  """点を通るなめらかな線（Catmull-Rom を 3 次ベジエに直す）の path の d。"""
  d = f"M{pts[0][0]:.0f},{pts[0][1]:.0f}"
  for i in range(len(pts) - 1):
    p0, p1, p2 = pts[max(i - 1, 0)], pts[i], pts[i + 1]
    p3 = pts[min(i + 2, len(pts) - 1)]
    c1 = (p1[0] + (p2[0] - p0[0]) / 6, p1[1] + (p2[1] - p0[1]) / 6)
    c2 = (p2[0] - (p3[0] - p1[0]) / 6, p2[1] - (p3[1] - p1[1]) / 6)
    d += f" C{c1[0]:.0f},{c1[1]:.0f} {c2[0]:.0f},{c2[1]:.0f} {p2[0]:.0f},{p2[1]:.0f}"
  return d


def point_along(pts: list, rate: float) -> tuple[float, float]:
  """線の長さの rate（0〜1）のところの点。"""
  seg = [math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:])]
  goal, acc = sum(seg) * rate, 0.0
  for (a, b), length in zip(zip(pts, pts[1:]), seg):
    if acc + length >= goal:
      t = (goal - acc) / (length or 1)
      return a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
    acc += length
  return pts[-1][0], pts[-1][1]


def grid_lines(ox: float, oy: float, width: int, height: int) -> list[str]:
  """確認用の座標の目盛り（50 ごとに線、100 ごとに数字）。"""
  out = []
  for v in range(0, max(width, height) + 1, 50):
    strong = v % 100 == 0
    style = f'stroke="#1d4ed8" stroke-opacity="{0.45 if strong else 0.2}" stroke-width="{1 if strong else 0.6}"'
    if v <= width:
      out.append(f'<line x1="{ox + v}" y1="{oy}" x2="{ox + v}" y2="{oy + height}" {style}/>')
      if strong:
        out.append(f'<text x="{ox + v}" y="{oy - 6}" text-anchor="middle" font-size="10" fill="#1d4ed8">{v}</text>')
    if v <= height:
      out.append(f'<line x1="{ox}" y1="{oy + v}" x2="{ox + width}" y2="{oy + v}" {style}/>')
      if strong:
        out.append(f'<text x="{ox + 4}" y="{oy + v - 3}" font-size="10" fill="#1d4ed8">{v}</text>')
  return out


def label_lines(p: dict, x: float, y: float) -> list[dict]:
  """場所の名前の行（文字・位置・大きさ）。p["label"] で置く向き（up/down/left/right）を変えられる。
  ふだんは、町は上、霊場は下。町は呼び名を小さく添える（霊場は名前だけ）。"""
  town = p["type"] == "town"
  side = p.get("label") or ("up" if town else "down")
  sub = p.get("alias") if town else None
  name_size, color = (15, "#2b2b2b") if town else (13, "#5a1f1f")
  if side == "up":
    nx, ny, anchor = x, y - (30 if sub else 18), "middle"
  elif side == "down":
    nx, ny, anchor = x, y + 31, "middle"
  elif side == "left":
    nx, ny, anchor = x - 18, y + (0 if sub else 5), "end"
  else:
    nx, ny, anchor = x + 18, y + (0 if sub else 5), "start"
  lines = [{"text": p["name"], "x": nx, "y": ny, "anchor": anchor, "size": name_size, "bold": True, "fill": color}]
  if sub:
    lines.append({"text": sub, "x": nx, "y": ny + 13, "anchor": anchor, "size": 10.5, "bold": False, "fill": "#4a4a4a"})
  return lines


def place_label(p: dict, x: float, y: float) -> list[str]:
  """場所の名前（label_lines）。サイトの絵図で名前だけを消せるように、g.place-name にまとめる（#338）。"""
  out = ['<g class="place-name">']
  for ln in label_lines(p, x, y):
    bold = 'font-weight="bold" ' if ln["bold"] else ""
    out.append(
      f'<text x="{ln["x"]:.0f}" y="{ln["y"]:.0f}" text-anchor="{ln["anchor"]}" font-size="{ln["size"]:g}" '
      f'{bold}fill="{ln["fill"]}" style="{HALO}">{escape(ln["text"])}</text>'
    )
  out.append("</g>")
  return out


def text_box(ln: dict) -> tuple[float, float, float, float]:
  """名前の行がおよそ占める四角（左・上・右・下）。全角は文字の大きさ、半角はその 0.6 倍の幅とみる。"""
  w = sum(ln["size"] * (1 if unicodedata.east_asian_width(c) in "WF" else 0.6) for c in ln["text"])
  left = {"start": ln["x"], "middle": ln["x"] - w / 2, "end": ln["x"] - w}[ln["anchor"]]
  return left - 2, ln["y"] - ln["size"] * 0.9 - 2, left + w + 2, ln["y"] + ln["size"] * 0.25 + 2


def badge_spot(pts: list, at, marks: list, boxes: list, placed: list) -> tuple[float, float]:
  """行動回数の札を置く場所。ふつうは道の真ん中。町・霊場の印や名前、ほかの札に重なるときは、
  道に沿って少しずつずらし、重なりがいちばん小さいところに置く（同じなら真ん中に近いほう。#340）。
  道が短くて、どこに置いても 1px より大きく重なるときは、道の真ん中から横へずらす（大坂〜今井町など。#809）。"""
  r = BADGE_R + 2  # 札の半径＋すきま
  best, best_overlap = None, math.inf
  spots = [at(*point_along(pts, rate)) for rate in (0.5, 0.45, 0.55, 0.4, 0.6, 0.35, 0.65, 0.3, 0.7, 0.25, 0.75)]
  (ax, ay), (bx, by) = at(*point_along(pts, 0.4)), at(*point_along(pts, 0.6))
  length = math.hypot(bx - ax, by - ay) or 1.0
  side = [  # 道の横（道に直角の向き）
    (spots[0][0] - (by - ay) / length * d, spots[0][1] + (bx - ax) / length * d) for d in (6, -6, 9, -9, 12, -12)
  ]
  for i, (x, y) in enumerate(spots + side):
    if i == len(spots) and best_overlap <= r - BADGE_R + 1:  # すきまを除いた重なりが 1px まで
      break
    gaps = [math.hypot(x - mx, y - my) - mr - r for mx, my, mr in marks]
    gaps += [math.hypot(x - min(max(x, b[0]), b[2]), y - min(max(y, b[1]), b[3])) - r for b in boxes]
    gaps += [math.hypot(x - px, y - py) - 2 * r for px, py in placed]
    overlap = max(0.0, -min(gaps, default=0.0))
    if overlap < best_overlap - 0.5:
      best, best_overlap = (x, y), overlap
    if best_overlap == 0:
      break
  return best


def road_lines(world: dict) -> list[dict]:
  """描く道（同じ道は 1 本だけ）: {kind, distance, pts}。"""
  places, out, seen = world["places"], [], set()
  for (a, b), info in world["road_info"].items():
    if (b, a) in seen:
      continue
    seen.add((a, b))
    pts = info.get("path") or [places[a]["pos"], places[b]["pos"]]
    out.append({"kind": info["kind"], "distance": world["roads"][(a, b)], "pts": pts})
  for r in world.get("trails", []):
    # 霊場への道は、地形をたどらず町から霊場へまっすぐ引く（街道と並んで隠れないように。#340）
    town, dungeon = (r["to"], r["from"]) if places[r["from"]]["type"] == "dungeon" else (r["from"], r["to"])
    out.append({"kind": "trail", "distance": r["distance"], "pts": [places[town]["pos"], places[dungeon]["pos"]]})
  return out


def hero_spot(world: dict, state: dict) -> tuple[float, float] | None:
  """もののふの今の位置（町なら町の座標、道の途中なら進んだ分だけ道の上）。"""
  places, place, road = world["places"], state["place"], state.get("road")
  if "pos" not in places.get(place, {}):
    return None
  quest = state.get("quest") or {}
  if not road and quest.get("type") == "hunt" and quest.get("away") and (place, quest["place"]) in world["roads"]:
    road = {"to": quest["place"], "left": world["roads"][(place, quest["place"])] - quest["away"]}  # 狩り場にいる
  if not road or (place, road["to"]) not in world["roads"]:
    return tuple(places[place]["pos"])
  info, total = world["road_info"][(place, road["to"])], world["roads"][(place, road["to"])]
  pts = info.get("path") or [places[place]["pos"], places[road["to"]]["pos"]]
  return point_along(pts, (total - road["left"]) / total)


def place_title(p: dict, access: tuple[str, int] | None = None) -> str:
  """マウスを乗せたときに出す、場所の説明（ブラウザで開いたとき）。霊場は、通れる山道があれば行き方も（#340）。"""
  if p["type"] == "town":
    return f"{p['name']}（{p.get('alias', '')}）{p.get('region', '')}"
  way = f"。{access[0]}から山道 {access[1]}" if access else ""
  return f"{p['name']}（霊場）{p.get('region', '')}{way}"


def trail_access(world: dict) -> dict[str, tuple[str, int]]:
  """霊場の ID → (山道がつながる町の名前, 行動回数)。通れる山道（開放した町から）だけ。"""
  places, out = world["places"], {}
  for r in world.get("trails", []):
    town, dungeon = (r["to"], r["from"]) if places[r["from"]]["type"] == "dungeon" else (r["from"], r["to"])
    out[dungeon] = (places[town]["name"], r["distance"])
  return out


TITLE = ("街道と霊場", "道の上の数字は、移動にかかる行動回数です")


def legend_items(ly: float, here: bool) -> list[tuple[str, float, float, str]]:
  """凡例の項目（見本の図形, 図形の左端の x, 文字の x, 文字）。図形は高さ ly の行に描く。"""
  items = [
    (f'<circle cx="34" cy="{ly - 5}" r="9" fill="#fff3c4" stroke="#6b4a1f" stroke-width="2.5"/>', 23, 50, "町"),
    (
      f'<path d="M100,{ly - 16} L110,{ly - 5} L100,{ly + 6} L90,{ly - 5} Z" fill="#3a1414" stroke="#e8c070" '
      'stroke-width="2"/>',
      88,
      118,
      "霊場",
    ),
    (f'<path d="M180,{ly - 5} H230" fill="none" {ROAD_STYLE["land"]}/>', 177, 238, "陸路"),
    (f'<path d="M290,{ly - 5} H340" fill="none" {ROAD_STYLE["sea"]}/>', 287, 348, "航路"),
    (f'<path d="M400,{ly - 5} H450" fill="none" {ROAD_STYLE["trail"]}/>', 397, 458, "霊場への道"),
    (badge(590, ly - 5, 3, "land", "legend"), 581, 602, "移動にかかる行動回数"),
  ]
  if here:
    items.append(
      (
        f'<circle cx="780" cy="{ly - 5}" r="9" fill="none" stroke="#dc2626" stroke-width="3"/>',
        769,
        796,
        "もののふがいる場所",
      )
    )
  return items


def legend_svg(canvas_w: float, canvas_h: float, here: bool) -> list[str]:
  """SVG の中に描く見出し（左上）と凡例（右下）。地図の上に重なるので、下に紙の色の札を敷く（確認用の地図で使う）。"""
  ly = canvas_h - 22
  legend_w = 940 if here else 770
  out = [
    '<g class="map-legend">',
    '<rect x="12" y="12" width="320" height="58" rx="6" fill="#f6efdc" fill-opacity="0.9"/>',
    f'<text x="24" y="38" font-size="24" font-weight="bold" fill="#3f2f22">{TITLE[0]}</text>',
    f'<text x="24" y="60" font-size="13" fill="#6b5a48">{TITLE[1]}</text>',
    f'<g transform="translate({canvas_w - legend_w - 24},0)">',
    f'<rect x="12" y="{ly - 22}" width="{legend_w}" height="30" rx="6" fill="#f6efdc" fill-opacity="0.9"/>',
  ]
  for shape, _, tx, label in legend_items(ly, here):
    out.append(shape)
    out.append(f'<text x="{tx}" y="{ly}" font-size="13" fill="#3f2f22">{escape(label)}</text>')
  out.append("</g></g>")
  return out


def legend_html(here: bool = False) -> str:
  """サイトの絵図の枠の下に置く凡例（HTML。見本の図形は小さな SVG。#698）。"""
  ly, parts = 17, []
  for shape, x0, tx, label in legend_items(ly, here):
    w = tx - 4 - x0
    parts.append(
      f'<span><svg width="{w}" height="26" viewBox="{x0} -1 {w} 26" aria-hidden="true">{shape}</svg>'
      f"{escape(label)}</span>"
    )
  return '<div class="map-legend">' + "".join(parts) + "</div>"


def render(world: dict, entries: list[tuple[dict, dict]], grid: bool = False, legend: bool = True) -> str | None:
  """SVG の文字列。map.json に layout がなければ None。entries は (名簿の行, 状態)。
  legend=False なら、見出しと凡例を描かない（サイトの絵図は、枠の外に HTML で置く。#698）。
  もののふは、いる場所に赤い丸だけを出す（名前はマウスを乗せたときの説明）。"""
  layout = world.get("layout")
  if not layout:
    return None
  width, height = layout["size"]
  bx0, by0, bx1, by1 = layout.get("bounds", (0, 0, width, height))
  ox, oy = PAD_X, PAD_TOP
  canvas_w, canvas_h = width + 2 * PAD_X, height + PAD_TOP + PAD_BOTTOM
  # 地図の全体（SVG の座標）。最初に見せる範囲（余白を含む）も入るように広げる
  fx0, fy0 = min(0, ox + bx0), min(0, oy + by0)
  fw, fh = max(canvas_w, ox + bx1) - fx0, max(canvas_h, oy + by1) - fy0
  places = world["places"]

  def at(x: float, y: float) -> tuple[float, float]:
    return x + ox, y + oy

  out = [
    f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
    f'width="{canvas_w}" height="{canvas_h}" viewBox="0 0 {canvas_w} {canvas_h}" '
    f'data-full="{fx0} {fy0} {fw} {fh}" font-family="{FONT}">',
    f'<rect x="{fx0}" y="{fy0}" width="{fw}" height="{fh}" fill="#f6efdc"/>',
  ]

  # ベースの地図（なければ海の色だけ）。地図の全体に敷く
  bx, by, bw, bh = ox + bx0, oy + by0, bx1 - bx0, by1 - by0
  background = world.get("background")
  if background:
    out.append(
      f'<image x="{bx}" y="{by}" width="{bw}" height="{bh}" preserveAspectRatio="none" '
      f'href="{background}" xlink:href="{background}"/>'
    )
  else:
    out.append(f'<rect x="{bx}" y="{by}" width="{bw}" height="{bh}" fill="#7496b0"/>')
  out.append(f'<rect x="{bx}" y="{by}" width="{bw}" height="{bh}" fill="none" stroke="#a08b70"/>')

  # 道（陸路は白いふちどりで見やすく）と、真ん中に行動回数の札
  out.append(f'<g transform="translate({ox},{oy})" fill="none">')
  lines = road_lines(world)
  for r in lines:
    if r["kind"] in ("land", "trail"):
      out.append(
        f'<path d="{smooth(r["pts"])}" stroke="#fff6e0" stroke-width="6" stroke-opacity="0.7" '
        'stroke-linecap="round" stroke-linejoin="round"/>'
      )
  for r in lines:
    out.append(f'<path class="road-{r["kind"]}" d="{smooth(r["pts"])}" {ROAD_STYLE[r["kind"]]}/>')
  out.append("</g>")
  # 行動回数の札（霊場への山道も、ほかの道と同じく線の上に置く。#342）
  access = trail_access(world)
  marks, boxes, placed = [], [], []
  for p in places.values():
    if "pos" in p:
      x, y = at(*p["pos"])
      marks.append((x, y, 13))
      boxes += [text_box(ln) for ln in label_lines(p, x, y)]
  costs = []
  for r in lines:
    spot = badge_spot(r["pts"], at, marks, boxes, placed)
    placed.append(spot)
    costs.append(badge(*spot, r["distance"], r["kind"]))

  # 場所
  for pid, p in places.items():
    if "pos" not in p:
      continue
    x, y = at(*p["pos"])
    way = access.get(pid)
    out.append(f'<g id="place-{escape(pid)}"><title>{escape(place_title(p, way))}</title>')
    town = p["type"] == "town"
    # 印は g.place-icon にまとめ、代わりの点（.place-dot）は隠して入れておく（サイトの絵図で、印を点に替えられるように。#888）
    out.append('<g class="place-icon">')
    if town:
      out.append(f'<circle cx="{x:.0f}" cy="{y:.0f}" r="13" fill="#fff3c4" stroke="#6b4a1f" stroke-width="2.5"/>')
      out.append(
        f'<text x="{x:.0f}" y="{y + 5:.0f}" text-anchor="middle" font-size="13">{escape(p.get("emoji", ""))}</text>'
      )
    else:  # 霊場
      out.append(
        f'<path d="M{x:.0f},{y - 12:.0f} L{x + 11:.0f},{y:.0f} L{x:.0f},{y + 12:.0f} '
        f'L{x - 11:.0f},{y:.0f} Z" fill="#3a1414" stroke="#e8c070" stroke-width="2.5"/>'
      )
    out.append("</g>")
    shape = (
      f'<circle cx="{x:.0f}" cy="{y:.0f}" r="4.5" fill="#6b4a1f"'
      if town
      else f'<path d="M{x:.0f},{y - 6:.0f} l5.5,6 l-5.5,6 l-5.5,-6 Z" fill="#8c1f1f"'
    )
    out.append(f'{shape} class="place-dot" display="none" stroke="#fff6e0" stroke-width="1.5"/>')
    out += place_label(p, x, y)
    if grid:  # 確認用: 場所の ID と座標
      px, py = p["pos"]
      out.append(
        f'<text x="{x:.0f}" y="{y + 44:.0f}" text-anchor="middle" font-size="10" fill="#1d4ed8" '
        f'style="{HALO}">{escape(pid)} ({px:g}, {py:g})</text>'
      )
    out.append("</g>")
  # 札は場所の印より後に描く（甲府〜富士山のような短い山道では、札のふちが印にわずかに触れるので、数字を隠さないように。#342）
  out += costs

  # もののふのいる場所（同じ位置ごとに赤い丸を 1 つ。名前は出さず、マウスを乗せると名前が出る。
  # もののふの名前と居場所の一覧は、サイトのもののふのページ（heroes.html）で見る）
  here: dict[tuple[float, float], list[str]] = {}
  for hero, state in entries:
    spot = hero_spot(world, state)
    if spot:
      here.setdefault((round(spot[0]), round(spot[1])), []).append(hero["name"])
  for (sx, sy), names in here.items():
    x, y = at(sx, sy)
    out.append(f'<g class="hero"><title>{escape("、".join(names))}</title>')
    # 丸の中（町の印の上）にマウスを乗せても、もののふの説明が出るように、中も当たりにする（塗りは透明）
    out.append(
      f'<circle cx="{x:.0f}" cy="{y:.0f}" r="18" fill="transparent" stroke="#dc2626" stroke-width="3" '
      'pointer-events="all"/>'
    )
    out.append("</g>")

  if grid:
    out += grid_lines(ox, oy, width, height)

  if legend:
    out += legend_svg(canvas_w, canvas_h, bool(here))
  out.append("</svg>")
  return "\n".join(out) + "\n"
