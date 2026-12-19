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

MIN_PRICE_USD = float(os.environ.get("MIN_PRICE_USD", "0.000001"))
MIN_LIQUIDITY_USD = float(os.environ.get("MIN_LIQUIDITY_USD", "1000"))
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
    "QTUM": ("Qtum", "PoW/PoS"),
    "ZEN": ("Horizen", "Equihash"),
    "FIRO": ("Firo", "FiroPow"),
    "NEOX": ("Neoxa", "KawPow"),
    "DNX": ("Dynex", "DynexSolve"),
    "IRON": ("Iron Fish", "FishHash"),
}

session = requests.Session()
session.headers.update({"User-Agent": "Agent007-CryptoScout/3.0"})


def format_price(price: float) -> str:
    if price >= 1:
        return f"${price:,.2f}"
    if price >= 0.0001:
        return f"${price:.6f}"
    return f"${price:.8f}"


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


def fetch_minerstat_catalog() -> dict[str, dict]:
    catalog = {}
    try:
        resp = session.get("https://api.minerstat.com/v2/coins", timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        items = resp.json()
        if not isinstance(items, list):
            logging.warning("Minerstat вернул не-список.")
            return catalog
        for row in items:
            sym = (row.get("coin") or "").upper().strip()
            algo = (row.get("algorithm") or "").strip()
            if not sym or algo in NON_MINING_ALGOS:
                continue
            price = float(row.get("price") or 0.0)
            volume = float(row.get("volume") or 0.0)
            if price < MIN_PRICE_USD:
                continue
            catalog[sym] = {
                "symbol": sym,
                "name": row.get("name") or sym,
                "algorithm": algo,
                "price": price,
                "volume_24h": volume,
                "mcap": 0.0,
                "date_added": "",
            }
    except requests.RequestException as e:
        logging.warning(f"Minerstat недоступен: {e}")
    logging.info(f"Minerstat монет с ценой: {len(catalog)}")
    return catalog


def fetch_coingecko_mining_fallback() -> dict[str, dict]:
    catalog = {}
    try:
        resp = session.get(
            "https://api.coingecko.com/api/v3/coins/markets",
            params={
                "vs_currency": "usd",
                "category": "proof-of-work",
                "order": "market_cap_desc",
                "per_page": 100,
                "page": 1,
                "sparkline": "false",
            },
            timeout=REQUEST_TIMEOUT,
        )
        resp.raise_for_status()
        for row in resp.json():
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
            }
    except requests.RequestException as e:
        logging.warning(f"CoinGecko PoW недоступен: {e}")
    logging.info(f"CoinGecko PoW монет: {len(catalog)}")
    return catalog


def fetch_cmc_new_and_active() -> dict[str, dict]:
    result = {}
    if not CMC_API_KEY:
        return result
    headers = {"X-CMC_PRO_API_KEY": CMC_API_KEY}
    try:
        resp = session.get(
            "https://pro-api.coinmarketcap.com/v1/cryptocurrency/listings/latest",
            headers=headers,
            params={"start": "1", "limit": "500", "convert": "USD", "sort": "date_added", "sort_dir": "desc"},
            timeout=REQUEST_TIMEOUT,
        )
        resp.raise_for_status()
        for coin in resp.json().get("data", []):
            sym = (coin.get("symbol") or "").upper()
            q = (coin.get("quote") or {}).get("USD") or {}
            price = float(q.get("price") or 0.0)
            if price < MIN_PRICE_USD:
                continue
            result[sym] = {
                "price": price,
                "volume_24h": float(q.get("volume_24h") or 0.0),
                "mcap": float(q.get("market_cap") or 0.0),
                "date_added": coin.get("date_added") or "",
            }
    except requests.RequestException as e:
        logging.warning(f"CMC недоступен: {e}")
    logging.info(f"CMC монет: {len(result)}")
    return result


def check_dex_liquidity(symbol: str) -> dict:
    try:
        resp = session.get(
            "https://api.dexpaprika.com/search",
            params={"query": symbol},
            timeout=REQUEST_TIMEOUT,
        )
        resp.raise_for_status()
        tokens = resp.json().get("tokens", [])
        matches = [
            t for t in tokens
            if (t.get("symbol") or "").upper() == symbol.upper()
            and float(t.get("liquidity_usd") or 0.0) >= MIN_LIQUIDITY_USD
        ]
        if matches:
            best = max(matches, key=lambda x: float(x.get("liquidity_usd") or 0.0))
            return {
                "network": best.get("network") or "DEX",
                "liquidity": float(best.get("liquidity_usd") or 0.0),
                "price": float(best.get("price_usd") or 0.0),
            }
    except requests.RequestException:
        pass
    return {"network": "—", "liquidity": 0.0, "price": 0.0}


