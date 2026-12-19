from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPORTS_DIR = Path("reports")
LATEST_JSON = REPORTS_DIR / "latest.json"
SCOUT_JSON = REPORTS_DIR / "scout_latest.json"
NEWS_JSON = REPORTS_DIR / "news_latest.json"
OUT_MD = REPORTS_DIR / "overview.md"
OUT_JSON = REPORTS_DIR / "overview.json"


def parse_utc(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        cleaned = ts.replace(" UTC", "").replace("Z", "+00:00")
        dt = datetime.fromisoformat(cleaned)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def freshness_badge(ts: str | None, now: datetime, max_age_min: int = 180) -> str:
    dt = parse_utc(ts)
    if not dt:
        return "🔴 нет времени"
    age_min = max(0, int((now - dt).total_seconds() // 60))
    if age_min <= max_age_min:
        return f"🟢 {age_min}м назад"
    return f"🟡 устарело ({age_min}м)"


def compute_rar_score(item: dict[str, Any], btc_regime: str) -> tuple[float, str, str]:
    base_score = float(item.get("score", 0.0))
    price = float(item.get("price", 0.0))
    sl = float(item.get("sl", 0.0))
    tp1 = float(item.get("tp1", 0.0))
    rsi = float(item.get("rsi", 50.0))
    forecast = str(item.get("forecast", "")).lower()

    risk = price - sl
    reward = tp1 - price
    rr = (reward / risk) if (price > 0 and sl > 0 and tp1 > price and risk > 0) else 0.0

    # Штраф за плохой R:R и бонус за качественный сетап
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


def load_json(path: Path) -> dict[str, Any] | list[Any] | None:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def main() -> None:
    now = datetime.now(timezone.utc)
    latest = load_json(LATEST_JSON) or {}
    scout = load_json(SCOUT_JSON)
    news = load_json(NEWS_JSON) or {}

    btc = latest.get("btc", {}) if isinstance(latest, dict) else {}
    btc_regime = str(btc.get("regime", "НЕИЗВЕСТНО"))
    btc_price = btc.get("price")
    btc_chg_7d = btc.get("change_7d")

    latest_ts = latest.get("generated_at") if isinstance(latest, dict) else None
    news_ts = news.get("generated_at") if isinstance(news, dict) else None
    scout_ts = scout.get("generated_at") if isinstance(scout, dict) else None

    raw_items = latest.get("items", []) if isinstance(latest, dict) else []
    enriched: list[dict[str, Any]] = []
    for item in raw_items:
        rar, status, rr_str = compute_rar_score(item, btc_regime)
        enriched.append({**item, "rar_score": rar, "rar_status": status, "rr": rr_str})

    enriched.sort(key=lambda x: x["rar_score"], reverse=True)

    lines = [
        f"## 🧭 Сводная витрина крипто-бота ({now.strftime('%Y-%m-%d %H:%M UTC')})",
        "",
        f"- **BTC:** {btc_regime}"
        + (f" — `${btc_price:,.2f}`" if isinstance(btc_price, (int, float)) else "")
        + (f" (`{btc_chg_7d:+.1f}%` за 7д)" if isinstance(btc_chg_7d, (int, float)) else ""),
        f"- **Свежесть данных:** latest={freshness_badge(latest_ts, now)} | news={freshness_badge(news_ts, now)} | scout={freshness_badge(scout_ts, now)}",
        "",
        "### ⛏️ GPU / PoW-сетапы (RAR-скоринг + R:R)",
        "",
        "| Статус | Монета | RAR | R:R | Покупка | Стоп | TP1 / TP2 | RSI | Прогноз |",
        "| --- | --- | ---: | ---: | ---: | ---: | --- | ---: | --- |",
    ]

    for row in enriched:
        lines.append(
            f"| {row['rar_status']} | **{row.get('symbol', '')}** | {row['rar_score']:.1f} | {row['rr']} "
            f"| {row.get('entry_fmt', row.get('price', ''))} | {row.get('sl_fmt', row.get('sl', ''))} "
            f"| {row.get('tp1_fmt', row.get('tp1', ''))} / {row.get('tp2_fmt', row.get('tp2', ''))} "
            f"| {row.get('rsi', '')} | {row.get('forecast', '')} |"
        )

    lines.extend(["", "### 🕵️ Анонсы и разведка (BitExpmcc / scout)", ""])

    scout_items = []
    if isinstance(scout, dict):
        scout_items = scout.get("items") or scout.get("candidates") or []
    elif isinstance(scout, list):
        scout_items = scout

    if not scout_items:
        lines.append("> ⚠️ Нет данных в `reports/scout_latest.json` — проверьте запуск `scout.py` и наличие `data/bitext_announcements.json`.")
    else:
        lines.extend([
            "| Статус | Тикер | Алгоритм | Балл | Примечания / риски |",
            "| --- | --- | --- | ---: | --- |",
        ])
        for s in scout_items[:15]:
            lines.append(
                f"| {s.get('status', '—')} | {s.get('symbol', '—')} | {s.get('algorithm', '—')} "
                f"| {s.get('score', '—')} | {s.get('notes', '—')} |"
            )

    md_text = "\n".join(lines) + "\n"
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    OUT_MD.write_text(md_text, encoding="utf-8")
    OUT_JSON.write_text(
        json.dumps(
            {
                "generated_at": now.strftime("%Y-%m-%d %H:%M UTC"),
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


if __name__ == "__main__":
    main()
