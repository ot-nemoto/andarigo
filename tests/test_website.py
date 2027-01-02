import ast
import copy
import json
import re
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta
from html import escape
from html.parser import HTMLParser
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import common  # noqa: E402
import game  # noqa: E402
import rpg  # noqa: E402
import store  # noqa: E402
import training  # noqa: E402
import view  # noqa: E402
import website  # noqa: E402

WORLD = rpg.load_world()
DAY = date(2026, 12, 1)


def party(n=3, days=5):
  """n 人のもののふを、口入れ屋を共有して days 日進める。(entries, guild, 最後の日)"""
  entries = [
    ({"id": f"h{i}", "name": f"もののふ{i}"}, game.new_state(WORLD, f"h{i}", f"もののふ{i}")) for i in range(1, n + 1)
  ]
  guild = game.new_guild()
  for k in range(days):
    for _, state in entries:
      game.advance(WORLD, state, DAY + timedelta(days=k), None, guild)
    game.duel_ranking(WORLD, [st for _, st in entries], DAY + timedelta(days=k))
  return entries, guild, DAY + timedelta(days=days - 1)


class Links(HTMLParser):
  def __init__(self):
    super().__init__()
    self.hrefs = []

  def handle_starttag(self, tag, attrs):
    if tag == "a":
      self.hrefs.append(dict(attrs).get("href"))


