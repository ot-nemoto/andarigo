import copy
import json
import random
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import battle  # noqa: E402
import world as W  # noqa: E402

RAW = W.load_raw()
RAW_MONSTERS = {m["id"]: m for m in RAW["monsters"]}
WORLD = W.build(copy.deepcopy(RAW))


def errors_after(change) -> list[str]:
  raw = copy.deepcopy(RAW)
  change(raw)
  return W.validate(raw)


def branch_copy(raw: dict, path: tuple) -> dict:
  """path をたどる辞書・一覧だけを複製したデータ（ほかは RAW と共有する。validate はデータを書き換えない）。"""
  top = copy.copy(raw)
  node = top
  for key in path[:-1]:
    node[key] = copy.copy(node[key])
    node = node[key]
  return top


class DataTest(unittest.TestCase):
  """world/ の下のデータに誤りがないこと（手で編集したら、まずこのテストが通るか確かめる）。"""

  def test_world_data_is_valid(self):
    self.assertEqual(W.validate(RAW), [])

  def test_quest_texts_do_not_use_game_terms(self):
    """依頼の文（作中の文）に、ゲームの用語を使わない。"""
    texts = []

    def walk(value):
      if isinstance(value, str):
        texts.append(value)
      elif isinstance(value, list):
        for v in value:
          walk(v)
      elif isinstance(value, dict):
        for v in value.values():
          walk(v)

    for key in ("hunts", "deliveries", "escorts", "town_quests"):
      walk(RAW[key])
    self.assertGreater(len(texts), 40)
    for text in texts:
      for word in ("シーズン", "レベル", "経験値"):
        self.assertNotIn(word, text, text)  # ゲームの用語は、作中の文に出さない

  def test_skill_names_differ_from_monster_names(self):
    """戦法・禁呪・加護の名前は、物の怪・大物・主（出番待ちも）の名前と重ならない（依頼の「狐火 2/2」などと紛らわしい。#832）。"""
    season = json.loads((W.common.ROOT / "world" / "season.json").read_text(encoding="utf-8"))
    monsters = json.loads((W.common.ROOT / "world" / "monsters.json").read_text(encoding="utf-8"))
    skills = {x["name"] for k in ("tactics", "blessings") for x in season[k]["list"].values()}
    self.assertIn("瘴気", skills)
    self.assertEqual(skills & {m["name"] for foes in monsters.values() for m in foes}, set())

  def test_load_world_builds_routes(self):
    world = W.load_world()
    start = world["starts"][0]
    for pid in world["towns"]:  # 町にはどこからでも陸路・航路で行ける
      self.assertIn(pid, world["dist"][start])
    self.assertEqual(world["dist"][start][start], 0)
    for pid in world["dungeons"]:  # 霊場へは（まだ）行けない
      self.assertNotIn(pid, world["dist"][start])

  def test_every_road_has_monsters(self):
    world = W.load_world()
    for key, info in world["road_info"].items():
      self.assertTrue(info["monsters"], key)
      ends = {world["places"][p]["area"] for p in key}
      for mid, weight in info["monsters"]:
        if info["sea"]:  # 航路は、その海域の物の怪（#347）
          self.assertEqual(world["monsters"][mid]["sea"], info["sea"])
        else:  # 両端の町の地方の物の怪（#265）
          self.assertIn(world["monsters"][mid]["area"], ends)
        self.assertIn(world["monsters"][mid]["terrain"], info["terrain"])  # 道の地形に住む物の怪（#267）
        self.assertGreater(weight, 0)

  def test_road_weights_follow_the_terrain_shares(self):
    world = W.load_world()
    info = world["road_info"][("fukashi", "nagano")]  # 東山の中の道。地形の割合 = その地形の物の怪の重みの合計
    road = next(r for r in RAW["map"]["roads"] if {r["from"], r["to"]} == {"fukashi", "nagano"})
    total = sum(w for _, w in road["terrain"])
    for t, w in road["terrain"]:
      got = sum(x for m, x in info["monsters"] if world["monsters"][m]["terrain"] == t)
      self.assertAlmostEqual(got, w / total, msg=t)

  def test_terrain_without_monsters_is_left_out(self):
    raw = copy.deepcopy(RAW)
    road = next(r for r in raw["map"]["roads"] if {r["from"], r["to"]} == {"edo", "odawara"})
    road["terrain"] = [["plain", 1], ["wetland", 9]]  # 坂東に湿地の物の怪はいない
    info = W.build(raw)["road_info"][("edo", "odawara")]
    self.assertTrue(info["monsters"])
    self.assertAlmostEqual(sum(w for _, w in info["monsters"]), 1.0)  # 湿地の分は、住む物の怪のいる地形で分け直す
    self.assertEqual({RAW_MONSTERS[m]["terrain"] for m, _ in info["monsters"]}, {"plain"})

  def test_sea_route_has_only_its_sea_monsters(self):
    """航路に出るのは、その海域の物の怪だけ（両端の町の地方からは選ばない。#347）。開いていない航路も。"""
    raw = copy.deepcopy(RAW)
    raw["map"].pop("open", None)
    for r in raw["map"]["roads"]:
      r.pop("closed", None)
    world = W.build(raw)
    seas = {}
    for r in raw["map"]["roads"]:
      if r.get("kind") == "sea":
        info = world["road_info"][(r["from"], r["to"])]
        self.assertEqual({world["monsters"][m]["sea"] for m, _ in info["monsters"]}, {r["sea"]})
        self.assertEqual(len(info["monsters"]), len(RAW["season"]["types"]))  # その海域の物の怪すべて
        self.assertAlmostEqual(sum(w for _, w in info["monsters"]), 1.0)
        seas.setdefault(r["sea"], []).append((r["from"], r["to"]))
    self.assertEqual(set(seas), set(world["seas"]))  # どの海域にも航路がある

  def test_broken_road_terrain_does_not_stop_the_quest_check(self):
    def change(r):
      road = next(x for x in r["map"]["roads"] if {x["from"], x["to"]} == {"kofu", "nagano"})
      road["terrain"] = [["plain", 0]]

    errors = errors_after(change)
    self.assertTrue(any("terrain" in e for e in errors), errors)
    self.assertFalse(any("調べきれません" in e for e in errors), errors)

  def test_cross_area_road_splits_between_areas(self):
    raw = copy.deepcopy(RAW)
    raw["map"].pop("open", None)  # 開放していない道も含めて
    world = W.build(raw)
    info = world["road_info"][("utsunomiya", "kurokawa")]  # 坂東と奥羽をまたぐ道
    share: dict = {}
    for mid, w in info["monsters"]:
      share[world["monsters"][mid]["area"]] = share.get(world["monsters"][mid]["area"], 0) + w
    self.assertEqual(set(share), {"bando", "ou"})
    for w in share.values():
      self.assertAlmostEqual(w, 0.5)


