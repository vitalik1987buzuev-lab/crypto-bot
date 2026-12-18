import os
import csv
import html
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
import pandas as pd
import requests

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)

CMC_API_KEY = os.environ.get("CMC_API_KEY", "").strip()
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()

REQUEST_TIMEOUT = 15
TOP_N = int(os.environ.get("TOP_N", "80"))
DEPOSIT_USD = float(os.environ.get("DEPOSIT_USD", "10"))
RISK_PER_TRADE_PCT = float(os.environ.get("RISK_PER_TRADE_PCT", "2.0"))

BINANCE_BASE = "https://api.binance.com"
BLACKLIST = {
    "USDT", "USDC", "DAI", "BUSD", "TUSD", "USDD", "FDUSD", "USDE",
    "PYUSD", "RLUSD", "USD1", "USDS", "USDG", "EURC", "XAUT", "PAXG", "WBTC", "WETH"
}

session = requests.Session()
session.headers.update({"User-Agent": "crypto-bot-github/3.0"})


def fmt_price(value: float) -> str:
    if value < 0.001:
        return f"{value:.6f}"
    if value < 0.01:
        return f"{value:.5f}"
    if value < 1:
        return f"{value:.4f}"
    return f"{value:.2f}"


def get_top_candidates() -> dict[str, str]:
    if not CMC_API_KEY:
        logging.warning("CMC_API_KEY не задан — используем базовый список.")
        return {
            "BTC": "Bitcoin", "ETH": "Ethereum", "SOL": "Solana",
            "BNB": "BNB", "XRP": "XRP", "LINK": "Chainlink", "AVAX": "Avalanche"
        }

    url = "https://pro-api.coinmarketcap.com/v1/cryptocurrency/listings/latest"
    params = {
        "start": "1",
        "limit": "250",
        "convert": "USD",
        "sort": "market_cap",
        "sort_dir": "desc",
        "volume_24h_min": "10000000"
    }
    headers = {"X-CMC_PRO_API_KEY": CMC_API_KEY}

    try:
        resp = session.get(url, headers=headers, params=params, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        result = {}
        for coin in resp.json().get("data", []):
            sym = coin["symbol"].upper()
            if sym in BLACKLIST:
                continue
            price = (coin.get("quote", {}).get("USD", {}).get("price")) or 0
            if price <= 0 or 0.95 <= price <= 1.05:
                continue
            result[sym] = coin["name"]
        return result
    except requests.RequestException as e:
        logging.error(f"Ошибка CoinMarketCap: {e}")
        return {}


def get_binance_symbols() -> set[str]:
    resp = session.get(f"{BINANCE_BASE}/api/v3/exchangeInfo", timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    return {
        s["baseAsset"].upper()
        for s in resp.json().get("symbols", [])
        if s.get("quoteAsset") == "USDT" and s.get("status") == "TRADING"
    }


def fetch_klines(symbol: str, interval: str, limit: int = 220) -> pd.DataFrame | None:
    try:
        resp = session.get(
            f"{BINANCE_BASE}/api/v3/klines",
            params={"symbol": f"{symbol}USDT", "interval": interval, "limit": limit},
            timeout=10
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


def calc_metrics(df: pd.DataFrame) -> dict:
    close = df["close"]
    high = df["high"]
    low = df["low"]
    vol = df["volume"]

    ema20 = close.ewm(span=20, adjust=False).mean()
    ema50 = close.ewm(span=50, adjust=False).mean()

    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    rsi = 100 - (100 / (1 + gain / loss.replace(0, np.nan)))

    tr = pd.concat([
        high - low,
        (high - close.shift(1)).abs(),
        (low - close.shift(1)).abs()
    ], axis=1).max(axis=1)
    atr = tr.ewm(span=14, adjust=False).mean()

    vol_ratio = float(vol.iloc[-1] / vol.rolling(20).mean().iloc[-1]) if vol.rolling(20).mean().iloc[-1] > 0 else 1.0
    ret_7d = float((close.iloc[-1] / close.iloc[-8] - 1) * 100) if len(close) > 8 else 0.0
    high_20 = float(high.iloc[-21:-1].max())
    price = float(close.iloc[-1])

    return {
        "price": price,
        "ema20": float(ema20.iloc[-1]),
        "ema50": float(ema50.iloc[-1]),
        "rsi": float(rsi.iloc[-1]),
        "atr": float(atr.iloc[-1]),
        "vol_ratio": vol_ratio,
        "ret_7d": ret_7d,
        "breakout_20d": price > high_20,
    }


def score_setup(sym: str, name: str, d1: dict, m15: dict | None, btc_d1: dict) -> dict:
