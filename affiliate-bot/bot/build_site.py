"""プロフィールに貼る「おすすめまとめページ」(GitHub Pages: /picks/) を生成する。

リンク付き投稿は X API の料金が高いので、普段の投稿はリンクなしで
「プロフのリンク」→ このページ → アフィリエイトリンク へ誘導する。
"""
from __future__ import annotations

import html
from collections import defaultdict

from . import core
from .build_queue import valid_products
from .rank_programs import usable_epc_map

PICKS = core.ROOT.parent / "picks"


def render(cfg: dict, products: list[dict]) -> str:
    acc = cfg["account"]
    groups: dict[str, list[dict]] = defaultdict(list)
    for p in products:
        groups[p["category"]].append(p)
    e = html.escape
    sections = []
    for cat, items in groups.items():
        cards = []
        for p in items:
            benefits = "".join(f"<li>{e(p[k])}</li>" for k in ("benefit1", "benefit2", "benefit3") if p.get(k))
            cards.append(
                f'<article class="card"><h3>{e(p["name"])}</h3>'
                f'<p class="target">{e(p["target"])}向け</p><ul>{benefits}</ul>'
                f'<a class="btn" href="{e(p["url"])}" rel="sponsored noopener" target="_blank">詳細を見る</a></article>'
            )
        sections.append(f"<section><h2>{e(cat)}</h2>{''.join(cards)}</section>")
    body = "".join(sections) or "<p>準備中です。</p>"
    return f"""<!DOCTYPE html>
<html lang="ja"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{e(acc['picks_title'])}</title>
<style>
body{{font-family:system-ui,-apple-system,"Hiragino Sans",sans-serif;margin:0;background:#f6f7f9;color:#1f2328;line-height:1.7}}
main{{max-width:640px;margin:0 auto;padding:20px 16px 48px}}
h1{{font-size:1.35rem}} h2{{font-size:1.1rem;margin-top:28px;border-left:4px solid #1d9bf0;padding-left:8px}}
.pr{{font-size:.85rem;background:#fff4d6;padding:8px 12px;border-radius:8px}}
.card{{background:#fff;border-radius:12px;padding:14px 16px;margin:12px 0;box-shadow:0 1px 3px rgba(0,0,0,.08)}}
.card h3{{margin:0 0 4px;font-size:1rem}} .target{{margin:0;color:#59636e;font-size:.9rem}}
.btn{{display:block;text-align:center;background:#1d9bf0;color:#fff;text-decoration:none;padding:10px;border-radius:999px;font-weight:600;margin-top:8px}}
</style></head><body><main>
<p class="pr">【PR】このページにはアフィリエイトリンク（広告）が含まれます。</p>
<h1>{e(acc['picks_title'])}</h1>
<p>{e(acc['niche'])}に役立つものを、用途別にまとめています。価格・仕様はリンク先で最新情報をご確認ください。</p>
{body}
</main></body></html>
"""


def main() -> None:
    cfg = core.load_config()
    products = valid_products(usable_epc_map())
    PICKS.mkdir(exist_ok=True)
    (PICKS / "index.html").write_text(render(cfg, products), encoding="utf-8")
    print(f"picks/index.html を更新（{len(products)} 商品）")


if __name__ == "__main__":
    main()
