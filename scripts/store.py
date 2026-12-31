"""もののふの名簿（world/roster.json）と、もののふの状態・口入れ屋の高札（.state/）の読み書き。
rpg.py（毎日の実行）と website.py（サイトの書き出し）の両方から使う。

もののふは名簿に書いて投入する（登録・引退の操作はない。#328）。名前・二つ名・絵は名簿から読み、
状態（.state/heroes/<id>.json）はもののふの ID で持つ。名簿を直せば、次に読んだときから名前や絵が変わる。"""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

import common
import game
import world as W

ROSTER_PATH = common.ROOT / "world" / "roster.json"
HERO_DIR = common.ROOT / ".state" / "heroes"
# 全員で共有する、町ごとの口入れ屋の高札（依頼は行動の前の糶で決まる）
GUILD_PATH = common.ROOT / ".state" / "guild.json"
# 加わったもののふと、これまでの名前（ID → 名前の一覧。最後が今の名前）。状態のファイルが消えたもののふを
# 新しく加わったと取り違えないためと、名前を変えたあとも日誌に残る前の名前を今の名前で出すため
MEMBERS_PATH = common.ROOT / ".state" / "members.json"
MAX_HEROES = 150  # 同時に冒険できるもののふの数（名簿の行の数）
NAME_WIDTH_MAX = 8  # 名前の表示幅（全角 = 2）
TITLE_WIDTH_MAX = W.TITLE_WIDTH_MAX  # 二つ名の表示幅（「〜の」まで含める）
HERO_ID = re.compile(r"h[1-9][0-9]*")
# もののふの絵（#374）。立ち絵は幅 176・352 の 2 枚（{名前}-{幅}.webp）、背景は 1 枚（{名前}.webp）
IMG_DIR = common.ROOT / "assets" / "img"
PORTRAIT_WIDTHS = (176, 352)
IMG_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
ROSTER_KEYS = {"id", "name", "title", "portrait", "background", "start"}
NAME_MARKS = (
  "・",
  "/",
)  # 日誌で名前の区切りに使う文字（何人かで戦った日誌は「A・Bで○○に挑んだ」、出来事の区切りは「 / 」）


def hero_state_path(hero_id: str) -> Path:
  return HERO_DIR / f"{hero_id}.json"


def full_name(hero: dict) -> str:
  """二つ名＋名前（サイトに出す）。"""
  return f"{hero.get('title', '')}{hero['name']}"


def roster_errors(world: dict, data) -> list[str]:
  """名簿の誤りの一覧（空なら問題なし）。"""
  rows = data.get("heroes") if isinstance(data, dict) else None
  if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
    return ['roster.json は {"heroes": [{id, name, title, portrait, background, start}, ...]} の形にしてください']
  errors = []
  ids, names, portraits = set(), set(), set()
  for i, row in enumerate(rows, 1):
    hid = row.get("id")
    where = f"roster.json の {i} 行目（{hid}）"
    if set(row) - ROSTER_KEYS:
      errors.append(f"{where}: 知らない項目があります: {', '.join(sorted(set(row) - ROSTER_KEYS))}")
    if not isinstance(hid, str) or not HERO_ID.fullmatch(hid):
      errors.append(f"{where}: id は h1・h2 … の形にしてください")
    elif hid in ids:
      errors.append(f"{where}: id が重なっています")
    else:
      ids.add(hid)
    name, title = row.get("name"), row.get("title")
    if not isinstance(name, str) or not name.strip() or name != name.strip() or not name.isprintable():
      errors.append(f"{where}: name を書いてください（前後の空白や制御文字は使えません）")
    elif any(c in name for c in NAME_MARKS):
      errors.append(f"{where}: name に {'・'.join(NAME_MARKS)} は使えません（日誌で名前を区切るのに使うため）")
    else:
      if common.width(name) > NAME_WIDTH_MAX:
        errors.append(
          f"{where}: name の表示幅は {NAME_WIDTH_MAX} まで（全角 {NAME_WIDTH_MAX // 2} 文字）にしてください"
        )
      if name in names:
        errors.append(f"{where}: name「{name}」が重なっています")
      names.add(name)
    if "title" not in row:  # 書かなければ、もとの能力で決まる二つ名（game.hero_titles）
      pass
    elif not isinstance(title, str) or not title.isprintable() or title != title.strip():
      errors.append(f"{where}: title（手で付ける二つ名）は文字列にしてください（二つ名なしなら空の文字列）")
    elif common.width(title) > TITLE_WIDTH_MAX:
      errors.append(
        f"{where}: title の表示幅は {TITLE_WIDTH_MAX} まで（全角 {TITLE_WIDTH_MAX // 2} 文字）にしてください"
      )
    if "start" in row and (not isinstance(row["start"], str) or row["start"] not in world["towns"]):
      errors.append(f"{where}: start（最初の町）は、開放した町の ID にしてください（例: edo）")
    errors += image_errors(where, row, portraits)
  if len(rows) > MAX_HEROES:
    errors.append(f"roster.json: もののふは {MAX_HEROES} 人までです（今は {len(rows)} 人）")
  return errors


