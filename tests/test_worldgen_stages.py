"""地図の生成（tools/worldgen）の各手順（地形・陸路・航路・行動回数・SVG・world/map.json・make.py）のテスト。
本物の生成は 1 分ほどかかるので、小さな地形と小さな表に差し替えて動かす（本物の .cache/ や world/ には触らない）。
本物の生成を通しで動かして、コミット済みの world/map.json・map-base.svg と一致するかは、遅いテスト（CRYEPIS_SLOW_TESTS=1）。"""

import contextlib
import io
import json
import os
import pickle
import struct
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from worldgen_helper import (  # noqa: E402  地形を読み込むモジュールは、小さな地形で読み込んである
  actions,
  build_world,
  land,
  lines,
  paths,
  roads,
  sea,
  terrain,
  vectorize,
)

_saved_path = list(sys.path)
import grid as grid_mod  # noqa: E402  （テストの中の grid という変数と分ける）
import make  # noqa: E402  tools/worldgen は、worldgen_helper が sys.path に入れてある

sys.path[:] = _saved_path  # make.py は、読み込むときに tools/worldgen を sys.path の先頭に入れる（持ち込まない）

# 小さな世界: 100 x 60 マス（STEP 2 で 200 x 120 px）。左の 40 列は海、その右の 1 列は砂浜、残りは草原（右の中ほどに森）
GW, GH, STEP = 100, 60, 2
TOWNS = [("北の町", 120, 40), ("東の町", 160, 40), ("南の町", 120, 90)]
DUNGEONS = [("東の洞", 180, 100)]
PORTS = {"港 A": (84, 40), "港 B": (84, 100)}


def toy_kind():
  rows = []
  for j in range(GH):
    row = ["sea"] * 40 + ["beach"] + ["plain"] * 59
    if 20 <= j < 40:
      row[60:75] = ["forest"] * 15
    rows.append(row)
  return rows


@contextlib.contextmanager
def toy_world(kind=None):
  """roads・sea・vectorize・build_world の地形と表を、小さな世界に差し替える。書き出し先は一時ディレクトリ。"""
  kind = kind or toy_kind()
  with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
    tmp = Path(tmp)
    for module in (roads, sea):
      stack.enter_context(mock.patch.multiple(module, kind=kind, GH=GH, GW=GW))
    stack.enter_context(
      mock.patch.multiple(
        roads,
        TOWNS=TOWNS,
        DUNGEONS=DUNGEONS,
        LAND_ROADS=[("北の町", "東の町"), ("北の町", "南の町")],
        TRAILS=[("東の洞", "東の町")],
      )
    )
    stack.enter_context(
      mock.patch.multiple(
        sea,
        pos={**{n: (x, y) for n, x, y in TOWNS}, **PORTS},
        SEA_ROUTES=[("港 A", "港 B")],
        OCEAN=sea.ocean_cells(),
      )
    )
    stack.enter_context(mock.patch.multiple(vectorize, kind=kind, GH=GH, GW=GW, height=[[0.5] * GW for _ in range(GH)]))
    stack.enter_context(mock.patch.object(vectorize, "rivers", [[(100, 10), (110, 30), (130, 60)]]))
    stack.enter_context(
      mock.patch.multiple(
        paths,
        CACHE=tmp / "cache",
        REPO=tmp / "repo",
        ROADS=tmp / "roads.json",
        SEA=tmp / "sea.json",
        LINES=tmp / "lines.json",
        BASE_SVG=tmp / "map-base.svg",
        TERRAIN=tmp / "terrain.pkl",
      )
    )
    (tmp / "repo" / "world").mkdir(parents=True)
    yield tmp


def quiet(fn, *args):
  with contextlib.redirect_stdout(io.StringIO()) as out:
    fn(*args)
  return out.getvalue()


def png_info(path):
  """PNG の (幅, 高さ, 色数, 展開した画素データの長さ)。書式を確かめながら読む。"""
  data = Path(path).read_bytes()
  assert data[:8] == b"\x89PNG\r\n\x1a\n"
  pos, chunks = 8, {}
  while pos < len(data):
    (n,) = struct.unpack(">I", data[pos : pos + 4])
    tag, body = data[pos + 4 : pos + 8], data[pos + 8 : pos + 8 + n]
    (crc,) = struct.unpack(">I", data[pos + 8 + n : pos + 12 + n])
    assert crc == zlib.crc32(tag + body) & 0xFFFFFFFF, tag  # 壊れていない
    chunks[tag] = body
    pos += 12 + n
  w, h = struct.unpack(">II", chunks[b"IHDR"][:8])
  return w, h, len(chunks[b"PLTE"]) // 3, len(zlib.decompress(chunks[b"IDAT"]))


