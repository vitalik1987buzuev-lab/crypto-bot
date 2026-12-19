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
    ts_raw = (
        latest.get("generated_at")
        or latest.get("updated_at")
        or btc.get("updated_at")
        or latest.get("timestamp")
    )
    ts = ts_raw if isinstance(ts_raw, str) else None
    return str(regime), price, chg, ts


def extract_items(latest: dict[str, Any]) -> list[dict[str, Any]]:
    for key in ("items", "top_picks", "leaders", "coins", "setups", "candidates", "data", "results"):
        val = latest.get(key)
        if isinstance(val, list) and val:
            return [x for x in val if isinstance(x, dict)]
    return []


def compute_rar_setup(item: dict[str, Any], btc_regime: str) -> dict[str, Any]:
    symbol = str(item.get("symbol") or item.get("ticker") or item.get("coin") or "?").upper()
    base_score = to_float(item.get("score") or item.get("rating")) or 0.0
    price = to_float(item.get("buy_price") or item.get("price") or item.get("entry") or item.get("buy"))
    sl = to_float(item.get("stop") or item.get("sl") or item.get("stop_loss"))
    tp1 = to_float(item.get("sell_tp1") or item.get("tp1") or item.get("target1"))
    tp2 = to_float(item.get("sell_tp2") or item.get("tp2") or item.get("target2"))
    rsi = to_float(item.get("rsi_1d") if item.get("rsi_1d") is not None else item.get("rsi"))
    forecast = str(
        item.get("forecast")
        or item.get("rocket_text")
        or item.get("outlook")
        or item.get("trend")
        or "—"
    )

    levels_ok = (
        price is not None
        and sl is not None
        and tp1 is not None
        and sl < price < tp1
        and (tp2 is None or tp2 >= tp1)
    )

    if levels_ok and (price - sl) > 0:
        rr = (tp1 - price) / (price - sl)
        rr_str = f"{rr:.2f}R"
    else:
        rr = 0.0
        rr_str = "—"

    rr_adj = 8.0 if rr >= 2.2 else (3.0 if rr >= 1.6 else (-12.0 if not levels_ok else -6.0))
    if rsi is None:
        rsi_adj = 0.0
    elif 45 <= rsi <= 64:
        rsi_adj = 5.0
    elif rsi > 72:
        rsi_adj = -8.0
    else:
        rsi_adj = 0.0

    regime_upper = btc_regime.upper()
    is_risk_off = "РИСК-ОФФ" in regime_upper or "RISK-OFF" in regime_upper
    regime_adj = -12.0 if is_risk_off else 5.0

    forecast_l = forecast.lower()
    if "риск падения" in forecast_l or "bear" in forecast_l or "down" in forecast_l:
        regime_adj -= 10.0

    rar = max(0.0, min(100.0, round(base_score * 0.65 + rr_adj + rsi_adj + regime_adj + 18.0, 1)))

    if not levels_ok:
        status = "⚪ УРОВНИ"
    elif ("риск падения" in forecast_l or "bear" in forecast_l) and (rsi or 0) >= 58:
        status = "🔴 РИСК"
    elif rar >= 68 and rr >= 1.8:
        status = "🟢 ТАКТИЧЕСКИЙ" if is_risk_off else "🟢 СИЛЬНЫЙ"
    elif rar >= 48:
        status = "🟡 ОСТОРОЖНО"
    else:
        status = "🔴 СЛАБО"

    return {
        "symbol": symbol,
        "rar_score": rar,
        "rar_status": status,
        "rr": rr_str,
        "price": price,
        "sl": sl,
        "tp1": tp1,
        "tp2": tp2,
        "rsi": round(rsi, 1) if rsi is not None else None,
        "forecast": forecast,
        "levels_ok": levels_ok,
    }


def extract_scout_items(scout: Any) -> tuple[list[dict[str, Any]], str | None]:
    if isinstance(scout, dict):
        items = scout.get("items") or scout.get("candidates") or scout.get("coins") or []
        ts = scout.get("generated_at") or scout.get("updated_at") or scout.get("timestamp")
        return ([x for x in items if isinstance(x, dict)], ts if isinstance(ts, str) else None)
    if isinstance(scout, list):
        return ([x for x in scout if isinstance(x, dict)], None)
    return [], None


