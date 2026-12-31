"""地図の生成（tools/worldgen）のテストで使う、共通の補助モジュール（テストではないので、名前は test_ で始めない）。
tools/worldgen を sys.path に入れ、地形のファイル（.cache/terrain.pkl）を読み込むモジュール（roads・sea・build_world・
vectorize）を、小さな地形（TOY）で読み込む。test_worldgen.py と test_worldgen_stages.py が使う。"""

import pickle
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.append(
  str(ROOT / "tools" / "worldgen")
)  # 名前が一般的（names・paths・land など）なので、ほかより先には探さない
import actions  # noqa: E402
import land  # noqa: E402
import lore  # noqa: E402
import names  # noqa: E402
import paths  # noqa: E402
import places  # noqa: E402
import terrain  # noqa: E402
import world as W  # noqa: E402

__all__ = [  # テストファイルが、ここから読み込むもの
  "TOY_H",
  "TOY_W",
  "W",
  "actions",
  "build_world",
  "land",
  "lines",
  "lore",
  "names",
  "paths",
  "places",
  "roads",
  "sea",
  "terrain",
  "vectorize",
]

# 小さな地形（[y][x]）。左の 3 列は海、右は陸（上の行は草原、下の行は森）
TOY_W, TOY_H = 12, 8
TOY_KIND = [["sea"] * 3 + (["plain"] * 9 if j < 4 else ["forest"] * 9) for j in range(TOY_H)]
TOY_HEIGHT = [[0.5] * TOY_W for _ in range(TOY_H)]


def import_with_toy_terrain():
  """地形のファイル（.cache/terrain.pkl）を読み込むモジュールを、小さな地形で読み込む（なければ、あとで .cache/ を探さない）。"""
  original, recursion = paths.TERRAIN, sys.getrecursionlimit()
  with tempfile.TemporaryDirectory() as tmp:
    toy = Path(tmp) / "terrain.pkl"
    toy.write_bytes(pickle.dumps({"kind": TOY_KIND, "height": TOY_HEIGHT, "rivers": []}))
    paths.TERRAIN = toy
    try:
      import build_world
      import lines
      import roads
      import sea
      import vectorize
    finally:
      paths.TERRAIN = original
      sys.setrecursionlimit(recursion)  # vectorize は、読み込むときに再帰の上限を上げる（ほかのテストに持ち込まない）
  return build_world, lines, roads, sea, vectorize


build_world, lines, roads, sea, vectorize = import_with_toy_terrain()
