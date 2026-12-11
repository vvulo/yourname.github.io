"""X API v2 クライアント（標準ライブラリのみ）。

認証は2通り。

OAuth 2.0 … いまの X で新しく作るアプリはこちらだけが使える。
    GitHub Secrets: X_CLIENT_ID, X_CLIENT_SECRET
    「X連携」ワークフロー（bot.xauth）で一度だけ許可すると、トークンが state/x_token.json に保存される。
    アクセストークンは2時間で切れ、更新用トークンは使うたびに新しいものに替わるので、
    更新したらすぐ保存する。ファイルは Client Secret から作った鍵で暗号化してある。

OAuth 1.0a … 以前からあるアプリ向け（X は 2027-03-31 に終了予定）。
    GitHub Secrets: X_API_KEY, X_API_SECRET, X_ACCESS_TOKEN, X_ACCESS_SECRET
"""
from __future__ import annotations

import base64
import functools
import hashlib
import hmac
import json
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

from . import core

API = "https://api.x.com/2"
TOKEN_URL = API + "/oauth2/token"
REVOKE_URL = API + "/oauth2/revoke"
AUTHORIZE_URL = "https://x.com/i/oauth2/authorize"
SCOPES = "tweet.read tweet.write users.read offline.access"
ENV_KEYS = ("X_API_KEY", "X_API_SECRET", "X_ACCESS_TOKEN", "X_ACCESS_SECRET")
ENV_OAUTH2 = ("X_CLIENT_ID", "X_CLIENT_SECRET")
TOKEN_FILE = "x_token.json"
USER_AGENT = "affiliate-bot/1.0"
REFRESH_MARGIN = 300  # 残りがこの秒数を切ったらアクセストークンを更新する
KDF_ROUNDS = 200_000


class XAuthError(RuntimeError):
    """X との連携をやり直す必要がある（更新用トークンが無効になった等）。"""


def _send(req: urllib.request.Request) -> bytes:
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def _q(s: str) -> str:
    return urllib.parse.quote(str(s), safe="~")


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


# ---------- トークンの保存（暗号化） ----------

@functools.lru_cache(maxsize=8)  # 鍵の計算は重いので、同じファイルを何度も読む時のために覚えておく
def _keys(secret: str, nonce: bytes) -> tuple[bytes, bytes]:
    master = hashlib.pbkdf2_hmac("sha256", secret.encode(), nonce, KDF_ROUNDS)
    return (hmac.new(master, b"enc", hashlib.sha256).digest(),
            hmac.new(master, b"mac", hashlib.sha256).digest())


def _stream(key: bytes, nonce: bytes, n: int) -> bytes:
    out = bytearray()
    i = 0
    while len(out) < n:
        out += hmac.new(key, nonce + i.to_bytes(8, "big"), hashlib.sha256).digest()
        i += 1
    return bytes(out[:n])


def seal(obj: dict, secret: str) -> dict:
    """HMAC-SHA256 のカウンターモードで暗号化し、改ざん検知用のタグを付ける。"""
    nonce = secrets.token_bytes(16)
    enc, mac = _keys(secret, nonce)
    plain = json.dumps(obj, separators=(",", ":")).encode()
    ct = bytes(a ^ b for a, b in zip(plain, _stream(enc, nonce, len(plain))))
    tag = hmac.new(mac, nonce + ct, hashlib.sha256).digest()
    return {"v": 1, "nonce": _b64(nonce), "ct": _b64(ct), "tag": _b64(tag)}


def unseal(blob: dict, secret: str) -> dict | None:
    """復号する。鍵が違う・壊れている場合は None。"""
    try:
        nonce, ct, tag = _unb64(blob["nonce"]), _unb64(blob["ct"]), _unb64(blob["tag"])
        enc, mac = _keys(secret, nonce)
        if not hmac.compare_digest(tag, hmac.new(mac, nonce + ct, hashlib.sha256).digest()):
            return None
        plain = bytes(a ^ b for a, b in zip(ct, _stream(enc, nonce, len(ct))))
        return json.loads(plain)
    except (KeyError, TypeError, ValueError):
        return None


def _token_path():
    return core.STATE / TOKEN_FILE


def _stamp() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def save_tokens(tok: dict, secret: str) -> None:
    blob = seal(tok, secret)
    blob.update(status="ok", updated_at=_stamp())
    core.write_json(_token_path(), blob)


def load_tokens(secret: str) -> dict | None:
    blob = core.read_json(_token_path(), None)
    if not isinstance(blob, dict) or blob.get("status") != "ok":
        return None
    return unseal(blob, secret)


