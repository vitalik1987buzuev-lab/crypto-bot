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
    except Exception:
        pass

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
    params = {"start": "1", "limit": "250", "convert": "USD", "sort": "market_cap", "sort_dir": "desc", "volume_24h_min": "10000000"}
    try:
        response = requests.get(url, headers=headers, params=params)
        data = response.json()
        candidates = []
        for coin in data["data"]:
            if coin["symbol"] in BLACKLIST: continue
            
            price = coin["quote"]["USD"]["price"]
            # ФИЛЬТР СТЕЙБЛКОИНОВ: Если цена около 1 доллара - пропускаем
            if 0.95 <= price <= 1.05: continue
            
            # Округляем до 6 знаков для дешевых монет
            candidates.append({"symbol": coin["symbol"], "price": round(price, 6)})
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

def analyze_coin_stage1(symbol):
    """ЭТАП 1: Быстрый анализ (дневной тренд и RSI)"""
    try:
        ticker = yf.Ticker(f"{symbol}-USD")
        hist_d = ticker.history(period="3mo", interval="1d")
        if len(hist_d) < 50: return None 
        
        hist_d['SMA_50'] = ta.sma(hist_d['Close'], length=50)
        hist_d['RSI'] = ta.rsi(hist_d['Close'], length=14)
        
        price = hist_d['Close'].iloc[-1]
        rsi = hist_d['RSI'].iloc[-1]
        
        # ФИЛЬТР ГЛЮКОВ RSI: Если RSI > 90, это ошибка данных Yahoo Finance
        if rsi > 90: return None
        
        trend_up = price > hist_d['SMA_50'].iloc[-1]
        
        return {"price": price, "rsi": rsi, "trend_up": trend_up}
    except Exception:
        return None

def analyze_coin_stage2(symbol, signal_type):
    """ЭТАП 2: Глубокий анализ для прошедших 1 этап"""
    try:
        ticker = yf.Ticker(f"{symbol}-USD")
        
        # Проверка 15-минутки (для отскока важно, чтобы она уже развернулась)
        hist_m = ticker.history(period="5d", interval="15m")
        if len(hist_m) < 50: return False
        hist_m['SMA_50'] = ta.sma(hist_m['Close'], length=50)
        trend_m_up = hist_m['Close'].iloc[-1] > hist_m['SMA_50'].iloc[-1]
        
        # Проверка часовика
        hist_h = ticker.history(period="1mo", interval="1h")
        if len(hist_h) < 50: return False
        hist_h['SMA_50'] = ta.sma(hist_h['Close'], length=50)
        trend_h_up = hist_h['Close'].iloc[-1] > hist_h['SMA_50'].iloc[-1]

        # Логика для "Трендовой" покупки
        if signal_type == "trend":
            if not trend_h_up or not trend_m_up: return False
            
            hist_d = ticker.history(period="3mo", interval="1d")
            macd_d = ta.macd(hist_d['Close'], fast=12, slow=26, signal=9)
            if macd_d['MACD_12_26_9'].iloc[-1] < macd_d['MACDs_12_26_9'].iloc[-1]: return False

        # Логика для "Донной" покупки (отскок)
        elif signal_type == "dip":
            # Главное условие: 15-минутка должна развернуться вверх (отскок пошел)
            if not trend_m_up: return False

        return True
    except Exception:
        return False

def format_price(price):
    """Форматирует цену в зависимости от ее размера (чтобы не было ошибок округления)"""
    if price < 0.001:
        return f"{price:.6f}"
    elif price < 0.01:
        return f"{price:.5f}"
    elif price < 1:
        return f"{price:.4f}"
    else:
        return f"{price:.2f}"

