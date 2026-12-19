from __future__ import annotations

import html
import json
import logging
import os
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)

REPORTS_DIR = Path("reports")
LATEST_JSON = REPORTS_DIR / "latest.json"
SCOUT_JSON = REPORTS_DIR / "scout_latest.json"
NEWS_JSON = REPORTS_DIR / "news_latest.json"
OUT_MD = REPORTS_DIR / "overview.md"
OUT_JSON = REPORTS_DIR / "overview.json"

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
SEND_OVERVIEW_TELEGRAM = os.environ.get("SEND_OVERVIEW_TELEGRAM", "true").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}


def load_json(path: Path) -> Any:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        logging.warning("Не удалось прочитать %s: %s", path, exc)
        return None


def parse_utc(ts: Any) -> datetime | None:
    if not ts or not isinstance(ts, str):
        return None
    try:
        cleaned = ts.strip().replace(" UTC", "").replace("Z", "+00:00")
        dt = datetime.fromisoformat(cleaned)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def freshness_badge(ts: Any, now: datetime, max_age_min: int = 240) -> str:
    dt = parse_utc(ts)
    if not dt:
        return "🔴 нет времени"
    age_min = max(0, int((now - dt).total_seconds() // 60))
    if age_min <= max_age_min:
        return f"🟢 {age_min}м назад"
    return f"🟡 устарело ({age_min}м)"


def to_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, str):
        cleaned = val.replace("$", "").replace(",", "").strip()
        try:
            return float(cleaned)
        except ValueError:
            return None
    return None


def fmt_price(val: float | None) -> str:
    if val is None or val <= 0:
        return "—"
    if val >= 1000:
        return f"${val:,.2f}"
    if val >= 1:
        return f"${val:.2f}"
    if val >= 0.01:
        return f"${val:.4f}"
    return f"${val:.8f}".rstrip("0").rstrip(".")


def extract_btc(latest: dict[str, Any]) -> tuple[str, float | None, float | None, str | None]:
    btc = latest.get("btc") or latest.get("market") or {}
    if not isinstance(btc, dict):
        btc = {}

    regime = (
        latest.get("btc_regime")
        or btc.get("regime")
        or btc.get("status")
        or latest.get("regime")
        or "НЕИЗВЕСТНО"
    )
    price = to_float(
        latest.get("btc_price")
        if latest.get("btc_price") is not None
        else btc.get("price") or btc.get("btc_price")
    )
    chg = to_float(
        latest.get("btc_ret_7d")
        if latest.get("btc_ret_7d") is not None
        else latest.get("btc_change_7d") or btc.get("change_7d") or btc.get("chg_7d")
    )
    ts = (
        latest.get("generated_at")
        or latest.get("updated_at")
