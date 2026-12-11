"""投稿キューを作る（AI不使用・暦の計算＋テンプレート＋過去成績で自動生成）。

時刻ごとの投稿タイプは config.toml の [schedule.plan] で決める:
  almanac : 今日の暦（開運日・月の星座）。開運日は1行目を結論から
  tarot   : 今日のタロット1枚。決めた曜日は「A・B・Cから選ぶ」3択（答えは夜）
  evening : 月末は来月の開運日／日曜は来週の開運日／明日が開運日なら前日告知／それ以外は豆知識
  night   : 昼が3択なら答え合わせ／開運日の前夜などは【PR】付きの商品紹介（リンクあり）／それ以外は豆知識
  topic   : 豆知識
リンク付き【PR】は毎晩は出さない。出すのは「明日が開運日・新月・満月」「今日が天赦日」の夜だけで、
直近7日で config.toml [pr] max_per_week 件まで（強い開運日の枠を先に取っておく）。
反応が良いテンプレ／稼げる商品ほど選ばれやすくなる（探索あり）。
"""
from __future__ import annotations

import math
import random
from datetime import datetime, timedelta

from . import content, core, xapi
from .rank_programs import usable_epc_map

PRIOR_N = 2
TAROT_COOLDOWN_DAYS = 10
MATCH_BONUS = 3.0  # きっかけ（開運日／新月・満月）にぴったり合う商品を選びやすくする倍率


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
    """成績で重み付けした順にテンプレを試し、使える最初の (テンプレID, 本文) を返す。

    render にはテンプレート（id・text などの入った dict）を渡す。
    """
    if not templates:
        return None
    weights = template_weights(templates, ctx["stats"], ctx["cfg"]["learning"]["exploration"])
    rng = ctx["rng"]
    order = sorted(zip(templates, weights), key=lambda tw: rng.random() ** (1 / tw[1]), reverse=True)
    for t, _ in order:
        text = render(t)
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
    cfg = ctx["cfg"]
    d = ctx["at"].date()
    # ハッシュタグは手で投稿する間だけ（自動投稿でトレンドの話題に乗るのは X が禁止している）
    hashtag = xapi.effective_mode(cfg) == "manual" and cfg.get("content", {}).get("lucky_hashtag", False)
    return _item("almanac", d.isoformat(), _render(
        ctx, core.load_templates("almanac"),
        lambda t: content.almanac_text(d, t["text"], t.get("title", ""), hashtag)))


def _fresh_cards(ctx: dict) -> list[dict]:
    cards = core.read_csv("tarot.csv")
    used = _recent(ctx["queue"], "tarot", ctx["at"], TAROT_COOLDOWN_DAYS)
    for ref in _recent(ctx["queue"], "pick", ctx["at"], TAROT_COOLDOWN_DAYS):
        used.update(ref.split("+"))
    return [c for c in cards if c["id"] not in used] or cards


def _night_slot(ctx: dict) -> str | None:
    """同じ日の、今より後にある night 枠の時刻（"21:30" など）。"""
    now_hm = f"{ctx['at']:%H:%M}"
    later = [hm for hm, kind in ctx["cfg"]["schedule"]["plan"].items()
             if kind in ("night", "affiliate") and hm.zfill(5) > now_hm]
    return min(later) if later else None


def make_pick(ctx: dict) -> dict | None:
    """3択タロット（答えは同じ日の night 枠で出す）。PR を出す夜とは重ねない。"""
    reveal_at = _night_slot(ctx)
    cards = _fresh_cards(ctx)
    if not reveal_at or len(cards) < 3 or _pr_candidates(ctx)[0]:
        return None
    chosen = ctx["rng"].sample(cards, 3)
    h, m = map(int, reveal_at.split(":"))
    return _item("pick", "+".join(c["id"] for c in chosen), _render(
        ctx, core.load_templates("pick"), lambda t: content.pick_text(f"{h}:{m:02d}", t["text"])))


def make_tarot(ctx: dict) -> dict | None:
    if ctx["at"].weekday() in ctx["cfg"].get("content", {}).get("pick_weekdays", []):
        item = make_pick(ctx)
        if item:
            return item
    cards = _fresh_cards(ctx)
    if not cards:
        return None
    card = ctx["rng"].choice(cards)
    return _item("tarot", card["id"],
                 _render(ctx, core.load_templates("tarot"), lambda t: content.tarot_text(card, t["text"])))


def make_reveal(ctx: dict) -> dict | None:
    """昼に3択を出した日の夜：答え合わせ。"""
    day = ctx["at"].date().isoformat()
    pick = next((q for q in ctx["queue"] if q["kind"] == "pick" and q["scheduled_at"].startswith(day)
                 and q["status"] not in ("skipped", "failed")), None)
    if not pick:
        return None
    table = {c["id"]: c for c in core.read_csv("tarot.csv")}
    cards = [table[i] for i in pick["ref_id"].split("+") if i in table]
    if len(cards) != 3:
        return None
    item = _item("reveal", pick["ref_id"], _render(
        ctx, core.load_templates("reveal"), lambda t: content.reveal_text(cards, t["text"])))
    if item:
        item["pick_id"] = pick["id"]
    return item


def make_topic(ctx: dict) -> dict | None:
    topics = core.read_csv("value_topics.csv")
    used = _recent(ctx["queue"], "topic", ctx["at"], ctx["cfg"]["schedule"]["topic_cooldown_days"])
    fresh = [t for t in topics if t["id"] not in used] or topics
    if not fresh:
        return None
    topic = ctx["rng"].choice(fresh)
    return _item("topic", topic["id"],
                 _render(ctx, core.load_templates("value"), lambda t: _with_cta(ctx, t["text"].format_map(topic))))


