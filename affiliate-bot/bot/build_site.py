"""プロフィールに貼る「開運日カレンダー＋おすすめまとめ」ページ (/picks/) を生成する。

収益の主な導線は「リンクなしの投稿 → プロフのリンク → このページ → 案件」。
開運日カレンダーは毎日自動で更新されるので、ページ自体に見に来る理由がある。
商品リンクは products.csv の url_page（このページを媒体として発行したリンク）を優先して使う。
ASP は媒体ごとに成果を集計するので、X の投稿経由とページ経由を分けて数えられる。
"""
from __future__ import annotations

import html
from collections import defaultdict

from . import core, koyomi
from .build_queue import valid_products
from .rank_programs import usable_epc_map

PICKS = core.ROOT.parent / "picks"
CALENDAR_DAYS = 45


def calendar_rows(start) -> str:
    e = html.escape
    rows = []
    for info in koyomi.upcoming(start, CALENDAR_DAYS):
        tags = koyomi.highlights(info) + (["大安"] if "大安" in info["tags"] else [])
        top = "天赦日" in tags
        note = "不成就日と重なります" if info["fujoju"] and info["major"] else ""
        if info["phase"] in ("新月", "満月"):
            at = info["phase_at"]
            note = f"{info['phase']}は{at.hour}:{at.minute:02d}ごろ" + (f"／{note}" if note else "")
        chips = "".join(f'<span class="chip{" top" if t == "天赦日" else ""}">{e(t)}</span>' for t in tags)
        rows.append(
            f'<li class="{"day best" if top else "day"}"><span class="date">{e(info["md"])}（{e(info["wd"])}）</span>'
            f'<span class="tags">{chips}</span>'
            + (f'<span class="note">{e(note)}</span>' if note else "") + "</li>"
        )
    return "".join(rows)


def product_sections(products: list[dict]) -> str:
    e = html.escape
    groups: dict[str, list[dict]] = defaultdict(list)
    for p in products:
        groups[p["category"]].append(p)
    sections = []
    for cat, items in groups.items():
        cards = []
        for p in items:
            benefits = "".join(f"<li>{e(p[k])}</li>" for k in ("benefit1", "benefit2", "benefit3") if p.get(k))
            caution = f'<p class="caution">※{e(p["caution"])}</p>' if (p.get("caution") or "").strip() else ""
            url = (p.get("url_page") or "").strip()
            if not url.startswith("http"):
                url = p["url"]
            cards.append(
                f'<article class="card"><h3>{e(p["name"])}</h3>'
                f'<p class="target">{e(p["target"])}向け</p><ul>{benefits}</ul>{caution}'
                f'<a class="btn" href="{e(url)}" rel="sponsored noopener" target="_blank">詳細を見る</a></article>'
            )
        sections.append(f"<section><h2>{e(cat)}</h2>{''.join(cards)}</section>")
    return "".join(sections)


def month_image(today) -> str:
    """今月の開運日一覧の画像（あれば）。X の固定ポストに付けるものと同じ。"""
    name = f"{today.year}-{today.month:02d}.jpg"
    if not (core.ROOT / "brand" / "monthly" / name).exists():
        return ""
    src = f"../{core.ROOT.name}/brand/monthly/{name}"
    return (f'<section><h2>{today.month}月の開運日（画像）</h2>'
            f'<a href="{html.escape(src)}"><img class="month" src="{html.escape(src)}" '
            f'alt="{today.year}年{today.month}月の開運日一覧" loading="lazy"></a>'
            f'<p class="updated">画像をタップすると大きく表示されます</p></section>')


def render(cfg: dict, products: list[dict], today) -> str:
    acc = cfg["account"]
    e = html.escape
    pr = '<p class="pr">【PR】このページにはアフィリエイトリンク（広告）が含まれます。</p>' if products else ""
    handle = (acc.get("x_handle") or "").strip().lstrip("@")
    official = (f'<p class="official">このページは X の <a href="https://x.com/{e(handle)}" rel="me noopener">@{e(handle)}</a> '
                f'が運営しています。DM での鑑定や勧誘は行っていません。</p>') if handle else ""
    return f"""<!DOCTYPE html>
<html lang="ja"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{e(acc['picks_title'])}</title>
<style>
body{{font-family:system-ui,-apple-system,"Hiragino Sans",sans-serif;margin:0;background:#f7f5fb;color:#231f2e;line-height:1.7}}
main{{max-width:640px;margin:0 auto;padding:20px 16px 48px}}
h1{{font-size:1.35rem}} h2{{font-size:1.1rem;margin-top:28px;border-left:4px solid #7a5cc0;padding-left:8px}}
.pr{{font-size:.85rem;background:#fff4d6;padding:8px 12px;border-radius:8px}}
.updated{{color:#6b6580;font-size:.85rem}}
ul.days{{list-style:none;padding:0;margin:0}}
.day{{background:#fff;border-radius:10px;padding:10px 12px;margin:8px 0;display:flex;flex-wrap:wrap;gap:6px 10px;align-items:center;box-shadow:0 1px 3px rgba(0,0,0,.06)}}
.day.best{{border:2px solid #d9a441}}
.date{{font-weight:700;min-width:5.5em}}
.chip{{display:inline-block;background:#ece6f8;color:#4a3690;border-radius:999px;padding:1px 10px;font-size:.85rem;margin-right:4px}}
.chip.top{{background:#fbe9bf;color:#7a5200}}
.note{{flex-basis:100%;color:#6b6580;font-size:.82rem}}
.card{{background:#fff;border-radius:12px;padding:14px 16px;margin:12px 0;box-shadow:0 1px 3px rgba(0,0,0,.08)}}
.card h3{{margin:0 0 4px;font-size:1rem}} .target{{margin:0;color:#6b6580;font-size:.9rem}}
.btn{{display:block;text-align:center;background:#7a5cc0;color:#fff;text-decoration:none;padding:10px;border-radius:999px;font-weight:600;margin-top:8px}}
.caution{{font-size:.82rem;color:#6b6580;margin:6px 0 0}}
.month{{width:100%;height:auto;border-radius:12px;display:block}}
.official{{font-size:.85rem;color:#6b6580}}
.disclaimer{{font-size:.82rem;color:#6b6580;margin-top:32px}}
</style></head><body><main>
{pr}
<h1>{e(acc['picks_title'])}</h1>
<p>{e(acc['picks_intro'])}</p>
<section><h2>これからの開運日</h2>
<p class="updated">{today.year}年{today.month}月{today.day}日 更新（日本時間・{CALENDAR_DAYS}日先まで）</p>
<ul class="days">{calendar_rows(today)}</ul></section>
{month_image(today)}
{product_sections(products)}
{official}
<p class="disclaimer">{e(acc['picks_note'])}</p>
</main></body></html>
"""


def main() -> None:
    cfg = core.load_config()
    products = valid_products(usable_epc_map())
    PICKS.mkdir(exist_ok=True)
    (PICKS / "index.html").write_text(render(cfg, products, core.now(cfg).date()), encoding="utf-8")
    print(f"picks/index.html を更新（{len(products)} 商品）")


if __name__ == "__main__":
    main()
