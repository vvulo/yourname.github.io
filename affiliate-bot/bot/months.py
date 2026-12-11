"""月ごとの開運日データを JSON で出す（一覧画像 tools/monthly_image/render.js が使う）。

  python -m bot.months 2026-12 13   # 2026年12月から13か月分
"""
from __future__ import annotations

import json
import sys

from . import content


def summaries(start: str, count: int) -> list[dict]:
    year, month = map(int, start.split("-"))
    out = []
    for _ in range(count):
        out.append(content.month_summary(year, month))
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return out


if __name__ == "__main__":
    print(json.dumps(summaries(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 1), ensure_ascii=False))
