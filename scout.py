import requests
import warnings
import os
from datetime import datetime
from bs4 import BeautifulSoup
import re

warnings.filterwarnings('ignore')

# --- НАСТРОЙКИ ---
CMC_API_KEY = os.environ.get("CMC_API_KEY")
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")

headers = {"X-CMC_PRO_API_KEY": CMC_API_KEY}
MIN_LIQUIDITY_USD = 5000 

def get_bitcointalk_announcements():
    """Парсит разделы Announcements и Mining на Bitcointalk"""
    print("Агент 007: Внедряюсь на Bitcointalk...")
    boards = [
        "https://bitcointalk.org/index.php?board=159.0;sort=first_post;desc", # Announcements (Altcoins)
        "https://bitcointalk.org/index.php?board=160.0;sort=first_post;desc"  # Mining (Altcoins)
    ]
    announcements = []
    
    for url in boards:
        try:
            headers_bt = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}
            response = requests.get(url, headers=headers_bt, timeout=15)
            
            # Если форум блокирует (403 Forbidden или 503)
            if response.status_code != 200:
                print(f"Ошибка доступа к Bitcointalk: {response.status_code}")
                continue

            soup = BeautifulSoup(response.text, 'html.parser')
            
            for a in soup.find_all('a', href=True):
                text = a.text.strip()
                if text.startswith('[ANN]') or '[PoW]' in text or 'CPU' in text or 'GPU' in text:
                    ticker_match = re.search(r'\[([A-Z0-9]{2,10})\]', text)
                    if ticker_match:
                        ticker = ticker_match.group(1)
                        if not any(d['symbol'] == ticker for d in announcements):
                            announcements.append({
                                "symbol": ticker,
                                "title": text,
                                "link": a['href']
                            })
        except Exception as e:
            print(f"Ошибка парсинга Bitcointalk: {e}")
            
    return announcements[:10]

def check_mining_info(symbol):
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
print("Агент 007 на связи. Начинаю сканирование...")
bt_announcements = get_bitcointalk_announcements()
alerts = []

if bt_announcements:
    print(f"Обнаружено {len(bt_announcements)} потенциальных целей. Проверяю...")
    
    for coin in bt_announcements:
        symbol = coin['symbol']
        
        mining_info = check_mining_info(symbol)
        if not mining_info:
            continue
            
        dex_info = check_dex_liquidity(symbol)
        if not dex_info:
            continue
            
        msg_part = f"🪙 <b>{symbol}</b>\n"
        msg_part += f"   📝 Тема: {coin['title'][:50]}...\n"
        msg_part += f"   ⛏️ Алгоритм: <b>{mining_info['algorithm']}</b>\n"
        msg_part += f"   🌐 Сеть: {dex_info['network']}\n"
        msg_part += f"   💧 Ликвидность: ${dex_info['liquidity']:.0f}\n"
        msg_part += f"   🔗 <a href='{coin['link']}'>Ссылка на форум</a>\n"
        alerts.append(msg_part)

    if alerts:
        message = f"🕵️‍♂️ <b>Донесение Агента 007 (Bitcointalk)</b>\n"
        message += f"📅 {datetime.now().strftime('%d.%m %H:%M')}\n\n"
        message += "Сэр, на форуме обнаружены новые майнинговые проекты с рынком сбыта:\n\n"
        message += "\n".join(alerts) + "\n"
        message += "⚠️ <i>Проверьте вручную перед запуском фермы, сэр!</i>"
        send_telegram_message(message)
    else:
        # Если нашли темы, но они не прошли проверку на майнинг
        message = f"🕵️‍♂️ <b>Донесение Агента 007</b>\n"
        message += f"📅 {datetime.now().strftime('%d.%m %H:%M')}\n\n"
        message += f"Сэр, на форуме найдено {len(bt_announcements)} тем, но ни одна не прошла проверку на майнинг и ликвидность."
        send_telegram_message(message)
else:
    # Если форум заблокировал бота или ничего не нашли
    message = f"🕵️‍♂️ <b>Донесение Агента 007</b>\n"
    message += f"📅 {datetime.now().strftime('%d.%m %H:%M')}\n\n"
    message += "Сэр, не удалось получить новые данные с Bitcointalk (возможно, блокировка IP или нет новых тем). Продолжаю наблюдение."
    send_telegram_message(message)
