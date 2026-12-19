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
MAX_SIGNALS = int(os.environ.get("MAX_SIGNALS", "10"))
RSI_MIN = float(os.environ.get("RSI_MIN", "5.0"))
RSI_MAX = float(os.environ.get("RSI_MAX", "40.0"))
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
session.headers.update({"User-Agent": "gh-crypto-scanner/4.3"})


def fmt_price(p: float) -> str:
    if p < 0.001:
        return f"{p:.6f}"
    if p < 0.01:
        return f"{p:.5f}"
    if p < 1:
        return f"{p:.4f}"
    return f"{p:.2f}"


def describe_rsi(rsi: float) -> str:
    if rsi < 15:
        return "экстремальная перепроданность (высокий риск)"
    if rsi < 30:
        return "сильно перепродана (возможен отскок)"
    return "зона набора (окно 5–40)"


def in_rsi_window(rsi: float) -> bool:
    return RSI_MIN <= float(rsi) <= RSI_MAX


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

    is_green = (d1["ret_7d"] >= 0 and d1["price"] >= d1["ema50"]) or (rs_7d > 3 and d1["ret_7d"] > -2)
    color_emoji = "🟢" if is_green else "🔴"
    color_label = "ЗЕЛЁНАЯ" if is_green else "КРАСНАЯ"

    if d1["price"] > d1["ema20"] > d1["ema50"]:
        score += 20
        reasons.append("тренд вверх")
    if d1["price"] > d1["ema200"]:
        score += 15
        reasons.append("выше EMA200")
    if rs_7d > 5:
        score += 15
        reasons.append(f"сильнее BTC на {rs_7d:+.1f}%")
    elif rs_7d > 0:
        score += 7
    if rs_30d > 10:
        score += 10
    if 25 <= d1["rsi"] <= 40:
        score += 18
        reasons.append("RSI в окне отскока")
    elif 5 <= d1["rsi"] < 25:
        score += 10
        reasons.append("глубокий RSI")
    if d1.get("breakout_20d"):
        score += 13
        reasons.append("пробой 20дн")
    if d1["vol_ratio"] >= 1.8:
        score += 15
        reasons.append(f"всплеск объёма x{d1['vol_ratio']:.1f}")
    elif d1["vol_ratio"] >= 1.3:
        score += 8
    if h1_bull:
        score += 5
    if not btc_bull:
        score -= 15
        reasons.append("рынок в риске")

    score_val = round(max(0.0, min(100.0, score)), 1)

    if score_val >= 60:
        rocket_text = "📈 Вырастет"
    elif score_val >= 40:
        rocket_text = "⏸️ Нейтрально"
    else:
        rocket_text = "📉 Риск падения"

    atr = max(d1["atr"], d1["price"] * 0.015)
    entry = d1["price"]
    sl = max(0.0, entry - 1.5 * atr)
    risk = max(entry - sl, entry * 0.01)
    tp1 = entry + 2.0 * risk
    tp2 = entry + 3.5 * risk
    rr = round((tp1 - entry) / risk, 2)

    rsi_val = round(d1["rsi"], 1)

    return {
        "symbol": sym,
        "name": name,
        "color_emoji": color_emoji,
        "color_label": color_label,
        "rocket_text": rocket_text,
        "score": score_val,
        "price": entry,
        "buy_price": entry,
        "sell_tp1": tp1,
        "sell_tp2": tp2,
        "sl": sl,
        "rr": rr,
        "rsi_1d": rsi_val,
        "rsi_note": describe_rsi(rsi_val),
        "ret_7d": round(d1["ret_7d"], 2),
        "rs_7d": round(rs_7d, 2),
        "vol_ratio": round(d1["vol_ratio"], 2),
        "reasons": ", ".join(reasons) or "базовый фон",
    }