class SiteTest(unittest.TestCase):
  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.out = Path(tmp.name) / "site"

  def test_pages_are_written_and_links_resolve(self):
    entries, guild, today = party()
    written = website.write_site(WORLD, entries, today, guild, self.out)
    rels = {p.relative_to(self.out).as_posix() for p in written}
    self.assertEqual(
      rels,
      {
        "index.html",
        "map.html",
        "ranking.html",
        "heroes.html",
        "guild.html",
        "monsters.html",
        "skills.html",
        "guide.html",
        "training.html",
        "towns.html",
        "cards.json",
        "heroes/h1.html",
        "heroes/h2.html",
        "heroes/h3.html",
      },
    )
    self.assertEqual(
      json.loads((self.out / "cards.json").read_text(encoding="utf-8")),
      {h["id"]: website.hero_card(WORLD, h, s) for h, s in entries},
    )
    for path in written:  # サイトの中のリンクは、すべて書き出したファイルを指す
      parser = Links()
      parser.feed(path.read_text(encoding="utf-8"))
      for href in parser.hrefs:
        if href.startswith("#"):  # 同じページの中の移動（手引きの項目へのボタン）は、その id があること
          self.assertIn(f'id="{href[1:]}"', path.read_text(encoding="utf-8"), f"{path.name} → {href}")
          continue
        target = (path.parent / href.split("#")[0]).resolve()
        self.assertTrue(target.is_file(), f"{path.name} → {href}")

  def test_every_page_has_the_icon_colored_by_version(self):
    """ブラウザのアイコン（#663）: どのページにも入り、版に dev が入れば藍（開発・手元）、そうでなければ朱（本番）。
    ヘッダーも、開発・手元だけ色を変える（#949）。"""
    entries, guild, today = party()
    for version, color in (("v0.7.0", "#b91c1c"), ("v0.8.0-dev", "#1d5fa8"), ("dev", "#1d5fa8")):
      with self.subTest(version=version), mock.patch.object(website, "VERSION", version):
        written = website.write_site(WORLD, entries, today, guild, self.out)
        want = website.favicon_link(version)
        self.assertIn(color.replace("#", "%23"), want)
        for path in written:
          if path.name in ("map.html", "cards.json"):  # 絵図へ移す案内のページと、簡易ステータスの中身
            continue
          html = path.read_text(encoding="utf-8")
          self.assertIn(want, html, path.name)
          self.assertIn('<header class="dev">' if "dev" in version else "<header>", html, path.name)

  def test_icon_is_the_moon_hill_and_road_in_a_gold_frame(self):
    """アイコンは、角丸の地・月・丘・道の絵（assets/icon/tsukimichi.svg）・金の縁取りを、この順に重ねた SVG（#663）。"""
    svg = website.favicon("v0.7.0")
    root = ET.fromstring(svg)
    self.assertEqual(root.get("viewBox"), "0 0 32 32")
    ns = "{http://www.w3.org/2000/svg}"
    self.assertEqual([e.tag.removeprefix(ns) for e in root], ["rect", "circle", "path", "path", "rect"])
    rects = root.findall(f"{ns}rect")
    self.assertEqual([r.get("fill") for r in rects], ["#b91c1c", "none"])
    self.assertEqual(rects[1].get("stroke"), website.ICON_FRAME)
    paths = ET.fromstring(website.ICON_ART.read_text(encoding="utf-8")).findall(f"{ns}path")
    self.assertEqual(len(paths), 2)
    for path in paths:
      self.assertIn(path.get("d"), svg)
    self.assertNotEqual(website.favicon("dev"), svg)  # 色だけ違う

  def test_site_rejects_a_training_cache_inside_the_output(self):
    self.out.mkdir()
    link = self.out / "linked-training.json"
    link.symlink_to(self.out.parent / "training.json")
    for cache in (self.out / "training.json", link):
      with (
        self.subTest(cache=cache),
        mock.patch.object(sys, "argv", ["website.py", str(self.out), "--training-cache", str(cache)]),
        mock.patch.object(training, "cached_report") as load,
        self.assertRaises(SystemExit),
      ):
        website.main()
      load.assert_not_called()

  def test_site_is_written_without_a_skill_power_file(self):
    """スキルの強さの結果がない・壊れているときも、公開は止めない（#821）。"""
    broken = self.out.parent / "skill-power.json"
    broken.write_text("{")
    for path in (self.out.parent / "none.json", broken):
      argv = ["website.py", str(self.out), "--skill-power", str(path)]
      with (
        self.subTest(path=path),
        mock.patch.object(sys, "argv", argv),
        mock.patch.object(training, "cached_report", return_value=None),
        mock.patch.object(website.store, "current_entries", return_value=[]),
      ):
        self.assertEqual(website.main(), 0)
      self.assertIn("まだ測っていません", (self.out / "skills.html").read_text(encoding="utf-8"))

  def test_out_dir_is_rebuilt(self):
    website.write_site(WORLD, [], DAY, {}, self.out)
    (self.out / "old.html").write_text("x")
    website.write_site(WORLD, [], DAY, {}, self.out)
    self.assertFalse((self.out / "old.html").exists())
    self.assertIn("まだもののふがいません", (self.out / "heroes.html").read_text(encoding="utf-8"))

  def test_does_not_delete_other_directories(self):
    other = self.out.parent / "other"
    other.mkdir()
    (other / "keep.txt").write_text("x")
    for out in (other, rpg.common.ROOT, rpg.common.ROOT / "heroes", rpg.common.ROOT / ".state", rpg.common.ROOT.parent):
      with self.assertRaises(SystemExit):
        website.write_site(WORLD, [], DAY, {}, out)
    self.assertTrue((other / "keep.txt").exists())
    self.assertTrue((rpg.common.ROOT / "world" / "map.json").exists())
    (other / "keep.txt").unlink()  # 空のディレクトリには書き出せる
    website.write_site(WORLD, [], DAY, {}, other)
    self.assertTrue((other / "index.html").exists())

  def test_shown_day_is_the_last_advanced_day(self):
    entries, _, last = party(2, 3)
    self.assertEqual(website.shown_day(entries), last)
    entries[0][1]["last_date"] = None  # まだ進めていないもののふがいても、最後に進めた日
    self.assertEqual(website.shown_day(entries), last)

  def test_map_is_inline_svg_without_hero_marks(self):
    entries, _, today = party(1, 1)
    website.write_site(WORLD, entries, today, {}, self.out)
    html = (self.out / "index.html").read_text(encoding="utf-8")
    svg = html[html.index("<svg") : html.index("</svg>") + 6]
    root = ET.fromstring(svg)  # 正しい SVG として埋め込まれている
    self.assertEqual(list(root.iter("{http://www.w3.org/2000/svg}a")), [])  # 地図に名札（リンク）は出さない
    self.assertIsNone(root.find('.//{http://www.w3.org/2000/svg}g[@class="hero"]'))
    self.assertNotIn("街道と霊場", html)  # 見出しは出さない。凡例は地図の枠の外（#698）
    self.assertLess(html.index('<div id="map">'), html.index('<div class="map-legend">'))  # 凡例は枠の下
    legend = html[html.index('<div class="map-legend">') :]
    for label in ("町", "霊場", "陸路", "航路", "霊場への道", "移動にかかる行動回数"):
      self.assertIn(f"</svg>{label}</span>", legend)
    self.assertNotIn("もののふがいる場所", html)
    self.assertNotIn("まだ入れない", svg)
    self.assertNotIn("もののふの居場所", html)  # 地図のページにもののふの一覧は出さない（もののふのページで見る）
    self.assertNotIn('href="heroes/h1.html"', html)

  def test_guild_board_puts_party_quests_first(self):
    """町ごとの高札は大物・主が先、あとは高札に並んでいる順。高札のデータの順は変えない（#389）。★ は出さない（#558）。"""
    entries, guild, today = party(4, 3)
    before = copy.deepcopy(guild)
    html = website.build_guild(WORLD, entries, today, guild)
    self.assertEqual(guild, before)
    for town, es in guild["towns"].items():
      card = html.split(f'<div class="card board" id="{town}">')[1].split("</table>")[0]
      shown = re.findall(r'<tr data-f="(\w+)"', card)
      party_first = sorted(es, key=lambda e: e.get("type") not in game.PARTY_TYPES)
      self.assertEqual(shown, ["party" if e["type"] in game.PARTY_TYPES else e["type"] for e in party_first], town)
      for e in es:
        self.assertIn(f'<td class="num">{e["reward"]["gold"]}文</td>', card)
    self.assertNotIn("★", html.split("<main")[1].split("</main>")[0])

  def test_guild_until_shows_only_deadlines(self):
    """期限の列は、受付中の依頼の、受けられる最後の行動の日と刻だけ。受付終了と引受済（負けた主の最後の日も。#806）は「—」（#929）。"""
    guild = game.new_guild()
    guild["areas"] = {"bando": {"elites": 3}}
    game.refresh_guild(WORLD, guild, DAY)
    boss = next(e for e in guild["towns"]["kofu"] if e.get("type") == "boss")
    # 日付ではなく、張り出しの回で比べる（#612）
    end = game.last_open_tick(WORLD, boss)
    day, nth = game.tick_date(WORLD, end)
    until = f"{day} {'午酉子卯'[nth]}の刻まで"  # 3 行動ごとに張り出すので、その前の行動は 3・6・9・12 回目
    self.assertEqual(website.guild_status(WORLD, boss, DAY, start=DAY)[1], f"第 {(day - DAY).days + 1} 日{until[10:]}")
    for k, label, text in ((-1, "受付中", until), (0, "受付中", until), (1, "受付終了", "—")):
      badge, shown = website.guild_status(WORLD, boss, *game.tick_date(WORLD, end + k))
      self.assertIn(f"<span>{label}</span>", badge)
      self.assertIn(">？</span>", badge)  # だれも受けていないので、アイコンは「？」
      self.assertEqual(shown, text)
    for status in ("held", "done", "failed"):
      boss.update(status=status, holder=["h1"])
      for k in (-1, 0, 1):
        badge, shown = website.guild_status(WORLD, boss, *game.tick_date(WORLD, end + k))
        self.assertIn("<span>引受済</span>", badge)
        self.assertEqual(shown, "—")

  def test_guild_shows_who_took_todays_quests(self):
    entries, guild, today = party(4, 3)
    html = website.build_guild(WORLD, entries, today, guild)
    taken = [e for es in guild["towns"].values() for e in es if e["status"] != "open"]
    self.assertTrue(taken)
    self.assertEqual(html.count("<span>引受済</span>"), len(taken))  # 受付中と同じ形の札（#929）
    rows = re.findall(
      r'<td class="state"><div class="badge (\w+)">.*?</td><td class="until( none)?">([^<]+)</td></tr>', html
    )
    self.assertEqual(len(rows), sum(len(es) for es in guild["towns"].values()))
    for css, none, until in rows:  # 期限があるのは、受付中だけ
      self.assertEqual((css == "open", not none), (until != "—", until != "—"))
    self.assertNotIn("stamp", html)
    self.assertNotIn("heroes/", html.split("<main")[1])  # 受けたもののふの名前の文字は出さない（#389・#927）
    self.assertNotIn("滞在中", html)
    total = sum(len(es) for es in guild["towns"].values())
    self.assertEqual(html.count("<tr data-f="), total)
    self.assertNotIn("町ごとに決まった数の依頼", html)  # 説明文は出さない
    self.assertNotIn('data-town="', html)  # 町の絞り込みはない
    self.assertEqual(html.count('class="chip" data-f='), len(website.QUEST_KINDS))  # 討伐・配達・大物・主で絞り込める
    self.assertIn('class="chip" data-f="party"', html)
    self.assertIn('data-tab="bando" aria-selected="true" tabindex="0">坂東</button>', html)  # 地方のタブ
    self.assertIn('id="panel-bando"', html)
    self.assertNotIn('id="panel-ou"', html)  # 開放した町のない地方のタブは出さない
    for town in WORLD["towns"]:  # 町の名前に英語名を添える
      p = WORLD["places"][town]
      self.assertIn(f'{p["name"]} <span class="en">{p["en"]}</span>', html)
      # 町ごとの高札は、対応する地方のタブにある
      panel = html[html.index(f'id="panel-{p["area"]}"') :]
      panel = panel[: panel.index("</section>")]
      self.assertIn(f'<div class="card board" id="{town}">', panel)
    e = next(e for es in guild["towns"].values() for e in es if e["status"] == "open")
    end, nth = game.tick_date(WORLD, game.last_open_tick(WORLD, e))
    self.assertIn(f"{end} {'午酉子卯'[nth]}の刻まで", html)  # 受付中の依頼には、受けられる最後の刻を出す（#612・#931）

  def test_taken_quests_show_the_face_of_the_taker(self):
    """「引受済」の札に、受けたもののふの顔アイコンを付ける（終わった依頼・失敗した依頼も。押すと立ち絵が開く。#927）。"""
    heroes = {h["id"]: h for h in store.load_roster(WORLD)[:2]}
    a, b = heroes
    guild = game.new_guild()
    game.refresh_guild(WORLD, guild, DAY)
    e = next(e for es in guild["towns"].values() for e in es)
    for status in ("held", "done", "failed"):
      e.update(status=status, holder=a)
      badge = f'<div class="badge taken">{website.face(heroes[a])}<span>引受済</span></div>'
      self.assertEqual(website.guild_status(WORLD, e, DAY, 0, heroes)[0], badge, status)
    self.assertEqual(website.guild_status(WORLD, {**e, "holder": [a, b]}, DAY, 0, heroes)[0].count('class="face"'), 2)
    # 名簿にいない人・立ち絵のない人なら、アイコンは「？」。受付中の依頼も
    for entry, known in (
      ({**e, "holder": "h999"}, heroes),
      (e, {a: {"id": a, "name": "x"}}),
      ({**e, "holder": None}, heroes),
    ):
      self.assertIn(">？</span><span>引受済</span>", website.guild_status(WORLD, entry, DAY, 0, known)[0])
    opened = website.guild_status(WORLD, {**e, "status": "open", "holder": None}, DAY, 0, heroes)[0]
    self.assertIn(">？</span><span>受付中</span>", opened)
    page = website.build_guild(WORLD, [(h, {}) for h in heroes.values()], DAY, guild)
    self.assertEqual(page.count('<a class="face"'), 1)
    self.assertIn(website.PORTRAIT_ZOOM, page)  # 押すと立ち絵を大きく見せる
    self.assertIn(website.PORTRAIT_ZOOM_JS, page)

  def test_guild_page_for_a_later_day_than_the_board(self):
    entries, guild, today = party(2, 2)
    before = dict(guild["refreshed"])
    later = today + timedelta(days=WORLD["season"]["quest_open_days"] + 2)
    html = website.build_guild(WORLD, entries, later, guild)
    self.assertNotIn("受付終了", html)  # その日の朝の高札に貼り替えて見せる
    self.assertIn("<span>受付中</span>", html)
    self.assertEqual(guild["refreshed"], before)  # 元の高札は変えない
    e = {"posted": (today - timedelta(days=10)).isoformat(), "status": "open"}
    self.assertIn("受付終了", website.guild_status(WORLD, e, today)[0])

  def test_first_page_is_the_map(self):
    """ホームはなくして、最初のページ（index.html）は絵図（#261）。"""
    html = website.build_map(WORLD)
    self.assertIn("<title>絵図 | Andarigo</title>", html)
    self.assertIn('<h1><a href="index.html"><svg class="site-title" role="img" aria-label="Andarigo" ', html)
    self.assertIn('<a href="index.html" class="on">絵図</a><a href="ranking.html">番付</a>', html)  # メニューの最初
    self.assertIn("<h2>諸国絵図</h2>", html)
    self.assertNotIn("ホーム", html)
    self.assertNotIn("map.html", html)  # メニューに地図のページはない

  def test_map_starts_at_the_view_and_can_show_the_whole_map(self):
    """最初は今の範囲を見せ、「全体」で北海道・沖縄までの地図の全体、「戻す」で最初の範囲（#695）。"""
    html = website.build_map(WORLD)
    self.assertIn('<button id="zhome" class="wide" title="最初の範囲に戻す">戻す</button>', html)
    self.assertIn('<button id="zall" class="wide" title="北海道・沖縄まで、地図の全体を見せる">全体</button>', html)
    self.assertIn("data-full=", html)
    self.assertIn("svg.dataset.full", website.MAP_JS)

  def test_map_can_hide_costs_and_names(self):
    """絵図の右上のボタンで、行動回数の札と町・霊場の名前を出し分ける（初めは両方出す。#338）。"""
    html = website.build_map(WORLD)
    self.assertIn('<button id="tcost" class="wide" aria-pressed="true"', html)
    self.assertIn('<button id="tname" class="wide" aria-pressed="true"', html)
    self.assertIn("#map.no-cost .road-cost,#map.no-name .place-name{display:none}", html)
    self.assertIn("['tcost','no-cost'],['tname','no-name'],['ticon','no-icon']", html)
    # 印は、消すと点に替わる。印は透明にして残し、マウスで説明が出る範囲を変えない（#888）
    self.assertIn('<button id="ticon" class="wide" aria-pressed="true"', html)
    self.assertIn("#map.no-icon .place-icon{opacity:0}#map.no-icon .place-dot{display:inline}", html)
    self.assertIn('class="road-cost"', html)
    self.assertIn('class="place-name"', html)
    self.assertNotIn("localStorage", html)  # 切り替えた状態は覚えない

  def test_only_map_buttons_use_the_wide_class(self):
    """クラス wide の規則は、絵図のボタン（.zoom button.wide。文字に合った幅にする）だけ。全ページで CSS を共有するので、
    ほかの規則があると、絵図のボタンも広がる（#497）。"""
    css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", website.build_map(WORLD), re.S))
    selectors = [r.split("{")[0] for r in re.findall(r"[^{}]+\{[^{}]*\}", css)]
    wide = [x.strip() for sel in selectors for x in sel.split(",") if re.search(r"\.wide(?![\w-])", x)]
    self.assertTrue(wide)
    self.assertTrue(all(x.startswith(".zoom button") for x in wide), wide)

  def test_old_map_page_moves_to_the_first_page(self):
    """前の地図のページ（map.html）は、絵図（index.html）へ移すだけのページにする（ブックマークを 404 にしない）。"""
    self.assertIn('<meta http-equiv="refresh" content="0;url=index.html">', website.MOVED_MAP)
    self.assertIn('<a href="index.html">絵図</a>', website.MOVED_MAP)

  def test_hero_pages_link_to_the_previous_and_next_heroes(self):
    """もののふのページの左右のボタンは、一覧と同じ順の前後へ。端は最初・最後につなぐ。1 人なら出さない（#388）。"""
    entries, guild, today = party(3, 1)
    website.write_site(WORLD, entries, today, guild, self.out)
    pages = {i: (self.out / "heroes" / f"h{i}.html").read_text() for i in (1, 2, 3)}
    for i, (p, n) in {1: (3, 2), 2: (1, 3), 3: (2, 1)}.items():
      self.assertIn(f'<a class="hn-side prev" href="h{p}.html" aria-label="前: もののふ{p}">', pages[i])
      self.assertIn(f'<a class="hn-side next" href="h{n}.html" aria-label="次: もののふ{n}">', pages[i])
      self.assertIn('<svg viewBox="0 0 24 24" aria-hidden="true"><polyline', pages[i])  # 矢印はアイコン（#394）
      self.assertNotIn("‹", pages[i])
    heroes = (self.out / "heroes.html").read_text()
    self.assertLess(heroes.index("heroes/h1.html"), heroes.index("heroes/h2.html"))  # 一覧も同じ順
    one, guild, today = party(1, 1)
    self.assertNotIn('class="hn-side', website.build_hero(WORLD, *one[0]))
    website.write_site(WORLD, one, today, guild, self.out)
    self.assertNotIn('class="hn-side', (self.out / "heroes" / "h1.html").read_text())

  def test_hero_portraits(self):
    """名簿に立ち絵があれば、もののふのページ（176×264）に、背景に重ねて出す（#374）。
    一覧には、立ち絵を切り抜いた顔アイコンを出す（#909）。"""
    entries, _, today = party(2, 2)
    (h1, s1), (h2, s2) = entries[:2]
    h1 = {**h1, "portrait": "female-13-tsuru", "background": "moon-fuji"}
    h2 = {k: v for k, v in h2.items() if k not in ("portrait", "background")}
    por = "img/portraits/female-13-tsuru"
    html = website.build_heroes(WORLD, [(h1, s1), (h2, s2)], today)
    x, y = website.face_centers()["female-13-tsuru"]  # 顔の中央が、丸の中央より 8px 右に来る（#911・#913）
    name = escape(store.full_name(h1))
    self.assertIn(  # 顔を押すと立ち絵を大きく見て、名前を押すとページへ移る（#915）
      f'<div><a class="face" href="{por}-352.webp" style="--fill:#b9c3ea;--rim:#23318f"'
      f' data-hero="{h1["id"]}" data-bg="img/backgrounds/moon-fuji.webp"'
      f' data-name="{name}" aria-label="{name}の立ち絵を大きく見る">'
      f'<img src="{por}-176.webp" alt="" width="176" height="264" loading="lazy"'
      f' style="left:{(55 - x) / 94:.1%};top:{(47 - y) / 94:.1%}"></a>'
      f'<a class="name" href="heroes/{h1["id"]}.html">{name}</a></div>',
      html,
    )
    # 立ち絵がなければ空の丸（押せない）
    self.assertIn(f'<div><span class="face"></span><a class="name" href="heroes/{h2["id"]}.html">', html)
    bg = "../img/backgrounds/moon-fuji.webp"
    large = website.portrait(h1, 1)
    self.assertIn(f'<div class="hp-head">{large}<div>', website.build_hero(WORLD, h1, s1))
    # 背景に立ち絵を重ね、大きく見るリンクは幅 352 の立ち絵
    self.assertTrue(large.startswith(f'<a class="por por-l" href="../{por}-352.webp" '), large)
    self.assertIn(f'style="background-image:url({bg})" data-bg="{bg}"', large)
    self.assertIn(f'data-name="{name}" aria-label="{name}の立ち絵を大きく見る">', large)
    self.assertEqual(large.count('width="176" height="264"'), 1)
    # 飾りの画像なので alt は空（名前は aria-label）
    self.assertEqual((large.count("<img "), large.count('alt=""')), (1, 1))
    self.assertTrue(large.endswith("</a>"))
    self.assertIn(f'srcset="../{por}-176.webp 1x, ../{por}-352.webp 2x"', large)  # 高解像度の画面には 352
    self.assertNotIn('<a class="por', website.build_hero(WORLD, h2, s2))
    # 背景がなければ、立ち絵だけを出す
    only = website.build_hero(WORLD, {**h2, "portrait": "male-01-matsu"}, s2)
    self.assertIn('<a class="por por-l" href="../img/portraits/male-01-matsu-352.webp" data-name=', only)
    self.assertNotIn("backgrounds/", only)

  def test_every_background_has_face_colors(self):
    """顔アイコンの色は、背景の絵のすべてにあり、縁の色はどれも違う（#937）。"""
    names = {p.stem for p in (website.store.IMG_DIR / "backgrounds").glob("*.webp")}
    self.assertEqual(set(website.FACE_COLORS), names)
    self.assertEqual(set(store.BACKGROUNDS.values()), names)  # 能力ごとの背景（#939）
    self.assertEqual(list(store.BACKGROUNDS), list(website.B.STATS))
    self.assertEqual(len({rim for _, rim in website.FACE_COLORS.values()}), len(names))

  def test_every_portrait_has_a_face_center(self):
    """すべての立ち絵に顔の中央の位置があり、切り抜く四角が絵からはみ出さない（#911）。"""
    names = {p.name.removesuffix("-176.webp") for p in (store.IMG_DIR / "portraits").glob("*-176.webp")}
    centers = website.face_centers()
    self.assertEqual(set(centers), names)
    half, right = website.FACE_SIZE / 2, website.FACE_RIGHT
    for name, (x, y) in centers.items():
      self.assertTrue(half <= x - right <= 176 - half and half <= y <= 264 - half, (name, x, y))

  def test_portrait_zoom(self):
    """立ち絵のあるページにだけ、立ち絵を大きく見るモーダルを置く（もののふのページと一覧。#376・#915）。"""
    entries, _, today = party(1, 1)
    (h1, s1) = entries[0]
    with_por = {**h1, "portrait": "female-13-tsuru", "background": "moon-fuji"}
    for html in (website.build_hero(WORLD, with_por, s1), website.build_heroes(WORLD, [(with_por, s1)], today)):
      self.assertEqual(html.count('<dialog id="pz"'), 1)
      self.assertIn(website.PORTRAIT_ZOOM_JS, html)
    for html in (website.build_hero(WORLD, h1, s1), website.build_heroes(WORLD, [(h1, s1)], today)):
      self.assertNotIn('<dialog id="pz"', html)
      self.assertNotIn(website.PORTRAIT_ZOOM_JS, html)
    # 名前に記号があっても、属性を壊さない
    odd = {**with_por, "name": '"><b>悪'}
    for html in (website.build_hero(WORLD, odd, s1), website.build_heroes(WORLD, [(odd, s1)], today)):
      self.assertNotIn('"><b>悪', html)
      self.assertIn('data-name="&quot;&gt;&lt;b&gt;悪"', html)

  def test_site_until_the_reset_game_starts(self):
    """初期化したあと、始まる朝の 6 時まで、どのページにも始まる日を出し、口入れ屋に高札を出さない（#893）。"""
    current = {"number": 1, "start": DAY + timedelta(days=1)}
    entries = [({"id": "h1", "name": "アリス", "title": ""}, game.new_state(WORLD, "h1", "アリス"))]

    def site(day, hour):
      now = datetime(day.year, day.month, day.day, hour, 30, tzinfo=common.JST)
      with (
        mock.patch.object(website, "datetime", mock.Mock(now=lambda tz: now)),
        mock.patch.object(website.season, "load", lambda: current),
        mock.patch.object(website.store, "load_guild", game.new_guild),
        mock.patch.object(website.store, "current_entries", lambda world: entries),
        mock.patch.object(website.training, "cached_report", lambda *a: None),
        mock.patch.object(sys, "argv", ["website.py", str(self.out)]),
        mock.patch("sys.stdout"),
      ):
        self.assertEqual(website.main(), 0)
      return {p.name: p.read_text(encoding="utf-8") for p in self.out.rglob("*.html") if p.name != "map.html"}

    notice = website.start_notice(current["start"])
    for day, hour in ((DAY, 13), (current["start"], 3)):  # 0〜6 時は、まだ始まっていない
      pages = site(day, hour)
      self.assertEqual([n for n, text in pages.items() if text.count(notice) != 1], [])
      self.assertNotIn("受付中", pages["guild.html"])
    pages = site(current["start"], 6)
    self.assertFalse(any(notice in text for text in pages.values()))
    self.assertIn("受付中", pages["guild.html"])
    self.assertFalse(any('class="notice"' in text for text in pages.values()))
    normal = pages["guild.html"]
    self.assertEqual(normal, website.build_guild(WORLD, [], current["start"], game.new_guild(), current))
    current |= {"speed": 2, "since": current["start"]}  # 速く進めるゲーム（開発）でも、速さは知らせない（#907）
    pages = site(current["start"], 6)
    # まだ張り出していない日の高札は、ゲームが張り出すもの（環境の印を付けた種。#917）と同じ
    seeded = {**WORLD, "seed": website.season.seed(current)}
    self.assertEqual(pages["guild.html"], website.build_guild(seeded, [], current["start"], game.new_guild(), current))
    self.assertNotEqual(pages["guild.html"], normal)
    self.assertFalse(any('class="notice"' in text for text in pages.values()))

  def test_portrait_files_are_copied_and_resolve(self):
    """書き出したサイトに絵をコピーし、一覧ともののふのページの画像がどれもある（#374）。"""
    entries, guild, today = party()
    rows = store.load_roster(WORLD)
    entries = [({**h, "portrait": r["portrait"], "background": r["background"]}, s) for (h, s), r in zip(entries, rows)]
    website.write_site(WORLD, entries, today, guild, self.out)
    self.assertFalse((self.out / "img" / "README.md").exists())  # 絵の説明はサイトに出さない
    pages = [self.out / "heroes.html", *(self.out / "heroes" / f"{h['id']}.html" for h, _ in entries)]
    found = 0
    for path in pages:
      text = path.read_text(encoding="utf-8")
      for ref in re.findall(r'(?:src="|href="|data-bg="|url\(|, )([^"),]*\.webp)', text):
        self.assertTrue((path.parent / ref.split(" ")[0]).resolve().is_file(), (path, ref))
        found += 1
    # 一覧 3（顔アイコンとモーダルの立ち絵・背景。#915）＋ページ 5（立ち絵 3・背景 2）。
    # 立ち絵の href（大きく見る）と、背景の data-bg も数える
    self.assertGreaterEqual(found, len(entries) * 8)

  def test_pie_and_terrain_shares(self):
    shares = website.terrain_shares(WORLD["monsters"], WORLD["road_info"][("fukashi", "nagano")]["monsters"])
    # map.json の道の地形の重みの割合を、多い順に出す
    road = next(r for r in website.W.load_raw()["map"]["roads"] if {r["from"], r["to"]} == {"fukashi", "nagano"})
    total = sum(w for _, w in road["terrain"])
    want = sorted(((t, w / total) for t, w in road["terrain"]), key=lambda x: -x[1])
    self.assertEqual([t for t, _ in shares], [t for t, _ in want])
    for (_, got), (t, x) in zip(shares, want):
      self.assertAlmostEqual(got, x, msg=t)
    svg = website.pie_svg(shares)
    self.assertEqual(svg.count("<path"), len(shares))
    for t, x in shares:  # 地形の名前と割合を title に出す
      self.assertIn(f"<title>{website.W.TERRAIN_NAMES[t]} {website.share_text(x)}</title>", svg)
    self.assertIn("<title>森 38%</title>", svg)  # 表示の形（名前・空白・整数の %）
    one = website.pie_svg([("plain", 1.0)])  # 1 つだけなら円
    self.assertIn("<circle", one)
    self.assertNotIn("<path", one)

  def test_guild_before_anyone_played(self):
    html = website.build_guild(WORLD, [], DAY, game.new_guild())
    self.assertIn("<span>受付中</span>", html)
    self.assertNotIn("引受済</span>", html)
    for p in (WORLD["places"][t] for t in WORLD["towns"]):
      self.assertIn(p["name"], html)

  def test_names_are_escaped(self):
    hero = {"id": "h1", "name": "<b>&悪</b>"}
    state = game.new_state(WORLD, "h1", hero["name"])
    for html in (
      website.build_ranking(WORLD, [(hero, state)], DAY),
      website.build_hero(WORLD, hero, state),
    ):
      self.assertNotIn("<b>&悪", html)
      self.assertIn("&lt;b&gt;&amp;悪", html)