def send_msg(text):
    try:
        requests.post(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage", json={"chat_id": TELEGRAM_CHAT_ID, "text": text, "parse_mode": "HTML"})
    except Exception:
        pass

# --- ОСНОВНАЯ ПРОГРАММА (ВОРОНКА) ---
df_market = get_top_candidates()
trend_candidates = []
dip_candidates = []
sell_list = []

if not df_market.empty:
    print(f"Загружено {len(df_market)} монет. ЭТАП 1: Быстрый поиск...")
    
    for _, row in df_market.iterrows():
        symbol = row['symbol']
        data = analyze_coin_stage1(symbol)
        if not data: continue
        
        # 1. Кандидаты на "Трендовую" покупку (вверх + RSI не перегрет)
        if data['trend_up'] and data['rsi'] < 60:
            trend_candidates.append({"symbol": symbol, "price": data['price'], "rsi": data['rsi'], "type": "trend"})
        
        # 2. Кандидаты на "Донную" покупку (сильно упали, RSI < 35)
        elif not data['trend_up'] and data['rsi'] < 35:
            dip_candidates.append({"symbol": symbol, "price": data['price'], "rsi": data['rsi'], "type": "dip"})
            
        # 3. Перекупленные (для продажи)
        elif data['rsi'] > 70:
            sell_list.append({"symbol": symbol, "rsi": data['rsi']})

    # ЭТАП 2: Берем по 15 лучших из каждой группы
    final_candidates = trend_candidates[:15] + dip_candidates[:15]
    buy_list = []

    for coin in final_candidates:
        symbol = coin['symbol']
        
        if not analyze_coin_stage2(symbol, coin['type']): continue
        if check_news_sentiment(symbol): continue
        
        tv_rating = get_tradingview_rating(symbol)
        if tv_rating in ["SELL", "STRONG_SELL"]: continue
        
        coin['tv'] = tv_rating if tv_rating else "N/A"
        # Считаем стоп и тейк без сильного округления
        coin['target'] = coin['price'] * 1.05
        coin['stop'] = coin['price'] * 0.97
        buy_list.append(coin)

    # --- ФОРМИРОВАНИЕ ОТЧЕТА ---
    message = f"📊 <b>ТОРГОВЫЙ АНАЛИЗ (250 монет)</b> 📊\n📅 {datetime.now().strftime('%d.%m %H:%M')}\n\n"
    
    trend_buys = [c for c in buy_list if c['type'] == 'trend']
    dip_buys = [c for c in buy_list if c['type'] == 'dip']

    if trend_buys:
        message += f"🚀 <b>ПОКУПКА НА ПРОБОЕ (Тренд):</b>\n\n"
        for coin in trend_buys[:3]: 
            message += f"🎯 <b>{coin['symbol']}</b> | Цена: ${format_price(coin['price'])}\n"
            message += f"   🛑 Стоп: ${format_price(coin['stop'])} | 🚀 Тейк: ${format_price(coin['target'])}\n"
            message += f"   📊 RSI: {round(coin['rsi'], 1)} | 📈 TV: {coin['tv']}\n\n"

    if dip_buys:
        message += f"🎣 <b>ПОКУПКА НА НИЗАХ (Отскок):</b>\n\n"
        for coin in dip_buys[:3]: 
            message += f"🎯 <b>{coin['symbol']}</b> | Цена: ${format_price(coin['price'])}\n"
            message += f"   🛑 Стоп: ${format_price(coin['stop'])} | 🚀 Тейк: ${format_price(coin['target'])}\n"
            message += f"   📊 RSI: {round(coin['rsi'], 1)} | 📈 TV: {coin['tv']}\n\n"

    if not trend_buys and not dip_buys:
        message += "⚪ <b>Сигналов на покупку нет.</b>\nНи трендовые, ни донные монеты не прошли фильтры.\n\n"

    if sell_list:
        message += "🔴 <b>ПРОДАЖА НА ВЕРХАХ (Перекуплены):</b>\n"
        for coin in sell_list[:5]:
            message += f"   • {coin['symbol']} | RSI: {round(coin['rsi'], 1)}\n"
        message += "\n"

    message += "⚠️ <i>Покупка на низах рискованна. Всегда ставьте стоп-лосс!</i>"
    send_msg(message)
else:
    send_msg("❌ Ошибка получения данных с CoinMarketCap.")
