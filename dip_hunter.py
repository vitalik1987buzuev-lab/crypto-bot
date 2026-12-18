import os
import html
import logging
from datetime import datetime
import requests
import pandas as pd
import yfinance as yf
import pandas_ta_classic as ta

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)

# --- НАСТРОЙКИ ---
CMC_API_KEY = os.environ.get("CMC_API_KEY")
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")

REQUEST_TIMEOUT = 15

BLACKLIST = {
    "USDT", "USDC", "DAI", "BUSD", "TUSD", "USDD", "FDUSD", "USDE",
    "PYUSD", "RLUSD", "USD1", "USDS", "USDG", "EURC", "XAUT", "WBTC", "WETH"
}

# --- ПАРАМЕТРЫ СТРАТЕГИИ ---
RSI_MAX_1D = 42           # RSI на 1D ниже 42 — зона перепроданности
RSI_MIN_15M = 30          # RSI на 15m от 30
RSI_MAX_15M = 42          # до 42
STOP_LOSS_PCT = 0.05      # стоп-лосс 5%
TAKE_PROFIT_PCT = 0.07    # тейк-профит 7%
RISK_PER_TRADE_PCT = 2.0  # риск на сделку 2% от депозита
DEPOSIT_USD = 10          # депозит в USDT

session = requests.Session()


def smart_round(value: float) -> float:
    """Адаптивное округление в зависимости от цены монеты"""
    if value >= 100:
        return round(value, 2)
    elif value >= 1:
        return round(value, 4)
    elif value >= 0.01:
        return round(value, 6)
    return round(value, 8)


def get_top_candidates() -> list[str]:
    if not CMC_API_KEY:
        logging.error("Не задан CMC_API_KEY!")
        return []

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

        candidates = []
        for coin in data.get("data", []):
            symbol = coin["symbol"]
            if symbol in BLACKLIST:
                continue
            price = coin.get("quote", {}).get("USD", {}).get("price") or 0
            # Отсекаем стейблкоины, не попавшие в черный список
            if 0.95 <= price <= 1.05 or price <= 0:
                continue
            candidates.append(symbol)
        return candidates
    except requests.RequestException as e:
        logging.error(f"Ошибка запроса к CoinMarketCap: {e}")
        return []


def fetch_batch_history(symbols: list[str], period: str, interval: str) -> dict[str, pd.Series]:
    """Скачивает цены закрытия сразу для списка монет (быстрее одиночных запросов)"""
    tickers = [f"{s}-USD" for s in symbols]
    closes_map = {}

    # Разбиваем на чанки по 50 тикеров для стабильности Yahoo Finance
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
                ticker_key = f"{s}-USD"
                if len(chunk) == 1:
                    series = df["Close"].dropna()
                elif ticker_key in df.columns.get_level_values(0):
                    series = df[ticker_key]["Close"].dropna()
                else:
                    continue

                if len(series) >= 50:
                    closes_map[s] = series
        except Exception as e:
            logging.warning(f"Ошибка загрузки чанка {interval}: {e}")

    return closes_map


def analyze_market(symbols: list[str]) -> tuple[list, list]:
    logging.info(f"Загрузка 1D свечей для {len(symbols)} монет...")
    daily_closes = fetch_batch_history(symbols, period="3mo", interval="1d")

    # Фильтруем по 1D RSI ДО загрузки 15m данных — экономим 80% запросов!
    oversold_1d = {}
    for symbol, close_1d in daily_closes.items():
        rsi_series = ta.rsi(close_1d, length=14)
        if rsi_series is None or rsi_series.empty:
            continue
        rsi_1d = rsi_series.iloc[-1]
        if pd.notna(rsi_1d) and rsi_1d < RSI_MAX_1D:
            oversold_1d[symbol] = round(float(rsi_1d), 1)

    if not oversold_1d:
        return [], []

    logging.info(f"Найдено {len(oversold_1d)} перепроданных на 1D. Загрузка 15m свечей...")
    m15_closes = fetch_batch_history(list(oversold_1d.keys()), period="5d", interval="15m")

    confirmed = []
    watch = []

    for symbol, rsi_1d in oversold_1d.items():
        close_15m = m15_closes.get(symbol)
        if close_15m is None:
            continue

        rsi_series = ta.rsi(close_15m, length=14)
        sma_series = ta.sma(close_15m, length=20)
        if rsi_series is None or sma_series is None or len(rsi_series) < 2:
            continue

        rsi_15m = rsi_series.iloc[-1]
        rsi_15m_prev = rsi_series.iloc[-2]
        sma20 = sma_series.iloc[-1]
        price = float(close_15m.iloc[-1])

        if pd.isna(rsi_15m) or pd.isna(rsi_15m_prev) or pd.isna(sma20):
            continue

        rsi_15m = round(float(rsi_15m), 1)
        rsi_15m_prev = round(float(rsi_15m_prev), 1)

        if not (RSI_MIN_15M <= rsi_15m <= RSI_MAX_15M):
            continue

        entry = smart_round(price * 0.995)
        stop = smart_round(entry * (1 - STOP_LOSS_PCT))
        target = smart_round(entry * (1 + TAKE_PROFIT_PCT))

        risk_usd = DEPOSIT_USD * RISK_PER_TRADE_PCT / 100
        position_usd = min(risk_usd / STOP_LOSS_PCT, DEPOSIT_USD * 0.3)
        qty = round(position_usd / entry, 4) if entry > 0 else 0

        trend_up = (price > float(sma20)) or (rsi_15m > rsi_15m_prev)

        item = {
            "symbol": symbol,
            "price": smart_round(price),
            "entry": entry,
            "stop": stop,
            "target": target,
            "rsi_1d": rsi_1d,
            "rsi_15m": rsi_15m,
            "rsi_15m_prev": rsi_15m_prev,
            "position_usd": round(position_usd, 2),
            "qty": qty,
            "risk_usd": round(risk_usd, 2)
        }

        if trend_up and rsi_15m > rsi_15m_prev:
            if rsi_15m_prev < 30 <= rsi_15m:
                item["status"] = "🚀 СКОРО ПОЙДЁТ К ВЕРХУ (RSI 15m пересёк 30 вверх)"
            else:
                item["status"] = "🚀 СКОРО ПОЙДЁТ К ВЕРХУ (RSI 15m растёт, тренд вверх)"
            confirmed.append(item)
        else:
            item["status"] = "🟢 ОТСКОК (ждём подтверждения разворота)"
            watch.append(item)

    return confirmed, watch


def send_msg(text: str) -> None:
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        logging.error("Не заданы TELEGRAM_TOKEN или TELEGRAM_CHAT_ID!")
        return

    chat_ids = [cid.strip() for cid in TELEGRAM_CHAT_ID.split(",") if cid.strip()]
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"

    # Защита от превышения лимита Telegram в 4096 символов
    if len(text) > 4000:
        text = text[:3950] + "\n\n...<i>(часть списка обрезана из-за лимита длины)</i>"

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
    candidates = get_top_candidates()
    if not candidates:
        send_msg("❌ Ошибка получения данных с CoinMarketCap.")
        return

    confirmed, watch = analyze_market(candidates)
    now_str = datetime.now().strftime("%d.%m %H:%M")

    lines = [f"🎯 <b>ОХОТНИК ЗА ОТСКОКАМИ</b> 🎯\n📅 {now_str}\n"]

    if confirmed:
        lines.append("🚀 <b>СКОРО ПОЙДЁТ К ВЕРХУ:</b>\n")
        for s in confirmed[:5]:
            sym = html.escape(s["symbol"])
            lines.append(
                f"🪙 <b>{sym}</b>\n"
                f"   {s['status']}\n"
                f"   💰 Текущая цена: ${s['price']}\n"
                f"   🛒 Цена покупки (лимит): ${s['entry']}\n"
                f"   🎯 Тейк-профит: ${s['target']} (+{TAKE_PROFIT_PCT*100:.0f}%)\n"
                f"   🛑 Стоп-лосс: ${s['stop']} (-{STOP_LOSS_PCT*100:.0f}%)\n"
                f"   📊 RSI: 1D {s['rsi_1d']} | 15m {s['rsi_15m']} (было {s['rsi_15m_prev']})\n"
                f"   💵 <b>Сумма покупки: ${s['position_usd']}</b> (~{s['qty']} монет)\n"
                f"   ⚠️ Риск: ${s['risk_usd']}\n"
            )

    if watch:
        lines.append("🟢 <b>ОТСКОК (ждём подтверждения):</b>\n")
        for s in watch[:5]:
            sym = html.escape(s["symbol"])
            lines.append(
                f"🪙 <b>{sym}</b>\n"
                f"   💰 Цена: ${s['price']} | RSI 1D: {s['rsi_1d']} | RSI 15m: {s['rsi_15m']}\n"
                f"   🛒 Лимит: ${s['entry']} | 🎯 Тейк: ${s['target']} | 🛑 Стоп: ${s['stop']}\n"
                f"   💵 Сумма: ${s['position_usd']} (~{s['qty']} монет)\n"
            )

    if not confirmed and not watch:
        lines.append("⚪ <b>Сигналов на отскок нет.</b>\nНет монет с RSI 1D < 42 и RSI 15m в зоне 30–42.\n")

    lines.append("⚠️ <i>Это не гарантия. Всегда ставьте стоп-лосс!</i>")
    send_msg("\n".join(lines))


if __name__ == "__main__":
    main()

