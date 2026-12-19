import os
import html
import json
import logging
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)

REPORTS_DIR = Path("reports")
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
SEND_OVERVIEW_TELEGRAM = os.environ.get("SEND_OVERVIEW_TELEGRAM", "false").lower() == "true"
REPO_URL = (
    os.environ.get("GITHUB_SERVER_URL", "https://github.com").rstrip("/")
    + "/"
    + os.environ.get("GITHUB_REPOSITORY", "")
)


def load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception as e:
        logging.warning(f"Не удалось прочитать {path}: {e}")
        return {}


def fmt_price(v: float) -> str:
    if v <= 0:
        return "—"
    if v < 0.0001:
        return f"{v:.8f}"
    if v < 0.01:
        return f"{v:.6f}"
    if v < 1:
        return f"{v:.4f}"
    return f"{v:,.2f}"


def sanitize_color(color_emoji: str, color_label: str, btc_bull: bool) -> tuple[str, str]:
    label = (color_label or "—").upper()
    if not btc_bull and label in ("ЗЕЛЁНАЯ", "GREEN"):
        return "🟡", "ОСТОРОЖНО"
    return color_emoji or "⚪", color_label or "—"


def post_telegram(chat_id: str, text: str) -> None:
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    body = json.dumps(
        {
            "chat_id": chat_id,
            "text": text[:3900],
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            if resp.status >= 400:
                logging.error(f"Telegram HTTP {resp.status} для {chat_id}")
    except urllib.error.URLError as e:
        logging.error(f"Ошибка Telegram для {chat_id}: {e}")


def main() -> None:
    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    REPORTS_DIR.mkdir(exist_ok=True)

    hunter = load_json(REPORTS_DIR / "latest.json")
    scout = load_json(REPORTS_DIR / "scout_latest.json")
    news = load_json(REPORTS_DIR / "news_latest.json")

    btc_regime = hunter.get("btc_regime") or "НЕТ ДАННЫХ"
    btc_price = float(hunter.get("btc_price") or 0.0)
    btc_ret_7d = float(hunter.get("btc_ret_7d") or 0.0)
    btc_bull = "БЫЧИЙ" in btc_regime.upper()
    btc_dot = "🟢" if btc_bull else "🔴"

    raw_gpu = hunter.get("items") or hunter.get("top_picks") or hunter.get("leaders") or []
    gpu_items = []
    for r in raw_gpu[:8]:
        buy = float(r.get("buy_price") or r.get("price") or 0.0)
        stop = float(r.get("stop") or r.get("sl") or 0.0)
        if buy > 0 and stop >= buy:
            stop = buy * 0.92
        tp1 = float(r.get("sell_tp1") or 0.0)
        tp2 = float(r.get("sell_tp2") or 0.0)
        c_emoji, c_label = sanitize_color(r.get("color_emoji", ""), r.get("color_label", ""), btc_bull)
        gpu_items.append({
            **r,
            "buy_price": buy,
            "stop": stop,
            "sell_tp1": tp1,
            "sell_tp2": tp2,
            "color_emoji": c_emoji,
            "color_label": c_label,
        })

    scout_items = (scout.get("items") or [])[:8]
    scout_counts = scout.get("counts") or {}
    news_items = (news.get("items") or news.get("headlines") or [])[:5]

    priority_gpu = [x.get("symbol", "?") for x in gpu_items if x.get("color_label") in ("ЗЕЛЁНАЯ", "ОСТОРОЖНО")][:3]
    priority_ann = [x.get("symbol", "?") for x in scout_items if str(x.get("status", "")).startswith(("🟢", "🟡"))][:3]

    sources_updated = {
        "latest_json": hunter.get("generated_at") or "отсутствует",
        "scout_latest_json": scout.get("generated_at") or "отсутствует",
        "news_latest_json": news.get("generated_at") or "отсутствует",
    }

    overview_payload = {
        "generated_at": now_utc,
        "strategy": "Best-of-Both GPU & ANN Ranking",
        "btc": {"regime": btc_regime, "price": btc_price, "ret_7d": btc_ret_7d, "bull": btc_bull},
        "sources_updated": sources_updated,
        "priority": {"gpu": priority_gpu, "announcements": priority_ann},
        "scout_counts": scout_counts,
        "gpu_top": gpu_items,
        "scout_top": scout_items,
        "news_top": news_items,
    }
    (REPORTS_DIR / "overview.json").write_text(
        json.dumps(overview_payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    lines = [
        f"# 🧭 Сводная витрина крипто-бота ({now_utc})",
        f"- **BTC:** {btc_dot} **{btc_regime}** — `${fmt_price(btc_price)}` (`{btc_ret_7d:+.1f}%` за 7д)",
        f"- **Приоритет GPU:** `{', '.join(priority_gpu) or 'нет'}` | **Приоритет анонсов:** `{', '.join(priority_ann) or 'нет'}`",
        (
            f"- **Свежесть отчётов:** `latest={sources_updated['latest_json']}` | "
            f"`scout={sources_updated['scout_latest_json']}` | "
            f"`news={sources_updated['news_latest_json']}`"
        ),
        (
            f"- **Разведка (scout):** всего `{scout_counts.get('total', len(scout_items))}`, "
            f"🟢 `{scout_counts.get('strong', 0)}`, 🟡 `{scout_counts.get('watch', 0)}`, "
            f"🔴 `{scout_counts.get('risk', 0)}`, дублей репо `{scout_counts.get('repo_dupes', 0)}`"
        ),
        "",
        "## ⛏️ GPU / PoW-сетапы (с проверкой режима BTC и стопа)",
        "| Статус | Монета | Балл | Покупка | Стоп | TP1 / TP2 | RSI | Прогноз |",
        "|---|---|---:|---:|---:|---:|---:|---|",
    ]
    if gpu_items:
        for r in gpu_items:
            lines.append(
                f"| {r['color_emoji']} {r['color_label']} | **{r.get('symbol', '?')}** | "
                f"{r.get('score', '—')} | ${fmt_price(r['buy_price'])} | ${fmt_price(r['stop'])} | "
                f"${fmt_price(r['sell_tp1'])} / ${fmt_price(r['sell_tp2'])} | "
                f"{r.get('rsi_1d', '—')} | {r.get('forecast') or r.get('rocket_text') or '—'} |"
            )
    else:
        lines.append("| ⚪ — | *Нет данных `reports/latest.json`* | — | — | — | — | — | — |")

    lines += [
        "",
        "## 🕵️‍♂️ Анонсы и разведка (BitExpmcc / scout)",
        "| Статус | Тикер | Алгоритм | Балл | Примечания / риски |",
        "|---|---|---|---:|---|",
    ]
    if scout_items:
        for s in scout_items:
            lines.append(
                f"| {s.get('status', '—')} | **{s.get('symbol', '?')}** | "
                f"`{s.get('algorithm', '—')}` | {s.get('score', '—')} | {s.get('detail') or s.get('reasons') or '—'} |"
            )
    else:
        lines.append("| ⚪ — | *Нет данных `reports/scout_latest.json`* | — | — | — |")

    if news_items:
        lines += ["", "## 📰 Главные новости"]
        for n in news_items:
            title = n.get("title") or n.get("headline") or str(n)
            lines.append(f"- {title}")

    md = "\n".join(lines) + "\n"
    (REPORTS_DIR / "overview.md").write_text(md, encoding="utf-8")

    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as f:
            f.write(md)

    if SEND_OVERVIEW_TELEGRAM and TELEGRAM_TOKEN and TELEGRAM_CHAT_ID:
        msg = (
            f"🧭 <b>СВОДКА ВИТРИНЫ</b> ({html.escape(now_utc)})\n"
            f"{btc_dot} BTC: <b>${fmt_price(btc_price)}</b> ({html.escape(btc_regime)})\n"
            f"⛏️ GPU: <code>{html.escape(', '.join(priority_gpu) or 'нет')}</code>\n"
            f"🕵️‍♂️ Анонсы: <code>{html.escape(', '.join(priority_ann) or 'нет')}</code>\n"
            f"📄 {html.escape(REPO_URL.rstrip('/'))}/blob/main/reports/overview.md"
        )
        for cid in [c.strip() for c in TELEGRAM_CHAT_ID.split(",") if c.strip()]:
            post_telegram(cid, msg)


if __name__ == "__main__":
    main()
