"""暦と月の計算（標準ライブラリのみ・AI不使用）。

太陽と月の位置は Jean Meeus『Astronomical Algorithms』の簡略式。
新月・満月の時刻は国立天文台の暦要項と数分以内で一致することを tests で検証している。

求められるもの：干支、一粒万倍日、天赦日、寅の日、巳の日、己巳の日、甲子の日、
大安・不成就日（旧暦から計算）、二十四節気、新月・満月・上弦・下弦、月の星座、月齢。
"""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache

JST = timezone(timedelta(hours=9))
DELTA_T = 72.0  # TT-UT（秒）。2026年前後の値

STEMS = "甲乙丙丁戊己庚辛壬癸"
BRANCHES = "子丑寅卯辰巳午未申酉戌亥"
WEEKDAYS = "月火水木金土日"
SIGNS = ["牡羊座", "牡牛座", "双子座", "蟹座", "獅子座", "乙女座",
         "天秤座", "蠍座", "射手座", "山羊座", "水瓶座", "魚座"]
ROKUYO = ["大安", "赤口", "先勝", "友引", "先負", "仏滅"]
SEKKI = {315: "立春", 330: "雨水", 345: "啓蟄", 0: "春分", 15: "清明", 30: "穀雨",
         45: "立夏", 60: "小満", 75: "芒種", 90: "夏至", 105: "小暑", 120: "大暑",
         135: "立秋", 150: "処暑", 165: "白露", 180: "秋分", 195: "寒露", 210: "霜降",
         225: "立冬", 240: "小雪", 255: "大雪", 270: "冬至", 285: "小寒", 300: "大寒"}
# 節月（立春から数えて0〜11）ごとの一粒万倍日になる十二支
ICHIRYU = [("丑", "午"), ("酉", "寅"), ("子", "卯"), ("卯", "辰"), ("巳", "午"), ("酉", "午"),
           ("子", "未"), ("卯", "申"), ("酉", "午"), ("酉", "戌"), ("亥", "子"), ("卯", "子")]
# 季節（春夏秋冬）ごとの天赦日になる干支
TENSHA = ["戊寅", "甲午", "戊申", "甲子"]
# 不成就日：旧暦の月（6で割った余り）ごとの最初の日。以後8日おき
FUJOJU_FIRST = {1: 3, 2: 2, 3: 1, 4: 4, 5: 5, 0: 6}
# 開運日として前日告知・商品紹介のきっかけにするもの（優先順）
MAJOR_TAGS = ["天赦日", "一粒万倍日", "甲子の日", "己巳の日", "寅の日", "巳の日"]

# 月の黄経の周期項（D, M, M', F, 係数×1e-6度）
_MOON_TERMS = [
    (0, 0, 1, 0, 6288774), (2, 0, -1, 0, 1274027), (2, 0, 0, 0, 658314), (0, 0, 2, 0, 213618),
    (0, 1, 0, 0, -185116), (0, 0, 0, 2, -114332), (2, 0, -2, 0, 58793), (2, -1, -1, 0, 57066),
    (2, 0, 1, 0, 53322), (2, -1, 0, 0, 45758), (0, 1, -1, 0, -40923), (1, 0, 0, 0, -34720),
    (0, 1, 1, 0, -30383), (2, 0, 0, -2, 15327), (0, 0, 1, 2, -12528), (0, 0, 1, -2, 10980),
    (4, 0, -1, 0, 10675), (0, 0, 3, 0, 10034), (4, 0, -2, 0, 8548), (2, 1, -1, 0, -7888),
    (2, 1, 0, 0, -6766), (1, 0, -1, 0, -5163), (1, 1, 0, 0, 4987), (2, -1, 1, 0, 4036),
    (2, 0, 2, 0, 3994), (4, 0, 0, 0, 3861), (2, 0, -3, 0, 3665), (0, 1, -2, 0, -2689),
    (2, 0, -1, 2, -2602), (2, -1, -2, 0, 2390), (1, 0, 1, 0, -2348), (2, -2, 0, 0, 2236),
    (0, 1, 2, 0, -2120), (0, 2, 0, 0, -2069), (2, -2, -1, 0, 2048), (2, 0, 1, -2, -1773),
    (2, 0, 0, 2, -1595), (4, -1, -1, 0, 1215), (0, 0, 2, 2, -1110), (3, 0, -1, 0, -892),
    (2, 1, 1, 0, -810), (4, -1, -2, 0, 759), (0, 2, -1, 0, -713), (2, 2, -1, 0, -700),
    (2, 1, -2, 0, 691), (2, -1, 0, -2, 596), (4, 0, 1, 0, 549), (0, 0, 4, 0, 537),
    (4, -1, 0, 0, 520), (1, 0, -2, 0, -487),
]


