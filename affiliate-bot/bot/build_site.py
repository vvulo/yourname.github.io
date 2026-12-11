"""プロフィールに貼る「開運日カレンダー＋おすすめまとめ」ページを生成する。

収益の主な導線は「リンクなしの投稿 → プロフのリンク → このページ → 案件」。
開運日カレンダーは毎日自動で更新されるので、ページ自体に見に来る理由がある。
商品リンクは products.csv の url_page（このページを媒体として発行したリンク）を優先して使う。
ASP は媒体ごとに成果を集計するので、X の投稿経由とページ経由を分けて数えられる。

出力先は2つ。
  _koyomi/  外部の置き場所（商用利用を認めているところ）に配るフォルダ。これだけで完結する。
            GitHub Pages は _ で始まるフォルダを公開しないので、GitHub 側からは見えない
  picks/    GitHub Pages で見える、これまでのアドレス。GitHub Pages は商用サイトに使えないので、
            ここには商品リンクを出さない。config.toml の picks_url を外部のアドレスに変えたら、
            新しいアドレスへ案内するだけのページになる
"""
from __future__ import annotations

import html
import shutil
import urllib.parse
from collections import defaultdict
from pathlib import Path

from . import core, koyomi
from .build_queue import valid_products
from .rank_programs import usable_epc_map

PICKS = core.ROOT.parent / "picks"
SITE = core.ROOT.parent / "_koyomi"
CALENDAR_DAYS = 45


def terms() -> list[dict]:
    """開運日の短い説明（data/terms.csv）。"""
    return [t for t in core.read_csv("terms.csv") if t.get("tag") and t.get("text")]


