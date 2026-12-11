import csv
import importlib
import os
import shutil
import sys
import tempfile
import unittest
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
    tmp = Path(tempfile.mkdtemp())
    shutil.copy(SRC / "config.toml", tmp / "config.toml")
    shutil.copytree(SRC / "data", tmp / "data")
    shutil.copytree(SRC / "templates", tmp / "templates")
    (tmp / "state").mkdir()
    if with_products:
        fill_products(tmp)
    os.environ["AFFBOT_ROOT"] = str(tmp)
    os.environ["AFFBOT_NOW"] = now
    import bot.core
    importlib.reload(bot.core)
    mods = {}
    for m in ("rank_programs", "content", "build_queue", "post", "learn", "build_site"):
        mods[m] = importlib.reload(importlib.import_module(f"bot.{m}"))
    return tmp, bot.core, mods


class FakeClient:
    def __init__(self):
        self.posts = []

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
        set_config(tmp, 'post_mode = "manual"', 'post_mode = "api"')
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
        set_config(tmp, 'x_handle = ""', 'x_handle = "koyomi_kaiun"')
        (tmp / "brand" / "monthly").mkdir(parents=True)
        (tmp / "brand" / "monthly" / "2026-12.jpg").write_bytes(b"jpg")
        cfg = core.load_config()
        page = m["build_site"].render(cfg, [], core.now(cfg).date())
        self.assertIn('href="https://x.com/koyomi_kaiun"', page)
        self.assertIn("DM での鑑定や勧誘は行っていません", page)
        self.assertIn(f"../{tmp.name}/brand/monthly/2026-12.jpg", page)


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


if __name__ == "__main__":
    unittest.main()
