import csv
import importlib
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SRC))


def fresh_env(now="2026-12-11T06:00:00+09:00", with_products=True):
    tmp = Path(tempfile.mkdtemp())
    for name in ("config.toml",):
        shutil.copy(SRC / name, tmp / name)
    shutil.copytree(SRC / "data", tmp / "data")
    shutil.copytree(SRC / "templates", tmp / "templates")
    (tmp / "state").mkdir()
    if with_products:
        path = tmp / "data" / "products.csv"
        with open(path, encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        for i, r in enumerate(rows):
            r["url"] = f"https://af.example.com/{i}"
        with open(path, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=rows[0].keys())
            w.writeheader()
            w.writerows(rows)
    os.environ["AFFBOT_ROOT"] = str(tmp)
    os.environ["AFFBOT_NOW"] = now
    import bot.core
    importlib.reload(bot.core)
    mods = {}
    for m in ("rank_programs", "build_queue", "post", "learn"):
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


class TestWeight(unittest.TestCase):
    def test_weight(self):
        _, core, _ = fresh_env()
        self.assertEqual(core.tweet_weight("abc"), 3)
        self.assertEqual(core.tweet_weight("あいう"), 6)
        self.assertEqual(core.tweet_weight("a https://example.com/very/long/path"), 2 + 23)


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


class TestQueue(unittest.TestCase):
    def test_build_with_products(self):
        _, core, m = fresh_env()
        q = m["build_queue"].build()
        cfg = core.load_config()
        self.assertTrue(q)
        for item in q:
            self.assertLessEqual(core.tweet_weight(item["text"]), 280)
            hm = item["scheduled_at"][11:16]
            if hm in cfg["schedule"]["affiliate_slots"]:
                self.assertEqual(item["kind"], "affiliate")
                self.assertTrue(item["text"].startswith("【PR】"))
                self.assertIn("https://", item["text"])
            else:
                self.assertEqual(item["kind"], "value")
                self.assertNotIn("http", item["text"])
        # 同じ商品が冷却期間内に重複しない
        aff = [i["ref_id"] for i in q if i["kind"] == "affiliate"]
        self.assertEqual(len(aff), len(set(aff)))
        # 冪等：再実行しても増えない
        self.assertEqual(len(m["build_queue"].build()), len(q))

    def test_placeholder_products_never_posted(self):
        _, _, m = fresh_env(with_products=False)
        q = m["build_queue"].build()
        self.assertTrue(all(i["kind"] == "value" for i in q))
        self.assertTrue(all("REPLACE_ME" not in i["text"] for i in q))
        self.assertTrue(all("プロフのリンク" not in i["text"] for i in q))


class TestPostAndLearn(unittest.TestCase):
    def test_post_budget_and_learn(self):
        tmp, core, m = fresh_env(now="2026-12-11T00:00:00+09:00")
        m["build_queue"].build()
        cfg = core.load_config()
        queue = core.load_queue()
        client = FakeClient()
        # 22:00 時点：遅延3h超（07:30/12:15/18:30）はスキップ、21:30 は投稿
        now = core.now(cfg).replace(hour=22)
        m["post"].run_api(cfg, queue, now, client)
        st = {q["scheduled_at"][11:16]: q["status"] for q in queue if q["scheduled_at"].startswith("2026-12-11")}
        self.assertEqual(st["07:30"], "skipped")
        self.assertEqual(st["21:30"], "posted")
        self.assertEqual(st["18:30"], "skipped")  # 3.5h遅れ
        self.assertEqual(len(client.posts), 1)
        self.assertTrue(client.posts[-1].startswith("【PR】"))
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
        self.assertTrue(any(v["clicks"] == 2 for v in stats["products"].values()))


if __name__ == "__main__":
    unittest.main()
