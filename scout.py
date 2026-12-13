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
MIN_LIQUIDITY_USD = 5000 

def get_new_cmc_listings():
    url = "https://pro-api.coinmarketcap.com/v1/cryptocurrency/listings/latest"
    params = {"start": "1", "limit": "100", "convert": "USD", "sort": "market_cap", "sort_dir": "asc"}
    try:
        response = requests.get(url, headers=headers, params=params)
        data = response.json()
        candidates = []
        for coin in data.get("data", []):
            mcap = coin.get("quote", {}).get("USD", {}).get("market_cap", 0)
            if 0 < mcap < 50000000:
                candidates.append({"symbol": coin["symbol"], "name": coin["name"], "price": coin["quote"]["USD"]["price"]})
        return candidates
    except Exception:
        return []

def check_mining_info(symbol):
    """Проверяет, является ли монета майнибельной, через API Minerstat"""
    try:
        # Minerstat API v3. Ищем монету по тикеру.
        # Если монета есть в их списке майнибельных, API вернет данные.
        url = f"https://api.minerstat.com/v2/coins?list={symbol}"
        response = requests.get(url, timeout=10)
        
        if response.status_code == 200:
            data = response.json()
            # Если ответ не пустой, значит монета найдена в базе майнинга
            if data and len(data) > 0:
                coin_info = data[0]
                return {
                    "algorithm": coin_info.get("algorithm", "N/A"),
                    "reward": coin_info.get("reward", "N/A")
                }
        return None
    except Exception:
        return None

def check_dex_liquidity(symbol):
    try:
        search_url = f"https://api.dexpaprika.com/search?query={symbol}"
        response = requests.get(search_url, timeout=10)
        if response.status_code != 200: return None
        data = response.json()
        tokens = data.get("tokens", [])
        if not tokens: return None
        token = tokens[0]
        liquidity = token.get("liquidity_usd", 0)
        if liquidity >= MIN_LIQUIDITY_USD:
            return {"network": token.get("network"), "liquidity": liquidity}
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
    print(f"Найдено {len(new_coins)} монет с малой капитализацией. Проверяем...")
    
    for coin in new_coins:
        symbol = coin['symbol']
        print(f"Проверка {symbol}...")
        
        # 1. Проверяем ликвидность
        dex_info = check_dex_liquidity(symbol)
        if not dex_info:
            continue # Если ликвидности нет, пропускаем
            
        # 2. Проверяем, можно ли майнить
        mining_info = check_mining_info(symbol)
        
        # Формируем сообщение для этой монеты
        msg_part = f"🪙 <b>{symbol}</b>\n"
        msg_part += f"   Цена: ${coin['price']}\n"
        msg_part += f"   Сеть: {dex_info['network']}\n"
        msg_part += f"   Ликвидность: ${dex_info['liquidity']:.0f}\n"
        
        if mining_info:
            msg_part += f"   ⛏️ <b>Майнинг:</b> ДА (Алгоритм: {mining_info['algorithm']})\n"
        else:
            msg_part += f"   ⛏️ <b>Майнинг:</b> Нет данных (возможно, не майнится)\n"
            
        alerts.append(msg_part)

    if alerts:
        message = f"🚨 <b>Разведчик: Малые монеты с ликвидностью!</b>\n"
        message += f"📅 {datetime.now().strftime('%d.%m %H:%M')}\n\n"
        message += "\n".join(alerts) + "\n"
        message += "⚠️ <i>Проверь вручную перед покупкой!</i>"
        send_telegram_message(message)
    else:
        message = f"🕵️ <b>Разведчик: Отчет</b>\n"
        message += f"📅 {datetime.now().strftime('%d.%m %H:%M')}\n\n"
        message += "Монет с малой капитализацией и хорошей ликвидностью не найдено.\n"
        send_telegram_message(message)
else:
    print("Не удалось получить список монет.")
