import requests
import warnings
import os
from datetime import datetime
from tokenearly import Client

warnings.filterwarnings('ignore')

# --- НАСТРОЙКИ ---
CMC_API_KEY = os.environ.get("CMC_API_KEY")
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")

headers = {"X-CMC_PRO_API_KEY": CMC_API_KEY}
MIN_LIQUIDITY_USD = 5000 

def check_mining_info(symbol):
    try:
        data = requests.get(f"https://api.minerstat.com/v2/coins?list={symbol}", timeout=10).json()
        if data and len(data) > 0 and data[0].get("algorithm") not in ["N/A", "None", None]:
            return {"algorithm": data[0].get("algorithm")}
    except Exception:
        pass
    return None

def check_dex_liquidity(symbol):
    try:
        data = requests.get(f"https://api.dexpaprika.com/search?query={symbol}", timeout=10).json()
        tokens = data.get("tokens", [])
        if tokens and tokens[0].get("liquidity_usd", 0) >= MIN_LIQUIDITY_USD:
            return {"network": tokens[0].get("network") or "DEX", "liquidity": tokens[0].get("liquidity_usd", 0)}
    except Exception:
        pass
    return None

def send_msg(text):
    try:
        requests.post(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage", json={"chat_id": TELEGRAM_CHAT_ID, "text": text, "parse_mode": "HTML"})
    except Exception:
        pass

# --- ОСНОВНАЯ ПРОГРАММА ---
print("🕵️‍♂️ Агент 007: Сканирую листинги на MEXC, Gate.io, Bitget...")

alerts = []
try:
    # Используем tokenearly для получения листингов за последние 1 день
    client = Client()
    # Получаем листинги с бирж mexc, gate, bitget (можно добавить другие)
    listings = client.listings(days=1)
    
    for item in listings:
        # Нас интересуют только спотовые листинги
        if item.type != "spot":
            continue
            
        # Берем первый тикер из списка символов
        if not item.symbols:
            continue
        symbol = item.symbols[0]
        
        print(f"Проверка {symbol} ({item.exchange_name})...")
        
        # 1. Проверяем, майнится ли монета
        mining_info = check_mining_info(symbol)
        if not mining_info:
            continue
            
        # 2. Проверяем ликвидность на DEX
        dex_info = check_dex_liquidity(symbol)
        if not dex_info:
            continue
            
        alerts.append(f"🪙 <b>{symbol}</b> (${item.exchange_name})\n   ⛏️ Алгоритм: {mining_info['algorithm']}\n   💧 Ликвидность: ${dex_info['liquidity']:,.0f} ({dex_info['network']})\n")

except Exception as e:
    print(f"Ошибка получения листингов: {e}")

if alerts:
    message = f"🕵️‍♂️ <b>ДОНЕСЕНИЕ АГЕНТА 007</b> 🕵️‍♂️\n📅 {datetime.now().strftime('%d.%m %H:%M')}\n\nСэр, обнаружены новые майнинговые монеты на биржах:\n\n" + "\n".join(alerts) + "\n⚠️ <i>Проверьте графики перед запуском фермы!</i>"
    send_msg(message)
else:
    send_msg("🕵️‍♂️ <b>АГЕНТ 007</b>\nСэр, новых майнинговых листингов с ликвидностью за последние сутки не обнаружено. Продолжаю наблюдение.")
