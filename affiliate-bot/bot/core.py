"""共通処理：設定・データ読み込み・状態保存・文字数計算。標準ライブラリのみ。"""
from __future__ import annotations

import csv
import json
import os
import re
import tomllib
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(os.environ.get("AFFBOT_ROOT", Path(__file__).resolve().parent.parent))
DATA = ROOT / "data"
STATE = ROOT / "state"
OUT = ROOT / "out"
TEMPLATES = ROOT / "templates"

PLACEHOLDER = "REPLACE_ME"
URL_WEIGHT = 23  # X は URL を一律23文字として数える
MAX_WEIGHT = 280
URL_RE = re.compile(r"https?://\S+")


def load_config() -> dict:
    with open(ROOT / "config.toml", "rb") as f:
        return tomllib.load(f)


def tz(cfg: dict) -> ZoneInfo:
    return ZoneInfo(cfg["schedule"]["timezone"])


def now(cfg: dict) -> datetime:
    fixed = os.environ.get("AFFBOT_NOW")  # テスト用
    if fixed:
        return datetime.fromisoformat(fixed).astimezone(tz(cfg))
    return datetime.now(tz(cfg))


def read_csv(name: str) -> list[dict]:
    path = DATA / name
    if not path.exists():
        return []
    with open(path, encoding="utf-8", newline="") as f:
        return [dict(r) for r in csv.DictReader(f)]


def read_json(path: Path, default):
    if not path.exists():
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")
    tmp.replace(path)


def load_templates(kind: str) -> list[dict]:
    return read_json(TEMPLATES / f"{kind}.json", [])


def load_queue() -> list[dict]:
    return read_json(STATE / "queue.json", [])


def save_queue(q: list[dict]) -> None:
    q.sort(key=lambda x: x["scheduled_at"])
    write_json(STATE / "queue.json", q)


def load_stats() -> dict:
    return read_json(STATE / "stats.json", {"templates": {}, "products": {}, "followers": []})


def save_stats(s: dict) -> None:
    write_json(STATE / "stats.json", s)


def _char_weight(ch: str) -> int:
    cp = ord(ch)
    if (0 <= cp <= 4351 or 8192 <= cp <= 8205 or 8208 <= cp <= 8223
            or 8242 <= cp <= 8247):
        return 1
    return 2


def tweet_weight(text: str) -> int:
    """X の重み付き文字数（日本語・絵文字は2、URLは23）。"""
    urls = URL_RE.findall(text)
    rest = URL_RE.sub("", text)
    return URL_WEIGHT * len(urls) + sum(_char_weight(c) for c in rest)


def fits(text: str) -> bool:
    return tweet_weight(text) <= MAX_WEIGHT


def is_clean(text: str, cfg: dict) -> bool:
    """景表法などで問題になりやすい断定表現が入っていないか。"""
    return not any(w in text for w in cfg["compliance"].get("banned_words", []))


class Budget:
    """X API 従量課金の月次見積もり。state/budget.json に記録。"""

    def __init__(self, cfg: dict):
        self.cfg = cfg["budget"]
        self.path = STATE / "budget.json"
        self.data = read_json(self.path, {})
        self.month = now(cfg).strftime("%Y-%m")

    @property
    def spent(self) -> float:
        return float(self.data.get(self.month, 0.0))

    def can_spend(self, usd: float) -> bool:
        return self.spent + usd <= float(self.cfg["monthly_usd_limit"]) + 1e-9

    def add(self, usd: float) -> None:
        self.data[self.month] = round(self.spent + usd, 4)
        write_json(self.path, self.data)