def portrait_files(name: str) -> list[Path]:
  return [IMG_DIR / "portraits" / f"{name}-{w}.webp" for w in PORTRAIT_WIDTHS]


def background_file(name: str) -> Path:
  return IMG_DIR / "backgrounds" / f"{name}.webp"


def foreground_file(name: str) -> Path:
  """背景と組になる、立ち絵の手前に重ねるオブジェクトの絵（#399）。"""
  return IMG_DIR / "foregrounds" / f"{name}.webp"


def image_errors(where: str, row: dict, portraits: set) -> list[str]:
  """名簿の行の portrait（立ち絵）・background（背景）の誤り。どちらも書かなくてよい（書かなければ絵を出さない）が、
  background だけは書けない。
  立ち絵はもののふごとに違うものにする（portraits に、前の行で使った立ち絵を足していく）。"""
  errors = []
  if "portrait" in row:
    name = row["portrait"]
    if not isinstance(name, str) or not IMG_NAME.fullmatch(name) or not all(p.is_file() for p in portrait_files(name)):
      errors.append(f"{where}: portrait は assets/img/portraits/ にある立ち絵の名前にしてください（例: male-01-matsu）")
    elif name in portraits:
      errors.append(f"{where}: portrait「{name}」がほかのもののふと重なっています")
    else:
      portraits.add(name)
  if "background" in row:
    name = row["background"]
    if "portrait" not in row:  # 背景は立ち絵の後ろに敷くので、背景だけでは出せない
      errors.append(f"{where}: background は portrait と一緒に書いてください")
    elif (
      not isinstance(name, str)
      or not IMG_NAME.fullmatch(name)
      or not (background_file(name).is_file() and foreground_file(name).is_file())
    ):
      errors.append(
        f"{where}: background は assets/img/backgrounds/ と assets/img/foregrounds/ にある背景の名前にしてください"
        "（例: 01-pine-crane）"
      )
  return errors


def load_roster(world: dict, path: Path | None = None) -> list[dict]:
  """名簿の行（名簿の順）。二つ名（title）は、書いていなければ、もとの能力で決まる名を入れる（game.hero_titles）。
  誤りがあれば SystemExit。"""
  path = path or ROSTER_PATH
  try:
    data = json.loads(path.read_text(encoding="utf-8"))
  except FileNotFoundError:
    raise SystemExit(f"{path} がありません") from None
  except json.JSONDecodeError as e:
    raise SystemExit(f"{path} が JSON として読めません（マージ衝突などを確認してください）: {e}") from e
  errors = roster_errors(world, data)
  if errors:
    raise SystemExit("名簿に誤りがあります:\n" + "\n".join(f"  - {e}" for e in errors))
  rows = data["heroes"]
  titles = game.hero_titles(world, rows)
  return [row | {"title": titles[row["id"]]} for row in rows]


def stray_states(roster: list[dict]) -> list[str]:
  """状態があるのに名簿にないもののふの ID（名簿から行を消した。引退はないので、消さずに戻してもらう）。"""
  listed = {row["id"] for row in roster}
  found = sorted(p.stem for p in HERO_DIR.glob("*.json")) if HERO_DIR.is_dir() else []
  return [hid for hid in found if hid not in listed]


