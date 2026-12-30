"""テストを動かし、遅い順に時間を表示する。CI（pages.yml の test）はこれで動かす（#875）。

  python tools/run_tests.py             # tests/ のすべて（python -m unittest discover -s tests と同じ）
  python tools/run_tests.py <フォルダ>  # ほかのフォルダのテスト

1 件か合計の時間が上限を超えたら、GitHub Actions の警告（::warning）を出す。CI の機械の速さはぶれるので、失敗にはしない。
警告が出たら、テストの中で本番と同じ量の模擬戦をしていないかを見る（README の「テストの種類」）。
遅いテスト（CRYEPIS_SLOW_TESTS=1）も動かすときは、長くてよいので警告を出さない。
"""

import os
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEST_LIMIT = 15.0  # 1 件の時間の上限（秒）
TOTAL_LIMIT = 150.0  # 合計の時間の上限（秒）
SHOWN = 10  # 遅い順に表示する数


def warnings(durations: list[tuple[str, float]], total: float) -> list[str]:
  """上限を超えた時間の警告の文。durations は (テストの名前, 秒) の並び、total は全体にかかった秒。"""
  out = [
    f"テストに {sec:.0f} 秒かかっています（1 件の上限は {TEST_LIMIT:.0f} 秒）: {name.splitlines()[0]}"
    for name, sec in sorted(durations, key=lambda d: -d[1])
    if sec > TEST_LIMIT
  ]
  if total > TOTAL_LIMIT:
    out.append(f"テスト全体に {total:.0f} 秒かかっています（上限は {TOTAL_LIMIT:.0f} 秒）")
  return out


def main(argv: list[str]) -> int:
  start = argv[0] if argv else str(ROOT / "tests")
  suite = unittest.defaultTestLoader.discover(start)
  begin = time.monotonic()
  result = unittest.TextTestRunner(durations=SHOWN).run(suite)
  total = time.monotonic() - begin
  if not os.environ.get("CRYEPIS_SLOW_TESTS"):
    for text in warnings(result.collectedDurations, total):
      print(f"::warning title=テストが遅い::{text}")
  return 0 if result.wasSuccessful() and result.testsRun else 1  # 1 件も見つからないのも失敗


if __name__ == "__main__":
  sys.exit(main(sys.argv[1:]))
