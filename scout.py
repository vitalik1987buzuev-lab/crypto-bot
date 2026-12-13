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
    params = {"start": "1", "limit": "200", "convert": "USD", "sort": "market_cap", "sort_dir": "asc"}
    try:
        response = requests.get(url, headers=headers, params=params)
        data = response.json()
        candidates = []
        for coin in data.get("data", []):
            mcap = coin.get("quote", {}).get("USD", {}).get("market_cap", 0)
            name_lower = coin["name"].lower()
            
            # ФИЛЬТР: Пропускаем обернутые токены, стейкинг и т.п.
            bad_keywords = ["wrapped", "staked", "bridge", "liquid", "binance-peg", "wormhole", "lido", "rocket pool"]
            if any(word in name_lower for word in bad_keywords):
                continue

            # Берем монеты с капитализацией от 1 млн до 100 млн $
            if 1000000 < mcap < 100000000:
                candidates.append({
                    "symbol": coin["symbol"], 
                    "name": coin["name"], 
                    "price": coin["quote"]["USD"]["price"]
                })
        return candidates
    except Exception as e:
        print(f"Ошибка CMC: {e}")
        return []

def check_mining_info(symbol):
    """Строгая проверка: монета ДОЛЖНА быть в базе Minerstat с алгоритмом"""
    try:
        url = f"https://api.minerstat.com/v2/coins?list={symbol}"
        response = requests.get(url, timeout=10)
        
        if response.status_code == 200:
            data = response.json()
            if data and len(data) > 0:
                coin_info = data[0]
                algorithm = coin_info.get("algorithm")
                # Если алгоритм есть и он не пустой — это майнинговая монета
                if algorithm and algorithm != "N/A" and algorithm != "None":
                    return {"algorithm": algorithm}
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
        
        network = token.get("network")
        if not network: network = "DEX (сеть не указана)"
        
        if liquidity >= MIN_LIQUIDITY_USD:
            return {"network": network, "liquidity": liquidity}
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
print("Агент на связи. Начинаю сканирование...")
new_coins = get_new_cmc_listings()
alerts = []

if new_coins:
    print(f"Найдено {len(new_coins)} кандидатов. Проверяю на майнинг...")
    
    for coin in new_coins:
        symbol = coin['symbol']
        
        # 1. Проверяем, майнится ли монета (САМОЕ ВАЖНОЕ)
        mining_info = check_mining_info(symbol)
        
        # Если не майнится — сразу пропускаем, даже не проверяем ликвидность
        if not mining_info:
            continue
            
        # 2. Если майнится — проверяем, есть ли где продать
        dex_info = check_dex_liquidity(symbol)
        if not dex_info:
            continue
            
        # Формируем стильное донесение
        msg_part = f"🪙 <b>{symbol}</b> ({coin['name']})\n"
        msg_part += f"   💰 Цена: ${coin['price']}\n"
        msg_part += f"   ⛏️ Алгоритм: <b>{mining_info['algorithm']}</b>\n"
        msg_part += f"   🌐 Сеть: {dex_info['network']}\n"
        msg_part += f"   💧 Ликвидность: ${dex_info['liquidity']:.0f}\n"
        alerts.append(msg_part)

    if alerts:
        message = f"🕵️‍♂️ <b>Донесение Агента 007</b>\n"
        message += f"📅 {datetime.now().strftime('%d.%m %H:%M')}\n\n"
        message += "Сэр, обнаружены новые майнинговые монеты с рынком сбыта:\n\n"
        message += "\n".join(alerts) + "\n"
        message += "⚠️ <i>Проверьте вручную перед запуском фермы, сэр!</i>"
        send_telegram_message(message)
    else:
        message = f"🕵️‍♂️ <b>Донесение Агента 007</b>\n"
        message += f"📅 {datetime.now().strftime('%d.%m %H:%M')}\n\n"
        message += "Сэр, новых майнинговых монет с ликвидностью не обнаружено. Продолжаю наблюдение."
        send_telegram_message(message)
else:
    print("Не удалось получить список монет.")
