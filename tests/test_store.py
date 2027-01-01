"""状態・名簿・高札の読み書き（scripts/store.py）のテスト。
（壊れたファイル・ないファイルを読んだときは test_corrupt_files.py、毎日の実行の中での動きは test_rpg.py の HeroesTest）"""

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import game  # noqa: E402
import store  # noqa: E402
import world as W  # noqa: E402

WORLD = W.load_world()


def row(n, name, title=""):
  """名簿の 1 行。"""
  return {"id": f"h{n}", "name": name, "title": title}


class StoreTest(unittest.TestCase):
  """名簿・状態・高札の置き場所を、一時ディレクトリに向ける。"""

  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.dir = Path(tmp.name)
    for target, value in (
      ("ROSTER_PATH", self.dir / "roster.json"),
      ("HERO_DIR", self.dir / "heroes"),
      ("GUILD_PATH", self.dir / "guild.json"),
      ("MEMBERS_PATH", self.dir / "members.json"),
    ):
      self.enterContext(mock.patch.object(store, target, value))

  def write_roster(self, rows):
    store.ROSTER_PATH.write_text(json.dumps({"heroes": rows}, ensure_ascii=False), encoding="utf-8")

  def test_names_are_replaced_only_as_whole_names(self):
    members = {"h1": ["太郎", "千代"], "h2": ["太郎丸"]}
    rename = store.renamer(members, [row(1, "千代"), row(2, "太郎丸")])
    self.assertEqual(rename("太郎丸・太郎で鵺に挑んだ"), "太郎丸・千代で鵺に挑んだ")
    self.assertEqual(rename("太郎で浅草へ"), "千代で浅草へ")
    # 前の名前が、別のもののふの今の名前なら置き換えない（どちらか分からない）
    rename = store.renamer({"h1": ["権六", "千代"], "h2": ["権六"]}, [row(1, "千代"), row(2, "権六")])
    self.assertEqual(rename("権六・千代で鵺に挑んだ"), "権六・千代で鵺に挑んだ")

  def test_current_entries_skip_heroes_without_a_state_file(self):
    self.write_roster([row(1, "アリス")])
    self.assertEqual(store.current_entries(WORLD), [])  # サイトの書き出しは、状態のないもののふを飛ばす

  def test_a_broken_auction_is_dropped(self):
    bad = {"date": "2026-12-01", "slot": 0, "bidders": [], "won": {}, "notes": {"h1": "x"}, "parties": {}}
    for value in ("x", {**bad, "date": "x", "notes": {}}, {"date": "2026-12-01"}, bad):
      store.GUILD_PATH.write_text(json.dumps({"towns": {}, "auction": value}), encoding="utf-8")
      self.assertNotIn("auction", store.load_guild())
    party = {"members": ["h1", "h2"], "names": {"h1": "権六", "h2": "千代"}}  # 戦いの結果は持たない（#606）
    ok = {"date": "2026-12-01", "slot": 0, "bidders": [], "won": {}, "notes": {}, "parties": {"x-elite": party}}
    store.GUILD_PATH.write_text(json.dumps({"towns": {}, "auction": ok}), encoding="utf-8")
    self.assertEqual(store.load_guild()["auction"], ok)

  def test_broken_guild_areas_count_again(self):
    areas = {
      "bando": {"elites": "x", "woke": "2026-12-01"},
      "tokai": [1],
      "kinai": {"elites": 2, "bosses": {"tagamaru": "2026-12-02", "x": 3}},
    }
    areas["pacific"] = {"elites": 1, "bosses": 5}
    store.GUILD_PATH.write_text(json.dumps({"towns": {}, "areas": areas}), encoding="utf-8")
    got = store.load_guild()["areas"]
    self.assertEqual(
      got,
      {
        "bando": {"elites": 0, "woke": "2026-12-01"},
        "kinai": {"elites": 2, "bosses": {"tagamaru": "2026-12-02"}},
        "pacific": {"elites": 1, "bosses": {}},
      },
    )
    store.GUILD_PATH.write_text(json.dumps({"towns": {}, "areas": 3}), encoding="utf-8")
    self.assertEqual(store.load_guild()["areas"], {})

  def test_old_guild_format_is_reposted(self):
    store.GUILD_PATH.write_text(json.dumps({"taken": {"2026-12-01-aurea-0": "h2"}}), encoding="utf-8")
    self.assertEqual(store.load_guild(), game.new_guild())


