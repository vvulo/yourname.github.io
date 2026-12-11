"""運用レポート out/REPORT.md を作る（GitHub 上でそのまま読める）。"""
from __future__ import annotations

from . import core


def main() -> None:
    cfg = core.load_config()
    stats = core.load_stats()
    queue = core.load_queue()
    budget = core.Budget(cfg)
    earnings = core.read_csv("earnings.csv")
    total_yen = sum(float(r["yen"] or 0) for r in earnings if r.get("yen"))

    posted = [q for q in queue if q["status"] == "posted"]
    lines = [f"# 運用レポート（{core.now(cfg):%Y-%m-%d %H:%M}）", ""]

    hist = stats.get("followers", [])
    if hist:
        first, last = hist[0], hist[-1]
        lines += [f"- フォロワー: **{last['followers']}**（{first['date']} から {last['followers'] - first['followers']:+d}）"]
    lines += [
        f"- 投稿済み: {len(posted)} 件（うちアフィリエイト {sum(q['kind'] == 'affiliate' for q in posted)} 件）",
        f"- 記録済みアフィリエイト報酬: {total_yen:,.0f} 円（data/earnings.csv）",
        f"- 今月の X API 費用（見積）: ${budget.spent:.2f} / ${cfg['budget']['monthly_usd_limit']:.2f}",
        "",
        "## テンプレート別の反応（高い順）",
        "",
        "| テンプレ | 回数 | 平均スコア |",
        "|---|---|---|",
    ]
    ts = sorted(stats.get("templates", {}).items(), key=lambda kv: kv[1]["sum"] / max(kv[1]["n"], 1), reverse=True)
    for tid, s in ts:
        lines.append(f"| {tid} | {s['n']} | {s['sum'] / max(s['n'], 1):.4f} |")
    lines += ["", "## 商品別クリック", "", "| 商品 | 投稿回数 | クリック |", "|---|---|---|"]
    for pid, s in sorted(stats.get("products", {}).items(), key=lambda kv: kv[1]["clicks"], reverse=True):
        lines.append(f"| {pid} | {s['n']} | {s['clicks']} |")
    by_source: dict[str, list[float]] = {}
    for r in earnings:
        row = by_source.setdefault((r.get("source") or "").strip() or "（未記入）", [0.0, 0.0])
        for i, key in enumerate(("clicks", "yen")):
            try:
                row[i] += float(r.get(key) or 0)
            except ValueError:
                pass
    if by_source:
        lines += ["", "## 入口別のクリックと報酬（data/earnings.csv）", "", "| 入口 | クリック | 報酬(円) |", "|---|---|---|"]
        lines += [f"| {k} | {v[0]:,.0f} | {v[1]:,.0f} |" for k, v in sorted(by_source.items())]
    pr_recent = [q for q in queue if q["kind"] == "affiliate" and q["status"] in ("posted", "manual", "pending")][-8:]
    if pr_recent:
        lines += ["", "## 最近のリンク付きPR（開運日ごとの成果を見る単位）", ""]
        lines += [f"- {q['scheduled_at'][:10]} `{q['ref_id']}` {q['text'].splitlines()[0]}" for q in pr_recent]
    lines += ["", "## 反応が良かった投稿 TOP5", ""]
    for q in sorted([q for q in posted if "score" in q], key=lambda q: q["score"], reverse=True)[:5]:
        first_line = q["text"].splitlines()[0]
        lines.append(f"- {q['score']:.4f} `{q['template_id']}` {first_line}")
    failed = [q for q in queue if q["status"] == "failed"]
    if failed:
        lines += ["", "## ⚠ 投稿失敗", ""] + [f"- {q['id']}: {q.get('reason', '')}" for q in failed[-5:]]
    core.OUT.mkdir(exist_ok=True)
    (core.OUT / "REPORT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("out/REPORT.md を更新しました")


if __name__ == "__main__":
    main()
