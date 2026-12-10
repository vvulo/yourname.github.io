"""予定時刻を過ぎた投稿を処理する。

api モード   : X API で投稿（予算上限・遅延上限をチェック）
manual モード: out/TODAY.md にワンタップ投稿リンクを書き出す（X API 不要・無料）
"""
from __future__ import annotations

import urllib.parse
from datetime import datetime, timedelta

from . import core
from .xapi import XClient, has_credentials


KIND_LABELS = {
    "almanac": "🌙今日の暦", "tarot": "🔮タロット", "eve": "📌開運日の前日告知", "weekly": "🗓来週の開運日",
    "monthly": "🗓来月の開運日", "topic": "💡豆知識", "affiliate": "🔗PR（アフィリエイト）",
}


def _due(queue, now):
    return [q for q in queue if q["status"] == "pending" and datetime.fromisoformat(q["scheduled_at"]) <= now]


def run_api(cfg, queue, now, client=None) -> int:
    budget = core.Budget(cfg)
    max_delay = timedelta(minutes=cfg["schedule"]["max_delay_minutes"])
    posted = 0
    for item in _due(queue, now):
        if core.PLACEHOLDER in item["text"]:
            item.update(status="skipped", reason="placeholder")
            continue
        if now - datetime.fromisoformat(item["scheduled_at"]) > max_delay:
            item.update(status="skipped", reason="late")
            continue
        cost = cfg["budget"]["cost_link_post" if item["has_link"] else "cost_post"]
        if not budget.can_spend(cost):
            item.update(status="skipped", reason="budget")
            print(f"予算上限のためスキップ: {item['id']}")
            continue
        client = client or XClient()
        try:
            tweet_id = client.post(item["text"])
        except Exception as e:  # 失敗は再試行しない（二重投稿防止）
            item.update(status="failed", reason=str(e)[:300])
            print(f"投稿失敗: {item['id']}: {e}")
            continue
        budget.add(cost)
        item.update(status="posted", tweet_id=tweet_id, posted_at=now.isoformat())
        posted += 1
        print(f"投稿: {item['id']} ({item['kind']}) -> {tweet_id}")
    return posted


def intent_url(text: str) -> str:
    return "https://x.com/intent/post?text=" + urllib.parse.quote(text, safe="")


def run_manual(cfg, queue, now) -> None:
    today = now.date()
    for item in queue:  # 前日以前の未投稿は manual 扱いにして一覧から外す
        if item["status"] == "pending" and datetime.fromisoformat(item["scheduled_at"]).date() < today:
            item["status"] = "manual"
    lines = [
        f"# 今日と明日の投稿（{now:%Y-%m-%d %H:%M} 更新）",
        "",
        "時刻になったら「投稿する」をタップ → X アプリで送信。",
        "",
    ]
    for item in queue:
        at = datetime.fromisoformat(item["scheduled_at"])
        if item["status"] != "pending" or at.date() > today + timedelta(days=1):
            continue
        label = KIND_LABELS.get(item["kind"], item["kind"])
        lines += [
            f"## {at:%m/%d %H:%M}  {label}",
            "",
            "```",
            item["text"],
            "```",
            "",
            f"[👉 投稿する]({intent_url(item['text'])})",
            "",
        ]
    core.OUT.mkdir(exist_ok=True)
    (core.OUT / "TODAY.md").write_text("\n".join(lines), encoding="utf-8")
    print("out/TODAY.md を更新しました")


def main() -> None:
    cfg = core.load_config()
    now = core.now(cfg)
    queue = core.load_queue()
    mode = cfg["mode"]["post_mode"]
    if mode == "api" and has_credentials():
        run_api(cfg, queue, now)
    else:
        if mode == "api":
            print("X API のキーが未設定のため manual モードで動作します")
        run_manual(cfg, queue, now)
    core.save_queue(queue)


if __name__ == "__main__":
    main()
