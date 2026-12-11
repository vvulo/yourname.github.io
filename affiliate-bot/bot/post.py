"""予定時刻を過ぎた投稿を処理する。

api モード   : リンクなしの投稿を X API で送る（予算上限・遅延上限をチェック）。
               リンク付き【PR】は config.toml [pr] via_api=false の間は送らず、out/TODAY.md に出す
manual モード: すべて out/TODAY.md にワンタップ投稿リンクとして書き出す（X API 不要・無料）
"""
from __future__ import annotations

import urllib.parse
from datetime import datetime, timedelta

from . import content, core, xapi
from .xapi import XAuthError, XClient


KIND_LABELS = {
    "almanac": "🌙今日の暦", "tarot": "🔮タロット", "pick": "🔮3択タロット", "reveal": "🔮3択の答え合わせ",
    "eve": "📌開運日の前日告知", "weekly": "🗓来週の開運日", "monthly": "🗓来月の開運日",
    "topic": "💡豆知識", "affiliate": "🔗PR（アフィリエイト）",
}
MONTHLY_IMAGES = core.ROOT / "brand" / "monthly"
HINTS = {
    "affiliate": "手で投稿します。投稿画面で広告のラベル（有償パートナーシップ）を付けられる時はオンに。"
                 "文面は自分の言葉でひとこと変えると、同じ文の繰り返しになりません。",
    "pick": "夜に答え合わせの投稿が出ます。リプが来たら「いいね」だけでも返すと喜ばれます。",
    "almanac": "大きな開運日は、この投稿をその日だけプロフィールに固定するのもおすすめです。",
}


def _due(queue, now):
    return [q for q in queue if q["status"] == "pending" and datetime.fromisoformat(q["scheduled_at"]) <= now]


def _by_hand(cfg, item, since=None, by_id=None) -> bool:
    """API モードでも手で投稿するもの。リンク付きと、X と連携する前に予定時刻が来ていた分
    （連携前は手で投稿する一覧に出していたので、自動で送ると二重になりかねない）。
    手で投稿した3択の答え合わせも、同じく手で投稿する。"""
    if item["has_link"] and not cfg.get("pr", {}).get("via_api", False):
        return True
    if since and datetime.fromisoformat(item["scheduled_at"]).timestamp() < since:
        return True
    pick = (by_id or {}).get(item.get("pick_id")) if item["kind"] == "reveal" else None
    return bool(pick) and pick["status"] == "pending" and _by_hand(cfg, pick, since)


def _api_text(item) -> str:
    """自動で送る文面。手で投稿していた間に作られた分にハッシュタグが残っていたら外す
    （自動投稿でトレンドの話題に乗るのは X が禁止している）。"""
    lines = item["text"].rstrip().split("\n")
    if item["kind"] == "almanac" and lines[-1].startswith("#"):
        return "\n".join(lines[:-1]).rstrip()
    return item["text"]


def run_api(cfg, queue, now, client=None) -> int:
    """連携が切れていたら XAuthError を出す（呼び出し側で manual に切り替える）。"""
    budget = core.Budget(cfg)
    max_delay = timedelta(minutes=cfg["schedule"]["max_delay_minutes"])
    by_id = {q["id"]: q for q in queue}
    posted = 0
    ready = False
    since = xapi.linked_since()
    for item in _due(queue, now):
        if _by_hand(cfg, item, since, by_id):
            continue  # pending のまま TODAY.md に出す
        if core.PLACEHOLDER in item["text"]:
            item.update(status="skipped", reason="placeholder")
            continue
        if now - datetime.fromisoformat(item["scheduled_at"]) > max_delay:
            item.update(status="skipped", reason="late")
            continue
        if item["kind"] == "reveal" and by_id.get(item.get("pick_id"), {}).get("status") != "posted":
            item.update(status="skipped", reason="no_pick")  # 昼の3択が出ていないのに答えだけ出さない
            continue
        cost = cfg["budget"]["cost_link_post" if item["has_link"] else "cost_post"]
        if not budget.can_spend(cost):
            item.update(status="skipped", reason="budget")
            print(f"予算上限のためスキップ: {item['id']}")
            continue
        if not ready:  # 認証でつまずいた時は投稿の失敗にせず、pending のまま残す
            try:
                client = client or XClient()
                client.ensure_fresh()
            except XAuthError:
                raise
            except Exception as e:
                print(f"X に接続できないため、今回は見送ります: {e}")
                break
            ready = True
        text = _api_text(item)
        try:
            tweet_id = client.post(text)
        except XAuthError:
            raise
        except Exception as e:  # 失敗は再試行しない（二重投稿防止）
            item.update(status="failed", reason=str(e)[:300])
            print(f"投稿失敗: {item['id']}: {e}")
            continue
        budget.add(cost)
        item.update(status="posted", text=text, tweet_id=tweet_id, posted_at=now.isoformat())
        posted += 1
        print(f"投稿: {item['id']} ({item['kind']}) -> {tweet_id}")
    return posted


def intent_url(text: str) -> str:
    return "https://x.com/intent/post?text=" + urllib.parse.quote(text, safe="")


def _monthly_image(year: int, month: int) -> str | None:
    """その月の開運日一覧の画像（out/TODAY.md から見た相対パス）。無ければ None。"""
    name = f"{year}-{month:02d}.jpg"
    return f"../brand/monthly/{name}" if (MONTHLY_IMAGES / name).exists() else None


