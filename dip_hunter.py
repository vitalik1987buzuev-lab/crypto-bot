import requests
import pandas as pd
import yfinance as yf
import pandas_ta_classic as ta
import warnings
import os
from datetime import datetime

warnings.filterwarnings('ignore')

# --- НАСТРОЙКИ ---
CMC_API_KEY = os.environ.get("CMC_API_KEY")
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")

headers = {"X-CMC_PRO_API_KEY": CMC_API_KEY}

BLACKLIST = ["USDT", "USDC", "DAI", "BUSD", "TUSD", "USDD", "FDUSD", "USDE", "PYUSD", "RLUSD",
             "USD1", "USDS", "USDG", "EURC", "XAUT", "WBTC", "WETH"]

# --- ПАРАМЕТРЫ СТРАТЕГИИ ---
RSI_MAX_1D = 42          # RSI на 1D ниже 42 — зона перепроданности
RSI_MIN_15M = 30         # RSI на 15m от 30
RSI_MAX_15M = 42         # до 42
STOP_LOSS_PCT = 0.05     # стоп-лосс 5%
TAKE_PROFIT_PCT = 0.07   # тейк-профит 7%
RISK_PER_TRADE_PCT = 2.0 # риск на сделку 2% от депозита

# ⚠️ ИЗМЕНИТЕ ПОД СЕБЯ: сколько у вас USDT на депозите
DEPOSIT_USD = 10         # например, 10 или 28


def get_top_candidates():
    url = "https://pro-api.coinmarketcap.com/v1/cryptocurrency/listings/latest"
    params = {
        "start": "1", "limit": "250", "convert": "USD",
        "sort": "market_cap", "sort_dir": "desc",
        "volume_24h_min": "10000000"
    }
    try:
        response = requests.get(url, headers=headers, params=params)
        data = response.json()
        candidates = []
        for coin in data["data"]:
            if coin["symbol"] in BLACKLIST:
                continue
            price = coin["quote"]["USD"]["price"]
            if 0.95 <= price <= 1.05:
                continue
            candidates.append({"symbol": coin["symbol"], "price": round(price, 6)})
        return pd.DataFrame(candidates)
    except Exception:
        return pd.DataFrame()


def analyze_rsi(symbol):
    try:
        ticker = yf.Ticker(f"{symbol}-USD")

        # 1D
        hist_d = ticker.history(period="3mo", interval="1d")
        if len(hist_d) < 50:
            return None
        rsi_1d = ta.rsi(hist_d['Close'], length=14).iloc[-1]

        # 1H
        hist_h = ticker.history(period="1mo", interval="1h")
        if len(hist_h) < 50:
            return None
        rsi_1h = ta.rsi(hist_h['Close'], length=14).iloc[-1]

        # 15m
        hist_m = ticker.history(period="5d", interval="15m")
        if len(hist_m) < 50:
            return None

        rsi_series = ta.rsi(hist_m['Close'], length=14)
        rsi_15m = rsi_series.iloc[-1]
        rsi_15m_prev = rsi_series.iloc[-2] if len(rsi_series) > 1 else rsi_15m

        sma20 = ta.sma(hist_m['Close'], length=20).iloc[-1]
        price = hist_m['Close'].iloc[-1]

        # Признак разворота: цена выше SMA20 или RSI растёт
        trend_up = (price > sma20) or (rsi_15m > rsi_15m_prev)

        return {
            "price": price,
            "rsi_1d": round(rsi_1d, 1),
            "rsi_1h": round(rsi_1h, 1),
            "rsi_15m": round(rsi_15m, 1),
            "rsi_15m_prev": round(rsi_15m_prev, 1),
            "trend_up": trend_up
        }
    except Exception:
        return None


def send_msg(text):
    chat_ids = TELEGRAM_CHAT_ID.split(",")
    for chat_id in chat_ids:
        try:
            requests.post(
                f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
                json={"chat_id": chat_id.strip(), "text": text, "parse_mode": "HTML"}
            )
        except Exception as e:
            print(f"Ошибка отправки для {chat_id}: {e}")


# --- ОСНОВНАЯ ПРОГРАММА ---
df_market = get_top_candidates()
confirmed = []   # 🚀 скоро пойдёт к верху
watch = []       # 🟢 отскок, ждём подтверждения

