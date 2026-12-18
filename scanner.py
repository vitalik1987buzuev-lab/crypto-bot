import os
import csv
import html
import json
import time
import logging
from datetime import datetime, timezone
from pathlib import Path
import requests
import numpy as np
import pandas as pd

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)

CMC_API_KEY = os.environ.get("CMC_API_KEY", "").strip()
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
TOP_N = int(os.environ.get("TOP_N", "40"))
MAX_SIGNALS = int(os.environ.get("MAX_SIGNALS", "12"))
REQUEST_TIMEOUT = 15

BINANCE_HOSTS = [
    "https://data-api.binance.vision",
    "https://api.binance.com",
]
CMC_URL = "https://pro-api.coinmarketcap.com/v1/cryptocurrency/listings/latest"
COINGECKO_BASE = "https://api.coingecko.com/api/v3"

BLACKLIST = {
    "USDT", "USDC", "DAI", "BUSD", "TUSD", "USDD", "FDUSD", "USDE",
    "PYUSD", "RLUSD", "USD1", "USDS", "USDG", "EURC", "XAUT", "PAXG", "WBTC", "WETH"
}

FALLBACK_COINS = [
    {"id": "bitcoin", "symbol": "BTC", "name": "Bitcoin"},
    {"id": "ethereum", "symbol": "ETH", "name": "Ethereum"},
    {"id": "solana", "symbol": "SOL", "name": "Solana"},
    {"id": "binancecoin", "symbol": "BNB", "name": "BNB"},
    {"id": "ripple", "symbol": "XRP", "name": "XRP"},
    {"id": "cardano", "symbol": "ADA", "name": "Cardano"},
    {"id": "avalanche-2", "symbol": "AVAX", "name": "Avalanche"},
    {"id": "chainlink", "symbol": "LINK", "name": "Chainlink"},
    {"id": "dogecoin", "symbol": "DOGE", "name": "Dogecoin"},
    {"id": "sui", "symbol": "SUI", "name": "Sui"},
    {"id": "the-open-network", "symbol": "TON", "name": "Toncoin"},
    {"id": "near", "symbol": "NEAR", "name": "NEAR Protocol"},
]

session = requests.Session()
session.headers.update({"User-Agent": "gh-crypto-scanner/4.0"})


def fmt_price(p: float) -> str:
    if p < 0.001:
        return f"{p:.6f}"
    if p < 0.01:
        return f"{p:.5f}"
    if p < 1:
        return f"{p:.4f}"
    return f"{p:.2f}"


