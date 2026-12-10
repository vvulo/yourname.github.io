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

def almanac_text(d: date, template: str) -> str | None:
    info = koyomi.day_info(d)
    signs = _table("moon_signs.csv", "sign")
    lucky = _table("lucky_days.csv", "tag")
    sign = signs[info["moon_sign"]]

    tags = info["tags"]
    lucky_full = lucky_short = ""
    if tags:
        head = f"✨今日は{join_tags(tags)}\n"
        caution = "※不成就日と重なります\n" if info["fujoju"] and info["major"] else ""
        meaning = lucky.get(tags[0], {}).get("meaning", "")
        lucky_full = f"{head}{meaning}\n{caution}\n" if meaning else f"{head}{caution}\n"
        lucky_short = f"{head}{caution}\n"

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

    base = {"md": info["md"], "wd": info["wd"], "theme": sign["theme"], "action": sign["action"]}
    variants = [
        dict(lucky=lucky_full, sekki=sekki, moon=moon_full, next=nxt),
        dict(lucky=lucky_full, sekki=sekki, moon=moon_full, next=""),
        dict(lucky=lucky_short, sekki=sekki, moon=moon_full, next=""),
        dict(lucky=lucky_short, sekki=sekki, moon=moon_name, next=""),
    ]
    return _first_fit(template.format_map({**base, **v}) for v in variants)


# ---------- 昼：タロット1枚 ----------

def tarot_text(card: dict, template: str) -> str | None:
    return _first_fit([template.format_map(card)])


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


def monthly_text(year: int, month: int, template: str) -> str | None:
    """指定した月の開運日カレンダー。"""
    last = calendar.monthrange(year, month)[1]
    infos = [koyomi.day_info(date(year, month, d)) for d in range(1, last + 1)]

    def days_of(pred) -> str:
        return ",".join(str(i["date"].day) for i in infos if pred(i))

    rows = [
        ("天赦日", days_of(lambda i: "天赦日" in i["tags"])),
        ("一粒万倍日", days_of(lambda i: "一粒万倍日" in i["tags"])),
        ("寅の日", days_of(lambda i: "寅の日" in i["tags"])),
        ("巳の日", days_of(lambda i: "巳の日" in i["tags"] or "己巳の日" in i["tags"])),
    ]
    moon = " ".join(f"{name}{days_of(lambda i, n=name: i['phase'] == n)}日"
                    for name in ("新月", "満月") if days_of(lambda i, n=name: i["phase"] == n))

    def build(skip: set[str]) -> str:
        out = [f"{name}：{ds}日" for name, ds in rows if ds and name not in skip]
        if moon:
            out.append(moon)
        return "\n".join(out)

    variants = (build(set()), build({"巳の日"}), build({"巳の日", "寅の日"}))
    return _first_fit(template.format_map({"month": month, "lines": ls}) for ls in variants if ls)


# ---------- 夜：商品紹介のきっかけ ----------

def kaiun_context(d: date) -> dict | None:
    """明日が開運日なら、その情報（財布などの紹介に使う）。不成就日と重なる日は使わない。"""
    info = koyomi.day_info(d + timedelta(days=1))
    if not info["major"] or info["fujoju"]:
        return None
    return {"lucky_when": "明日", "lucky_md": _label(info), "lucky_tags": join_tags(info["major"]),
            "top": "天赦日" in info["major"]}