def mark_reconnect(reason: str) -> None:
    """連携が切れたことを記録する（次回から manual 扱いになり、連携のやり直しを案内する）。"""
    core.write_json(_token_path(), {"v": 1, "status": "reconnect", "reason": reason[:300], "updated_at": _stamp()})


def store_token_response(res: dict, secret: str, prev: dict | None = None) -> dict:
    """トークンエンドポイントの応答を保存用の形にして、すぐ書き出す。"""
    prev = prev or {}
    tok = {
        "access_token": res["access_token"],
        "refresh_token": res.get("refresh_token") or prev.get("refresh_token", ""),
        "expires_at": int(time.time()) + int(res.get("expires_in", 7200)),
        "scope": res.get("scope", prev.get("scope", "")),
        "username": prev.get("username", ""),
        "user_id": prev.get("user_id", ""),
        "connected_at": prev.get("connected_at", 0),
    }
    save_tokens(tok, secret)
    return tok


# ---------- いまの状態 ----------

def _oauth2_env() -> bool:
    return all(os.environ.get(k) for k in ENV_OAUTH2)


def connection_status() -> str:
    """oauth2 / oauth1: 投稿できる。unlinked: キーはあるが未連携。reconnect: 連携のやり直しが必要。none: 未設定。"""
    if _oauth2_env():
        blob = core.read_json(_token_path(), None)
        if not isinstance(blob, dict):
            return "unlinked"
        if blob.get("status") == "ok" and unseal(blob, os.environ["X_CLIENT_SECRET"]):
            return "oauth2"
        return "reconnect"
    if all(os.environ.get(k) for k in ENV_KEYS):
        return "oauth1"
    return "none"


def has_credentials() -> bool:
    return connection_status() in ("oauth2", "oauth1")


def linked_since() -> float | None:
    """OAuth 2.0 で連携した時刻（エポック秒）。それより前の予定は、手で投稿する扱いのままにする。"""
    if connection_status() != "oauth2":
        return None
    return (load_tokens(os.environ["X_CLIENT_SECRET"]) or {}).get("connected_at") or None


def effective_mode(cfg: dict) -> str:
    """実際の動き方。config が api でも、X と連携できていない間は manual。"""
    return "api" if cfg["mode"]["post_mode"] == "api" and has_credentials() else "manual"


# ---------- OAuth 2.0 ----------

def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    challenge = _b64(hashlib.sha256(verifier.encode()).digest())
    return verifier, challenge


def authorize_url(client_id: str, redirect_uri: str, state: str, challenge: str) -> str:
    params = {
        "response_type": "code", "client_id": client_id, "redirect_uri": redirect_uri, "scope": SCOPES,
        "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
    }
    return AUTHORIZE_URL + "?" + urllib.parse.urlencode(params, quote_via=urllib.parse.quote)


def token_request(params: dict, client_id: str, client_secret: str, url: str = TOKEN_URL) -> dict:
    """トークンエンドポイントを呼ぶ（Client ID と Secret を Basic 認証で送る）。"""
    req = urllib.request.Request(url, data=urllib.parse.urlencode(params).encode(), method="POST")
    basic = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
    req.add_header("Authorization", "Basic " + basic)
    req.add_header("Content-Type", "application/x-www-form-urlencoded")
    req.add_header("User-Agent", USER_AGENT)
    try:
        return json.loads(_send(req) or b"{}")
    except urllib.error.HTTPError as e:
        msg = f"X token -> {e.code}: {e.read().decode(errors='replace')[:300]}"
        if e.code in (400, 401, 403):
            raise XAuthError(msg) from e
        raise RuntimeError(msg) from e


def exchange_code(code: str, verifier: str, redirect_uri: str, client_id: str, client_secret: str) -> dict:
    """許可コード（発行から30秒で失効）をトークンに交換する。"""
    return token_request({"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri,
                          "code_verifier": verifier}, client_id, client_secret)


def revoke(token: str, client_id: str, client_secret: str) -> None:
    """トークンを無効にする（違うアカウントで許可された時の後始末）。失敗しても止めない。"""
    try:
        token_request({"token": token}, client_id, client_secret, REVOKE_URL)
    except Exception as e:
        print(f"トークンの取り消しに失敗: {e}")


# ---------- OAuth 1.0a ----------

