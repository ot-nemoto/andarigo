"""表（places・names・lore と、このファイルの表）と .cache/ の道から world/map.json を作り、ベースの地図を置く。

使い方: python build_world.py（先に make.py の手前の手順で .cache/ を作っておく）
"""

import json
import math
import shutil

import japan
import paths
from lore import AREAS, DUNGEON_EN, SEA_TOWNS, SEAS, TEXT
from names import NAMES
from places import DUNGEONS, LABEL, TOWNS

kind, G = paths.kind()

# 地形のマス → 物の怪の地形（道の地形の割合に使う）
TERRAIN = {
  "plain": "plain",
  "steppe": "plain",
  "savanna": "plain",
  "beach": "plain",
  "river": "plain",
  "forest": "forest",
  "taiga": "forest",
  "jungle": "jungle",
  "desert": "desert",
  "badland": "desert",
  "wetland": "wetland",
  "marshwater": "wetland",
  "tundra": "snow",
  "snowcap": "snow",
  "ice": "snow",
  "mount": "mountain",
  "hill": "mountain",
  "volcano": "volcano",
  "lava": "volcano",
}

# 町の名前 → (ID, 絵文字, 地域＝国)
TOWN_INFO = {
  "十三湊": ("tosaminato", "⚓", "陸奥"),
  "酒田": ("sakata", "⚓", "出羽"),
  "米沢": ("yonezawa", "🏯", "出羽"),
  "黒川": ("kurokawa", "🏯", "陸奥"),
  "江戸": ("edo", "🏯", "武蔵"),
  "鹿島": ("kashima", "⛩️", "常陸"),
  "館山": ("tateyama", "⚓", "安房"),
  "小田原": ("odawara", "🏯", "相模"),
  "甲府": ("kofu", "🏯", "甲斐"),
  "長野": ("nagano", "⛩️", "信濃"),
  "深志": ("fukashi", "🏯", "信濃"),
  "木曽福島": ("kiso_fukushima", "🏯", "信濃"),
  "飛騨高山": ("hida_takayama", "🏯", "飛騨"),
  "宇都宮": ("utsunomiya", "🏯", "下野"),
  "厩橋": ("mayabashi", "🏯", "上野"),
  "駿府": ("sumpu", "🏯", "駿河"),
  "浜松": ("hamamatsu", "🏯", "遠江"),
  "清洲": ("kiyosu", "🏯", "尾張"),
  "宇治山田": ("ujiyamada", "⛩️", "伊勢"),
  "大島": ("oshima", "⚓", "伊豆"),
  "神津島": ("kozushima", "⚓", "伊豆"),
  "三宅島": ("miyakejima", "⚓", "伊豆"),
  "八丈島": ("hachijojima", "⚓", "伊豆"),
  "春日山": ("kasugayama", "🏯", "越後"),
  "金沢": ("kanazawa", "🛕", "加賀"),
  "七尾": ("nanao", "⚓", "能登"),
  "一乗谷": ("ichijodani", "🏯", "越前"),
  "敦賀": ("tsuruga", "⚓", "越前"),
  "京都": ("kyoto", "🏛️", "山城"),
  "安土": ("azuchi", "🏯", "近江"),
  "大坂": ("osaka", "🛕", "摂津"),
  "今井町": ("imaicho", "🛕", "大和"),
  "備前福岡": ("bizen_fukuoka", "🏯", "備前"),
  "富田": ("toda", "🏯", "出雲"),
  "広島": ("hiroshima", "🏯", "安芸"),
  "山口": ("yamaguchi", "🏯", "周防"),
  "勝瑞": ("shozui", "🏯", "阿波"),
  "鞆": ("tomo", "⚓", "備後"),
  "洲本": ("sumoto", "⚓", "淡路"),
  "能島": ("noshima", "⚓", "伊予"),
  "塩飽": ("shiwaku", "⚓", "讃岐"),
  "湯築": ("yuzuki", "🏯", "伊予"),
  "岡豊": ("oko", "🏯", "土佐"),
  "中村": ("nakamura", "🏯", "土佐"),
  "博多": ("hakata", "⚓", "筑前"),
  "隈本": ("kumamoto", "🏯", "肥後"),
  "豊後府内": ("funai", "🏯", "豊後"),
  "鹿児島": ("kagoshima", "🏯", "薩摩"),
  "種子島": ("tanegashima", "⚓", "大隅"),
  "松前": ("matsumae", "⚓", "蝦夷"),
  "余市": ("yoichi", "⚓", "蝦夷"),
  "厚岸": ("akkeshi", "⚓", "蝦夷"),
  "名瀬": ("naze", "⚓", "奄美"),
  "那覇": ("naha", "⚓", "琉球"),
  "今帰仁": ("nakijin", "🏯", "琉球"),
}
# 口入れ屋の規模（高札の依頼の枠の数）。どの町にも書く（都 6、港や大きな町 5、ふつうの町 4、小さな町 3）
QUESTS_PER_DAY = {
  "十三湊": 3,
  "酒田": 4,
  "米沢": 3,
  "黒川": 4,
  "江戸": 5,
  "鹿島": 4,
  "館山": 4,
  "小田原": 5,
  "甲府": 4,
  "長野": 3,
  "深志": 4,
  "木曽福島": 3,
  "飛騨高山": 3,
  "宇都宮": 4,
  "厩橋": 3,
  "駿府": 5,
  "浜松": 4,
  "清洲": 4,
  "宇治山田": 4,
  "大島": 3,
  "神津島": 3,
  "三宅島": 3,
  "八丈島": 3,
  "春日山": 4,
  "金沢": 4,
  "七尾": 4,
  "一乗谷": 3,
  "敦賀": 5,
  "京都": 6,
  "安土": 4,
  "大坂": 5,
  "今井町": 3,
  "備前福岡": 4,
  "富田": 4,
  "広島": 4,
  "山口": 4,
  "勝瑞": 3,
  "鞆": 4,
  "洲本": 3,
  "能島": 3,
  "塩飽": 3,
  "湯築": 4,
  "岡豊": 3,
  "中村": 3,
  "博多": 5,
  "隈本": 4,
  "豊後府内": 4,
  "鹿児島": 4,
  "種子島": 3,
  "松前": 4,
  "余市": 3,
  "厚岸": 3,
  "名瀬": 3,
  "那覇": 5,
  "今帰仁": 3,
}
# 霊場の名前 → (ID, 地域)
DUNGEON_INFO = {
  "八甲田山": ("hakkoda", "陸奥"),
  "平泉": ("hiraizumi", "陸奥"),
  "日光": ("nikko", "下野"),
  "筑波山": ("tsukuba", "常陸"),
  "戸隠山": ("togakushi", "信濃"),
  "位山": ("kuraiyama", "飛騨"),
  "富士山": ("fuji", "駿河・甲斐"),
  "秋葉山": ("akiba", "遠江"),
  "白山": ("hakusan", "加賀"),
  "石動山": ("sekidozan", "能登"),
  "熊野": ("kumano", "紀伊"),
  "黄泉比良坂": ("yomotsu_hirasaka", "出雲"),
  "剣山": ("tsurugi", "阿波"),
  "石鎚山": ("ishizuchi", "伊予"),
  "阿蘇山": ("aso", "肥後"),
}
# 開放した町（もののふが行ける範囲）。ほかの町は地図に出すが、道（陸路・航路・霊場への道）は出さず、行けない。
# 少しずつ開放していく（今は坂東・東山・東海・北陸・畿内・中国・四国・九州と、大海の島。#336・#767・#809・#828・#834・#847・#851・#860・#861・#871・#872・#883・#885）
OPEN = [
  *("江戸", "小田原", "甲府", "長野", "駿府", "浜松", "清洲", "宇治山田"),
  *("大島", "神津島", "三宅島", "八丈島"),
  *("京都", "安土", "大坂", "今井町"),
  *("宇都宮", "厩橋"),
  *("深志", "木曽福島", "飛騨高山"),
  *("敦賀", "一乗谷", "金沢", "春日山"),
  *("鹿島", "館山", "七尾"),
  *("備前福岡", "富田", "広島", "山口"),
  "鞆",  # #872
  *("勝瑞", "洲本", "湯築", "岡豊"),
  *("能島", "塩飽"),  # #883
  "中村",  # #885
  *("博多", "隈本", "豊後府内", "鹿児島", "種子島"),
]
# 始まりの町（甲府からは始めない）。後の 4 つは、新しく加わる人が東に固まらないように足した（#836）
STARTS = ["江戸", "小田原", "長野", "京都", "大坂", "宇都宮", "深志"]
# 両端の町を開放していても、閉じておく道（(町, 町)。map.json の道に closed: true を書く）。
# 宇治山田〜江戸の航路は #336 で閉じ、#347 で開けた。#665 で大島を通る 2 本の航路に分けた
CLOSED: list[tuple[str, str]] = []


