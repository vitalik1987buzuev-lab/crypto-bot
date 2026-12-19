import os
import html
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
import requests

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)

REPORTS_DIR = Path("reports")
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
SEND_OVERVIEW_TELEGRAM = os.environ.get("SEND_OVERVIEW_TELEGRAM", "false").lower() == "true"
REPO_URL = os.environ.get("GITHUB_SERVER_URL", "https://github.com").rstrip("/") + "/" + os.environ.get("GITHUB_REPOSITORY", "")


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


def main() -> None:
    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    REPORTS_DIR.mkdir(exist_ok=True)

    hunter = load_json(REPORTS_DIR / "latest.json")
    scout = load_json(REPORTS_DIR / "scout_latest.json")

    btc_regime = hunter.get("btc_regime") or "НЕТ ДАННЫХ"
    btc_price = float(hunter.get("btc_price") or 0.0)
    btc_ret_7d = float(hunter.get("btc_ret_7d") or 0.0)
    btc_dot = "🟢" if "БЫЧИЙ" in btc_regime else "🔴"

    gpu_items = (hunter.get("items") or hunter.get("top_picks") or hunter.get("leaders") or [])[:8]
    scout_items = (scout.get("items") or [])[:8]
    scout_counts = scout.get("counts") or {}

    overview_payload = {
        "generated_at": now_utc,
        "strategy": "Consolidated Market & GPU Intelligence (0-100)",
        "btc": {"regime": btc_regime, "price": btc_price, "ret_7d": btc_ret_7d},
        "gpu_count": len(gpu_items),
        "scout_counts": scout_counts,
        "gpu_top": gpu_items,
        "scout_top": scout_items,
    }
    (REPORTS_DIR / "overview.json").write_text(
        json.dumps(overview_payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    lines = [
        f"# 🧭 Сводная витрина крипто-бота ({now_utc})",
        f"- **BTC:** {btc_dot} **{btc_regime}** — `${fmt_price(btc_price)}` (`{btc_ret_7d:+.1f}%` за 7д)",
        f"- **Источники разведки:** `total={scout_counts.get('total', len(scout_items))}`, "
        f"`🟢={scout_counts.get('strong', 0)}`, `🟡={scout_counts.get('watch', 0)}`, `🔴={scout_counts.get('risk', 0)}`",
        "",
        "## ⛏️ GPU / PoW-сетапы (из `latest.json`)",
        "| Цвет | Монета | Балл | Покупка | Стоп | TP1 / TP2 | RSI | Прогноз |",
        "|---|---|---:|---:|---:|---:|---:|---|",
    ]
    if gpu_items:
        for r in gpu_items:
            buy = float(r.get("buy_price") or r.get("price") or 0)
            stop = float(r.get("stop") or r.get("sl") or 0)
            tp1 = float(r.get("sell_tp1") or 0)
            tp2 = float(r.get("sell_tp2") or 0)
            lines.append(
                f"| {r.get('color_emoji', '⚪')} {r.get('color_label', '—')} | "
                f"**{r.get('symbol', '?')}** | {r.get('score', '—')} | "
                f"${fmt_price(buy)} | ${fmt_price(stop)} | ${fmt_price(tp1)} / ${fmt_price(tp2)} | "
                f"{r.get('rsi_1d', '—')} | {r.get('forecast') or r.get('rocket_text') or '—'} |"
            )
    else:
        lines.append("| ⚪ — | *Нет данных `reports/latest.json`* | — | — | — | — | — | — |")

    lines += [
        "",
        "## 🕵️‍♂️ Анонсы и разведка (из `scout_latest.json`)",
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

    md = "\n".join(lines) + "\n"
    (REPORTS_DIR / "overview.md").write_text(md, encoding="utf-8")

    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as f:
            f.write(md)

    if SEND_OVERVIEW_TELEGRAM and TELEGRAM_TOKEN and TELEGRAM_CHAT_ID:
        top_gpu_txt = ", ".join(f"{x.get('symbol')} ({x.get('score')})" for x in gpu_items[:5]) or "нет"
        top_scout_txt = ", ".join(f"{x.get('symbol')} ({x.get('score')})" for x in scout_items[:5]) or "нет"
        msg = (
            f"🧭 <b>СВОДКА ВИТРИНЫ</b> ({html.escape(now_utc)})\n"
            f"{btc_dot} BTC: <b>${fmt_price(btc_price)}</b> ({html.escape(btc_regime)})\n"
            f"⛏️ GPU топ: <code>{html.escape(top_gpu_txt)}</code>\n"
            f"🕵️‍♂️ Анонсы топ: <code>{html.escape(top_scout_txt)}</code>\n"
            f"📄 Отчёт: {html.escape(REPO_URL.rstrip('/'))}/blob/main/reports/overview.md"
        )
        for cid in [c.strip() for c in TELEGRAM_CHAT_ID.split(",") if c.strip()]:
            try:
                resp = requests.post(
                    f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
                    json={"chat_id": cid, "text": msg, "parse_mode": "HTML", "disable_web_page_preview": True},
                    timeout=15,
                )
                if not resp.ok:
                    logging.error(f"Telegram {resp.status_code}: {resp.text}")
            except requests.RequestException as e:
                logging.error(f"Telegram error: {e}")


if __name__ == "__main__":
    main()
