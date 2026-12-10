"""一括実行：キュー作成 → 投稿 → 成績学習 → まとめページ・レポート更新。

  python -m bot.run          # 全部
  python -m bot.run post     # 投稿だけ
"""
from __future__ import annotations

import sys

from . import build_queue, build_site, learn, post, rank_programs, report


def main(argv: list[str]) -> None:
    steps = argv or ["queue", "post", "learn", "site", "report"]
    table = {
        "rank": rank_programs.main,
        "queue": build_queue.build,
        "post": post.main,
        "learn": learn.run,
        "site": build_site.main,
        "report": report.main,
    }
    for s in steps:
        table[s]()


if __name__ == "__main__":
    main(sys.argv[1:])
