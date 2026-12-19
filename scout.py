import os
import html
import json
import time
import logging
from datetime import datetime, timezone
from pathlib import Path
import requests

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)

CMC_API_KEY = os.environ.get("CMC_API_KEY", "").strip()
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
SEND_EMPTY_TELEGRAM = os.environ.get("SEND_EMPTY_TELEGRAM", "false").lower() == "true"

MIN_PRICE_USD = float(os.environ.get("MIN_PRICE_USD", "0.000001"))
MIN_LIQUIDITY_USD = float(os.environ.get("MIN_LIQUIDITY_USD", "1000"))
MAX_DEX_CHECKS = int(os.environ.get("MAX_DEX_CHECKS", "25"))
MAX_RESULTS = int(os.environ.get("MAX_RESULTS", "12"))
REQUEST_TIMEOUT = 15

NON_MINING_ALGOS = {"", "N/A", "None", "PoS", "POS", "Token", "Pool", "Unknown"}

KNOWN_MINING_COINS = {
    "BTC": ("Bitcoin", "SHA-256"),
    "LTC": ("Litecoin", "Scrypt"),
    "DOGE": ("Dogecoin", "Scrypt"),
    "ETC": ("Ethereum Classic", "Etchash"),
    "XMR": ("Monero", "RandomX"),
    "KAS": ("Kaspa", "kHeavyHash"),
    "RVN": ("Ravencoin", "KawPow"),
    "CFX": ("Conflux", "Octopus"),
    "FLUX": ("Flux", "ZelHash"),
    "ERG": ("Ergo", "Autolykos2"),
    "ALPH": ("Alephium", "Blake3"),
    "CKB": ("Nervos", "Eaglesong"),
    "ZEC": ("Zcash", "Equihash"),
    "DASH": ("Dash", "X11"),
    "FIRO": ("Firo", "FiroPow"),
    "NEOX": ("Neoxa", "KawPow"),
    "DNX": ("Dynex", "DynexSolve"),
    "IRON": ("Iron Fish", "FishHash"),
}

session = requests.Session()
session.headers.update({"User-Agent": "Agent007-CryptoScout/6.0"})


def request_json(url: str, *, params: dict | None = None, headers: dict | None = None, retries: int = 2):
    for attempt in range(retries + 1):
        try:
            resp = session.get(url, params=params, headers=headers, timeout=REQUEST_TIMEOUT)
            if resp.status_code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(1.5 * (attempt + 1))
                continue
            resp.raise_for_status()
            return resp.json()
        except requests.RequestException as e:
            if attempt == retries:
                raise
            time.sleep(1.0 * (attempt + 1))
    return None


def format_price(price: float) -> str:
    if price >= 1:
        return f"${price:,.2f}"
    if price >= 0.0001:
        return f"${price:.6f}"
    if price > 0:
        return f"${price:.8f}"
    return "—"


def load_seen(path: Path) -> set[str]:
    if not path.exists():
        return set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return set(data if isinstance(data, list) else [])
    except Exception:
        return set()


