"""X API v2 クライアント（OAuth 1.0a ユーザーコンテキスト、標準ライブラリのみ）。

必要な環境変数（GitHub Secrets に登録）:
  X_API_KEY, X_API_SECRET, X_ACCESS_TOKEN, X_ACCESS_SECRET
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.x.com/2"
ENV_KEYS = ("X_API_KEY", "X_API_SECRET", "X_ACCESS_TOKEN", "X_ACCESS_SECRET")


def _q(s: str) -> str:
    return urllib.parse.quote(str(s), safe="~")


def oauth_signature(method: str, url: str, params: dict, consumer_secret: str, token_secret: str) -> str:
    pairs = sorted((_q(k), _q(v)) for k, v in params.items())
    param_str = "&".join(f"{k}={v}" for k, v in pairs)
    base = "&".join([method.upper(), _q(url), _q(param_str)])
    key = f"{_q(consumer_secret)}&{_q(token_secret)}"
    digest = hmac.new(key.encode(), base.encode(), hashlib.sha1).digest()
    return base64.b64encode(digest).decode()


def has_credentials() -> bool:
    return all(os.environ.get(k) for k in ENV_KEYS)


class XClient:
    def __init__(self):
        if not has_credentials():
            raise RuntimeError("X API のキーが未設定です: " + ", ".join(ENV_KEYS))
        self.ck, self.cs, self.tk, self.ts = (os.environ[k] for k in ENV_KEYS)

    def _auth_header(self, method: str, url: str, query: dict) -> str:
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

    def _request(self, method: str, path: str, query: dict | None = None, body: dict | None = None) -> dict:
        query = query or {}
        url = API + path
        full = url + ("?" + urllib.parse.urlencode(query, quote_via=urllib.parse.quote) if query else "")
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(full, data=data, method=method)
        req.add_header("Authorization", self._auth_header(method, url, query))
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"X API {method} {path} -> {e.code}: {e.read().decode(errors='replace')[:500]}") from e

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