def pid(name):
  return TOWN_INFO[name][0] if name in TOWN_INFO else DUNGEON_INFO[name][0]


BAND = 40  # 道の両側この幅（px）の地形を、その道の「土地」とみなす


def terrain_mix(path):
  """道とその両側 BAND px の地形を数え、割合（%）の多い順に返す（10% 未満は捨てる）。"""
  cells = set()
  for (ax, ay), (bx, by) in zip(path, path[1:]):
    n = max(1, int(math.hypot(bx - ax, by - ay) // 4))
    for t in range(n + 1):
      x, y = ax + (bx - ax) * t / n, ay + (by - ay) * t / n
      for dx in range(-BAND, BAND + 1, 4):
        for dy in range(-BAND, BAND + 1, 4):
          if dx * dx + dy * dy <= BAND * BAND:
            cells.add(((math.floor(x) + dx) // 4, (math.floor(y) + dy) // 4))
  count = {}
  for cx, cy in cells:
    x, y = cx * 4 + 2, cy * 4 + 2
    i, j = G.cell(x, y)
    if 0 <= i < len(kind[0]) and 0 <= j < len(kind):
      k = TERRAIN.get(kind[j][i])
      if k:
        count[k] = count.get(k, 0) + 1
  total = sum(count.values()) or 1
  mix = sorted(((k, round(100 * v / total)) for k, v in count.items()), key=lambda kv: -kv[1])
  return [[k, v] for k, v in mix if v >= 10] or [["plain", 100]]


def build_places():
  """町と霊場（world/map.json の places）。表（places.py・names.py・lore.py と、このファイルの表）から作る。"""
  area_of = {member: aid for aid, _, _, members in AREAS for member in members}
  area_of |= {town: sid for sid, towns in SEA_TOWNS.items() for town in towns}  # 海域の町（#669）
  places = []
  for name, x, y in TOWNS:
    tid, emoji, region = TOWN_INFO[name]
    places.append(
      {
        "id": tid,
        "type": "town",
        "name": name,
        "en": tid.replace("_", " ").title(),
        "alias": NAMES[name],
        "area": area_of[name],
        "region": region,
        "emoji": emoji,
        "text": TEXT[name],
        "pos": [x, y],
      }
      | {"quests_per_day": QUESTS_PER_DAY[name]}
      | ({"label": LABEL[name]} if name in LABEL else {})
    )
  for name, x, y in DUNGEONS:
    did, region = DUNGEON_INFO[name]
    places.append(
      {
        "id": did,
        "type": "dungeon",
        "name": name,
        "en": DUNGEON_EN[name],
        "area": area_of[name],
        "region": region,
        "pos": [x, y],
      }
      | ({"label": LABEL[name]} if name in LABEL else {})
    )
  return places


def main():
  places = build_places()
  roads = []
  with open(paths.LINES, encoding="utf-8") as f:
    lines = {(r["from"], r["to"]): r["path"] for r in json.load(f)}

  def drawn(r):
    """絵図に描く線（lines.py が引いた線。なければ、計算の線）。"""
    return [[round(x), round(y)] for x, y in lines.get((r["from"], r["to"]), r["path"])]

  with open(paths.ROADS, encoding="utf-8") as f:
    land_roads = json.load(f)
  for r in land_roads:
    kind_ = "land" if r["kind"] == "road" else "trail"
    roads.append(
      {
        "from": pid(r["from"]),
        "to": pid(r["to"]),
        "distance": r["actions"],
        "kind": kind_,
        "terrain": terrain_mix(r["path"]),
        "path": drawn(r),
      }
    )
  with open(paths.SEA, encoding="utf-8") as f:
    sea_routes = json.load(f)
  sea_of = {frozenset((pid(a), pid(b))): sid for sid, _, _, routes in SEAS for a, b in routes}
  for r in sea_routes:
    ends = frozenset((pid(r["from"]), pid(r["to"])))
    if ends not in sea_of:  # 航路は、どれかの海域に入れる（#347）
      raise SystemExit(f"航路 {r['from']}〜{r['to']} の海域が SEAS にありません")
    roads.append(
      {
        "from": pid(r["from"]),
        "to": pid(r["to"]),
        "distance": r["actions"],
        "kind": "sea",
        "sea": sea_of[ends],
        "terrain": [["sea", 100]],
        "path": drawn(r),
      }
    )
  missing_routes = set(sea_of) - {frozenset((r["from"], r["to"])) for r in roads if r["kind"] == "sea"}
  if missing_routes:  # 書き間違いで、海域の航路が抜けないように
    raise SystemExit(f"SEAS に、航路のない組があります: {sorted(sorted(m) for m in missing_routes)}")
  closed = {frozenset((pid(a), pid(b))) for a, b in CLOSED}
  for r in roads:
    if frozenset((r["from"], r["to"])) in closed:
      r["closed"] = True
  missing = closed - {frozenset((r["from"], r["to"])) for r in roads}
  if missing:  # 書き間違いで、閉じたつもりの道が開かないように
    raise SystemExit(f"CLOSED に、道のない組があります: {sorted(sorted(m) for m in missing)}")

  areas = [{"id": aid, "name": n, "en": en} for aid, n, en, _ in AREAS]
  seas = [{"id": sid, "name": n, "en": en} for sid, n, en, _ in SEAS]
  mp = {
    "areas": areas,
    "seas": seas,
    "open": [pid(n) for n in OPEN],
    "starts": [pid(n) for n in STARTS],
    "layout": {"size": [japan.W, japan.H], "bounds": list(japan.BOUNDS), "background": "map-base.svg"},
    "places": places,
    "roads": roads,
  }
  # 道の線（path）や小さな一覧は 1 行にまとめて読みやすくする
  inline = {}
  for group in (areas, seas):  # 地方・海域は 1 つ 1 行
    for i, area in enumerate(group):
      token = f"@@{len(inline)}@@"
      inline[token] = json.dumps(area, ensure_ascii=False, separators=(", ", ": "))
      group[i] = token
  for obj in places + roads:
    for key in ("pos", "terrain", "path"):
      if key in obj:
        token = f"@@{len(inline)}@@"
        inline[token] = json.dumps(obj[key], ensure_ascii=False, separators=(",", ":"))
        obj[key] = token
  text = json.dumps(mp, ensure_ascii=False, indent=1)
  for token, value in inline.items():
    text = text.replace(f'"{token}"', value)
  with open(paths.REPO / "world" / "map.json", "w", encoding="utf-8") as f:
    f.write(text + "\n")
  shutil.copy(paths.BASE_SVG, paths.REPO / "world" / "map-base.svg")
  print(f"  町・霊場 {len(places)}、道 {len(roads)}")


if __name__ == "__main__":
  main()
