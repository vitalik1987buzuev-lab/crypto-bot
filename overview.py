import html
import logging
import os
import requests

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
SEND_OVERVIEW_TELEGRAM = os.environ.get("SEND_OVERVIEW_TELEGRAM", "true").lower() in {"1", "true", "yes", "on"}


def extract_btc(latest: dict) -> tuple[str, float | None, float | None]:
    btc = latest.get("btc") or latest.get("market") or {}
    if not isinstance(btc, dict):
        return "НЕИЗВЕСТНО", None, None
    regime = btc.get("regime") or btc.get("status") or latest.get("regime") or "НЕИЗВЕСТНО"
    price = btc.get("price") or btc.get("btc_price")
    chg = btc.get("change_7d") if btc.get("change_7d") is not None else btc.get("chg_7d")
    return str(regime), price if isinstance(price, (int, float)) else None, chg if isinstance(chg, (int, float)) else None


def extract_items(latest: dict) -> list[dict]:
    for key in ("items", "coins", "setups", "data", "results"):
        val = latest.get(key)
        if isinstance(val, list) and val:
            return [x for x in val if isinstance(x, dict)]
    return []


def send_telegram_overview(md_text: str, run_url: str = "") -> None:
    if not SEND_OVERVIEW_TELEGRAM:
        logging.info("SEND_OVERVIEW_TELEGRAM выключен — отправка пропущена.")
        return
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        logging.error("Не заданы TELEGRAM_TOKEN или TELEGRAM_CHAT_ID.")
        return

    header = "🧭 <b>Сводная витрина крипто-бота</b>\n"
    suffix = f"\n<a href=\"{html.escape(run_url)}\">Открыть запуск в GitHub Actions</a>" if run_url else ""
    plain = md_text.replace("**", "").replace("### ", "").replace("## ", "")
    safe_body = html.escape(plain)

    chunks: list[str] = []
    limit = 3800
    while safe_body:
        chunks.append(safe_body[:limit])
        safe_body = safe_body[limit:]

    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    chat_ids = [c.strip() for c in TELEGRAM_CHAT_ID.split(",") if c.strip()]

    for chat_id in chat_ids:
        for idx, chunk in enumerate(chunks):
            payload_text = (header if idx == 0 else "") + f"<pre>{chunk}</pre>" + (suffix if idx == len(chunks) - 1 else "")
            try:
                resp = requests.post(
                    url,
                    json={
                        "chat_id": chat_id,
                        "text": payload_text,
                        "parse_mode": "HTML",
                        "disable_web_page_preview": True,
                    },
                    timeout=20,
                )
                if not resp.ok:
                    logging.error("Telegram HTTP %s для %s: %s", resp.status_code, chat_id, resp.text[:300])
                else:
                    logging.info("Telegram: отправлено в %s (часть %d/%d)", chat_id, idx + 1, len(chunks))
            except requests.RequestException as exc:
                logging.error("Ошибка сети при отправке в %s: %s", chat_id, exc)