def _rad(deg: float) -> float:
    return math.radians(deg % 360)


def jd_of(dt: datetime) -> float:
    return dt.timestamp() / 86400 + 2440587.5


def jd_jst(d: date) -> float:
    """その日の日本時間 0:00 のユリウス日。"""
    return jd_of(datetime(d.year, d.month, d.day, tzinfo=JST))


def jst_datetime(j: float) -> datetime:
    return datetime.fromtimestamp((j - 2440587.5) * 86400, tz=JST)


def _t(j: float) -> float:
    return (j + DELTA_T / 86400 - 2451545.0) / 36525


def sun_lon(j: float) -> float:
    """太陽の視黄経（度）。"""
    t = _t(j)
    l0 = 280.46646 + 36000.76983 * t + 0.0003032 * t * t
    m = _rad(357.52911 + 35999.05029 * t - 0.0001537 * t * t)
    c = ((1.914602 - 0.004817 * t - 0.000014 * t * t) * math.sin(m)
         + (0.019993 - 0.000101 * t) * math.sin(2 * m) + 0.000289 * math.sin(3 * m))
    om = _rad(125.04 - 1934.136 * t)
    return (l0 + c - 0.00569 - 0.00478 * math.sin(om)) % 360


def moon_lon(j: float) -> float:
    """月の視黄経（度）。"""
    t = _t(j)
    lp = 218.3164477 + 481267.88123421 * t - 0.0015786 * t * t + t ** 3 / 538841 - t ** 4 / 65194000
    d = 297.8501921 + 445267.1114034 * t - 0.0018819 * t * t + t ** 3 / 545868 - t ** 4 / 113065000
    m = 357.5291092 + 35999.0502909 * t - 0.0001536 * t * t + t ** 3 / 24490000
    mp = 134.9633964 + 477198.8675055 * t + 0.0087414 * t * t + t ** 3 / 69699 - t ** 4 / 14712000
    f = 93.2720950 + 483202.0175233 * t - 0.0036539 * t * t - t ** 3 / 3526000 + t ** 4 / 863310000
    e = 1 - 0.002516 * t - 0.0000074 * t * t
    s = 0.0
    for kd, km, kmp, kf, coef in _MOON_TERMS:
        s += coef * (e ** abs(km)) * math.sin(_rad(kd * d + km * m + kmp * mp + kf * f))
    s += (3958 * math.sin(_rad(119.75 + 131.849 * t)) + 1962 * math.sin(_rad(lp - f))
          + 318 * math.sin(_rad(53.09 + 479264.290 * t)))
    om = _rad(125.04 - 1934.136 * t)
    return (lp + s / 1e6 - 0.00478 * math.sin(om)) % 360


def elongation(j: float) -> float:
    """月と太陽の黄経差（0=新月, 180=満月）。"""
    return (moon_lon(j) - sun_lon(j)) % 360


def _signed(x: float) -> float:
    return (x + 180) % 360 - 180


def phase_time(j: float, target: float) -> float:
    """j の近くで黄経差が target になる時刻（ユリウス日）。"""
    for _ in range(30):
        step = -_signed(elongation(j) - target) / 12.1907
        j += step
        if abs(step) < 1e-7:
            break
    return j


def prev_new_moon(j: float) -> float:
    """j 以前で最も近い新月の時刻。"""
    t = phase_time(j - elongation(j) / 12.1907, 0)
    while t > j:
        t = phase_time(t - 29.53, 0)
    nxt = phase_time(t + 29.53, 0)
    return nxt if nxt <= j else t