class ValidateTest(unittest.TestCase):
  """誤ったデータを検出できること。"""

  def assertError(self, change, words):
    errors = errors_after(change)
    self.assertTrue(any(all(w in e for w in words) for e in errors), errors)

  def test_unknown_terrain_and_trait(self):
    self.assertError(lambda r: r["map"]["roads"][0]["terrain"].append(["lava_sea", 5]), ["terrain"])
    self.assertError(lambda r: r["monsters"][0].update(terrain="moon"), ["griffon", "terrain"])
    self.assertError(lambda r: r["monsters"][0].update(type="laser"), ["griffon", "type"])

  def test_seas_are_checked(self):
    """海域（#347）: 航路は海域を持ち、海の物の怪は地方ではなく海域に入れる。海域は原石を持たない。"""

    def road(r, kind):
      return next(x for x in r["map"]["roads"] if x.get("kind", "land") == kind)

    def monster(r, key):
      return next(m for m in r["monsters"] if key in m)

    self.assertError(lambda r: road(r, "sea").update(sea="moon"), ["sea", "海域"])
    self.assertError(lambda r: road(r, "sea").pop("sea"), ["sea", "海域"])
    self.assertError(lambda r: road(r, "land").update(sea="pacific"), ["航路にだけ"])
    self.assertError(lambda r: monster(r, "sea").update(sea="moon"), ["sea", "seas"])
    self.assertError(lambda r: monster(r, "sea").update(terrain="forest"), ["terrain は sea"])
    self.assertError(lambda r: monster(r, "sea").update(area="tokai"), ["area と sea"])
    self.assertError(lambda r: monster(r, "area").update(terrain="sea"), ["海域（sea）に入れて"])
    self.assertError(lambda r: road(r, "sea").update(terrain=[["forest", 100]]), ["terrain は sea だけ"])
    first = next(i for i, m in enumerate(RAW["monsters"]) if "sea" in m)
    self.assertEqual(  # 形の誤りは、ほかの検査より先に知らせる（ほかの誤りが TypeError で隠れない）
      errors_after(lambda r: monster(r, "sea").update(sea=["pacific"])),
      [f"monsters.json の monsters[{first}]: sea は文字列にしてください"],
    )
    self.assertError(lambda r: road(r, "sea").update(sea=["pacific"]), ["sea は文字列"])
    self.assertError(lambda r: r["map"]["seas"][0].update(id="tokai"), ["地方の ID と違う"])

    def no_pacific(r):
      r["monsters"] = [m for m in r["monsters"] if m.get("sea") != "pacific"]

    self.assertError(no_pacific, ["pacific", "道の物の怪がいません"])

  def test_road_needs_a_monster_of_its_areas(self):
    def change(r):
      r["monsters"] = [m for m in r["monsters"] if m.get("area") != "bando"]

    self.assertError(change, ["roads", "物の怪がいません"])

  def test_monster_lives_on_a_terrain_of_its_area(self):
    self.assertError(
      lambda r: r["monsters"][0].update(terrain="wetland"), ["griffon", "wetland", "bando"]
    )  # 坂東に湿地はない

  def test_road_monster_needs_an_area(self):
    self.assertError(lambda r: r["monsters"][0].pop("area"), ["griffon", "area"])
    self.assertError(lambda r: r["monsters"][0].update(area="moon"), ["griffon", "area"])
    self.assertError(lambda r: r["monsters"][0].update(area=["bando"]), ["monsters[0]", "area は文字列"])  # 落ちない

  def test_broken_area_does_not_hide_other_monster_errors(self):
    def change(r):
      r["map"]["areas"].append({"id": ["x"], "name": "y"})
      r["monsters"][0]["type"] = "x"

    errors = errors_after(change)
    self.assertTrue(any("areas[" in e for e in errors), errors)
    self.assertTrue(any("griffon" in e and "type" in e for e in errors), errors)  # 物の怪の検査も最後まで動く
    self.assertFalse(any("調べきれません" in e for e in errors), errors)

  def test_world_without_areas_needs_no_monster_area(self):
    def change(r):
      r["map"].pop("areas")
      for p in r["map"]["places"]:
        p.pop("area", None)
      for m in r["monsters"]:
        m.pop("area", None)

    self.assertFalse([e for e in errors_after(change) if "area" in e])  # 地方のない世界では、地方を調べない

  def test_duplicate_id(self):
    self.assertError(lambda r: r["monsters"].append(dict(r["monsters"][0])), ["重複", "griffon"])

  def test_disconnected_place(self):
    def change(r):
      r["map"]["places"].append(
        {"id": "island", "type": "town", "name": "離れ小島", "pos": [1, 1], "quests_per_day": 3, "area": "kinai"}
      )
      r["map"]["open"].append("island")

    self.assertError(change, ["island", "行けません"])

  def test_bad_road(self):
    self.assertError(lambda r: r["map"]["roads"].append({"from": "kyoto", "to": "x", "distance": 0}), ["distance"])

  def test_road_kinds_connect_the_right_places(self):
    def land_to_dungeon(r):
      r["map"]["roads"].append(
        {"from": "kyoto", "to": "kumano", "distance": 1, "kind": "land", "terrain": [["plain", 100]]}
      )

    self.assertError(land_to_dungeon, ["町どうし"])

    def trail_between_towns(r):
      r["map"]["roads"].append({"from": "kyoto", "to": "osaka", "distance": 1, "kind": "trail"})

    self.assertError(trail_between_towns, ["trail", "霊場"])

  def test_trail_terrain_gives_its_monsters(self):
    """霊場への山道の地形は、主の依頼の行きの物の怪に使う（#606）。崩れていれば誤り。なければ物の怪は出ない。"""

    def fuji(r):
      return next(x for x in r["map"]["roads"] if {x["from"], x["to"]} == {"fuji", "kofu"})

    self.assertError(lambda r: fuji(r).update(terrain=[["plain", -1]]), ["terrain"])
    raw = copy.deepcopy(RAW)
    del fuji(raw)["terrain"]
    world = W.build(raw)
    self.assertEqual(
      world["trail_info"][("kofu", "fuji")], {"kind": "trail", "sea": None, "terrain": [], "monsters": []}
    )
    self.assertTrue(W.build(copy.deepcopy(RAW))["trail_info"][("fuji", "kofu")]["monsters"])

  def test_start_must_be_a_town(self):
    def change(r):
      r["map"]["starts"] = ["kumano"]

    self.assertError(change, ["starts", "kumano"])
    self.assertError(lambda r: r["map"].update(starts=["sakata"]), ["starts", "sakata", "開放"])

  def test_bad_areas_are_reported_not_crashed(self):
    self.assertError(lambda r: r["map"].update(areas=None), ["areas"])
    self.assertError(lambda r: r["map"]["areas"].append({"id": ["x"], "name": "y"}), ["areas", "id"])
    self.assertError(lambda r: r["map"]["areas"].append({"id": "x", "name": 1}), ["areas", "name"])
    self.assertError(lambda r: r["map"]["places"][0].update(area=["kinai"]), ["area", "地方"])

  def test_area_ids_do_not_clash_with_places(self):
    self.assertError(lambda r: r["map"]["areas"].append({"id": "odawara", "name": "x"}), ["areas", "町・霊場の ID"])
    self.assertError(lambda r: r["map"]["areas"].append({"id": "_other", "name": "x"}), ["areas", "_"])

  def test_monster_drafts_are_kept_out_of_the_game(self):
    """出番待ちの大物・主（#421）は world の monsters に入らず、id・名前が物の怪と重ならない。"""
    world = W.load_world()
    drafts = RAW["monster_drafts"]
    self.assertTrue(drafts)
    self.assertFalse({d["id"] for d in drafts} & set(world["monsters"]))
    self.assertFalse({d["name"] for d in drafts} & {m["name"] for m in world["monsters"].values()})

  def test_monster_drafts_are_checked(self):
    self.assertError(lambda r: r["monster_drafts"][0].update(id="griffon"), ["drafts", "id"])  # 物の怪と重なる
    self.assertError(lambda r: r["monster_drafts"][1].update(name=r["monster_drafts"][0]["name"]), ["drafts", "name"])
    self.assertError(lambda r: r["monster_drafts"][0].update(kind="road"), ["drafts", "kind"])
    self.assertError(lambda r: r["monster_drafts"][0].update(home="moon"), ["drafts", "home"])
    self.assertError(lambda r: r["monster_drafts"][0].update(kind="elite", dungeon="fuji"), ["drafts", "dungeon"])
    self.assertError(lambda r: r["monster_drafts"][0].update(kind="boss", dungeon="edo"), ["drafts", "dungeon"])
    self.assertError(lambda r: r["monster_drafts"][0].update(kind="boss", dungeon=["fuji"]), ["drafts", "dungeon"])
    self.assertError(lambda r: r["monster_drafts"][0].update(home=["ou"]), ["drafts", "home"])
    self.assertError(
      lambda r: r["monster_drafts"][0].update(home="sea_of_japan", terrain="forest"), ["drafts", "terrain"]
    )
    self.assertError(lambda r: r["monster_drafts"][0].update(home="ou", terrain="sea"), ["drafts", "terrain"])
    self.assertError(lambda r: r.update(monster_drafts={}), ["drafts"])

  def test_every_terrain_has_a_japanese_name(self):
    self.assertEqual(set(W.TERRAIN_NAMES), set(W.TERRAINS))

  def test_areas_and_english_names(self):
    self.assertError(lambda r: r["map"]["places"][0].update(area="moon"), ["area", "地方"])
    self.assertError(lambda r: r["map"]["places"][0].pop("area"), ["area", "地方"])
    self.assertError(lambda r: r["map"]["areas"].append({"id": "kinai", "name": "x"}), ["areas", "重複"])
    self.assertError(lambda r: r["map"]["places"][0].update(en=""), ["en"])
    world = W.load_world()
    self.assertEqual(len(world["areas"]), 11)
    for p in world["places"].values():  # どの町・霊場にも地方と英語名がある（島の町は海域。#669）
      self.assertIn(p["area"], {**world["areas"], **world["seas"]} if p["type"] == "town" else world["areas"])
      self.assertTrue(p["en"])
    self.assertEqual(
      {world["places"][t]["area"] for t in world["towns"]},
      {
        "bando",
        "tosan",
        "tokai",
        "hokuriku",
        "kinai",
        "saigoku",
        "shikoku",
        "kyushu",
        "pacific",
        "inland_sea",
        "south_sea",
      },
    )
    self.assertEqual(world["places"]["oshima"]["area"], "pacific")
    self.assertEqual(world["places"]["sumoto"]["area"], "inland_sea")  # 淡路は、四国ではなく内海（#881）
    self.assertEqual([world["places"][t]["area"] for t in ("noshima", "shiwaku")], ["inland_sea"] * 2)  # #883
    self.assertEqual(world["places"]["tanegashima"]["area"], "south_sea")  # 島の町なので、九州ではなく南海（#890）
    self.assertEqual(world["season"]["dojo"]["stats"]["south_sea"], world["season"]["dojo"]["stats"]["kyushu"])
    shikoku = {t for t in world["towns"] if world["places"][t]["area"] == "shikoku"}
    self.assertEqual(shikoku, {"shozui", "yuzuki", "oko", "nakamura"})
    # 霊場は海域を地方にもてない。町でも、ない海域は書けない
    dungeon = next(i for i, p in enumerate(RAW["map"]["places"]) if p["type"] == "dungeon")
    self.assertError(lambda r: r["map"]["places"][dungeon].update(area="pacific"), ["area", "地方"])
    self.assertError(lambda r: r["map"]["places"][0].update(area="moon_sea"), ["area", "地方"])

  def test_every_town_has_a_guild_size(self):
    self.assertError(lambda r: r["map"]["places"][0].pop("quests_per_day"), ["quests_per_day", "口入れ屋の規模"])

  def test_open_must_be_towns(self):
    self.assertError(lambda r: r["map"].update(open=["kumano"]), ["open", "kumano"])
    self.assertError(lambda r: r["map"].update(open=[]), ["open"])

  def test_closed_roads_are_not_used(self):
    world = W.load_world()
    opened = set(RAW["map"]["open"])
    self.assertEqual(set(world["towns"]), opened)
    for a, b in world["roads"]:
      self.assertTrue(a in opened and b in opened, (a, b))
    for r in world["trails"]:
      self.assertTrue({r["from"], r["to"]} & opened, r)
    # 大海の航路は開いている（#336 で閉じ、#347 で開けた。#665 で大島を通る 2 本に分けた）
    self.assertEqual(world["road_info"][("edo", "oshima")]["kind"], "sea")
    self.assertEqual(world["road_info"][("oshima", "ujiyamada")]["kind"], "sea")
    self.assertNotIn(("edo", "ujiyamada"), world["roads"])
    self.assertEqual(len(world["places"]), len(RAW["map"]["places"]))  # 町・霊場は地図に出す

  def test_closed_road_stays_closed_even_if_both_towns_are_open(self):
    raw = copy.deepcopy(RAW)
    road = next(r for r in raw["map"]["roads"] if {r["from"], r["to"]} == {"oshima", "edo"})
    self.assertNotIn("closed", road)  # 今は開いている（#347）
    road["closed"] = True
    self.assertNotIn(("edo", "oshima"), W.build(raw)["roads"])
    road.pop("closed")
    self.assertEqual(W.build(raw)["roads"][("edo", "oshima")], road["distance"])  # 外すと開く

    def bad(r):
      next(x for x in r["map"]["roads"] if {x["from"], x["to"]} == {"oshima", "edo"})["closed"] = "yes"

    self.assertError(bad, ["closed"])

  def test_without_open_every_town_is_open(self):
    raw = copy.deepcopy(RAW)
    raw["map"].pop("open")
    world = W.build(raw)
    self.assertEqual(set(world["towns"]), {p["id"] for p in RAW["map"]["places"] if p["type"] == "town"})

  def test_unknown_keys_are_rejected(self):
    """どのオブジェクトも、書けるキー（W.KNOWN_KEYS）のほかは、キーの名前と場所を添えて弾く（#629）。"""
    for get, where in (
      (lambda r: r["season"], "season.json"),
      (lambda r: r["season"]["hero"], "season.json の hero"),
      (lambda r: r["season"]["prep"], "season.json の prep"),
      (lambda r: r["season"]["inn"], "season.json の inn"),
      (lambda r: r["season"]["potion"], "season.json の potion"),
      (lambda r: r["season"]["type_rule"], "season.json の type_rule"),
      (lambda r: r["season"]["road_events"], "season.json の road_events"),
      (lambda r: r["season"]["urgent"], "season.json の urgent"),
      (lambda r: r["escorts"], "quests.json の escorts"),
      (lambda r: r["season"]["skills"], "season.json の skills"),
      (lambda r: r["season"]["dojo"], "season.json の dojo"),
      (lambda r: r["season"]["combat"], "season.json の combat"),
      (lambda r: r["season"]["types"]["ninja"], "season.json の types の ninja"),
      (lambda r: r["map"], "map.json"),
      (lambda r: r["map"]["layout"], "map.json の layout"),
      (lambda r: r["map"]["areas"][0], "map.json の areas[0]"),
      (lambda r: r["map"]["seas"][0], "map.json の seas[0]"),
      (lambda r: r["map"]["places"][0], "map.json の places の tosaminato"),
      (lambda r: r["map"]["roads"][0], "map.json の roads[0]"),
      (lambda r: r["monsters"][0], "monsters.json の monsters の griffon"),
      (lambda r: r["monster_drafts"][0], "monsters.json の drafts"),
      (lambda r: r["elites"][0], "monsters.json の elites"),
      (lambda r: r["bosses"][0], "monsters.json の bosses"),
      (lambda r: r["quests"][0], "quests.json の templates の hunt"),
      (lambda r: r["quest_reward"], "quests.json の reward"),
      (lambda r: r["deliveries"], "quests.json の deliveries"),
      (lambda r: r["deliveries"]["dangers"][0], "quests.json の deliveries の dangers[0]"),
      (lambda r: r["hunts"], "quests.json の hunts"),
    ):
      with self.subTest(where):
        self.assertError(lambda r, get=get: get(r).update(zzz=1), [where, "zzz は書けません"])
    self.assertError(lambda r: r["file_keys"]["quests.json"].append("hunt"), ["quests.json: hunt は書けません"])
    self.assertError(lambda r: r["file_keys"]["monsters.json"].append("boss"), ["monsters.json: boss は書けません"])

    def town_quest(r):
      town = r["map"]["open"][0]
      r["town_quests"][town] = [{"id": "q", "name": "x", "type": "deliver", "to": r["map"]["open"][1], "zzz": 1}]

    self.assertError(town_quest, ["quests.json の towns の", "zzz は書けません"])

  def test_removed_keys_are_rejected(self):
    """消した項目（お金 #558・宝箱 #590・採取と満腹 #594・食料 #599・団体戦 #597・★・射手 #580 など）も、
    知らないキーとして弾く。"""
    for get, key in (
      (lambda r: r["season"], "road_treasure"),
      (lambda r: r["season"], "monster_reward"),
      (lambda r: r["season"], "gather_events"),
      (lambda r: r["season"], "food"),
      (lambda r: r["season"], "hunger"),
      (lambda r: r["season"], "stay_days_max"),
      (lambda r: r["season"], "tempers"),
      (lambda r: r["season"]["hero"], "gold"),
      (lambda r: r["season"]["hero"], "potions"),
      (lambda r: r["season"]["inn"], "full"),
      (lambda r: r["season"]["road_events"], "treasure"),
      (lambda r: r["season"]["road_events"]["travel"], "treasure"),
      (lambda r: r["season"], "stroll_events"),
      (lambda r: r["season"], "strong_power"),
      (lambda r: r["season"]["type_rule"], "balanced"),
      (lambda r: r["season"]["types"]["ninja"], "monster_total"),
      (lambda r: r["season"]["types"]["ninja"], "ranged"),
      (lambda r: r["season"]["skills"], "slots"),
      (lambda r: r["season"]["skills"], "secret"),
      (lambda r: r["season"]["dojo"], "slots"),
      (lambda r: r["season"]["combat"], "team"),
      (lambda r: r["quest_reward"], "deliver_share"),
      (lambda r: r["quests"][0], "rank"),
      (lambda r: r["deliveries"], "ranks"),
      (lambda r: r["monsters"][0], "level"),
      (lambda r: r["elites"][0], "deal"),
      (lambda r: r["bosses"][0], "deal"),
      (lambda r: r["monster_drafts"][0], "stars"),
    ):
      with self.subTest(key):
        self.assertError(lambda r, get=get, key=key: get(r).update({key: 1}), [f"{key} は書けません"])

  def test_potion_is_checked(self):
    """丸薬は potion に書く（#620）。"""
    self.assertError(lambda r: r["season"]["potion"].update(keep=11), ["potion: keep"])
    self.assertError(lambda r: r["season"]["potion"].pop("heal_rate"), ["potion: heal_rate"])
    self.assertError(lambda r: r["season"]["prep"].pop("potion_below"), ["prep: potion_below"])
    self.assertError(lambda r: r["season"]["road_events"]["hunt"].update(urgent=5), ["road_events の hunt"])

  def test_boss_trail_steps_are_checked(self):
    """主の行きは "trail"（霊場への山道の道のり）にできる。大物はできない。主の町と霊場は山道でつなぐ（#686）。"""
    party = lambda r: r["season"]["combat"]["party"]  # noqa: E731
    self.assertError(lambda r: party(r)["elite"].update(steps=[["go", "trail"], ["fight", 1]]), ["elite.steps"])
    self.assertError(lambda r: party(r)["boss"].update(steps=[["go", "road"], ["fight", 1]]), ["boss.steps"])
    self.assertError(lambda r: party(r)["boss"].update(steps=[["go", 4], ["fight", "trail"]]), ["boss.steps"])

    def cut_trail(r):
      r["map"]["roads"] = [
        x for x in r["map"]["roads"] if not (x.get("kind") == "trail" and "fuji" in (x["from"], x["to"]))
      ]

    self.assertError(cut_trail, ["霊場への山道"])

    def close_trail(r):
      for x in r["map"]["roads"]:
        if x.get("kind") == "trail" and "fuji" in (x["from"], x["to"]):
          x["closed"] = True

    self.assertError(close_trail, ["閉じていない霊場への山道"])

  def test_stay_periods_are_checked(self):
    self.assertError(lambda r: r["season"].update(stay_periods=0), ["stay_periods"])

  def test_roles_are_gone(self):
    """役割と戦法の系統はやめた（#776）。書いてあれば、消し忘れとして弾く。"""
    self.assertError(lambda r: r["season"].update(roles={}), ["roles"])
    self.assertError(lambda r: r["season"]["dojo"].update(role_weight=3), ["role_weight"])

  def test_bad_hunt_texts(self):
    self.assertError(lambda r: r["hunts"]["places"].update(nowhere=["x"]), ["nowhere"])
    self.assertError(lambda r: r["hunts"].update(texts=[["{monster}を倒して"]]), ["hunts の texts"])
    self.assertError(lambda r: r["hunts"].update(texts=[["{place}{monster}を{num}体"]]), ["hunts の texts"])
    self.assertError(lambda r: r["deliveries"]["dangers"][0].update(texts=["{to}へ{cargo}を{"]), ["texts"])

  def test_quest_reward_is_checked(self):
    self.assertError(lambda r: r["quest_reward"].pop("kill"), ["reward", "kill"])
    self.assertError(lambda r: r["quest_reward"].update(gold=8), ["reward"])
    self.assertError(lambda r: r["quest_reward"].update(action=-1), ["action"])

  def test_tactics_are_checked(self):
    """戦法（#574・#578）: 大物・主ごとに 1 つ。効き方は battle.ARTS、効きは 0 より大きく 1 以下。要る数は大物・主ごと。"""
    tl = lambda r: r["season"]["tactics"]["list"]  # noqa: E731
    self.assertError(lambda r: r["season"].pop("tactics"), ["tactics"])
    self.assertError(lambda r: r["season"]["tactics"].update(kills=40), ["tactics.kills"])
    self.assertError(lambda r: r["season"]["tactics"]["kills"].update(boss=0), ["tactics.kills"])
    self.assertError(lambda r: r["season"]["tactics"]["kills"].pop("elite"), ["tactics.kills"])
    self.assertError(lambda r: tl(r)["rally"].update(foe="dragon"), ["rally.foe"])
    self.assertError(lambda r: tl(r)["rally"].update(foe=["great_eagle"]), ["rally.foe"])
    self.assertError(lambda r: tl(r)["rally"].update(foe="griffon"), ["rally.foe"])  # ただの物の怪
    self.assertError(lambda r: tl(r)["rally"].update(foe="nue"), ["rally", "1 つまで"])
    self.assertError(lambda r: tl(r).pop("rally"), ["great_eagle の戦法"])
    self.assertError(lambda r: tl(r)["rally"].update(effect="fly"), ["rally.effect"])
    self.assertError(lambda r: tl(r)["rally"].update(value=0), ["rally.value"])
    self.assertError(lambda r: tl(r)["rally"].update(value=1.5), ["rally.value"])
    self.assertError(lambda r: tl(r)["rally"].update(name="鉄壁"), [".name", "重ならない"])
    self.assertError(lambda r: tl(r)["rally"].pop("text"), ["rally"])
    self.assertError(lambda r: tl(r)["rally"].update(type="monk"), ["rally"])  # 型・場所は書かない（大物・主で決まる）
    self.assertError(lambda r: tl(r)["rally"].update(line="banner"), ["rally"])  # 系統（#683）はやめた（#776）
    self.assertError(
      lambda r: tl(r)["rally"].update(effect="insight"), ["rally.effect"]
    )  # 看破・調息の効き方はやめた（#683）

  def test_blessings_are_checked(self):
    """加護（#660）: kills・size は範囲の整数。list は地方・海域の ID → {name, effect, value, text}（#684）。
    shrines は地方・海域の ID → 町の ID。"""
    bl = lambda r: r["season"]["blessings"]  # noqa: E731
    self.assertError(lambda r: r["season"].pop("blessings"), ["blessings"])
    self.assertError(lambda r: bl(r).update(rate=8), ["blessings"])  # 型が合えば倍（rate・top）はやめた（#684）
    self.assertError(lambda r: bl(r).update(kills=0), ["blessings の kills"])
    self.assertError(lambda r: bl(r).update(size=1.5), ["blessings の size"])
    one = lambda r: bl(r)["list"]["tosan"]  # noqa: E731
    self.assertError(lambda r: bl(r)["list"].update(moon=dict(one(r), name="月", effect="power")), ["list の moon"])
    self.assertError(lambda r: bl(r)["list"].update(tosan="berserker"), ["list の tosan", "name・effect・value・text"])
    self.assertError(lambda r: one(r).update(effect="fly"), ["tosan.effect"])
    self.assertError(
      lambda r: one(r).update(effect="power"), ["tosan.effect は bando と重なって"]
    )  # 坂東の剛撃と重なる
    self.assertError(lambda r: one(r).update(name="剛撃"), ["tosan.name", "重ならない"])
    swap = lambda r: (bl(r)["list"]["pacific"].update(effect="haste"), bl(r)["list"]["tokai"].update(effect="flow"))  # noqa: E731
    self.assertError(swap, ["tokai.effect は、その地方・海域の道場の能力（mob）"])  # 戦いの効きと道場の能力をそろえる
    self.assertError(lambda r: one(r).update(value=0), ["tosan.value"])
    self.assertError(lambda r: one(r).update(value="1"), ["tosan.value"])
    self.assertError(lambda r: one(r).update(text=""), ["tosan.text"])
    self.assertError(lambda r: r["season"]["dojo"]["stats"].pop("tosan"), ["dojo の stats にも tosan"])
    self.assertError(lambda r: bl(r).update(list={}), ["blessings の list"])
    # 祠（#665）: 地方の祠はその地方の町、海域の祠はその海域の航路のある町
    self.assertError(lambda r: bl(r).pop("shrines"), ["blessings"])
    self.assertError(lambda r: bl(r).update(shrines=["odawara"]), ["blessings の shrines"])
    self.assertError(lambda r: bl(r)["shrines"].update(moon="edo"), ["shrines の moon"])
    self.assertError(lambda r: bl(r)["shrines"].update(bando="fuji"), ["shrines の bando は、map.json の町"])
    self.assertError(lambda r: bl(r)["shrines"].update(bando="sumpu"), ["その地方の町"])
    self.assertError(lambda r: bl(r)["shrines"].update(pacific="kofu"), ["その海域の開いた航路のある町"])

    def closed_shrine(r):  # 開放していない町の祠
      r["map"]["open"].remove("yamaguchi")
      bl(r)["shrines"].update(saigoku="yamaguchi")

    self.assertError(closed_shrine, ["shrines の saigoku の yamaguchi は、開放した町"])

    def closed_sea(r):  # 祠の町への大海の航路が、どちらも閉じている
      for x in r["map"]["roads"]:
        if x.get("sea") == "pacific":
          x["closed"] = True

    self.assertError(closed_sea, ["その海域の開いた航路のある町"])

  def test_templates_are_needed(self):
    """共通の依頼が 1 つもなくてはいけない。"""
    self.assertError(lambda r: r["quests"].clear(), ["共通の依頼"])

  def test_season_keys_are_checked(self):
    def typo(r):
      r["season"]["deliver_rang"] = r["season"].pop("deliver_range")

    self.assertError(typo, ["deliver_range"])

    self.assertError(lambda r: r["season"]["road_events"].update(escort={"battle": -1}), ["road_events の escort"])
    self.assertError(lambda r: r["season"]["road_events"].pop("travel"), ["road_events の travel"])
    self.assertError(lambda r: r["season"].pop("road_events"), ["road_events の hunt"])
    self.assertError(lambda r: r["season"]["urgent"].update(count=[2, 1]), ["urgent の count"])
    self.assertError(lambda r: r["season"]["urgent"].update(reward_rate=1.5), ["urgent の reward_rate"])
    self.assertError(lambda r: r["season"].pop("urgent"), ["urgent の reward_rate"])

    def bad_scenery(r):
      r["season"]["terrain_scenery"] = ["草原"]

    self.assertError(bad_scenery, ["terrain_scenery"])

  def test_bad_region(self):
    def change(r):
      r["map"]["places"][0]["region"] = ""

    self.assertError(change, ["region"])

  def test_bad_pos_and_layout(self):
    def bad_pos(r):
      r["map"]["places"][0]["pos"] = [1]

    self.assertError(bad_pos, ["pos"])

    def bad_layout(r):
      del r["map"]["layout"]["size"]

    self.assertError(bad_layout, ["layout", "size"])

    def small_bounds(r):
      r["map"]["layout"]["bounds"] = [0, 0, 1000, 1000]  # 最初に見せる範囲（size）を含まない

    self.assertError(small_bounds, ["layout.bounds"])

    def bad_bounds(r):
      r["map"]["layout"]["bounds"] = [-10, -10, 2000]

    self.assertError(bad_bounds, ["layout.bounds"])

    def no_pos(r):
      del r["map"]["places"][0]["pos"]

    self.assertError(no_pos, ["tosaminato", "pos"])

    def bad_quests_per_day(r):
      r["map"]["places"][0]["quests_per_day"] = 0

    self.assertError(bad_quests_per_day, ["tosaminato", "quests_per_day"])

    def bad_path(r):
      r["map"]["roads"][0]["path"] = [[1, 2]]

    self.assertError(bad_path, ["path"])

  def test_bad_escorts(self):
    self.assertError(lambda r: r["escorts"].update(who=[]), ["escorts の who"])
    self.assertError(lambda r: r["escorts"].update(texts=["{who}を送る"]), ["escorts の texts"])
    self.assertError(lambda r: r["escorts"].update(texts=["{who}を{to}へ{x}"]), ["escorts の texts"])
    self.assertError(lambda r: r.pop("escorts"), ["escorts の who"])
    self.assertError(lambda r: r["quest_reward"].pop("escort"), ["reward"])

  def test_bad_deliveries(self):
    def no_any(r):
      del r["deliveries"]["cargo"]["_any"]

    self.assertError(no_any, ["_any"])
    self.assertError(lambda r: r["deliveries"]["dangers"][0].update(texts=["{cargo}を運ぶ"]), ["texts"])
    self.assertError(lambda r: r["deliveries"]["cargo"].update(nowhere=[[], [], []]), ["nowhere"])
    self.assertError(lambda r: r["deliveries"]["cargo"].update(edo=[["塩"]]), ["edo"])