class PagesTest(unittest.TestCase):
  """新しい決まり（能力・スキル・型・総当たりの番付）のページ。"""

  def test_ranking_follows_the_round_robin(self):
    entries, _, today = party(4, 2)
    for _, s in entries:
      self.assertIsNotNone(s["duel"])
    html = website.build_ranking(WORLD, entries, today)
    order = [h["id"] for h, _ in view.duel_table(entries)]
    ranks = [s["duel"]["rank"] for _, s in view.duel_table(entries)]
    self.assertEqual(ranks, sorted(ranks))
    positions = [html.index(f'href="heroes/{hid}.html"') for hid in order]
    self.assertEqual(positions, sorted(positions))  # 番付の順に並ぶ
    # 見出しの段は手引きと同じ: ページの名前 → 項目 → 表（項目はどれも同じ大きさ。#742・#763）
    self.assertEqual(re.findall(r"<h2>(.+?)</h2>", html), ["番付"])
    self.assertIn("<b>卯の刻</b>", html)
    heads = ["総当たりの番付", "依頼達成数", "大物・主の討伐数", "型ごとの討伐数", "地方ごとの討伐数"]
    self.assertEqual(re.findall(r"<h3>([^<]+)</h3>", html), heads)
    quests, foes = (html.split(f"<h3>{t}</h3>")[1].split("<h3>")[0] for t in heads[1:3])
    self.assertEqual(re.findall(r'<h4 class="sub">([^<]+)</h4>', quests), ["討伐", "配達", "護衛"])
    self.assertEqual(re.findall(r'<h4 class="sub">([^<]+)</h4>', foes), ["大物", "主"])
    # 役割はなくした（#776）。スキルは出さない（#744）
    self.assertIn('<th>もののふ</th><th class="num">勝敗</th>', html)
    self.assertNotIn("スキル", html.split("<main")[1])  # 上のメニューの「スキル」は除く
    for h, _ in entries:
      self.assertIn(f'{escape(store.full_name(h))}</a></td><td class="num">', html)
    for gone in ("これまでの記録", "物の怪討伐数", "学んだ特性"):
      self.assertNotIn(gone, html)
    self.assertNotIn("もののふ全員がほかの全員と", html)  # 決まりの説明は出さない（#763）
    # 目次から、出ている見出しのすべてに飛べる（#763）
    links = re.findall(r'<a class="pill" href="#([^"]+)">([^<]+)</a>', html)
    self.assertEqual(links, re.findall(r'<div class="card" id="([^"]+)"><h3>([^<]+)</h3>', html))
    self.assertEqual([h for _, h in links], heads)
    self.assertNotIn("<th>型</th>", html)
    for t in WORLD["season"]["types"].values():  # もののふには型を出さない
      self.assertNotIn(t["name"], html)
      self.assertNotIn(t["name"], website.build_heroes(WORLD, entries, today))

  def test_ranking_shows_slain_rankings(self):
    """型ごと・地方ごとの討伐数の番付（#598）: 討伐の内訳と同じ数え方。0 体の人と、だれも倒していない地方は出さない。"""
    entries = [({"id": f"h{i}", "name": f"も{i}"}, game.new_state(WORLD, f"h{i}", f"も{i}")) for i in range(1, 4)]
    entries[0][1]["slain"] = {"wild_boar": 5, "sea_monk": 1}
    entries[1][1]["slain"] = {"wild_boar": 2}
    html = website.build_ranking(WORLD, entries, DAY)
    types, places = WORLD["season"]["types"], WORLD["areas"] | WORLD.get("seas", {})
    by_type, by_place = view.slain_rankings(WORLD, entries)
    self.assertEqual([t for t, *_ in by_type], [t["monster_name"] for t in types.values()])
    breakdown = {s["id"]: view.slain_breakdown(WORLD, s) for _, s in entries}
    seen = [p for p in places if any(dict(bp).get(p) for _, bp in breakdown.values())]
    self.assertEqual([t for t, *_ in by_place], [places[p]["name"] for p in seen])  # 倒したところだけ
    for title in ("型ごとの討伐数", "地方ごとの討伐数"):  # 見出しのすぐ下にカードを並べる（説明は出さない。#742）
      self.assertIn(f'<h3>{title}</h3><div class="grid"><div><h4 class="sub">', html)
    section = html.split("<h3>型ごとの討伐数</h3>")[1]
    for (title, key, _), k in zip(by_type + by_place, [*types, *seen], strict=True):
      for _, s in entries:  # 討伐の内訳と同じ数
        bt, bp = breakdown[s["id"]]
        self.assertEqual(key(s), (dict(bt) | dict(bp)).get(k, 0))
      self.assertEqual(f'<h4 class="sub">{title}</h4>' in section, any(key(s) for _, s in entries))
    boar = types[WORLD["monsters"]["wild_boar"]["type"]]["monster_name"]
    card = section.split(f'<h4 class="sub">{boar}</h4>')[1].split("</div>")[0]
    self.assertIn('href="heroes/h1.html"', card)
    self.assertIn('href="heroes/h2.html"', card)
    self.assertNotIn('href="heroes/h3.html"', card)  # 0 体は出さない
    self.assertLess(card.index("heroes/h1.html"), card.index("heroes/h2.html"))
    empty = [({"id": "h1", "name": "も1"}, game.new_state(WORLD, "h1", "も1"))]
    quiet = website.build_ranking(WORLD, empty, DAY)
    self.assertIn("<h3>型ごとの討伐数</h3>", quiet)
    self.assertNotIn("地方ごとの討伐数", quiet)  # 見出しがなければ、目次にも出さない（#763）

  def test_ranking_shows_the_total_record(self):
    """番付の表に、その日と通算の勝敗・勝率を出す。団体戦は出さない（#597）。"""
    entries = [({"id": f"h{i}", "name": f"も{i}"}, game.new_state(WORLD, f"h{i}", f"も{i}")) for i in range(1, 4)]
    states = [s for _, s in entries]
    game.duel_ranking(WORLD, states, DAY)
    game.duel_ranking(WORLD, states, DAY + timedelta(days=1))
    html = website.build_ranking(WORLD, entries, DAY + timedelta(days=1))
    self.assertIn('<th class="num">通算の勝敗</th><th class="num">通算の勝率</th>', html)
    for s in states:
      r, d = s["record"], s["duel"]
      self.assertIn(f"{d['wins']} 勝 {d['losses']} 敗", html)
      self.assertIn(f"{r['duel_wins']} 勝 {r['duel_losses']} 敗", html)
      self.assertIn(f"{r['duel_wins'] / (r['duel_wins'] + r['duel_losses']):.0%}", html)
    self.assertNotIn("団体戦", html)
    self.assertEqual(website.win_loss(0, 0), ("—", "—"))
    self.assertEqual(website.win_loss(3, 1), ("3 勝 1 敗", "75%"))

  def test_heroes_without_a_ranking_come_last(self):
    entries = [({"id": f"h{i}", "name": f"も{i}"}, game.new_state(WORLD, f"h{i}", f"も{i}")) for i in (1, 2, 3)]
    entries[2][1]["duel"] = {"date": "2026-12-01", "rank": 1, "wins": 2, "losses": 0, "of": 2}
    self.assertEqual([h["id"] for h, _ in view.duel_table(entries)], ["h3", "h1", "h2"])
    html = website.build_ranking(WORLD, entries, DAY)
    self.assertLess(html.index("heroes/h3.html"), html.index("heroes/h1.html"))

  def test_tactic_badges(self):
    """戦法のバッジ（#574）: 一覧の特性のあとに並び、説明を title に出す。"""
    state = game.new_state(WORLD, "h1", "試し")
    state["tactics"] = ["wall"]
    t = WORLD["season"]["tactics"]["list"]["wall"]
    badge = f'<span class="sk art" title="{escape(t["text"])}"><b>戦法</b><s> </s><i>鉄壁</i></span>'
    self.assertEqual(website.tactic_badge(WORLD, "wall"), badge)
    self.assertIn(badge, website.skill_badges(WORLD, state))
    t = WORLD["season"]["tactics"]["list"]["barrier"]
    forbidden = f'<span class="sk art forbidden" title="{escape(t["text"])}"><b>禁呪</b><s> </s><i>結界</i></span>'
    self.assertEqual(website.tactic_badge(WORLD, "barrier"), forbidden)  # 主の戦法は禁呪（#582）
    state["tactics"] = []
    self.assertEqual(website.skill_badges(WORLD, state), "なし")

  def test_hero_page_shows_stats_and_skills(self):
    entries, _, _ = party(2, 2)
    hero, state = entries[0]
    state["skills"] = [{"stat": "might", "kind": "flat", "value": 15}]
    html = website.build_hero(WORLD, hero, state)
    self.assertIn('<span class="sk"><b>武力</b><s> </s><i>+15</i></span>', html)  # スキルはバッジ
    # 特性・加護・戦法・禁呪を 1 行ずつ、枠の数だけ箱を並べる（#710）。数（n/m）は出さない（#705）
    sec = html.split("<h3>スキル</h3>")[1].split("</section>")[0]
    self.assertEqual(
      re.findall(r'<span class="hp-skill-k">([^<]+)</span>', sec), ["特性", "加護", "戦法", game.FORBIDDEN]
    )
    empty = '<div class="hp-slot empty">空き</div>'
    parts = sec.split('<div class="hp-skill">')[1:]
    self.assertEqual([x.count(empty) for x in parts], [3, 2, 4, 2])  # 特性 4（1 つ埋まり）・加護 2・戦法 4・禁呪 2
    self.assertEqual(parts[0].count('<div class="hp-slot">'), 1)
    stats = html.split('<div class="hp-stats">')[1].split("</section>")[0]
    self.assertEqual(stats.count('<div class="hp-meter stat">'), len(website.B.STATS))  # 能力 8 つの棒
    self.assertEqual(stats.count('<i class="up"'), 1)  # スキルで上がった分は、武力だけ
    might = state["stats"]["might"]
    self.assertIn(f'<b>{might}<small class="up">+15</small></b>', stats)  # もとの値と、上がった分（#819）
    self.assertIn(
      f'<i style="width:{might * 100 / 300:.1f}%"></i><i class="up" style="width:{15 * 100 / 300:.1f}%">', stats
    )
    state["stats"]["might"] = 200  # 目盛りは 300 で固定。スキルで 300 を超えたら、棒は満杯で色を変え、数値はそのまま
    state["skills"].append({"stat": "might", "kind": "flat", "value": 100})
    stats = website.hero_stats(WORLD, state)
    self.assertGreater(game.stats(WORLD, state)["might"], 300)
    self.assertIn('<div class="bar"><i class="over" style="width:100.0%"></i></div><b>200<small', stats)
    self.assertNotIn("最大生命", stats)  # 生命は見出しのバーにある
    for gone in ("棒の目盛り", "町の道場で学ぶ", "何を学ぶかは運しだい", '<div class="p">'):  # 説明は出さない
      self.assertNotIn(gone, html)
    for name in ("気力", "見切"):
      self.assertIn(name, html)
    chips = html.split('<div class="hp-chips">')[1].split("</div>")[0]
    for t in WORLD["season"]["types"].values():  # もののふには型を出さない
      self.assertNotIn(t["name"], chips)
    self.assertIn(f"番付 {state['duel']['rank']} 位 / 2 人", html)
    self.assertNotIn("HP", html.split("<main")[1])
    state["slain"] = {"earth_drake": 30, "wild_boar": 24, "ushi_oni": 1, "den_lord": 1}
    state["tactics"] = ["wall", "barrier"]
    html = website.build_hero(WORLD, hero, state)
    rows = html.split("<h3>スキル</h3>")[1].split("</section>")[0].split('<div class="hp-skill">')
    elite, forbidden = rows[3], rows[4]
    self.assertIn(">鉄壁</i>", elite)
    self.assertEqual(elite.count(empty), 3)  # 討っても枠は増えない（#703）
    self.assertIn(">結界</i>", forbidden)
    self.assertEqual(forbidden.count(empty), 1)
    self.assertNotIn("あと少し", html)  # 覚えるまでの討伐数は出さない（#705）
    # はじめて討った牛鬼・酒呑童子（どちらも古老）で、防御・見切が 1＋3 上がる（#703）
    guard = html.split("<span>防御</span>")[1].split("</b>")[0]
    self.assertNotIn("guard", [sk["stat"] for sk in state["skills"]])
    self.assertIn(f'<b>{state["stats"]["guard"]}<small class="up">+4</small>', guard)
    self.assertNotIn("それより前の分は入らない", html)  # 討伐の内訳の説明は出さない（#705）
    # 丸薬は、持てる数の分だけ 💊 を並べ、持っていない分は薄くする。数は出さない（#705）
    keep = WORLD["season"]["potion"]["keep"]
    state["hero"]["potions"] = 1
    html = website.build_hero(WORLD, hero, state)
    marks = html.split('<span class="potions"')[1].split("</span>")[0]
    self.assertEqual((marks.count("<i>💊</i>"), marks.count('<i class="none">💊</i>')), (1, keep - 1))
    self.assertIn(f'aria-label="丸薬 1/{keep}"', marks)

  def test_blessings_on_the_hero_page(self):
    """加護（#660）: もののふのページに、持っている加護（効き）と空きを出す。受けるまでの討伐数は出さない（#705）。"""
    entries, _, _ = party(2, 1)
    hero, state = entries[0]
    pacific = next(m for m, x in WORLD["monsters"].items() if x.get("sea") == "pacific")
    state.update(blessings=["bando"], slain={pacific: 50})
    html = website.build_hero(WORLD, hero, state)
    self.assertIn('<span class="hp-skill-k">加護</span>', html)
    self.assertIn(
      '<span class="sk bless" title="坂東の加護: 5 秒ごとに、次の一撃が重くなる（「武力が 50 を超えるぶん × 1%」）"><b>加護</b><s> </s><i>剛撃</i>',
      html,
    )
    self.assertNotIn("あと少しの加護", html)

  def test_gold_is_shown(self):
    """お金（#588）: 詳細の見出しと一覧に所持金を出す。"""
    entries, _, today = party(2, 1)
    hero, state = entries[0]
    state["hero"]["gold"] = 160
    html = website.build_hero(WORLD, hero, state)
    self.assertIn("お金 <b>160</b>文", html)
    entries[1][1]["hero"]["gold"] = 0
    rows = website.build_heroes(WORLD, entries, today).split("<tr>")[2:]
    for row, (_, s) in zip(rows, entries, strict=True):
      self.assertIn(f"</small></td><td>{s['hero']['gold']}</td><td>{s['hero']['potions']}</td>", row)

  def test_goals_stay_in_the_log_and_roles_are_gone(self):
    """目標の戦法（#776）: 毎日のログだけに出し、もののふのページには出さない（#781）。役割（槍・盾・旗）と気質は、どこにも出さない。"""
    entries, _, today = party(2, 1)
    hero, state = entries[0]
    state.update(goals=None, tactics=["wall"])
    self.assertIn("目標の戦法: まだ決めていない", view.build_text(WORLD, state))
    state["goals"] = ["wall", "rally", "combo", "hex"]
    html, text = website.build_hero(WORLD, hero, state), view.build_text(WORLD, state)
    self.assertNotIn("目標の戦法", html)
    self.assertEqual(re.findall(r'<span class="hp-skill-k">([^<]+)</span>', html), ["特性", "加護", "戦法", "禁呪"])
    self.assertIn("目標の戦法: 鉄壁・鼓舞・連撃・呪縛", text)
    guide = website.build_guide(WORLD) + website.build_skills(WORLD)
    dojo = WORLD["season"]["dojo"]
    self.assertIn(f"もとの能力の高いほうから {dojo['top']} つ）", guide)
    self.assertIn(f"地方の能力と得意な能力は、1 : {dojo['top_weight']} の割合で出る", guide)
    self.assertIn("<b>目標の戦法</b>は、もののふごとに 4 つ", guide)
    pages = (
      guide + html + text + website.build_heroes(WORLD, entries, today) + website.build_ranking(WORLD, entries, today)
    )
    for gone in ("役割", "系統", "物差し", "気質", 'class="role', "<td>槍</td>", "<td>盾</td>", "<td>旗</td>"):
      self.assertNotIn(gone, pages)

  def test_hero_page_shows_first_kill_marks(self):
    """初討伐の証（#725）: 討った主・大物の家紋を 1 種類に 1 つ、主を先に、登録の順で出す。討っていないもの・drafts・
    いまの世界にいないものは出さない。"""
    entries, _, _ = party(1, 1)
    hero, state = entries[0]

    def marks(slain):
      state["slain"] = slain
      html = website.build_hero(WORLD, hero, state)
      self.assertNotIn("討った大物・主", html)
      return (
        re.findall(r'<h4 class="hp-sub">((?:主|大物) \d+ 種)</h4>', html),
        re.findall(r'<img src="\.\./img/kamon/active/([a-z_/]+)\.svg" width="24" height="24" alt="">', html),
        re.findall(r'class="hp-mark" aria-label="([^"]+)"', html),
        html,
      )

    draft = json.loads((ROOT / "world" / "monsters.json").read_text(encoding="utf-8"))["drafts"][0]["id"]
    monster = next(iter(WORLD["monsters"]))
    for slain in ({}, {draft: 1, "gone_foe": 2, monster: 3}):  # 出すものがなければ、欄ごと出さない
      heads, imgs, labels, html = marks(slain)
      self.assertEqual((heads, imgs, labels), ([], [], []))
      self.assertNotIn("初討伐の証", html)
    first = marks({"den_lord": 1})
    self.assertEqual(first[:3], (["主 1 種"], ["boss/den_lord"], ["酒呑童子　防御 +3　見切 +3　討伐1回"]))
    again = marks({"den_lord": 2})  # 何度討っても紋は 1 つで、能力は増えない
    self.assertEqual(again[:3], (["主 1 種"], ["boss/den_lord"], ["酒呑童子　防御 +3　見切 +3　討伐2回"]))
    self.assertIn('<span class="tip" aria-hidden="true">酒呑童子　防御 +3　見切 +3　討伐2回</span>', again[3])
    only = marks({"rock_golem": 1})
    self.assertEqual(only[:3], (["大物 1 種"], ["elite/rock_golem"], ["だいだらぼっち　武力 +1　防御 +1　討伐1回"]))
    ids = [*WORLD["bosses"], *WORLD["elites"]]
    both = marks({fid: 1 for fid in reversed(ids)} | {draft: 1})  # 討った順ではなく、登録の順
    self.assertEqual(both[0], [f"主 {len(WORLD['bosses'])} 種", f"大物 {len(WORLD['elites'])} 種"])
    self.assertEqual([x.split("/")[1] for x in both[1]], ids)

  def test_kamon_are_copied_without_drafts(self):
    """家紋（#725）は、登場している大物・主の分だけをサイトに出す（drafts は名前がわかってしまうので出さない）。"""
    entries, guild, today = party(1, 1)
    with tempfile.TemporaryDirectory() as d:
      out = Path(d) / "site"
      website.write_site(WORLD, entries, today, guild, out)
      found = {p.relative_to(out / "img" / "kamon").as_posix() for p in (out / "img" / "kamon").rglob("*.svg")}
    self.assertEqual(
      found,
      {f"active/{k}/{fid}.svg" for k, g in (("boss", "bosses"), ("elite", "elites")) for fid in WORLD[g]},
    )

  def test_hero_page_shows_slain_breakdown(self):
    entries, _, _ = party(2, 2)
    hero, state = entries[0]
    mon = next(m for m in WORLD["monsters"].values() if m.get("area"))
    state["slain"] = {mon["id"]: 4}
    html = website.build_hero(WORLD, hero, state)
    sec = html.split("<h3>討伐の内訳</h3>")[1].split("</section>")[0]
    self.assertEqual(sec.count('<div class="hp-meter stat">'), len(WORLD["season"]["types"]) + 1)  # 型の数と地方 1 つ
    monster_name = WORLD["season"]["types"][mon["type"]]["monster_name"]
    self.assertIn(f'<span>{monster_name}</span><div class="bar"><i style="width:100.0%"></i></div><b>4</b>', sec)
    self.assertIn(f"<span>{WORLD['areas'][mon['area']]['name']}</span>", sec)
    state["slain"] = {}
    sec = website.build_hero(WORLD, hero, state).split("<h3>討伐の内訳</h3>")[1].split("</section>")[0]
    self.assertIn("まだない", sec)  # 地方・海域は、討ったところがなければ「まだない」

  def test_heroes_page(self):
    """もののふの一覧: 1 人 1 行で、列の数がそろい、能力は、はじめはもとの値で、
    上がった分は「特性を含む」を入れると足す（#945）。内訳とスキルは詳細のページだけ（#813・#909）。"""
    entries, _, today = party(2, 1)
    state = entries[0][1]
    state["skills"] = [{"stat": "wit", "kind": "flat", "value": 20}]
    state["hero"] |= {"hp": 1, "gold": 47, "potions": 2}
    state |= {"place": "edo", "road": {"to": "odawara", "left": 2}}
    entries[1][1].update(place="edo", road=None)
    html = website.build_heroes(WORLD, entries, today)
    head, *rows = html.split("<tr>")[1:]
    self.assertEqual(len(rows), 2)
    self.assertEqual({row.count("<td") for row in rows}, {head.count("<th") - head.count("<thead")})
    st = game.stats(WORLD, state)
    self.assertIn(f"1<small>/{st['max_hp']}</small></td><td>47</td><td>2</td>", rows[0])
    self.assertIn('<td class="loc">江戸<small>→小田原</small></td>', rows[0])
    self.assertIn('<td class="loc">江戸</td>', rows[1])
    stats, ups = state["stats"], {"wit": 20}
    self.assertIn(
      "".join(
        f'<td class="st" data-base="{stats[k]}" data-up="{ups.get(k, 0)}">{stats[k]}'
        f'<i data-full="200" style="width:{stats[k] / 200:.0%}"></i></td>'
        for k in view.STAT_SHORT
      )
      + f'<td data-base="{sum(stats.values())}" data-up="20">{sum(stats.values())}</td></tr>',
      rows[0],
    )
    self.assertIn(
      '<div class="hl-opt" hidden><button type="button" class="sw" role="switch" aria-checked="false"', html
    )
    self.assertNotIn('class="sk"', rows[0])
    for name in (
      "お金",
      "丸薬",
      "能力の合計",
      *view.B.STAT_NAMES.values(),
    ):  # 1 文字の見出しにも、読み上げる名前を付ける
      self.assertIn(f'aria-label="{name}"', head)
    self.assertIn(website.SORT_JS, html)
    # 縦に動くのはページだけ。表は、幅が足りないときに横へ動くだけにする（#935）
    self.assertIn(".hl-box{overflow-x:auto}", website.CSS)
    self.assertNotIn("80vh", website.CSS)
    self.assertIn('<div class="hl-wrap"><div class="hl-box"><table class="hl"><thead>', html)
    page = website.build_hero(WORLD, *entries[0])
    self.assertIn("番付", page)
    self.assertIn('<span class="sk"><b>軍略</b><s> </s><i>+20</i></span>', page)

  def test_hero_cards(self):
    """簡易ステータス（#947）: 生命・上がった分も入れた能力（いちばん高いものだけ目立つ）・スキルのバッジ。ない種類のバッジの段は出さない。
    もののふへのリンクのあるページだけが読む。"""
    entries, guild, today = party(2, 1)
    (hero, state), _ = entries
    hero = {**hero, "portrait": "female-13-tsuru", "background": "moon-fuji"}
    state["stats"] = {k: 10 * (i + 1) for i, k in enumerate(view.STAT_SHORT)}  # 見切が 80
    state["skills"] = [{"stat": "spi", "kind": "flat", "value": 90}]
    state |= {"tactics": ["bind"], "blessings": []}
    state["hero"]["hp"] = 1
    card = website.hero_card(WORLD, hero, state)
    self.assertIn(f"<b>1<small>/{game.stats(WORLD, state)['max_hp']}</small></b>", card)
    self.assertEqual(re.findall(r'<div class="best"><span>(.)</span><b>(\d+)</b>', card), [("気", "100")])
    self.assertEqual(
      re.findall(r"<span>(.)</span><b>(\d+)</b>", card),
      [(short, "100" if k == "spi" else str(state["stats"][k])) for k, short in view.STAT_SHORT.items()],
    )
    self.assertEqual(card.count('<div class="sks">'), 2)
    self.assertIn('<span class="face" style="', card)  # 顔は押せない（リンクにしない）
    self.assertNotIn("<a ", card)
    state |= {"skills": [], "tactics": []}
    self.assertNotIn('class="sks"', website.hero_card(WORLD, hero, state))
    for html, found in (
      (website.build_ranking(WORLD, entries, today), True),
      (website.build_heroes(WORLD, entries, today), True),
      (website.build_towns(WORLD, entries), True),
      (website.build_monsters(WORLD), False),
      (website.build_hero(WORLD, *entries[0], entries[1][0], entries[1][0]), False),
    ):
      self.assertEqual(website.HERO_CARD_JS in html, found)

  def test_heroes_page_ranks(self):
    """一覧の順位は、番付のページの表と同じ（シーズンの順位。#909）。番付がまだなら「—」。"""
    entries, _, today = party(3, 1)
    states = [s for _, s in entries]

    def ranks(html):
      return dict(re.findall(r'<a class="name" href="heroes/(\w+)\.html">[^<]*</a></div></td><td>([^<]+)</td>', html))

    for s in states:
      s.pop("duel", None)
    self.assertEqual(set(ranks(website.build_heroes(WORLD, entries, today)).values()), {"—"})
    for s, wins, last in zip(states, (5, 9, 9), (1, 3, 2), strict=True):
      s["record"].update(duel_wins=wins, duel_losses=10 - wins)
      s["duel"] = {"date": today.isoformat(), "rank": last, "wins": 1, "losses": 1, "of": 3}
    for number, expected in ((1, ["3", "2", "1"]), (None, ["1", "3", "2"])):  # シーズンのないゲームは、最後の番付
      for s in states:
        s["season"] = number
      got = ranks(website.build_heroes(WORLD, entries, today))
      self.assertEqual([got[s["id"]] for s in states], expected)
      table = website.duel_ranking_table(entries)
      for s in states:
        row = next(r for r in table.split("<tr>") if f"heroes/{s['id']}.html" in r)
        self.assertEqual(re.search(r"<td[^>]*>([^<]+)</td>", row)[1], got[s["id"]])

  def test_hero_bars(self):
    """一覧の生命の色は 6 割・3 割が境目。もののふのページの能力の棒は、上限を超えたら全体の色を変える（#813・#819）。"""
    for hp, color in ((100, "high"), (60, "high"), (59, "mid"), (30, "mid"), (29, "low"), (0, "low")):
      self.assertIn(f'<i class="{color}" style="width:{hp:.1f}%">', website.life_cell(hp, 100))
    self.assertIn(
      '<i class="low" style="width:2.0%"></i></span>1<small>/800', website.life_cell(1, 800)
    )  # 残っていれば見える
    self.assertEqual(website.stat_bar(190, 10, 200), '<i style="width:95.0%"></i><i class="up" style="width:5.0%"></i>')
    self.assertEqual(website.stat_bar(200, 0, 200), '<i style="width:100.0%"></i>')  # ちょうどなら、まだ変えない
    self.assertEqual(website.stat_bar(190, 11, 200), '<i class="over" style="width:100.0%"></i>')

  def test_monsters_page_lists_every_type_per_habitat(self):
    html = website.build_monsters(WORLD)
    # タブは陸の地方と海域が 1 つずつ（島の町の海域が、地方のタブにも出て重ならない。#669）
    tabs = re.findall(r'id="panel-(\w+)"', html)
    self.assertEqual(sorted(tabs), sorted([*WORLD["areas"], *WORLD["seas"]]))
    ezo = html.split('id="panel-ezo"')[1].split("</section>")[0]  # 物の怪のまだいない地方（#696）
    self.assertIn("物の怪は、この地方を開くときに決めます", ezo)
    self.assertNotIn("下の物の怪は", ezo)
    self.assertIn("下の物の怪は", html.split('id="panel-ou"')[1].split("</section>")[0])
    for m in WORLD["monsters"].values():
      self.assertIn(f"<td>{escape(m['name'])}</td>", html)
    monk = next(m for m in WORLD["monsters"].values() if m["type"] == "monk")
    hp = website.B.max_hp(monk["stats"], WORLD["season"]["combat"]["coef"])
    self.assertIn(f'<td class="num">{hp}</td>', html)
    for t in WORLD["season"]["types"].values():  # 物の怪には、物の怪の型の名前で出す
      self.assertIn(f"<td>{t['monster_name']}</td>", html)
    # 大物・主も、能力つきで出す（生息地は札と依頼の出る町）
    types = WORLD["season"]["types"]
    for kind, foes in (("elite", WORLD["elites"]), ("boss", WORLD["bosses"])):
      self.assertTrue(foes)
      for f in foes.values():
        coef = WORLD["season"]["combat"]["coef"]
        hp = website.W.half_up(
          website.B.max_hp(f["stats"], coef) * coef["foe_hp"]
        )  # 大物・主の HP は foe_hp 倍（#580）
        row = (
          f'<tr data-f="{kind}"><td>{escape(f["name"])}</td><td><span class="habitat">{website.FOE_KINDS[kind]}</span> '
          f'{WORLD["places"][f.get("dungeon") or f["town"]]["name"]}</td><td>{types[f["type"]]["monster_name"]}</td><td class="num">{hp}</td>'
        )
        self.assertIn(row, html)
      self.assertIn(f'class="chip" data-f="{kind}"', html)  # 絞り込みのボタン
    self.assertIn("高札に出る依頼を 1 人で受けて戦う", html)  # #726
    for aid, title in (("bando", "街道"), ("pacific", "航路")):  # 道の地形の割合は折り畳み、最初は閉じておく（#887）
      card = html.split(f'id="panel-{aid}"')[1].split("<table")[0]
      self.assertIn(f'<details class="card road-card"><summary>{title}の地形の割合</summary><div class="roads">', card)
    self.assertNotIn("お金", html)  # お金が入るのは高札の依頼の報酬だけなので、物の怪の表には出さない（#730）
    for table in re.findall(r"<table.*?</table>", html, re.S):  # 列の幅の指定・見出し・各行の列の数がそろう
      columns = 4 + len(website.B.STATS)  # 名前・生息地・型・生命と、能力
      self.assertEqual(table.count("<col "), columns)
      for tr in re.findall(r"<tr.*?</tr>", table, re.S):
        self.assertEqual(len(re.findall(r"<t[hd][ >]", tr)), columns)
    for boss in WORLD["bosses"].values():  # 主の生息地は霊場
      self.assertIn(f'<span class="habitat">主</span> {WORLD["places"][boss["dungeon"]]["name"]}', html)
    for t in WORLD["season"]["types"].values():
      self.assertNotIn(f"<td>{t['name']}", html)  # もののふの型の名前は出さない
    chips = set(re.findall(r'class="chip" data-f="(\w+)"', html))
    rows = set(re.findall(r'<tr data-f="(\w+)"', html))
    self.assertEqual(chips, rows)  # 絞り込みのボタンは、表に出した地形だけ

  def test_towns_page_shows_who_is_there(self):
    """町にいる人（滞在・討伐中）と、向かっている人（次に着く町。近い順）を、1 人 1 か所だけに出す（#825）。"""
    ids, names = [f"h{i}" for i in range(1, 9)], ["甲", "乙", "丙", "丁", "戊", "己", "庚", "辛"]
    monster = next(iter(WORLD["monsters"]))
    hunt = {"type": "hunt", "monster": monster, "count": 3, "progress": 1, "report": "edo", "steps": [["hunt", 1]]}
    carry = {"type": "deliver", "place": "sumpu", "report": "sumpu", "monster": None, "count": 1, "progress": 0}
    lord = next(b for b in WORLD["bosses"].values() if b["town"] == "kofu")
    boss = {"type": "boss", "foe": lord["id"], "count": 1, "progress": 0, "report": "kofu", "steps": [["go", 4]]}
    trip = {"type": "travel", "place": "edo", "report": None, "monster": None, "count": 1, "progress": 0}
    at = [  # いる町・道・依頼
      ("edo", None, None),
      ("edo", None, hunt),
      ("edo", {"to": "odawara", "left": 3}, carry),  # 途中の町（小田原）に出す。行き先（駿府）は添える
      ("kofu", {"to": "odawara", "left": 1}, None),
      ("edo", None, trip),  # 旅の行き先に着いたところ
      ("kofu", None, carry),
      ("odawara", {"to": "sumpu", "left": 2}, carry),  # 次が届け先
      ("kofu", None, boss),  # 主の討伐は、霊場へ向かっていても、依頼を受けた町に出す
    ]
    entries = [
      ({"id": i, "name": n}, {"place": p, "road": r, "quest": q})
      for i, n, (p, r, q) in zip(ids, names, at, strict=True)
    ]
    html = website.build_towns(WORLD, entries)

    def where(town: str) -> list[tuple[str, str, str]]:
      cell = html.split(f'id="{town}"')[1].split("<th>もののふ</th><td>")[1].split("</td>")[0]
      icon = r'<a href="heroes/(\w+)\.html" title="([^"]+)" aria-label="[^"]+">([^<]+)</a>'
      self.assertEqual(re.sub(icon, "", cell), "なし" if cell == "なし" else '<div class="where"></div>')  # 記号だけ
      return re.findall(icon, cell)

    name = {i: website.escape(website.store.full_name({"id": i, "name": n})) for i, n in zip(ids, names, strict=True)}
    foe = WORLD["monsters"][monster]["name"]
    self.assertEqual(
      where("edo"), [("h1", name["h1"], "👤"), ("h5", name["h5"], "👤"), ("h2", f"{name['h2']}（{foe} 1/3）", "⚔️")]
    )
    self.assertEqual(
      where("odawara"),
      [
        ("h4", f"{name['h4']}（あと 1 行動で着く）", "🚶"),
        ("h3", f"{name['h3']}（駿府へ配達・あと 3 行動で着く）", "📦"),
      ],
    )
    self.assertEqual(
      where("kofu"),
      [
        ("h6", f"{name['h6']}（駿府へ配達）", "👤"),
        ("h8", f"{name['h8']}（{lord['name']}討伐（向かう））", "👹"),
      ],
    )
    self.assertEqual(where("sumpu"), [("h7", f"{name['h7']}（駿府へ配達・あと 2 行動で着く）", "🚶")])
    self.assertEqual(where("nagano"), [])
    self.assertEqual(html.count('<a href="heroes/'), len(entries))

  def test_towns_page_has_the_dojo(self):
    html = website.build_towns(WORLD)
    self.assertIn("道場", html)
    self.assertIn(f"{WORLD['season']['skills']['price']:,}文/回", html)  # 道場の説明は値段だけ（#705）
    self.assertIn(f"{WORLD['season']['inn']['price']}文", html)  # 旅籠
    self.assertIn("野宿", html)
    card = html.split('id="edo"')[1].split('<div class="card')[0]  # 江戸（坂東は武力）
    edo = re.search(r"<th>道場</th><td>(.*?)</td>", card).group(1)
    badges = re.findall(r'<span class="sk"><b>(\w+)</b><s> </s><i>([^<]+)</i></span>', edo)
    sk, dojo = WORLD["season"]["skills"], WORLD["season"]["dojo"]["stats"]
    text = f"+{sk['values'][0][0]}〜+{sk['values'][-1][1]}"  # 出る値の幅（#748）
    self.assertEqual(badges, [(website.B.STAT_NAMES[dojo[WORLD["places"]["edo"]["area"]]], text)])
    kofu_card = html.split('id="kofu"')[1].split('<div class="card')[0]
    kofu = re.search(r"<th>指南所</th><td>(.*?)</td>", kofu_card).group(1)
    gomado = re.search(r"<th>護摩堂</th><td>(.*?)</td>", kofu_card).group(1)
    tactics, types = WORLD["season"]["tactics"], WORLD["season"]["types"]
    art = r'class="sk art( forbidden)?"[^>]*><b>(戦法|禁呪)</b><s> </s><i>([^<]+)</i>'
    self.assertEqual(
      re.findall(art, kofu), [("", "戦法", tactics["list"]["parry"]["name"])]
    )  # 指南所は大物の戦法（#671）
    self.assertNotIn('class="sk art', re.search(r"<th>道場</th><td>(.*?)</td>", kofu_card).group(1))  # 道場は特性だけ
    self.assertEqual(
      re.findall(art, gomado), [(" forbidden", "禁呪", tactics["list"]["barrier"]["name"])]
    )  # 主の戦法（禁呪）は護摩堂（#578・#582・#665）
    lord = WORLD["bosses"][tactics["list"]["barrier"]["foe"]]
    need = tactics["kills"]["boss"]
    self.assertIn(
      f'</span> <span class="note">{types[lord["type"]]["monster_name"]}：{need}体</span>', gomado
    )  # 要る数だけ（#705）
    shrine = re.search(r"<th>祠</th><td>(.*?)</td>", html.split('id="odawara"')[1].split('<div class="card')[0]).group(
      1
    )
    self.assertIn(f'</span> <span class="note">坂東：{WORLD["season"]["blessings"]["kills"]}体</span>', shrine)
    self.assertIn(f"<th>店</th><td>💊丸薬 {WORLD['season']['potion']['price']}文</td>", html)  # 丸薬の説明は出さない
    self.assertNotIn("<th>道（", html)  # 道の行は出さない（#705）
    self.assertNotIn("討ったことがあれば", html)  # 討っていなくても覚える（#659）
    # 護摩堂・祠は、どの開いた町にも行を出し、ない町は「なし」（#667）
    self.assertIn("<th>護摩堂</th><td>なし</td>", card)  # 江戸には主の依頼がない
    self.assertIn("<th>指南所</th><td><span", card)  # 江戸の指南所は海坊主の戦法
    oshima = html.split('id="oshima"')[1].split('<div class="card')[0]
    self.assertIn("<th>指南所</th><td><span", oshima)  # 大島の指南所は磯撫の仁王（#693）
    self.assertIn("<th>祠</th><td>なし</td>", card)
    rows = ("道場", "指南所", "護摩堂", "祠", "旅籠", "店", "もののふ")
    for town in WORLD["towns"]:
      one = html.split(f'id="{town}"')[1].split('<div class="card')[0]
      self.assertEqual([one.count(f"<th>{k}</th>") for k in rows], [1] * 7, town)
    # 開いていない町にも、道場のほかの行を出す（#705）
    closed = html.split('id="sakata"')[1].split('<div class="card')[0]
    self.assertEqual([closed.count(f"<th>{k}</th>") for k in rows], [0, 1, 1, 1, 1, 1, 1])
    self.assertIn('<th>祠</th><td><span class="sk bless"', html.split('id="oshima"')[1].split('<div class="card')[0])
    # 大島は大海（海域）の町なので、東海ではなく「大海」のタブに出る（#669）。
    # タブの並びは物の怪のページと同じ: 陸の地方（開いた町のある地方が先）のあとに海域（#671）
    tabs = re.findall(r'role="tab"[^>]*>([^<]+)', html)
    self.assertEqual(
      tabs,
      ["坂東", "東山", "東海", "北陸", "畿内", "中国", "四国", "九州", "奥羽", "蝦夷", "琉球", "大海", "内海", "南海"],
    )
    monster_tabs = re.findall(r'role="tab"[^>]*>([^<]+)', website.build_monsters(WORLD))
    self.assertEqual(tabs, [t for t in monster_tabs if t in tabs])
    pacific = html.split('id="panel-pacific"')[1].split("</section>")[0]
    # 神津島・三宅島・八丈島は大海の町（#701。#767 で開いた）。祠は大島だけ
    self.assertEqual(
      re.findall(r'class="card[^"]*" id="(\w+)"', pacific), ["oshima", "kozushima", "miyakejima", "hachijojima"]
    )
    self.assertIn("<th>祠</th><td>なし</td>", pacific.split('id="kozushima"')[1])
    # 洲本は、四国ではなく内海の町（#881）。能島・塩飽も内海（#883）。祠はない
    inland = html.split('id="panel-inland_sea"')[1].split("</section>")[0]
    self.assertEqual(re.findall(r'class="card[^"]*" id="(\w+)"', inland), ["noshima", "shiwaku", "sumoto"])
    self.assertIn("<th>祠</th><td>なし</td>", inland)
    self.assertNotIn('id="sumoto"', html.split('id="panel-shikoku"')[1].split("</section>")[0])
    # 種子島は、九州ではなく南海の町（#890）。祠はない
    south = html.split('id="panel-south_sea"')[1].split("</section>")[0]
    self.assertEqual(re.findall(r'class="card[^"]*" id="(\w+)"', south), ["tanegashima"])
    self.assertIn("<th>祠</th><td>なし</td>", south)
    self.assertNotIn('id="tanegashima"', html.split('id="panel-kyushu"')[1].split("</section>")[0])
    self.assertNotIn('id="oshima"', html.split('id="panel-tokai"')[1].split("</section>")[0])
    self.assertEqual(edo.count('class="sk art"'), 0)  # 道場は特性だけ（戦法は指南所。#671）
    edo_shinanjo = re.search(r"<th>指南所</th><td>(.*?)</td>", card).group(1)
    self.assertEqual(edo_shinanjo.count('class="sk art"'), 1)  # 江戸は海坊主の不屈だけ

  def test_area_groups_order(self):
    """町のタブの並び: 陸の地方（開いた町のある地方が先）→ 海域（seas の順。開いているかは見ない）→ その他（#671）。"""
    world = {
      "areas": {"a1": {"name": "一"}, "a2": {"name": "二"}},
      "seas": {"s1": {"name": "東"}, "s2": {"name": "西"}},
      "places": {
        "t1": {"area": "a1"},
        "t2": {"area": "a2"},
        "t3": {"area": "s1"},
        "t4": {"area": "s2"},
        "t5": {"area": "x"},
      },
      "towns": ["t2", "t4"],  # 開いた町は、後ろの地方と後ろの海域だけ
    }
    got = [g[0] for g in website.area_groups(world, ["t1", "t2", "t3", "t4", "t5"])]
    self.assertEqual(got, ["a2", "a1", "s1", "s2", website.OTHER_AREA])

  def test_skills_page(self):
    """特性・戦法/禁呪・加護の説明と一覧は、スキルのページにある。手引きには、あらましとリンクだけ（#823）。"""
    skills, guide = website.build_skills(WORLD), website.build_guide(WORLD)
    for title, _ in website.SKILL_CARDS:
      self.assertIn(f"<h3>{title}</h3>", skills)
      self.assertNotIn(f"<h3>{title}</h3>", guide)
    self.assertIn("<h3>強くなり方</h3>", guide)
    self.assertIn('<a href="skills.html">スキル</a>', guide)
    size = WORLD["season"]["tactics"]["size"]
    self.assertIn(f'体倒す</td><td class="num">{size["elite"]}</td>', guide)
    self.assertIn('<a href="skills.html" class="on">スキル</a>', skills)
    for sid in re.findall(r'href="#([^"]+)"', skills):  # 上のボタンの行き先がある
      self.assertIn(f'id="{sid}"', skills)
    text = [t["text"] for t in WORLD["season"]["tactics"]["list"].values()]
    self.assertTrue(all(escape(t) in skills and escape(t) not in guide for t in text))
    self.assertIn("まだ測っていません", skills)  # 測った結果がなくても、一覧は出る

  def test_tactics_can_be_filtered(self):
    """戦法/禁呪の一覧は、種類と型で絞り込める（行の印とボタンがそろっている。#925）。"""
    html = website.build_skills(WORLD)
    tactics, types = WORLD["season"]["tactics"]["list"], WORLD["season"]["types"]
    rows = re.findall(r'<tr data-kind="(\w+)" data-type="(\w+)"><td><span class="sk[^"]*"[^>]*><b>([^<]+)</b>', html)
    want = [
      (game.tactic_kind(WORLD, t), game.tactic_foe(WORLD, t)["type"], game.tactic_label(WORLD, t)) for t in tactics
    ]
    self.assertEqual(rows, want)
    chips = re.findall(r'class="chip" data-g="(\w+)" data-v="(\w+)" aria-pressed="false">([^<]+)<', html)
    self.assertEqual(
      [c for c in chips if c[0] == "kind"], [("kind", "elite", "戦法"), ("kind", "boss", game.FORBIDDEN)]
    )
    self.assertEqual([c for c in chips if c[0] == "type"], [("type", k, x["monster_name"]) for k, x in types.items()])
    self.assertIn(f"全 {len(tactics)} 件", html)
    self.assertIn(website.TACTIC_FILTER_JS, html)

  def test_menu_splits_play_and_spec_pages(self):
    """メニューは、遊びのページと仕様のページに分ける（手引き → スキル → 調練。深いページでもリンクが届く。#925）。"""
    for current, depth in (("guide.html", 0), ("heroes.html", 1)):
      html = website.page("x", "", current, depth)
      play, spec = re.findall(r"<nav[^>]*>(.*?)</nav>", html)
      for part, pages in ((play, website.PAGES), (spec, website.SPEC_PAGES)):
        links = re.findall(r'<a href="([^"]+)"( class="on")?>([^<]+)</a>', part)
        self.assertEqual(links, [("../" * depth + h, ' class="on"' if h == current else "", n) for h, n in pages])
    self.assertEqual([n for _, n in website.SPEC_PAGES], ["手引き", "スキル", "調練"])

  def test_reference_pages_match_the_game(self):
    """スキル・手引きに、今のゲームと合わない文を残さない。狭い画面で縦に積む表は、列の見出しを CSS に渡す（#919）。"""
    skills, guide = website.build_skills(WORLD), website.build_guide(WORLD)
    for gone in ("最大 HP", "2026-12-16", "図鑑", "呪縛は、戦う相手を弱める"):
      self.assertNotIn(gone, skills + guide)
    self.assertIn("同じ能力でより大きく上がるものなら、強さの差が出なくても替える", skills)
    self.assertIn("1 日に 1 回、全員が総当たりで戦って番付を決める", guide)
    self.assertIn("<td>1 日に 1 回</td><td>全員が総当たりで戦い、番付を決める</td>", guide)
    self.assertIn("--h2:'町';--h3:'大物・主';--h4:'型';--h5:'要る数';--h6:'効き';", skills)
    self.assertIn('<table class="guide stack"><tr><th>場面</th><th>どうなるか</th></tr>', guide)  # 2 列の表は要らない
    widest = max(len(re.findall("<th", x.split("</tr>")[0])) for x in (skills + guide).split('class="guide stack')[1:])
    self.assertIn(f".stack td:nth-child({widest})::before", website.CSS)

  def test_guide_page(self):
    html = website.build_guide(WORLD) + website.build_skills(WORLD)
    for t in WORLD["season"]["types"].values():  # もののふの型と、物の怪の型の対応
      self.assertIn(f"<td>{escape(t['name'])}</td><td>{escape(t['monster_name'])}</td>", html)
      cells = "".join(
        f'<td class="num">{t["stats"][k]}</td>' for k in website.B.STATS
      )  # 配分は能力ごとの列と合計（#712）
      self.assertIn(cells + f'<td class="num">{sum(t["stats"].values())}</td></tr>', html)
    head = "".join(f'<th class="num">{website.B.STAT_NAMES[k]}</th>' for k in website.B.STATS)
    self.assertIn(f'<th>戦い方</th>{head}<th class="num">合計</th></tr>', html)
    self.assertNotIn("配分（合計", html)
    self.assertNotIn("道場で学べる地方の能力", html)  # 町の情報で見られるので、並べない（#757）
    for name in website.B.STAT_NAMES.values():
      self.assertIn(f"<td>{name}</td>", html)
    odds = html.split('<div class="odds"')[1].split("<h3>")[0]  # 特性の値の確率: 割合の帯と吹き出し（#748・#757）
    names = ["+1〜+5", "+6〜+10", "+11〜+15", "+16〜+20", "+21〜+25", "+26〜+30"]
    shares = ["60", "30", "8", "1.6", "0.3", "0.1"]
    bar = re.findall(r'<i class="c(\d)" style="flex-grow:([\d.]+)"></i>', odds)
    self.assertEqual(bar, [(str(i), p) for i, p in enumerate(shares, 1)])
    tips = re.findall(r'<div class="tip t(\d)" style="left:([\d.]+)%"><span>([^<]+)</span><b>([\d.]+)%</b></div>', odds)
    want = [(str(i), n, p) for i, (n, p) in enumerate(zip(names, shares, strict=True), 1)]
    # 広い段は帯の真上。狭い段は下に並べる（広い画面用と狭い画面用の 2 組）
    self.assertEqual([(i, n, p) for i, _, n, p in tips], want[:2] + want[2:] * 2)
    self.assertEqual([x for _, x, *_ in tips], ["30", "75", "72", "80", "88", "96", "12.5", "37.5", "62.5", "87.5"])
    self.assertEqual(odds.count("<line "), 8)
    self.assertNotIn("<table", odds)
    for what, *cells in (  # 道の出来事の割合: していることごと（#761）
      ("討伐・大物・主", "50%", "50%", "—"),
      ("旅・散策", "40%", "40%", "20%"),
      ("配達", "70%", "30%", "—"),
      ("護衛", "85%", "15%", "—"),
    ):
      self.assertIn(f"<td>{what}</td>" + "".join(f"<td>{c}</td>" for c in cells), html)
    for text in ("<td>32 × 行動回数（距離）</td>", "急に頼まれる討伐（1〜2 体）", "同じ数の討伐の 50%"):
      self.assertIn(text, html)
    for t in WORLD["season"]["tactics"]["list"].values():  # 戦法の表（#574）
      self.assertIn(f"<i>{escape(t['name'])}</i>", html)
      self.assertIn(escape(t["text"]), html)
    kills = WORLD["season"]["tactics"]["kills"]
    need = "".join(f"<td>同じ型の物の怪を {kills[k]} 体倒す</td>" for k in ("elite", "boss"))
    self.assertIn(f"<td>条件</td>{need}", html)
    self.assertIn("その大物・主を討っていなくても覚えられる", html)  # #659
    bl = WORLD["season"]["blessings"]
    self.assertIn("<h3>加護</h3>", html)  # 加護（#660）
    self.assertIn(f"<td>条件</td><td>その地方・海域の物の怪を {bl['kills']} 体倒す</td>", html)
    self.assertIn("戦いの間、5 秒ごとに 1 度効く", html)  # #684
    for b, x in bl["list"].items():  # 加護の表: 道場の能力・効き
      stat = website.B.STAT_NAMES[WORLD["season"]["dojo"]["stats"][b]]
      self.assertIn(f"<td>{stat}</td><td>{escape(x['text'])}</td>", html)
    self.assertIn("奥羽・蝦夷・琉球・北海の加護は、その地方・海域を開くときに決める", html)
    self.assertIn("四国・内海・南海には、加護がない", html)  # 開いているが、加護のない地方・海域（#871）
    self.assertIn("<td>受ける場所</td><td>その加護の祠のある町", html)  # #665
    self.assertIn("<th>祠のある町</th>", html)
    for b, want in (("bando", "小田原"), ("tokai", "宇治山田"), ("pacific", "大島"), ("tosan", "長野")):
      name = escape(game.blessing_name(WORLD, b))
      region = escape(game.region_name(WORLD, b))
      self.assertRegex(html, rf'<span class="nowrap">{region}</span></td>(<td>[^<]*</td>){{2}}<td>{want}</td>')
    # 戦法は指南所（#671）。手引きに、戦法を道場で覚えるという文を残さない
    self.assertIn("<td>その大物のいる町の指南所</td><td>その主の依頼を貼る町の護摩堂</td>", html)
    self.assertIn("指南所で戦法を覚える・護摩堂で禁呪を授かる", html)
    for stale in ("道場で戦法", "道場（禁呪", "道場で特性や戦法"):
      self.assertNotIn(stale, html)
    lord = next(iter(WORLD["bosses"].values()))
    kind = WORLD["season"]["types"][lord["type"]]["monster_name"]
    self.assertIn(
      f'<span class="nowrap">{lord["name"]}</span></td><td><span class="nowrap">{kind}</span></td><td>{kills["boss"]} 体</td>',
      html,
    )  # 戦法の表: 町・大物・主・型・要る数（#578）
    self.assertIn(f"{len(WORLD['season']['types'])} つの型と {game.SWAP_TRIALS} 回ずつ戦わせ", html)  # 付け替えの決め方

  def test_guide_follows_the_schedule(self):
    """手引きの時刻・回数は、game.py と season.json の値から出す（張り出しの回で数える。#612・#628）。"""
    html = website.build_guide(WORLD) + website.build_skills(WORLD)
    cfg, coef, period = WORLD["season"], WORLD["season"]["combat"]["coef"], game.auction_period(WORLD)
    posts = game.postings_per_day(WORLD)
    # 張り出しは、1 日の始まり（最初の行動の前）と、period 行動ごと
    for p in range(1, posts):
      self.assertEqual(rpg.posting_at(WORLD, p * period * game.SLOT_HOURS), p)
      self.assertEqual(rpg.due_slots(WORLD, p * period * game.SLOT_HOURS), p * period)
    self.assertIn("<td>1 日の始まりと、午・酉・子の刻の行動のあと</td><td>町の高札の依頼を貼り替える", html)
    self.assertIn(
      f"<td>辰の刻から卯の刻まで、刻ごと</td><td>もののふが 1 回ずつ行動する（1 日 {cfg['actions_per_day']} 回）", html
    )
    self.assertIn(f"{coef['dt']:g} 秒ごとに両者が同時に動く。{coef['time_limit']:g} 秒たっても", html)
    self.assertIn(f"高札の張り出しの回（{period} 行動）ごとに 1 つまで", html)  # 戦法（tactic_learned は turn の目印）
    self.assertIn(
      "受けていた依頼は失敗になる。次の行動から、また動く（まず旅籠か野宿で休む）",
      html,
    )
    self.assertIn("高札の依頼は次の行動の糶の前に、受付中に戻る（大物・主は戻らず、次の張り出しではがす）", html)
    self.assertIn(f"町に着いてから、高札が {cfg['stay_periods']} 回張り出されたら", html)
    for word in ("翌朝", "日数", "その日はもう行動しない", "1 日 1 つ", "依頼が終わって行動が残ったら"):
      self.assertNotIn(word, html)

  def test_guide_explains_the_flow(self):
    """手引きは、どんなゲームかから始め、1 回の行動の順番・強くなり方・大物と主の違いを出す（値は world/ から。#649・#921）。"""
    guide = website.build_guide(WORLD)
    html = guide + website.build_skills(WORLD)
    cfg, party = WORLD["season"], WORLD["season"]["combat"]["party"]
    cards = dict(
      re.findall(r'<div class="card" id="g\d+"><h3>([^<]+)</h3>(.*?)(?=<div class="card"|<footer|$)', guide, re.S)
    )
    self.assertEqual(list(cards), [title for title, _ in website.GUIDE_CARDS])
    self.assertEqual(next(iter(cards)), "はじめに")
    self.assertIn(f"{len(store.load_roster(WORLD))} 人のもののふ", cards["はじめに"])
    self.assertIn(f"{cfg['season_days']} 日（1 シーズン）", cards["はじめに"])
    policy = cards["行動の決め方"]
    self.assertEqual(policy.count("<ol>"), 2)  # 1 回の行動の順番と、依頼の選び方
    acts, aims = re.findall(r"<ol>(.*?)</ol>", policy)
    order = [
      "次の町へ進む",
      "町で休む",
      "すぐ覚えられる",
      "依頼を受けて進める",
      "となりの町へ旅に出る",
    ]  # game.Day.act の順
    self.assertEqual([acts.index(w) for w in order], sorted(acts.index(w) for w in order))
    self.assertIn(f"生命が {cfg['prep']['inn_below']:.0%} を下回っていたら", acts)
    order = ["大物・主", "覚えたい戦法/禁呪", "お金"]  # 依頼の選び方（#749）
    self.assertEqual([aims.index(w) for w in order], sorted(aims.index(w) for w in order))
    self.assertIn("勝てる見込みに関係なく挑む", aims)
    self.assertNotIn("勝てそうなら", html)  # 見込みに関係なく挑む（#842）
    self.assertEqual(
      policy.count("<table"), 1
    )  # もののふごとの戦法/禁呪・町は並べない（増えるたびに長くなるため。#755）
    self.assertIn(
      "依頼の報告 → 丸薬を買う → 道場で特性を学ぶ → 指南所で戦法を覚える・護摩堂で禁呪を授かる → 祠で加護を受ける",
      policy,
    )  # game.Day.visit_town の順
    self.assertIn("行動のたびに、その前に、町にいて依頼を持たない全員が", policy)  # 糶は行動ごと（#612）
    # 細かい決まりは畳んで残す（#921）
    for title in ("行動の決め方", "依頼", "大物と主", "旅", "型"):
      self.assertEqual(cards[title].count('<details class="more"><summary>細かい決まり</summary>'), 1, title)
    # 実際の動きに合わせた説明（#734）
    self.assertIn(f"反撃する（自分の一撃の {cfg['combat']['coef']['counter']:.0%}）", html)
    self.assertIn("相手の攻撃をかわしたときの反撃にも効く", html)
    self.assertIn("大物・主をはじめて討ったときだけ", cards["強くなり方"])
    self.assertIn("効き</b>は、持ち主の能力で決まる（どの能力かは、表の「効き」のとおり）", html)
    self.assertIn("物の怪は逃げる（倒した数に入らない）", html)
    self.assertIn("機動が高いほど、先に斬りやすい", html)
    self.assertIn("目当ての数を倒したら報酬を受け取り、すぐに町へ戻る", html)  # 帰り道はない（#842）
    grow, tac = cards["強くなり方"], cfg["tactics"]
    for cells in (
      f'<td>{cfg["skills"]["price"]:,}文</td><td class="num">{cfg["skills"]["size"]}</td>',
      f'物の怪を {tac["kills"]["elite"]} 体倒す</td><td class="num">{tac["size"]["elite"]}</td>',
      f'物の怪を {tac["kills"]["boss"]} 体倒す</td><td class="num">{tac["size"]["boss"]}</td>',
      f'物の怪を {cfg["blessings"]["kills"]} 体倒す</td><td class="num">{cfg["blessings"]["size"]}</td>',
    ):
      self.assertIn(cells, grow)
    foes = cards["大物と主"]
    rows = {k: (e, b) for k, e, b in re.findall(r"<tr><td>([^<]+)</td><td>([^<]+)</td><td>([^<]+)</td></tr>", foes)}
    steps = [website.steps_text(party[k]["steps"]) for k in ("elite", "boss")]
    self.assertEqual(rows["かかる行動"], tuple(steps))
    self.assertEqual(rows["報酬"], tuple(f"{party[k]['reward']['gold']}文" for k in ("elite", "boss")))
    self.assertEqual(rows["使う技"], ("自分の戦法", "自分の禁呪"))  # #842
    self.assertEqual(
      rows["いつ貼られるか"],
      (
        f"張り出しのたびに {party['elite']['post_chance']:.0%} の割合",
        f"その地方の大物が {party['boss']['wake_after']} 体討たれ、主が目覚めたとき",
      ),
    )
    self.assertEqual(
      rows["受付"], (f"張り出し {cfg['quest_open_days']} 回まで", f"張り出し {party['boss']['open_days']} 回まで")
    )
    for text in (
      "どちらも 1 人で挑む",
      "1 回だけ",
      "みな糶の最初のくじで望む。何人もいれば、くじで 1 人に決め",
      "勝つ割合の高いほうを望む",
      "そのときの生命で挑む（相手の生命は満タン）",
      "行きの道でも、ほかの道と同じように物の怪に出会う",
      f"霊場への山道の行動回数{website.trail_text(WORLD)}",  # 山道ごとの道のり（#686）
    ):
      self.assertIn(text, foes)
    self.assertIn("行き 1・戦い 1 行動", website.steps_text([["go", 1], ["fight", 1]]))  # 表示の形
    trail = website.steps_text([["go", "trail"], ["fight", 1]])  # 主の行きは山道の道のり（#686）
    self.assertEqual(trail, "行きは霊場への山道の道のりぶん・戦い 1 行動")
    roads = [
      f"{WORLD['places'][f['dungeon']]['name']} {n}"
      for f, n in zip(WORLD["bosses"].values(), (4, 4, 6, 4, 5, 6, 4, 4, 9, 5, 5, 6, 4), strict=True)
    ]
    self.assertEqual(website.trail_text(WORLD), f"（{'・'.join(roads)}）")

  def test_training_page(self):
    # 表の形だけを見るので、戦わずに作った小さな表を渡す（戦う中身は test_battle_sim）。1 つの型だけ、ほかと違う値にする
    def measure(world, kind, ft, total=None, n=None):
      return {c: 0.004 if c == "monk" else 0.5 for c in training.combos(world, kind)}

    def win_rate(world, a, b, n, seed):
      return {"type-monk-general": 0.673, "type-general-monk": 0.331}.get(seed, 0.5)

    with mock.patch.object(training, "measure", measure), mock.patch.object(training, "win_rate", win_rate):
      report = training.build_report(WORLD, 4, 1)
    html = website.build_training(WORLD, report)
    types, n = WORLD["season"]["types"], len(WORLD["season"]["types"])
    cards = dict(re.findall(r'<section class="card"><h3>([^<]+)</h3>(.*?)</section>', html, re.S))
    self.assertEqual(list(cards), ["型どうし", "物の怪と戦う", "大物に挑む", "主に挑む", "測り方"])
    cells = {
      title: {
        row: re.findall(r"<td([^>]*)>([^<]*|&lt;1%)</td>", body)
        for row, body in re.findall(r'<tr[^>]*><th scope="row">([^<]+)</th>(.*?)</tr>', card, re.S)
      }
      for title, card in cards.items()
    }
    # 型どうし: 左の型が上の型に勝つ割合。得意は緑、苦手は赤。同じ型どうしには色を付けない。下の平均はない
    duel, ids = cells["型どうし"], list(types)
    monk, samurai = types["monk"]["name"], types["general"]["name"]
    self.assertEqual(list(duel), [x["name"] for x in types.values()])
    self.assertEqual([len(row) for row in duel.values()], [n + 1] * n)  # 型ごとと、平均
    self.assertEqual(duel[monk][ids.index("general")], (' class="good" style="--p:69%"', "67%"))
    self.assertEqual(duel[samurai][ids.index("monk")], (' class="bad" style="--p:68%"', "33%"))
    self.assertEqual(duel[monk][ids.index("monk")], (' class="self"', "50%"))
    self.assertEqual(duel[monk][-1], (' class="avg"', f"{(0.673 + 0.5 * (n - 1)) / n:.0%}"))
    # 敵: 上は敵の型（物の怪の型の名前）、右と下に平均。0 ではないが 1% に満たない値は <1%
    for title, over in (("物の怪と戦う", "物の怪の型"), ("大物に挑む", "大物の型"), ("主に挑む", "主の型")):
      rows = cells[title]
      self.assertEqual(list(rows), [x["name"] for x in types.values()] + ["平均"])
      self.assertIn(f'colspan="{n}">{over}</th>', cards[title])
      for x in types.values():
        self.assertIn(f"<th>{x['monster_name']}</th>", cards[title])
      self.assertEqual({v for _, v in rows[monk]}, {"&lt;1%"})
      self.assertTrue(all('class="bad"' in a for a, _ in rows[monk][:-1]))
      mean = f"{(0.004 + 0.5 * (n - 1)) / n:.0%}"
      self.assertEqual([v for _, v in rows["平均"]], [mean] * (n + 1))
    # 測り方は、いちばん下に畳む（値は設定と結果から）
    how = cards["測り方"]
    self.assertIn('<details class="more"><summary>くわしく見る</summary>', how)
    std = WORLD["season"]["combat"]["standards"]
    for text in (
      "組み合わせごとに 4 回",
      "物の怪 1 回・大物 1 回・主 1 回",
      f"物の怪 {std['monster']['total']}・大物 {std['elite']['total']}・主 {std['boss']['total']}",
      f"見本 {training.SAMPLES} 体",
      f"物の怪は残る生命の平均が {training.goal(WORLD, 'monster'):.0%}",
      f"大物はいちばん勝てる型の勝つ割合が {training.goal(WORLD, 'elite'):.0%}",
    ):
      self.assertIn(text, how)
    for words in ("2 人で", "3 人で", "何人かで"):  # 1 人で挑む形の説明だけ（#726）
      self.assertNotIn(words, html)
    old = website.build_training(WORLD, {"trials": 4, "types": report["types"]})  # 敵の強さを入れる前のキャッシュ
    self.assertIn("<h3>型どうし</h3>", old)
    self.assertNotIn("に挑む</h3>", old)
    self.assertIn("公開時に生成", website.build_training(WORLD, None))
    self.assertIn('href="skills.html#power"', html)  # スキルの強さは、スキルのページ（#823）

  def test_training_tone(self):
    """調練の表の色: 基準に近い値には付けず、離れるほど濃い。離れる幅がない（全部 0 など）ときも落ちない（#923）。"""
    self.assertEqual(website.tone(0.52, 0.5, 0.25, 0.25), "")
    self.assertIn("--p:100%", website.tone(0.9, 0.5, 0.25, 0.25))
    self.assertEqual(website.tone(0.0, 0.0, 0.0, 0.0), "")
    self.assertEqual([website.rate(v) for v in (0, 0.004, 0.01, 0.673)], ["0%", "&lt;1%", "1%", "67%"])