def kanshi(d: date) -> str:
    """日の干支。"""
    jdn = d.toordinal() + 1721425
    return STEMS[(jdn + 9) % 10] + BRANCHES[(jdn + 1) % 12]


@lru_cache(maxsize=4096)
def lunar_date(d: date) -> tuple[int, int, bool]:
    """旧暦の (月, 日, 閏月か)。朔を含む日が1日、中気を含まない月が閏月。"""
    nm = prev_new_moon(jd_jst(d) + 1 - 1e-6)
    nm_day = jst_datetime(nm).date()
    next_day = jst_datetime(phase_time(nm + 29.53, 0)).date()
    k1 = int(sun_lon(jd_jst(nm_day)) // 30)
    k2 = int(sun_lon(jd_jst(next_day)) // 30)
    day = (d - nm_day).days + 1
    if k1 != k2:
        return (k2 + 1) % 12 + 1, day, False
    month, _, _ = lunar_date(nm_day - timedelta(days=1))
    return month, day, True


@lru_cache(maxsize=4096)
def day_info(d: date) -> dict:
    """その日（日本時間）の暦情報。"""
    j0 = jd_jst(d)
    j1, noon = j0 + 1, j0 + 0.5
    ks = kanshi(d)
    branch = ks[1]
    lam0, lam1 = sun_lon(j0), sun_lon(j1)
    # 節入りの日は新しい節月に含める（その日の終わりの太陽黄経で判定）
    setsu = int(((lam1 - 315) % 360) // 30)

    tags = []
    if ks == TENSHA[setsu // 3]:
        tags.append("天赦日")
    if branch in ICHIRYU[setsu]:
        tags.append("一粒万倍日")
    if ks == "甲子":
        tags.append("甲子の日")
    if ks == "己巳":
        tags.append("己巳の日")
    elif branch == "巳":
        tags.append("巳の日")
    if branch == "寅":
        tags.append("寅の日")
    lm, ld, leap = lunar_date(d)
    rokuyo = ROKUYO[(lm + ld) % 6]
    if rokuyo == "大安":
        tags.append("大安")

    sekki = None
    if int(lam0 // 15) != int(lam1 // 15):
        sekki = SEKKI[int(lam1 // 15) * 15 % 360]

    phase, phase_at = None, None
    e0, e1 = elongation(j0), elongation(j1)
    for target, name in ((0, "新月"), (90, "上弦"), (180, "満月"), (270, "下弦")):
        a, b = _signed(e0 - target), _signed(e1 - target)
        if a < 0 <= b and b - a < 60:
            phase, phase_at = name, jst_datetime(phase_time(noon, target))

    signs = [SIGNS[int(moon_lon(j) // 30)] for j in (j0, noon, j1)]
    return {
        "date": d,
        "md": f"{d.month}/{d.day}",
        "wd": WEEKDAYS[d.weekday()],
        "kanshi": ks,
        "tags": tags,
        "major": [t for t in tags if t in MAJOR_TAGS],
        "rokuyo": rokuyo,
        "fujoju": (ld - FUJOJU_FIRST[lm % 6]) % 8 == 0,
        "lunar": (lm, ld, leap),
        "sekki": sekki,
        "phase": phase,
        "phase_at": phase_at,
        "moon_sign": signs[1],
        "moon_sign_next": signs[2] if signs[2] != signs[1] else None,
        "moon_age": round(noon - prev_new_moon(noon), 1),
    }


HIGHLIGHT_ORDER = ["天赦日", "一粒万倍日", "新月", "満月", "甲子の日", "己巳の日", "寅の日", "巳の日"]


def highlights(info: dict) -> list[str]:
    """告知に使う見どころ（開運日＋新月・満月）を優先順に返す。"""
    have = set(info["major"])
    if info["phase"] in ("新月", "満月"):
        have.add(info["phase"])
    return [t for t in HIGHLIGHT_ORDER if t in have]


def upcoming(start: date, days: int) -> list[dict]:
    """start から days 日間の、見どころがある日の一覧。"""
    res = []
    for i in range(days):
        info = day_info(start + timedelta(days=i))
        if highlights(info):
            res.append(info)
    return res