def post_telegram(token: str, chat_id: str, text: str) -> None:
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = json.dumps(
        {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            logging.info("Telegram отправлен в %s (HTTP %s): %s", chat_id, resp.status, body[:120])
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        logging.error("Telegram HTTP %s для %s: %s", exc.code, chat_id, err_body[:400])
    except Exception as exc:
        logging.error("Ошибка отправки Telegram для %s: %s", chat_id, exc)


def send_telegram_cards(
    now_str: str,
    btc_regime: str,
    btc_price: float | None,
    btc_chg: float | None,
    fresh_line: str,
    rows: list[dict[str, Any]],
    scout_items: list[dict[str, Any]],
    run_url: str,
) -> None:
    if not SEND_OVERVIEW_TELEGRAM:
        logging.info("SEND_OVERVIEW_TELEGRAM выключен.")
        return
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        logging.error(
            "Telegram не отправлен: token=%s, chat_id=%s",
            bool(TELEGRAM_TOKEN),
            bool(TELEGRAM_CHAT_ID),
        )
        return

    btc_str = f"<b>BTC:</b> {html.escape(btc_regime)}"
    if btc_price is not None:
        btc_str += f" ({fmt_price(btc_price)}"
        if btc_chg is not None:
            btc_str += f", {btc_chg:+.1f}% 7д"
        btc_str += ")"

    lines = [
        f"🧭 <b>Сводка крипто-бота</b> · <code>{html.escape(now_str)}</code>",
        btc_str,
        f"🕒 {html.escape(fresh_line)}",
        "",
    ]

    if not rows:
        lines.append("⚠️ <b>Сетапы не найдены:</b> проверьте <code>reports/latest.json</code>.")
    else:
        lines.append("⛏️ <b>GPU / PoW-сетапы (RAR + R:R):</b>")
        for r in rows[:8]:
            tp_part = fmt_price(r["tp1"])
            if r["tp2"] is not None:
                tp_part += f" / {fmt_price(r['tp2'])}"
            rsi_part = f"{r['rsi']}" if r["rsi"] is not None else "—"
            lines.append(
                f"• {html.escape(r['rar_status'])} <b>{html.escape(r['symbol'])}</b> "
                f"| RAR <b>{r['rar_score']:.1f}</b> | {html.escape(r['rr'])}\n"
                f"  Вход {fmt_price(r['price'])} · Стоп {fmt_price(r['sl'])} · TP {tp_part} · RSI {rsi_part}"
            )

    lines.append("")
    if not scout_items:
        lines.append("🕵️ <b>Разведка (scout):</b> данных пока нет (<code>reports/scout_latest.json</code> пуст).")
    else:
        top_scout = ", ".join(
            html.escape(str(s.get("symbol") or s.get("ticker") or "?")) for s in scout_items[:6]
        )
        lines.append(f"🕵️ <b>Разведка (scout):</b> {len(scout_items)} шт. ({top_scout})")

    if run_url:
        lines.append(f'\n<a href="{html.escape(run_url)}">Открыть запуск в GitHub Actions</a>')

    message = "\n".join(lines)
    if len(message) > 3950:
        message = message[:3900] + "\n… <i>обрезано</i>"

    for cid in [c.strip() for c in TELEGRAM_CHAT_ID.split(",") if c.strip()]:
        post_telegram(TELEGRAM_TOKEN, cid, message)


def main() -> None:
    now = datetime.now(timezone.utc)
    now_str = now.strftime("%Y-%m-%d %H:%M UTC")

    latest = load_json(LATEST_JSON)
    scout = load_json(SCOUT_JSON)
    news = load_json(NEWS_JSON)

    latest_dict = latest if isinstance(latest, dict) else {}
    news_dict = news if isinstance(news, dict) else {}

    btc_regime, btc_price, btc_chg, latest_ts = extract_btc(latest_dict)
    news_ts = news_dict.get("generated_at") or news_dict.get("updated_at")
    scout_items, scout_ts = extract_scout_items(scout)

    raw_items = extract_items(latest_dict)
    rows = [compute_rar_setup(item, btc_regime) for item in raw_items]
    rows.sort(key=lambda x: x["rar_score"], reverse=True)

    fresh_line = (
        f"latest={freshness_badge(latest_ts, now)} | "
        f"news={freshness_badge(news_ts, now)} | "
        f"scout={freshness_badge(scout_ts, now)}"
    )

    btc_md = f"**BTC:** {btc_regime}"
    if btc_price is not None:
        btc_md += f" — {fmt_price(btc_price)}"
        if btc_chg is not None:
            btc_md += f" (`{btc_chg:+.1f}%` за 7д)"

    md_lines = [
        f"## 🧭 Сводная витрина крипто-бота ({now_str})",
        "",
        f"- {btc_md}",
        f"- **Свежесть данных:** {fresh_line}",
        "",
        "### ⛏️ GPU / PoW-сетапы (RAR-скоринг + R:R)",
        "",
        "| Статус | Монета | RAR | R:R | Покупка | Стоп | TP1 / TP2 | RSI | Прогноз |",
        "| --- | --- | ---: | ---: | ---: | ---: | --- | ---: | --- |",
    ]

    for r in rows:
        tp1_str = fmt_price(r["tp1"])
        tp_md = f"{tp1_str} / {fmt_price(r['tp2'])}" if r["tp2"] is not None else tp1_str
        rsi_md = f"{r['rsi']}" if r["rsi"] is not None else "—"
        md_lines.append(
            f"| {r['rar_status']} | **{r['symbol']}** | {r['rar_score']:.1f} | {r['rr']} "
            f"| {fmt_price(r['price'])} | {fmt_price(r['sl'])} | {tp_md} | {rsi_md} | {r['forecast']} |"
        )

    md_lines.extend(["", "### 🕵️ Анонсы и разведка (BitExpmcc / scout)", ""])
    if not scout_items:
        md_lines.append("> ⚠️ Нет данных в `reports/scout_latest.json`.")
    else:
        md_lines.extend(
            [
                "| Статус | Тикер | Алгоритм | Балл | Примечания / риски |",
                "| --- | --- | --- | ---: | --- |",
            ]
        )
        for s in scout_items[:15]:
            md_lines.append(
                f"| {s.get('status', '—')} | {s.get('symbol', s.get('ticker', '—'))} "
                f"| {s.get('algorithm', '—')} | {s.get('score', '—')} "
                f"| {s.get('notes', s.get('detail', s.get('reasons', '—')))} |"
            )

    md_text = "\n".join(md_lines) + "\n"
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    OUT_MD.write_text(md_text, encoding="utf-8")
    OUT_JSON.write_text(
        json.dumps(
            {
                "generated_at": now_str,
                "btc_regime": btc_regime,
                "btc_price": btc_price,
                "btc_change_7d": btc_chg,
                "items": rows,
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

    send_telegram_cards(
        now_str=now_str,
        btc_regime=btc_regime,
        btc_price=btc_price,
        btc_chg=btc_chg,
        fresh_line=fresh_line,
        rows=rows,
        scout_items=scout_items,
        run_url=run_url,
    )


if __name__ == "__main__":
    main()