def make_evening(ctx: dict) -> dict | None:
    d = ctx["at"].date()
    tomorrow = d + timedelta(days=1)
    if tomorrow.day == 1:  # 月末：来月の開運日カレンダー
        item = _item("monthly", f"{tomorrow:%Y-%m}", _render(
            ctx, core.load_templates("monthly"),
            lambda t: content.monthly_text(tomorrow.year, tomorrow.month, t["text"])))
        if item:
            return item
    if d.weekday() == 6:  # 日曜：来週の開運日まとめ
        item = _item("weekly", tomorrow.isoformat(), _render(
            ctx, core.load_templates("weekly"),
            lambda t: _with_cta(ctx, content.weekly_text(tomorrow, t["text"]))))
        if item:
            return item
    item = _item("eve", tomorrow.isoformat(), _render(
        ctx, core.load_templates("eve"), lambda t: content.eve_text(tomorrow, t["text"])))
    return item or make_topic(ctx)


# ---------- 夜：リンク付き【PR】 ----------

def _trigger(p: dict) -> str:
    """商品を出すきっかけ：kaiun=開運日だけ / moon=新月・満月だけ / any=どちらでも。"""
    return (p.get("trigger") or "").strip() or "any"


def _eligible(occasion: dict, products: list[dict]) -> list[dict]:
    return [p for p in products if _trigger(p) in ("any", occasion["kind"])]


def _pr_candidates(ctx: dict, day=None) -> tuple[dict | None, list[dict]]:
    """その日の夜に PR を出すきっかけと、出せる商品（どちらか欠ければ (None, [])）。"""
    occasion = content.pr_occasion(day or ctx["at"].date())
    if not occasion:
        return None, []
    pool = _eligible(occasion, valid_products(usable_epc_map()))
    return (occasion, pool) if pool else (None, [])


def _pr_allowed(ctx: dict, occasion: dict) -> bool:
    """直近7日の件数＋これから来るもっと強い開運日の分で、週の上限に収まるか。"""
    if occasion["top"]:
        return True  # 天赦日の前夜・当日は、下の「先取り」で枠を確保してある
    at = ctx["at"]
    since = (at - timedelta(days=6)).replace(hour=0, minute=0)
    recent = sum(1 for q in ctx["queue"]
                 if q["kind"] == "affiliate" and q["status"] not in ("skipped", "failed")
                 and since <= datetime.fromisoformat(q["scheduled_at"]) < at)
    reserved = 0
    for k in range(1, 7):
        nxt, _ = _pr_candidates(ctx, at.date() + timedelta(days=k))
        if nxt and nxt["rank"] > occasion["rank"]:
            reserved += 1
    return recent + reserved < ctx["cfg"].get("pr", {}).get("max_per_week", 3)


def make_pr(ctx: dict) -> dict | None:
    cfg = ctx["cfg"]
    occasion, pool = _pr_candidates(ctx)
    if not occasion or not _pr_allowed(ctx, occasion):
        return None
    used = _recent(ctx["queue"], "affiliate", ctx["at"], cfg["schedule"]["product_cooldown_days"])
    matched = [p for p in pool if _trigger(p) == occasion["kind"]]
    if occasion["top"] and matched:
        # 天赦日は財布など「開運日に合わせて使い始める物」に絞る（再投稿の間隔より優先）
        fresh = [p for p in matched if p["id"] not in used] or matched
    else:
        fresh = [p for p in pool if p["id"] not in used] or (pool if occasion["top"] else [])
    if not fresh:
        return None
    epc_map = usable_epc_map()
    weights = product_weights(fresh, ctx["stats"], epc_map, cfg["learning"]["exploration"])
    weights = [w * (MATCH_BONUS if _trigger(p) == occasion["kind"] else 1.0) for p, w in zip(fresh, weights)]
    product = _weighted_pick(ctx["rng"], fresh, weights)

    prefix = cfg["compliance"]["pr_prefix"]
    caution = (product.get("caution") or "").strip()
    fields = {**product, **occasion, "caution": f"\n※{caution}" if caution else ""}
    templates = core.load_templates("affiliate")
    # 同じ型の文面が続かないよう、直近2回の PR で使った型は後回しにする
    last = [q["template_id"] for q in ctx["queue"] if q["kind"] == "affiliate"
            and q["status"] not in ("skipped", "failed") and q["scheduled_at"] < ctx["at"].isoformat()][-2:]
    groups = []
    for when in dict.fromkeys((_trigger(product), "any")):  # 合う型が入らなければ汎用の型で
        same = [t for t in templates if t.get("when", "any") == when and not t.get("fallback")]
        groups += [[t for t in same if t["id"] not in last], [t for t in same if t["id"] in last]]
    groups.append([t for t in templates if t.get("fallback")])  # どれも入らない時だけ使う短い型
    for group in groups:
        rendered = _render(ctx, group, lambda t: f"{prefix}{t['text'].format_map(fields)}")
        if rendered:
            return _item("affiliate", product["id"], rendered, has_link=True)
    return None


def make_night(ctx: dict) -> dict | None:
    return make_reveal(ctx) or make_pr(ctx)


MAKERS = {
    "almanac": make_almanac,
    "tarot": make_tarot,
    "evening": make_evening,
    "night": make_night,
    "affiliate": make_night,  # 旧設定名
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
    # まだ時刻が来ていない投稿は毎回作り直す（商品リンクの追加や成績の変化をすぐ反映するため）
    queue = [q for q in queue
             if not (q["status"] == "pending" and datetime.fromisoformat(q["scheduled_at"]) > now)]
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
