"""道の長さ（km）を、移動に使う行動回数に換算して roads.json / sea.json に書き足す。

半日に進む距離を 1 回とする（移動の半日＝行動回数。端数は四捨五入。#673 で 1 日分から半日分にして、道のりを倍にした）。
- 街道: 徒歩で半日 18km（1 日 36km、約 9 里）。最低 1 回
- 霊場への道: 山道なので半日 10km（1 日 20km）。最低 1 回
- 航路: 帆船で半日 35km（1 日 70km）。乗り降りがあるので最低 4 回。
  内海の島づたいの短い渡り（SHORT）だけは、途中に町を足しても旅が長くならないよう、最低 2 回（#883）
"""

import json
import math

import paths

LAND_KM, TRAIL_KM, SEA_KM, SEA_MIN = 18, 10, 35, 4
SHORT_MIN = 2
SHORT = [("鞆", "能島"), ("能島", "湯築"), ("鞆", "塩飽"), ("塩飽", "勝瑞")]


def days(km, per_day):
  """km を 1 行動（半日）に進む距離で割って四捨五入（round の偶数への丸めは使わない）。"""
  return math.floor(km / per_day + 0.5)


def land(km):
  return max(1, days(km, LAND_KM))


def trail(km):
  return max(1, days(km, TRAIL_KM))


def sea(km, least=SEA_MIN):
  return max(least, days(km, SEA_KM))


def main():
  with open(paths.ROADS, encoding="utf-8") as f:
    roads = json.load(f)
  for r in roads:
    r["actions"] = (trail if r["kind"] == "trail" else land)(r["km"])
  with open(paths.ROADS, "w", encoding="utf-8") as f:
    json.dump(roads, f, ensure_ascii=False, indent=1)
  with open(paths.SEA, encoding="utf-8") as f:
    routes = json.load(f)
  for r in routes:
    r["actions"] = sea(r["km"], SHORT_MIN if (r["from"], r["to"]) in SHORT else SEA_MIN)
  with open(paths.SEA, "w", encoding="utf-8") as f:
    json.dump(routes, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
  main()
