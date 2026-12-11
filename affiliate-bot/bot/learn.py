"""成績を取得して学習データ（state/stats.json）を更新する。

読み取り課金を抑えるため、各投稿は「投稿から metrics_after_hours 経過後に1回だけ」取得。
フォロワー数は1日1回だけ記録。
スコア = (いいね + 2×RT + 2×リプ + 2×ブクマ + 3×リンククリック + 2×プロフクリック) / 表示回数
"""
from __future__ import annotations

from datetime import datetime, timedelta

from . import core
from .xapi import XAuthError, XClient, has_credentials


def engagement_score(m: dict) -> float:
    imp = m.get("impression_count") or 0
    if imp <= 0:
        return 0.0
    pts = (m.get("like_count", 0) + 2 * m.get("retweet_count", 0) + 2 * m.get("reply_count", 0)
           + 2 * m.get("bookmark_count", 0) + 2 * m.get("quote_count", 0)
           + 3 * m.get("url_link_clicks", 0) + 2 * m.get("user_profile_clicks", 0))
    return pts / imp


def apply_metrics(stats: dict, item: dict, m: dict) -> None:
    score = engagement_score(m)
    t = stats["templates"].setdefault(item["template_id"], {"n": 0, "sum": 0.0})
    t["n"] += 1
    t["sum"] = round(t["sum"] + score, 6)
    if item["kind"] == "affiliate":
        p = stats["products"].setdefault(item["ref_id"], {"n": 0, "clicks": 0})
        p["n"] += 1
        p["clicks"] += int(m.get("url_link_clicks", 0))
    item["metrics"] = m
    item["score"] = round(score, 6)


def run(cfg=None, client=None) -> None:
    cfg = cfg or core.load_config()
    if not (client or has_credentials()):
        print("X と連携していないため成績取得をスキップ")
        return
    try:
        client = client or XClient()
        _collect(cfg, client)
    except XAuthError as e:
        print(f"X との連携が切れているため成績取得を中止: {e}")
    except Exception as e:  # 成績が取れなくても、ページやレポートの更新は続ける
        print(f"成績を取得できませんでした（次回また試します）: {e}")


def _collect(cfg, client) -> None:
    now = core.now(cfg)
    queue = core.load_queue()
    stats = core.load_stats()
    budget = core.Budget(cfg)
    cost_read = cfg["budget"]["cost_read"]
    wait = timedelta(hours=cfg["learning"]["metrics_after_hours"])

    targets = [q for q in queue if q["status"] == "posted" and "metrics" not in q
               and now - datetime.fromisoformat(q["posted_at"]) >= wait][:100]
    if targets and budget.can_spend(cost_read * len(targets)):
        got = client.tweet_metrics([q["tweet_id"] for q in targets])
        budget.add(cost_read * len(targets))
        for q in targets:
            if q["tweet_id"] in got:
                apply_metrics(stats, q, got[q["tweet_id"]])
            else:  # 削除済みなど
                q["metrics"] = {}
        print(f"成績取得: {len(got)} 件")

    today = now.strftime("%Y-%m-%d")
    hist = stats.setdefault("followers", [])
    if (not hist or hist[-1]["date"] != today) and budget.can_spend(cost_read):
        me = client.me()
        budget.add(cost_read)
        hist.append({"date": today, "followers": me["public_metrics"]["followers_count"]})
        print(f"フォロワー: {hist[-1]['followers']}")

    core.save_queue(queue)
    core.save_stats(stats)


if __name__ == "__main__":
    run()
