import base64
import csv
import importlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SRC))

from bot import koyomi  # noqa: E402


def fill_products(tmp):
    """商品リンクを入れ、案件をすべて X 掲載可にした状態にする。"""
    path = tmp / "data" / "products.csv"
    with open(path, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for i, r in enumerate(rows):
        r["url"] = f"https://af.example.com/{i}"
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0].keys())
        w.writeheader()
        w.writerows(rows)
    programs = tmp / "data" / "programs.csv"
    programs.write_text(programs.read_text(encoding="utf-8").replace(",check,", ",yes,"), encoding="utf-8")


def fresh_env(now="2026-12-11T06:00:00+09:00", with_products=True):
    """一時フォルダに設定とデータを複製し、そこを作業場所にする。"""
    tmp = Path(tempfile.mkdtemp()) / "affiliate-bot"  # 1つ上のフォルダ（picks/ などの出力先）もテストごとに分ける
    tmp.mkdir()
    shutil.copy(SRC / "config.toml", tmp / "config.toml")
    shutil.copytree(SRC / "data", tmp / "data")
    shutil.copytree(SRC / "templates", tmp / "templates")
    (tmp / "state").mkdir()
    if with_products:
        fill_products(tmp)
    os.environ["AFFBOT_ROOT"] = str(tmp)
    os.environ["AFFBOT_NOW"] = now
    for k in ("X_CLIENT_ID", "X_CLIENT_SECRET", "X_API_KEY", "X_API_SECRET", "X_ACCESS_TOKEN", "X_ACCESS_SECRET",
              "GITHUB_TOKEN"):
        os.environ.pop(k, None)  # 実行環境にキーがあっても、テストは未連携の状態から始める
    import bot.core
    importlib.reload(bot.core)
    mods = {}
    for m in ("rank_programs", "content", "build_queue", "post", "learn", "build_site", "xauth"):
        mods[m] = importlib.reload(importlib.import_module(f"bot.{m}"))
    return tmp, bot.core, mods


class FakeClient:
    def __init__(self):
        self.posts = []

    def ensure_fresh(self):
        return False

    def post(self, text):
        self.posts.append(text)
        return str(1000 + len(self.posts))

    def tweet_metrics(self, ids):
        return {i: {"impression_count": 100, "like_count": 5, "url_link_clicks": 2} for i in ids}

    def me(self):
        return {"public_metrics": {"followers_count": 42}}


def month_days(year, month, tag):
    d, out = date(year, month, 1), []
    while d.month == month:
        if tag in koyomi.day_info(d)["tags"]:
            out.append(d.day)
        d += timedelta(days=1)
    return out


def year_days(year, pred):
    d, out = date(year, 1, 1), []
    while d.year == year:
        if pred(koyomi.day_info(d)):
            out.append((d.month, d.day))
        d += timedelta(days=1)
    return out


class TestKoyomi(unittest.TestCase):
    """暦の計算を公表されている値と突き合わせる。"""

    def test_new_and_full_moon_match_naoj(self):
        # 国立天文台 暦要項（2027年、中央標準時）
        new = ["2027-01-08 05:24", "2027-02-07 00:56", "2027-03-08 18:29", "2027-04-07 08:51",
               "2027-05-06 19:59", "2027-06-05 04:40", "2027-09-01 02:41"]
        full = ["2027-01-22 21:17", "2027-02-21 08:24", "2027-03-22 19:44", "2027-04-21 07:27",
                "2027-05-20 19:59", "2027-06-19 09:44", "2027-07-19 00:45", "2027-09-16 08:04",
                "2027-12-14 01:09"]
        for refs, target, name in ((new, 0, "新月"), (full, 180, "満月")):
            for s in refs:
                ref = datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=koyomi.JST)
                got = koyomi.jst_datetime(koyomi.phase_time(koyomi.jd_of(ref), target))
                self.assertLess(abs((got - ref).total_seconds()), 180, s)
                self.assertEqual(koyomi.day_info(ref.date())["phase"], name, s)

    def test_kanshi(self):
        self.assertEqual(koyomi.kanshi(date(2000, 1, 1)), "戊午")
        self.assertEqual(koyomi.kanshi(date(2026, 3, 5)), "戊寅")
        self.assertEqual(koyomi.kanshi(date(2026, 12, 16)), "甲子")

    def test_ichiryumanbai(self):
        # 節入り日（2026/1/5 小寒）は新しい節月に含める
        self.assertEqual(month_days(2026, 1, "一粒万倍日"), [1, 2, 5, 14, 17, 26, 29])
        self.assertEqual(month_days(2027, 2, "一粒万倍日"), [2, 8, 15, 20, 27])
        self.assertLessEqual({6, 18, 27, 30}, set(month_days(2027, 4, "一粒万倍日")))

    def test_tenshabi(self):
        self.assertEqual(year_days(2026, lambda i: "天赦日" in i["tags"]),
                         [(3, 5), (5, 4), (5, 20), (7, 19), (10, 1), (12, 16)])
        # 2026年に天赦日と一粒万倍日が重なる日
        self.assertEqual(year_days(2026, lambda i: {"天赦日", "一粒万倍日"} <= set(i["tags"])),
                         [(3, 5), (7, 19), (10, 1), (12, 16)])
        t2027 = year_days(2027, lambda i: "天赦日" in i["tags"])
        for md in ((2, 28), (4, 29), (5, 15)):
            self.assertIn(md, t2027)
        # 2027年は 一粒万倍日・天赦日・寅の日 の3つが重なる日がない
        self.assertEqual(year_days(2027, lambda i: {"天赦日", "一粒万倍日", "寅の日"} <= set(i["tags"])), [])

    def test_strongest_day_2026(self):
        info = koyomi.day_info(date(2026, 3, 5))
        self.assertEqual(info["tags"], ["天赦日", "一粒万倍日", "寅の日", "大安"])
        self.assertFalse(info["fujoju"])
        self.assertEqual(info["sekki"], "啓蟄")

    def test_lunar_calendar(self):
        self.assertEqual(koyomi.lunar_date(date(2026, 2, 17)), (1, 1, False))   # 旧正月
        self.assertEqual(koyomi.lunar_date(date(2027, 2, 7)), (1, 1, False))
        self.assertEqual(koyomi.lunar_date(date(2026, 9, 25)), (8, 15, False))  # 中秋の名月
        self.assertEqual(koyomi.lunar_date(date(2027, 9, 15)), (8, 15, False))
        self.assertEqual(koyomi.lunar_date(date(2025, 8, 1)), (6, 8, True))     # 閏6月
        self.assertIn("大安", koyomi.day_info(date(2026, 7, 19))["tags"])

    def test_fujoju(self):
        # 2026/7/19 は不成就日と重なり、12/16 は重ならない
        self.assertTrue(koyomi.day_info(date(2026, 7, 19))["fujoju"])
        self.assertFalse(koyomi.day_info(date(2026, 12, 16))["fujoju"])

    def test_sekki(self):
        self.assertEqual(koyomi.day_info(date(2026, 12, 22))["sekki"], "冬至")
        self.assertEqual(koyomi.day_info(date(2027, 4, 5))["sekki"], "清明")


