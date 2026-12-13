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

# Плохие слова для проверки новостей
BAD_WORDS = ["hack", "exploit", "lawsuit", "sec", "ban", "crash", "dump", "scam", "fraud", "bankrupt"]

def get_top_candidates():
    url = "https://pro-api.coinmarketcap.com/v1/cryptocurrency/listings/latest"
    params = {
        "start": "1", 
        "limit": "250",
        "convert": "USD",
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

def check_news(symbol):
    """Проверяет новости по монете. Возвращает True, если новости плохие."""
    try:
        url = f"https://cryptocurrency.cv/api/news?ticker={symbol}"
        # Добавляем таймаут, чтобы бот не завис, если сервер не отвечает
        response = requests.get(url, timeout=10)
        
        # Если сервер вернул ошибку (например, 503), просто пропускаем проверку
        if response.status_code != 200:
            print(f"⚠️ Сервер новостей вернул ошибку {response.status_code} для {symbol}. Пропускаем проверку.")
            return False
        
        data = response.json()
        articles = data.get("articles", [])
        
        for article in articles:
            title = article.get("title", "").lower()
            if any(word in title for word in BAD_WORDS):
                print(f"⚠️ Найдена плохая новость для {symbol}: {title[:50]}...")
                return True
        return False
    except Exception as e:
        print(f"Ошибка проверки новостей для {symbol}: {e}")
        return False

def analyze_technical(symbol):
    try:
        ticker = yf.Ticker(f"{symbol}-USD")
        hist = ticker.history(period="4mo")
        if len(hist) < 60: return None 

        hist['RSI'] = ta.rsi(hist['Close'], length=14)
        current_rsi = hist['RSI'].iloc[-1]

        hist['SMA_50'] = ta.sma(hist['Close'], length=50)
        sma_50 = hist['SMA_50'].iloc[-1]
        current_price = hist['Close'].iloc[-1]
        trend = "📈 Вверх" if current_price > sma_50 else "📉 Вниз"

        hist['VWAP'] = ta.vwap(high=hist['High'], low=hist['Low'], close=hist['Close'], volume=hist['Volume'])
        current_vwap = hist['VWAP'].iloc[-1]
        vwap_signal = "🟢 Выше VWAP" if current_price > current_vwap else "🔴 Ниже VWAP"

        bbands = ta.bbands(hist['Close'], length=20, std=2)
        if 'BBL_20_2.0' in bbands.columns and 'BBU_20_2.0' in bbands.columns:
            bb_lower = bbands['BBL_20_2.0'].iloc[-1]
            bb_upper = bbands['BBU_20_2.0'].iloc[-1]
            if current_price <= bb_lower * 1.02: bb_signal = "🟢 Низ (Отскок)"
            elif current_price >= bb_upper * 0.98: bb_signal = "🔴 Верх (Падение)"
            else: bb_signal = "⚪ Середина"
        else: bb_signal = "⚪ Нет данных"

        macd = ta.macd(hist['Close'], fast=12, slow=26, signal=9)
        if 'MACD_12_26_9' in macd.columns and 'MACDs_12_26_9' in macd.columns:
            macd_line = macd['MACD_12_26_9'].iloc[-1]
            macd_signal = macd['MACDs_12_26_9'].iloc[-1]
            macd_status = "🟢 Бычий" if macd_line > macd_signal else "🔴 Медвежий"
        else: macd_status = "⚪ Нет данных"

        return {
            "rsi": round(current_rsi, 1), "trend": trend, "price": current_price,
            "vwap": vwap_signal, "bbands": bb_signal, "macd": macd_status
        }
    except Exception:
        return None

def backtest_strategy(symbol):
    try:
        ticker = yf.Ticker(f"{symbol}-USD")
        hist = ticker.history(period="1y")
        if len(hist) < 100: return None

        hist['RSI'] = ta.rsi(hist['Close'], length=14)
        hist['SMA_50'] = ta.sma(hist['Close'], length=50)
        hist['VWAP'] = ta.vwap(high=hist['High'], low=hist['Low'], close=hist['Close'], volume=hist['Volume'])
        macd = ta.macd(hist['Close'], fast=12, slow=26, signal=9)
        hist['MACD'] = macd['MACD_12_26_9']
        hist['MACD_signal'] = macd['MACDs_12_26_9']

        hist = hist.dropna()
        trades = []
        in_trade = False
        entry_price = 0

        for i in range(1, len(hist)):
            buy_condition = (
                hist['Close'].iloc[i] > hist['SMA_50'].iloc[i] and
                hist['RSI'].iloc[i] < 60 and
                hist['Close'].iloc[i] > hist['VWAP'].iloc[i] and
                hist['MACD'].iloc[i] > hist['MACD_signal'].iloc[i]
            )
            if not in_trade and buy_condition:
                in_trade = True
                entry_price = hist['Close'].iloc[i]
            elif in_trade:
                current_price = hist['Close'].iloc[i]
                profit_pct = (current_price - entry_price) / entry_price * 100
                if profit_pct >= 5.0:
                    trades.append("Win")
                    in_trade = False
                elif profit_pct <= -3.0:
                    trades.append("Loss")
                    in_trade = False

        if not trades: return f"{symbol}: Нет сделок."
        win_rate = (trades.count("Win") / len(trades)) * 100
        return f"{symbol}: Сделок: {len(trades)} | Win Rate: {win_rate:.1f}%"
    except Exception:
        return None

def send_telegram_message(text):
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
        payload = {"chat_id": TELEGRAM_CHAT_ID, "text": text, "parse_mode": "HTML"}
        requests.post(url, json=payload)
    except Exception as e:
        print(f"❌ Ошибка отправки: {e}")

# --- ОСНОВНАЯ ПРОГРАММА ---
print("Запуск анализа...")
df_market = get_top_candidates()
buy_list = []

if not df_market.empty:
    print(f"✅ Загружено {len(df_market)} монет. Сканируем...")
    
    backtest_results = []
    for index, row in df_market.head(3).iterrows():
        res = backtest_strategy(row['symbol'])
        if res: backtest_results.append(res)
    
    for index, row in df_market.head(50).iterrows():
        symbol = row['symbol']
        tech = analyze_technical(symbol)
        
        if tech:
            # Усложненная логика
            if "Вверх" in tech['trend'] and tech['rsi'] < 60 and "Выше VWAP" in tech['vwap'] and "Бычий" in tech['macd']:
                # ПРОВЕРКА НОВОСТЕЙ
                print(f"Проверка новостей для {symbol}...")
                if check_news(symbol):
                    print(f"⏭️ Пропускаем {symbol} из-за плохих новостей.")
                    continue
                
                price = tech['price']
                buy_list.append({
                    "symbol": symbol, "price": price, "rsi": tech['rsi'],
                    "target": round(price * 1.05, 4), "stop": round(price * 0.97, 4),
                    "vwap": tech['vwap'], "macd": tech['macd']
                })

    # --- ФОРМИРУЕМ ОТЧЕТ ---
    message = f"📊 <b>Анализ рынка {datetime.now().strftime('%d.%m %H:%M')}</b>\n\n"

    if backtest_results:
        message += "📈 <b>Бэктест стратегии:</b>\n"
        for res in backtest_results:
            message += f"   {res}\n"
        message += "\n"

    if buy_list:
        message += f"🟢 <b>Найдено {len(buy_list)} точек входа:</b>\n\n"
        for coin in buy_list[:5]: 
            message += f"<b>{coin['symbol']}</b> | Цена: ${coin['price']}\n"
            message += f"   🎯 Цель: ${coin['target']} | 🛑 Стоп: ${coin['stop']}\n"
            message += f"   📈 RSI: {coin['rsi']} | {coin['vwap']}\n"
            message += f"   📊 MACD: {coin['macd']}\n\n"
    else:
        message += "⚪ <b>Покупать пока нечего.</b>\n"
        message += "Либо нет сигналов, либо по монетам плохие новости.\n\n"

    message += "⚠️ <i>Не является финансовой рекомендацией.</i>"
    print("Отправка отчета в Telegram...")
    send_telegram_message(message)
else:
    send_telegram_message("❌ Ошибка: не удалось получить данные с CoinMarketCap.")