class RosterTest(unittest.TestCase):
  """名簿（world/roster.json）。"""

  def test_the_roster_is_valid_and_balanced(self):
    rows = store.load_roster(WORLD)
    self.assertEqual(len(rows), store.MAX_HEROES)
    raw = json.loads(store.ROSTER_PATH.read_text(encoding="utf-8"))["heroes"]
    self.assertEqual(store.roster_errors(WORLD, {"heroes": raw}), [])
    # 二つ名は、もとの能力で決まり、重ならない（名簿に書くのは銭六だけ。同点を直しても、ほかの人の名を変えないため。#939）
    self.assertEqual([r["id"] for r in raw if "title" in r], ["h17"])
    for r, title in zip(rows, game.hero_titles(WORLD, raw).values(), strict=True):
      self.assertEqual(r["title"], title)
      self.assertIn(title, game.title_pool(WORLD, game.random_stats(WORLD, r["id"])))
    self.assertEqual(len({r["title"] for r in rows}), len(rows))
    titles = WORLD["season"]["titles"]
    self.assertIn(rows[9]["title"], titles["flat"])  # 甚八: いちばん高い能力が 66（平らな型）
    self.assertIn(rows[26]["title"], titles["top"]["wit"])  # お竜: 軍略 152（突出型）
    # 能力はもののふごとに違い、いちばん高い能力もいろいろ
    stats = [game.random_stats(WORLD, r["id"]) for r in rows]
    self.assertEqual(len({tuple(s.values()) for s in stats}), len(rows))
    self.assertGreater(len({max(s, key=s.get) for s in stats}), 3)
    # 背景は、いちばん高い能力で決まる。同点の人はいない（#939）
    for r, s in zip(rows, stats, strict=True):
      self.assertEqual(r["background"], store.BACKGROUNDS[max(s, key=s.get)])
      self.assertTrue(store.background_file(r["background"]).is_file())
      self.assertEqual(list(s.values()).count(max(s.values())), 1, r["id"])
    # 上限（200）に届く能力はなく、上限を入れる前と同じ配分（上限なしで配ったものと同じ）
    free = copy.deepcopy(WORLD)
    free["season"]["hero"]["stat_max"] = free["season"]["hero"]["total"]
    self.assertEqual(stats, [game.random_stats(free, r["id"]) for r in rows])

  def test_errors(self):
    def errors(*rows):
      return store.roster_errors(WORLD, {"heroes": list(rows)})

    self.assertEqual(errors(row(1, "アリス"), row(2, "ボブ")), [])
    self.assertEqual(errors({"id": "h1", "name": "アリス"}), [])  # 二つ名は書かなくてよい（もとの能力で決まる）
    self.assertTrue(errors(row(1, "アリス"), row(1, "ボブ")))  # ID が重なる
    self.assertTrue(errors(row(1, "アリス"), row(2, "アリス")))  # 名前が重なる
    self.assertTrue(errors({**row(1, "アリス"), "id": "x1"}))
    self.assertTrue(errors(row(1, "あいうえお")))  # 名前は表示幅 8 まで
    self.assertTrue(errors(row(1, " アリス")))
    self.assertTrue(errors(row(1, "アリス", title="あいうえおかき")))  # 二つ名は表示幅 12 まで
    self.assertTrue(errors({**row(1, "アリス"), "title": None}))
    self.assertTrue(errors({**row(1, "アリス"), "trait": "strong"}))  # 特性・性格・流派はなくなった
    self.assertTrue(errors({**row(1, "アリス"), "active": True}))  # 知らない項目
    self.assertTrue(errors(*(row(i, f"も{i}") for i in range(1, store.MAX_HEROES + 2))))
    self.assertTrue(store.roster_errors(WORLD, []))
    self.assertEqual(errors({**row(1, "アリス"), "start": "nanao"}), [])  # 最初の町（#855）。開放した町だけ
    for bad in ("sakata", "fuji", "nowhere", "", None, ["edo"]):
      self.assertEqual(len(errors({**row(1, "アリス"), "start": bad})), 1, bad)
    self.assertTrue(errors(row(1, "千代・霞")))  # 日誌で名前の区切りに使う文字
    # 値の型が違っても、落ちずに誤りとして知らせる
    self.assertTrue(errors({**row(1, "アリス"), "id": [1]}))
    self.assertEqual(len(errors(*(row(i, f"も{i}") for i in range(1, store.MAX_HEROES + 1)))), 0)

  def test_start_town_in_the_roster(self):
    """名簿に start があれば、その町から始める。なければ、ID で決まる町（#855）。"""
    plain = store.new_state(WORLD, {"id": "h71", "name": "試し"})
    self.assertEqual(plain["place"], game.start_town(WORLD, "h71"))
    got = store.new_state(WORLD, {"id": "h71", "name": "試し", "start": "nanao"})
    self.assertEqual((got["place"], got["home_town"]), ("nanao", "nanao"))
    self.assertEqual({**got, "place": plain["place"], "home_town": plain["home_town"]}, plain)

  def test_image_errors(self):
    """立ち絵（portrait）は、assets/img にあるものだけで、重ならない（#374）。背景は名簿に書かない（#939）。"""

    def errors(*rows):
      return store.roster_errors(WORLD, {"heroes": list(rows)})

    a = {**row(1, "アリス"), "portrait": "female-01-matsu"}
    b = {**row(2, "ボブ"), "portrait": "male-01-matsu"}
    self.assertEqual(errors(a, b), [])
    self.assertEqual(errors(row(1, "アリス")), [])  # 書かなければ絵を出さない
    self.assertTrue(errors(a, {**b, "portrait": "female-01-matsu"}))  # 立ち絵が重なる
    for bad in ("female-99-nope", "../portraits/female-01-matsu", "Female-01-matsu", "", None, ["male-01-matsu"]):
      self.assertTrue(errors({**a, "portrait": bad}), bad)
    self.assertTrue(errors({**a, "background": "sakura-torii"}))
    self.assertEqual(len(list((store.IMG_DIR / "portraits").glob("male-*-352.webp"))), 120)  # 男性 120 種・女性 30 種
    self.assertEqual(len(list((store.IMG_DIR / "portraits").glob("female-*-352.webp"))), 30)

  def test_full_name(self):
    self.assertEqual(store.full_name(row(1, "権六", "金剛の")), "金剛の権六")
    self.assertEqual(store.full_name({"id": "h1", "name": "権六"}), "権六")


if __name__ == "__main__":
  unittest.main()
