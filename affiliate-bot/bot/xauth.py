"""X との連携（OAuth 2.0）と、その見張り。GitHub Actions から使う。

  python -m bot.xauth connect   「X連携」ワークフロー用。許可のリンクを Issue に出し、許可されたらトークンを保存する
  python -m bot.xauth ensure    定期実行の最初に呼ぶ。アクセストークンの期限が近ければ更新する
  python -m bot.xauth notify    連携が切れた・自動投稿に失敗した時に Issue を立てて知らせる
  python -m bot.xauth status    いまの状態を表示する

connect の流れ（X の許可コードは発行から30秒で失効するので、人の手を挟まずに受け取る）:
  1. このジョブの中に受け口（小さな HTTP サーバー）を立て、cloudflared の一時トンネルで外から届くようにする
  2. 許可用のリンクを Issue に書く → 運営者が開いて X で「許可」を押す
  3. X は登録済みのコールバック（GitHub Pages の /x-auth/）に戻す。そのページが受け口へ転送する
  4. 受け口がコードをトークンに交換し、許可したアカウントを確かめ、暗号化して state/x_token.json に保存する
"""
from __future__ import annotations

import html
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import core, xapi

PORT = 8787
WAIT_SECONDS = 600
MAX_ATTEMPTS = 8  # 1回の連携で X にコードを送る回数の上限（リンクは公開の Issue に出るので、いたずら対策）
TUNNEL_RE = re.compile(r"https://([a-z0-9-]+)\.trycloudflare\.com")
CONNECT_TITLE = "🔗 X連携：リンクを開いて「許可」を押してください"
RECONNECT_TITLE = "⚠️ X連携が切れました（自動投稿が止まっています）"
FAILED_TITLE = "⚠️ 自動投稿に失敗しました"
RERUN = "リポジトリの Actions →「X連携」→ Run workflow"

PAGE = """<!doctype html><html lang="ja"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">
<title>X連携</title>
<body style="font-family:sans-serif;max-width:32em;margin:3em auto;padding:0 1.2em;line-height:1.8">
<h1 style="font-size:1.3em">{title}</h1><p>{message}</p></body></html>"""


# ---------- GitHub の Issue（運営者への連絡に使う） ----------

def gh_api(method: str, path: str, body: dict | None = None) -> dict | None:
    """このリポジトリの GitHub API を呼ぶ。Actions の外（トークンなし）や失敗時は None。"""
    token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if not (token and repo):
        return None
    req = urllib.request.Request(f"https://api.github.com/repos/{repo}{path}", method=method,
                                 data=json.dumps(body).encode() if body is not None else None)
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    req.add_header("User-Agent", xapi.USER_AGENT)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read() or b"{}")
    except Exception as e:
        print(f"GitHub API {method} {path} に失敗: {e}")
        return None


def open_issue(title: str, body: str) -> int | None:
    res = gh_api("POST", "/issues", {"title": title, "body": body})
    return res.get("number") if res else None


def close_issue(number: int | None, body: str | None = None) -> None:
    if number:
        gh_api("PATCH", f"/issues/{number}", {"state": "closed", **({"body": body} if body else {})})


# ---------- 連携（connect） ----------

