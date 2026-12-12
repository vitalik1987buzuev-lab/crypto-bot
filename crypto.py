import requests
import pandas as pd
import yfinance as yf
import warnings
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from datetime import datetime

warnings.filterwarnings('ignore')

# --- НАСТРОЙКИ ПОЧТЫ (MAIL.RU) ---
SENDER_EMAIL = "122_123_124@mail.ru"
APP_PASSWORD = "IceQVFzj9zLNtPaFjreb" 
RECEIVER_EMAIL = "122_123_124@mail.ru"
# ---------------------------------

CMC_API_KEY = "465ceefb14fa46c7a18ff4335a1a8cf2"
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

def send_email_report(df_results):
    try:
        msg = MIMEMultipart()
        msg['From'] = SENDER_EMAIL
        msg['To'] = RECEIVER_EMAIL
        msg['Subject'] = f"🤖 Отчет по криптовалютам от {datetime.now().strftime('%d.%m %H:%M')}"

        html_table = df_results.to_html(index=False, classes='table table-striped', border=1)
        
        html_body = f"""
        <html>
          <head>
            <style>
              body {{ font-family: Arial, sans-serif; }}
              table {{ border-collapse: collapse; width: 100%; }}
              th {{ background-color: #f2f2f2; padding: 8px; text-align: left; }}
              td {{ padding: 8px; border-bottom: 1px solid #ddd; }}
            </style>
          </head>
          <body>
            <h2>🎯 Результаты сканирования рынка</h2>
            {html_table}
            <p style="color: gray; font-size: 12px;">Это автоматическое сообщение.</p>
          </body>
        </html>
        """
        msg.attach(MIMEText(html_body, 'html'))

        # Настройки для Mail.ru
        server = smtplib.SMTP('smtp.mail.ru', 587)
        server.starttls()
        server.login(SENDER_EMAIL, APP_PASSWORD)
        server.send_message(msg)
        server.quit()
        print("✅ Письмо успешно отправлено на", RECEIVER_EMAIL)
    except Exception as e:
        print(f"❌ Ошибка отправки почты: {e}")

# --- ОСНОВНАЯ ПРОГРАММА ---
df_market = get_top_candidates()

if not df_market.empty:
    print(f"✅ Загружено {len(df_market)} монет. Анализ...")
    results = []
    
    for index, row in df_market.head(25).iterrows():
        symbol = row['symbol']
        tech = analyze_technical(symbol)
        
        if tech:
            rsi_val = tech['rsi']
            trend = tech['trend']
            
            if rsi_val > 70: status = "🔴 ПЕРЕКУПЛЕНА"
            elif rsi_val < 30 and "Вниз" in trend: status = "🔵 ОТСКОК"
            elif rsi_val < 50 and "Вверх" in trend: status = "🟢 ОТЛИЧНЫЙ ВХОД"
            else: status = "⚪ НЕЙТРАЛЬНО"
                
            results.append({
                "Монета": symbol, "Цена": row['price'], "Изм 24ч (%)": row['change_24h'],
                "RSI": round(rsi_val, 1), "Тренд": trend, "Вердикт": status
            })

    if results:
        df_best = pd.DataFrame(results).sort_values(by="RSI", ascending=True)
        print(df_best.to_string(index=False))
        
        # Отправляем
        print("\n📧 Отправка отчета на почту...")
        send_email_report(df_best)
        
    else:
        print("😔 Нет данных для анализа.")
else:
    print("❌ Не удалось получить данные.")

input("\nНажмите Enter, чтобы закрыть это окно...")