class NowTest(unittest.TestCase):
  """いつの状態か（「第 1 シーズン 第 12 日 申の刻」と、刻の目盛り。#931・#933）。"""

  CURRENT = {"number": 1, "start": DAY - timedelta(days=2)}

  def test_koku_matches_the_action_times(self):
    self.assertEqual("".join(website.koku(n) for n in range(1, 13)), "辰巳午未申酉戌亥子丑寅卯")
    for n in range(1, 13):  # 子の刻は 23 時から。1 つの刻は 2 時間
      hour = game.action_time(DAY, n)[1]
      self.assertEqual((hour - 23) % 24 // 2, website.BRANCHES.index(website.koku(n)))

  def test_bar_marks_only_the_current_koku(self):
    """今の刻だけを目立たせ、昼（5〜19 時）か夜かを色で分ける。"""
    for done in range(1, 13):
      cells = re.findall(r'<i(?: class="([^"]*)")?>(.)</i>', website.koku_bar(done))
      self.assertEqual("".join(name for _, name in cells), "辰巳午未申酉戌亥子丑寅卯")
      for n, (css, _) in enumerate(cells, 1):
        night = not 5 <= game.action_time(DAY, n)[1] < 19
        self.assertEqual(css.split(), ["n"] * night + ["on"] * (n == done))
    self.assertEqual(
      re.findall(r"<span>(.*?)</span>", website.koku_bar(1)),
      ["朝", "", "昼", "", "", "夕", "", "", "夜中", "", "", "明け方"],
    )

  def test_heroes_ranking_and_guild_show_the_last_action(self):
    entries = [({"id": f"h{i}", "name": f"も{i}"}, game.new_state(WORLD, f"h{i}", f"も{i}")) for i in (1, 2, 3)]
    guild = game.new_guild()
    game.refresh_guild(WORLD, guild, DAY)
    label = "第 1 シーズン 第 3 日"
    pages = {
      "番付": lambda: website.build_ranking(WORLD, entries, DAY, label),
      "もののふたち": lambda: website.build_heroes(WORLD, entries, DAY, label),
      "町の口入れ屋の高札": lambda: website.build_guild(WORLD, entries, DAY, guild, self.CURRENT),
    }
    for slots, name in ((0, None), (1, "辰"), (9, "子"), (12, "卯")):
      if slots:
        entries[0][1].update(last_date=DAY.isoformat(), slots=slots)
        entries[1][1].update(last_date=DAY.isoformat(), slots=max(slots - 1, 0))  # 遅れているもののふ
        entries[2][1].update(last_date=(DAY - timedelta(days=1)).isoformat(), slots=12)  # 前の日のまま
      for title, make in pages.items():
        html = make()
        self.assertIn(f"<h2>{title}</h2>", html)
        if name:
          self.assertIn(f'<p class="now">{label} <b>{name}の刻</b></p>{website.koku_bar(slots)}', html)
        else:  # まだだれも行動していなければ、日だけ
          self.assertIn(f'<p class="now">{label}</p>', html)
          self.assertNotIn('class="koku"', html)
        self.assertNotIn(DAY.isoformat(), html)

  def test_guild_of_the_next_morning(self):
    """朝の張り出しのあと、まだだれも行動していなければ、もののふの最後の日ではなく、高札の日を出す（#765）。"""
    entry = ({"id": "h1", "name": "も1"}, game.new_state(WORLD, "h1", "も1"))
    entry[1].update(last_date=DAY.isoformat(), slots=12)
    guild = game.new_guild()
    game.refresh_guild(WORLD, guild, DAY + timedelta(days=1))
    html = website.build_guild(WORLD, [entry], DAY, guild, self.CURRENT)
    self.assertIn('<p class="now">第 1 シーズン 第 4 日</p>', html)

  def test_hero_page_has_no_calendar_dates(self):
    hero, state = {"id": "h1", "name": "も1"}, game.new_state(WORLD, "h1", "も1")
    state["journal"] = [{"date": DAY.isoformat(), "actions": 9, "text": "野宿"}]
    state["duel"] = {"date": (DAY - timedelta(days=1)).isoformat(), "rank": 2, "of": 3, "wins": 1, "losses": 1}
    html = website.build_hero(WORLD, hero, state, label="第 1 シーズン 第 3 日 子の刻", start=self.CURRENT["start"])
    self.assertIn('<span class="hp-chip">第 1 シーズン 第 3 日 子の刻</span>', html)
    self.assertIn('<div class="d">第 3 日<br>', html)
    self.assertIn("最後の番付: 1 勝 1 敗（第 2 日）", html)
    self.assertNotRegex(html.split("<main")[1], r"\d{4}-\d\d-\d\d")
    self.assertIn(f'<div class="d">{DAY}<br>', website.build_hero(WORLD, hero, state))  # シーズンのないゲーム


class ImportsTest(unittest.TestCase):
  def test_website_does_not_depend_on_rpg(self):
    """サイトの書き出しは、毎日の実行（rpg.py）を読み込まない（表示は view.py、状態は store.py）。"""
    tree = ast.parse(Path(website.__file__).read_text(encoding="utf-8"))
    imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    imported |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    self.assertNotIn("rpg", imported)


if __name__ == "__main__":
  unittest.main()
