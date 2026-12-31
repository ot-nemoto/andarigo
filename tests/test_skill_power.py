"""スキルの強さの測定（scripts/skill_power.py）と、スキルのページでの表示のテスト（戦う回数は少なくして、数秒で終わらせる）。"""

import copy
import json
import re
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import common  # noqa: E402
import skill_power as P  # noqa: E402
import store  # noqa: E402
import website  # noqa: E402
import world as W  # noqa: E402

WORLD = W.load_world()
ROSTER = store.load_roster(WORLD)[:3]
NOW = datetime(2026, 12, 27, 4, 19, tzinfo=common.JST)


def small(world=WORLD, keep=("combo", "barrier", "ou")):
  """スキルを何種類かに減らした世界（測る時間を短くする）。"""
  world = copy.deepcopy(world)
  for table in (world["season"]["tactics"], world["season"]["blessings"]):
    ids = [x for x in table["list"] if x in keep]
    table["list"] = {x: table["list"][x] for x in ids}
  return world


class SkillsTest(unittest.TestCase):
  def test_every_skill_is_listed(self):
    """戦法・禁呪・加護の全部。season.json に足せば、測る一覧にも入る。"""
    want = set(WORLD["season"]["tactics"]["list"]) | set(WORLD["season"]["blessings"]["list"])
    self.assertEqual(set(P.skills(WORLD)), want)
    self.assertEqual({x["kind"] for x in P.skills(WORLD).values()}, set(website.SKILL_KINDS))
    self.assertFalse(set(WORLD["season"]["tactics"]["list"]) & set(WORLD["season"]["blessings"]["list"]))

  def test_skill_stats_are_found_from_the_effect(self):
    by_name = {x["name"]: set(P.skill_stats(WORLD, sid)) for sid, x in P.skills(WORLD).items()}
    for name, keys in {
      "連撃": {"art"},
      "鉄壁": {"guard", "sight"},
      "裂傷": {"art", "might"},
      "結界": {"guard", "sight"},
      "甘露": {"spi", "vit"},
      "流水": {"sight"},
    }.items():
      self.assertEqual(by_name[name], keys, name)
    self.assertTrue(all(by_name.values()))
    # 値を大きく変えて、効きがすぐ上限で止まるようになっても、元になる能力は同じ
    world = copy.deepcopy(WORLD)
    for table in (world["season"]["tactics"], world["season"]["blessings"]):
      for x in table["list"].values():
        x["value"] *= 3
    for sid in P.skills(WORLD):
      self.assertEqual(P.skill_stats(world, sid), P.skill_stats(WORLD, sid), sid)


