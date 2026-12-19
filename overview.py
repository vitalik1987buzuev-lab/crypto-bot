import html
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
import requests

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


def load_json(path: Path):
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        logging.warning("Не удалось прочитать %s: %s", path, exc)
        return None


def parse_utc(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        cleaned = ts.replace(" UTC", "").replace("Z", "+00:00")
        dt = datetime.fromisoformat(cleaned)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def freshness_badge(ts: str | None, now: datetime, max_age_min: int = 240) -> str:
    dt = parse_utc(ts)
    if not dt:
        return "🔴 нет времени"
    age_min = max(0, int((now - dt).total_seconds() // 60))
    if age_min <= max_age_min:
        return f"🟢 {age_min}м назад"
    return f"🟡 устарело ({age_min}м)"


def extract_btc(latest: dict) -> tuple[str, float | None, float | None]:
    btc = latest.get("btc") or latest.get("market") or {}
    if not isinstance(btc, dict):
        return "НЕИЗВЕСТНО", None, None
    regime = btc.get("regime") or btc.get("status") or latest.get("regime") or "НЕИЗВЕСТНО"
    price = btc.get("price") if btc.get("price") is not None else btc.get("btc_price")
    chg = btc.get("change_7d") if btc.get("change_7d") is not None else btc.get("chg_7d")
    return (
        str(regime),
        float(price) if isinstance(price, (int, float)) else None,
        float(chg) if isinstance(chg, (int, float)) else None,
    )


def extract_items(latest: dict) -> list[dict]:
    for key in ("items", "coins", "setups", "data", "results"):
        val = latest.get(key)
        if isinstance(val, list) and val:
            return [x for x in val if isinstance(x, dict)]
    return []


def compute_rar(item: dict, btc_regime: str) -> tuple[float, str, str]:
    base_score = float(item.get("score") or 0.0)
    price = float(item.get("price") or item.get("entry") or 0.0)
    sl = float(item.get("sl") or item.get("stop") or 0.0)
    tp1 = float(item.get("tp1") or 0.0)
    rsi = float(item.get("rsi") or 50.0)
    forecast = str(item.get("forecast") or "").lower()

    risk = price - sl
    reward = tp1 - price
    rr = (reward / risk) if (price > 0 and sl > 0 and tp1 > price and risk > 0) else 0.0

    rr_adj = 8.0 if rr >= 2.2 else (3.0 if rr >= 1.6 else -10.0)
    rsi_adj = 5.0 if 45 <= rsi <= 64 else (-8.0 if rsi > 72 else 0.0)

    regime_upper = btc_regime.upper()
    is_risk_off = "РИСК-ОФФ" in regime_upper or "RISK-OFF" in regime_upper
    regime_adj = -12.0 if is_risk_off else 5.0
    if "риск падения" in forecast:
        regime_adj -= 10.0

    rar = max(0.0, min(100.0, round(base_score * 0.65 + rr_adj + rsi_adj + regime_adj + 18.0, 1)))

    if "риск падения" in forecast and rsi >= 58:
        status = "🔴 РИСК"
    elif rar >= 68 and rr >= 1.8:
        status = "🟢 ТАКТИЧЕСКИЙ" if is_risk_off else "🟢 СИЛЬНЫЙ"
    elif rar >= 48:
        status = "🟡 ОСТОРОЖНО"
    else:
        status = "🔴 СЛАБО"

    return rar, status, f"{rr:.2f}R"


def send_telegram_overview(md_text: str, run_url: str = "") -> None:
    if not SEND_OVERVIEW_TELEGRAM:
        logging.info("SEND_OVERVIEW_TELEGRAM=false — отправка в Telegram пропущена.")
        return
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        logging.error(
            "Telegram не отправлен: token_set=%s, chat_id_set=%s",
            bool(TELEGRAM_TOKEN),
            bool(TELEGRAM_CHAT_ID),
        )
        return

    header = "🧭 <b>Сводная витрина крипто-бота</b>\n"
    suffix = f'\n<a href="{html.escape(run_url)}">Открыть запуск в GitHub Actions</a>' if run_url else ""
    plain = md_text.replace("**", "").replace("### ", "").replace("## ", "")
    safe_body = html.escape(plain)

    limit = 3700
    chunks = [safe_body[i : i + limit] for i in range(0, len(safe_body), limit)] or [""]

    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    chat_ids = [cid.strip() for cid in TELEGRAM_CHAT_ID.split(",") if cid.strip()]

    for cid in chat_ids:
        for idx, chunk in enumerate(chunks):
            text = (
                (header if idx == 0 else "")
                + f"<pre>{chunk}</pre>"
                + (suffix if idx == len(chunks) - 1 else "")
            )
            try:
                resp = requests.post(
                    url,
                    json={
                        "chat_id": cid,
                        "text": text,
                        "parse_mode": "HTML",
                        "disable_web_page_preview": True,
                    },
                    timeout=20,
                )
                if not resp.ok:
                    logging.error("Telegram API %s для %s: %s", resp.status_code, cid, resp.text[:400])
                else:
                    logging.info("Telegram отправлен в %s (часть %d/%d)", cid, idx + 1, len(chunks))
            except requests.RequestException as exc:
                logging.error("Ошибка сети Telegram для %s: %s", cid, exc)


def main() -> None:
    now = datetime.now(timezone.utc)
    now_str = now.strftime("%Y-%m-%d %H:%M UTC")

    latest = load_json(LATEST_JSON)
    scout = load_json(SCOUT_JSON)
    news = load_json(NEWS_JSON)

    latest_dict = latest if isinstance(latest, dict) else {}
    news_dict = news if isinstance(news, dict) else {}

    btc_regime, btc_price, btc_chg = extract_btc(latest_dict)
    latest_ts = latest_dict.get("generated_at")
    news_ts = news_dict.get("generated_at")
    scout_ts = scout.get("generated_at") if isinstance(scout, dict) else None

    raw_items = extract_items(latest_dict)
    enriched = []
    for item in raw_items:
        rar, status, rr_str = compute_rar(item, btc_regime)
        enriched.append({**item, "rar_score": rar, "rar_status": status, "rr": rr_str})
    enriched.sort(key=lambda x: x["rar_score"], reverse=True)

    lines = [
        f"## 🧭 Сводная витрина крипто-бота ({now_str})",
        "",
        f"- **BTC:** {btc_regime}"
        + (f" — `${btc_price:,.2f}`" if btc_price is not None else "")
        + (f" (`{btc_chg:+.1f}%` за 7д)" if btc_chg is not None else ""),
        f"- **Свежесть данных:** latest={freshness_badge(latest_ts, now)} | "
        f"news={freshness_badge(news_ts, now)} | scout={freshness_badge(scout_ts, now)}",
        "",
        "### ⛏️ GPU / PoW-сетапы (RAR-скоринг + R:R)",
        "",
        "| Статус | Монета | RAR | R:R | Покупка | Стоп | TP1 / TP2 | RSI | Прогноз |",
        "| --- | --- | ---: | ---: | ---: | ---: | --- | ---: | --- |",
    ]

    for row in enriched:
        lines.append(
            f"| {row['rar_status']} | **{row.get('symbol', '')}** | {row['rar_score']:.1f} | {row['rr']} "
            f"| {row.get('price', row.get('entry', ''))} | {row.get('sl', row.get('stop', ''))} "
            f"| {row.get('tp1', '')} / {row.get('tp2', '')} | {row.get('rsi', '')} | {row.get('forecast', '')} |"
        )

    scout_items = []
    if isinstance(scout, dict):
        scout_items = scout.get("items") or scout.get("candidates") or []
    elif isinstance(scout, list):
        scout_items = scout

    lines.extend(["", "### 🕵️ Анонсы и разведка (BitExpmcc / scout)", ""])
    if not scout_items:
        lines.append("> ⚠️ Нет данных в `reports/scout_latest.json`.")
    else:
        lines.extend(
            [
                "| Статус | Тикер | Алгоритм | Балл | Примечания / риски |",
                "| --- | --- | --- | ---: | --- |",
            ]
        )
        for s in scout_items[:15]:
            if isinstance(s, dict):
                lines.append(
                    f"| {s.get('status', '—')} | {s.get('symbol', '—')} | {s.get('algorithm', '—')} "
                    f"| {s.get('score', '—')} | {s.get('notes', s.get('reasons', '—'))} |"
                )

    md_text = "\n".join(lines) + "\n"
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    OUT_MD.write_text(md_text, encoding="utf-8")
    OUT_JSON.write_text(
        json.dumps(
            {
                "generated_at": now_str,
                "btc_regime": btc_regime,
                "items": enriched,
                "scout_count": len(scout_items),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as f:
            f.write("\n" + md_text)

    run_url = ""
    if (
        os.environ.get("GITHUB_SERVER_URL")
        and os.environ.get("GITHUB_REPOSITORY")
        and os.environ.get("GITHUB_RUN_ID")
    ):
        run_url = (
            f"{os.environ['GITHUB_SERVER_URL']}/"
            f"{os.environ['GITHUB_REPOSITORY']}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
        )

    send_telegram_overview(md_text, run_url=run_url)


if __name__ == "__main__":
    main()
