"""占い・開運の投稿文を作る（暦の計算結果＋データ＋テンプレート。AI不使用）。

各関数はテンプレート文字列を受け取り、280（重み付き文字数）に収まる文を返す。
収まらない時は情報量を減らした版を順に試し、それでも無理なら None。
"""
from __future__ import annotations

import calendar
from datetime import date, timedelta

from . import core, koyomi


def _table(name: str, key: str) -> dict[str, dict]:
    return {r[key]: r for r in core.read_csv(name)}


def _first_fit(candidates) -> str | None:
    for text in candidates:
        if text and core.fits(text):
            return text
    return None


def join_tags(tags: list[str]) -> str:
    return "＋".join(tags)


def _label(info: dict) -> str:
    return f"{info['md']}({info['wd']})"


# ---------- 朝：今日の暦 ----------

def almanac_text(d: date, template: str, title: str = "", hashtag: bool = False) -> str | None:
    """今日の暦。開運日は1行目を「今日は一粒万倍日」のように結論から始める。

    title はふだんの日の見出し（テンプレートごと）。hashtag=True なら大きな開運日に1つだけ付ける。
    """
    info = koyomi.day_info(d)
    signs = _table("moon_signs.csv", "sign")
    lucky = _table("lucky_days.csv", "tag")
    sign = signs[info["moon_sign"]]
    base = {"md": info["md"], "wd": info["wd"], "theme": sign["theme"], "action": sign["action"]}

    tags = info["tags"]
    lucky_full = lucky_short = ""
    head = title.format_map(base)
    if tags:
        head = f"今日は{join_tags(tags)}✨\n{info['md']}({info['wd']})の暦"
        caution = "※不成就日と重なります\n" if info["fujoju"] and info["major"] else ""
        meaning = lucky.get(tags[0], {}).get("meaning", "")
        lucky_full = f"{meaning}\n{caution}\n" if meaning else (f"{caution}\n" if caution else "")
        lucky_short = f"{caution}\n" if caution else ""

    sekki = f"🍃今日は{info['sekki']}\n" if info["sekki"] else ""

    moon_name = f"月は{info['moon_sign']}{sign['emoji']}"
    moon_plain = f"{moon_name}（{sign['element']}の星座）"
    if info["moon_sign_next"]:
        moon_name += f"→夜までに{info['moon_sign_next']}へ"
        moon_plain = moon_name
    if info["phase"] in ("新月", "満月"):
        icon = "🌑" if info["phase"] == "新月" else "🌕"
        at = info["phase_at"]
        moon_full = f"{icon}{info['phase']}（{at.hour}:{at.minute:02d}ごろ）\n{moon_name}"
    else:
        moon_full = moon_plain

    nxt = ""
    if not info["major"]:
        coming = [i for i in koyomi.upcoming(d + timedelta(days=1), 14) if not i["fujoju"]]
        if coming:
            n = coming[0]
            nxt = f"\n\n次の注目日は{_label(n)}の{join_tags(koyomi.highlights(n))}"
    tag = f"\n\n#{info['major'][0]}" if hashtag and info["major"] and not info["fujoju"] else ""

    variants = [
        dict(lucky=lucky_full, sekki=sekki, moon=moon_full, next=nxt + tag),
        dict(lucky=lucky_full, sekki=sekki, moon=moon_full, next=tag),
        dict(lucky=lucky_full, sekki=sekki, moon=moon_full, next=""),
        dict(lucky=lucky_short, sekki=sekki, moon=moon_full, next=""),
        dict(lucky=lucky_short, sekki=sekki, moon=moon_name, next=""),
    ]
    return _first_fit(template.format_map({**base, "title": head, **v}) for v in variants)


# ---------- 昼：タロット1枚 ----------

def tarot_text(card: dict, template: str) -> str | None:
    return _first_fit([template.format_map(card)])


def pick_text(reveal_time: str, template: str) -> str | None:
    """A・B・C から直感で選んでもらう投稿（答えは同じ日の夜に出す）。"""
    return _first_fit([template.format_map({"reveal_time": reveal_time})])


def reveal_text(cards: list[dict], template: str) -> str | None:
    """昼の3択の答え合わせ。長い時はメッセージの代わりにキーワードで出す。"""
    def fields(key: str) -> dict:
        out = {}
        for letter, card in zip("abc", cards):
            out[f"{letter}_name"] = card["name"]
            out[f"{letter}_message"] = card[key]
        return out
    return _first_fit(template.format_map(fields(k)) for k in ("message", "keywords"))


# ---------- 夕：前日告知・週間・月間 ----------

def eve_text(target: date, template: str) -> str | None:
    """target（明日）の見どころを告知する。見どころが無ければ None。"""
    info = koyomi.day_info(target)
    tags = koyomi.highlights(info)
    if not tags:
        return None
    row = _table("lucky_days.csv", "tag").get(tags[0])
    if not row:
        return None
    notes = []
    if row.get("avoid"):
        notes.append(f"※{row['avoid']}")
    if info["fujoju"] and info["major"]:
        notes.append("※不成就日と重なります")
    base = {"md": info["md"], "wd": info["wd"], "tags": join_tags(tags), **row}
    variants = ["\n\n" + "\n".join(notes) if notes else "", "\n\n" + notes[-1] if notes else "", ""]
    return _first_fit(template.format_map({**base, "note": n}) for n in variants)


def _day_line(info: dict, tags: list[str]) -> str:
    mark = "（不成就日）" if info["fujoju"] and info["major"] else ""
    return f"{_label(info)} {'・'.join(tags)}{mark}"


