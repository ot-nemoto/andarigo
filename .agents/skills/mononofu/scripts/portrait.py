"""立ち絵候補の書き出しと測定範囲の比較。合否は検品者が記録する。"""

import argparse
import re
from pathlib import Path
from shutil import copyfile


def export(source, name, out):
  from PIL import Image

  if not re.fullmatch(r"(female|male)-[0-9]{2,}-[a-z0-9]+(-[a-z0-9]+)*", name):
    raise ValueError("人物IDは female-110-chidorizasa などの形式で指定してください")
  reference = Path(__file__).resolve().parents[1] / "assets/red-butterfly-352.webp"
  with Image.open(source) as image, Image.open(reference) as sample:
    w, h = image.size
    if image.format != "PNG" or image.mode != "RGBA" or w < 352 or 3 * w != 2 * h:
      raise ValueError("幅352以上、縦横比2対3のRGBA PNGが必要です")
    bounds = image.getchannel("A").getbbox()
    if not bounds or bounds[1] == 0 or bounds[3] != h:
      raise ValueError("上端の透明余白と下端の人物を確認してください")
    out.mkdir(parents=True, exist_ok=False)
    copyfile(source, out / f"{name}.png")
    for width in (352, 176):
      size = (width, width * 3 // 2)
      target = out / f"{name}-{width}.webp"
      image.resize(size, Image.Resampling.LANCZOS).save(target, quality=94, method=6)
      with Image.open(target) as result:
        if result.size != size or result.mode != "RGBA" or result.getchannel("A").getbbox() is None:
          raise ValueError(f"出力の寸法・透過を確認してください {target}")
        pair = Image.new("RGB", (2 * width, size[1]), "#eeeae4")
        for i, portrait in enumerate((sample.convert("RGBA").resize(size), result)):
          pair.paste(portrait, (i * width, 0), portrait)
        pair.save(out / f"compare-{width}.png")


def interval(value):
  low, separator, high = value.partition(":")
  a, b = int(low), int(high if separator else low)
  if not 0 < a <= b <= 352:
    raise argparse.ArgumentTypeError("幅は1〜352の昇順で指定してください")
  return a, b


def bounds(widths, index):
  face = widths[0]
  body = widths[index]
  return body[0] / face[1], body[1] / face[0]


def ratios(reference, candidate):
  for i, label in enumerate(("肩", "胴"), 1):

    a, b = bounds(reference, i)
    c, d = bounds(candidate, i)
    print(f"{label}幅÷顔幅  基準 {a:.4f}〜{b:.4f}  候補 {c:.4f}〜{d:.4f}  差 {(c / b - 1):+.4%}〜{(d / a - 1):+.4%}")


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  commands = parser.add_subparsers(dest="cmd", required=True)
  make = commands.add_parser("export")
  make.add_argument("source", type=Path)
  make.add_argument("name")
  make.add_argument("out", type=Path)
  compare = commands.add_parser("ratios", description="352版の幅をpxで指定。推定値は下限:上限。")
  for key in ("reference", "candidate"):
    compare.add_argument("--" + key, required=True, nargs=3, type=interval, metavar=("顔", "肩", "胴"))
  args = parser.parse_args()
  if args.cmd == "export":
    export(args.source, args.name, args.out)
  else:
    ratios(args.reference, args.candidate)