class TestWeight(unittest.TestCase):
    def test_weight(self):
        _, core, _ = fresh_env()
        self.assertEqual(core.tweet_weight("abc"), 3)
        self.assertEqual(core.tweet_weight("あいう"), 6)
        self.assertEqual(core.tweet_weight("a https://example.com/very/long/path"), 2 + 23)

    def test_banned_words(self):
        _, core, _ = fresh_env()
        cfg = core.load_config()
        self.assertFalse(core.is_clean("必ず当たる占い", cfg))
        self.assertTrue(core.is_clean("始めごとに良いとされる日", cfg))


class TestOAuth(unittest.TestCase):
    def test_signature_known_vector(self):
        # X(旧Twitter) 公式ドキュメントの署名例
        from bot.xapi import oauth_signature
        params = {
            "status": "Hello Ladies + Gentlemen, a signed OAuth request!",
            "include_entities": "true",
            "oauth_consumer_key": "xvz1evFS4wEEPTGEFPHBog",
            "oauth_nonce": "kYjzVBB8Y0ZFabxSWbWovY3uYSQ2pTgmZeNu2VS4cg",
            "oauth_signature_method": "HMAC-SHA1",
            "oauth_timestamp": "1318622958",
            "oauth_token": "370773112-GmHxMAgYyLbNEtIKZeRNFsMKPR9EyMZeS9weJAEb",
            "oauth_version": "1.0",
        }
        sig = oauth_signature("POST", "https://api.twitter.com/1.1/statuses/update.json", params,
                              "kAcSOqF21Fu85e7zjz7ZN2U4ZRhfV3WpwPAoE3Z7kBw",
                              "LswwdoUaIvS8ltyTt5jkRh4J50vUPVVHtR2YPi5kE")
        self.assertEqual(sig, "hCtSmYh+iHYCEqBWrE7C7hYmtUk=")


def link_x(expires_in=7200):
    """OAuth 2.0 で連携済みの状態にする（fresh_env のあとで呼ぶ）。"""
    from bot import xapi
    os.environ["X_CLIENT_ID"], os.environ["X_CLIENT_SECRET"] = "cid", "csecret"
    xapi.save_tokens({"access_token": "at0", "refresh_token": "rt0", "expires_at": int(time.time()) + expires_in,
                      "scope": xapi.SCOPES, "username": "nk_unmei", "user_id": "1"}, "csecret")
    return xapi


class FakeX:
    """xapi._send の代わりに差し込む、X のトークンエンドポイントと API の真似。"""

    def __init__(self, username="nk_unmei"):
        self.username = username
        self.refresh_ok = True
        self.unauthorized = 0   # この回数だけ API が 401 を返す
        self.issued = 0
        self.calls = []

    def _error(self, url, code, body):
        return urllib.error.HTTPError(url, code, "error", None, io.BytesIO(body.encode()))

    def __call__(self, req):
        url, method = req.full_url, req.get_method()
        form = {k: v[0] for k, v in urllib.parse.parse_qs((req.data or b"").decode(errors="replace")).items()}
        self.calls.append({"method": method, "url": url, "auth": req.get_header("Authorization"), "form": form})
        if url.endswith("/oauth2/token"):
            if form["grant_type"] == "refresh_token" and not self.refresh_ok:
                raise self._error(url, 400, '{"error":"invalid_request","error_description":"token was invalid"}')
            self.issued += 1
            return json.dumps({"token_type": "bearer", "expires_in": 7200, "scope": "tweet.read tweet.write",
                               "access_token": f"at{self.issued}", "refresh_token": f"rt{self.issued}"}).encode()
        if url.endswith("/oauth2/revoke"):
            return b'{"revoked":true}'
        if self.unauthorized:
            self.unauthorized -= 1
            raise self._error(url, 401, '{"title":"Unauthorized"}')
        if "/users/me" in url:
            return json.dumps({"data": {"id": "1", "username": self.username,
                                        "public_metrics": {"followers_count": 7}}}).encode()
        if url.endswith("/tweets") and method == "POST":
            return b'{"data":{"id":"555"}}'
        raise AssertionError(f"想定外のリクエスト: {method} {url}")


def use_fake_x(test, fake):
    from bot import xapi
    real = xapi._send
    xapi._send = fake
    test.addCleanup(setattr, xapi, "_send", real)
    return fake


def set_config(tmp, old, new):
    path = tmp / "config.toml"
    text = path.read_text(encoding="utf-8")
    assert old in text, old
    path.write_text(text.replace(old, new), encoding="utf-8")