def save_seen(path: Path, seen: set[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(sorted(seen)[-2000:], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def fetch_minerstat() -> dict[str, dict]:
    catalog = {}
    try:
        items = request_json("https://api.minerstat.com/v2/coins")
        if not isinstance(items, list):
            return catalog
        for row in items:
            sym = (row.get("coin") or "").upper().strip()
            algo = (row.get("algorithm") or "").strip()
            if not sym or algo in NON_MINING_ALGOS:
                continue
            price = float(row.get("price") or 0.0)
            if price < MIN_PRICE_USD:
                continue
            catalog[sym] = {
                "symbol": sym,
                "name": row.get("name") or sym,
                "algorithm": algo,
                "price": price,
                "volume_24h": float(row.get("volume") or 0.0),
                "mcap": 0.0,
                "date_added": "",
                "source": "minerstat",
            }
    except requests.RequestException as e:
        logging.warning(f"minerstat недоступен: {e}")
    return catalog


def fetch_coingecko_pow() -> dict[str, dict]:
    catalog = {}
    try:
        items = request_json(
            "https://api.coingecko.com/api/v3/coins/markets",
            params={
                "vs_currency": "usd",
                "category": "proof-of-work",
                "order": "market_cap_desc",
                "per_page": 100,
                "page": 1,
                "sparkline": "false",
            },
        )
        if not isinstance(items, list):
            return catalog
        for row in items:
            sym = (row.get("symbol") or "").upper().strip()
            price = float(row.get("current_price") or 0.0)
            if not sym or price < MIN_PRICE_USD:
                continue
            _, algo = KNOWN_MINING_COINS.get(sym, (row.get("name") or sym, "PoW"))
            catalog[sym] = {
                "symbol": sym,
                "name": row.get("name") or sym,
                "algorithm": algo,
                "price": price,
                "volume_24h": float(row.get("total_volume") or 0.0),
                "mcap": float(row.get("market_cap") or 0.0),
                "date_added": "",
                "source": "coingecko",
            }
    except requests.RequestException as e:
        logging.warning(f"coingecko недоступен: {e}")
    return catalog


def fetch_cmc() -> dict[str, dict]:
    result = {}
    if not CMC_API_KEY:
        logging.info("cmc: ключ CMC_API_KEY не задан")
        return result
    try:
        payload = request_json(
            "https://pro-api.coinmarketcap.com/v1/cryptocurrency/listings/latest",
            headers={"X-CMC_PRO_API_KEY": CMC_API_KEY},
            params={"start": "1", "limit": "500", "convert": "USD", "sort": "date_added", "sort_dir": "desc"},
        )
        for coin in (payload or {}).get("data", []):
            sym = (coin.get("symbol") or "").upper().strip()
            q = (coin.get("quote") or {}).get("USD") or {}
            price = float(q.get("price") or 0.0)
            if not sym or price < MIN_PRICE_USD:
                continue
            result[sym] = {
                "symbol": sym,
                "name": coin.get("name") or sym,
                "algorithm": "PoW/CMC",
                "price": price,
                "volume_24h": float(q.get("volume_24h") or 0.0),
                "mcap": float(q.get("market_cap") or 0.0),
                "date_added": coin.get("date_added") or "",
                "source": "cmc",
            }
    except requests.RequestException as e:
        logging.warning(f"cmc недоступен: {e}")
    return result


def check_dex(symbol: str) -> tuple[dict, bool]:
    try:
        payload = request_json("https://api.dexpaprika.com/search", params={"query": symbol}, retries=1)
        tokens = (payload or {}).get("tokens", [])
        matches = [
            t for t in tokens
            if (t.get("symbol") or "").upper() == symbol.upper()
            and float(t.get("liquidity_usd") or 0.0) >= MIN_LIQUIDITY_USD
        ]
        if matches:
            best = max(matches, key=lambda x: float(x.get("liquidity_usd") or 0.0))
            return (
                {
                    "network": best.get("network") or "DEX",
                    "liquidity": float(best.get("liquidity_usd") or 0.0),
                    "price": float(best.get("price_usd") or 0.0),
                },
                True,
            )
    except requests.RequestException:
        pass
    return {"network": "—", "liquidity": 0.0, "price": 0.0}, False


def score_item(item: dict, is_new: bool) -> dict:
    score = 0.0
    reasons = []
    vol = item["volume_24h"]
    mcap = item["mcap"]
    turnover = (vol / mcap) if mcap > 0 else 0.0

    if is_new:
        score += 25
        reasons.append("новая цель")
    if item["date_added"]:
        score += 10
        reasons.append("свежий листинг")
    if item["price"] >= MIN_PRICE_USD:
        score += 15
        reasons.append("есть цена")
    if item["liquidity"] >= MIN_LIQUIDITY_USD:
        score += 30 if item["liquidity"] >= 50_000 else 20
        reasons.append(f"DEX ${item['liquidity']:,.0f}")
    if turnover >= 0.15 or vol >= 100_000:
        score += 20 if turnover >= 0.30 else 12
        reasons.append("оборот")

    score_val = round(min(100.0, score), 1)
    if score_val >= 70:
        status = "🟢 СИЛЬНАЯ ЦЕЛЬ"
    elif score_val >= 45:
        status = "🟡 НАБЛЮДЕНИЕ"
    else:
        status = "🔴 РИСК"

    return {
        **item,
        "turnover": round(turnover, 2),
        "score": score_val,
        "status": status,
        "reasons": ", ".join(reasons) or "базовый фон",
    }


def write_reports(now_str: str, counts: dict, items: list[dict], note: str = "") -> None:
    out_dir = Path("reports")
    out_dir.mkdir(exist_ok=True)

    payload = {
        "generated_at": now_str,
        "strategy": "Mining Radar & Liquidity Score (0-100)",
        "counts": counts,
        "note": note,
        "items": items,
    }
    (out_dir / "scout_latest.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    lines = [
        f"# 🕵️‍♂️ Агент 007 — разведка майнинга ({now_str})",
        "- **Стратегия:** `Mining Radar & Liquidity Score (0–100)`",
        "",
        "| Источник | Найдено / проверено |",
        "|---|---:|",
        f"| `minerstat` | {counts['minerstat']} |",
        f"| `coingecko` | {counts['coingecko']} |",
        f"| `cmc` | {counts['cmc']} |",
        f"| `dex_checked` | {counts['dex_checked']} |",
        f"| `dex_matched` | {counts['dex_matched']} |",
        f"| `final` | {counts['final']} |",
        "",
    ]
    if note:
        lines += [f"> {note}", ""]

    lines += [
        "| Статус | Тикер | Алгоритм | Цена | Объём 24ч | Ликвидность DEX | Оборот | Балл | Сигналы |",
        "|---|---|---|---:|---:|---:|---:|---:|---|",
    ]
    for c in items:
        badge = "🆕 " if c["is_new"] else ""
        lines.append(
            f"| {c['status']} | {badge}**{c['symbol']}** | `{c['algorithm']}` | "
            f"{format_price(c['price'])} | ${c['volume_24h']:,.0f} | ${c['liquidity']:,.0f} ({c['network']}) | "
            f"{c['turnover']:.2f} | {c['score']:.0f} | {c['reasons']} |"
        )

    md = "\n".join(lines) + "\n"
    (out_dir / "scout_latest.md").write_text(md, encoding="utf-8")

    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as f:
            f.write(md)


def send_msg(text: str) -> None:
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        logging.warning("Не заданы TELEGRAM_TOKEN или TELEGRAM_CHAT_ID.")
        return

    chat_ids = [cid.strip() for cid in TELEGRAM_CHAT_ID.split(",") if cid.strip()]
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    for cid in chat_ids:
        try:
            resp = session.post(
                url,
                json={
                    "chat_id": cid,
                    "text": text[:3900],
                    "parse_mode": "HTML",
                    "disable_web_page_preview": True,
                },
                timeout=REQUEST_TIMEOUT,
            )
            if not resp.ok:
                logging.error(f"Telegram API {resp.status_code} для {cid}: {resp.text}")
                continue
            logging.info(f"Отправлено в Telegram ({cid})")
        except requests.RequestException as e:
            logging.error(f"Ошибка Telegram ({cid}): {e}")


def main() -> None:
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    seen_path = Path("reports/scout_seen.json")
    seen = load_seen(seen_path)

    miner = fetch_minerstat()
    cg = fetch_coingecko_pow()
    cmc = fetch_cmc()

    # Независимое объединение: сохраняем алгоритм PoW, если монета есть в minerstat/coingecko,
    # но не теряем свежие монеты из CMC при сбое первых двух источников.
    merged_map: dict[str, dict] = {}
    for src in (cmc, cg, miner):
        for sym, info in src.items():
            if sym not in merged_map:
                merged_map[sym] = dict(info)
            else:
                prev = merged_map[sym]
                algo = info["algorithm"] if info.get("source") == "minerstat" else prev["algorithm"]
                merged_map[sym] = {
                    **prev,
                    "algorithm": algo,
                    "price": info["price"] or prev["price"],
                    "volume_24h": info["volume_24h"] or prev["volume_24h"],
                    "mcap": info["mcap"] or prev["mcap"],
                    "date_added": info["date_added"] or prev["date_added"],
                }

    # Гарантированный резерв, если все внешние каталоги вернули 0 (например, 429 на раннере)
    used_fallback_catalog = False
    if not merged_map:
        used_fallback_catalog = True
        for sym, (name, algo) in KNOWN_MINING_COINS.items():
            merged_map[sym] = {
                "symbol": sym,
                "name": name,
                "algorithm": algo,
                "price": 0.0,
                "volume_24h": 0.0,
                "mcap": 0.0,
                "date_added": "",
                "source": "fallback",
            }

    candidates = [
        {**item, "is_new": sym not in seen}
        for sym, item in merged_map.items()
    ]
    candidates.sort(key=lambda x: (x["is_new"], bool(x["date_added"]), x["volume_24h"]), reverse=True)
    shortlist = candidates[:MAX_DEX_CHECKS]

    dex_matched = 0
    evaluated = []
    for item in shortlist:
        dex, matched = check_dex(item["symbol"])
        if matched:
            dex_matched += 1
        price = item["price"] if item["price"] > 0 else dex["price"]
        if not used_fallback_catalog and price < MIN_PRICE_USD:
            continue
        evaluated.append(score_item({
            **item,
            "price": price,
            "network": dex["network"],
            "liquidity": dex["liquidity"],
        }, item["is_new"]))
        time.sleep(0.05)

    evaluated.sort(key=lambda x: (x["score"], x["is_new"], x["liquidity"]), reverse=True)
    final_items = evaluated[:MAX_RESULTS]

    counts = {
        "minerstat": len(miner),
        "coingecko": len(cg),
        "cmc": len(cmc),
        "dex_checked": len(shortlist),
        "dex_matched": dex_matched,
        "final": len(final_items),
    }
    logging.info(
        "Счётчики: minerstat=%d, coingecko=%d, cmc=%d, dex_checked=%d, dex_matched=%d, final=%d",
        counts["minerstat"], counts["coingecko"], counts["cmc"],
        counts["dex_checked"], counts["dex_matched"], counts["final"],
    )

    note = (
        "Внешние каталоги вернули 0 монет (возможен лимит API) — показан резервный список PoW-целей."
        if used_fallback_catalog else ""
    )
    write_reports(now_str, counts, final_items, note=note)

    diag = (
        f"MS={counts['minerstat']} | CG={counts['coingecko']} | "
        f"CMC={counts['cmc']} | DEX={counts['dex_matched']}/{counts['dex_checked']}"
    )

    if final_items and not used_fallback_catalog:
        blocks = []
        for c in final_items:
            badge = "🆕 " if c["is_new"] else ""
            blocks.append(
                f"{c['status']} {badge}<b>{html.escape(c['symbol'])}</b> ({format_price(c['price'])})\n"
                f"   ⛏️ <code>{html.escape(c['algorithm'])}</code> | Балл: <b>{c['score']:.0f}</b>/100\n"
                f"   📊 24ч: ${c['volume_24h']:,.0f} | 💧 DEX: ${c['liquidity']:,.0f} ({html.escape(c['network'])})\n"
                f"   💡 {html.escape(c['reasons'])}"
            )
        send_msg(
            f"🕵️‍♂️ <b>АГЕНТ 007 — MINING RADAR</b>\n"
            f"📅 {html.escape(now_str)}\n"
            f"<code>{html.escape(diag)}</code>\n\n"
            + "\n\n".join(blocks)
        )
        seen.update(c["symbol"] for c in final_items)
        save_seen(seen_path, seen)
    elif SEND_EMPTY_TELEGRAM:
        send_msg(
            f"🕵️‍♂️ <b>АГЕНТ 007</b> ({html.escape(now_str)})\n"
            f"Внешние источники пусты (включён резерв в отчёте GitHub).\n<code>{html.escape(diag)}</code>"
        )
    else:
        logging.info("Уведомление в Telegram пропущено (нет свежих данных из внешних API).")


if __name__ == "__main__":
    main()
