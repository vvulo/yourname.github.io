"""投稿キューを作る（AI不使用・暦の計算＋テンプレート＋過去成績で自動生成）。

時刻ごとの投稿タイプは config.toml の [schedule.plan] で決める:
  almanac   : 今日の暦（開運日・月の星座）
  tarot     : 今日のタロット1枚
  evening   : 月末は来月の開運日／日曜は来週の開運日／明日が開運日なら前日告知／それ以外は豆知識
  affiliate : 【PR】付きの商品紹介（リンクあり）。開運日の前は財布などを優先
  topic     : 豆知識
反応が良いテンプレ／稼げる商品ほど選ばれやすくなる（探索あり）。
"""
from __future__ import annotations

import math
import random
from datetime import datetime, timedelta

from . import content, core
from .rank_programs import usable_epc_map

PRIOR_N = 2
TAROT_COOLDOWN_DAYS = 10


def _weighted_pick(rng: random.Random, items: list, weights: list[float]):
    total = sum(weights)
    if total <= 0:
        return rng.choice(items)
    r = rng.uniform(0, total)
    acc = 0.0
    for it, w in zip(items, weights):
        acc += w
        if r <= acc:
            return it
    return items[-1]


def template_weights(templates: list[dict], stats: dict, exploration: float) -> list[float]:
    ts = stats.get("templates", {})
    rates = [v["sum"] / v["n"] for v in ts.values() if v.get("n")]
    prior = sum(rates) / len(rates) if rates else 0.02
    out = []
    for t in templates:
        s = ts.get(t["id"], {"n": 0, "sum": 0.0})
        mean = (s["sum"] + prior * PRIOR_N) / (s["n"] + PRIOR_N)
        out.append(max(mean, 1e-6) * (1 + exploration / math.sqrt(s["n"] + 1)))
    return out


def product_weights(products: list[dict], stats: dict, epc_map: dict, exploration: float) -> list[float]:
    ps = stats.get("products", {})
    earnings: dict[str, float] = {}
    for row in core.read_csv("earnings.csv"):
        try:
            earnings[row["product_id"]] = earnings.get(row["product_id"], 0.0) + float(row["yen"] or 0)
        except ValueError:
            pass
    out = []
    for p in products:
        base = epc_map.get(p["program_id"], 0.0)
        s = ps.get(p["id"], {"n": 0, "clicks": 0})
        earned = earnings.get(p["id"], 0.0)
        observed = earned if earned > 0 else s.get("clicks", 0) * base
        value = (observed + base * 5 * PRIOR_N) / (s["n"] + PRIOR_N)  # 事前分布: 1投稿5クリック
        out.append(max(value, 1e-6) * (1 + exploration / math.sqrt(s["n"] + 1)))
    return out


def valid_products(epc_map: dict) -> list[dict]:
    """リンクが入っていて、X に掲載できる案件の商品だけ。"""
    res = []
    for p in core.read_csv("products.csv"):
        url = (p.get("url") or "").strip()
        if core.PLACEHOLDER in url or not url.startswith("http"):
            continue
        if p.get("program_id") not in epc_map:
            continue
        res.append(p)
    return res


def _recent(queue: list[dict], kind: str, at: datetime, days: int) -> set[str]:
    cutoff = at - timedelta(days=days)
    return {
        q["ref_id"] for q in queue
        if q["kind"] == kind and q["status"] != "skipped"
        and datetime.fromisoformat(q["scheduled_at"]) >= cutoff
    }


def _render(ctx: dict, templates: list[dict], render) -> tuple[str, str] | None:
    """成績で重み付けした順にテンプレを試し、使える最初の (テンプレID, 本文) を返す。"""
    weights = template_weights(templates, ctx["stats"], ctx["cfg"]["learning"]["exploration"])
    rng = ctx["rng"]
    order = sorted(zip(templates, weights), key=lambda tw: rng.random() ** (1 / tw[1]), reverse=True)
    for t, _ in order:
        text = render(t["text"])
        if text and core.fits(text) and core.is_clean(text, ctx["cfg"]):
            return t["id"], text
    return None


def _item(kind: str, ref_id: str, rendered: tuple[str, str] | None, has_link: bool = False) -> dict | None:
    if not rendered:
        return None
    return {"kind": kind, "template_id": rendered[0], "ref_id": ref_id, "text": rendered[1], "has_link": has_link}


def _with_cta(ctx: dict, text: str | None) -> str | None:
    comp = ctx["cfg"]["compliance"]
    if text and ctx["rng"].random() < comp["profile_cta_rate"]:
        longer = f"{text}\n\n{comp['profile_cta']}"
        if core.fits(longer):
            return longer
    return text


def make_almanac(ctx: dict) -> dict | None:
    d = ctx["at"].date()
    return _item("almanac", d.isoformat(),
                 _render(ctx, core.load_templates("almanac"), lambda t: content.almanac_text(d, t)))


def make_tarot(ctx: dict) -> dict | None:
    cards = core.read_csv("tarot.csv")
    used = _recent(ctx["queue"], "tarot", ctx["at"], TAROT_COOLDOWN_DAYS)
    fresh = [c for c in cards if c["id"] not in used] or cards
    if not fresh:
        return None
    card = ctx["rng"].choice(fresh)
    return _item("tarot", card["id"],
                 _render(ctx, core.load_templates("tarot"), lambda t: content.tarot_text(card, t)))


