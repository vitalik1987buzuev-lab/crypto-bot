import os
import csv
import html
import json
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

# --- НАСТРОЙКИ ---
CMC_API_KEY = os.environ.get("CMC_API_KEY", "").strip()
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
TOP_N = int(os.environ.get("TOP_N", "80"))
MAX_SIGNALS = int(os.environ.get("MAX_SIGNALS", "12"))

BINANCE_BASE = "https://api.binance.com"
CMC_URL = "https://pro-api.coinmarketcap.com/v1/cryptocurrency/listings/latest"

BLACKLIST = {
    "USDT", "USDC", "DAI", "BUSD", "TUSD", "USDD", "FDUSD", "USDE",
    "PYUSD", "RLUSD", "USD1", "USDS", "USDG", "EURC", "XAUT", "PAXG", "WBTC", "WETH"
}

session = requests.Session()
session.headers.update({"User-Agent": "gh-crypto-scanner/2.0"})


def fmt_price(p: float) -> str:
    if p < 0.001:
        return f"{p:.6f}"
    if p < 0.01:
        return f"{p:.5f}"
    if p < 1:
        return f"{p:.4f}"
    return f"{p:.2f}"


def get_cmc_universe(limit: int = 250) -> dict[str, str]:
    if not CMC_API_KEY:
        logging.warning("CMC_API_KEY не задан — используем базовый список.")
        return {
            "BTC": "Bitcoin", "ETH": "Ethereum", "SOL": "Solana", "BNB": "BNB",
            "XRP": "XRP", "ADA": "Cardano", "AVAX": "Avalanche", "LINK": "Chainlink",
            "DOGE": "Dogecoin", "SUI": "Sui", "TON": "Toncoin", "NEAR": "NEAR Protocol"
        }

    params = {
        "start": "1",
        "limit": str(limit),
        "convert": "USD",
        "sort": "market_cap",
        "sort_dir": "desc",
        "volume_24h_min": "10000000",
    }
    headers = {"X-CMC_PRO_API_KEY": CMC_API_KEY}
    resp = session.get(CMC_URL, headers=headers, params=params, timeout=15)
    resp.raise_for_status()
    payload = resp.json()

    universe = {}
    for coin in payload.get("data", []):
        sym = coin["symbol"].upper()
        if sym in BLACKLIST:
            continue
        price = (coin.get("quote", {}).get("USD", {}).get("price")) or 0
        if price <= 0 or 0.95 <= price <= 1.05:
            continue
        universe[sym] = coin["name"]
    return universe


def get_binance_usdt_symbols() -> set[str]:
    resp = session.get(f"{BINANCE_BASE}/api/v3/exchangeInfo", timeout=15)
    resp.raise_for_status()
    data = resp.json()
    symbols = set()
    for item in data.get("symbols", []):
        if (
            item.get("quoteAsset") == "USDT"
            and item.get("status") == "TRADING"
            and item.get("isSpotTradingAllowed")
        ):
            symbols.add(item["baseAsset"].upper())
    return symbols


def fetch_klines(symbol: str, interval: str, limit: int = 240) -> pd.DataFrame | None:
    try:
        resp = session.get(
            f"{BINANCE_BASE}/api/v3/klines",
            params={"symbol": f"{symbol}USDT", "interval": interval, "limit": limit},
            timeout=10,
        )
        if resp.status_code != 200:
            return None
        rows = resp.json()
        if not rows or len(rows) < 60:
            return None
        df = pd.DataFrame(rows, columns=[
            "open_time", "open", "high", "low", "close", "volume",
            "close_time", "quote_vol", "trades", "taker_base", "taker_quote", "ignore"
        ])
        for col in ("open", "high", "low", "close", "volume", "quote_vol"):
            df[col] = df[col].astype(float)
        return df
    except requests.RequestException:
        return None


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
    rs = gain / loss.replace(0, np.nan)
    rsi = 100 - (100 / (1 + rs))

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


def score_coin(sym: str, name: str, d1: dict, h1: dict | None, btc_d1: dict) -> dict:
    score = 0.0
    reasons = []

    btc_bull = btc_d1["price"] > btc_d1["ema50"]
    rs_7d = d1["ret_7d"] - btc_d1["ret_7d"]
    rs_30d = d1["ret_30d"] - btc_d1["ret_30d"]

    # 1. Тренд 1D (до 35 баллов)
    if d1["price"] > d1["ema20"] > d1["ema50"]:
        score += 20
        reasons.append("EMA20>50")
    if d1["price"] > d1["ema200"]:
        score += 15
        reasons.append(">EMA200")

    # 2. Относительная сила к BTC (до 25 баллов)
    if rs_7d > 5:
        score += 15
        reasons.append(f"RS7d +{rs_7d:.1f}%")
    elif rs_7d > 0:
        score += 7
    if rs_30d > 10:
        score += 10

    # 3. Импульс и пробой (до 25 баллов)
    if 50 <= d1["rsi"] <= 72:
        score += 12
    elif 40 <= d1["rsi"] < 50:
        score += 6
    if d1["breakout_20d"]:
        score += 13
        reasons.append("Пробой 20D")

    # 4. Объём (до 15 баллов)
    if d1["vol_ratio"] >= 1.8:
        score += 15
        reasons.append(f"Объём x{d1['vol_ratio']:.1f}")
    elif d1["vol_ratio"] >= 1.3:
        score += 8

    # 5. Подтверждение 1H и режим BTC
    if h1 and h1["price"] > h1["ema50"]:
        score += 5
    if not btc_bull:
        score -= 15
        reasons.append("BTC риск-офф")

    atr = max(d1["atr"], d1["price"] * 0.005)
    sl = max(0.0, d1["price"] - 1.5 * atr)
    risk = max(d1["price"] - sl, d1["price"] * 0.01)
    tp1 = d1["price"] + 2.0 * risk
    tp2 = d1["price"] + 3.5 * risk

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
        "reasons": ", ".join(reasons) or "базовый",
    }


