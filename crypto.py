import os
import html
import logging
from datetime import datetime
import requests
import pandas as pd
import yfinance as yf
import pandas_ta_classic as ta
import nltk
from nltk.sentiment.vader import SentimentIntensityAnalyzer
from tradingview_ta import TA_Handler, Interval

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)

# Загрузка словаря VADER при необходимости
try:
    nltk.data.find("sentiment/vader_lexicon.zip")
except LookupError:
    try:
        nltk.download("vader_lexicon", quiet=True)
    except Exception as e:
        logging.warning(f"Не удалось скачать vader_lexicon: {e}")

# --- НАСТРОЙКИ ---
CMC_API_KEY = os.environ.get("CMC_API_KEY")
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")

REQUEST_TIMEOUT = 15

BLACKLIST = {
    "USDT", "USDC", "DAI", "BUSD", "TUSD", "USDD", "FDUSD", "USDE",
    "PYUSD", "RLUSD", "USD1", "USDS", "USDG", "EURC", "XAUT", "WBTC", "WETH"
}

try:
    sia = SentimentIntensityAnalyzer()
except Exception:
    sia = None

session = requests.Session()


def format_price(price: float) -> str:
    if price < 0.001:
        return f"{price:.6f}"
    elif price < 0.01:
        return f"{price:.5f}"
    elif price < 1:
        return f"{price:.4f}"
    return f"{price:.2f}"


def get_rsi_text(rsi: float) -> str:
    if rsi < 30:
        return "перепродано (возможен отскок)"
    elif rsi < 40:
        return "близко к перепроданности"
    elif rsi < 60:
        return "нейтрально (есть куда расти)"
    elif rsi < 70:
        return "близко к перекупленности"
    return "перекуплено (риск падения)"


def get_tv_text(tv: str | None) -> str:
    mapping = {
        "BUY": "покупка (подтверждает)",
        "STRONG_BUY": "сильная покупка (подтверждает)",
        "SELL": "продажа (не подтверждает)",
        "STRONG_SELL": "сильная продажа (не подтверждает)",
        "NEUTRAL": "нейтрально (не мешает)"
    }
    return mapping.get(tv, "нет данных")


def get_top_candidates() -> dict[str, str]:
    """Возвращает словарь {symbol: coin_name} топ-250 монет"""
    if not CMC_API_KEY:
        logging.error("Не задан CMC_API_KEY!")
        return {}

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
        data = resp.json()

        candidates = {}
        for coin in data.get("data", []):
            sym = coin["symbol"]
            if sym in BLACKLIST:
                continue
            price = coin.get("quote", {}).get("USD", {}).get("price") or 0
            if 0.95 <= price <= 1.05 or price <= 0:
                continue
            candidates[sym] = coin["name"]
        return candidates
    except requests.RequestException as e:
        logging.error(f"Ошибка CoinMarketCap: {e}")
        return {}


def fetch_batch_closes(symbols: list[str], period: str, interval: str) -> dict[str, pd.Series]:
    """Пакетная загрузка цен закрытия для ускорения анализа"""
    tickers = [f"{s}-USD" for s in symbols]
    result = {}
    chunk_size = 50

    for i in range(0, len(tickers), chunk_size):
        chunk = tickers[i:i + chunk_size]
        try:
            df = yf.download(
                tickers=chunk,
                period=period,
                interval=interval,
                group_by="ticker",
                progress=False,
                threads=True
            )
            if df.empty:
                continue

            for s in symbols[i:i + chunk_size]:
                t_key = f"{s}-USD"
                if len(chunk) == 1:
                    series = df["Close"].dropna()
                elif t_key in df.columns.get_level_values(0):
                    series = df[t_key]["Close"].dropna()
                else:
                    continue

                if len(series) >= 55:
                    result[s] = series
        except Exception as e:
            logging.warning(f"Ошибка скачивания чанка {interval}: {e}")

    return result