def _entry(title: str, text: str, notes: list[str]) -> list[str]:
    lines = [f"## {title}", "", "```", text, "```", ""]
    if notes:
        lines += [f"- {n}" for n in notes] + [""]
    return lines + [f"[👉 投稿する]({intent_url(text)})", ""]


def run_manual(cfg, queue, now, links_only: bool = False) -> None:
    """out/TODAY.md を書き出す。links_only=True なら手で投稿するもの（リンク付き）だけ。"""
    today = now.date()
    for item in queue:  # 前日以前の未投稿は manual 扱いにして一覧から外す
        if item["status"] == "pending" and datetime.fromisoformat(item["scheduled_at"]).date() < today:
            item["status"] = "manual"
    lines = [
        f"# 今日と明日の投稿（{now:%Y-%m-%d %H:%M} 更新）",
        "",
        "時刻になったら「投稿する」をタップ → X アプリで送信。"
        + ("（リンクなしの投稿は自動で送られます。ここにあるのは手で投稿する分だけです）" if links_only else ""),
        "",
    ]
    since = xapi.linked_since() if links_only else None
    by_id = {q["id"]: q for q in queue}
    if cfg["mode"]["post_mode"] == "api" and not links_only:
        status = xapi.connection_status()
        if status == "reconnect":
            lines += ["> ⚠️ X との連携が切れているため、自動投稿が止まっています。"
                      "GitHub の Actions →「X連携」→ Run workflow でつなぎ直してください。"
                      "それまでは下のリンクから手で投稿できます。", ""]
        elif status == "unlinked":
            lines += ["> ℹ️ X のキーは登録済みです。GitHub の Actions →「X連携」→ Run workflow を実行すると、"
                      "リンクなしの投稿が自動になります。", ""]
    shown = 0
    for item in queue if links_only else []:  # 自動で送れなかった分は、理由を添えて手で投稿できるようにする
        at = datetime.fromisoformat(item["scheduled_at"])
        if item["status"] == "failed" and at.date() == today:
            label = KIND_LABELS.get(item["kind"], item["kind"])
            reason = item.get("reason", "")[:160].replace("`", "'")
            lines += _entry(f"{at:%m/%d %H:%M}  {label}（自動投稿に失敗）", item["text"],
                            [f"X が受け付けませんでした：`{reason}`", "まだ間に合えば、下のリンクから手で投稿できます。"])
            shown += 1
    for item in queue:
        at = datetime.fromisoformat(item["scheduled_at"])
        if item["status"] != "pending" or at.date() > today + timedelta(days=1):
            continue
        if links_only and not _by_hand(cfg, item, since, by_id):
            continue
        notes = [HINTS[item["kind"]]] if item["kind"] in HINTS else []
        if item["kind"] == "almanac" and not any(t in item["text"].splitlines()[0] for t in ("天赦日", "一粒万倍日")):
            notes = []  # 固定の案内は大きな開運日の朝だけ
        if item["kind"] == "monthly":
            y, m = map(int, item["ref_id"].split("-"))
            image = _monthly_image(y, m)
            if image and m % 2 == 1:  # 画像あり・なしを月ごとに交互にして反応を比べる
                notes.append(f"今月は画像つきで投稿します → [{m}月の開運日一覧の画像]({image})（開いて長押しで保存し、投稿に添付）")
            else:
                notes.append("今月は画像なし（文字だけ）で投稿します。画像つきの月と反応を比べるためです。")
        label = KIND_LABELS.get(item["kind"], item["kind"])
        lines += _entry(f"{at:%m/%d %H:%M}  {label}", item["text"], notes)
        shown += 1
    if not shown:
        lines += ["いま手で投稿するものはありません。", ""]

    # 固定ポスト：月が替わったら、その月の開運日一覧の画像を付けて差し替える
    pinned = content.pinned_text(today.month)
    image = _monthly_image(today.year, today.month)
    lines += ["---", "", f"## 📌 固定ポスト（{today.month}月分。月が替わったら投稿し直して固定）", ""]
    if image:
        lines += [f"![{today.month}月の開運日一覧]({image})", "",
                  "1. 上の画像を長押しして保存", "2. 「投稿する」をタップし、保存した画像を添付して送信",
                  "3. 投稿の「…」→「プロフィールに固定する」", ""]
    lines += ["```", pinned, "```", "", f"[👉 投稿する]({intent_url(pinned)})", ""]
    core.OUT.mkdir(exist_ok=True)
    (core.OUT / "TODAY.md").write_text("\n".join(lines), encoding="utf-8")
    print("out/TODAY.md を更新しました")


def main() -> None:
    cfg = core.load_config()
    now = core.now(cfg)
    queue = core.load_queue()
    mode = xapi.effective_mode(cfg)
    if mode == "api":
        try:
            run_api(cfg, queue, now)
        except XAuthError as e:
            print(f"X との連携が切れています。手で投稿する一覧に切り替えます: {e}")
            mode = "manual"
    elif cfg["mode"]["post_mode"] == "api":
        print(f"X と連携できていないため manual モードで動作します（状態: {xapi.connection_status()}）")
    run_manual(cfg, queue, now, links_only=(mode == "api"))
    core.save_queue(queue)


if __name__ == "__main__":
    main()