def calendar_rows(start) -> str:
    e = html.escape
    anchors = {t["tag"]: t["anchor"] for t in terms()}

    def chip(tag: str) -> str:
        cls = "chip top" if tag == "天赦日" else "chip"
        if tag in anchors:  # タップすると、その日の説明へ飛ぶ
            return f'<a class="{cls}" href="#{e(anchors[tag])}">{e(tag)}</a>'
        return f'<span class="{cls}">{e(tag)}</span>'

    def linked(note: str) -> str:  # 注記の中の「不成就日」も説明へ飛べるようにする
        text = e(note)
        if "不成就日" in anchors:
            text = text.replace("不成就日", f'<a href="#{e(anchors["不成就日"])}">不成就日</a>', 1)
        return text

    rows = []
    for info in koyomi.upcoming(start, CALENDAR_DAYS):
        tags = koyomi.highlights(info) + (["大安"] if "大安" in info["tags"] else [])
        top = "天赦日" in tags
        note = "不成就日と重なります" if info["fujoju"] and info["major"] else ""
        if info["phase"] in ("新月", "満月"):
            at = info["phase_at"]
            note = f"{info['phase']}は{at.hour}:{at.minute:02d}ごろ" + (f"／{note}" if note else "")
        chips = "".join(chip(t) for t in tags)
        rows.append(
            f'<li class="{"day best" if top else "day"}"><span class="date">{e(info["md"])}（{e(info["wd"])}）</span>'
            f'<span class="tags">{chips}</span>'
            + (f'<span class="note">{linked(note)}</span>' if note else "") + "</li>"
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


def term_section() -> str:
    """それぞれの日が「どんな日か」の説明。言い伝えなので「〜とされる」と書く。"""
    e = html.escape
    items = "".join(
        f'<div class="term" id="{e(t["anchor"])}"><dt>{e(t["tag"])}'
        + (f'<span class="yomi">{e(t["yomi"])}</span>' if t.get("yomi") else "")
        + f'</dt><dd>{e(t["text"])}</dd></div>'
        for t in terms())
    if not items:
        return ""
    return ('<section id="terms"><h2>それぞれの日の意味</h2>'
            '<p class="updated">どれも古くから伝わる暦の考え方です。予定を立てるときの目安としてお楽しみください。</p>'
            f'<dl class="terms">{items}</dl></section>')


def month_image_file(today) -> Path | None:
    path = core.ROOT / "brand" / "monthly" / f"{today.year}-{today.month:02d}.jpg"
    return path if path.exists() else None


def month_image(today) -> str:
    """今月の開運日一覧の画像（あれば）。X の固定ポストに付けるものと同じ。出力先の img/ に複製して使う。"""
    path = month_image_file(today)
    if not path:
        return ""
    src = f"img/{path.name}"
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
<meta name="description" content="{e(acc['picks_intro'])}">
<link rel="canonical" href="{e(acc['picks_url'])}">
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
.chip{{display:inline-block;background:#ece6f8;color:#4a3690;border-radius:999px;padding:1px 10px;font-size:.85rem;margin-right:4px;text-decoration:none}}
.chip.top{{background:#fbe9bf;color:#7a5200}}
dl.terms{{margin:0}}
.term{{background:#fff;border-radius:10px;padding:10px 14px;margin:8px 0;box-shadow:0 1px 3px rgba(0,0,0,.06);scroll-margin-top:12px}}
.term:target{{outline:2px solid #7a5cc0}}
.term dt{{font-weight:700}} .term dd{{margin:4px 0 0;font-size:.92rem}}
.yomi{{font-weight:400;color:#6b6580;font-size:.8rem;margin-left:8px}}
.note{{flex-basis:100%;color:#6b6580;font-size:.82rem}} .note a{{color:inherit}}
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
<p class="updated">{today.year}年{today.month}月{today.day}日 更新（日本時間・{CALENDAR_DAYS}日先まで）。日の名前をタップすると、その日の意味が読めます</p>
<ul class="days">{calendar_rows(today)}</ul></section>
{month_image(today)}
{product_sections(products)}
{term_section()}
{official}
<p class="disclaimer">{e(acc['picks_note'])}</p>
</main></body></html>
"""


def moved(cfg: dict) -> bool:
    """ページを GitHub Pages の外に移したか（picks_url が github.io でなければ、移したとみなす）。"""
    host = urllib.parse.urlsplit(cfg["account"]["picks_url"]).hostname or ""
    return not host.endswith("github.io")


def redirect_page(cfg: dict) -> str:
    """これまでのアドレスに置く、新しいアドレスへの案内。"""
    e = html.escape
    acc = cfg["account"]
    url = e(acc["picks_url"])
    return f"""<!DOCTYPE html>
<html lang="ja"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta name="robots" content="noindex">
<meta http-equiv="refresh" content="0; url={url}">
<link rel="canonical" href="{url}">
<title>{e(acc['picks_title'])}</title></head>
<body style="font-family:sans-serif;max-width:32em;margin:3em auto;padding:0 1.2em;line-height:1.8">
<p>{e(acc['picks_title'])}は、新しいアドレスに移りました。</p>
<p><a href="{url}">{url}</a></p>
</body></html>
"""


def write_site(out: Path, page: str, image: Path | None) -> None:
    """ページと、今月の画像を out に書き出す（古い月の画像は消す）。"""
    out.mkdir(exist_ok=True)
    (out / "index.html").write_text(page, encoding="utf-8")
    img = out / "img"
    if image:
        img.mkdir(exist_ok=True)
        shutil.copyfile(image, img / image.name)
    if img.exists():
        for old in img.iterdir():
            if not image or old.name != image.name:
                old.unlink()
        if not image:
            img.rmdir()


def main() -> None:
    cfg = core.load_config()
    today = core.now(cfg).date()
    products = valid_products(usable_epc_map())
    image = month_image_file(today)
    write_site(SITE, render(cfg, products, today), image)
    if moved(cfg):
        write_site(PICKS, redirect_page(cfg), None)
        print(f"_koyomi/ を更新（{len(products)} 商品）。picks/ は新しいアドレスへの案内")
    else:  # GitHub Pages に出す分には商品リンクを載せない（GitHub Pages は商用サイトに使えないため）
        write_site(PICKS, render(cfg, [], today), image)
        print(f"_koyomi/ を更新（{len(products)} 商品）。picks/ はカレンダーのみ")


if __name__ == "__main__":
    main()
