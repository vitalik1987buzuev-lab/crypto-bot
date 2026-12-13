import requests
import warnings
import os
from datetime import datetime

warnings.filterwarnings('ignore')

# --- НАСТРОЙКИ ---
CMC_API_KEY = os.environ.get("CMC_API_KEY")
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")

headers = {"X-CMC_PRO_API_KEY": CMC_API_KEY}

# Минимальная ликвидность в долларах
MIN_LIQUIDITY_USD = 5000 

def get_new_cmc_listings():
    """Получает новые монеты с CoinMarketCap"""
    url = "https://pro-api.coinmarketcap.com/v1/cryptocurrency/listings/new"
    params = {"start": "1", "limit": "20", "convert": "USD"}
    try:
        response = requests.get(url, headers=headers, params=params)
        data = response.json()
        candidates = []
        for coin in data.get("data", []):
            candidates.append({
                "symbol": coin["symbol"],
                "name": coin["name"],
                "price": coin["quote"]["USD"]["price"]
            })
        return candidates
    except Exception as e:
        print(f"Ошибка CMC: {e}")
        return []

def check_dex_liquidity(symbol):
    """Проверяет ликвидность на DEX через DexPaprika"""
    try:
        search_url = f"https://api.dexpaprika.com/search?query={symbol}"
        response = requests.get(search_url, timeout=10)
        if response.status_code != 200:
            return None
        
        data = response.json()
        tokens = data.get("tokens", [])
        
        if not tokens: return None
        
        token = tokens[0]
        liquidity = token.get("liquidity_usd", 0)
        
        if liquidity >= MIN_LIQUIDITY_USD:
            return {
                "network": token.get("network"),
                "liquidity": liquidity
            }
        return None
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
print("Запуск разведчика...")
new_coins = get_new_cmc_listings()
alerts = []

if new_coins:
    print(f"Найдено {len(new_coins)} новых листингов. Проверяем ликвидность...")
    
    for coin in new_coins:
        symbol = coin['symbol']
        dex_info = check_dex_liquidity(symbol)
        
        if dex_info:
            alerts.append({
                "symbol": symbol,
                "price": coin['price'],
                "network": dex_info['network'],
                "liquidity": dex_info['liquidity']
            })

    if alerts:
        message = f"🚨 <b>Разведчик: Новые монеты с ликвидностью!</b>\n"
        message += f"📅 {datetime.now().strftime('%d.%m %H:%M')}\n\n"
        
        for a in alerts:
            message += f"🪙 <b>{a['symbol']}</b>\n"
            message += f"   Цена: ${a['price']}\n"
            message += f"   Сеть: {a['network']}\n"
            message += f"   Ликвидность: ${a['liquidity']:.0f}\n\n"
        
        message += "⚠️ <i>Проверь вручную перед покупкой!</i>"
        print("Отправка уведомления...")
        send_telegram_message(message)
    else:
        # Если ничего не нашли, все равно отправляем отчет
        message = f"🕵️ <b>Разведчик: Отчет</b>\n"
        message += f"📅 {datetime.now().strftime('%d.%m %H:%M')}\n\n"
        message += "Новых монет с достаточной ликвидностью пока не найдено.\n"
        message += "Бот продолжает мониторинг."
        print("Отправка отчета (ничего не найдено)...")
        send_telegram_message(message)
else:
    send_telegram_message("❌ Ошибка: не удалось получить новые листинги.")
