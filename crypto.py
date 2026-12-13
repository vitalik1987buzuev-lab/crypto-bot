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

# Пытаемся скачать словарь для VADER
try:
    nltk.data.find('sentiment/vader_lexicon.zip')
except LookupError:
    try:
        nltk.download('vader_lexicon', quiet=True)
    except Exception as e:
        print(f"Не удалось скачать словарь VADER: {e}")

# --- НАСТРОЙКИ ---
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
    params = {"start": "1", "limit": "100", "convert": "USD", "sort": "market_cap", "sort_dir": "desc", "volume_24h_min": "10000000"}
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
    """Получает вердикт TradingView по монете"""
    try:
        # Для криптовалют на TradingView используется биржа BINANCE и пара к USDT
        handler = TA_Handler(
            symbol=f"{symbol}USDT",
            screener="crypto",
            exchange="BINANCE",
            interval=Interval.INTERVAL_1_DAY
        )
        analysis = handler.get_analysis()
        # Возвращает словарь вида {"RECOMMENDATION": "BUY", "BUY": 8, "NEUTRAL": 6, "SELL": 3}
        return analysis.summary["RECOMMENDATION"]
    except Exception as e:
        print(f"Ошибка TradingView для {symbol}: {e}")
        return None

def check_news_sentiment(symbol):
    try:
        url = f"https://cryptocurrency.cv/api/news?ticker={symbol}"
        response = requests.get(url, timeout=5)
        if response.status_code != 200: return False
        
        articles = response.json().get("articles", [])
        sentiments = []
        for article in articles[:5]:
            title = article.get("title", "")
            if title and sia:
                sentiments.append(sia.polarity_scores(title)['compound'])
        
        if not sentiments: return False
        avg_sentiment = sum(sentiments) / len(sentiments)
        return avg_sentiment < -0.3
    except Exception:
        return False

def analyze_technical(symbol):
    try:
        ticker = yf.Ticker(f"{symbol}-USD")
        
        # 1. Дневной график (1D)
        hist_d = ticker.history(period="3mo", interval="1d")
        if len(hist_d) < 50: return None 
        hist_d['SMA_50'] = ta.sma(hist_d['Close'], length=50)
        trend_d = "📈 Вверх" if hist_d['Close'].iloc[-1] > hist_d['SMA_50'].iloc[-1] else "📉 Вниз"
        
        # 2. Часовой график (1H)
        hist_h = ticker.history(period="1mo", interval="1h")
        if len(hist_h) < 50: return None
        hist_h['SMA_50'] = ta.sma(hist_h['Close'], length=50)
        trend_h = "📈 Вверх" if hist_h['Close'].iloc[-1] > hist_h['SMA_50'].iloc[-1] else "📉 Вниз"
        
        # 3. 15-минутный график (15m)
        hist_m = ticker.history(period="5d", interval="15m")
        if len(hist_m) < 50: return None
        hist_m['SMA_50'] = ta.sma(hist_m['Close'], length=50)
        trend_m = "📈 Вверх" if hist_m['Close'].iloc[-1] > hist_m['SMA_50'].iloc[-1] else "📉 Вниз"

        # 4. RSI, VWAP, MACD (на дневном)
        hist_d['RSI'] = ta.rsi(hist_d['Close'], length=14)
        hist_d['VWAP'] = ta.vwap(high=hist_d['High'], low=hist_d['Low'], close=hist_d['Close'], volume=hist_d['Volume'])
        macd_d = ta.macd(hist_d['Close'], fast=12, slow=26, signal=9)
        
        current_price = hist_d['Close'].iloc[-1]
        macd_status = "🟢 Бычий" if macd_d['MACD_12_26_9'].iloc[-1] > macd_d['MACDs_12_26_9'].iloc[-1] else "🔴 Медвежий"
        
        return {
            "rsi": round(hist_d['RSI'].iloc[-1], 1), 
            "trend_d": trend_d, "trend_h": trend_h, "trend_m": trend_m,
            "price": current_price, 
            "vwap": "🟢 Выше VWAP" if current_price > hist_d['VWAP'].iloc[-1] else "🔴 Ниже VWAP",
            "macd": macd_status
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
    for _, row in df_market.head(15).iterrows():
        tech = analyze_technical(row['symbol'])
        if tech:
            # Проверяем тренды, RSI и MACD
            if (tech['trend_d'] == "📈 Вверх" and 
                tech['trend_h'] == "📈 Вверх" and 
                tech['trend_m'] == "📈 Вверх" and
                tech['rsi'] < 60 and 
                "Бычий" in tech['macd']):
                
                # Проверяем новости
                if check_news_sentiment(row['symbol']): continue
                
                # ПРОВЕРКА TRADINGVIEW
                tv_rating = get_tradingview_rating(row['symbol'])
                if tv_rating not in ["BUY", "STRONG_BUY"]:
                    print(f"{row['symbol']}: TradingView говорит {tv_rating} - пропускаем.")
                    continue
                
                buy_list.append({
                    "symbol": row['symbol'], "price": tech['price'], "rsi": tech['rsi'],
                    "tv": tv_rating,
                    "target": round(tech['price'] * 1.05, 4), "stop": round(tech['price'] * 0.97, 4),
                })

    message = f"📊 <b>МУЛЬТИ-ТАЙМФРЕЙМ + TRADINGVIEW</b> 📊\n📅 {datetime.now().strftime('%d.%m %H:%M')}\n\n"
    if buy_list:
        message += f"🟢 <b>Найдено {len(buy_list)} точек входа:</b>\n\n"
        for coin in buy_list[:5]: 
            message += f"🎯 <b>{coin['symbol']}</b> | Цена: ${coin['price']}\n"
            message += f"   🛑 Стоп: ${coin['stop']} | 🚀 Тейк: ${coin['target']}\n"
            message += f"   📊 RSI: {coin['rsi']} | 📈 TV: {coin['tv']}\n\n"
    else:
        message += "⚪ <b>Сигналов нет.</b>\nНи одна монета не прошла все фильтры (включая TradingView).\n"
    message += "⚠️ <i>Не является финансовой рекомендацией.</i>"
    send_msg(message)