def write_outputs(
    source_label: str,
    btc_regime: str,
    btc_price: float,
    btc_ret_7d: float,
    top_picks: list[dict],
    overheated: list[dict],
) -> None:
    out_dir = Path("reports")
    out_dir.mkdir(exist_ok=True)
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    btc_dot = "🟢" if "БЫЧИЙ" in btc_regime else "🔴"

    payload = {
        "generated_at": now_iso,
        "source": source_label,
        "rsi_filter": {"min": RSI_MIN, "max": RSI_MAX},
        "btc_regime": btc_regime,
        "btc_price": btc_price,
        "btc_ret_7d": btc_ret_7d,
        "top_picks": top_picks,
        "overheated": overheated,
    }
    (out_dir / "latest.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        f"# 📊 Крипто-сканер: RSI в окне {RSI_MIN:g}..{RSI_MAX:g} ({now_iso})",
        f"- **Источник:** `{source_label}`",
        f"- **Рынок по BTC:** {btc_dot} **{btc_regime}** — `${fmt_price(btc_price)}` (за 7д: `{btc_ret_7d:+.1f}%`)",
        f"- **Фильтр RSI:** `{RSI_MIN:g} .. {RSI_MAX:g}`",
        "",
    ]

    if top_picks:
        lines += [
            "## 🎯 План покупок и продаж",
            "| Цвет | Монета | Балл | Покупка сейчас | Продавать (TP1 / TP2) | Стоп (SL) | RSI | Прогноз |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for r in top_picks:
            lines.append(
                f"| {r['color_emoji']} {r['color_label']} | **{r['symbol']}** | {r['score']} | "
                f"${fmt_price(r['buy_price'])} | ${fmt_price(r['sell_tp1'])} / ${fmt_price(r['sell_tp2'])} | "
                f"${fmt_price(r['sl'])} | {r['rsi_1d']} ({r['rsi_note']}) | {r['rocket_text']} |"
            )
    else:
        lines.append(f"> ⚠️ Нет монет с RSI в диапазоне `{RSI_MIN:g} .. {RSI_MAX:g}`.")

    if overheated:
        lines += [
            "",
            "## 🔥 Перегретые монеты (RSI >= 78 — осторожно с входом)",
            ", ".join(f"🔴 `{x['symbol']}` (RSI {x['rsi_1d']})" for x in overheated[:15]),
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
                "timestamp_utc", "source", "color", "symbol", "score",
                "buy_price", "sl", "sell_tp1", "sell_tp2", "rsi_1d", "ret_7d", "rocket_text"
            ])
        for r in top_picks:
            writer.writerow([
                now_iso, source_label, r["color_label"], r["symbol"], r["score"],
                r["buy_price"], r["sl"], r["sell_tp1"], r["sell_tp2"],
                r["rsi_1d"], r["ret_7d"], r["rocket_text"]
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
            btc_bull = btc_d1["price"] > btc_d1["ema50"]
            btc_regime = "БЫЧИЙ ТРЕНД" if btc_bull else "РИСК-ОФФ (СЛАБО)"

            for coin in candidates:
                sym = coin["symbol"]
                df_1d = fetch_binance_klines(sym, "1d", 240)
                if df_1d is None:
                    continue
                d1 = compute_indicators(df_1d)
                if d1["rsi"] >= 78:
                    overheated.append({"symbol": sym, "rsi_1d": round(d1["rsi"], 1)})
                if not in_rsi_window(d1["rsi"]):
                    continue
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
        btc_regime = "БЫЧИЙ ТРЕНД (CG)" if btc_bull else "РИСК-ОФФ (CG)"

        for m in markets[:TOP_N]:
            price = m["price"]
            ret_7d = m["ret_7d"]
            ret_30d = m["ret_30d"]
            est_rsi = max(0.0, min(95.0, 50.0 + ret_7d * 1.4))
            if est_rsi >= 78:
                overheated.append({"symbol": m["symbol"], "rsi_1d": round(est_rsi, 1)})
            if not in_rsi_window(est_rsi):
                continue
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

    btc_dot = "🟢" if "БЫЧИЙ" in btc_regime else "🔴"
    msg_lines = [
        f"📊 <b>КРИПТО-СКАНЕР</b> ({html.escape(source_label)}, RSI {RSI_MIN:g}..{RSI_MAX:g})",
        f"{btc_dot} BTC: <b>${fmt_price(btc_price)}</b> (7д: <code>{btc_ret_7d:+.1f}%</code>) — {html.escape(btc_regime)}",
        ""
    ]
    if not top_picks:
        msg_lines.append(f"⚠️ Монет с RSI в диапазоне <code>{RSI_MIN:g}..{RSI_MAX:g}</code> сейчас нет.")
    else:
        for i, r in enumerate(top_picks, 1):
            msg_lines.append(
                f"{i}. {r['color_emoji']} <b>{html.escape(r['symbol'])}</b> — <b>{r['color_label']}</b> монета (балл {r['score']}/100)\n"
                f"   {html.escape(r['rocket_text'])}\n"
                f"   🛒 Покупка сейчас: <code>${fmt_price(r['buy_price'])}</code> (7д: <code>{r['ret_7d']:+.1f}%</code>)\n"
                f"   🎯 Продавать на: <code>${fmt_price(r['sell_tp1'])}</code> / <code>${fmt_price(r['sell_tp2'])}</code>\n"
                f"   🛑 Стоп: <code>${fmt_price(r['sl'])}</code> | 📈 RSI: <b>{r['rsi_1d']}</b> — {html.escape(r['rsi_note'])}\n"
                f"   💡 Почему так: {html.escape(r['reasons'])}"
            )
    send_telegram_chunks("\n\n".join(msg_lines))


if __name__ == "__main__":
    main()
