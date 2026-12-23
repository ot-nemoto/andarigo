"""マス目の絵を、色の表を使う PNG にする（確かめる用の画像。land.py・terrain.py）。"""

import struct
import zlib


def write(path, w, h, rows, palette):
  """PNG を書き出し、(バイト数, 色数) を返す。rows は 1 画素 1 バイト（palette の番号）の行で、同じ行を縦に 2 回ずつ書く
  （1 マスが 2×2 画素）。palette は {(赤, 緑, 青): 番号}。"""
  assert len(palette) <= 256, len(palette)
  raw = b"".join(b"\x00" + r + b"\x00" + r for r in rows)

  def chunk(t, data):
    c = struct.pack(">I", len(data)) + t + data
    return c + struct.pack(">I", zlib.crc32(t + data) & 0xFFFFFFFF)

  plte = b"".join(bytes(c) for c in sorted(palette, key=palette.get))
  png = (
    b"\x89PNG\r\n\x1a\n"
    + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 3, 0, 0, 0))
    + chunk(b"PLTE", plte)
    + chunk(b"IDAT", zlib.compress(raw, 9))
    + chunk(b"IEND", b"")
  )
  with open(path, "wb") as f:
    f.write(png)
  return len(png), len(palette)
