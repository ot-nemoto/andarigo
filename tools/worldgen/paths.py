"""地図づくりの置き場所。途中のファイルは .cache/ に置く（リポジトリには入れない）。"""

import pickle
from pathlib import Path

DIR = Path(__file__).resolve().parent
REPO = DIR.parent.parent
CACHE = DIR / ".cache"
TERRAIN = CACHE / "terrain.pkl"  # 地形のマス目・高さ・川の線（terrain.py）
ROADS = CACHE / "roads.json"  # 陸路と霊場への道（roads.py）
SEA = CACHE / "sea.json"  # 航路（sea.py）
LINES = CACHE / "lines.json"  # 絵図に描く道の線（lines.py）
BASE_SVG = CACHE / "map-base.svg"  # ベースの地図（vectorize.py）


def terrain():
  """地形のファイル（kind: マス目 [y][x] → 地形の名前、height、rivers、origin: マス目の原点）。"""
  with open(TERRAIN, "rb") as f:
    return pickle.load(f)


def kind():
  """地形のマス目（2px 単位、[y][x] → 地形の名前）と、そのマス目と地図の座標の行き来（grid.Grid）。"""
  from grid import Grid

  data = terrain()
  return data["kind"], Grid(*data.get("origin", (0, 0)))
