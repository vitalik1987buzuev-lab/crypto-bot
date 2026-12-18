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

REQUEST_TIMEOUT = 15
TOP_N = int(os.environ.get("TOP_N", "40"))
MAX_SIGNALS = int(os.environ.get("MAX_SIGNALS", "10"))
DEPOSIT_USD = float(os.environ.get("DEPOSIT_USD", "10"))
RISK_PER_TRADE_PCT = float(os.environ.get("RISK_PER_TRADE_PCT", "2.0"))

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
session.headers.update({"User-Agent": "crypto-bot-dip-hunter/4.3"})


def fmt_price(value: float) -> str:
    if value < 0.001:
        return f"{value:.6f}"
    if value < 0.01:
        return f"{value:.5f}"
    if value < 1:
        return f"{value:.4f}"
    return f"{value:.2f}"


def describe_rsi(rsi: float) -> str:
    if rsi < 30:
        return "сильно перепродана (возможен отскок)"
    if rsi < 45:
        return "ниже нормы (зона набора)"
    if rsi <= 68:
        return "рабочий импульс (есть запас хода)"
    if rsi <= 78:
        return "почти перекуплена (осторожно)"
    return "перегрета (высокий риск отката)"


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
                s["baseAsset"].upper()
                for s in resp.json().get("symbols", [])
                if s.get("quoteAsset") == "USDT"
                and s.get("status") == "TRADING"
                and s.get("isSpotTradingAllowed", True)
            }
        except requests.RequestException as e:
            logging.warning(f"Ошибка запроса к {host}: {e}")
    return None


def fetch_klines(symbol: str, interval: str = "1d", limit: int = 220) -> pd.DataFrame | None:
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


def calc_metrics(df: pd.DataFrame) -> dict:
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


def score_setup(sym: str, name: str, d1: dict, m15: dict | None, btc_d1: dict) -> dict:
    score = 0.0
    tags = []
    rs_7d = d1["ret_7d"] - btc_d1["ret_7d"]
    rs_30d = d1["ret_30d"] - btc_d1["ret_7d"]
    btc_bull = btc_d1["price"] > btc_d1["ema50"]

    is_green = (d1["ret_7d"] >= 0 and d1["price"] >= d1["ema50"]) or (rs_7d > 3 and d1["ret_7d"] > -2)
    color_emoji = "🟢" if is_green else "🔴"
    color_label = "ЗЕЛЁНАЯ" if is_green else "КРАСНАЯ"

    if d1["price"] > d1["ema20"] > d1["ema50"]:
        score += 20
        tags.append("тренд вверх")
    if d1["price"] > d1["ema200"]:
        score += 15
        tags.append("выше EMA200")
    if rs_7d > 5:
        score += 15
        tags.append(f"сильнее BTC на {rs_7d:+.1f}%")
    elif rs_7d > 0:
        score += 7
    if rs_30d > 10:
        score += 10
    if 48 <= d1["rsi"] <= 72:
        score += 12
    elif 35 <= d1["rsi"] < 48:
        score += 6
    if d1.get("breakout_20d"):
        score += 13
        tags.append("пробой 20дн")
    if d1["vol_ratio"] >= 1.8:
        score += 15
        tags.append(f"объём x{d1['vol_ratio']:.1f}")
    elif d1["vol_ratio"] >= 1.3:
        score += 8
    if m15 and m15["price"] > m15["ema20"] and 35 <= m15["rsi"] <= 68:
        score += 5
        tags.append("15m ок")
    if not btc_bull:
        score -= 15
        tags.append("рынок в риске")

    score_val = round(max(0.0, min(100.0, score)), 1)
    if score_val >= 65 and d1["rsi"] <= 76:
        forecast = "📈 Вырастет"
    elif score_val >= 45:
        forecast = "⏸️ Нейтрально"
    else:
        forecast = "📉 Риск падения"

    atr = max(d1["atr"], d1["price"] * 0.015)
    entry = d1["price"]
    stop = max(0.0, entry - 1.5 * atr)
    risk_unit = max(entry - stop, entry * 0.01)
    tp1 = entry + 2.0 * risk_unit
    tp2 = entry + 3.5 * risk_unit

    risk_usd = DEPOSIT_USD * (RISK_PER_TRADE_PCT / 100.0)
    pos_usd = min(risk_usd / (risk_unit / entry), DEPOSIT_USD)
    qty = pos_usd / entry if entry > 0 else 0.0
    rsi_val = round(d1["rsi"], 1)

    return {
        "symbol": sym,
        "name": name,
        "color_emoji": color_emoji,
        "color_label": color_label,
        "forecast": forecast,
        "score": score_val,
        "buy_price": entry,
        "sell_tp1": tp1,
        "sell_tp2": tp2,
        "stop": stop,
        "rsi_1d": rsi_val,
        "rsi_note": describe_rsi(rsi_val),
        "ret_7d": round(d1["ret_7d"], 2),
        "rs_7d": round(rs_7d, 2),
        "vol_ratio": round(d1["vol_ratio"], 2),
        "pos_usd": round(pos_usd, 2),
        "qty": round(qty, 4),
        "tags": ", ".join(tags) or "базовый фон",
    }


