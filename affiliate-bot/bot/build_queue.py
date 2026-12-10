"""投稿キューを作る（AI不使用・テンプレート＋データ＋過去成績で自動生成）。

- 価値提供投稿（リンクなし・安い）でフォロワーを増やす
- affiliate_slots の時刻だけアフィリエイト投稿（【PR】付き・リンクあり）
- 反応が良いテンプレ／稼げる商品ほど選ばれやすくなる（探索あり）
"""
from __future__ import annotations

import math
import random
from datetime import datetime, timedelta

from . import core
from .rank_programs import usable_epc_map

PRIOR_N = 2


def _rng(key: str) -> random.Random:
    return random.Random(key)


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


def make_value(cfg, at, queue, stats, rng) -> dict | None:
    topics = core.read_csv("value_topics.csv")
    used = _recent(queue, "value", at, cfg["schedule"]["topic_cooldown_days"])
    fresh = [t for t in topics if t["id"] not in used] or topics
    if not fresh:
        return None
    topic = rng.choice(fresh)
    templates = core.load_templates("value")
    weights = template_weights(templates, stats, cfg["learning"]["exploration"])
    comp = cfg["compliance"]
    has_picks = bool(valid_products(usable_epc_map()))  # まとめページが空なら誘導しない
    for _ in range(len(templates) * 2):
        t = _weighted_pick(rng, templates, weights)
        text = t["text"].format_map(topic)
        if has_picks and rng.random() < comp["profile_cta_rate"]:
            with_cta = f"{text}\n\n{comp['profile_cta']}"
            if core.fits(with_cta):
                text = with_cta
        if core.fits(text):
            return {"kind": "value", "template_id": t["id"], "ref_id": topic["id"], "text": text, "has_link": False}
    return None


def make_affiliate(cfg, at, queue, stats, rng) -> dict | None:
    epc_map = usable_epc_map()
    products = valid_products(epc_map)
    used = _recent(queue, "affiliate", at, cfg["schedule"]["product_cooldown_days"])
    products = [p for p in products if p["id"] not in used]
    if not products:
        return None
    exploration = cfg["learning"]["exploration"]
    product = _weighted_pick(rng, products, product_weights(products, stats, epc_map, exploration))
    templates = core.load_templates("affiliate")
    weights = template_weights(templates, stats, exploration)
    prefix = cfg["compliance"]["pr_prefix"]
    for _ in range(len(templates) * 2):
        t = _weighted_pick(rng, templates, weights)
        text = f"{prefix}{t['text'].format_map(product)}"
        if core.fits(text):
            return {"kind": "affiliate", "template_id": t["id"], "ref_id": product["id"], "text": text, "has_link": True}
    return None


def slot_times(cfg, start: datetime) -> list[tuple[datetime, str]]:
    sch = cfg["schedule"]
    res = []
    for d in range(sch["horizon_days"] + 1):
        day = (start + timedelta(days=d)).date()
        for hm in sch["slots"]:
            h, m = map(int, hm.split(":"))
            at = datetime(day.year, day.month, day.day, h, m, tzinfo=core.tz(cfg))
            if start <= at <= start + timedelta(days=sch["horizon_days"]):
                res.append((at, hm))
    return res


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
        rng = _rng(key)
        item = None
        if hm in cfg["schedule"]["affiliate_slots"]:
            item = make_affiliate(cfg, at, queue, stats, rng)
        if item is None:  # 有効な商品が無ければ価値提供投稿で埋める
            item = make_value(cfg, at, queue, stats, rng)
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