class SmallLand(unittest.TestCase):
  """land・terrain の大きさ（W・H・マス数）を、小さくして動かす。"""

  W, H = 160, 100

  @classmethod
  def small_land(cls):
    """land・terrain を小さくする差し替え（with で使う）。"""
    stack = contextlib.ExitStack()
    stack.enter_context(mock.patch.multiple(land, W=cls.W, H=cls.H, GW=cls.W // 2, GH=cls.H // 2))
    for module in (terrain, terrain.japan):
      stack.enter_context(mock.patch.multiple(module, GW=cls.W // 2, GH=cls.H // 2))
    stack.enter_context(
      mock.patch.object(terrain.japan, "GRID", grid_mod.Grid(740, 520))
    )  # 地図のうち、若狭湾のあたり（陸と海）
    stack.enter_context(mock.patch.multiple(land, CX=80, CY=50, SX=1.6))
    return stack

  def setUp(self):
    self.enterContext(self.small_land())


class LandGenerateTest(SmallLand):
  def test_same_seed_same_land(self):
    a, b = land.generate("seed", 0.45), land.generate("seed", 0.45)
    self.assertEqual(a, b)
    self.assertNotEqual(a[1], land.generate("other", 0.45)[1])

  def test_shape_and_kinds(self):
    elev, kind = land.generate("seed", 0.4)
    self.assertEqual((len(kind), len(kind[0])), (land.GH, land.GW))
    self.assertEqual((len(elev), len(elev[0])), (land.GH, land.GW))
    cells = {k for row in kind for k in row}
    self.assertTrue(cells <= set(land.COLOR), cells - set(land.COLOR))
    self.assertTrue({"land", "sea"} <= cells, cells)  # 陸と海がある（小さな世界は、極地の氷が多くなる）

  def test_more_land_ratio_gives_more_land(self):
    def land_cells(ratio):
      return sum(k in ("land", "beach") for row in land.generate("seed", ratio)[1] for k in row)

    self.assertLess(land_cells(0.2), land_cells(0.6))

  def test_write_png(self):
    elev, kind = land.generate("seed", 0.45)
    with tempfile.TemporaryDirectory() as tmp:
      size, colors = land.write_png(Path(tmp) / "land.png", elev, kind)
      w, h, palette, raw = png_info(Path(tmp) / "land.png")
    self.assertEqual((w, h), (self.W, self.H))
    self.assertEqual(palette, colors)
    self.assertLessEqual(colors, 256)
    self.assertEqual(raw, self.H * (1 + self.W))  # 1 行ごとに、フィルタの 1 バイト + 横の画素
    self.assertGreater(size, 100)

  def test_main_writes_a_png_and_says_so(self):
    with tempfile.TemporaryDirectory() as tmp:
      out = Path(tmp) / "x.png"
      with mock.patch.object(sys, "argv", ["land.py", str(out), "s", "0.5"]):
        text = quiet(land.main)
      self.assertTrue(out.exists())
    self.assertIn("seed=s land=0.5", text)

  def test_shade_level_is_flat_when_flat(self):
    self.assertEqual(land.shade_level([[0.3, 0.3]], [["land", "land"]], 1, 0), 2)  # FLAT の間は、陰影なし
    with mock.patch.object(land, "FLAT", False):
      self.assertEqual(land.shade_level([[-1.0, -1.0]], [["sea", "sea"]], 1, 0), 2)  # 海は陰影なし
      self.assertEqual(land.shade_level([[0.0, 0.5], [0.0, 0.5]], [["land"] * 2] * 2, 1, 1), 3)  # 上り坂は明るい
      self.assertEqual(land.shade_level([[0.5, 0.0], [0.5, 0.0]], [["land"] * 2] * 2, 1, 1), 0)  # 下りは暗い


class TerrainGenerateTest(SmallLand):
  @classmethod
  def setUpClass(cls):
    """地形の生成は遅いので、クラスで 1 回だけ生成して使い回す（同じ地形になることは、もう 1 回生成して確かめる）。"""
    with cls.small_land():
      cls.kind, cls.height = terrain.generate()
      cls.rivers = terrain.generate.rivers

  def test_terrain_is_painted_on_the_land_and_is_repeatable(self):
    kind, height = self.kind, self.height
    self.assertEqual((len(kind), len(kind[0])), (terrain.GH, terrain.GW))
    self.assertEqual((len(height), len(height[0])), (terrain.GH, terrain.GW))
    self.assertTrue(set(row_k for row in kind for row_k in row) <= set(terrain.COLOR))
    self.assertNotIn("land", {k for row in kind for k in row})  # 陸は、気候の地形に塗り分けられる
    self.assertTrue({"shallow", "forest"} <= {k for row in kind for k in row})  # 海と陸の両方がある
    again, _ = terrain.generate()
    self.assertEqual(kind, again)
    self.assertTrue(all(0 <= h <= 1 for row in height for h in row))

  def test_rivers_are_recorded_for_the_vector_map(self):
    rivers = self.rivers
    self.assertEqual(len(rivers), len(terrain.RIVERS))
    self.assertTrue(all(len(pts) > len(line) for pts, line in zip(rivers, terrain.RIVERS)))  # 曲げて細かくしてある

  def test_write_png_and_labels(self):
    kind, height = self.kind, self.height
    with tempfile.TemporaryDirectory() as tmp:
      tmp = Path(tmp)
      size, colors = terrain.write_png(tmp / "t.png", kind, height)
      w, h, palette, _ = png_info(tmp / "t.png")
      terrain.write_labels(tmp / "t.svg", "t.png")
      svg = ET.parse(tmp / "t.svg").getroot()
    self.assertEqual((w, h, palette), (self.W, self.H, colors))
    self.assertTrue(svg.tag.endswith("svg"))
    texts = [e.text for e in svg.iter() if e.tag.endswith("text")]
    self.assertEqual(texts, [n for n, _, _ in terrain.LABELS])

  def test_stamp_lines_draws_a_band_around_the_line(self):
    grid = [[None] * 20 for _ in range(10)]
    with mock.patch.object(terrain.japan, "GRID", grid_mod.Grid(0, 0)):
      terrain.stamp_lines(grid, [([(4, 10), (36, 10)], 4, "hill")], None, lambda c: c, land.Noise("flat"))
    tags = {cell[1] for row in grid for cell in row if cell}
    self.assertEqual(tags, {"hill"})
    self.assertTrue(grid[5][10] is not None)  # 線の上
    self.assertTrue(grid[0][0] is None)  # 線から遠い


class ActionsMainTest(unittest.TestCase):
  def test_writes_actions_into_roads_and_sea(self):
    with toy_world():
      roads_in = [{"km": 30, "kind": "road"}, {"km": 100, "kind": "road"}, {"km": 100, "kind": "trail"}]
      paths.ROADS.write_text(json.dumps(roads_in), encoding="utf-8")
      a, b = actions.SHORT[0]
      sea_in = [{"from": "甲", "to": "乙", "km": km} for km in (10, 300)] + [{"from": a, "to": b, "km": 10}]
      paths.SEA.write_text(json.dumps(sea_in), encoding="utf-8")
      actions.main()
      roads_out = json.loads(paths.ROADS.read_text(encoding="utf-8"))
      sea_out = json.loads(paths.SEA.read_text(encoding="utf-8"))
    self.assertEqual([r["actions"] for r in roads_out], [2, 6, 10])  # 山道は街道より遅い
    self.assertEqual([r["actions"] for r in sea_out], [4, 9, 2])  # 島づたいの短い渡りは、最低 2 回（#883）
    self.assertEqual([r["km"] for r in roads_out], [30, 100, 100])  # もとの値は残る


class RoadsMainTest(unittest.TestCase):
  def run_roads(self):
    with toy_world():
      roads.main()
      return json.loads(paths.ROADS.read_text(encoding="utf-8"))

  def test_roads_follow_the_route_tables(self):
    out = self.run_roads()
    self.assertEqual(
      [(r["from"], r["to"], r["kind"]) for r in out],
      [("北の町", "東の町", "road"), ("北の町", "南の町", "road"), ("東の洞", "東の町", "trail")],
    )

  def test_roads_go_through_the_written_points(self):
    """通る点（places.VIA）を書いた道は、その点を通り、長さも遠回りのぶん長い（#849）。"""
    plain = self.run_roads()[0]
    (x0, y0), (x1, y1) = plain["path"][0], plain["path"][-1]
    via = ((x0 + x1) / 2, (y0 + y1) / 2 + 20)
    with mock.patch.object(roads, "VIA", {("北の町", "東の町"): [via]}):
      out = self.run_roads()[0]
    self.assertEqual((out["path"][0], out["path"][-1]), (plain["path"][0], plain["path"][-1]))
    near = [p for p in out["path"] if abs(p[0] - via[0]) <= roads.STEP and abs(p[1] - via[1]) <= roads.STEP]
    self.assertEqual(len(near), 1)
    self.assertGreater(out["km"], plain["km"])
    self.assertGreater(out["cost"], plain["cost"])

  def test_roads_have_costs_lengths_and_paths_on_land(self):
    kind = toy_kind()
    for r in self.run_roads():
      self.assertGreater(r["cost"], 0)
      self.assertGreaterEqual(len(r["path"]), 2)
      self.assertEqual(r["km"], roads.length_km(r["path"]))  # 長さは線の長さ
      for x, y in r["path"]:
        self.assertNotEqual(kind[y // STEP][x // STEP], "sea")  # 海は通らない

  def test_length_km_follows_the_map_scale(self):
    self.assertEqual(roads.length_km([(0, 0), (30, 40)]), round(50 * roads.japan.KM_PER_PX))

  def test_shallow_sea_is_crossed_only_at_straits(self):
    with mock.patch.multiple(roads, kind=[["shallow", "shallow"]], STRAIT_CELLS={(0, 0)}):
      self.assertEqual(roads.cost(0, 0), roads.STRAIT_COST)  # 海峡は渡し舟で渡れる
      self.assertIsNone(roads.cost(1, 0))  # ほかの浅い海・湖は通れない
    self.assertTrue(roads.strait_cells())  # 関門の海峡のまわり

  def test_trails_take_mountains_more_easily(self):
    self.assertLess(roads.TRAIL_COST["mount"], roads.COST["mount"])
    self.assertEqual(roads.TRAIL_COST["plain"], roads.COST["plain"])

  def test_towns_separated_by_water_stop_the_build(self):
    kind = toy_kind()
    for j in range(GH):  # 海の帯で、西（北の町・南の町）と東（東の町・東の洞）に分ける
      for i in range(65, 75):
        kind[j][i] = "sea"
    with toy_world(kind), self.assertRaises(SystemExit) as cm:
      roads.main()
    self.assertIn("陸で行けません", str(cm.exception))


class SeaStagesTest(unittest.TestCase):
  def test_ocean_cells_skip_small_ponds(self):
    kind = toy_kind()
    for j in range(5, 10):  # 陸の上の小さな池（25 マス）
      for i in range(60, 65):
        kind[j][i] = "sea"
    with toy_world(kind):
      ocean = sea.OCEAN
    self.assertIn((10, 30), ocean)  # 外海
    self.assertNotIn((62, 7), ocean)  # 池は含めない

  def test_nearest_water_and_failure(self):
    with toy_world():
      cell = sea.nearest_water(84, 40)
      self.assertEqual(cell[0], 39)  # 砂浜のすぐ左の海
      with mock.patch.object(sea, "OCEAN", set()), self.assertRaises(SystemExit) as cm:
        sea.nearest_water(84, 40)
    self.assertIn("海が見つからない", str(cm.exception))

  def test_sea_path_stays_on_water_between_the_ports(self):
    with toy_world():
      pts, cost = sea.sea_path("港 A", "港 B")
      self.assertEqual((pts[0], pts[-1]), (PORTS["港 A"], PORTS["港 B"]))
      self.assertGreater(cost, 0)
      self.assertEqual(sea.check(pts), 0)  # 港の出入り以外で陸を通らない

  def test_sea_path_goes_around_a_cape(self):
    kind = toy_kind()
    for j in range(28, 33):  # 沖に突き出た陸（岬）。まっすぐ南へ行くと、岬を横切ってしまう
      for i in range(10, 40):
        kind[j][i] = "plain"
    with toy_world(kind):
      pts, _ = sea.sea_path("港 A", "港 B")
      self.assertEqual(sea.check(pts), 0)  # 岬を回り込んで、陸を通らない
      self.assertTrue(any(x < 10 * STEP for x, _ in pts[1:-1]), pts)  # 岬の先（西）まで出ている
      for x, y in pts[1:-1]:
        self.assertFalse(10 * STEP <= x < 40 * STEP and 28 * STEP <= y < 33 * STEP, (x, y))

  def test_sea_path_keeps_clear_of_towns_on_the_way(self):
    with toy_world(), mock.patch.dict(sea.pos, {"沖の町": (60, 70)}):  # 港 A と港 B のまっすぐな道の上
      pts, _ = sea.sea_path("港 A", "港 B")
      self.assertGreaterEqual(sea.clearance(pts, [(60, 70)]), sea.CLEAR)  # 町の印を避けて通る
      self.assertEqual(sea.check(pts), 0)

  def test_sea_path_uses_the_port_cells_even_near_another_town(self):
    with toy_world(), mock.patch.dict(sea.pos, {"隣の町": (70, 100)}):  # 港 B の出入りのマスから 9px
      pts, _ = sea.sea_path("港 A", "港 B")
    self.assertEqual(pts[-1], PORTS["港 B"])

  def test_sea_path_stops_when_towns_close_the_only_strait(self):
    kind = toy_kind()
    for j in range(30, 33):  # 海を横切る陸。西の端の 3 列だけ海峡として開ける
      for i in range(3, 41):
        kind[j][i] = "plain"
    with toy_world(kind), mock.patch.dict(sea.pos, {"海峡の町": (3, 62)}), self.assertRaises(SystemExit) as cm:
      sea.sea_path("港 A", "港 B")
    self.assertIn("港 A-港 B", str(cm.exception))

  def test_clearance_is_the_distance_to_the_nearest_segment(self):
    pts = [(0, 0), (100, 0), (100, 100)]
    self.assertAlmostEqual(sea.clearance(pts, [(50, 30)]), 30.0)  # 線分の途中へ垂直に
    self.assertAlmostEqual(sea.clearance(pts, [(-30, -40)]), 50.0)  # 線分の端へ
    self.assertAlmostEqual(sea.clearance(pts, [(50, 30), (120, 50)]), 20.0)  # 一番近い町
    self.assertAlmostEqual(sea.clearance([(5, 5), (5, 5)], [(8, 9)]), 5.0)  # 長さ 0 の区間

  def test_check_counts_steps_on_land(self):
    with toy_world():
      self.assertEqual(sea.check([(0, 0), (10, 10), (20, 10), (30, 10)]), 0)  # 海の中
      self.assertGreater(sea.check([(0, 0), (150, 40), (180, 40), (190, 40)]), 0)  # 陸を横切る

  def test_main_writes_the_routes(self):
    with toy_world():
      sea.main()
      out = json.loads(paths.SEA.read_text(encoding="utf-8"))
    self.assertEqual([(r["from"], r["to"]) for r in out], [("港 A", "港 B")])
    self.assertGreater(out[0]["cost"], 0)
    self.assertEqual(out[0]["km"], roads.length_km(out[0]["path"]))

  def test_main_refuses_a_route_over_land(self):
    with toy_world(), mock.patch.object(sea, "check", return_value=3), self.assertRaises(AssertionError) as cm:
      sea.main()
    self.assertIn("陸の上", str(cm.exception))

  def test_main_refuses_a_route_close_to_a_town(self):
    with (
      toy_world(),
      mock.patch.object(sea, "clearance", return_value=sea.CLEAR - 1),
      self.assertRaises(AssertionError) as cm,
    ):
      sea.main()
    self.assertIn("途中の町", str(cm.exception))


class VectorizeMainTest(unittest.TestCase):
  def test_main_writes_a_layered_svg(self):
    with toy_world() as tmp:
      out = tmp / "base.svg"
      text = quiet(vectorize.main, str(out))
      root = ET.parse(out).getroot()
    self.assertIn("KB", text)
    self.assertEqual((root.get("width"), root.get("height")), (str(GW * STEP), str(GH * STEP)))
    tags = [e.tag.split("}")[-1] for e in root]
    self.assertEqual(tags[0], "rect")  # 一番下は深い海
    self.assertIn("path", tags)
    fills = {e.get("fill") for e in root if e.tag.endswith("path")}
    self.assertIn(vectorize.hexc(vectorize.COLOR["plain"]), fills)  # 草原
    self.assertIn(vectorize.hexc(vectorize.COLOR["forest"]), fills)  # 森
    rivers = [e for e in root if e.tag.endswith("path") and e.get("fill") == "none"]
    self.assertEqual(len(rivers), 1)  # 川は線で描く

  def test_layer_and_mask_of(self):
    kind = toy_kind()
    with toy_world(kind):
      mask = vectorize.mask_of(lambda i, j: kind[j][i] == "forest")
      self.assertEqual(sum(map(sum, mask)), 15 * 20)
      svg = vectorize.layer(mask, "#00ff00")
      self.assertTrue(svg.startswith('<path fill="#00ff00" fill-rule="evenodd" d="M'))
      self.assertEqual(vectorize.layer(vectorize.mask_of(lambda i, j: False), "#fff"), "")  # 何もなければ描かない

  def test_shade_follows_the_slope(self):
    with toy_world():
      vectorize.height[1][1] = 0.9
      self.assertEqual(vectorize.shade(1, 1), 3)  # 左上より高い → 明るい
      vectorize.height[1][1] = 0.1
      self.assertEqual(vectorize.shade(1, 1), 0)  # 低い → 暗い
      self.assertEqual(vectorize.shade(0, 0), 2)  # 端は自分との比較（平ら）

  def test_smooth_loop_drops_tiny_and_degenerate_shapes(self):
    self.assertIsNone(vectorize.smooth_loop([(0, 0), (1, 0), (1, 1)]))  # 点が少なすぎる
    self.assertIsNone(vectorize.smooth_loop([(0, 0), (1, 0), (1, 1), (0, 1)]))  # 1 マスだけの範囲は小さすぎて描かない
    big = vectorize.smooth_loop([(0, 0), (20, 0), (20, 20), (0, 20)])
    self.assertIsNotNone(big)
    self.assertGreater(vectorize.area(big), vectorize.MIN_AREA)


class LinesStageTest(unittest.TestCase):
  """絵図に描く道の線（lines.py。#903）。"""

  @contextlib.contextmanager
  def world(self, kind=None, **tables):
    kind = kind or toy_kind()
    pos = {**{n: (x, y) for n, x, y in TOWNS + DUNGEONS}, **PORTS}
    names = {"OPEN": list(pos), "VIA": {}, "DRAW_VIA": {}, "TRAILS": [("東の洞", "東の町")], "pos": pos, **tables}
    flat = [[0.0] * GW for _ in range(GH)]
    with toy_world(kind), mock.patch.multiple(lines, kind=kind, height=flat, GH=GH, GW=GW, **names):
      yield

  def run_lines(self, kind=None, **tables):
    with self.world(kind, **tables):
      roads.main()
      sea.main()
      lines.main()
      return {(r["from"], r["to"]): r["path"] for r in json.loads(paths.LINES.read_text(encoding="utf-8"))}

  def test_draws_open_roads_and_sea_routes_only(self):
    out = self.run_lines()
    self.assertEqual(set(out), {("北の町", "東の町"), ("北の町", "南の町"), ("港 A", "港 B")})  # 山道は引かない
    self.assertEqual((out["北の町", "南の町"][0], out["北の町", "南の町"][-1]), ([120, 40], [120, 90]))
    out = self.run_lines(OPEN=["北の町", "東の町", "港 A"])
    self.assertEqual(set(out), {("北の町", "東の町")})  # 開放していない町の道は引かない

  def test_distances_to_the_sea(self):
    with self.world():
      shore = lines.distances(lambda k: k in lines.WATER)
    self.assertEqual((shore[30][39], shore[30][40], shore[30][50]), (0, STEP, 11 * STEP))

  def test_roads_keep_away_from_the_shore(self):
    """海岸ぞいの町どうしの道は、海岸から離れて通る。"""
    towns = {"浜 A": (90, 10), "浜 B": (90, 110)}
    with self.world(pos=towns, TRAILS=[]):
      pts = lines.land_line("浜 A", "浜 B", lines.distances(lambda k: k in lines.WATER), list(towns.values()))
    self.assertGreater(max(x for x, _ in pts), 80 + lines.SHORE / 2)

  def test_long_detours_are_shortened(self):
    """山を避ける道が長くなりすぎるときは、避ける強さを弱めて山を通る。"""
    kind = [["plain"] * GW for _ in range(GH)]
    for j in range(45):  # 南の端だけ開いた、幅の狭い山
      kind[j][48:52] = ["snowcap"] * 4
    towns = {"西": (60, 20), "東": (140, 20)}
    with self.world(kind, pos=towns, TRAILS=[]):
      shore, base = lines.distances(lambda k: k in lines.WATER), list(towns.values())
      detour, line = lines.land_try("西", "東", shore, 1), lines.land_line("西", "東", shore, base)
    self.assertGreater(lines.length(detour), lines.STRETCH * 80)
    self.assertLessEqual(lines.length(line), lines.STRETCH * 80)

  def test_roads_go_through_the_drawing_points(self):
    via = (140, 70)
    out = self.run_lines(DRAW_VIA={("北の町", "東の町"): [via]})
    self.assertLess(sea.clearance(out["北の町", "東の町"], [via]), 12)

  def test_a_road_that_cannot_be_drawn_stops(self):
    kind = toy_kind()
    for row in kind:
      row[70:74] = ["sea"] * 4  # 北の町と東の町の間を、海で分ける
    with self.world(kind), self.assertRaises(SystemExit) as cm:
      lines.land_try("北の町", "東の町", lines.distances(lambda k: k in lines.WATER), 1)
    self.assertIn("北の町 から 東の町", str(cm.exception))

  def test_sea_line_leaves_from_the_nearest_shore_of_an_inland_town(self):
    """浜が印の外にある町からの航路は、一番近い浜へまっすぐ出る（陸を横切って別の浜に出ない）。"""
    with self.world(pos={"奥の町": (100, 40), "港 B": PORTS["港 B"]}), mock.patch.dict(sea.pos, {"奥の町": (100, 40)}):
      pts = lines.sea_line("奥の町", "港 B", lines.distances(lambda k: k not in lines.WATER))
      water = lines.G.cell(*pts[1])
      self.assertEqual(pts[0], (100, 40))
      self.assertTrue(water in sea.OCEAN, water)
      self.assertLess(abs(pts[1][1] - 40), 10)
      self.assertEqual(lines.misplaced(pts, True), [])

  def test_sea_line_stops_when_towns_close_the_way(self):
    kind = toy_kind()
    for j in range(30, 33):  # 海を横切る陸。西の端の 3 列だけ海峡として開ける
      kind[j][3:41] = ["plain"] * 38
    towns = {**PORTS, "海峡の町": (3, 62)}
    with self.world(kind, pos=towns), self.assertRaises(SystemExit) as cm:
      lines.sea_line("港 A", "港 B", lines.distances(lambda k: k not in lines.WATER))
    self.assertIn("港 A-港 B", str(cm.exception))

  def test_misplaced_finds_lines_on_the_wrong_side(self):
    with self.world():
      self.assertEqual(lines.misplaced([(100, 20), (120, 60), (100, 100)], False), [])
      self.assertTrue(lines.misplaced([(100, 20), (40, 60), (100, 100)], False))  # 街道が海の上
      self.assertTrue(lines.misplaced([(60, 10), (60, 40), (120, 60), (60, 80), (60, 110)], True))  # 航路が陸の上
      self.assertTrue(lines.misplaced([(60, 10), (140, 60), (60, 110)], True))  # 最初と最後の区間だけの航路も見る

  def test_main_refuses_a_misplaced_line(self):
    with mock.patch.object(lines, "misplaced", return_value=[(1, 2)]), self.assertRaises(AssertionError) as cm:
      self.run_lines()
    self.assertIn("海の上", str(cm.exception))


class BuildWorldMainTest(unittest.TestCase):
  def setup_files(self, tmp):
    path = [[100, 100], [200, 120], [400, 300]]
    paths.ROADS.write_text(
      json.dumps(
        [
          {"from": "江戸", "to": "小田原", "cost": 80, "actions": 2, "path": path, "kind": "road"},
          {"from": "富士山", "to": "甲府", "cost": 40, "actions": 1, "path": path[:2], "kind": "trail"},
        ]
      ),
      encoding="utf-8",
    )
    paths.SEA.write_text(
      json.dumps(
        [
          {"from": "大坂", "to": "勝瑞", "cost": 120, "actions": 2, "path": path},
          {"from": "宇治山田", "to": "江戸", "cost": 300, "actions": 6, "path": path},
        ]
      ),
      encoding="utf-8",
    )
    paths.BASE_SVG.write_text("<svg/>", encoding="utf-8")
    paths.LINES.write_text(json.dumps(self.LINES), encoding="utf-8")

  LINES = [{"from": "大坂", "to": "勝瑞", "path": [[100, 100], [250, 260], [400, 300]]}]  # 絵図の線（#903）
  # 試しの航路 2 本の海域（#347）。CLOSED は今は空なので、閉じる道の書き出しを見るために 1 本閉じる
  SEAS = [
    ("inland_sea", "内海", "Inner Sea", [("大坂", "勝瑞")]),
    ("pacific", "大海", "Great Sea", [("宇治山田", "江戸")]),
  ]

  def run_main(self, seas=None, closed=(("宇治山田", "江戸"),)):
    with toy_world() as tmp:
      with (
        mock.patch.object(build_world, "kind", [["plain"] * 800 for _ in range(500)]),
        mock.patch.object(build_world, "SEAS", self.SEAS if seas is None else seas),
        mock.patch.object(build_world, "CLOSED", list(closed)),
      ):
        self.setup_files(tmp)
        text = quiet(build_world.main)
      mp = json.loads((paths.REPO / "world" / "map.json").read_text(encoding="utf-8"))
      raw = (paths.REPO / "world" / "map.json").read_text(encoding="utf-8")
      svg = (paths.REPO / "world" / "map-base.svg").read_text(encoding="utf-8")
    return text, mp, raw, svg

  def test_writes_map_json_and_copies_the_base_map(self):
    text, mp, raw, svg = self.run_main()
    self.assertEqual(svg, "<svg/>")
    self.assertIn("町・霊場 70、道 4", text)
    self.assertEqual([p["id"] for p in mp["places"]], [p["id"] for p in build_world.build_places()])
    self.assertEqual(
      mp["layout"], {"size": [1600, 1000], "bounds": [-360, -440, 2080, 1480], "background": "map-base.svg"}
    )
    self.assertEqual(mp["open"], [build_world.pid(n) for n in build_world.OPEN])

  def test_roads_come_from_the_json_files(self):
    _, mp, _, _ = self.run_main()
    land_road, trail, sea_road, closed_road = mp["roads"]
    self.assertEqual(
      (land_road["from"], land_road["to"], land_road["kind"], land_road["distance"]), ("edo", "odawara", "land", 2)
    )
    self.assertEqual((trail["from"], trail["to"], trail["kind"], trail["distance"]), ("fuji", "kofu", "trail", 1))
    self.assertEqual((sea_road["kind"], sea_road["terrain"]), ("sea", [["sea", 100]]))
    self.assertEqual((sea_road["sea"], closed_road["sea"]), ("inland_sea", "pacific"))  # 航路の海域（#347）
    self.assertNotIn("sea", land_road)
    self.assertEqual([s["id"] for s in mp["seas"]], ["inland_sea", "pacific"])
    self.assertEqual(land_road["terrain"], [["plain", 100]])  # 全部が草原の地形
    self.assertEqual(land_road["path"], [[100, 100], [200, 120], [400, 300]])
    self.assertEqual(sea_road["path"], [[100, 100], [250, 260], [400, 300]])  # 絵図の線があれば、それを描く（#903）
    self.assertNotIn("closed", sea_road)
    self.assertEqual(
      (closed_road["from"], closed_road["to"], closed_road["closed"]), ("ujiyamada", "edo", True)
    )  # CLOSED

  def test_closed_pair_without_a_road_stops(self):
    with self.assertRaises(SystemExit) as cm:
      self.run_main(closed=[("宇治山田", "江戸"), ("江戸", "長野")])
    self.assertIn("nagano", str(cm.exception))

  def test_every_sea_route_belongs_to_a_sea(self):
    """航路はどれかの海域に入れ、海域に書いた航路は実際にある（書き間違いで止める。#347）。"""
    with self.assertRaises(SystemExit) as cm:
      self.run_main(seas=self.SEAS[:1])  # 宇治山田〜江戸の海域がない
    self.assertIn("宇治山田", str(cm.exception))
    with self.assertRaises(SystemExit) as cm:
      self.run_main(seas=[*self.SEAS, ("sea_of_japan", "北海", "Northern Sea", [("敦賀", "酒田")])])
    self.assertIn("tsuruga", str(cm.exception))

  def test_json_is_compact_where_it_should_be(self):
    _, _, raw, _ = self.run_main()
    self.assertNotIn("@@", raw)  # 1 行にまとめる仕組みの目印が残らない
    self.assertIn('"path": [[100,100],[200,120],[400,300]]', raw)  # 道の線は 1 行
    self.assertIn('"pos": [', raw)
    self.assertTrue(raw.endswith("}\n"))


class MakeStepsTest(unittest.TestCase):
  """make.py が、手順を決まった順に呼ぶ（各手順は、記録するだけのものに差し替える）。"""

  def fake(self, name, calls, *funcs):
    """funcs（既定は main）を呼ぶと、(モジュール名, 関数名, 引数) を calls に記録するモジュール。"""
    module = mock.MagicMock(name=name)
    for func in funcs or ("main",):
      getattr(module, func).side_effect = lambda *args, _n=name, _f=func: calls.append((_n, _f, args))
    return module

  def test_order_of_steps_and_the_cache(self):
    calls = []
    terrain_mod = self.fake("terrain", calls, "generate")
    terrain_mod.generate.side_effect = lambda: calls.append(("terrain", "generate", ())) or ([["plain"]], [[0.0]])
    terrain_mod.generate.rivers = [[(1, 2)]]
    terrain_mod.generate.origin = (-4, -6)
    fakes = {
      "terrain": terrain_mod,
      "roads": self.fake("roads", calls),
      "sea": self.fake("sea", calls),
      "lines": self.fake("lines", calls),
      "actions": self.fake("actions", calls),
      "vectorize": self.fake("vectorize", calls),
      "build_world": self.fake("build_world", calls),
    }
    with toy_world() as tmp, mock.patch.dict(sys.modules, fakes):
      text = quiet(make.main)
      saved = pickle.loads((tmp / "terrain.pkl").read_bytes())
      base_svg = paths.BASE_SVG
    self.assertEqual(
      calls,
      [
        ("terrain", "generate", ()),
        ("roads", "main", ()),
        ("sea", "main", ()),
        ("lines", "main", ()),
        ("actions", "main", ()),
        ("vectorize", "main", (base_svg,)),  # ベースの地図は、.cache に書き出す
        ("build_world", "main", ()),
      ],
    )
    self.assertEqual(
      saved, {"kind": [["plain"]], "height": [[0.0]], "rivers": [[(1, 2)]], "origin": (-4, -6)}
    )  # 地形・高さ・川・マス目の原点を .cache に残す
    for label in ("地形", "陸路", "航路", "絵図の線", "行動回数", "SVG", "world/"):
      self.assertIn(label, text)
    self.assertIn("python -m unittest", text)

  def test_step_reports_the_time(self):
    text = quiet(make.step, "手順", lambda: None)
    self.assertRegex(text, r"手順: \d+\.\d 秒")


@unittest.skipUnless(os.environ.get("CRYEPIS_SLOW_TESTS"), "遅いテスト（1 分ほど）。CRYEPIS_SLOW_TESTS=1 で動かす")
class RegenerationTest(unittest.TestCase):
  """本物の生成を通しで動かして、コミット済みの world/map.json・map-base.svg と完全に一致することを確かめる
  （乱数の種が決まっているので、同じ地図になる）。一時ディレクトリの中だけで動かし、リポジトリのファイルは書き換えない。"""

  SCRIPT = """
import sys
from pathlib import Path
tmp = Path(sys.argv[1])
sys.path.insert(0, sys.argv[2])
import paths
paths.CACHE = tmp / "cache"; paths.REPO = tmp / "repo"
paths.TERRAIN = paths.CACHE / "terrain.pkl"; paths.ROADS = paths.CACHE / "roads.json"
paths.SEA = paths.CACHE / "sea.json"; paths.LINES = paths.CACHE / "lines.json"; paths.BASE_SVG = paths.CACHE / "map-base.svg"
(paths.REPO / "world").mkdir(parents=True); paths.CACHE.mkdir(parents=True)
import make
make.main()
"""

  def test_regenerated_map_is_the_committed_map(self):
    with tempfile.TemporaryDirectory() as tmp:
      done = subprocess.run(
        [sys.executable, "-c", self.SCRIPT, tmp, str(ROOT / "tools" / "worldgen")],
        capture_output=True,
        text=True,
        timeout=600,
      )
      self.assertEqual(done.returncode, 0, done.stderr[-2000:])
      for name in ("map.json", "map-base.svg"):
        regenerated = (Path(tmp) / "repo" / "world" / name).read_bytes()
        committed = (ROOT / "world" / name).read_bytes()
        self.assertEqual(
          regenerated,
          committed,
          f"world/{name} が、tools/worldgen から作り直した結果と違います。"
          "生成元を直したなら python tools/worldgen/make.py で作り直し、world/ の手での編集なら生成元にも反映してください",
        )


if __name__ == "__main__":
  unittest.main()
