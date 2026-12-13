import requests
import pandas as pd
import yfinance as yf
import pandas_ta as ta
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

def get_top_candidates():
    url = "https://pro-api.coinmarketcap.com/v1/cryptocurrency/listings/latest"
    params = {
        "start": "1", 
        "limit": "250",  # УВЕЛИЧИЛИ ДО 250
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

def analyze_technical(symbol, hist_data=None):
    try:
        if hist_data is None:
            ticker = yf.Ticker(f"{symbol}-USD")
            hist = ticker.history(period="4mo")
        else:
            hist = hist_data
            
        if len(hist) < 60: return None 

        # 1. RSI
        hist['RSI'] = ta.rsi(hist['Close'], length=14)
        current_rsi = hist['RSI'].iloc[-1]

        # 2. Тренд (SMA 50)
        hist['SMA_50'] = ta.sma(hist['Close'], length=50)
        sma_50 = hist['SMA_50'].iloc[-1]
        current_price = hist['Close'].iloc[-1]
        trend = "📈 Вверх" if current_price > sma_50 else "📉 Вниз"

        # 3. VWAP
        hist['VWAP'] = ta.vwap(high=hist['High'], low=hist['Low'], close=hist['Close'], volume=hist['Volume'])
        current_vwap = hist['VWAP'].iloc[-1]
        vwap_signal = "🟢 Выше VWAP" if current_price > current_vwap else "🔴 Ниже VWAP"

        # 4. Полосы Боллинджера
        bbands = ta.bbands(hist['Close'], length=20, std=2)
        bb_lower = bbands['BBL_20_2.0'].iloc[-1]
        bb_upper = bbands['BBU_20_2.0'].iloc[-1]
        
        if current_price <= bb_lower * 1.02:
            bb_signal = "🟢 Низ (Отскок)"
        elif current_price >= bb_upper * 0.98:
            bb_signal = "🔴 Верх (Падение)"
        else:
            bb_signal = "⚪ Середина"

        # 5. MACD
        macd = ta.macd(hist['Close'], fast=12, slow=26, signal=9)
        macd_line = macd['MACD_12_26_9'].iloc[-1]
        macd_signal = macd['MACDs_12_26_9'].iloc[-1]
        macd_status = "🟢 Бычий" if macd_line > macd_signal else "🔴 Медвежий"

        return {
            "rsi": round(current_rsi, 1), 
            "trend": trend, 
            "price": current_price,
            "vwap": vwap_signal,
            "bbands": bb_signal,
            "macd": macd_status,
            "hist": hist # Возвращаем данные для бэктеста
        }
    except Exception:
        return None

def backtest_strategy(symbol):
    """Прогоняет стратегию по истории за последние 3 месяца"""
    try:
        ticker = yf.Ticker(f"{symbol}-USD")
        # Берем историю за 1 год, чтобы было на чем тестировать
        hist = ticker.history(period="1y")
        if len(hist) < 100: return None

        # Считаем индикаторы для всей истории
        hist['RSI'] = ta.rsi(hist['Close'], length=14)
        hist['SMA_50'] = ta.sma(hist['Close'], length=50)
        hist['VWAP'] = ta.vwap(high=hist['High'], low=hist['Low'], close=hist['Close'], volume=hist['Volume'])
        macd = ta.macd(hist['Close'], fast=12, slow=26, signal=9)
        hist['MACD'] = macd['MACD_12_26_9']
        hist['MACD_signal'] = macd['MACDs_12_26_9']

        # Убираем пустые строки (в начале истории индикаторы не считаются)
        hist = hist.dropna()

        trades = []
        in_trade = False
        entry_price = 0
        entry_date = None

        for i in range(1, len(hist)):
            # Условия для входа
            buy_condition = (
                hist['Close'].iloc[i] > hist['SMA_50'].iloc[i] and # Тренд вверх
                hist['RSI'].iloc[i] < 60 and # RSI не перекуплен
                hist['Close'].iloc[i] > hist['VWAP'].iloc[i] and # Выше VWAP
                hist['MACD'].iloc[i] > hist['MACD_signal'].iloc[i] # MACD бычий
            )

            if not in_trade and buy_condition:
                in_trade = True
                entry_price = hist['Close'].iloc[i]
                entry_date = hist.index[i]
            
            # Условия для выхода (Тейк-профит +5% или Стоп-лосс -3%)
            elif in_trade:
                current_price = hist['Close'].iloc[i]
                profit_pct = (current_price - entry_price) / entry_price * 100
                
                if profit_pct >= 5.0: # Тейк-профит
                    trades.append({"Result": "Win", "Profit": profit_pct, "Date": entry_date})
                    in_trade = False
                elif profit_pct <= -3.0: # Стоп-лосс
                    trades.append({"Result": "Loss", "Profit": profit_pct, "Date": entry_date})
                    in_trade = False

        if not trades:
            return "Нет сделок по стратегии за год."

        df_trades = pd.DataFrame(trades)
        win_rate = (len(df_trades[df_trades['Result'] == 'Win']) / len(df_trades)) * 100
        total_profit = df_trades['Profit'].sum()
        
        return f"Монета {symbol}: Сделок: {len(trades)} | Win Rate: {win_rate:.1f}% | Общий профит: {total_profit:.1f}%"
    except Exception as e:
        return f"Ошибка бэктеста {symbol}: {e}"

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
print("Запуск анализа...")
df_market = get_top_candidates()
buy_list = []

if not df_market.empty:
    print(f"✅ Загружено {len(df_market)} монет. Сканируем...")
    
    # --- БЛОК БЭКТЕСТИНГА (Проверяем топ-3 монеты для примера) ---
    backtest_results = []
    for index, row in df_market.head(3).iterrows():
        symbol = row['symbol']
        print(f"Бэктест для {symbol}...")
        result = backtest_strategy(symbol)
        if result:
            backtest_results.append(result)
    
    # --- БЛОК ПОИСКА СИГНАЛОВ В РЕАЛЬНОМ ВРЕМЕНИ ---
    for index, row in df_market.head(50).iterrows():
        symbol = row['symbol']
        tech = analyze_technical(symbol)
        
        if tech:
            rsi_val = tech['rsi']
            trend = tech['trend']
            price = tech['price']
            
            # Усложненная логика входа
            if "Вверх" in trend and rsi_val < 60 and "Выше VWAP" in tech['vwap'] and "Бычий" in tech['macd']:
                target = round(price * 1.05, 4)
                stop = round(price * 0.97, 4)
                
                buy_list.append({
                    "symbol": symbol, "price": price, "rsi": rsi_val,
                    "target": target, "stop": stop,
                    "vwap": tech['vwap'], "bbands": tech['bbands'], "macd": tech['macd']
                })

    # --- ФОРМИРУЕМ ОТЧЕТ ---
    message = f"📊 <b>Анализ рынка {datetime.now().strftime('%d.%m %H:%M')}</b>\n\n"

    # Выводим результаты бэктеста
    if backtest_results:
        message += "📈 <b>Бэктест стратегии (за год):</b>\n"
        for res in backtest_results:
            message += f"   {res}\n"
        message += "\n"

    if buy_list:
        message += f"🟢 <b>Найдено {len(buy_list)} точек входа:</b>\n\n"
        for coin in buy_list[:5]: 
            message += f"<b>{coin['symbol']}</b> | Цена: ${coin['price']}\n"
            message += f"   🎯 Цель: ${coin['target']} | 🛑 Стоп: ${coin['stop']}\n"
            message += f"   📈 RSI: {coin['rsi']} | {coin['vwap']}\n"
            message += f"   📊 MACD: {coin['macd']} | BB: {coin['bbands']}\n\n"
    else:
        message += "⚪ <b>Покупать пока нечего.</b>\n"
        message += "Ни одна монета не прошла все фильтры.\n\n"

    message += "⚠️ <i>Не является финансовой рекомендацией.</i>"

    print("Отправка отчета в Telegram...")
    send_telegram_message(message)
    
else:
    send_telegram_message("❌ Ошибка: не удалось получить данные с CoinMarketCap.")
