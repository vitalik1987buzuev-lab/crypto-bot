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

BLACKLIST = ["USDT", "USDC", "DAI", "BUSD", "TUSD", "USDD", "FDUSD", "USDE", "PYUSD", "RLUSD", "USD1", "USDS", "USDG", "EURC", "XAUT", "WBTC", "WETH"]
BAD_WORDS = ["hack", "exploit", "lawsuit", "sec", "ban", "crash", "dump", "scam", "fraud", "bankrupt"]

def get_top_candidates():
    url = "https://pro-api.coinmarketcap.com/v1/cryptocurrency/listings/latest"
    params = {"start": "1", "limit": "250", "convert": "USD", "sort": "market_cap", "sort_dir": "desc", "volume_24h_min": "10000000"}
    try:
        response = requests.get(url, headers=headers, params=params)
        data = response.json()
        candidates = []
        for coin in data["data"]:
            if coin["symbol"] in BLACKLIST: continue
            candidates.append({"symbol": coin["symbol"], "price": round(coin["quote"]["USD"]["price"], 4), "change_24h": round(coin["quote"]["USD"]["percent_change_24h"], 2)})
        return pd.DataFrame(candidates)
    except Exception:
        return pd.DataFrame()

def check_news(symbol):
    try:
        url = f"https://cryptocurrency.cv/api/news?ticker={symbol}"
        response = requests.get(url, timeout=5)
        if response.status_code != 200: return False
        articles = response.json().get("articles", [])
        for article in articles:
            if any(word in article.get("title", "").lower() for word in BAD_WORDS): return True
        return False
    except Exception:
        return False

def analyze_technical(symbol):
    try:
        ticker = yf.Ticker(f"{symbol}-USD")
        hist = ticker.history(period="4mo")
        if len(hist) < 60: return None 
        
        hist['RSI'] = ta.rsi(hist['Close'], length=14)
        hist['SMA_50'] = ta.sma(hist['Close'], length=50)
        hist['VWAP'] = ta.vwap(high=hist['High'], low=hist['Low'], close=hist['Close'], volume=hist['Volume'])
        
        current_price = hist['Close'].iloc[-1]
        trend = "📈 Вверх" if current_price > hist['SMA_50'].iloc[-1] else "📉 Вниз"
        vwap_signal = "🟢 Выше VWAP" if current_price > hist['VWAP'].iloc[-1] else "🔴 Ниже VWAP"
        
        macd = ta.macd(hist['Close'], fast=12, slow=26, signal=9)
        macd_status = "🟢 Бычий" if macd['MACD_12_26_9'].iloc[-1] > macd['MACDs_12_26_9'].iloc[-1] else "🔴 Медвежий"

        return {"rsi": round(hist['RSI'].iloc[-1], 1), "trend": trend, "price": current_price, "vwap": vwap_signal, "macd": macd_status}
    except Exception:
        return None

def send_telegram_message(text):
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
        requests.post(url, json={"chat_id": TELEGRAM_CHAT_ID, "text": text, "parse_mode": "HTML"})
    except Exception:
        pass

# --- ОСНОВНАЯ ПРОГРАММА ---
df_market = get_top_candidates()
buy_list = []

if not df_market.empty:
    for index, row in df_market.head(30).iterrows():
        tech = analyze_technical(row['symbol'])
        if tech and "Вверх" in tech['trend'] and tech['rsi'] < 60 and "Выше VWAP" in tech['vwap'] and "Бычий" in tech['macd']:
            if check_news(row['symbol']): continue
            buy_list.append({
                "symbol": row['symbol'], "price": tech['price'], "rsi": tech['rsi'],
                "target": round(tech['price'] * 1.05, 4), "stop": round(tech['price'] * 0.97, 4),
                "vwap": tech['vwap'], "macd": tech['macd']
            })

    message = f"📊 <b>Анализ рынка {datetime.now().strftime('%d.%m %H:%M')}</b>\n\n"
    if buy_list:
        message += f"🟢 <b>Найдено {len(buy_list)} точек входа:</b>\n\n"
        for coin in buy_list[:5]: 
            message += f"<b>{coin['symbol']}</b> | Цена: ${coin['price']}\n"
            message += f"   🎯 Цель: ${coin['target']} | 🛑 Стоп: ${coin['stop']}\n"
            message += f"   📈 RSI: {coin['rsi']} | {coin['vwap']} | {coin['macd']}\n\n"
    else:
        message += "⚪ <b>Покупать пока нечего.</b>\nВсе монеты в нисходящем тренде или перегреты.\n"
    message += "\n⚠️ <i>Не является финансовой рекомендацией.</i>"
    
    send_telegram_message(message)
else:
    send_telegram_message("❌ Ошибка получения данных с CMC.")