class TestQueue(unittest.TestCase):
    def _build_days(self, core, m, days):
        """days 日分を3日おきに作り、全投稿を返す。"""
        start = datetime.fromisoformat(os.environ["AFFBOT_NOW"])
        items = {}
        for offset in range(0, days, 3):
            os.environ["AFFBOT_NOW"] = (start + timedelta(days=offset)).isoformat()
            for i in m["build_queue"].build():
                items[i["id"]] = i
        return sorted(items.values(), key=lambda i: i["scheduled_at"])

    def test_year_of_posts_is_valid(self):
        _, core, m = fresh_env()
        cfg = core.load_config()
        q = self._build_days(core, m, 370)
        self.assertGreater(len(q), 1400)
        kinds = {i["kind"] for i in q}
        self.assertEqual(kinds, {"almanac", "tarot", "pick", "reveal", "eve", "weekly", "monthly",
                                 "topic", "affiliate"})
        for item in q:
            self.assertLessEqual(core.tweet_weight(item["text"]), 280, item["text"])
            self.assertTrue(core.is_clean(item["text"], cfg), item["text"])
            self.assertNotIn("REPLACE_ME", item["text"])
            self.assertNotIn("{", item["text"])
            if item["kind"] == "affiliate":
                self.assertTrue(item["text"].startswith("【PR】"))
                self.assertIn("https://", item["text"])
                self.assertTrue(item["has_link"])
                self.assertEqual(item["scheduled_at"][11:16], "21:30")
            else:
                self.assertNotIn("http", item["text"])
                self.assertFalse(item["has_link"])

    def test_pr_only_on_occasions_and_capped(self):
        _, core, m = fresh_env()
        q = self._build_days(core, m, 370)
        pr = [i for i in q if i["kind"] == "affiliate"]
        days = [date.fromisoformat(i["scheduled_at"][:10]) for i in pr]
        # 毎晩ではなく、週に2件前後
        self.assertGreater(len(pr), 60)
        self.assertLess(len(pr), 130)
        products = {p["id"]: p for p in core.read_csv("products.csv")}
        for item, d in zip(pr, days):
            occasion = m["content"].pr_occasion(d)
            self.assertIsNotNone(occasion, item["scheduled_at"])  # きっかけの無い夜には出さない
            self.assertIn(occasion["lucky_tags"], item["text"])
            trigger = products[item["ref_id"]]["trigger"] or "any"
            self.assertIn(trigger, ("any", occasion["kind"]))  # 財布は開運日だけ、など
            caution = products[item["ref_id"]]["caution"]
            if caution:  # 電話占いは料金の注意書きを必ず入れる
                self.assertIn(f"※{caution}", item["text"])
        # どの7日間を取っても3件まで
        for d in days:
            self.assertLessEqual(sum(1 for x in days if d <= x < d + timedelta(days=7)), 3, d)
        # 天赦日（2027年は 2/28, 4/29, 5/15, 7/14, 9/26）は前夜と当日の両方に出る
        for eve, day in ((date(2026, 12, 15), date(2026, 12, 16)), (date(2027, 4, 28), date(2027, 4, 29))):
            self.assertIn(eve, days)
            self.assertIn(day, days)
        # 同じ型の文面が2回続かない
        ids = [i["template_id"] for i in pr]
        self.assertFalse(any(a == b for a, b in zip(ids, ids[1:])))
        # 占いサービスも物販も、どちらも試される
        refs = {i["ref_id"] for i in pr}
        self.assertTrue({"p_denwa_a", "p_wallet_a", "p_tarot_deck"} <= refs, refs)

    def test_every_product_fits_longest_occasion(self):
        # いちばん長い開運日の名前でも、全商品が280字（重み）に収まる型を持っている
        _, core, m = fresh_env()
        cfg = core.load_config()
        bq = m["build_queue"]
        occasion = m["content"].pr_occasion(date(2026, 12, 15))
        self.assertEqual(occasion["lucky_tags"], "天赦日＋一粒万倍日＋甲子の日")
        templates = core.load_templates("affiliate")
        for p in bq.valid_products(m["rank_programs"].usable_epc_map()):
            caution = f"\n※{p['caution']}" if p["caution"] else ""
            fields = {**p, **occasion, "caution": caution}
            ok = [t["id"] for t in templates if t.get("when", "any") in (bq._trigger(p), "any")
                  and core.fits("【PR】" + t["text"].format_map(fields))]
            self.assertGreaterEqual(len(ok), 2, p["id"])

    def test_pick_and_reveal(self):
        _, core, m = fresh_env()
        q = self._build_days(core, m, 120)
        by_id = {i["id"]: i for i in q}
        picks = [i for i in q if i["kind"] == "pick"]
        self.assertGreater(len(picks), 20)
        cards = {c["id"]: c for c in core.read_csv("tarot.csv")}
        for p in picks:
            at = datetime.fromisoformat(p["scheduled_at"])
            self.assertIn(at.weekday(), (2, 5))  # 水・土
            self.assertEqual(at.strftime("%H:%M"), "12:15")
            self.assertIn("今夜21:30", p["text"])
            reveal = by_id[f"{at:%Y%m%d}2130"]  # 同じ日の夜は答え合わせ（PR とは重ならない）
            self.assertEqual(reveal["kind"], "reveal")
            self.assertEqual(reveal["ref_id"], p["ref_id"])
            self.assertEqual(reveal["pick_id"], p["id"])
            ids = p["ref_id"].split("+")
            self.assertEqual(len(set(ids)), 3)
            for i in ids:
                self.assertIn(cards[i]["name"], reveal["text"])
        self.assertEqual(sum(i["kind"] == "reveal" for i in q), len(picks))

    def test_plan_and_lucky_day_posts(self):
        _, core, m = fresh_env()
        q = {i["id"]: i for i in self._build_days(core, m, 9)}
        self.assertEqual(q["202612110710"]["kind"], "almanac")
        self.assertEqual(q["202612111215"]["kind"], "tarot")
        self.assertEqual(q["202612112130"]["kind"], "topic")  # ふだんの夜はリンクなし
        # 日曜の夕方は来週の開運日まとめ
        self.assertEqual(q["202612131830"]["kind"], "weekly")
        self.assertIn("12/16(水) 天赦日・一粒万倍日・甲子の日", q["202612131830"]["text"])
        # 12/16（天赦日＋一粒万倍日＋甲子の日）の前日告知と、前夜の財布紹介
        eve = q["202612151830"]
        self.assertEqual(eve["kind"], "eve")
        self.assertIn("天赦日＋一粒万倍日＋甲子の日", eve["text"])
        pr = q["202612152130"]
        self.assertTrue(pr["ref_id"].startswith("p_wallet"))
        self.assertIn("明日12/16(水)は天赦日＋一粒万倍日＋甲子の日", pr["text"])
        self.assertTrue(q["202612162130"]["text"].startswith("【PR】今日"))
        # 当日の朝の暦は1行目が結論。手で投稿する間はハッシュタグを1つ付ける
        morning = q["202612160710"]["text"]
        self.assertTrue(morning.startswith("今日は天赦日＋一粒万倍日＋甲子の日"))
        self.assertTrue(morning.endswith("#天赦日"))
        self.assertEqual(morning.count("#"), 1)
        # ふだんの朝は見出しから始まり、ハッシュタグは付かない
        self.assertNotIn("#", q["202612110710"]["text"])
        self.assertIn("12/11(金)", q["202612110710"]["text"].split("\n\n")[0])

    def test_api_mode_has_no_hashtag(self):
        tmp, core, m = fresh_env()
        link_x()  # X と連携できている間は自動投稿になるので、ハッシュタグを付けない
        q = self._build_days(core, m, 9)
        self.assertTrue(all("#" not in i["text"] for i in q if i["kind"] == "almanac"))

    def test_idempotent_and_no_repeat(self):
        _, core, m = fresh_env()
        q = m["build_queue"].build()
        again = m["build_queue"].build()
        self.assertEqual([(i["id"], i["text"]) for i in again], [(i["id"], i["text"]) for i in q])
        topics = [i["ref_id"] for i in q if i["kind"] == "topic"]
        self.assertEqual(len(topics), len(set(topics)))

    def test_new_link_is_used_without_waiting(self):
        # 商品リンクを後から入れても、まだ時刻が来ていない枠は作り直される
        tmp, core, m = fresh_env(now="2026-12-13T06:00:00+09:00", with_products=False)
        q = {i["id"]: i for i in m["build_queue"].build()}
        self.assertEqual(q["202612152130"]["kind"], "topic")
        fill_products(tmp)
        os.environ["AFFBOT_NOW"] = "2026-12-14T06:00:00+09:00"
        q = {i["id"]: i for i in m["build_queue"].build()}
        self.assertEqual(q["202612152130"]["kind"], "affiliate")
        self.assertEqual(q["202612130710"]["status"], "pending")  # 過ぎた分はそのまま

    def test_placeholder_products_never_posted(self):
        _, core, m = fresh_env(with_products=False)
        q = self._build_days(core, m, 30)
        self.assertTrue(q)
        self.assertTrue(all(i["kind"] != "affiliate" for i in q))
        self.assertTrue(all("REPLACE_ME" not in i["text"] and "http" not in i["text"] for i in q))

    def test_unconfirmed_programs_never_posted(self):
        # リンクが入っていても、案件が X 掲載可（yes）でなければ投稿しない
        tmp, core, m = fresh_env()
        programs = tmp / "data" / "programs.csv"
        text = programs.read_text(encoding="utf-8")
        row = next(line for line in text.splitlines() if line.startswith("vernis_direct,"))
        programs.write_text(text.replace(row, row.replace(",yes,", ",check,")), encoding="utf-8")
        q = self._build_days(core, m, 200)
        self.assertTrue(all(i["ref_id"] != "p_denwa_a" for i in q))
        self.assertTrue(any(i["ref_id"] == "p_denwa_b" for i in q))

    def test_topics_all_fit(self):
        _, core, _ = fresh_env()
        cfg = core.load_config()
        topics = core.read_csv("value_topics.csv")
        self.assertGreaterEqual(len(topics), 60)
        self.assertEqual(len({t["id"] for t in topics}), len(topics))
        for topic in topics:
            for t in core.load_templates("value"):
                text = t["text"].format_map(topic)
                self.assertTrue(core.fits(text) and core.is_clean(text, cfg), text)