class Flow:
    """許可 1 回ぶんの状態。handle() がコールバックを処理する。"""

    def __init__(self, cfg: dict, client_id: str, client_secret: str, tunnel: str):
        self.cfg, self.cid, self.csec = cfg, client_id, client_secret
        self.redirect = cfg["x"]["callback_url"]
        self.state = f"{secrets.token_urlsafe(16)}.{tunnel}"
        self.verifier, challenge = xapi.pkce_pair()
        self.url = xapi.authorize_url(client_id, self.redirect, self.state, challenge)
        self.done = threading.Event()
        self.username = ""
        self.attempts = 0
        self._lock = threading.Lock()

    def handle(self, q: dict) -> tuple[bool, str]:
        """(成功したか, 画面に出す文)。失敗しても、同じリンクからやり直せる。"""
        with self._lock:
            if self.done.is_set():
                return True, f"@{self.username} との連携はもう完了しています。このページは閉じて大丈夫です。"
            if not secrets.compare_digest(q.get("state", ""), self.state):
                return False, f"このリンクは古いものです。{RERUN} で新しいリンクを出してください。"
            if q.get("error") or not q.get("code"):
                return False, "許可されませんでした。Issue のリンクをもう一度開いて「許可」を押してください。"
            self.attempts += 1
            if self.attempts > MAX_ATTEMPTS:
                return False, f"試した回数が多すぎます。{RERUN} で新しいリンクを出してください。"
            try:
                res = xapi.exchange_code(q["code"], self.verifier, self.redirect, self.cid, self.csec)
            except Exception as e:
                print(f"トークンの取得に失敗: {e}")
                return False, ("X からトークンを受け取れませんでした。Issue のリンクをもう一度開いて試してください。"
                               "何度やっても同じなら、GitHub に登録した Client Secret と、X の開発者コンソールの"
                               f"アプリの種類・Callback URI を確認してください。（X の応答：{str(e)[:200]}）")

            def discard():  # 保存しないトークンは無効にしておく
                for key in ("access_token", "refresh_token"):
                    if res.get(key):
                        xapi.revoke(res[key], self.cid, self.csec)

            try:
                me = xapi.XClient(tokens={"access_token": res["access_token"], "refresh_token": "",
                                          "expires_at": int(time.time()) + 3600}).me()
            except Exception as e:
                print(f"アカウントの確認に失敗: {e}")
                discard()
                return False, ("許可は通りましたが、そのあとの X API の呼び出しに失敗しました。"
                               "X の開発者コンソールでクレジットを購入済みか確認してから、Issue のリンクをもう一度"
                               f"開いてください。（X の応答：{str(e)[:200]}）")
            want = self.cfg["account"].get("x_handle", "").lstrip("@").lower()
            if want and me.get("username", "").lower() != want:
                discard()
                return False, (f"@{me.get('username')} で許可されましたが、投稿用のアカウントは @{want} です。"
                               f"X で @{want} に切り替えてから、Issue のリンクをもう一度開いてください。"
                               "（いまの許可は取り消しました）")
            if not res.get("refresh_token"):
                discard()
                return False, "X から更新用トークンが届きませんでした。もう一度リンクを開いて試してください。"
            self.username = me.get("username", "")
            xapi.store_token_response(res, self.csec, {"username": self.username, "user_id": me.get("id", ""),
                                                       "connected_at": int(time.time())})
            self.done.set()
            return True, (f"@{self.username} と連携できました。次の投稿時刻から自動で投稿されます。"
                          "このページは閉じて大丈夫です。")


