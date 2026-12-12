import requests
import pandas as pd
import yfinance as yf
import warnings
import os
from datetime import datetime

warnings.filterwarnings('ignore')

# Данные берутся из секретов GitHub
CMC_API_KEY = os.environ.get("CMC_API_KEY")
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")

headers = {"X-CMC_PRO_API_KEY": CMC_API_KEY}

BLACKLIST = ["USDT", "USDC", "DAI", "BUSD", "TUSD", "USDD", "FDUSD", "USDE", "PYUSD", "RLUSD", "USD1", "USDS", "USDG", "EURC", "XAUT", "WBTC", "WETH"]

def get_top_candidates():
    url = "https://pro-api.coinmarketcap.com/v1/cryptocurrency/listings/latest"
    params = {
        "start": "1", "limit": "100", "convert": "USD",
        "sort": "market_cap", "sort_dir": "desc", "volume_24h_min": "10000000" 
    }
    try:
        response = requests.get(url, headers=headers, params=params)
        data = response.json()
        candidates = []
        for coin in data["data"]:
            if coin["symbol"] in BLACKLIST: continue
            candidates.append({
                "symbol": coin["symbol"], "price": round(coin["quote"]["USD"]["price"], 4),
                "change_24h": round(coin["quote"]["USD"]["percent_change_24h"], 2)
            })
        return pd.DataFrame(candidates)
    except Exception as e:
        print(f"Ошибка API: {e}")
        return pd.DataFrame()

def analyze_technical(symbol):
    try:
        ticker = yf.Ticker(f"{symbol}-USD")
        hist = ticker.history(period="3mo")
        if len(hist) < 50: return None 

        delta = hist['Close'].diff()
        gain = (delta.where(delta > 0, 0)).rolling(window=14).mean()
        loss = (-delta.where(delta < 0, 0)).rolling(window=14).mean()
        rsi = 100 - (100 / (1 + (gain / loss)))
        current_rsi = rsi.iloc[-1]

        sma_50 = hist['Close'].rolling(window=50).mean().iloc[-1]
        current_price = hist['Close'].iloc[-1]
        trend = "📈 Вверх" if current_price > sma_50 else "📉 Вниз"
        
        return {"rsi": current_rsi, "trend": trend}
    except Exception:
        return None

def send_telegram_message(text):
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
        payload = {
            "chat_id": TELEGRAM_CHAT_ID,
            "text": text,
            "parse_mode": "HTML"
        }
        response = requests.post(url, json=payload)
        if response.status_code == 200:
            print("✅ Сообщение в Telegram отправлено!")
        else:
            print(f"❌ Ошибка Telegram: {response.text}")
    except Exception as e:
        print(f"❌ Ошибка отправки: {e}")

# --- ОСНОВНАЯ ПРОГРАММА ---
df_market = get_top_candidates()
good_buys = []

if not df_market.empty:
    print(f"✅ Загружено {len(df_market)} монет. Анализ...")
    
    for index, row in df_market.head(30).iterrows():
        symbol = row['symbol']
        tech = analyze_technical(symbol)
        
        if tech:
            rsi_val = tech['rsi']
            trend = tech['trend']
            
            if rsi_val < 50 and "Вверх" in trend:
                good_buys.append({
                    "symbol": symbol, "price": row['price'], 
                    "change_24h": row['change_24h'], "rsi": round(rsi_val, 1)
                })

    if good_buys:
        message = f"🚀 <b>Найдены отличные точки входа!</b>\n"
        message += f"📅 {datetime.now().strftime('%d.%m %H:%M')}\n\n"
        
        for coin in good_buys:
            message += f"🟢 <b>{coin['symbol']}</b>\n"
            message += f"   Цена: ${coin['price']}\n"
            message += f"   Изм 24ч: {coin['change_24h']}%\n"
            message += f"   RSI: {coin['rsi']}\n\n"
            
        print(f"Найдено {len(good_buys)} монет. Отправка в Telegram...")
        send_telegram_message(message)
    else:
        print("😔 Сегодня нет монет с отличным входом. Сообщение не отправлено.")
else:
    print("❌ Не удалось получить данные.")