if not df_market.empty:
    for _, row in df_market.iterrows():
        symbol = row['symbol']
        data = analyze_rsi(symbol)
        if not data:
            continue

        # Условие: RSI 1D < 42 и RSI 15m в зоне 30–42
        if data['rsi_1d'] < RSI_MAX_1D and RSI_MIN_15M <= data['rsi_15m'] <= RSI_MAX_15M:
            price = data['price']
            entry = round(price * 0.995, 6)
            stop = round(entry * (1 - STOP_LOSS_PCT), 6)
            target = round(entry * (1 + TAKE_PROFIT_PCT), 6)

            risk_usd = DEPOSIT_USD * RISK_PER_TRADE_PCT / 100
            position_usd = risk_usd / STOP_LOSS_PCT
            position_usd = min(position_usd, DEPOSIT_USD * 0.3)  # не более 30% депозита
            qty = round(position_usd / entry, 4) if entry > 0 else 0

            item = {
                "symbol": symbol,
                "price": price,
                "entry": entry,
                "stop": stop,
                "target": target,
                "rsi_1d": data['rsi_1d'],
                "rsi_15m": data['rsi_15m'],
                "rsi_15m_prev": data['rsi_15m_prev'],
                "position_usd": round(position_usd, 2),
                "qty": qty,
                "risk_usd": round(risk_usd, 2)
            }

            # Классификация сигнала
            if data['trend_up'] and data['rsi_15m'] > data['rsi_15m_prev']:
                if data['rsi_15m_prev'] < 30 <= data['rsi_15m']:
                    item["status"] = "🚀 СКОРО ПОЙДЁТ К ВЕРХУ (RSI 15m пересёк 30 вверх)"
                else:
                    item["status"] = "🚀 СКОРО ПОЙДЁТ К ВЕРХУ (RSI 15m растёт, тренд вверх)"
                confirmed.append(item)
            else:
                item["status"] = "🟢 ОТСКОК (ждём подтверждения разворота)"
                watch.append(item)

    # --- ФОРМИРУЕМ СООБЩЕНИЕ ---
    message = f"🎯 <b>ОХОТНИК ЗА ОТСКОКАМИ</b> 🎯\n📅 {datetime.now().strftime('%d.%m %H:%M')}\n\n"

    if confirmed:
        message += "🚀 <b>СКОРО ПОЙДЁТ К ВЕРХУ:</b>\n\n"
        for s in confirmed[:5]:
            message += f"🪙 <b>{s['symbol']}</b>\n"
            message += f"   {s['status']}\n"
            message += f"   💰 Текущая цена: ${s['price']}\n"
            message += f"   🛒 Цена покупки (лимит): ${s['entry']}\n"
            message += f"   🎯 Тейк-профит: ${s['target']} (+{TAKE_PROFIT_PCT*100:.0f}%)\n"
            message += f"   🛑 Стоп-лосс: ${s['stop']} (-{STOP_LOSS_PCT*100:.0f}%)\n"
            message += f"   📊 RSI: 1D {s['rsi_1d']} | 15m {s['rsi_15m']} (было {s['rsi_15m_prev']})\n"
            message += f"   💵 <b>Сумма покупки: ${s['position_usd']}</b> (~{s['qty']} монет)\n"
            message += f"   ⚠️ Риск: ${s['risk_usd']}\n\n"

    if watch:
        message += "🟢 <b>ОТСКОК (ждём подтверждения):</b>\n\n"
        for s in watch[:5]:
            message += f"🪙 <b>{s['symbol']}</b>\n"
            message += f"   💰 Цена: ${s['price']} | RSI 1D: {s['rsi_1d']} | RSI 15m: {s['rsi_15m']}\n"
            message += f"   🛒 Лимит: ${s['entry']} | 🎯 Тейк: ${s['target']} | 🛑 Стоп: ${s['stop']}\n"
            message += f"   💵 Сумма: ${s['position_usd']} (~{s['qty']} монет)\n\n"

    if not confirmed and not watch:
        message += "⚪ <b>Сигналов на отскок нет.</b>\nНет монет с RSI 1D < 42 и RSI 15m в зоне 30–42.\n\n"

    message += "⚠️ <i>Это не гарантия. Всегда ставьте стоп-лосс!</i>"
    send_msg(message)
else:
    send_msg("❌ Ошибка получения данных с CoinMarketCap.")
