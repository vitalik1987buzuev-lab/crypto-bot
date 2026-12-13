import requests
import pandas as pd
import yfinance as yf
import warnings
import os
import feedparser
import nltk
from nltk.sentiment import SentimentIntensityAnalyzer
from datetime import datetime

warnings.filterwarnings('ignore')

# Загружаем словарь для анализа тональности (один раз при запуске)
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

# RSS-ленты новостей
RSS_FEEDS = [
    "https://cointelegraph.com/rss",
    "https://www.coindesk.com/arc/outboundfeeds/rss/",
    "https://bitcoinmagazine.com/.rss/full/",
]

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
        
        return {"rsi": current_rsi, "trend": trend, "current_price": current_price}
    except Exception:
        return None

def check_news_sentiment(symbol):
    """Проверяет новости на негатив по монете. Возвращает True, если новости хорошие"""
    sia = SentimentIntensityAnalyzer()
    negative_news = []
    
    for feed_url in RSS_FEEDS:
        try:
            feed = feedparser.parse(feed_url)
            for entry in feed.entries[:20]: # Проверяем последние 20 новостей
                title = entry.title.lower()
                # Если монета упоминается в заголовке
                if symbol.lower() in title:
                    score = sia.polarity_scores(entry.title)['compound']
                    if score < -0.1: # Негативная новость
                        negative_news.append(entry.title)
        except Exception:
            continue
            
    if negative_news:
        print(f"⚠️ Найдены негативные новости по {symbol}: {negative_news[:2]}")
        return False # Негатив найден, не покупаем
    return True # Все чисто

def send_telegram_message(text):
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
        payload = {"chat_id": TELEGRAM_CHAT_ID, "text": text, "parse_mode": "HTML"}
        response = requests.post(url, json=payload)
        if response.status_code == 200:
            print("✅ Сообщение в Telegram отправлено!")
        else:
            print(f"❌ Ошибка Telegram: {response.text}")
    except Exception as e:
        print(f"❌ Ошибка отправки: {e}")

# --- ОСНОВНАЯ ПРОГРАММА ---
send_telegram_message("🔄 Бот запущен. Анализирую рынок и новости...")

df_market = get_top_candidates()
buy_list = []
sell_list = []

if not df_market.empty:
    print(f"✅ Загружено {len(df_market)} монет. Сканируем...")
    
    for index, row in df_market.head(30).iterrows():
        symbol = row['symbol']
        tech = analyze_technical(symbol)
        
        if tech:
            rsi_val = tech['rsi']
            trend = tech['trend']
            price = tech['current_price']
            
            # Логика покупки
            if "Вверх" in trend and rsi_val < 60:
                # ПРОВЕРЯЕМ НОВОСТИ ПЕРЕД ТЕМ, КАК РЕКОМЕНДОВАТЬ
                if check_news_sentiment(symbol):
                    target = round(price * 1.05, 4)
                    stop = round(price * 0.97, 4)
                    buy_list.append({"symbol": symbol, "price": price, "rsi": round(rsi_val, 1), "target": target, "stop": stop})
                else:
                    print(f"⏭️ {symbol} пропущен из-за негативных новостей")
            
            # Логика продажи
            elif "Вниз" in trend or rsi_val > 70:
                sell_list.append({"symbol": symbol, "rsi": round(rsi_val, 1), "trend": trend})

    # Формируем отчет
    message = f"📊 <b>Анализ рынка + Новости {datetime.now().strftime('%d.%m %H:%M')}</b>\n\n"

    if buy_list:
        message += "🟢 <b>РЕКОМЕНДУЕТСЯ КУПИТЬ (с учетом новостей):</b>\n"
        for coin in buy_list[:5]:
            message += f"<b>{coin['symbol']}</b> | Цена: ${coin['price']}\n"
            message += f"   🎯 Цель: ${coin['target']}\n"
            message += f"   🛑 Стоп: ${coin['stop']}\n"
            message += f"   RSI: {coin['rsi']}\n\n"
    else:
        message += "⚪ Покупать пока нечего (все монеты либо падают, либо по ним плохие новости).\n\n"

    if sell_list:
        message += "🔴 <b>ЛУЧШЕ ПРОДАВАТЬ:</b>\n"
        for coin in sell_list[:5]:
            message += f"<b>{coin['symbol']}</b> | RSI: {coin['rsi']}\n"
        message += "\n"

    message += "⚠️ <i>Не является финансовой рекомендацией.</i>"

    send_telegram_message(message)
else:
    send_telegram_message("❌ Ошибка: не удалось получить данные.")
