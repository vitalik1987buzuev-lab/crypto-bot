import requests
import pandas as pd
import yfinance as yf
import pandas_ta_classic as ta
import warnings
import os
import nltk
from nltk.sentiment.vader import SentimentIntensityAnalyzer
from datetime import datetime
from tradingview_ta import TA_Handler, Interval

warnings.filterwarnings('ignore')

try:
    nltk.data.find('sentiment/vader_lexicon.zip')
except LookupError:
    try:
        nltk.download('vader_lexicon', quiet=True)
    except Exception as e:
        print(f"Не удалось скачать словарь VADER: {e}")

CMC_API_KEY = os.environ.get("CMC_API_KEY")
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")

headers = {"X-CMC_PRO_API_KEY": CMC_API_KEY}
BLACKLIST = ["USDT", "USDC", "DAI", "BUSD", "TUSD", "USDD", "FDUSD", "USDE", "PYUSD", "RLUSD", "USD1", "USDS", "USDG", "EURC", "XAUT", "WBTC", "WETH"]

try:
    sia = SentimentIntensityAnalyzer()
except Exception:
    sia = None

def get_top_candidates():
    url = "https://pro-api.coinmarketcap.com/v1/cryptocurrency/listings/latest"
    params = {"start": "1", "limit": "50", "convert": "USD", "sort": "market_cap", "sort_dir": "desc", "volume_24h_min": "10000000"}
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

def get_tradingview_rating(symbol):
    try:
        handler = TA_Handler(symbol=f"{symbol}USDT", screener="crypto", exchange="BINANCE", interval=Interval.INTERVAL_1_DAY)
        return handler.get_analysis().summary["RECOMMENDATION"]
    except Exception:
        return None

def check_news_sentiment(symbol):
    try:
        response = requests.get(f"https://cryptocurrency.cv/api/news?ticker={symbol}", timeout=5)
        if response.status_code != 200: return False
        sentiments = [sia.polarity_scores(a.get("title", ""))['compound'] for a in response.json().get("articles", [])[:5] if sia]
        if not sentiments: return False
        return (sum(sentiments) / len(sentiments)) < -0.3
    except Exception:
        return False

def analyze_technical(symbol):
    try:
        ticker = yf.Ticker(f"{symbol}-USD")
        
        hist_d = ticker.history(period="3mo", interval="1d")
        if len(hist_d) < 50: return None 
        hist_d['SMA_50'] = ta.sma(hist_d['Close'], length=50)
        trend_d = "Вверх" if hist_d['Close'].iloc[-1] > hist_d['SMA_50'].iloc[-1] else "Вниз"
        
        hist_h = ticker.history(period="1mo", interval="1h")
        if len(hist_h) < 50: return None
        hist_h['SMA_50'] = ta.sma(hist_h['Close'], length=50)
        trend_h = "Вверх" if hist_h['Close'].iloc[-1] > hist_h['SMA_50'].iloc[-1] else "Вниз"
        
        hist_m = ticker.history(period="5d", interval="15m")
        if len(hist_m) < 50: return None
        hist_m['SMA_50'] = ta.sma(hist_m['Close'], length=50)
        trend_m = "Вверх" if hist_m['Close'].iloc[-1] > hist_m['SMA_50'].iloc[-1] else "Вниз"

        hist_d['RSI'] = ta.rsi(hist_d['Close'], length=14)
        macd_d = ta.macd(hist_d['Close'], fast=12, slow=26, signal=9)
        macd_status = "Бычий" if macd_d['MACD_12_26_9'].iloc[-1] > macd_d['MACDs_12_26_9'].iloc[-1] else "Медвежий"

        return {"rsi": round(hist_d['RSI'].iloc[-1], 1), "trend_d": trend_d, "trend_h": trend_h, "trend_m": trend_m, "macd": macd_status, "price": hist_d['Close'].iloc[-1]}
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
debug_info = []

if not df_market.empty:
    for _, row in df_market.head(10).iterrows(): # Берем 10 монет для теста
        symbol = row['symbol']
        tech = analyze_technical(symbol)
        
        if not tech:
            debug_info.append(f"{symbol}: Нет данных")
            continue

        # Собираем причины отказа
        reasons = []
        if tech['trend_d'] != "Вверх": reasons.append(f"1D={tech['trend_d']}")
        if tech['trend_h'] != "Вверх": reasons.append(f"1H={tech['trend_h']}")
        if tech['trend_m'] != "Вверх": reasons.append(f"15m={tech['trend_m']}")
        if tech['rsi'] >= 60: reasons.append(f"RSI={tech['rsi']}")
        if tech['macd'] != "Бычий": reasons.append(f"MACD={tech['macd']}")

        if reasons:
            debug_info.append(f"{symbol}: ❌ {', '.join(reasons)}")
            continue

        # Если дошли сюда - технические фильтры пройдены
        if check_news_sentiment(symbol):
            debug_info.append(f"{symbol}: ❌ Плохие новости")
            continue

        tv_rating = get_tradingview_rating(symbol)
        if tv_rating in ["SELL", "STRONG_SELL"]:
            debug_info.append(f"{symbol}: ❌ TV={tv_rating}")
            continue

        buy_list.append({"symbol": symbol, "price": tech['price'], "rsi": tech['rsi'], "tv": tv_rating})

    message = f"📊 <b>АНАЛИЗ РЫНКА</b> 📊\n📅 {datetime.now().strftime('%d.%m %H:%M')}\n\n"
    
    if buy_list:
        message += f"🟢 <b>Найдено {len(buy_list)} точек входа:</b>\n\n"
        for coin in buy_list:
            message += f"🎯 <b>{coin['symbol']}</b> | Цена: ${coin['price']}\n   📊 RSI: {coin['rsi']} | TV: {coin['tv']}\n\n"
    else:
        message += "⚪ <b>Сигналов нет.</b>\n\n"
        message += "<b>Причины отказа (топ-10):</b>\n"
        for info in debug_info:
            message += f"• {info}\n"
            
    message += "\n⚠️ <i>Не является финансовой рекомендацией.</i>"
    send_msg(message)