def make_topic(ctx: dict) -> dict | None:
    topics = core.read_csv("value_topics.csv")
    used = _recent(ctx["queue"], "topic", ctx["at"], ctx["cfg"]["schedule"]["topic_cooldown_days"])
    fresh = [t for t in topics if t["id"] not in used] or topics
    if not fresh:
        return None
    topic = ctx["rng"].choice(fresh)
    return _item("topic", topic["id"],
                 _render(ctx, core.load_templates("value"), lambda t: _with_cta(ctx, t.format_map(topic))))


def make_evening(ctx: dict) -> dict | None:
    d = ctx["at"].date()
    tomorrow = d + timedelta(days=1)
    if tomorrow.day == 1:  # 月末：来月の開運日カレンダー
        item = _item("monthly", f"{tomorrow:%Y-%m}", _render(
            ctx, core.load_templates("monthly"),
            lambda t: content.monthly_text(tomorrow.year, tomorrow.month, t)))
        if item:
            return item
    if d.weekday() == 6:  # 日曜：来週の開運日まとめ
        item = _item("weekly", tomorrow.isoformat(), _render(
            ctx, core.load_templates("weekly"), lambda t: _with_cta(ctx, content.weekly_text(tomorrow, t))))
        if item:
            return item
    item = _item("eve", tomorrow.isoformat(), _render(
        ctx, core.load_templates("eve"), lambda t: content.eve_text(tomorrow, t)))
    return item or make_topic(ctx)


def make_affiliate(ctx: dict) -> dict | None:
    cfg = ctx["cfg"]
    epc_map = usable_epc_map()
    used = _recent(ctx["queue"], "affiliate", ctx["at"], cfg["schedule"]["product_cooldown_days"])
    products = valid_products(epc_map)

    def is_kaiun(p: dict) -> bool:
        return (p.get("trigger") or "").strip() == "kaiun"

    # 開運日の前日は財布など（trigger=kaiun）を優先し、それ以外の日は占いサービスなどを優先
    lucky = content.kaiun_context(ctx["at"].date())
    kaiun = [p for p in products if is_kaiun(p) and p["id"] not in used]
    if lucky and lucky["top"] and not kaiun:  # 天赦日の前日だけは再投稿の間隔を無視する
        kaiun = [p for p in products if is_kaiun(p)]
    other = [p for p in products if not is_kaiun(p) and p["id"] not in used]
    use_kaiun = bool(lucky and kaiun)
    if use_kaiun:
        pool = kaiun
    elif any(not is_kaiun(p) for p in products):
        pool = other  # 財布などは開運日の前日用に取っておく（空なら豆知識の枠になる）
    else:
        pool = kaiun
    if not pool:
        return None
    exploration = cfg["learning"]["exploration"]
    product = _weighted_pick(ctx["rng"], pool, product_weights(pool, ctx["stats"], epc_map, exploration))

    when = "kaiun" if use_kaiun else "any"
    templates = [t for t in core.load_templates("affiliate") if t.get("when", "any") == when]
    prefix = cfg["compliance"]["pr_prefix"]
    fields = {**product, **(lucky or {})}
    return _item("affiliate", product["id"],
                 _render(ctx, templates, lambda t: f"{prefix}{t.format_map(fields)}"), has_link=True)


MAKERS = {
    "almanac": make_almanac,
    "tarot": make_tarot,
    "evening": make_evening,
    "affiliate": make_affiliate,
    "topic": make_topic,
}


def slot_times(cfg, start: datetime) -> list[tuple[datetime, str]]:
    sch = cfg["schedule"]
    res = []
    for d in range(sch["horizon_days"] + 1):
        day = (start + timedelta(days=d)).date()
        for hm in sch["plan"]:
            h, m = map(int, hm.split(":"))
            at = datetime(day.year, day.month, day.day, h, m, tzinfo=core.tz(cfg))
            if start <= at <= start + timedelta(days=sch["horizon_days"]):
                res.append((at, hm))
    return sorted(res)


def build(cfg=None) -> list[dict]:
    cfg = cfg or core.load_config()
    now = core.now(cfg)
    queue = [q for q in core.load_queue()
             if datetime.fromisoformat(q["scheduled_at"]) >= now - timedelta(days=90)]
    stats = core.load_stats()
    existing = {q["scheduled_at"] for q in queue}
    added = 0
    for at, hm in slot_times(cfg, now):
        key = at.isoformat()
        if key in existing:
            continue
        ctx = {"cfg": cfg, "at": at, "queue": queue, "stats": stats, "rng": random.Random(key)}
        kind = cfg["schedule"]["plan"][hm]
        item = MAKERS[kind](ctx) or make_topic(ctx)  # 作れない枠は豆知識で埋める
        if item is None:
            continue
        item.update({"id": f"{at:%Y%m%d%H%M}", "scheduled_at": key, "status": "pending"})
        queue.append(item)
        added += 1
    core.save_queue(queue)
    print(f"queue: +{added} 件追加（合計 {len(queue)} 件）")
    return queue


if __name__ == "__main__":
    build()