def oauth_signature(method: str, url: str, params: dict, consumer_secret: str, token_secret: str) -> str:
    pairs = sorted((_q(k), _q(v)) for k, v in params.items())
    param_str = "&".join(f"{k}={v}" for k, v in pairs)
    base = "&".join([method.upper(), _q(url), _q(param_str)])
    key = f"{_q(consumer_secret)}&{_q(token_secret)}"
    digest = hmac.new(key.encode(), base.encode(), hashlib.sha1).digest()
    return base64.b64encode(digest).decode()


class XClient:
    def __init__(self, tokens: dict | None = None):
        """tokens を渡すと、保存せずにそのトークンで動く（連携直後の確認用）。"""
        self.mode = "oauth2" if tokens else connection_status()
        if self.mode == "oauth2":
            self.cid, self.csec = (os.environ[k] for k in ENV_OAUTH2)
            self.tok = tokens or load_tokens(self.csec)
            self.persist = tokens is None
        elif self.mode == "oauth1":
            self.ck, self.cs, self.tk, self.ts = (os.environ[k] for k in ENV_KEYS)
        else:
            raise XAuthError(f"X と連携できていません（状態: {self.mode}）")

    def refresh(self) -> None:
        """アクセストークンを更新する。更新用トークンも新しくなるので、すぐ保存する。"""
        if not self.persist:
            raise XAuthError("このトークンは更新できません")
        try:
            res = token_request({"grant_type": "refresh_token", "refresh_token": self.tok["refresh_token"]},
                                self.cid, self.csec)
        except XAuthError as e:
            mark_reconnect(str(e))
            raise
        self.tok = store_token_response(res, self.csec, self.tok)

    def ensure_fresh(self) -> bool:
        """期限が近ければ更新する。更新したら True。"""
        if self.mode == "oauth2" and self.tok["expires_at"] - time.time() < REFRESH_MARGIN:
            self.refresh()
            return True
        return False

    def _auth_header(self, method: str, url: str, query: dict) -> str:
        if self.mode == "oauth2":
            self.ensure_fresh()
            return "Bearer " + self.tok["access_token"]
        oauth = {
            "oauth_consumer_key": self.ck,
            "oauth_nonce": secrets.token_hex(16),
            "oauth_signature_method": "HMAC-SHA1",
            "oauth_timestamp": str(int(time.time())),
            "oauth_token": self.tk,
            "oauth_version": "1.0",
        }
        oauth["oauth_signature"] = oauth_signature(method, url, {**query, **oauth}, self.cs, self.ts)
        return "OAuth " + ", ".join(f'{_q(k)}="{_q(v)}"' for k, v in sorted(oauth.items()))

    def _request(self, method: str, path: str, query: dict | None = None, body: dict | None = None,
                 retry: bool = True) -> dict:
        query = query or {}
        url = API + path
        full = url + ("?" + urllib.parse.urlencode(query, quote_via=urllib.parse.quote) if query else "")
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(full, data=data, method=method)
        req.add_header("Authorization", self._auth_header(method, url, query))
        req.add_header("User-Agent", USER_AGENT)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            return json.loads(_send(req) or b"{}")
        except urllib.error.HTTPError as e:
            msg = f"X API {method} {path} -> {e.code}: {e.read().decode(errors='replace')[:500]}"
            if e.code == 401 and self.mode == "oauth2":
                if not self.persist:
                    raise XAuthError(msg) from e
                if retry:  # アクセストークンが早めに無効になっていた場合。401 なら投稿は作られていない
                    self.refresh()
                    return self._request(method, path, query, body, retry=False)
                mark_reconnect(msg)
                raise XAuthError(msg) from e
            raise RuntimeError(msg) from e

    def post(self, text: str) -> str:
        res = self._request("POST", "/tweets", body={"text": text})
        return res["data"]["id"]

    def tweet_metrics(self, ids: list[str]) -> dict[str, dict]:
        """自分の投稿の成績。non_public_metrics（リンククリック等）は投稿30日以内のみ取得可。"""
        out: dict[str, dict] = {}
        for fields in ("public_metrics,non_public_metrics", "public_metrics"):
            try:
                res = self._request("GET", "/tweets", {"ids": ",".join(ids), "tweet.fields": fields})
                break
            except XAuthError:
                raise
            except RuntimeError:
                if fields == "public_metrics":
                    raise
        for t in res.get("data", []):
            m = dict(t.get("public_metrics", {}))
            m.update(t.get("non_public_metrics", {}))
            out[t["id"]] = m
        return out

    def me(self) -> dict:
        return self._request("GET", "/users/me", {"user.fields": "public_metrics"})["data"]