class TestSite(unittest.TestCase):
    def test_calendar_page(self):
        tmp, core, m = fresh_env()
        set_config(tmp, 'x_handle = "nk_unmei"', 'x_handle = ""')
        cfg = core.load_config()
        page = m["build_site"].render(cfg, [], core.now(cfg).date())
        self.assertIn("12/16（水）", page)
        self.assertIn("天赦日", page)
        self.assertNotIn("【PR】", page)  # 商品が無ければ広告表記も出さない
        self.assertNotIn("x.com", page)   # ユーザー名が未設定なら X へのリンクも出さない
        products = m["build_queue"].valid_products(m["rank_programs"].usable_epc_map())
        products[0]["url_page"] = "https://af.example.com/page-link"
        page = m["build_site"].render(cfg, products, core.now(cfg).date())
        self.assertIn("【PR】", page)
        self.assertIn('rel="sponsored noopener"', page)
        self.assertIn("https://af.example.com/page-link", page)  # ページ用のリンクがあればそちらを使う
        self.assertNotIn(products[0]["url"], page)
        self.assertIn("※鑑定は分単位の有料です", page)           # 料金の注意書き

    def test_account_link_and_month_image(self):
        tmp, core, m = fresh_env()
        set_config(tmp, 'x_handle = "nk_unmei"', 'x_handle = "koyomi_kaiun"')
        (tmp / "brand" / "monthly").mkdir(parents=True)
        (tmp / "brand" / "monthly" / "2026-12.jpg").write_bytes(b"jpg")
        cfg = core.load_config()
        page = m["build_site"].render(cfg, [], core.now(cfg).date())
        self.assertIn('href="https://x.com/koyomi_kaiun"', page)
        self.assertIn("DM での鑑定や勧誘は行っていません", page)
        self.assertIn('src="img/2026-12.jpg"', page)               # 画像は出力先に複製して使う

    def test_terms_explain_every_label_without_assertions(self):
        tmp, core, m = fresh_env()
        cfg = core.load_config()
        site = m["build_site"]
        terms = {t["tag"]: t for t in site.terms()}
        for tag in ("一粒万倍日", "天赦日", "寅の日", "巳の日", "己巳の日", "甲子の日", "大安", "不成就日", "新月", "満月"):
            self.assertIn(tag, terms)
            text = terms[tag]["text"]
            self.assertTrue(core.is_clean(text, cfg), text)          # 断定・保証の言い回しを使わない
            if tag not in ("新月", "満月", "不成就日", "大安"):
                self.assertTrue("とされ" in text or "いわれ" in text, text)
            self.assertTrue("とされ" in text or "いわれ" in text or "人もいます" in text, text)
        self.assertEqual(len({t["anchor"] for t in terms.values()}), len(terms))
        # カレンダーに出る名前は、どれも説明へ飛べる
        shown = set()
        d = date(2026, 12, 1)
        while d < date(2027, 12, 31):
            info = koyomi.day_info(d)
            shown.update(koyomi.highlights(info) + (["大安"] if "大安" in info["tags"] else []))
            d += timedelta(days=1)
        self.assertFalse(shown - set(terms))
        page = site.render(cfg, [], core.now(cfg).date())
        self.assertIn('<a class="chip top" href="#tenshanichi">天赦日</a>', page)
        self.assertIn('<div class="term" id="tenshanichi"><dt>天赦日', page)
        self.assertIn("それぞれの日の意味", page)
        self.assertIn('<a href="#fujojubi">不成就日</a>と重なります', page)   # 12/21 は己巳の日と不成就日が重なる
        self.assertNotIn("<span class=\"chip", page)

    def test_site_output_before_and_after_moving(self):
        tmp, core, m = fresh_env()
        (tmp / "brand" / "monthly").mkdir(parents=True)
        (tmp / "brand" / "monthly" / "2026-12.jpg").write_bytes(b"jpg")
        picks, site = tmp.parent / "picks", tmp.parent / "_koyomi"
        # 移す前：外部用のフォルダには商品リンクつき、GitHub Pages に出る picks/ はカレンダーのみ
        m["build_site"].main()
        outside = (site / "index.html").read_text(encoding="utf-8")
        github = (picks / "index.html").read_text(encoding="utf-8")
        self.assertIn('rel="sponsored noopener"', outside)
        self.assertNotIn("sponsored", github)
        self.assertNotIn("【PR】", github)
        self.assertIn("天赦日", github)
        self.assertEqual((site / "img" / "2026-12.jpg").read_bytes(), b"jpg")
        self.assertTrue((picks / "img" / "2026-12.jpg").exists())
        self.assertIn('<link rel="canonical" href="https://vvulo.github.io/yourname.github.io/picks/">', outside)
        # 月が替わったら古い画像は消す
        (tmp / "brand" / "monthly" / "2027-01.jpg").write_bytes(b"jan")
        os.environ["AFFBOT_NOW"] = "2027-01-02T06:00:00+09:00"
        m["build_site"].main()
        self.assertEqual([p.name for p in (site / "img").iterdir()], ["2027-01.jpg"])
        # 移した後：picks/ は新しいアドレスへの案内だけになる
        set_config(tmp, 'picks_url = "https://vvulo.github.io/yourname.github.io/picks/"',
                   'picks_url = "https://tsuki-koyomi.example.net/"')
        m["build_site"].main()
        github = (picks / "index.html").read_text(encoding="utf-8")
        outside = (site / "index.html").read_text(encoding="utf-8")
        self.assertIn('content="0; url=https://tsuki-koyomi.example.net/"', github)
        self.assertNotIn("天赦日", github)
        self.assertFalse((picks / "img").exists())
        self.assertIn('<link rel="canonical" href="https://tsuki-koyomi.example.net/">', outside)
        self.assertIn('rel="sponsored noopener"', outside)