def make_handler(box: dict):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            url = urllib.parse.urlsplit(self.path)
            flow = box.get("flow")
            if url.path == "/ping" or flow is None:
                return self._reply("ok", "text/plain")
            if url.path != "/cb":
                return self._reply("not found", "text/plain", 404)
            q = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
            ok, message = flow.handle(q)
            self._reply(PAGE.format(title="✅ 連携できました" if ok else "うまくいきませんでした",
                                    message=html.escape(message)), "text/html")

        def _reply(self, text: str, ctype: str, status: int = 200):
            data = text.encode()
            self.send_response(status)
            self.send_header("Content-Type", f"{ctype}; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):  # 許可コードの入った URL をログに残さない
            pass

    return Handler


def start_tunnel(port: int, timeout: int = 60):
    """cloudflared の一時トンネルを開き、(プロセス, サブドメイン) を返す。"""
    env = {k: os.environ[k] for k in ("PATH", "HOME") if k in os.environ}  # 秘密の値は渡さない
    proc = subprocess.Popen(
        [os.environ.get("CLOUDFLARED", "cloudflared"), "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
    found: list[str] = []

    def pump():  # 出力を読み続ける（読まないとプロセスが止まる）
        for line in proc.stdout:
            m = TUNNEL_RE.search(line)
            if m and m.group(1) != "api" and not found:  # api.trycloudflare.com は発行元の窓口で、受け口ではない
                found.append(m.group(1))

    threading.Thread(target=pump, daemon=True).start()
    deadline = time.time() + timeout
    while time.time() < deadline and not found and proc.poll() is None:
        time.sleep(0.5)
    if not found:
        proc.kill()
        raise RuntimeError("トンネルを開けませんでした")
    return proc, found[0]


def wait_reachable(sub: str, seconds: int = 45) -> bool:
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"https://{sub}.trycloudflare.com/ping", timeout=5) as r:
                if r.read() == b"ok":
                    return True
        except Exception:
            pass
        time.sleep(3)
    return False


def connect(cfg: dict | None = None) -> int:
    cfg = cfg or core.load_config()
    cid, csec = (os.environ.get(k, "") for k in xapi.ENV_OAUTH2)
    if not (cid and csec):
        print("X_CLIENT_ID と X_CLIENT_SECRET が GitHub Secrets に登録されていません。"
              "Settings → Secrets and variables → Actions で登録してから、もう一度実行してください。")
        return 1
    old = core.read_json(core.STATE / xapi.TOKEN_FILE, None) or {}
    handle = cfg["account"].get("x_handle", "").lstrip("@")
    if not handle:  # 許可されたアカウントが投稿用のものか確かめるのに使う
        print("config.toml の [account] x_handle に、投稿用アカウントのユーザー名を入れてください。")
        return 1
    box: dict = {}
    server = ThreadingHTTPServer(("127.0.0.1", PORT), make_handler(box))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    proc = issue = None
    try:
        proc, sub = start_tunnel(PORT)
        flow = box["flow"] = Flow(cfg, cid, csec, sub)
        if not wait_reachable(sub):
            print("受け口の確認に時間がかかっています（そのまま続けます）")
        issue = open_issue(CONNECT_TITLE, "\n".join([
            "自動投稿のための X 連携です。**10分以内**に下の手順を済ませてください。",
            "",
            f"1. X に **@{handle}** でログインしていることを確かめる",
            f"2. 👉 **[X の許可画面を開く]({flow.url})**",
            "3. 「アプリにアクセスを許可」を押す →「連携できました」と出たら完了",
            "",
            f"時間切れになったら {RERUN} をもう一度（リンクは毎回変わります）。この Issue は終わると自動で閉じます。",
        ]))
        if issue:
            print(f"Issue #{issue} に許可用のリンクを書きました。Issues タブから開いてください。")
        else:
            print("Issue を作れませんでした。下のリンクを開いてください。\n" + flow.url)
        ok = flow.done.wait(WAIT_SECONDS)
        if ok:
            time.sleep(2)  # 完了画面を返し終えるのを待つ
            print(f"@{flow.username} と連携しました")
            close_issue(issue, f"✅ @{flow.username} と連携できました。次の投稿時刻から自動で投稿されます。")
            close_issue(old.get("notice_issue"))
        else:
            print("時間内に許可されませんでした")
            close_issue(issue, f"⏱ 時間切れです。{RERUN} をもう一度実行してください。")
        return 0 if ok else 1
    except Exception as e:
        print(f"連携を始められませんでした: {e}")
        close_issue(issue, f"連携を始められませんでした。{RERUN} をもう一度実行してください。")
        return 1
    finally:
        if proc:
            proc.kill()
            proc.wait()
            proc.stdout.close()
        server.shutdown()
        server.server_close()


# ---------- 定期実行で使うもの ----------

def ensure(cfg: dict | None = None) -> None:
    """投稿の前にアクセストークンを更新しておく（更新したら、ワークフローがすぐ保存する）。"""
    cfg = cfg or core.load_config()
    status = xapi.connection_status()
    print(f"X 連携の状態: {status}")
    if status != "oauth2" or cfg["mode"]["post_mode"] != "api":
        return
    try:
        if xapi.XClient().ensure_fresh():
            print("アクセストークンを更新しました")
    except xapi.XAuthError as e:
        print(f"X 連携が切れています: {e}")
    except Exception as e:
        print(f"トークンを更新できませんでした（次回また試します）: {e}")


def notify(cfg: dict | None = None) -> None:
    """連携切れは1回だけ、投稿の失敗は1日1回まで、Issue で知らせる。"""
    cfg = cfg or core.load_config()
    path = core.STATE / xapi.TOKEN_FILE
    blob = core.read_json(path, None)
    if xapi.connection_status() == "reconnect" and isinstance(blob, dict) and not blob.get("notice_issue"):
        number = open_issue(RECONNECT_TITLE, "\n".join([
            "X との連携が切れたため、自動投稿を止めています。",
            "",
            f"- つなぎ直す：{RERUN}（出てきた Issue のリンクから「許可」を押すだけです）",
            "- それまでの投稿：`affiliate-bot/out/TODAY.md` のリンクから手で投稿できます",
            "",
            f"記録された理由：`{blob.get('reason') or '保存したトークンを読めませんでした（Client Secret を作り直した場合など）'}`",
        ]))
        if number:
            blob["notice_issue"] = number
            core.write_json(path, blob)

    now = core.now(cfg)
    queue = core.load_queue()
    failed = [q for q in queue if q["status"] == "failed" and not q.get("notified")
              and now - datetime.fromisoformat(q["scheduled_at"]) < timedelta(days=1)]
    seen = core.read_json(core.STATE / "notify.json", {})
    if failed and seen.get("failed_on") != f"{now:%Y-%m-%d}":
        lines = [f"- {q['scheduled_at'][5:16].replace('T', ' ')}（{q['kind']}）: `{q.get('reason', '')[:200]}`" for q in failed]
        number = open_issue(FAILED_TITLE, "\n".join([
            "X が投稿を受け付けませんでした。同じ投稿は自動では送り直しません（二重投稿を防ぐため）。",
            "`affiliate-bot/out/TODAY.md` のリンクから手で投稿できます。",
            "",
            *lines,
            "",
            "よくある原因：X の開発者コンソールでクレジットが残っていない／アプリの権限が「Read」だけになっている。",
        ]))
        if number:
            for q in failed:
                q["notified"] = True
            core.save_queue(queue)
            core.write_json(core.STATE / "notify.json", {"failed_on": f"{now:%Y-%m-%d}"})


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else "status"
    if cmd == "connect":
        return connect()
    if cmd == "ensure":
        ensure()
    elif cmd == "notify":
        notify()
    else:
        print(xapi.connection_status())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