class MeasureTest(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    cls.world = small()
    cls.people = P.base_subjects(cls.world, ROSTER)
    cls.result = P.measure(cls.world, cls.people, 4, 1)

  def test_shape(self):
    self.assertEqual(set(self.result["skills"]), set(P.skills(self.world)))
    self.assertEqual(self.result["people"], [store.full_name(row) for row in ROSTER])
    for sid, x in self.result["skills"].items():
      self.assertEqual(x["people"], len(ROSTER), sid)
      self.assertEqual(set(x["types"]), set(WORLD["season"]["types"]))
      self.assertAlmostEqual(x["duel"]["mean"], sum(x["gains"]) / len(ROSTER), delta=0.11)
      for f in P.FIGHTS:
        self.assertTrue(x[f]["low"] <= x[f]["mean"] <= x[f]["high"])

  def test_jobs_do_not_change_the_result(self):
    self.assertEqual(P.measure(self.world, self.people, 4, 1, jobs=3), self.result)

  def test_held_skills_are_skipped(self):
    """もう持っている人は測らない。全員が持っていれば、そのスキルは結果に入らない。"""
    sid = next(iter(self.result["skills"]))
    people = copy.deepcopy(self.people)
    people[0]["tactics"].append(sid)
    row = P.measure(self.world, people, 1, 1)["skills"][sid]
    self.assertEqual(row["people"], len(people) - 1)
    self.assertIsNone(row["gains"][0])
    for who in people[1:]:
      who["tactics"].append(sid)
    self.assertNotIn(sid, P.measure(self.world, people, 1, 1)["skills"])

  def test_now_counts_what_was_gained(self):
    """今のもののふは、特性で上がった分も込み。もとの能力の測定には入らない。"""
    state = store.new_state(WORLD, ROSTER[0])
    before = copy.deepcopy(state)
    state["skills"] = [{"kind": "flat", "stat": "might", "value": 7}]
    now = P.now_subjects(WORLD, [(ROSTER[0], state)])[0]
    self.assertEqual(now["stats"]["might"], before["stats"]["might"] + 7)
    self.assertEqual(P.base_subjects(WORLD, ROSTER)[0]["stats"], before["stats"])


class PicksTest(unittest.TestCase):
  def test_everyone_picks_the_best_up_to_the_slots(self):
    """1 人ずつ、上がり幅の大きい順に枠の数まで。0 以下（効かない）と、測っていないものは選ばない。"""
    ids = {k: [sid for sid, x in P.skills(WORLD).items() if x["kind"] == k] for k in website.SKILL_KINDS}
    tactics, forbidden, blessings = ids["elite"][:6], ids["boss"][:3], ids["blessing"][:3]
    gains = {sid: [float(i), 5.0] for i, sid in enumerate(tactics)}  # 1 人目は後ろほど効く。2 人目は同じ
    gains |= {sid: [-1.0, 3.0 - i] for i, sid in enumerate(forbidden)}
    gains |= dict(zip(blessings, ([0.0, 1.0], [2.0, None], [0.0, 0.0]), strict=True))
    view = {"people": ["a", "b"], "skills": {sid: {"gains": g} for sid, g in gains.items()}}
    got = P.picks(WORLD, view)
    self.assertEqual([got[x] for x in tactics], [1, 1, 2, 2, 1, 1])
    self.assertEqual([got[x] for x in forbidden], [1, 1, 0])
    self.assertEqual([got[x] for x in blessings], [1, 1, 0])


class FileTest(unittest.TestCase):
  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.path = Path(tmp.name) / "skill-power.json"
    self.world = small()

  def build(self, previous, world=None, entries=(), now=NOW):
    return P.build(world or self.world, ROSTER, list(entries), previous, now, duels=1, foes=1)

  def test_base_is_reused_while_the_rules_are_the_same(self):
    first = self.build({})
    self.path.write_text(json.dumps(first), encoding="utf-8")
    views = P.load(self.path)
    self.assertEqual(views, first["views"])  # 読み書きで変わらない
    self.assertNotIn("now", views)  # まだだれもいない
    entries = [(row, store.new_state(self.world, row)) for row in ROSTER]
    with mock.patch.object(P, "measure", wraps=P.measure) as measure:
      later = self.build(views, entries=entries, now=NOW.replace(day=28))
      self.assertEqual(measure.call_count, 1)  # 今のもののふだけ
    self.assertEqual(later["views"]["base"], first["views"]["base"])
    self.assertEqual(later["views"]["now"]["measured"], "2026-12-28T04:19:00+09:00")
    world = copy.deepcopy(self.world)
    next(iter(world["season"]["tactics"]["list"].values()))["value"] *= 2
    with mock.patch.object(P, "measure", wraps=P.measure) as measure:
      self.assertNotEqual(self.build(views, world)["views"]["base"]["rules"], first["views"]["base"]["rules"])
      self.assertEqual(measure.call_count, 1)

  def test_rules_follow_only_what_changes_the_fight(self):
    key = P.rules(WORLD, ROSTER)
    world = copy.deepcopy(WORLD)
    next(iter(world["season"]["tactics"]["list"].values()))["text"] = "説明"
    self.assertEqual(P.rules(world, ROSTER), key)
    next(iter(world["elites"].values()))["stats"]["might"] += 1
    self.assertNotEqual(P.rules(world, ROSTER), key)
    self.assertNotEqual(P.rules(WORLD, ROSTER[:2]), key)

  def test_broken_files_are_ignored(self):
    good = self.build({})
    self.assertEqual(P.load(None), {})
    self.assertEqual(P.load(self.path), {})  # ない
    for text in ("", "{", "[]", "{}", '{"views": []}', '{"views": {"base": {}}}', '{"views": {"base": null}}'):
      self.path.write_text(text, encoding="utf-8")
      self.assertEqual(P.load(self.path), {}, text)
    self.path.write_bytes(b"\xff\xfe")
    self.assertEqual(P.load(self.path), {})
    for path in (("people",), ("measured",), ("plain", "duel"), ("skills", next(iter(P.skills(self.world))), "gains")):
      bad = copy.deepcopy(good)
      at = bad["views"]["base"]
      for k in path[:-1]:
        at = at[k]
      at[path[-1]] = "x"
      self.path.write_text(json.dumps(bad), encoding="utf-8")
      self.assertEqual(P.load(self.path), {}, path)


class PageTest(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    cls.world = small()
    entries = [(row, store.new_state(cls.world, row)) for row in ROSTER]
    cls.views = P.build(cls.world, ROSTER, entries, {}, NOW, duels=1, foes=1)["views"]
    cls.rules = P.rules(cls.world, ROSTER)

  def data(self, html):
    return json.loads(re.search(r'id="sp-data">(.*?)</script>', html, re.S)[1])

  def test_section(self):
    html = website.build_skills(self.world, self.views, self.rules)
    for text in ("スキルの強さ", "はじめの能力", "今のもののふ", "12/27 4:19に測定", "どの型の相手に効くか"):
      self.assertIn(text, html)
    for text in (
      "何を測ったか",
      "+7 なら、100 回戦って勝つ数が 7 回増える",
      "読むときの注意",
      f"（{len(self.views['base']['people'])} 人なら {len(self.views['base']['people']) // P.EDGE} 人）",
      "何人に合うか",
      "こう読む",
    ):
      self.assertIn(text, html)
    self.assertNotIn("決まりが変わっている", html)
    data = self.data(html)
    self.assertEqual(list(data["views"]), ["base", "now"])
    self.assertEqual(data["views"]["base"]["picks"], P.picks(self.world, self.views["base"]))
    self.assertIsNone(data["views"]["now"]["picks"])  # 持っている人を測らないので、数えられない
    self.assertEqual({x["id"] for x in data["views"]["base"]["skills"]}, set(P.skills(self.world)))
    self.assertIn("決まりが変わっている", website.build_skills(self.world, self.views, "ほかの印"))

  def test_not_measured_yet(self):
    for views in (None, {}, {"base": {**self.views["base"], "skills": {}}}):
      html = website.build_skills(self.world, views)
      self.assertIn("まだ測っていません", html)
      self.assertNotIn("sp-data", html)

  def test_removed_skills_are_dropped_and_text_is_escaped(self):
    views = copy.deepcopy(self.views)
    views["base"]["skills"]["gone"] = next(iter(views["base"]["skills"].values()))
    views["base"]["people"][0] = "</script><b>"
    html = website.build_skills(self.world, views, self.rules)
    data = self.data(html)
    self.assertNotIn("gone", {x["id"] for x in data["views"]["base"]["skills"]})
    self.assertEqual(data["views"]["base"]["people"][0], "</script><b>")
    self.assertNotIn("</script><b>", html)


if __name__ == "__main__":
  unittest.main()
