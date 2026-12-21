"""地形のマス目（STEP px ごと）と、地図の座標の行き来。

マス目の原点（左上のマスの角）は (x0, y0)。地図の全体は、最初に見せる範囲（0〜1600、0〜1000）より広く、
北海道・南西諸島のあたりはマイナスの座標になる（#695）。
"""

import math

STEP = 2


class Grid:
  def __init__(self, x0=0, y0=0):
    self.x0, self.y0 = x0, y0

  def cx(self, i):
    """列 i のマスの中心の x。"""
    return self.x0 + i * STEP + 1

  def cy(self, j):
    """行 j のマスの中心の y。"""
    return self.y0 + j * STEP + 1

  def cell(self, x, y):
    """地図の座標 (x, y) があるマス（列, 行）。"""
    return math.floor((x - self.x0) / STEP), math.floor((y - self.y0) / STEP)
