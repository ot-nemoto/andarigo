"""初討伐の証の家紋（tools/kamon.py・assets/img/kamon。#725）のテスト。"""

import copy
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import kamon  # noqa: E402

DB = json.loads((ROOT / "world" / "monsters.json").read_text(encoding="utf-8"))
DIR = ROOT / "assets" / "img" / "kamon"


class KamonTest(unittest.TestCase):
  def test_committed_files_are_up_to_date(self):
    """monsters.json の大物・主・drafts の全員に図案があり、コミットした SVG がいまの図案と同じ。
    落ちたら、docs/KAMON.md のとおりに図案を足して、python tools/kamon.py assets/img/kamon で作り直す。"""
    files = kamon.generate(DB)
    self.assertEqual(len(files), sum(len(DB[g]) for g in ("bosses", "elites", "drafts")))
    kamon.check(files, DIR)

  def test_missing_and_unused_marks_are_found(self):
    db = copy.deepcopy(DB)
    db["drafts"].append({"id": "new_foe", "name": "新顔", "kind": "elite"})
    with self.assertRaisesRegex(SystemExit, r"missing: \['new_foe'\]"):
      kamon.generate(db)
    db = copy.deepcopy(DB)
    gone = db["elites"].pop()["id"]
    with self.assertRaisesRegex(SystemExit, rf"unused: \['{gone}'\]"):
      kamon.generate(db)

  def test_file_problems_are_found(self):
    """ファイルの不足・中身の違いと、drafts から登場させたときに残った前のファイルを見つける。"""
    with tempfile.TemporaryDirectory() as d:
      root = Path(d) / "kamon"
      shutil.copytree(DIR, root)
      files = kamon.generate(DB)
      one, two = list(files)[:2]
      (root / one).unlink()
      (root / two).write_text("<svg/>", encoding="utf-8")
      with self.assertRaises(SystemExit) as e:
        kamon.check(files, root)
      self.assertEqual(str(e.exception), f"missing/changed: {[one, two]}, stale: []")
    db = copy.deepcopy(DB)
    foe = next(f for f in db["drafts"] if f["kind"] == "elite")
    db["drafts"].remove(foe)
    db["elites"].append(foe)
    with self.assertRaises(SystemExit) as e:
      kamon.check(kamon.generate(db), DIR)
    new, old = (f"{stage}/elite/{foe['id']}.svg" for stage in ("active", "drafts"))
    self.assertEqual(str(e.exception), f"missing/changed: {[new]}, stale: {[old]}")


if __name__ == "__main__":
  unittest.main()