def analyze_stage1(symbols: list[str]) -> tuple[list, list, list]:
    """Дневной анализ: отбор трендовых, донных и перекупленных монет"""
    logging.info(f"Stage 1: Загрузка 1D графиков для {len(symbols)} монет...")
    daily_closes = fetch_batch_closes(symbols, period="3mo", interval="1d")

    trend_candidates = []
    dip_candidates = []
    sell_list = []

    for symbol, close_d in daily_closes.items():
        sma50_s = ta.sma(close_d, length=50)
        rsi_s = ta.rsi(close_d, length=14)
        macd_df = ta.macd(close_d, fast=12, slow=26, signal=9)

        if sma50_s is None or rsi_s is None or macd_df is None:
            continue

        price = float(close_d.iloc[-1])
        sma50 = sma50_s.iloc[-1]
        rsi = rsi_s.iloc[-1]
        macd_val = macd_df["MACD_12_26_9"].iloc[-1]
        macd_sig = macd_df["MACDs_12_26_9"].iloc[-1]

        if pd.isna(sma50) or pd.isna(rsi) or pd.isna(macd_val) or pd.isna(macd_sig):
            continue
        if rsi > 90:
            continue

        trend_up = price > float(sma50)
        macd_bullish = float(macd_val) >= float(macd_sig)

        if trend_up and rsi < 60 and macd_bullish:
            trend_candidates.append({
                "symbol": symbol,
                "price": price,
                "rsi": float(rsi),
                "type": "trend"
            })
        elif not trend_up and rsi < 35:
            dip_candidates.append({
                "symbol": symbol,
                "price": price,
                "rsi": float(rsi),
                "type": "dip"
            })
        elif rsi > 70:
            sell_list.append({"symbol": symbol, "rsi": float(rsi)})

    return trend_candidates, dip_candidates, sell_list


def check_intraday_stage2(candidates: list[dict]) -> list[dict]:
    """Проверка 15m и 1h трендов только для отобранных кандидатов"""
    if not candidates:
        return []

    symbols = [c["symbol"] for c in candidates]
    logging.info(f"Stage 2: Проверка 15m и 1h для {len(symbols)} кандидатов...")

    closes_15m = fetch_batch_closes(symbols, period="5d", interval="15m")
    closes_1h = fetch_batch_closes(symbols, period="1mo", interval="1h")

    passed = []
    for coin in candidates:
        sym = coin["symbol"]
        c_15m = closes_15m.get(sym)
        c_1h = closes_1h.get(sym)
        if c_15m is None or c_1h is None:
            continue

        sma_15m = ta.sma(c_15m, length=50)
        sma_1h = ta.sma(c_1h, length=50)
        if sma_15m is None or sma_1h is None:
            continue

        if pd.isna(sma_15m.iloc[-1]) or pd.isna(sma_1h.iloc[-1]):
            continue

        trend_m_up = float(c_15m.iloc[-1]) > float(sma_15m.iloc[-1])
        trend_h_up = float(c_1h.iloc[-1]) > float(sma_1h.iloc[-1])

        if coin["type"] == "trend" and trend_h_up and trend_m_up:
            passed.append(coin)
        elif coin["type"] == "dip" and trend_m_up:
            passed.append(coin)

    return passed


def check_negative_news(symbol: str, coin_name: str) -> bool:
    """Возвращает True, если по конкретной монете найден сильный негатив в англоязычных новостях"""
    if not sia:
        return False

    try:
        resp = session.get(
            "https://cryptocurrency.cv/api/news",
            params={"ticker": symbol, "lang": "en"},
            timeout=5
        )
        if resp.status_code != 200:
            return False

        articles = resp.json().get("articles", [])
        relevant_scores = []

        sym_upper = symbol.upper()
        name_lower = coin_name.lower()

        for art in articles:
            title = art.get("title", "")
            desc = art.get("description", "")
            full_text = f"{title} {desc}"

            # Проверяем, что новость действительно о монете, а не общий спам из ленты
            if sym_upper in full_text.upper() or name_lower in full_text.lower():
                score = sia.polarity_scores(title)["compound"]
                relevant_scores.append(score)

        if not relevant_scores:
            return False

        avg_sentiment = sum(relevant_scores) / len(relevant_scores)
        return avg_sentiment < -0.3
    except Exception:
        return False


def get_tradingview_rating(symbol: str) -> str | None:
    try:
        handler = TA_Handler(
            symbol=f"{symbol}USDT",
            screener="crypto",
            exchange="BINANCE",
            interval=Interval.INTERVAL_1_DAY
        )
        return handler.get_analysis().summary.get("RECOMMENDATION")
    except Exception:
        return None


def send_msg(text: str) -> None:
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        logging.error("Не заданы TELEGRAM_TOKEN или TELEGRAM_CHAT_ID!")
        return

    chat_ids = [cid.strip() for cid in TELEGRAM_CHAT_ID.split(",") if cid.strip()]
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"

    if len(text) > 4000:
        text = text[:3950] + "\n\n...<i>(сообщение обрезано из-за лимита Telegram)</i>"

    for chat_id in chat_ids:
        try:
            resp = session.post(
                url,
                json={"chat_id": chat_id, "text": text, "parse_mode": "HTML"},
                timeout=REQUEST_TIMEOUT
            )
            resp.raise_for_status()
            logging.info(f"Отчет отправлен в чат {chat_id}")
        except requests.RequestException as e:
            logging.error(f"Ошибка отправки для {chat_id}: {e}")


def main():
    candidates_map = get_top_candidates()
    if not candidates_map:
        send_msg("❌ Ошибка получения данных с CoinMarketCap.")
        return