def write_github_outputs(btc_regime: str, top_picks: list[dict], overheated: list[dict]) -> None:
    out_dir = Path("reports")
    out_dir.mkdir(exist_ok=True)
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    payload = {
        "generated_at": now_iso,
        "btc_regime": btc_regime,
        "top_picks": top_picks,
        "overheated": overheated,
    }
    (out_dir / "latest.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )

    lines = [
        f"# Отчёт крипто-сканера ({now_iso})",
        f"- **Режим BTC:** `{btc_regime}`",
        "",
        "## Топ сетапов (Multi-Factor Score 0–100)",
        "| # | Монета | Балл | Цена | RS 7d к BTC | Объём x | RSI 1D | Стоп (SL) | Цель 1 (TP1) | Сигналы |",
        "|---:|---|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for i, r in enumerate(top_picks, 1):
        lines.append(
            f"| {i} | **{r['symbol']}** | {r['score']} | {fmt_price(r['price'])} | "
            f"{r['rs_7d']:+.1f}% | {r['vol_ratio']:.1f} | {r['rsi_1d']} | "
            f"{fmt_price(r['sl'])} | {fmt_price(r['tp1'])} | {r['reasons']} |"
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


def append_signal_tracker(btc_regime: str, top_picks: list[dict]) -> None:
    out_dir = Path("reports")
    out_dir.mkdir(exist_ok=True)
    tracker_path = out_dir / "tracker.csv"
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    is_new = not tracker_path.exists()

    with open(tracker_path, "a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if is_new:
            writer.writerow([
                "timestamp_utc", "btc_regime", "symbol", "score",
                "entry", "sl", "tp1", "tp2", "rs_7d", "vol_ratio", "reasons"
            ])
        for r in top_picks:
            writer.writerow([
                now_iso, btc_regime, r["symbol"], r["score"],
                r["price"], r["sl"], r["tp1"], r["tp2"],
                r["rs_7d"], r["vol_ratio"], r["reasons"]
            ])


def send_telegram_chunks(text: str) -> None:
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        logging.info("Telegram не настроен — пропускаем отправку.")
        return
    chat_ids = [c.strip() for c in TELEGRAM_CHAT_ID.split(",") if c.strip()]
    chunks = [text[i:i + 3800] for i in range(0, len(text), 3800)]
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"

    for cid in chat_ids:
        for ch in chunks:
            try:
                resp = session.post(
                    url,
                    json={"chat_id": cid, "text": ch, "parse_mode": "HTML"},
                    timeout=15
                )
                resp.raise_for_status()
            except requests.RequestException as e:
                logging.error(f"Ошибка Telegram для {cid}: {e}")


def main() -> None:
    universe = get_cmc_universe(250)
    binance_syms = get_binance_usdt_symbols()
    candidates = [s for s in universe if s in binance_syms][:TOP_N]

    btc_df = fetch_klines("BTC", "1d", 240)
    if btc_df is None:
        logging.error("Не удалось загрузить BTC 1D")
        return
    btc_d1 = compute_indicators(btc_df)
    btc_regime = "БЫЧИЙ (>EMA50)" if btc_d1["price"] > btc_d1["ema50"] else "РИСК-ОФФ (<EMA50)"

    scored = []
    overheated = []

    for sym in candidates:
        df_1d = fetch_klines(sym, "1d", 240)
        if df_1d is None:
            continue
        d1 = compute_indicators(df_1d)
        if d1["rsi"] >= 78:
            overheated.append({"symbol": sym, "rsi_1d": round(d1["rsi"], 1)})
        df_1h = fetch_klines(sym, "1h", 120)
        h1 = compute_indicators(df_1h) if df_1h is not None else None
        scored.append(score_coin(sym, universe[sym], d1, h1, btc_d1))

    scored.sort(key=lambda x: x["score"], reverse=True)
    top_picks = scored[:MAX_SIGNALS]

    write_github_outputs(btc_regime, top_picks, overheated)
    append_signal_tracker(btc_regime, top_picks)

    msg_lines = [
        f"<b>Крипто-сканер (Multi-Factor)</b> — {html.escape(btc_regime)}",
        f"BTC: <code>{fmt_price(btc_d1['price'])}</code> | 7d: <code>{btc_d1['ret_7d']:+.1f}%</code>",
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