class TestPostAndLearn(unittest.TestCase):
    def test_post_budget_and_learn(self):
        tmp, core, m = fresh_env(now="2026-12-11T00:00:00+09:00")
        m["build_queue"].build()
        cfg = core.load_config()
        queue = core.load_queue()
        client = FakeClient()
        # 22:00 時点：遅延3h超（07:10/12:15/18:30）はスキップ、21:30 は投稿
        now = core.now(cfg).replace(hour=22)
        m["post"].run_api(cfg, queue, now, client)
        st = {q["scheduled_at"][11:16]: q["status"] for q in queue if q["scheduled_at"].startswith("2026-12-11")}
        self.assertEqual(st["07:10"], "skipped")
        self.assertEqual(st["18:30"], "skipped")  # 3.5h遅れ
        self.assertEqual(st["21:30"], "posted")
        self.assertEqual(len(client.posts), 1)
        self.assertNotIn("http", client.posts[-1])
        core.save_queue(queue)

        # 予算ゼロなら投稿しない
        cfg2 = dict(cfg, budget=dict(cfg["budget"], monthly_usd_limit=0.0))
        q2 = core.load_queue()
        m["post"].run_api(cfg2, q2, now.replace(day=12, hour=8), FakeClient())
        self.assertIn("budget", [q.get("reason") for q in q2])

        # 48時間後に学習
        os.environ["AFFBOT_NOW"] = "2026-12-14T00:00:00+09:00"
        m["learn"].run(core.load_config(), FakeClient())
        stats = core.load_stats()
        self.assertTrue(stats["templates"])
        self.assertEqual(stats["followers"][-1]["followers"], 42)

    def test_link_posts_go_by_hand_in_api_mode(self):
        tmp, core, m = fresh_env(now="2026-12-14T06:00:00+09:00")
        m["build_queue"].build()
        cfg = core.load_config()
        queue = core.load_queue()
        client = FakeClient()
        m["post"].run_api(cfg, queue, core.now(cfg).replace(hour=19), client)  # 18:30 の告知が送られる
        now = core.now(cfg).replace(hour=21, minute=40)
        m["post"].run_api(cfg, queue, now, client)
        pr = next(q for q in queue if q["id"] == "202612142130")
        self.assertEqual(pr["kind"], "affiliate")
        self.assertEqual(pr["status"], "pending")          # API では送らない
        self.assertTrue(all("http" not in p for p in client.posts))
        self.assertEqual(core.Budget(cfg).spent, 0.015)    # 18:30 の1件分だけ（リンク料金 0.20 は使わない）
        m["post"].run_manual(cfg, queue, now, links_only=True)
        text = (tmp / "out" / "TODAY.md").read_text(encoding="utf-8")
        self.assertIn("🔗PR（アフィリエイト）", text)
        self.assertIn("有償パートナーシップ", text)
        self.assertNotIn("🌙今日の暦", text)               # 自動で送られる分は載せない
        self.assertIn("📌 固定ポスト（12月分", text)

        # via_api = true にすれば従来どおり API で送り、クリックを学習する
        cfg3 = dict(cfg, pr=dict(cfg["pr"], via_api=True))
        m["post"].run_api(cfg3, queue, now, client)
        self.assertEqual(pr["status"], "posted")
        self.assertTrue(client.posts[-1].startswith("【PR】"))
        core.save_queue(queue)
        os.environ["AFFBOT_NOW"] = "2026-12-17T00:00:00+09:00"
        m["learn"].run(core.load_config(), FakeClient())
        self.assertTrue(any(v["clicks"] == 2 for v in core.load_stats()["products"].values()))

    def test_reveal_needs_its_pick(self):
        # 昼の3択が投稿されなかった日は、答え合わせだけを出さない
        tmp, core, m = fresh_env(now="2026-12-12T06:00:00+09:00")  # 土曜
        m["build_queue"].build()
        cfg = core.load_config()
        queue = core.load_queue()
        self.assertEqual(next(q for q in queue if q["id"] == "202612121215")["kind"], "pick")
        client = FakeClient()
        m["post"].run_api(cfg, queue, core.now(cfg).replace(hour=21, minute=40), client)
        reveal = next(q for q in queue if q["id"] == "202612122130")
        self.assertEqual((reveal["kind"], reveal["status"], reveal["reason"]), ("reveal", "skipped", "no_pick"))

    def test_manual_mode_writes_today(self):
        tmp, core, m = fresh_env(now="2026-12-11T06:00:00+09:00")
        (tmp / "brand" / "monthly").mkdir(parents=True)
        (tmp / "brand" / "monthly" / "2026-12.jpg").write_bytes(b"jpg")
        m["build_queue"].build()
        cfg = core.load_config()
        queue = core.load_queue()
        m["post"].run_manual(cfg, queue, core.now(cfg))
        text = (tmp / "out" / "TODAY.md").read_text(encoding="utf-8")
        self.assertIn("🌙今日の暦", text)
        self.assertIn("https://x.com/intent/post?text=", text)
        self.assertIn("![12月の開運日一覧](../brand/monthly/2026-12.jpg)", text)
        self.assertTrue(core.fits(m["content"].pinned_text(12)))

    def test_monthly_post_alternates_image(self):
        tmp, core, m = fresh_env(now="2026-12-30T06:00:00+09:00")
        (tmp / "brand" / "monthly").mkdir(parents=True)
        (tmp / "brand" / "monthly" / "2027-01.jpg").write_bytes(b"jpg")
        m["build_queue"].build()
        cfg = core.load_config()
        queue = core.load_queue()
        self.assertEqual(next(q for q in queue if q["id"] == "202612311830")["kind"], "monthly")
        m["post"].run_manual(cfg, queue, core.now(cfg).replace(day=31))
        text = (tmp / "out" / "TODAY.md").read_text(encoding="utf-8")
        self.assertIn("[1月の開運日一覧の画像](../brand/monthly/2027-01.jpg)", text)