def score_candidate(item: dict, is_new: bool) -> dict:
    score = 0.0
    reasons = []
    vol = item["volume_24h"]
    mcap = item["mcap"]
    turnover = (vol / mcap) if mcap > 0 else 0.0

    if is_new:
        score += 30
        reasons.append("новая в трекере")
    if item["date_added"]:
        score += 15
        reasons.append("свежий листинг")
    if item["price"] > 0:
        score += 15
        reasons.append("есть цена")
    if item["liquidity"] >= MIN_LIQUIDITY_USD:
        score += 20
        reasons.append(f"DEX ${item['liquidity']:,.0f}")
    if turnover >= 0.15 or vol >= 100_000:
        score += 20
        reasons.append("активный оборот")

    score_val = min(100.0, score)
    if score_val >= 65 and item["price"] > 0:
        status = "🟢 ЦЕЛЬ"
    elif score_val >= 40:
        status = "🟡 НАБЛЮДЕНИЕ"
    else:
        status = "🔴 РИСК"

    return {**item, "score": score_val, "status": status, "reasons": ", ".join(reasons) or "базовый фон"}


def write_reports(now_str: str, sources_used: str, candidates: list[dict], note: str = "") -> None:
    out_dir = Path("reports")
    out_dir.mkdir(exist_ok=True)

    (out_dir / "scout_latest.json").write_text(
        json.dumps(
            {"generated_at": now_str, "sources": sources_used, "note": note, "items": candidates},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    lines = [
        f"# 🕵️‍♂️ Агент 007 — разведка майнинга ({now_str})",
        f"- **Источники:** `{sources_used}`",
        "",
    ]
    if note:
        lines += [f"> {note}", ""]

    lines += [
        "| Статус | Тикер | Алгоритм | Цена | Объём 24ч | Ликвидность DEX | Балл | Сигналы |",
        "|---|---|---|---:|---:|---:|---:|---|",
    ]
    for c in candidates:
        badge = "🆕 " if c["is_new"] else ""
        lines.append(
            f"| {c['status']} | {badge}**{c['symbol']}** | `{c['algorithm']}` | "
            f"{format_price(c['price'])} | ${c['volume_24h']:,.0f} | ${c['liquidity']:,.0f} ({c['network']}) | "
            f"{c['score']:.0f} | {c['reasons']} |"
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

    miner_coins = fetch_minerstat_catalog()
    cg_coins = fetch_coingecko_mining_fallback() if not miner_coins else {}
    cmc_coins = fetch_cmc_new_and_active()

    sources_used = "Minerstat" if miner_coins else ("CoinGecko PoW" if cg_coins else "Нет источников")
    base_catalog = miner_coins or cg_coins

    merged_map = dict(base_catalog)
    for sym, info in cmc_coins.items():
        if sym in merged_map:
            merged_map[sym] = {
                **merged_map[sym],
                "price": info["price"] or merged_map[sym]["price"],
                "volume_24h": info["volume_24h"] or merged_map[sym]["volume_24h"],
                "mcap": info["mcap"] or merged_map[sym]["mcap"],
                "date_added": info["date_added"],
            }

    merged = [
        {**item, "is_new": sym not in seen}
        for sym, item in merged_map.items()
        if item["price"] >= MIN_PRICE_USD
    ]
    merged.sort(key=lambda x: (x["is_new"], bool(x["date_added"]), x["volume_24h"]), reverse=True)
    shortlist = merged[:20]

    evaluated = []
    for item in shortlist:
        dex = check_dex_liquidity(item["symbol"])
        price = item["price"] if item["price"] > 0 else dex["price"]
        evaluated.append(score_candidate({
            **item,
            "price": price,
            "network": dex["network"],
            "liquidity": dex["liquidity"],
        }, item["is_new"]))
        time.sleep(0.05)

    evaluated.sort(key=lambda x: (x["is_new"], x["score"], x["liquidity"]), reverse=True)
    final_items = evaluated[:MAX_RESULTS]

    note = "" if final_items else "Все внешние каталоги вернули 0 монет — проверьте сеть раннера."
    write_reports(now_str, sources_used, final_items, note=note)

    if final_items:
        alerts = []
        for c in final_items:
            tag = "🆕 " if c["is_new"] else ""
            alerts.append(
                f"{c['status']} {tag}<b>{html.escape(c['symbol'])}</b> ({format_price(c['price'])})\n"
                f"   ⛏️ Алгоритм: <code>{html.escape(c['algorithm'])}</code> | Балл: <b>{c['score']:.0f}</b>/100\n"
                f"   📊 Объём 24ч: ${c['volume_24h']:,.0f} | 💧 DEX: ${c['liquidity']:,.0f} ({html.escape(c['network'])})\n"
                f"   💡 {html.escape(c['reasons'])}"
            )
        msg = (
            f"🕵️‍♂️ <b>АГЕНТ 007 — РАЗВЕДКА МАЙНИНГА</b>\n"
            f"📅 {html.escape(now_str)} | <code>{html.escape(sources_used)}</code>\n\n"
            + "\n\n".join(alerts)
        )
        send_msg(msg)
        seen.update(c["symbol"] for c in final_items)
        save_seen(seen_path, seen)
    else:
        send_msg(
            f"🕵️‍♂️ <b>АГЕНТ 007</b> ({html.escape(now_str)})\n"
            f"Запуск прошёл, но список монет пуст — проверьте логи GitHub Actions."
        )


if __name__ == "__main__":
    main()