def load_members() -> dict[str, list[str]]:
  """加わったもののふの ID → これまでの名前（最後が今の名前）。まだ記録がなければ（#328 より前の状態）、
  状態のファイルから作る（そのときのもののふは、加わったものとして扱う）。"""
  try:
    data = json.loads(MEMBERS_PATH.read_text(encoding="utf-8"))
  except FileNotFoundError:
    data = None
  except json.JSONDecodeError as e:
    raise SystemExit(f"{MEMBERS_PATH} が JSON として読めません（マージ衝突などを確認してください）: {e}") from e
  if data is not None:
    heroes = data.get("heroes") if isinstance(data, dict) else None
    if not isinstance(heroes, dict) or not all(
      isinstance(v, list) and all(isinstance(n, str) for n in v) for v in heroes.values()
    ):
      raise SystemExit(f'{MEMBERS_PATH} は {{"heroes": {{ID: [名前, ...]}}}} の形にしてください')
    return heroes
  members = {}
  for path in sorted(HERO_DIR.glob("*.json")) if HERO_DIR.is_dir() else []:
    try:  # 壊れた状態でも、加わったことは記録する（読めないことは、毎日の実行がもののふごとに知らせる）
      name = json.loads(path.read_text(encoding="utf-8")).get("name")
    except (OSError, ValueError, AttributeError):
      name = None
    members[path.stem] = [name] if isinstance(name, str) and name else []
  return members