class BrokenDataTest(unittest.TestCase):
  """手で編集したデータの形が違っても、validate はスタックトレースではなく、読める誤りの一覧を返す。"""

  def test_validate_never_raises(self):
    """world/ の項目を 1 つずつ、削除・null・数・文字列・空・真偽値などに変えても、validate は例外を出さない。
    項目ごとに、削除と、ランダムに選んだ 3 つの値を試す。複製するのは、壊す項目までの枝だけ（速くするため）。"""
    paths = []

    def walk(o, p=()):
      if p and p[0] != "background":  # ベースの地図のバイト列は、ファイルから読んだ中身（JSON ではない）
        paths.append(p)
      for k, v in o.items() if isinstance(o, dict) else enumerate(o) if isinstance(o, list) else ():
        walk(v, p + (k,))

    walk(RAW)
    values = [None, 0, -1, "x", "", [], {}, True, [1, 2], 10**6]
    rng = random.Random(0)
    shallow = [p for p in paths if len(p) <= 2]  # 浅いところは全部の項目
    deep = rng.sample([p for p in paths if len(p) > 2], 150)  # 深いところは一部（毎回同じ。全部を試すには時間がかかる）
    flagged = 0
    before = copy.deepcopy(RAW)
    for p in shallow + deep:
      for delete, value in [(True, None)] + [(False, v) for v in rng.sample(values, 3)]:
        raw = branch_copy(RAW, p)
        parent = raw
        for key in p[:-1]:
          parent = parent[key]
        if delete:
          parent.pop(p[-1])
        else:
          parent[p[-1]] = copy.deepcopy(value)
        try:
          errors = W.validate(raw)
        except Exception as e:  # noqa: BLE001
          self.fail(f"{p} を {'削除' if delete else repr(value)} にしたら {type(e).__name__}: {e}")
        self.assertTrue(all(isinstance(e, str) and e for e in errors), (p, errors))
        flagged += bool(errors)
    self.assertGreater(flagged, 100)  # 壊したデータは、たいてい誤りとして見つかる（検査が空振りしていない）
    self.assertEqual(RAW, before)  # 枝だけ複製してよいのは、validate がデータを書き換えないから

  def test_wrong_shapes_are_reported_in_readable_words(self):
    self.assertEqual(
      errors_after(lambda r: r["monsters"].__setitem__(33, None)),
      ["monsters.json の monsters は、辞書の一覧にしてください（辞書でないのは [33]）"],  # どの行か分かる
    )
    for change, words in (
      (lambda r: r["map"]["roads"][0].update({"from": []}), ["roads[0]", "from", "文字列"]),
      (lambda r: r["map"]["roads"][0].update(terrain=[[["plain"], 5]]), ["roads[0]", "terrain"]),
      (lambda r: r["monsters"][0].update(terrain=[]), ["monsters[0]", "terrain", "文字列"]),
      (lambda r: r["season"]["types"]["monk"].update(stats=[1, 2]), ["types", "monk", "stats"]),
      (lambda r: r.update(map=[]), ["map.json", "辞書"]),
      (lambda r: r["map"].update(open=[[]]), ["open", "文字列の一覧"]),
    ):
      with self.subTest(words):
        errors = errors_after(change)
        self.assertTrue(any(all(w in e for w in words) for e in errors), errors)
        self.assertFalse(any("調べきれませんでした" in e for e in errors), errors)  # 想定した形の誤りは、個別に知らせる

  def test_unhashable_ids_and_tables_are_reported(self):
    self.assertTrue(
      any("ID は文字列" in e for e in errors_after(lambda r: r["map"]["places"][0].update(id=[]))),
    )
    for change in (
      lambda r: r["season"].update(road_treasure=[[[], 1]]),
      lambda r: r["season"].update(road_treasure=-1),
      lambda r: r["map"].update(roads=None),
      lambda r: r["season"].update(types=None),
      lambda r: r["season"].update(skills=None),
    ):
      errors = errors_after(change)
      self.assertFalse(any("調べきれませんでした" in e for e in errors), errors)

  def test_unexpected_failures_become_errors(self):
    """形の検査で拾えなかった想定外のデータで検査が落ちても、どの検査かを添えた誤りにする（残りの検査は続ける）。"""

    def boom(c):
      """テスト用の検査。"""
      raise AttributeError("'NoneType' object has no attribute 'get'")

    c = W._Check(copy.deepcopy(RAW))
    self.assertIsNone(W._run(c, boom))
    self.assertEqual(len(c.errors), 1)
    self.assertIn("テスト用の検査", c.errors[0])
    self.assertIn("AttributeError", c.errors[0])

  def test_missing_keys_in_the_files_are_reported(self):
    with tempfile.TemporaryDirectory() as tmp:
      d = Path(tmp)
      shutil.copytree(W.WORLD_DIR, d, dirs_exist_ok=True)
      for file, key in (("monsters.json", "monsters"), ("quests.json", "templates")):
        data = json.loads((W.WORLD_DIR / file).read_text(encoding="utf-8"))
        data.pop(key)
        (d / file).write_text(json.dumps(data), encoding="utf-8")
        with self.subTest(file), self.assertRaises(SystemExit) as cm:
          W.load_raw(d)
        self.assertIn(f"{file} に {key}", str(cm.exception))
        shutil.copy(W.WORLD_DIR / file, d / file)
      (d / "map.json").write_text("[]", encoding="utf-8")
      with self.assertRaises(SystemExit) as cm:
        W.load_raw(d)
      self.assertIn("map.json", str(cm.exception))


