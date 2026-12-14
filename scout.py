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
    url = "https://pro-api.coinmarketcap.com/v1/cryptocurrency/listings/latest"
    params = {"start": "1", "limit": "200", "convert": "USD", "sort": "market_cap", "sort_dir": "asc"}
    try:
        data = requests.get(url, headers=headers, params=params).json()
        hot_coins = []
        for coin in data.get("data", []):
            mcap = coin.get("quote", {}).get("USD", {}).get("market_cap", 0)
            volume = coin.get("quote", {}).get("USD", {}).get("volume_24h", 0)
            if 1000000 < mcap < 100000000 and (volume > mcap or volume > 10000000):
                hot_coins.append({"symbol": coin["symbol"], "price": coin["quote"]["USD"]["price"], "volume": volume})
        return sorted(hot_coins, key=lambda x: x['volume'], reverse=True)[:5]
    except Exception:
        return []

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
    """Отправляет сообщение всем ID из списка"""
    chat_ids = TELEGRAM_CHAT_ID.split(",")
    for chat_id in chat_ids:
        try:
            requests.post(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage", 
                          json={"chat_id": chat_id.strip(), "text": text, "parse_mode": "HTML"})
        except Exception as e:
            print(f"Ошибка отправки для {chat_id}: {e}")

# --- ОСНОВНАЯ ПРОГРАММА ---
hot_coins = get_hot_coins()
alerts = []

if hot_coins:
    for coin in hot_coins:
        mining_info = check_mining_info(coin['symbol'])
        if not mining_info: continue
        dex_info = check_dex_liquidity(coin['symbol'])
        if not dex_info: continue
        
        alerts.append(f"🔍 <b>Цель:</b> {coin['symbol']} (${coin['price']})\n   📊 Объем: ${coin['volume']:,.0f}\n   ⛏️ Алгоритм: {mining_info['algorithm']}\n   💧 Ликвидность: ${dex_info['liquidity']:,.0f} ({dex_info['network']})\n")

    if alerts:
        message = f"🕵️‍♂️ <b>СЕКРЕТНОЕ ДОНЕСЕНИЕ АГЕНТА 007</b> 🕵️‍♂️\n📅 {datetime.now().strftime('%d.%m %H:%M')}\n\nСэр, обнаружен приток капитала в майнинговые монеты:\n\n" + "\n".join(alerts) + "\n⚠️ <i>Проверьте графики перед запуском фермы, сэр!</i>"
        send_msg(message)
    else:
        send_msg(f"🕵️‍♂️ <b>АГЕНТ 007</b>\nСэр, всплесков объема на майнинговых монетах не зафиксировано. Продолжаю наблюдение.")
else:
    send_msg(f"🕵️‍♂️ <b>АГЕНТ 007</b>\nСэр, на рынке тихо, аномалий не обнаружено.")