def save_members(members: dict[str, list[str]]) -> None:
  MEMBERS_PATH.parent.mkdir(parents=True, exist_ok=True)
  MEMBERS_PATH.write_text(json.dumps({"heroes": members}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def record_names(members: dict[str, list[str]], roster: list[dict], joined: set[str]) -> None:
  """加わったもののふ（joined）の今の名前を、これまでの名前の最後に足す（同じなら足さない）。"""
  for row in roster:
    if row["id"] in joined:
      names = members.setdefault(row["id"], [])
      if not names or names[-1] != row["name"]:
        names.append(row["name"])


def renamer(members: dict[str, list[str]], roster: list[dict]):
  """日誌などの文章で、前の名前を今の名前にする関数。名前は、行の頭・「・」・空白のあとから「・」か「で」の前まで
  （何人かで戦った日誌の「A・Bで○○に挑んだ」）の、まるごと一致するものだけを置き換える（「太郎」で「太郎丸」は変えない）。
  前の名前が、別のもののふの前の名前か今の名前と同じなら、どちらか分からないので置き換えない。"""
  current = {row["id"]: row["name"] for row in roster}
  owners: dict[str, set] = {}
  for hid, names in members.items():
    for name in names:
      owners.setdefault(name, set()).add(hid)
  old = {}
  for name, hids in owners.items():
    (hid,) = hids if len(hids) == 1 else (None,)
    if hid in current and name != current[hid] and name not in current.values():
      old[name] = current[hid]
  if not old:
    return lambda text: text
  pattern = re.compile(
    r"(?<![^\s・])(" + "|".join(re.escape(n) for n in sorted(old, key=len, reverse=True)) + r")(?=・|で)"
  )
  return lambda text: pattern.sub(lambda m: old[m.group(1)], text)


def apply_roster(world: dict, row: dict, state: dict, rename=None) -> None:
  """名簿の名前を状態に移す。rename（renamer の関数）があれば、日誌などに残る前の名前も今の名前にする
  （前の形式で何人かで戦った日誌には、ほかのもののふの名前も入るので、全員に当てる）。"""
  state["name"] = row["name"]
  if rename:
    for entry in state.get("journal") or []:
      entry["text"] = rename(entry["text"])
    if state.get("last"):
      state["last"]["events"] = [rename(e) for e in state["last"]["events"]]
    if state.get("inbox"):
      state["inbox"] = [rename(e) for e in state["inbox"]]


def new_state(world: dict, row: dict) -> dict:
  """名簿に足したもののふの、最初の状態。名簿に start（最初の町）があれば、その町から始める（#855。なければ game.start_town）。"""
  state = game.new_state(world, row["id"], row["name"])
  if "start" in row:
    state.update(place=row["start"], home_town=row["start"])
  apply_roster(world, row, state)
  return state


def current_entries(world: dict, roster: list[dict] | None = None) -> list[tuple[dict, dict]]:
  """名簿のもののふの今の状態（冒険は進めない。名簿の順）。状態がまだないもののふ（次の毎日の実行で加わる）は飛ばす。
  名前は名簿のものにし、日誌の前の名前も今の名前で出す（毎日の実行の前でも、名簿のとおりに見える）。"""
  roster = load_roster(world) if roster is None else roster
  members = load_members()
  record_names(members, roster, {row["id"] for row in roster if hero_state_path(row["id"]).exists()})
  rename = renamer(members, roster)
  entries = []
  for row in roster:
    path = hero_state_path(row["id"])
    if path.exists():
      state = game.load_state(world, path, row["id"], row["name"])
      apply_roster(world, row, state, rename)
      entries.append((row, state))
  return entries


def auction_ok(auction) -> bool:
  """保存した糶の結果（game.auction_for_slot の guild["auction"]）の形が正しいか。"""
  if not isinstance(auction, dict) or not isinstance(auction.get("date"), str):
    return False
  try:
    date.fromisoformat(auction["date"])
  except ValueError:
    return False
  return (
    type(auction.get("slot")) is int
    and isinstance(auction.get("bidders"), list)
    and all(isinstance(auction.get(k), dict) for k in ("won", "notes", "parties"))
    and isinstance(auction.get("trips", {}), dict)  # #806 より前の糶にはない
    and all(isinstance(v, list) for v in auction["notes"].values())
    and all(
      isinstance(p, dict) and isinstance(p.get("members"), list) and isinstance(p.get("names"), dict)
      for p in auction["parties"].values()
    )
  )


def load_guild(path: Path | None = None) -> dict:
  """町ごとの口入れ屋の高札（日をまたいで持ち越す）。前の形式（受けられた依頼の一覧だけ）なら、新しく貼り直す。
  シーズン・大物・主の項目（前の形式）は捨てる。"""
  path = path or GUILD_PATH
  try:
    data = json.loads(path.read_text(encoding="utf-8"))
  except FileNotFoundError:
    return game.new_guild()
  except json.JSONDecodeError as e:
    raise SystemExit(f"{path} が JSON として読めません（マージ衝突などを確認してください）: {e}") from e
  if not isinstance(data, dict) or not isinstance(data.get("towns"), dict):
    return game.new_guild()
  guild = {
    **game.new_guild(),
    **{k: v for k, v in data.items() if k not in ("season", "elite_kills", "awake", "levels")},
  }
  # レベル制のころ（master の v0.6.0）の依頼の ★ は、読むときに捨てる（サイトは張り出しを待たずに作るため。#572）
  for entries in guild["towns"].values():
    for e in entries if isinstance(entries, list) else []:
      if isinstance(e, dict):
        game.drop_rank(e)
  # 糶の結果（#610）。形が崩れていたら捨てる（行動のバッチが糶をやり直す）
  if not auction_ok(guild.get("auction")):
    guild.pop("auction", None)
  # 地方ごとの討たれた大物の数（主が目覚める数）。形が崩れていたら、その地方は 0 から数え直す
  areas = guild.get("areas") if isinstance(guild.get("areas"), dict) else {}
  guild["areas"] = {
    k: {**v, "elites": v["elites"] if type(v.get("elites")) is int and v["elites"] >= 0 else 0}
    for k, v in areas.items()
    if isinstance(v, dict)
  }
  for v in guild["areas"].values():  # 主ごとの、最後に目覚めた日（#828。前の形式にはない）
    if "bosses" in v:
      woke = v["bosses"] if isinstance(v["bosses"], dict) else {}
      v["bosses"] = {b: x for b, x in woke.items() if isinstance(x, str)}
  return guild


def save_guild(guild: dict) -> None:
  """高札を保存する（毎日コミットするので、差分が読みやすいよう依頼 1 件を 1 行にする）。"""
  one = lambda v: json.dumps(v, ensure_ascii=False, separators=(",", ":"))  # noqa: E731
  towns = ",\n".join(
    f" {one(t)}: [\n" + ",\n".join(f"  {one(e)}" for e in es) + "\n ]" for t, es in guild.get("towns", {}).items()
  )
  head = {k: v for k, v in guild.items() if k != "towns"}
  text = "{\n" + "".join(f" {one(k)}: {one(v)},\n" for k, v in head.items()) + ' "towns": {\n' + towns + "\n }\n}\n"
  GUILD_PATH.parent.mkdir(parents=True, exist_ok=True)
  GUILD_PATH.write_text(text, encoding="utf-8")
