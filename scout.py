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

def get_hot_coins():
    """Ищет монеты с аномальным всплеском объема торгов"""
    print("Агент 007: Сканирую рынок на аномалии объема...")
    url = "https://pro-api.coinmarketcap.com/v1/cryptocurrency/listings/latest"
    
    # Берем 200 монет, сортируем по капитализации (сначала мелкие)
    params = {
        "start": "1", 
        "limit": "200", 
        "convert": "USD", 
        "sort": "market_cap", 
        "sort_dir": "asc"
    }
    
    try:
        response = requests.get(url, headers=headers, params=params)
        data = response.json()
        
        if data.get("status", {}).get("error_code") != 0:
            print(f"Ошибка CMC: {data['status']['error_message']}")
            return []

        hot_coins = []
        for coin in data.get("data", []):
            mcap = coin.get("quote", {}).get("USD", {}).get("market_cap", 0)
            volume = coin.get("quote", {}).get("USD", {}).get("volume_24h", 0)
            
            # Фильтр: капитализация от 1 млн до 100 млн (мелкие/новые)
            if not (1000000 < mcap < 100000000):
                continue
                
            # ФИЛЬТР ВСПЛЕСКА: Объем торгов должен быть больше капитализации (аномалия)
            # Или объем очень большой (например, больше 10 млн $)
            if volume > mcap or volume > 10000000:
                hot_coins.append({
                    "symbol": coin["symbol"],
                    "name": coin["name"],
                    "price": coin["quote"]["USD"]["price"],
                    "volume": volume,
                    "mcap": mcap
                })
                
        # Сортируем по объему (самые горячие сверху) и берем первые 5
        hot_coins = sorted(hot_coins, key=lambda x: x['volume'], reverse=True)[:5]
        return hot_coins
    except Exception as e:
        print(f"Ошибка API: {e}")
        return []

def check_mining_info(symbol):
    """Проверяет, является ли монета майнибельной"""
    try:
        url = f"https://api.minerstat.com/v2/coins?list={symbol}"
        response = requests.get(url, timeout=10)
        if response.status_code == 200:
            data = response.json()
            if data and len(data) > 0:
                algorithm = data[0].get("algorithm")
                if algorithm and algorithm not in ["N/A", "None"]:
                    return {"algorithm": algorithm}
        return None
    except Exception:
        return None

def check_dex_liquidity(symbol):
    """Проверяет, есть ли где продать монету"""
    try:
        search_url = f"https://api.dexpaprika.com/search?query={symbol}"
        response = requests.get(search_url, timeout=10)
        if response.status_code != 200: return None
        data = response.json()
        tokens = data.get("tokens", [])
        if not tokens: return None
        
        token = tokens[0]
        liquidity = token.get("liquidity_usd", 0)
        network = token.get("network") or "DEX"
        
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
print("Агент 007 на связи. Начинаю анализ объемов...")
hot_coins = get_hot_coins()
alerts = []

if hot_coins:
    print(f"Найдено {len(hot_coins)} монет с аномальным объемом. Проверяю майнинг...")
    
    for coin in hot_coins:
        symbol = coin['symbol']
        
        # 1. Проверяем, майнится ли
        mining_info = check_mining_info(symbol)
        if not mining_info:
            continue # Если не майнится, пропускаем
            
        # 2. Проверяем, есть ли ликвидность
        dex_info = check_dex_liquidity(symbol)
        if not dex_info:
            continue
            
        msg_part = f"🪙 <b>{symbol}</b> ({coin['name']})\n"
        msg_part += f"   💰 Цена: ${coin['price']}\n"
        msg_part += f"   📊 Объем 24ч: ${coin['volume']:,.0f}\n"
        msg_part += f"   ⛏️ Алгоритм: <b>{mining_info['algorithm']}</b>\n"
        msg_part += f"   🌐 Сеть: {dex_info['network']}\n"
        msg_part += f"   💧 Ликвидность: ${dex_info['liquidity']:,.0f}\n"
        alerts.append(msg_part)

    if alerts:
        message = f"🕵️‍♂️ <b>Донесение Агента 007 (Всплеск объема)</b>\n"
        message += f"📅 {datetime.now().strftime('%d.%m %H:%M')}\n\n"
        message += "Сэр, зафиксирован аномальный приток денег в майнинговые монеты:\n\n"
        message += "\n".join(alerts) + "\n"
        message += "⚠️ <i>Высокий объем может означать как рост, так и сброс. Проверьте график!</i>"
        send_telegram_message(message)
    else:
        message = f"🕵️‍♂️ <b>Донесение Агента 007</b>\n"
        message += f"📅 {datetime.now().strftime('%d.%m %H:%M')}\n\n"
        message += "Сэр, всплесков объема на майнинговых монетах с ликвидностью не обнаружено. Продолжаю наблюдение."
        send_telegram_message(message)
else:
    message = f"🕵️‍♂️ <b>Донесение Агента 007</b>\n"
    message += f"📅 {datetime.now().strftime('%d.%m %H:%M')}\n\n"
    message += "Сэр, аномалий объема на рынке сейчас нет. Продолжаю мониторинг."
    send_telegram_message(message)
