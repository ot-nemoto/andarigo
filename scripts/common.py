"""スクリプトで共通に使う部品（警告の出力・表示幅）。"""

from __future__ import annotations

import sys
import unicodedata
from datetime import timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE_TITLE = "Andarigo"
JST = timezone(timedelta(hours=9))


def warn(msg: str) -> None:
  """GitHub Actions のサマリーに警告として表示する（ローカルではただの出力）。"""
  print(f"::warning::{msg}", file=sys.stderr)


WIDE = "★"  # 幅が決まっていない（East Asian Width が A）が、全角で出ることが多い文字


def width(s: str) -> int:
  """全角文字を 2 として数えた表示幅。★ は日本語のフォントでは全角で出ることが多いので、2 として数える。"""
  return sum(2 if unicodedata.east_asian_width(c) in "WF" or c in WIDE else 1 for c in s)


def bar(value: int, top: int, bar_w: int) -> str:
  """top を bar_w とした横棒。フォント差でずれにくいよう █ だけを使い、value が 1 以上なら最低 1 つは出す。"""
  n = max(1, round(bar_w * value / top)) if top and value > 0 else 0
  return "█" * n + " " * (bar_w - n)