def save_outputs(source_label: str, btc_regime: str, btc_price: float, btc_ret_7d: float, leaders: list[dict], oversold: list[dict]) -> None:
    reports_dir = Path("reports")
    reports_dir.mkdir(exist_ok=True)
    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    btc_dot = "🟢" if "БЫЧИЙ" in btc_regime else "🔴"

    (reports_dir / "latest.json").write_text(
        json.dumps(
            {
                "generated_at": now_utc,
                "source": source_label,
                "btc_regime": btc_regime,
                "btc_price": btc_price,
                "btc_ret_7d": btc_ret_7d,
                "leaders": leaders,
                "oversold": oversold,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    md_lines = [
        f"# 🎯 Dip Hunter — отчёт ({now_utc})",
        f"- **Источник:** `{source_label}`",
        f"- **Рынок по BTC:** {btc_dot} **{btc_regime}** — `${fmt_price(btc_price)}` (`{btc_ret_7d:+.1f}%` за 7д)",
        "",
        "| Цвет | Монета | Балл | Покупка | Продавать (TP1 / TP2) | Стоп | RSI | Прогноз |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in leaders:
        md_lines.append(
            f"| {r['color_emoji']} {r['color_label']} | **{r['symbol']}** | {r['score']} | "
            f"${fmt_price(r['buy_price'])} | ${fmt_price(r['sell_tp1'])} / ${fmt_price(r['sell_tp2'])} | "
            f"${fmt_price(r['stop'])} | {r['rsi_1d']} ({r['rsi_note']}) | {r['forecast']} |"
        )

    if oversold:
        md_lines += [
            "",
            "## 📉 Перепроданные (RSI 1D < 42)",
            ", ".join(f"`{x['symbol']}` ({x['rsi_1d']})" for x in oversold[:15]),
        ]

    md_text = "\n".join(md_lines) + "\n"
    (reports_dir / "latest.md").write_text(md_text, encoding="utf-8")

    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as f:
            f.write(md_text)

    tracker_path = reports_dir / "tracker.csv"
    is_new = not tracker_path.exists()
    with open(tracker_path, "a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if is_new:
            writer.writerow([
                "timestamp_utc", "source", "color", "symbol", "score",
                "buy_price", "stop", "sell_tp1", "sell_tp2", "rsi_1d", "ret_7d", "forecast"
            ])
        for r in leaders:
            writer.writerow([
                now_utc, source_label, r["color_label"], r["symbol"], r["score"],
                r["buy_price"], r["stop"], r["sell_tp1"], r["sell_tp2"],
                r["rsi_1d"], r["ret_7d"], r["forecast"]
            ])


def send_telegram_chunks(text: str) -> None:
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        return
    chat_ids = [c.strip() for c in TELEGRAM_CHAT_ID.split(",") if c.strip()]
    chunks = [text[i:i + 3800] for i in range(0, len(text), 3800)]
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    for cid in chat_ids:
        for chunk in chunks:
            try:
                resp = session.post(url, json={"chat_id": cid, "text": chunk, "parse_mode": "HTML"}, timeout=REQUEST_TIMEOUT)
                resp.raise_for_status()
            except requests.RequestException as e:
                logging.error(f"Ошибка Telegram ({cid}): {e}")


def main() -> None:
    binance_syms = try_binance_symbols()
    scored = []
    oversold = []

    if binance_syms is not None:
        universe = get_cmc_universe(150)
        candidates = [c for c in universe if c["symbol"] in binance_syms][:TOP_N]
        btc_df = fetch_klines("BTC", "1d", 120)
        if btc_df is None:
            binance_syms = None
        else:
            btc_d1 = calc_metrics(btc_df)
            btc_regime = "БЫЧИЙ ТРЕНД" if btc_d1["price"] > btc_d1["ema50"] else "РИСК-ОФФ"
            for coin in candidates:
                sym = coin["symbol"]
                df_1d = fetch_klines(sym, "1d", 120)
                if df_1d is None:
                    continue
                d1 = calc_metrics(df_1d)
                if d1["rsi"] < 42:
                    oversold.append({"symbol": sym, "rsi_1d": round(d1["rsi"], 1)})
                df_15m = fetch_klines(sym, "15m", 100)
                m15 = calc_metrics(df_15m) if df_15m is not None else None
                scored.append(score_setup(sym, coin["name"], d1, m15, btc_d1))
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
        btc_regime = "БЫЧИЙ ТРЕНД (CG)" if btc_bull else "РИСК-ОФФ (CG)"
        btc_d1 = {"price": btc_price, "ema50": btc_price * 0.95 if btc_bull else btc_price * 1.05, "ret_7d": btc_ret_7d}
        for m in markets[:TOP_N]:
            price = m["price"]
            ret_7d = m["ret_7d"]
            ret_30d = m["ret_30d"]
            est_rsi = max(20.0, min(88.0, 50.0 + ret_7d * 1.4))
            if est_rsi < 42:
                oversold.append({"symbol": m["symbol"], "rsi_1d": round(est_rsi, 1)})
            d1 = {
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
            scored.append(score_setup(m["symbol"], m["name"], d1, None, btc_d1))
        source_label = "CoinGecko Fallback"

    scored.sort(key=lambda x: x["score"], reverse=True)
    leaders = scored[:MAX_SIGNALS]
    save_outputs(source_label, btc_regime, btc_price, btc_ret_7d, leaders, oversold)

    btc_dot = "🟢" if "БЫЧИЙ" in btc_regime else "🔴"
    lines = [
        f"🎯 <b>DIP HUNTER</b> ({html.escape(source_label)})",
        f"{btc_dot} BTC: <b>${fmt_price(btc_price)}</b> (7д: <code>{btc_ret_7d:+.1f}%</code>) — {html.escape(btc_regime)}",
        "",
    ]
    for i, r in enumerate(leaders, 1):
        lines.append(
            f"{i}. {r['color_emoji']} <b>{html.escape(r['symbol'])}</b> — <b>{r['color_label']}</b> | {html.escape(r['forecast'])}\n"
            f"   🛒 Покупка: <code>${fmt_price(r['buy_price'])}</code> | 🎯 Продажа: <code>${fmt_price(r['sell_tp1'])}</code> / <code>${fmt_price(r['sell_tp2'])}</code>\n"
            f"   🛑 Стоп: <code>${fmt_price(r['stop'])}</code> | 📈 RSI: <b>{r['rsi_1d']}</b> ({html.escape(r['rsi_note'])})"
        )
    send_telegram_chunks("\n\n".join(lines))


if __name__ == "__main__":
    main()