def get_cmc_universe(limit: int = 150) -> list[dict]:
    if not CMC_API_KEY:
        return FALLBACK_COINS

    params = {
        "start": "1",
        "limit": str(limit),
        "convert": "USD",
        "sort": "market_cap",
        "sort_dir": "desc",
        "volume_24h_min": "10000000",
    }
    headers = {"X-CMC_PRO_API_KEY": CMC_API_KEY}

    try:
        resp = session.get(CMC_URL, headers=headers, params=params, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        coins = []
        for coin in resp.json().get("data", []):
            sym = coin["symbol"].upper()
            if sym in BLACKLIST:
                continue
            price = (coin.get("quote", {}).get("USD", {}).get("price")) or 0
            if price <= 0 or 0.95 <= price <= 1.05:
                continue
            coins.append({"id": coin.get("slug", sym.lower()), "symbol": sym, "name": coin["name"]})
        return coins or FALLBACK_COINS
    except requests.RequestException as e:
        logging.warning(f"CoinMarketCap недоступен ({e}), используем резервный список.")
        return FALLBACK_COINS


def try_binance_symbols() -> set[str] | None:
    for host in BINANCE_HOSTS:
        try:
            resp = session.get(f"{host}/api/v3/exchangeInfo", timeout=REQUEST_TIMEOUT)
            if resp.status_code in (451, 403, 429):
                logging.warning(f"Binance {host} вернул HTTP {resp.status_code}")
                continue
            resp.raise_for_status()
            return {
                item["baseAsset"].upper()
                for item in resp.json().get("symbols", [])
                if item.get("quoteAsset") == "USDT"
                and item.get("status") == "TRADING"
                and item.get("isSpotTradingAllowed")
            }
        except requests.RequestException as e:
            logging.warning(f"Ошибка запроса к {host}: {e}")
    return None


def fetch_binance_klines(symbol: str, interval: str = "1d", limit: int = 240) -> pd.DataFrame | None:
    for host in BINANCE_HOSTS:
        try:
            resp = session.get(
                f"{host}/api/v3/klines",
                params={"symbol": f"{symbol}USDT", "interval": interval, "limit": limit},
                timeout=10,
            )
            if resp.status_code in (451, 403, 429):
                return None
            if resp.status_code != 200:
                continue
            rows = resp.json()
            if not rows or len(rows) < 60:
                continue
            df = pd.DataFrame(rows, columns=[
                "open_time", "open", "high", "low", "close", "volume",
                "close_time", "quote_vol", "trades", "taker_base", "taker_quote", "ignore"
            ])
            for col in ("open", "high", "low", "close", "volume", "quote_vol"):
                df[col] = df[col].astype(float)
            return df
        except requests.RequestException:
            continue
    return None


def fetch_coingecko_markets(limit: int = 100) -> list[dict]:
    try:
        resp = session.get(
            f"{COINGECKO_BASE}/coins/markets",
            params={
                "vs_currency": "usd",
                "order": "market_cap_desc",
                "per_page": min(limit, 250),
                "page": 1,
                "sparkline": "false",
                "price_change_percentage": "7d,30d",
            },
            timeout=REQUEST_TIMEOUT,
        )
        resp.raise_for_status()
        out = []
        for item in resp.json():
            sym = (item.get("symbol") or "").upper()
            if not sym or sym in BLACKLIST:
                continue
            price = float(item.get("current_price") or 0)
            if price <= 0 or 0.95 <= price <= 1.05:
                continue
            out.append({
                "id": item["id"],
                "symbol": sym,
                "name": item.get("name", sym),
                "price": price,
                "ret_7d": float(item.get("price_change_percentage_7d_in_currency") or 0.0),
                "ret_30d": float(item.get("price_change_percentage_30d_in_currency") or 0.0),
                "quote_vol_24h": float(item.get("total_volume") or 0.0),
            })
        return out
    except requests.RequestException as e:
        logging.error(f"Ошибка CoinGecko markets: {e}")
        return []


def compute_indicators(df: pd.DataFrame) -> dict:
    close = df["close"]
    high = df["high"]
    low = df["low"]
    vol = df["volume"]

    ema20 = close.ewm(span=20, adjust=False).mean()
    ema50 = close.ewm(span=50, adjust=False).mean()
    ema200 = close.ewm(span=200, adjust=False).mean()

    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    rsi = 100 - (100 / (1 + gain / loss.replace(0, np.nan)))

    tr = pd.concat([
        high - low,
        (high - close.shift(1)).abs(),
        (low - close.shift(1)).abs(),
    ], axis=1).max(axis=1)
    atr = tr.ewm(span=14, adjust=False).mean()

    vol_sma20 = vol.rolling(20).mean()
    vol_ratio = float(vol.iloc[-1] / vol_sma20.iloc[-1]) if vol_sma20.iloc[-1] > 0 else 1.0
    ret_7d = float((close.iloc[-1] / close.iloc[-8] - 1) * 100) if len(close) > 8 else 0.0
    ret_30d = float((close.iloc[-1] / close.iloc[-31] - 1) * 100) if len(close) > 31 else 0.0
    high_20 = float(high.iloc[-21:-1].max())
    price = float(close.iloc[-1])

    return {
        "price": price,
        "ema20": float(ema20.iloc[-1]),
        "ema50": float(ema50.iloc[-1]),
        "ema200": float(ema200.iloc[-1]),
        "rsi": float(rsi.iloc[-1]),
        "atr": float(atr.iloc[-1]),
        "vol_ratio": vol_ratio,
        "quote_vol_24h": float(df["quote_vol"].iloc[-1]),
        "ret_7d": ret_7d,
        "ret_30d": ret_30d,
        "breakout_20d": price > high_20,
    }


def score_from_metrics(sym: str, name: str, d1: dict, btc_ret_7d: float, btc_bull: bool, h1_bull: bool | None) -> dict:
    score = 0.0
    reasons = []
    rs_7d = d1["ret_7d"] - btc_ret_7d
    rs_30d = d1["ret_30d"] - btc_ret_7d

    if d1["price"] > d1["ema20"] > d1["ema50"]:
        score += 20
        reasons.append("EMA20>50")
    if d1["price"] > d1["ema200"]:
        score += 15
        reasons.append(">EMA200")
    if rs_7d > 5:
        score += 15
        reasons.append(f"RS7d +{rs_7d:.1f}%")
    elif rs_7d > 0:
        score += 7
    if rs_30d > 10:
        score += 10
    if 50 <= d1["rsi"] <= 72:
        score += 12
    elif 40 <= d1["rsi"] < 50:
        score += 6
    if d1.get("breakout_20d"):
        score += 13
        reasons.append("Пробой 20D")
    if d1["vol_ratio"] >= 1.8:
        score += 15
        reasons.append(f"Объём x{d1['vol_ratio']:.1f}")
    elif d1["vol_ratio"] >= 1.3:
        score += 8
    if h1_bull:
        score += 5
    if not btc_bull:
        score -= 15
        reasons.append("BTC риск-офф")

    atr = max(d1["atr"], d1["price"] * 0.015)
    sl = max(0.0, d1["price"] - 1.5 * atr)
    risk = max(d1["price"] - sl, d1["price"] * 0.01)
    tp1 = d1["price"] + 2.0 * risk
    tp2 = d1["price"] + 3.5 * risk
    rr = round((tp1 - d1["price"]) / risk, 2)

    return {
        "symbol": sym,
        "name": name,
        "score": round(max(0.0, min(100.0, score)), 1),
        "price": d1["price"],
        "rsi_1d": round(d1["rsi"], 1),
        "rs_7d": round(rs_7d, 2),
        "vol_ratio": round(d1["vol_ratio"], 2),
        "sl": sl,
        "tp1": tp1,
        "tp2": tp2,
        "rr": rr,
        "reasons": ", ".join(reasons) or "базовый",
    }


def write_outputs(source_label: str, btc_regime: str, btc_price: float, btc_ret_7d: float, top_picks: list[dict], overheated: list[dict]) -> None:
    out_dir = Path("reports")
    out_dir.mkdir(exist_ok=True)
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    payload = {
        "generated_at": now_iso,
        "source": source_label,
        "btc_regime": btc_regime,
        "btc_price": btc_price,
        "btc_ret_7d": btc_ret_7d,
        "top_picks": top_picks,
        "overheated": overheated,
    }
    (out_dir / "latest.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        f"# Отчёт крипто-сканера ({now_iso})",
        f"- **Источник данных:** `{source_label}`",
        f"- **Режим BTC:** `{btc_regime}` (`{fmt_price(btc_price)}`, 7d `{btc_ret_7d:+.1f}%`)",
        "",
        "## Топ сетапов (Multi-Factor Score 0–100)",
        "| # | Монета | Балл | Цена | RS 7d | Объём x | RSI 1D | SL | TP1 | R:R | Сигналы |",
        "|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for i, r in enumerate(top_picks, 1):
        lines.append(
            f"| {i} | **{r['symbol']}** | {r['score']} | {fmt_price(r['price'])} | "
            f"{r['rs_7d']:+.1f}% | {r['vol_ratio']:.1f} | {r['rsi_1d']} | "
            f"{fmt_price(r['sl'])} | {fmt_price(r['tp1'])} | {r['rr']} | {r['reasons']} |"
        )
    if overheated:
        lines += [
            "",
            "## Перегретые / зона риска (RSI 1D >= 78)",
            ", ".join(f"`{x['symbol']}` (RSI {x['rsi_1d']})" for x in overheated[:15]),
        ]

    md = "\n".join(lines) + "\n"
    (out_dir / "latest.md").write_text(md, encoding="utf-8")

    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as f:
            f.write(md)

    tracker_path = out_dir / "tracker.csv"
    is_new = not tracker_path.exists()
    with open(tracker_path, "a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if is_new:
            writer.writerow([
                "timestamp_utc", "source", "btc_regime", "symbol", "score",
                "entry", "sl", "tp1", "tp2", "rr", "rs_7d", "vol_ratio", "reasons"
            ])
        for r in top_picks:
            writer.writerow([
                now_iso, source_label, btc_regime, r["symbol"], r["score"],
                r["price"], r["sl"], r["tp1"], r["tp2"], r["rr"],
                r["rs_7d"], r["vol_ratio"], r["reasons"]
            ])


def send_telegram_chunks(text: str) -> None:
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        return
    chat_ids = [c.strip() for c in TELEGRAM_CHAT_ID.split(",") if c.strip()]
    chunks = [text[i:i + 3800] for i in range(0, len(text), 3800)]
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    for cid in chat_ids:
        for ch in chunks:
            try:
                resp = session.post(url, json={"chat_id": cid, "text": ch, "parse_mode": "HTML"}, timeout=REQUEST_TIMEOUT)
                resp.raise_for_status()
            except requests.RequestException as e:
                logging.error(f"Ошибка Telegram для {cid}: {e}")


def main() -> None:
    binance_syms = try_binance_symbols()
    scored = []
    overheated = []

    if binance_syms is not None:
        universe = get_cmc_universe(150)
        candidates = [c for c in universe if c["symbol"] in binance_syms][:TOP_N]
        btc_df = fetch_binance_klines("BTC", "1d", 240)
        if btc_df is None:
            binance_syms = None
        else:
            btc_d1 = compute_indicators(btc_df)
            btc_regime = "БЫЧИЙ (>EMA50)" if btc_d1["price"] > btc_d1["ema50"] else "РИСК-ОФФ (<EMA50)"
            btc_bull = btc_d1["price"] > btc_d1["ema50"]

            for coin in candidates:
                sym = coin["symbol"]
                df_1d = fetch_binance_klines(sym, "1d", 240)
                if df_1d is None:
                    continue
                d1 = compute_indicators(df_1d)
                if d1["rsi"] >= 78:
                    overheated.append({"symbol": sym, "rsi_1d": round(d1["rsi"], 1)})
                df_1h = fetch_binance_klines(sym, "1h", 120)
                h1_bull = None
                if df_1h is not None:
                    h1 = compute_indicators(df_1h)
                    h1_bull = h1["price"] > h1["ema50"]
                scored.append(score_from_metrics(sym, coin["name"], d1, btc_d1["ret_7d"], btc_bull, h1_bull))
                time.sleep(0.05)

            source_label = "Binance Klines"
            btc_price = btc_d1["price"]
            btc_ret_7d = btc_d1["ret_7d"]

    if binance_syms is None:
        markets = fetch_coingecko_markets(max(TOP_N, 60))
        if not markets:
            logging.error("Не удалось получить данные ни от Binance, ни от CoinGecko.")
            return
        btc_item = next((m for m in markets if m["symbol"] == "BTC"), markets[0])
        btc_price = btc_item["price"]
        btc_ret_7d = btc_item["ret_7d"]
        btc_bull = btc_ret_7d >= -5.0
        btc_regime = "БЫЧИЙ (CG 7d)" if btc_bull else "РИСК-ОФФ (CG 7d)"

        for m in markets[:TOP_N]:
            price = m["price"]
            ret_7d = m["ret_7d"]
            ret_30d = m["ret_30d"]
            est_rsi = max(20.0, min(88.0, 50.0 + ret_7d * 1.4))
            if est_rsi >= 78:
                overheated.append({"symbol": m["symbol"], "rsi_1d": round(est_rsi, 1)})
            approx_d1 = {
                "price": price,
                "ema20": price * (1 - max(ret_7d, -10) * 0.002),
                "ema50": price * (1 - max(ret_30d, -20) * 0.002),
                "ema200": price * 0.92 if ret_30d > 0 else price * 1.05,
                "rsi": est_rsi,
                "atr": price * 0.035,
                "vol_ratio": 1.4 if m["quote_vol_24h"] > 200_000_000 else 1.0,
                "ret_7d": ret_7d,
                "ret_30d": ret_30d,
                "breakout_20d": ret_7d > 12,
            }
            scored.append(score_from_metrics(m["symbol"], m["name"], approx_d1, btc_ret_7d, btc_bull, None))
        source_label = "CoinGecko Fallback"

    scored.sort(key=lambda x: x["score"], reverse=True)
    top_picks = scored[:MAX_SIGNALS]

    write_outputs(source_label, btc_regime, btc_price, btc_ret_7d, top_picks, overheated)

    msg_lines = [
        f"<b>Крипто-сканер</b> ({html.escape(source_label)}) — {html.escape(btc_regime)}",
        f"BTC: <code>{fmt_price(btc_price)}</code> | 7d: <code>{btc_ret_7d:+.1f}%</code>",
        ""
    ]
    for i, r in enumerate(top_picks, 1):
        msg_lines.append(
            f"{i}. <b>{html.escape(r['symbol'])}</b> — <b>{r['score']}</b>/100 | "
            f"<code>{fmt_price(r['price'])}</code> | RS7d <code>{r['rs_7d']:+.1f}%</code> | "
            f"SL <code>{fmt_price(r['sl'])}</code> / TP1 <code>{fmt_price(r['tp1'])}</code>"
        )
    send_telegram_chunks("\n".join(msg_lines))


if __name__ == "__main__":
    main()