class BattleDataTest(unittest.TestCase):
  """型・スキル・戦いの係数・物の怪（生息地ごとに型の 8 種）の検査。"""

  def assertError(self, change, words):
    errors = errors_after(change)
    self.assertTrue(any(all(w in e for w in words) for e in errors), errors)

  def test_monster_type_names_are_checked(self):
    self.assertError(lambda r: r["season"]["types"]["ninja"].pop("monster_name"), ["ninja", "monster_name"])
    self.assertError(lambda r: r["season"]["types"]["ninja"].update(monster_name=""), ["ninja", "monster_name"])
    self.assertError(
      lambda r: r["season"]["types"]["ninja"].update(monster_name="古老"), ["monster_name", "重なって", "古老"]
    )
    names = [t["monster_name"] for t in WORLD["season"]["types"].values()]
    self.assertEqual(names, ["法力", "剛力", "爪牙", "古老", "荒魂", "隠形", "呪詛", "狡知"])

  def test_stat_max_is_checked(self):
    self.assertError(lambda r: r["season"]["hero"].pop("stat_max"), ["hero", "stat_max"])
    self.assertError(lambda r: r["season"]["hero"].update(stat_max=49), ["stat_max", "配りきれません"])
    self.assertEqual(errors_after(lambda r: r["season"]["hero"].update(stat_max=50)), [])

  def test_types_are_checked(self):
    self.assertError(lambda r: r["season"]["types"].pop("ninja"), ["types", "8 つ"])
    self.assertError(lambda r: r["season"]["types"]["ninja"]["stats"].pop("spi"), ["ninja", "stats"])
    self.assertError(lambda r: r["season"]["types"]["ninja"]["stats"].update(spi=-1), ["ninja", "stats"])
    self.assertError(lambda r: r["season"]["types"]["ninja"].pop("name"), ["ninja", "name"])

  def test_skills_are_checked(self):
    self.assertError(lambda r: r["season"]["skills"].update(price=-1), ["skills", "price"])
    self.assertError(lambda r: r["season"]["skills"].update(size=0), ["skills", "size"])
    self.assertError(lambda r: r["season"]["skills"].update(size=4.0), ["skills", "size"])
    self.assertError(lambda r: r["season"]["skills"].pop("size"), ["skills", "size"])
    for bad in (
      None,
      [],
      [[1, 5]],
      [[0, 5, 1]],  # 値は正の整数
      [[1, 5.5, 1]],
      [[5, 1, 1]],  # 上が下より小さい
      [[1, 5, 0]],  # 重みは正
      [[1, 5, 1], [5, 9, 1]],  # 段が重なる
      [[i, i, 1] for i in range(1, 8)],  # 段は 6 つまで（手引きのグラフの色の数）
    ):
      self.assertError(lambda r, bad=bad: r["season"]["skills"].update(values=bad), ["skills", "values"])
    self.assertError(lambda r: r["season"].pop("skills"), ["skills"])

  def test_combat_is_checked(self):
    self.assertError(lambda r: r["season"]["combat"]["coef"].pop("dmg"), ["combat.coef"])
    self.assertError(lambda r: r["season"]["combat"]["coef"].update(dmg=float("inf")), ["combat.coef"])
    self.assertError(lambda r: r["season"]["combat"]["coef"].update(dmg=True), ["combat.coef"])
    self.assertError(lambda r: r["season"]["combat"]["coef"].update(laser=1), ["combat.coef"])
    self.assertError(lambda r: r["season"]["combat"]["coef"].update(dt=100), ["dt"])
    self.assertError(
      lambda r: r["season"]["combat"]["coef"].update(taunt=-1), ["combat.coef"]
    )  # taunt は 0 まで（#586）
    self.assertError(lambda r: r["season"]["combat"]["coef"].update(foe_hp=0), ["combat.coef"])
    self.assertError(lambda r: r["season"]["combat"].update(duel_bouts=0), ["duel_bouts"])
    self.assertError(lambda r: r["season"]["combat"]["coef"].update(party_time_limit=0.05), ["party_time_limit"])
    self.assertError(lambda r: r["season"]["combat"].pop("standards"), ["combat.standards"])
    self.assertError(lambda r: r["season"]["combat"]["standards"].pop("boss"), ["combat.standards"])
    self.assertError(
      lambda r: r["season"]["combat"]["standards"]["boss"].update(size=2), ["combat.standards.boss"]
    )  # 大物・主も 1 人で挑む（#726）
    self.assertError(
      lambda r: r["season"]["combat"]["standards"]["monster"].update(size=2), ["combat.standards.monster"]
    )
    self.assertError(lambda r: r["season"]["combat"]["standards"]["elite"].pop("name"), ["combat.standards.elite"])
    self.assertError(
      lambda r: r["season"]["combat"]["standards"]["monster"].update(target=1), ["combat.standards.monster"]
    )
    self.assertError(
      lambda r: r["season"]["combat"]["standards"]["elite"].update(target=0.3), ["combat.standards.elite"]
    )
    self.assertError(lambda r: r["season"]["combat"]["standards"]["boss"].update(total=0), ["combat.standards.boss"])
    self.assertError(lambda r: r["season"]["combat"]["standards"]["boss"].pop("total"), ["combat.standards.boss"])
    self.assertError(
      lambda r: r["season"]["combat"]["standards"]["boss"].update(stat_max=100), ["combat.standards.boss"]
    )
    self.assertError(
      lambda r: r["season"]["combat"]["standards"]["boss"].update(stat_max=300.5), ["combat.standards.boss"]
    )
    self.assertEqual(errors_after(lambda r: r["season"]["combat"]["standards"]["boss"].pop("stat_max")), [])
    self.assertError(
      lambda r: r["season"]["combat"]["standards"]["boss"].pop("best"), ["combat.standards.boss", "best"]
    )
    self.assertError(lambda r: r["season"]["combat"]["standards"]["elite"].update(best=1), ["combat.standards.elite"])
    self.assertError(
      lambda r: r["season"]["combat"]["standards"]["monster"].update(best=0.5), ["combat.standards.monster"]
    )
    self.assertError(
      lambda r: r["season"]["combat"]["standards"]["elite"].update(measure="hp%"), ["combat.standards.elite"]
    )
    self.assertError(lambda r: r["season"]["combat"].update(standard_fights=10), ["standard_fights"])
    self.assertError(lambda r: r["season"].pop("combat"), ["combat"])

  def test_dojo_is_checked(self):
    dojo = lambda r: r["season"]["dojo"]  # noqa: E731
    self.assertError(lambda r: r["season"].pop("dojo"), ["dojo"])
    self.assertError(lambda r: dojo(r)["stats"].pop("kyushu"), ["dojo", "stats", "kyushu"])  # 加護のある地方
    self.assertError(lambda r: dojo(r)["stats"].pop("bando"), ["dojo", "stats", "edo"])  # 開いた町の地方

    def closed_area_without_stat(r):  # 開いていない地方（町を開いておらず、加護もない）の能力は、書かなくてよい（#696）
      kyushu = {p["id"] for p in r["map"]["places"] if p.get("area") == "kyushu"}
      r["map"]["open"] = [t for t in r["map"]["open"] if t not in kyushu]
      dojo(r)["stats"].pop("kyushu")
      r["season"]["blessings"]["list"].pop("kyushu")

    self.assertEqual([e for e in errors_after(closed_area_without_stat) if "dojo" in e], [])
    self.assertError(lambda r: dojo(r)["stats"].update(bando="luck"), ["dojo", "stats"])
    self.assertError(lambda r: dojo(r)["stats"].update(moon="might"), ["dojo", "stats"])  # 地方・海域でない
    self.assertError(lambda r: dojo(r)["stats"].update(sea_of_japan="might"), ["dojo", "stats"])  # 町のない海域
    self.assertError(lambda r: dojo(r)["stats"].pop("pacific"), ["dojo", "stats", "oshima"])  # 大島の地方（#669）
    self.assertError(lambda r: dojo(r)["stats"].pop("inland_sea"), ["dojo", "stats", "sumoto"])  # 洲本の地方（#881）
    self.assertError(lambda r: dojo(r)["stats"].pop("south_sea"), ["dojo", "stats", "tanegashima"])  # #890
    for bad in (-1, "3", True, None, float("inf"), float("nan")):  # 高い能力の重み（#682・#776）
      self.assertError(lambda r, bad=bad: dojo(r).update(top_weight=bad), ["dojo", "top_weight"])
    for bad in (0, 9, 2.5, "3", True, None):  # 学びやすい能力の数
      self.assertError(lambda r, bad=bad: dojo(r).update(top=bad), ["dojo", "top（"])

  def test_dojo_needs_the_area_of_open_towns(self):
    def no_areas(r):
      r["map"].pop("areas")
      for p in r["map"]["places"]:
        p.pop("area", None)
      for m in r["monsters"]:
        m.pop("area", None)

    self.assertError(no_areas, ["dojo", "stats", "edo"])

  def test_party_rules_are_checked(self):
    party = lambda r: r["season"]["combat"]["party"]  # noqa: E731
    self.assertError(lambda r: r["season"]["combat"].pop("party"), ["combat.party"])
    self.assertError(lambda r: party(r)["elite"].pop("post_chance"), ["combat.party.elite"])
    self.assertError(lambda r: party(r)["boss"].update(bid_win=0.3), ["combat.party.boss"])
    self.assertError(lambda r: r["season"]["prep"].update(hunt_count=0), ["prep", "hunt_count"])
    self.assertError(lambda r: party(r)["elite"].update(post_chance=0), ["combat.party.elite.post_chance"])
    self.assertError(lambda r: party(r)["boss"].update(wake_after=0), ["combat.party.boss.wake_after"])
    self.assertError(lambda r: party(r)["boss"].update(steps=[["go", 1]]), ["combat.party.boss.steps"])
    self.assertError(lambda r: party(r)["boss"].update(steps=[["go", 1], ["fight", 2]]), ["combat.party.boss.steps"])
    self.assertError(  # 帰り道はない（#842）
      lambda r: party(r)["boss"].update(steps=[["go", 1], ["fight", 1], ["back", 1]]), ["combat.party.boss.steps"]
    )
    self.assertError(lambda r: party(r)["elite"]["reward"].update(skill="gold"), ["combat.party.elite.reward"])
    self.assertError(lambda r: party(r)["boss"].update(reward={"trust": 120}), ["combat.party.boss.reward"])  # #588
    self.assertError(lambda r: party(r)["elite"]["reward"].update(art=0.05), ["combat.party.elite.reward"])  # #574

  def test_elites_and_bosses_are_checked(self):
    self.assertError(lambda r: r["elites"][0].update(id="griffon"), ["elites", "id"])
    self.assertError(lambda r: r["elites"][1].update(name=r["elites"][0]["name"]), ["elites", "name"])
    self.assertError(lambda r: r["elites"][0].update(type="laser"), ["elites", "type"])
    self.assertError(lambda r: r["elites"][0].update(town="fuji"), ["elites", "town"])
    self.assertError(lambda r: r["elites"][1].update(town=r["elites"][0]["town"]), ["elites", "1 つの町に 1 体"])
    self.assertError(lambda r: r["bosses"][0].update(dungeon="edo"), ["bosses", "dungeon"])
    self.assertError(lambda r: r["bosses"][0].update(town="hamamatsu"), ["bosses", "同じ地方"])
    self.assertError(
      lambda r: r["bosses"][1].update(dungeon=r["bosses"][0]["dungeon"], town=r["bosses"][0]["town"]),
      ["bosses", "1 つの霊場に 1 体"],
    )

    def fourth(r):  # 1 つの地方に置けるのは 3 体まで（#828・#851）
      r["bosses"].append({**copy.deepcopy(r["bosses"][0]), "id": "x", "name": "四体目", "town": "edo"})

    self.assertError(fourth, ["bosses", "1 つの地方に 3 体"])

  def test_elites_and_bosses_are_built(self):
    """大物・主は、開いた町の分だけ入り、能力は種類ごとに一律の合計（大物 530・主 640）。"""
    total = WORLD["season"]["combat"]["standards"]
    self.assertEqual(
      {m["town"] for m in WORLD["elites"].values()}, set(WORLD["towns"]) & {m["town"] for m in RAW["elites"]}
    )
    for kind, foes in (("elite", WORLD["elites"]), ("boss", WORLD["bosses"])):
      self.assertTrue(foes)
      for m in foes.values():
        self.assertEqual(m["kind"], kind)
        self.assertAlmostEqual(sum(m["stats"].values()), total[kind]["total"], msg=m["id"])
    self.assertEqual(WORLD["bosses"]["den_lord"]["area"], WORLD["places"]["fuji"]["area"])

  def test_every_habitat_has_one_monster_of_each_type(self):
    self.assertError(lambda r: r["monsters"][0].update(type="general"), ["生息地", "8 種"])
    self.assertError(lambda r: r["monsters"].pop(0), ["生息地", "8 種"])
    world = W.load_world()
    homes: dict = {}
    for m in world["monsters"].values():
      homes.setdefault((m.get("area", m.get("sea")), m["terrain"]), []).append(m["type"])
    for home, kinds in homes.items():
      self.assertEqual(sorted(kinds), sorted(world["season"]["types"]), home)

  def test_elites_and_bosses_meet_the_key_rule(self):
    """大物・主の能力は、型の要の 2 つが key_min 以上、それ以外が other_max 以下（standards。大物 125・110、主 150・135）。"""
    season = WORLD["season"]
    for group, kind in (("elites", "elite"), ("bosses", "boss")):
      std = season["combat"]["standards"][kind]
      for m in WORLD[group].values():
        keys = W.key_stats(season, m["type"])
        for k, v in m["stats"].items():
          if k in keys:
            self.assertGreaterEqual(v, std["key_min"], (m["id"], k))
          else:
            self.assertLessEqual(v, std["other_max"], (m["id"], k))
        self.assertTrue(W.fits_type(season, m["type"], m["stats"], kind), m["id"])
    loose = {"spi": 300, "guard": 100, "might": 120, "art": 100, "vit": 145, "mob": 50, "wit": 40, "sight": 50}
    self.assertIn("monk", W.types_of(season, loose))  # 上位 2 つには入る
    self.assertFalse(W.fits_type(season, "monk", loose, "boss"))  # 体力 145 が主の下限 150 に届かない
    self.assertTrue(W.fits_type(season, "monk", loose))  # 種類がなければ上位 2 つだけを見る

  def test_key_rule_is_checked(self):
    def std(r):
      return r["season"]["combat"]["standards"]["boss"]

    self.assertError(lambda r: std(r).pop("key_min"), ["combat.standards.boss"])  # 2 つそろえて書く
    self.assertError(lambda r: std(r).update(key_min=100, other_max=120), ["combat.standards.boss"])
    self.assertError(lambda r: std(r).update(key_min=500), ["combat.standards.boss"])  # 合計 640 に 2 つ入らない
    self.assertError(lambda r: std(r).update(other_max=30), ["combat.standards.boss"])  # 配りきれない
    self.assertError(lambda r: std(r).update(total="640"), ["combat.standards.boss"])  # 合計が数でなくても落ちない
    self.assertEqual(errors_after(lambda r: [std(r).pop("key_min"), std(r).pop("other_max")]), [])

  def test_stat_cap_comes_from_standards(self):
    """能力 1 つの上限: 大物 180・主 210（standards の stat_max）。書いていない物の怪は hero.stat_max を合計の比でのばした値。"""
    season = WORLD["season"]
    self.assertEqual(W.stat_cap(season, 530, "elite"), 180)
    self.assertEqual(W.stat_cap(season, 640, "boss"), 210)
    self.assertEqual(W.stat_cap(season, 160, "monster"), season["hero"]["stat_max"] * 160 / season["hero"]["total"])
    self.assertEqual(W.stat_cap(season, 730), season["hero"]["stat_max"] * 730 / season["hero"]["total"])
    for kind, cap in (("elite", 180), ("boss", 210)):
      self.assertLessEqual(
        max(W.foe_stats(season, "swordsman", season["combat"]["standards"][kind]["total"], "x", kind).values()), cap
      )

  def test_enemy_stats_are_dealt_within_the_type(self):
    """物の怪・大物・主の能力は、種類ごとに一律の合計で、その型が当てはまるもの。物の怪は ID で決まる乱数で配り、
    大物・主は monsters.json に書いた固定の値（#726）。同じ型でも能力は敵ごとに違う。射手はいない（#580）。物の怪のお金はどれも同じ。"""
    season = WORLD["season"]
    for group, kind in (("monsters", "monster"), ("elites", "elite"), ("bosses", "boss")):
      total = season["combat"]["standards"][kind]["total"]
      cap = W.stat_cap(season, total, kind)  # 大物・主は standards の stat_max
      for m in WORLD[group].values():
        self.assertEqual(sum(m["stats"].values()), total, m["id"])
        self.assertTrue(all(type(v) is int and 0 <= v <= cap for v in m["stats"].values()), m["id"])
        self.assertIn(m["type"], W.types_of(season, m["stats"]), m["id"])
        self.assertNotIn("ranged", m, m["id"])
        if kind == "monster":
          self.assertEqual(m["stats"], W.monster_stats(season, m, kind), m["id"])  # ID で決まる（毎回同じ）
    for m in WORLD["monsters"].values():
      self.assertNotIn("gold", m)  # 物の怪を倒してもお金は入らない（#558）
    monks = [m["stats"] for m in WORLD["monsters"].values() if m["type"] == "monk"]
    self.assertEqual(len({tuple(s.values()) for s in monks}), len(monks))  # 同じ型でも能力は違う

  def test_party_foe_stats_are_fixed(self):
    """大物・主の能力は monsters.json に書いた固定の値（#726）。乱数では作らない。"""
    expected = {  # Issue #726 の本文の表を、合計の比で縮めた値（#842。気力・防御・武力・武芸・体力・機動・軍略・見切）
      "sea_monk": (72, 17, 69, 73, 112, 107, 60, 20),
      "great_eagle": (113, 35, 66, 40, 135, 41, 70, 30),
      "rock_golem": (9, 119, 180, 20, 52, 63, 28, 59),
      "yeti": (15, 34, 63, 31, 24, 137, 46, 180),
      "hachimen_daio": (38, 45, 70, 125, 60, 42, 120, 30),  # 東山の 4 体は #834
      "januke": (34, 49, 79, 38, 114, 125, 61, 30),
      "hida_sarugami": (34, 49, 125, 135, 61, 54, 38, 34),  # #838（両面宿儺が大物だったときの能力）
      "ryomen_sukuna": (98, 45, 158, 162, 38, 56, 38, 45),
      "momiji": (75, 41, 64, 57, 56, 147, 53, 147),
      "domeki": (61, 125, 67, 27, 45, 36, 48, 121),  # 関東の北の 3 体は #828
      "yatsukahagi": (30, 38, 72, 64, 34, 135, 30, 127),
      "yashagaike_ryu": (120, 50, 75, 40, 75, 45, 90, 35),  # 北陸の 5 体は #847
      "nikutsuki_men": (115, 45, 85, 40, 105, 45, 45, 50),
      "noto_saruoni": (35, 95, 165, 60, 55, 45, 45, 30),
      "yasaburo_baba": (70, 35, 60, 95, 60, 60, 95, 55),
      "kuzuryu": (20, 40, 80, 20, 200, 140, 65, 75),
      "kashima_onamazu": (40, 65, 85, 25, 140, 95, 50, 30),  # 房総・常陸と能登の 5 体は #851
      "akuru_o": (45, 50, 110, 130, 75, 50, 35, 35),
      "chota_mujina": (60, 45, 70, 55, 55, 110, 45, 90),
      "yato_no_kami": (70, 50, 70, 150, 60, 50, 140, 50),
      "ecchu_kecho": (75, 45, 75, 65, 65, 145, 45, 125),
      "ura": (40, 140, 125, 45, 80, 30, 35, 35),  # 西国の 7 体は #860
      "orochi_child": (45, 45, 85, 30, 145, 115, 35, 30),
      "yamamoto_gorozaemon": (130, 45, 60, 55, 60, 45, 100, 35),
      "heike_onryo": (125, 45, 85, 45, 110, 45, 40, 35),
      "yagyo_san": (45, 40, 80, 50, 55, 130, 35, 95),
      "yakusa_ikazuchi": (160, 60, 80, 45, 80, 50, 125, 40),
      "inugami_gyobu": (75, 50, 15, 180, 50, 40, 180, 50),
      "mukurikokuri": (30, 45, 130, 125, 60, 60, 45, 35),  # 九州の 6 体は #861
      "kusenbo": (45, 115, 80, 40, 60, 45, 45, 100),
      "ishidan_no_oni": (120, 55, 80, 35, 120, 40, 35, 45),
      "yagorodon": (35, 125, 130, 35, 85, 35, 40, 45),
      "isoonna": (110, 45, 55, 40, 55, 75, 115, 35),
      "kihachi": (15, 20, 95, 20, 210, 165, 100, 15),
      "notsugo": (120, 45, 60, 40, 75, 45, 110, 35),  # 四国の 3 体は #871
      "warai_onna": (50, 30, 60, 115, 75, 45, 125, 30),
      "hari_onago": (45, 40, 105, 120, 60, 75, 45, 40),  # 中村は #885
      "akuru": (35, 120, 80, 35, 75, 40, 35, 110),  # 内海の 2 体は #872
      "shibaemon_tanuki": (45, 45, 60, 60, 60, 110, 45, 105),
      "tetsujin": (40, 125, 85, 35, 85, 35, 30, 95),  # 能島と塩飽は #883
      "nurarihyon": (45, 50, 45, 110, 60, 60, 115, 45),
      "hokibo": (165, 60, 85, 50, 110, 60, 45, 65),
      "kyubi": (143, 76, 75, 30, 79, 45, 147, 45),
      "nue": (110, 65, 60, 40, 50, 75, 105, 25),  # 3 体（鵺・天竜川の大蛇・牛鬼）は #843 で配り直した
      "tenryu_serpent": (35, 55, 35, 30, 115, 120, 70, 70),
      "giant_centipede": (26, 34, 115, 120, 51, 61, 40, 83),
      "ushi_oni": (30, 110, 70, 20, 65, 50, 45, 140),
      "isonade": (11, 114, 180, 30, 48, 62, 62, 23),
      "kainan_hoshi": (38, 27, 78, 130, 55, 49, 144, 9),
      "yahirowani": (148, 54, 55, 14, 58, 39, 95, 67),
      "shichinin_bozu": (128, 50, 61, 47, 142, 27, 11, 64),
      "hyakki_yako": (67, 17, 56, 127, 63, 73, 115, 12),  # 畿内の 4 体と多娥丸は #809
      "kuma_doji": (35, 150, 79, 30, 72, 29, 26, 109),
      "ibaraki_doji": (30, 47, 141, 113, 68, 70, 35, 26),
      "katsuragi_tsuchigumo": (44, 27, 58, 70, 45, 107, 59, 120),
      "den_lord": (14, 171, 84, 70, 96, 17, 46, 142),
      "akiba_sanjakubo": (165, 67, 55, 44, 124, 50, 46, 89),
      "tagamaru": (98, 124, 207, 15, 45, 15, 34, 102),
    }
    got = {mid: tuple(m["stats"][k] for k in battle.STATS) for mid, m in (WORLD["elites"] | WORLD["bosses"]).items()}
    self.assertEqual(got, expected)
    self.assertEqual(list(battle.STATS), ["spi", "guard", "might", "art", "vit", "mob", "wit", "sight"])
    with mock.patch.object(W, "monster_stats", side_effect=AssertionError("乱数で作らない")):
      foe = W.party_foe(WORLD["season"], WORLD["places"], RAW["elites"][0], "elite")
    self.assertEqual(foe["stats"], RAW["elites"][0]["stats"])

  def test_party_foe_stats_are_checked(self):
    """大物・主の能力の抜け・合計・条件の誤りは、どの相手の何が違うかを知らせる（#726）。"""

    def foe(r, i=0, key="elites"):
      return r[key][i]

    self.assertError(lambda r: foe(r).pop("stats"), ["elites の sea_monk", "stats"])
    self.assertError(lambda r: foe(r)["stats"].pop("spi"), ["sea_monk", "気力（spi）", "ありません"])
    self.assertError(lambda r: foe(r)["stats"].update(luck=1), ["sea_monk", "luck", "能力ではありません"])
    self.assertError(lambda r: foe(r)["stats"].update(spi=0), ["sea_monk", "気力（spi）", "正の整数"])
    self.assertError(lambda r: foe(r)["stats"].update(spi=72.5), ["sea_monk", "気力（spi）", "正の整数"])
    self.assertError(lambda r: foe(r)["stats"].update(spi=73), ["sea_monk", "合計 531", "total（530）"])
    self.assertError(  # 合計はそのまま、要の体力を下げて機動に回す（猛将の要は体力・機動）
      lambda r: foe(r)["stats"].update(vit=95, spi=89), ["sea_monk", "気力（spi）", "other_max（85）"]
    )
    self.assertError(lambda r: foe(r)["stats"].update(vit=89, spi=95), ["sea_monk", "体力（vit）", "key_min（90）"])
    self.assertError(
      lambda r: foe(r, 0, "bosses")["stats"].update(guard=211, sight=102), ["bosses の den_lord", "stat_max（210）"]
    )
    self.assertError(lambda r: foe(r, 0, "bosses").update(type="monk"), ["den_lord", "型 monk に当てはまりません"])
    self.assertError(lambda r: r["monster_drafts"][0].update(stats={}), ["stats は書けません"])  # 出番待ちには書かない

  def test_monster_stats_come_from_the_id(self):
    """物の怪（と、調練の見本）の能力は、種類と ID で決まる乱数で配り、型の条件に合うもの（強さは合わせない）。"""
    season = WORLD["season"]
    foe = {"id": "x", "type": "ninja"}
    stats = W.monster_stats(season, foe, "elite")
    total = season["combat"]["standards"]["elite"]["total"]
    self.assertEqual(stats, W.foe_stats(season, "ninja", total, "elite-x", "elite"))
    self.assertNotEqual(stats, W.monster_stats(season, foe | {"id": "y"}, "elite"))  # ID が違えば能力も違う
    self.assertTrue(W.fits_type(season, "ninja", stats, "elite"))
    self.assertEqual(sum(stats.values()), total)

  def test_foe_stats_falls_back_to_the_type_base(self):
    """型の条件に合うまで DEAL_TRIES 回配り直し、合わなければ型の基準値を合計にのばしたもの。"""
    season = WORLD["season"]
    base = season["types"]["general"]["stats"]
    with mock.patch.object(W, "DEAL_TRIES", 0):
      stats = W.foe_stats(season, "general", 185, "x")
    self.assertEqual(stats, battle.scaled(base, 185 / sum(base.values())))
    self.assertIsInstance(next(iter(W.deal_stats(season, 185.5, "x").values())), float)  # 合計が小数なら小数のまま
    self.assertAlmostEqual(sum(W.deal_stats(season, 185.5, "x").values()), 185.5)

  def test_fallback_keeps_the_key_rule(self):
    """大物・主は、合わなかったときの代わりの能力も、要の下限・それ以外の上限・1 つの上限に収まる整数（合計はそのまま）。"""
    season = WORLD["season"]
    with mock.patch.object(W, "DEAL_TRIES", 0):
      for kind in ("elite", "boss"):
        std = season["combat"]["standards"][kind]
        for tid in season["types"]:
          stats = W.foe_stats(season, tid, std["total"], "x", kind)
          self.assertEqual(sum(stats.values()), std["total"], (kind, tid))
          self.assertTrue(all(type(v) is int for v in stats.values()), (kind, tid))
          self.assertLessEqual(max(stats.values()), std["stat_max"], (kind, tid))
          self.assertTrue(W.fits_type(season, tid, stats, kind), (kind, tid))
      odd = W.foe_stats(season, "general", 730.5, "x", "elite")  # 合計が小数なら小数のまま
      self.assertAlmostEqual(sum(odd.values()), 730.5)
      self.assertTrue(W.fits_type(season, "general", odd, "elite"))

  def test_types_of(self):
    """物の怪・大物・主の型の条件: 要の能力の 2 つが、どちらも上位 2 つに入る型 → どれでもなければ空（#580）。"""
    season = WORLD["season"]
    types = season["types"]
    for tid, t in types.items():  # 型の基準値そのものは、その型だけに当てはまる（合計が違ってものばして比べる）
      self.assertEqual(W.types_of(season, t["stats"]), [tid])
      self.assertEqual(W.types_of(season, {k: v * 3 for k, v in t["stats"].items()}), [tid])
    self.assertEqual(W.key_stats(season, "general"), ["might", "guard"])
    self.assertEqual(W.key_stats(season, "monk"), ["spi", "vit"])
    base = dict.fromkeys(battle.STATS, 40)
    self.assertEqual(W.types_of(season, base | {"might": 109, "guard": 64, "art": 54}), ["general"])
    # 武力・武芸が上位 2 つ: 剣豪
    self.assertEqual(W.types_of(season, base | {"might": 109, "guard": 54, "art": 64}), ["swordsman"])
    # 軍略だけが突出（お竜）: 2 番目の見切と組む型がない
    oryu = {"spi": 22, "guard": 29, "might": 42, "art": 21, "vit": 44, "mob": 28, "wit": 152, "sight": 62}
    self.assertEqual(W.types_of(season, oryu), [])
    self.assertEqual(W.types_of(season, dict.fromkeys(battle.STATS, 50)), [])  # 偏りがなければ型もない
    # 上位 2 つの境目で同じ値が並ぶ能力は、上位に入れない
    self.assertEqual(W.types_of(season, base | {"might": 90, "guard": 70, "art": 70}), [])

  def test_titles_are_checked(self):
    self.assertError(lambda r: r["season"].pop("titles"), ["titles"])
    self.assertError(lambda r: r["season"]["titles"].update(flat_max=200), ["titles", "flat_max"])
    self.assertError(lambda r: r["season"]["titles"]["top"].pop("spi"), ["titles", "top"])
    self.assertError(lambda r: r["season"]["titles"]["stat"].update(spi=[]), ["titles", "stat.spi"])
    self.assertError(lambda r: r["season"]["titles"].update(flat=["あいうえおかき"]), ["titles", "flat", "表示幅"])
    self.assertError(lambda r: r["season"]["titles"].update(flat=["甲の", "甲の"]), ["titles", "flat", "重な"])

  def test_type_rule_keys_are_checked(self):
    """型は、配分の 2 番目と 3 番目が同じ値ではいけない。上位 top に 3 つの型が同時に入ってもいけない。
    type_rule がなければ、その誤りを知らせる。"""
    tie = {"spi": 90, "guard": 80, "might": 80, "art": 10, "vit": 10, "mob": 10, "wit": 10, "sight": 10}
    self.assertError(lambda r: r["season"]["types"]["general"].update(stats=tie), ["general", "2 番目と 3 番目"])

    def triangle(r):  # top 3 で、軍師（軍略・気力）に、見切・気力の型と見切・軍略の型を足す
      r["season"]["type_rule"]["top"] = 3
      low = dict.fromkeys(battle.STATS, 10)
      r["season"]["types"]["monk"]["stats"] = low | {"spi": 90, "sight": 95}
      r["season"]["types"]["ninja"]["stats"] = low | {"wit": 90, "sight": 95}

    self.assertError(triangle, ["3 つ以上", "top を小さく"])
    # top が誤っていても、ほかの誤りもまとめて知らせる
    errors = errors_after(lambda r: r["season"]["type_rule"].update(top=9, balanced="x"))
    for word in ("top", "balanced は"):
      self.assertTrue([e for e in errors if word in e], (word, errors))
    self.assertError(lambda r: r["season"].pop("type_rule"), ["type_rule の top"])


if __name__ == "__main__":
  unittest.main()