class TestXAuth(unittest.TestCase):
    """OAuth 2.0（X の新しいアプリで使える唯一の方式）まわり。"""

    def test_seal_roundtrip_and_tamper(self):
        from bot import xapi
        blob = xapi.seal({"refresh_token": "rt-secret"}, "key-1")
        self.assertNotIn("rt-secret", json.dumps(blob))
        self.assertEqual(xapi.unseal(blob, "key-1"), {"refresh_token": "rt-secret"})
        self.assertIsNone(xapi.unseal(blob, "key-2"))              # 鍵が違う
        self.assertIsNone(xapi.unseal(dict(blob, ct=blob["ct"][:-2] + "AA"), "key-1"))  # 改ざん
        self.assertNotEqual(xapi.seal({"a": 1}, "k")["ct"], xapi.seal({"a": 1}, "k")["ct"])  # 毎回ちがう乱数

    def test_authorize_url(self):
        from bot import xapi
        import hashlib
        verifier, challenge = xapi.pkce_pair()
        self.assertTrue(43 <= len(verifier) <= 128)
        want = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        self.assertEqual(challenge, want)
        url = xapi.authorize_url("cid", "https://example.com/x-auth/", "st.sub", challenge)
        self.assertTrue(url.startswith("https://x.com/i/oauth2/authorize?response_type=code&client_id=cid&"))
        self.assertIn("redirect_uri=https%3A%2F%2Fexample.com%2Fx-auth%2F", url)
        self.assertIn("scope=tweet.read%20tweet.write%20users.read%20offline.access", url)
        self.assertIn("code_challenge_method=S256", url)

    def test_status_without_link(self):
        tmp, core, m = fresh_env()
        from bot import xapi
        cfg = core.load_config()
        self.assertEqual(cfg["mode"]["post_mode"], "api")
        self.assertEqual(xapi.connection_status(), "none")
        self.assertEqual(xapi.effective_mode(cfg), "manual")       # 連携するまでは手で投稿する一覧を出す
        os.environ["X_CLIENT_ID"], os.environ["X_CLIENT_SECRET"] = "cid", "csecret"
        self.assertEqual(xapi.connection_status(), "unlinked")
        self.assertEqual(xapi.effective_mode(cfg), "manual")
        m["build_queue"].build()
        m["post"].main()
        text = (tmp / "out" / "TODAY.md").read_text(encoding="utf-8")
        self.assertIn("「X連携」→ Run workflow を実行すると", text)
        self.assertIn("🌙今日の暦", text)

    def test_refresh_rotates_and_is_saved_encrypted(self):
        tmp, core, m = fresh_env()
        xapi = link_x(expires_in=0)                                 # アクセストークンは期限切れ
        fake = use_fake_x(self, FakeX())
        self.assertEqual(xapi.connection_status(), "oauth2")
        self.assertEqual(xapi.XClient().post("こんにちは"), "555")
        token_call, post_call = fake.calls
        self.assertEqual(token_call["url"], "https://api.x.com/2/oauth2/token")
        self.assertEqual(token_call["auth"], "Basic " + base64.b64encode(b"cid:csecret").decode())
        self.assertEqual(token_call["form"], {"grant_type": "refresh_token", "refresh_token": "rt0"})
        self.assertEqual(post_call["auth"], "Bearer at1")
        # 新しい更新用トークンがすぐ保存され、ファイルには平文で残らない
        saved = xapi.load_tokens("csecret")
        self.assertEqual((saved["access_token"], saved["refresh_token"], saved["username"]), ("at1", "rt1", "nk_unmei"))
        raw = (tmp / "state" / "x_token.json").read_text(encoding="utf-8")
        self.assertTrue("rt1" not in raw and "at1" not in raw)
        # 期限内なら更新しない
        xapi.XClient().post("もう一度")
        self.assertEqual([c["url"].rsplit("/", 1)[-1] for c in fake.calls], ["token", "tweets", "tweets"])

    def test_unauthorized_refreshes_once(self):
        fresh_env()
        xapi = link_x()
        fake = use_fake_x(self, FakeX())
        fake.unauthorized = 1
        self.assertEqual(xapi.XClient().post("x"), "555")
        self.assertEqual([c["url"].rsplit("/", 1)[-1] for c in fake.calls], ["tweets", "token", "tweets"])
        self.assertEqual(xapi.load_tokens("csecret")["refresh_token"], "rt1")
        fake.unauthorized = 2                                       # 更新しても 401 なら連携切れ
        with self.assertRaises(xapi.XAuthError):
            xapi.XClient().post("x")
        self.assertEqual(xapi.connection_status(), "reconnect")

    def test_dead_link_falls_back_to_manual_and_notifies_once(self):
        tmp, core, m = fresh_env(now="2026-12-11T06:00:00+09:00")
        xapi = link_x(expires_in=0)
        fake = use_fake_x(self, FakeX())
        fake.refresh_ok = False
        m["build_queue"].build()
        os.environ["AFFBOT_NOW"] = "2026-12-11T07:20:00+09:00"
        m["post"].main()
        self.assertEqual(xapi.connection_status(), "reconnect")
        self.assertEqual(xapi.effective_mode(core.load_config()), "manual")
        morning = next(q for q in core.load_queue() if q["id"] == "202612110710")
        self.assertEqual(morning["status"], "pending")              # 投稿の失敗にはしない
        text = (tmp / "out" / "TODAY.md").read_text(encoding="utf-8")
        self.assertIn("連携が切れている", text)
        self.assertIn("🌙今日の暦", text)                           # 手で投稿できるように全部出す
        self.assertFalse([c for c in fake.calls if c["url"].endswith("/tweets")])
        m["learn"].run()                                            # 連携切れでも止まらない

        issues = []
        m["xauth"].open_issue = lambda title, body: issues.append((title, body)) or 7
        m["xauth"].notify()
        m["xauth"].notify()
        self.assertEqual([t for t, _ in issues], [m["xauth"].RECONNECT_TITLE])
        self.assertIn("invalid_request", issues[0][1])
        self.assertEqual(core.read_json(tmp / "state" / "x_token.json", {})["notice_issue"], 7)

    def test_connect_flow(self):
        tmp, core, m = fresh_env()
        from bot import xapi
        os.environ["X_CLIENT_ID"], os.environ["X_CLIENT_SECRET"] = "cid", "csecret"
        fake = use_fake_x(self, FakeX(username="someone_else"))
        cfg = core.load_config()
        flow = m["xauth"].Flow(cfg, "cid", "csecret", "quick-brown-fox")
        # コールバック用ページ（x-auth/index.html）の正規表現が、実際の state を通すこと
        page = (SRC.parent / "x-auth" / "index.html").read_text(encoding="utf-8")
        pattern = re.search(r"var m = /(.+?)/\.exec\(state\)", page).group(1)
        self.assertEqual(re.fullmatch(pattern.strip("^$"), flow.state).group(1), "quick-brown-fox")
        self.assertIn("redirect_uri=" + urllib.parse.quote(cfg["x"]["callback_url"], safe=""), flow.url)

        self.assertFalse(flow.handle({"state": "old", "code": "c"})[0])
        self.assertFalse(flow.handle({"state": flow.state, "error": "access_denied"})[0])
        self.assertFalse(fake.calls)                                # ここまで X には何も送らない
        # 別のアカウントで許可された → 保存せず、許可を取り消す
        ok, msg = flow.handle({"state": flow.state, "code": "code-1"})
        self.assertFalse(ok)
        self.assertIn("@someone_else", msg)
        self.assertEqual(xapi.connection_status(), "unlinked")
        self.assertEqual([c["form"].get("token") for c in fake.calls if c["url"].endswith("/revoke")], ["at1", "rt1"])
        # 正しいアカウントで許可（大文字小文字は区別しない）
        fake.username = "NK_Unmei"
        ok, msg = flow.handle({"state": flow.state, "code": "code-2"})
        self.assertTrue(ok, msg)
        exchange = [c for c in fake.calls if c["url"].endswith("/token")][-1]
        self.assertEqual(exchange["form"], {"grant_type": "authorization_code", "code": "code-2",
                                            "redirect_uri": cfg["x"]["callback_url"], "code_verifier": flow.verifier})
        self.assertEqual(exchange["auth"], "Basic " + base64.b64encode(b"cid:csecret").decode())
        self.assertTrue(flow.done.is_set())
        self.assertEqual(xapi.connection_status(), "oauth2")
        self.assertEqual(xapi.effective_mode(cfg), "api")
        saved = xapi.load_tokens("csecret")
        self.assertEqual((saved["refresh_token"], saved["username"]), ("rt2", "NK_Unmei"))
        self.assertTrue(flow.handle({"state": flow.state, "code": "code-3"})[0])  # 二度押しても壊れない
        self.assertEqual(len([c for c in fake.calls if c["url"].endswith("/token")]), 2)

    def test_connect_reports_x_errors_and_limits_attempts(self):
        tmp, core, m = fresh_env()
        from bot import xapi
        os.environ["X_CLIENT_ID"], os.environ["X_CLIENT_SECRET"] = "cid", "csecret"
        fake = use_fake_x(self, FakeX())
        flow = m["xauth"].Flow(core.load_config(), "cid", "csecret", "abc-def")
        fake.unauthorized = 2                                       # 許可は通ったが API が使えない（クレジット未購入など）
        ok, msg = flow.handle({"state": flow.state, "code": "c1"})
        self.assertFalse(ok)
        self.assertIn("クレジット", msg)
        self.assertIn("401", msg)                                   # X の応答を画面に出す
        self.assertEqual(xapi.connection_status(), "unlinked")
        self.assertTrue([c for c in fake.calls if c["url"].endswith("/revoke")])
        for _ in range(m["xauth"].MAX_ATTEMPTS):
            ok, msg = flow.handle({"state": flow.state, "code": "c"})
            if ok:
                break
        flow.done.clear()                                           # 上限を超えた後は X に送らない
        before = len(fake.calls)
        flow.attempts = m["xauth"].MAX_ATTEMPTS
        self.assertIn("回数が多すぎます", flow.handle({"state": flow.state, "code": "c"})[1])
        self.assertEqual(len(fake.calls), before)

    def test_callback_server(self):
        tmp, core, m = fresh_env()
        os.environ["X_CLIENT_ID"], os.environ["X_CLIENT_SECRET"] = "cid", "csecret"
        use_fake_x(self, FakeX())
        import threading
        from http.server import ThreadingHTTPServer
        box = {}
        server = ThreadingHTTPServer(("127.0.0.1", 0), m["xauth"].make_handler(box))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        base = f"http://127.0.0.1:{server.server_address[1]}"
        self.assertEqual(opener.open(base + "/ping", timeout=5).read(), b"ok")
        flow = box["flow"] = m["xauth"].Flow(core.load_config(), "cid", "csecret", "abc-def")
        bad = opener.open(base + "/cb?state=nope&code=c", timeout=5).read().decode()
        self.assertIn("うまくいきませんでした", bad)
        q = urllib.parse.urlencode({"state": flow.state, "code": "good"})
        good = opener.open(base + "/cb?" + q, timeout=5).read().decode()
        self.assertIn("@nk_unmei と連携できました", good)
        self.assertTrue(flow.done.is_set())

    def test_connect_end_to_end_with_fake_tunnel(self):
        # トンネルの代わりに「URL を表示して待つだけ」の偽物を置き、連携の一連の流れを通す
        tmp, core, m = fresh_env()
        from bot import xapi
        import socket
        import threading
        xauth = m["xauth"]
        os.environ["X_CLIENT_ID"], os.environ["X_CLIENT_SECRET"] = "cid", "csecret"
        use_fake_x(self, FakeX())
        tunnel = tmp / "cloudflared"
        tunnel.write_text("#!/bin/sh\necho 'INF Requesting new quick Tunnel on trycloudflare.com...'\n"
                          "echo 'INF |  https://quick-brown-fox.trycloudflare.com  |'\nexec sleep 30\n")
        tunnel.chmod(0o755)
        os.environ["CLOUDFLARED"] = str(tunnel)
        self.addCleanup(os.environ.pop, "CLOUDFLARED", None)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            xauth.PORT = sock.getsockname()[1]
        xauth.WAIT_SECONDS = 20
        xauth.wait_reachable = lambda sub, seconds=45: True
        opened, closed, result = [], [], {}
        xauth.open_issue = lambda title, body: opened.append(body) or 3
        xauth.close_issue = lambda number, body=None: closed.append((number, body))
        worker = threading.Thread(target=lambda: result.update(rc=xauth.connect()))
        worker.start()
        deadline = time.time() + 15
        while not opened and time.time() < deadline:
            time.sleep(0.1)
        self.assertTrue(opened, "許可用のリンクが Issue に出ていない")
        self.assertIn("@nk_unmei", opened[0])
        link = re.search(r"\((https://x\.com/i/oauth2/authorize[^)]+)\)", opened[0]).group(1)
        state = urllib.parse.parse_qs(urllib.parse.urlsplit(link).query)["state"][0]
        self.assertTrue(state.endswith(".quick-brown-fox"))
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        q = urllib.parse.urlencode({"state": state, "code": "abc"})
        page = opener.open(f"http://127.0.0.1:{xauth.PORT}/cb?{q}", timeout=10).read().decode()
        self.assertIn("連携できました", page)
        worker.join(15)
        self.assertEqual(result.get("rc"), 0)
        self.assertEqual(xapi.connection_status(), "oauth2")
        self.assertEqual(closed[0][0], 3)
        self.assertIn("連携できました", closed[0][1])

    def test_connect_needs_secrets(self):
        tmp, core, m = fresh_env()
        self.assertEqual(m["xauth"].connect(), 1)                   # キー未登録なら何もせず終わる

    def test_posts_due_before_linking_stay_by_hand(self):
        # 朝の分を手で投稿したあと昼に連携した日は、朝の分を自動で送り直さない（二重投稿を防ぐ）
        tmp, core, m = fresh_env(now="2026-12-11T06:00:00+09:00")
        m["build_queue"].build()
        os.environ["AFFBOT_NOW"] = "2026-12-11T09:30:00+09:00"
        cfg = core.load_config()
        xapi = link_x()
        tok = xapi.load_tokens("csecret")
        tok["connected_at"] = int(core.now(cfg).timestamp())        # 09:30 に連携
        xapi.save_tokens(tok, "csecret")
        fake = use_fake_x(self, FakeX())
        m["post"].main()
        by_id = {q["id"]: q for q in core.load_queue()}
        self.assertEqual(by_id["202612110710"]["status"], "pending")
        self.assertFalse(fake.calls)
        text = (tmp / "out" / "TODAY.md").read_text(encoding="utf-8")
        self.assertIn("12/11 07:10  🌙今日の暦", text)              # 手で投稿する一覧には残す
        self.assertNotIn("12/11 12:15", text)                       # 連携後の分は自動なので載せない
        os.environ["AFFBOT_NOW"] = "2026-12-11T12:20:00+09:00"
        m["post"].main()
        by_id = {q["id"]: q for q in core.load_queue()}
        self.assertEqual(by_id["202612111215"]["status"], "posted")
        self.assertEqual(by_id["202612110710"]["status"], "pending")
        self.assertEqual(len([c for c in fake.calls if c["url"].endswith("/tweets")]), 1)

    def test_reveal_of_hand_posted_pick_stays_by_hand(self):
        # 3択を手で投稿したあとに連携した日は、夜の答え合わせも手で投稿する一覧に残す
        tmp, core, m = fresh_env(now="2026-12-12T06:00:00+09:00")   # 土曜（3択の日）
        m["build_queue"].build()
        os.environ["AFFBOT_NOW"] = "2026-12-12T21:35:00+09:00"
        cfg = core.load_config()
        xapi = link_x()
        tok = xapi.load_tokens("csecret")
        tok["connected_at"] = int(core.now(cfg).replace(hour=15, minute=0).timestamp())  # 15:00 に連携
        xapi.save_tokens(tok, "csecret")
        fake = use_fake_x(self, FakeX())
        m["post"].main()
        by_id = {q["id"]: q for q in core.load_queue()}
        self.assertEqual((by_id["202612121215"]["kind"], by_id["202612122130"]["kind"]), ("pick", "reveal"))
        self.assertEqual(by_id["202612122130"]["status"], "pending")
        self.assertEqual(by_id["202612121830"]["status"], "skipped")  # 18:30 は遅れすぎ（3時間超）
        self.assertIn("🔮3択の答え合わせ", (tmp / "out" / "TODAY.md").read_text(encoding="utf-8"))
        self.assertFalse([c for c in fake.calls if c["url"].endswith("/tweets")])

    def test_api_posts_without_hashtag(self):
        # 手で投稿していた間に作られた朝の投稿（ハッシュタグ付き）を、連携後に自動で送る時は外す
        tmp, core, m = fresh_env(now="2026-12-16T00:10:00+09:00")
        m["build_queue"].build()
        cfg = core.load_config()
        queue = core.load_queue()
        morning = next(q for q in queue if q["id"] == "202612160710")
        self.assertTrue(morning["text"].endswith("#天赦日"))
        client = FakeClient()
        m["post"].run_api(cfg, queue, core.now(cfg).replace(hour=7, minute=15), client)
        self.assertEqual(morning["status"], "posted")
        self.assertNotIn("#", client.posts[0])
        self.assertEqual(morning["text"], client.posts[0])
        self.assertTrue(client.posts[0].startswith("今日は天赦日"))

    def test_failed_post_is_listed_and_notified(self):
        tmp, core, m = fresh_env(now="2026-12-11T06:00:00+09:00")
        m["build_queue"].build()
        os.environ["AFFBOT_NOW"] = "2026-12-11T07:20:00+09:00"
        cfg = core.load_config()
        queue = core.load_queue()

        class Refusing(FakeClient):
            def post(self, text):
                raise RuntimeError("X API POST /tweets -> 403: credits")

        m["post"].run_api(cfg, queue, core.now(cfg), Refusing())
        morning = next(q for q in queue if q["id"] == "202612110710")
        self.assertEqual(morning["status"], "failed")
        m["post"].run_manual(cfg, queue, core.now(cfg), links_only=True)
        text = (tmp / "out" / "TODAY.md").read_text(encoding="utf-8")
        self.assertIn("🌙今日の暦（自動投稿に失敗）", text)
        self.assertIn("403: credits", text)
        core.save_queue(queue)
        issues = []
        m["xauth"].open_issue = lambda title, body: issues.append((title, body)) or 9
        m["xauth"].notify()
        m["xauth"].notify()
        self.assertEqual([t for t, _ in issues], [m["xauth"].FAILED_TITLE])
        self.assertIn("403: credits", issues[0][1])

    def test_network_trouble_keeps_items_pending(self):
        tmp, core, m = fresh_env(now="2026-12-11T06:00:00+09:00")
        m["build_queue"].build()
        os.environ["AFFBOT_NOW"] = "2026-12-11T07:20:00+09:00"
        cfg = core.load_config()
        queue = core.load_queue()

        class Offline(FakeClient):
            def ensure_fresh(self):
                raise OSError("network is unreachable")

        client = Offline()
        self.assertEqual(m["post"].run_api(cfg, queue, core.now(cfg), client), 0)
        self.assertEqual(next(q for q in queue if q["id"] == "202612110710")["status"], "pending")
        self.assertFalse(client.posts)


if __name__ == "__main__":
    unittest.main()