def weekly_text(start: date, template: str) -> str | None:
    """start（月曜）から7日間の開運日まとめ。"""
    days = koyomi.upcoming(start, 7)
    if not days:
        return None
    end = start + timedelta(days=6)
    base = {"start": f"{start.month}/{start.day}", "end": f"{end.month}/{end.day}"}
    minor = {"巳の日", "寅の日"}

    def lines(drop_minor: bool) -> str:
        out = []
        for i in days:
            tags = koyomi.highlights(i)
            if drop_minor and set(tags) <= minor:
                continue
            out.append(_day_line(i, tags))
        return "\n".join(out)

    return _first_fit(template.format_map({**base, "lines": ls}) for ls in (lines(False), lines(True)) if ls)


def month_summary(year: int, month: int) -> dict:
    """その月の開運日（月間まとめの投稿と、一覧画像の両方で使う）。"""
    last = calendar.monthrange(year, month)[1]
    infos = [koyomi.day_info(date(year, month, d)) for d in range(1, last + 1)]

    def days(pred) -> list[dict]:
        return [{"day": i["date"].day, "wd": i["wd"], "fujoju": i["fujoju"]} for i in infos if pred(i)]

    best = [i for i in infos if "天赦日" in i["tags"] and not i["fujoju"]]
    if not best:  # 天赦日が無い月は、一粒万倍日がほかの開運日や大安と重なる日
        best = [i for i in infos if "一粒万倍日" in i["tags"] and len(i["tags"]) >= 2 and not i["fujoju"]]
        best.sort(key=lambda i: -len(i["tags"]))
    return {
        "year": year, "month": month,
        "rows": [
            {"name": "天赦日", "days": days(lambda i: "天赦日" in i["tags"])},
            {"name": "一粒万倍日", "days": days(lambda i: "一粒万倍日" in i["tags"])},
            {"name": "寅の日", "days": days(lambda i: "寅の日" in i["tags"])},
            {"name": "巳の日", "days": days(lambda i: "巳の日" in i["tags"] or "己巳の日" in i["tags"])},
        ],
        "new_moon": days(lambda i: i["phase"] == "新月"),
        "full_moon": days(lambda i: i["phase"] == "満月"),
        "best": [{"day": i["date"].day, "wd": i["wd"], "tags": i["tags"]} for i in best[:2]],
    }


def monthly_text(year: int, month: int, template: str) -> str | None:
    """指定した月の開運日カレンダー。"""
    summary = month_summary(year, month)

    def join(ds: list[dict]) -> str:
        return ",".join(str(x["day"]) for x in ds)

    rows = [(r["name"], join(r["days"])) for r in summary["rows"]]
    moon = " ".join(f"{name}{join(ds)}日" for name, ds in
                    (("新月", summary["new_moon"]), ("満月", summary["full_moon"])) if ds)

    def build(skip: set[str]) -> str:
        out = [f"{name}：{ds}日" for name, ds in rows if ds and name not in skip]
        if moon:
            out.append(moon)
        return "\n".join(out)

    variants = (build(set()), build({"巳の日"}), build({"巳の日", "寅の日"}))
    return _first_fit(template.format_map({"month": month, "lines": ls}) for ls in variants if ls)


def pinned_text(month: int) -> str:
    """プロフィールに固定する投稿（毎月、その月の開運日一覧の画像を付けて差し替える）。"""
    return (f"📌{month}月の開運日（画像）と、このアカウントの使い方\n\n"
            "🌙朝7時台：今日の暦と開運日\n"
            "🔮昼：タロット1枚\n"
            "📌夕方：明日の開運日のお知らせ\n\n"
            "暦は天体の位置から計算しています。\n"
            "先の開運日はプロフのリンクのカレンダーで確認できます。\n\n"
            "※投稿にPR（広告）を含みます")


# ---------- 夜：リンク付き【PR】のきっかけ ----------

# リンク付き【PR】を出してよい開運日と、その強さ（数字が大きい日を優先して枠を取る）
PR_RANK = {"天赦日": 3, "一粒万倍日": 2, "甲子の日": 1, "己巳の日": 1, "寅の日": 1}


def _kaiun_day(info: dict) -> tuple[int, list[str]]:
    """PR のきっかけになる開運日なら (強さ, 開運日の名前)。不成就日と重なる日は使わない。"""
    tags = [t for t in koyomi.highlights(info) if t in koyomi.MAJOR_TAGS]
    rank = max((PR_RANK.get(t, 0) for t in tags), default=0)
    if not rank or info["fujoju"]:
        return 0, []
    return rank, tags


def pr_occasion(d: date) -> dict | None:
    """d の夜にリンク付き【PR】を出すきっかけ。無ければ None（その夜はリンクなしの投稿にする）。

    kaiun : 明日が開運日（天赦日・一粒万倍日・甲子の日・己巳の日・寅の日）／今日が天赦日
    moon  : 明日が新月・満月
    """
    today, tomorrow = koyomi.day_info(d), koyomi.day_info(d + timedelta(days=1))
    meanings = _table("lucky_days.csv", "tag")
    rank, tags = _kaiun_day(tomorrow)
    when, info, kind = "明日", tomorrow, "kaiun"
    if not rank:
        rank, tags = _kaiun_day(today)
        if rank == PR_RANK["天赦日"]:  # 天赦日だけは当日の夜にも出す
            when, info = "今日", today
        elif tomorrow["phase"] in ("新月", "満月"):
            rank, tags, kind = 1, [tomorrow["phase"]], "moon"
        else:
            return None
    return {"kind": kind, "rank": rank, "top": rank == PR_RANK["天赦日"],
            "lucky_when": when, "lucky_md": _label(info), "lucky_tags": join_tags(tags),
            "lucky_meaning": meanings.get(tags[0], {}).get("meaning", "")}
