import requests
import pandas as pd
import yfinance as yf
import pandas_ta_classic as ta
import warnings
import os
import nltk
from nltk.sentiment.vader import SentimentIntensityAnalyzer
from datetime import datetime

warnings.filterwarnings('ignore')

# Скачиваем словарь для VADER при первом запуске
try:
    nltk.data.find('sentiment/vader_lexicon.zip')
except LookupError:
    nltk.download('vader_lexicon', quiet=True)

# --- НАСТРОЙКИ ---
CMC_API_KEY = os.environ.get("CMC_API_KEY")
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")

headers = {"X-CMC_PRO_API_KEY": CMC_API_KEY}
BLACKLIST = ["USDT", "USDC", "DAI", "BUSD", "TUSD", "USDD", "FDUSD", "USDE", "PYUSD", "RLUSD", "USD1", "USDS", "USDG", "EURC", "XAUT", "WBTC", "WETH"]

# Инициализация анализатора тональности
sia = SentimentIntensityAnalyzer()

def get_top_candidates():
    url = "https://pro-api.coinmarketcap.com/v1/cryptocurrency/listings/latest"
    params = {"start": "1", "limit": "250", "convert": "USD", "sort": "market_cap", "sort_dir": "desc", "volume_24h_min": "10000000"}
    try:
        response = requests.get(url, headers=headers, params=params)
        data = response.json()
        candidates = []
        for coin in data["data"]:
            if coin["symbol"] in BLACKLIST: continue
            candidates.append({"symbol": coin["symbol"], "price": round(coin["quote"]["USD"]["price"], 4)})
        return pd.DataFrame(candidates)
    except Exception:
        return pd.DataFrame()

def check_news_sentiment(symbol):
    """Возвращает True, если новости слишком плохие"""
    try:
        url = f"https://cryptocurrency.cv/api/news?ticker={symbol}"
        response = requests.get(url, timeout=5)
        if response.status_code != 200: return False
        
        articles = response.json().get("articles", [])
        # Анализируем до 5 заголовков
        sentiments = []
        for article in articles[:5]:
            title = article.get("title", "")
            if title:
                score = sia.polarity_scores(title)['compound']
                sentiments.append(score)
        
        if not sentiments: return False
        # Если средняя тональность очень плохая (меньше -0.3), блокируем сигнал
        avg_sentiment = sum(sentiments) / len(sentiments)
        if avg_sentiment < -0.3:
            print(f"⚠️ {symbol}: плохие новости (тональность {avg_sentiment:.2f})")
            return True
        return False
    except Exception:
        return False

def analyze_technical(symbol):
    """Анализ на двух таймфреймах + проверка объема"""
    try:
        ticker = yf.Ticker(f"{symbol}-USD")
        
        # 1. Дневной график (1D) - глобальный тренд
        hist_d = ticker.history(period="6mo", interval="1d")
        if len(hist_d) < 60: return None 
        
        hist_d['SMA_50'] = ta.sma(hist_d['Close'], length=50)
        hist_d['RSI'] = ta.rsi(hist_d['Close'], length=14)
        hist_d['VWAP'] = ta.vwap(high=hist_d['High'], low=hist_d['Low'], close=hist_d['Close'], volume=hist_d['Volume'])
        macd_d = ta.macd(hist_d['Close'], fast=12, slow=26, signal=9)
        
        current_price = hist_d['Close'].iloc[-1]
        trend_d = "📈 Вверх" if current_price > hist_d['SMA_50'].iloc[-1] else "📉 Вниз"
        macd_d_status = "🟢 Бычий" if macd_d['MACD_12_26_9'].iloc[-1] > macd_d['MACDs_12_26_9'].iloc[-1] else "🔴 Медвежий"
        
        # 2. Часовой график (1H) - краткосрочный тренд
        hist_h = ticker.history(period="1mo", interval="1h")
        if len(hist_h) < 50: return None
        
        hist_h['SMA_50'] = ta.sma(hist_h['Close'], length=50)
        trend_h = "📈 Вверх" if hist_h['Close'].iloc[-1] > hist_h['SMA_50'].iloc[-1] else "📉 Вниз"
        
        # 3. Проверка объема
        # Текущий объем (дневной) должен быть выше среднего за 7 дней
        avg_volume_7d = hist_d['Volume'].rolling(window=7).mean().iloc[-1]
        current_volume = hist_d['Volume'].iloc[-1]
        volume_ok = current_volume > avg_volume_7d * 1.2 # Объем выше среднего на 20%
        
        return {
            "rsi": round(hist_d['RSI'].iloc[-1], 1), 
            "trend_d": trend_d, 
            "trend_h": trend_h,
            "price": current_price, 
            "vwap": "🟢 Выше VWAP" if current_price > hist_d['VWAP'].iloc[-1] else "🔴 Ниже VWAP",
            "macd": macd_d_status,
            "volume_ok": volume_ok
        }
    except Exception:
        return None

def send_msg(text):
    try:
        requests.post(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage", json={"chat_id": TELEGRAM_CHAT_ID, "text": text, "parse_mode": "HTML"})
    except Exception:
        pass

# --- ОСНОВНАЯ ПРОГРАММА ---
df_market = get_top_candidates()
buy_list = []

if not df_market.empty:
    for _, row in df_market.head(30).iterrows():
        tech = analyze_technical(row['symbol'])
        if tech:
            # Условия для входа:
            # 1. Тренд вверх на ДНЕВНОМ графике
            # 2. Тренд вверх на ЧАСОВОМ графике
            # 3. RSI < 60
            # 4. Цена выше VWAP
            # 5. MACD бычий
            # 6. Объем выше среднего
            if (tech['trend_d'] == "📈 Вверх" and 
                tech['trend_h'] == "📈 Вверх" and 
                tech['rsi'] < 60 and 
                "Выше VWAP" in tech['vwap'] and 
                "Бычий" in tech['macd'] and
                tech['volume_ok']):
                
                # Проверка новостей
                if check_news_sentiment(row['symbol']): continue
                
                buy_list.append({
                    "symbol": row['symbol'], "price": tech['price'], "rsi": tech['rsi'],
                    "target": round(tech['price'] * 1.05, 4), "stop": round(tech['price'] * 0.97, 4),
                })

    message = f"📊 <b>ТЕХНИЧЕСКИЙ АНАЛИЗ РЫНКА (1D+1H)</b> 📊\n📅 {datetime.now().strftime('%d.%m %H:%M')}\n\n"
    if buy_list:
        message += f"🟢 <b>Найдено {len(buy_list)} точек входа:</b>\n\n"
        for coin in buy_list[:5]: 
            message += f"🎯 <b>{coin['symbol']}</b> | Цена: ${coin['price']}\n"
            message += f"   🛑 Стоп: ${coin['stop']} | 🚀 Тейк: ${coin['target']}\n"
            message += f"   📊 RSI: {coin['rsi']}\n\n"
    else:
        message += "⚪ <b>Сигналов нет.</b>\nРынок не дает подтверждения на двух таймфреймах.\n"
    message += "⚠️ <i>Не является финансовой рекомендацией.</i>"
    send_msg(message)
