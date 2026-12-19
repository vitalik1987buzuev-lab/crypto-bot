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

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

REPORTS_DIR = Path("reports")
LATEST_JSON = REPORTS_DIR / "latest.json"
SCOUT_JSON = REPORTS_DIR / "scout_latest.json"
NEWS_JSON = REPORTS_DIR / "news_latest.json"
OUT_MD = REPORTS_DIR / "overview.md"
OUT_JSON = REPORTS_DIR / "overview.json"

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
SEND_OVERVIEW_TELEGRAM = os.environ.get("SEND_OVERVIEW_TELEGRAM", "true").strip().lower() in {"1", "true", "yes", "on"}


def load_json(path: Path) -> Any:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        logging.warning("Не удалось прочитать %s: %s", path, exc)
        return None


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


def parse_utc(ts: Any) -> datetime | None:
    if not ts or not isinstance(ts, str):
        return None
    try:
        dt = datetime.fromisoformat(ts.strip().replace(" UTC", "").replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def freshness(ts: Any, now: datetime) -> str:
    dt = parse_utc(ts)
    if not dt:
        return "🔴 нет времени"
    mins = max(0, int((now - dt).total_seconds() // 60))
    return f"🟢 {mins}м назад" if mins <= 240 else f"🟡 {mins}м"


def score_candidate(item: dict[str, Any], risk_off: bool) -> dict[str, Any]:
    sym = str(item.get("symbol") or item.get("ticker") or "?").upper()
    entry = to_float(item.get("buy_price") or item.get("price") or item.get("entry"))
    atr = to_float(item.get("atr") or item.get("atr_1d"))
    rsi = to_float(item.get("rsi_1d") if item.get("rsi_1d") is not None else item.get("rsi"))
    rs_7d = to_float(item.get("rs_7d") or item.get("btc_ret_7d")) or 0.0
    base = to_float(item.get("score")) or 50.0

    if entry and atr and atr > 0:
        sl = entry - 1.5 * atr
        tp1 = entry + 2.0 * (entry - sl)
        tp2 = entry + 3.5 * (entry - sl)
    else:
        sl = to_float(item.get("stop") or item.get("sl"))
        tp1 = to_float(item.get("sell_tp1") or item.get("tp1"))
        tp2 = to_float(item.get("sell_tp2") or item.get("tp2"))

    overheated = rsi is not None and rsi >= 75
    score = max(0.0, min(100.0, round(base * 0.5 + max(-15.0, min(20.0, rs_7d)) + (-20.0 if risk_off else 10.0) - (20.0 if overheated else 0.0), 1)))

    if overheated:
        bucket, badge = "risk", "🔴 ПЕРЕГРЕВ"
    elif risk_off and score < 65:
        bucket, badge = "risk", "🟡 ОСТОРОЖНО"
    elif score >= 65:
        bucket, badge = "candidates", "🟢 КАНДИДАТ"
    else:
        bucket, badge = "risk", "⚪ ФОН"

    return {
        "symbol": sym,
        "score": score,
        "bucket": bucket,
        "badge": badge,
        "entry": entry,
        "sl": sl,
        "tp1": tp1,
        "tp2": tp2,
        "rsi": round(rsi, 1) if rsi is not None else None,
    }


def send_telegram(text: str, run_url: str) -> None:
    if not SEND_OVERVIEW_TELEGRAM or not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        return
    payload = json.dumps({
        "chat_id": TELEGRAM_CHAT_ID.split(",")[0].strip(),
        "text": (text + (f'\n<a href="{html.escape(run_url)}">GitHub Actions</a>' if run_url else ""))[:3950],
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }).encode("utf-8")
    req = urllib.request.Request(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage", data=payload, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            logging.info("Telegram HTTP %s", resp.status)
    except urllib.error.HTTPError as exc:
        logging.error("Telegram HTTP %s: %s", exc.code, exc.read().decode("utf-8", errors="replace")[:250])


def main() -> None:
    now = datetime.now
